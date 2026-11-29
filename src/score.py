"""Eligibility gate, scoring and top-N as plain code: same facts + same rules.yaml -> same ranking.
Re-rank after editing config/rules.yaml, with no new searches or LLM calls:  python -m src.score --run 1"""
import json
import re

from src.config import RULES
from src.safety import is_generic
from src.search import host

S, E, K, FX = RULES["scoring"], RULES["eligibility"], RULES["ranking"], RULES["fx_cr_per_million"]
CONFIRMING_KINDS = {"investor_or_allocator", "bank_or_nbfc", "wealth_distributor"}
_INR = {"", "₹", "rs", "rs.", "inr"}
_CUR = {"$": "usd", "us$": "usd", "usd": "usd", "€": "eur", "eur": "eur", "£": "gbp", "gbp": "gbp", "s$": "sgd", "sgd": "sgd"}
_AMT = re.compile(r"(₹|rs\.?|inr|us\$|\$|usd|€|eur|£|gbp|s\$|sgd)?\s?(\d[\d,]*(?:\.\d+)?)\s*"
                  r"(crores?|cr|lakhs?|million|mn|m|billion|bn|b)\b", re.I)


def amounts_cr(text: str) -> list[float]:
    """Every money amount in the text, in ₹ Cr. '$25 million' -> 233.75; '₹500 crore' -> 500. Unknown currency skipped."""
    out = []
    for cur, num, unit in _AMT.findall(text):
        cur, unit, x = cur.lower(), unit.lower(), float(num.replace(",", ""))
        if unit.startswith("cr"):
            v = x if cur in _INR else None
        elif unit.startswith("lakh"):
            v = x / 100 if cur in _INR else None
        else:
            x *= 1000 if unit in ("billion", "bn", "b") else 1
            v = x / 10 if cur in _INR - {""} else (x * FX[_CUR[cur]] if cur else None)
        if v:
            out.append(v)
    return out


def score(inv: dict, facts: list[dict]) -> tuple[int, list[str]]:
    """0-100 and one reason line per point awarded. Only verified facts count."""
    vf = [f for f in facts if f["verified"]]
    quotes = " ".join(f["quote"] or "" for f in vf)
    kw = next((k for k in S["comparable_keywords"] if re.search(rf"\b{re.escape(k)}\b", quotes, re.I)), None)
    biggest = max(amounts_cr(quotes), default=0)
    sites = {host(f["source_url"]) for f in vf if f["field"] == "identity"}
    items = [
        (S["evidence"].get(inv["evidence"], 0), f"evidence: {inv['evidence']}"),
        (S["comparable_mandate"] if kw else 0, f"comparable mandate ('{kw}' in a verified quote)"),
        (S["india_link"].get(inv["india_link"] or "none_stated", 0), f"India link: {inv['india_link']}"),
        (S["size_at_least_minimum"] if biggest >= S["minimum_commitment_cr"] else 0,
         f"verified amount ~₹{biggest:,.0f} Cr >= ₹{S['minimum_commitment_cr']} Cr minimum"),
        (S["type_prior"].get(inv["investor_type"], 0), f"type fit: {inv['investor_type']}"),
        (S["two_plus_sources"] if len(sites) >= 2 else 0, f"verified on {len(sites)} different websites"),
        (S["contact_found"] if inv.get("contact_email") or inv.get("contact_page") else 0, "published business contact"),
        (S["homepage_confirms"] if inv.get("org_kind") in CONFIRMING_KINDS else 0, f"official site confirms: {inv.get('org_kind')}"),
    ]
    items = [(p, r) for p, r in items if p]
    return sum(p for p, _ in items), [f"+{p} {r}" for p, r in items]


def pre_gate(inv: dict) -> str | None:
    """Gates that need only discovery data (checked before spending credits on enrichment)."""
    if is_generic(inv["name"]):
        return "a description, not a named organisation"
    if inv["investor_group"] in E["require_india_link_for_groups"] and inv["india_link"] in (None, "none_stated"):
        return "no verified India link"
    return None


def gate(inv: dict) -> str | None:
    """Hard eligibility rules. Returns why the org can't be ranked, or None."""
    if reason := pre_gate(inv):
        return reason
    if not inv["enriched"]:
        return f"not enriched (outside the best {K['enrich_top_n']} by preliminary score)"
    if E["require_active_site"] and not inv["active"]:
        return "no live official website found (cannot confirm currently active)"
    if inv["org_kind"] in E["excluded_org_kinds"]:
        return f"official site shows it is: {inv['org_kind']}"
    return None


def reload_rules() -> None:
    """Re-read config/rules.yaml so a live edit to weights/gates applies without restarting anything."""
    import yaml

    from src.config import ROOT
    fresh = yaml.safe_load((ROOT / "config" / "rules.yaml").read_text(encoding="utf-8"))
    for d, key in ((S, "scoring"), (E, "eligibility"), (K, "ranking"), (FX, "fx_cr_per_million")):
        d.clear()
        d.update(fresh[key])
    RULES["approach_roles"] = fresh["approach_roles"]


def facts_of(conn, investor_id: int) -> list[dict]:
    return [dict(f) for f in conn.execute("SELECT * FROM facts WHERE investor_id=?", (investor_id,))]


def rank(conn, run_id: int) -> list[dict]:
    """Score + gate every candidate, pick top N (keeping a minimum of channel partners), save.
    Investors whose outreach has started (stage beyond 'ranked') keep their place: re-ranking only fills the
    remaining slots and never touches outreach stages."""
    invs = [dict(r) for r in conn.execute("SELECT * FROM investors WHERE run_id=? AND stage != 'removed'", (run_id,))]
    for inv in invs:
        inv["score"], reasons = score(inv, facts_of(conn, inv["id"]))
        inv["score_reasons"] = json.dumps(reasons, ensure_ascii=False)
        inv["gate_reason"] = gate(inv)
    locked = [i for i in invs if i["stage"] not in ("verified", "ranked")]
    ok = sorted((i for i in invs if not i["gate_reason"] and i not in locked), key=lambda i: (-i["score"], i["name"]))
    slots = max(K["top_n"] - len(locked), 0)
    need_cps = max(K["min_channel_partners"] - sum(i["investor_group"] == "channel_partner" for i in locked), 0)
    cps = [i for i in ok if i["investor_group"] == "channel_partner"][:min(need_cps, slots)]
    top = sorted(locked + cps + [i for i in ok if i not in cps][:slots - len(cps)], key=lambda i: (-i["score"], i["name"]))
    pos = {i["id"]: n for n, i in enumerate(top, 1)}
    for inv in invs:
        stage = inv["stage"] if inv in locked else ("ranked" if inv["id"] in pos else "verified")
        conn.execute("UPDATE investors SET score=?, score_reasons=?, gate_reason=?, rank=?, stage=? WHERE id=?",
                     (inv["score"], inv["score_reasons"], inv["gate_reason"], pos.get(inv["id"]), stage, inv["id"]))
    conn.commit()
    return top


if __name__ == "__main__":
    import argparse
    import sys

    from src import tracker
    from src.config import ROOT

    sys.stdout.reconfigure(encoding="utf-8")
    assert abs(amounts_cr("IFC committed $25 million") [0] - 233.75) < 0.01
    assert amounts_cr("a ₹500 crore fund and Rs 2,000 Cr corpus, 50 lakh") == [500, 2000, 0.5]
    assert amounts_cr("in 2026 m and 25 million") == []  # no currency -> not counted
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", type=int, required=True)
    run_id = ap.parse_args().run
    conn = tracker.connect()
    for i in rank(conn, run_id):
        print(f"{i['score']:>3}  {i['name']}  ({i['investor_type']})")
    tracker.export(conn, run_id, ROOT / "outputs" / f"run_{run_id}")
