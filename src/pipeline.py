"""Orchestration as plain code: brief -> search waves -> read pages -> verify -> store -> export.
Run:  python -m src.pipeline --brief config/brief.txt --exclusions config/exclusions.txt"""
import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from src import discover, enrich, llm, score, search, tracker, verify
from src.config import ROOT, RULES
from src.safety import blocked_reason, is_generic, looks_like_injection, norm_org, same_org

D = RULES["discovery"]
INVESTING_ROLES = {"invests_own_or_pooled_money", "distributes_to_clients"}
EVIDENCE_RANK = ["commitment_to_a_fund", "own_mandate_or_platform"]  # best first
INDIA_RANK = ["india_based", "invests_in_india", "none_stated"]


def _best(current, new, rank: list[str]):
    return new if current is None or rank.index(new) < rank.index(current) else current


def _read(url: str) -> tuple[dict, list]:
    """Tool + agent for one URL: fetch it, skip it if it looks like an injection attempt, else let the reader extract."""
    page = search.fetch_page(url)
    page["injection"] = looks_like_injection(page["text"]) if page["ok"] else None
    if not page["ok"] or page["injection"]:
        return page, []
    try:
        return page, discover.read_page(url, page["text"])
    except Exception as e:  # one bad page must not stop the run
        page["error"] = str(e)[:200]
        return page, []


def _add(orgs: dict, c, page: dict, spec, exclusions: list[str], dnc: set[str], skipped: Counter) -> None:
    """Plain-code judgement on one candidate from one page."""
    if c.role not in INVESTING_ROLES or c.investor_type == "Other":
        skipped["not an investor or distributor"] += 1
        return
    if c.investor_type not in spec.target_types:
        skipped["type outside brief"] += 1
        return
    n = norm_org(c.name)
    if not n or is_generic(c.name):
        skipped["unnamed description (e.g. 'a family office')"] += 1
        return
    key = next((k for k, o in orgs.items() if any(same_org(c.name, x) for x in o["names"])), n)  # dedup aliases
    org = orgs.setdefault(key, {"name": c.name, "names": set(), "types": Counter(), "identity": [], "facts": [],
                                "evidence": None, "india": None, "blocked": None})
    org["names"].add(c.name)
    org["name"] = max(org["names"], key=len)  # display the fullest name
    org["blocked"] = org["blocked"] or blocked_reason(c.name, exclusions, dnc)
    ok, why = verify.check_fact("", c.evidence_quote, page["text"])
    if ok and not verify.named_near_quote(c.name, c.evidence_quote, page["text"]):
        ok, why = False, "organisation not named in or near the quote"
    if ok and c.evidence_kind == "passing_mention":
        ok, why = False, "passing mention only"
    org["identity"].append({"field": "identity", "value": c.evidence_kind, "url": page["url"],
                            "quote": c.evidence_quote, "verified": ok, "reason": why})
    if ok:
        org["types"][c.investor_type] += 1
        org["evidence"] = _best(org["evidence"], c.evidence_kind, EVIDENCE_RANK)
        org["india"] = _best(org["india"], c.india_link, INDIA_RANK)
    for f in c.facts:
        ok_f, why_f = verify.check_fact(f.value, f.quote, page["text"])
        org["facts"].append({"field": f.field, "value": f.value, "url": page["url"], "quote": f.quote,
                             "verified": ok_f, "reason": why_f})


def _verified(org: dict) -> bool:
    return any(x["verified"] for x in org["identity"])


def _search(q) -> tuple[str, list[dict], str | None]:
    try:
        return q.query, search.web_search(q.query), None
    except Exception as e:
        return q.query, [], str(e)[:120]


def run(brief: str, exclusions: list[str], spec: discover.BriefSpec | None = None, fast: bool = False,
        log=print, on_start=None) -> int:
    """Brief -> discover -> verify -> enrich -> rank -> email drafts, end to end.
    `spec`: replay a saved/edited search plan. `fast`: the smaller live-demo settings from rules.yaml (fast_profile)."""
    cfg = D | (RULES["fast_profile"] if fast else {})
    for k in ("input_tokens", "output_tokens", "usd"):
        llm.COST[k] = 0  # report this run's cost only
    for k in search.TAVILY_CALLS:
        search.TAVILY_CALLS[k] = 0
    conn = tracker.connect()
    run_id = conn.execute("INSERT INTO runs (brief, exclusions) VALUES (?, ?)", (brief, json.dumps(exclusions))).lastrowid
    conn.commit()
    if on_start:
        on_start(run_id)
    out = ROOT / "outputs" / f"run_{run_id}"
    out.mkdir(parents=True, exist_ok=True)
    dnc = tracker.do_not_contact_names(conn)

    spec = spec or discover.plan(brief, cfg["queries_per_wave"], exclusions)
    (out / "brief_spec.json").write_text(spec.model_dump_json(indent=2), encoding="utf-8")
    log(f"Run {run_id}{' (fast)' if fast else ''}: {spec.summary} | types: {spec.target_types}")

    orgs, seen_urls, done, pages, skipped = {}, set(), [], [], Counter()
    queries = spec.queries
    for wave in range(1, cfg["max_waves"] + 1):
        urls = []
        with ThreadPoolExecutor(max_workers=6) as ex:  # searches in parallel
            for query, hits, err in ex.map(_search, queries):
                done.append(query)
                if err:
                    log(f"  search failed: {query} ({err})")
                urls += [h["url"] for h in hits if h["url"] not in seen_urls and not seen_urls.add(h["url"])]
        log(f"Wave {wave}: {len(queries)} searches -> {len(urls)} new pages, reading and verifying...")
        with ThreadPoolExecutor(max_workers=cfg["page_workers"]) as ex:
            for page, cands in ex.map(_read, urls):
                pages.append(page)
                for c in cands:
                    _add(orgs, c, page, spec, exclusions, dnc, skipped)
        # count only orgs that would also pass the cheap eligibility gates (named, India link)
        good = [o for o in orgs.values() if _verified(o) and not o["blocked"] and not score.pre_gate(
            {"name": o["name"], "india_link": o["india"],
             "investor_group": discover.GROUP[o["types"].most_common(1)[0][0]]})]
        per_type = Counter(o["types"].most_common(1)[0][0] for o in good)
        per_group = Counter(discover.GROUP[t] for t in per_type.elements())
        log(f"  verified orgs passing cheap gates: {len(good)}  {dict(per_type)}")
        groups_ok = all(per_group[g] >= m for g, m in cfg["min_per_group"].items()
                        if any(discover.GROUP[t] == g for t in spec.target_types))
        if (len(good) >= cfg["target_verified"] and groups_ok) or wave == cfg["max_waves"]:
            break
        queries = discover.more_queries(spec, {t: per_type.get(t, 0) for t in spec.target_types}, done,
                                        cfg["queries_per_wave"], exclusions)

    _save(conn, run_id, orgs, pages)
    enrich.run(conn, run_id, log)
    top = score.rank(conn, run_id)
    log(f"Top {len(top)}: " + ", ".join(i['name'] for i in top))
    log("Choosing channel + angle and drafting 2 emails each for the top investors...")
    from src import outreach  # local import: outreach imports tracker, which is fine; keeps module load light
    outreach.draft_all(conn, run_id, log)
    tracker.export(conn, run_id, out)
    cost = {"run_id": run_id, "llm_usd": round(llm.COST["usd"], 4), "searches": len(done), "pages_read": len(pages),
            "candidates": len(orgs), "ranked": len(top), "tavily_calls": dict(search.TAVILY_CALLS)}
    tracker.log(conn, "run_done", json.dumps(cost))
    log(f"Done. pages read: {len(pages)}, candidates: {len(orgs)}, skipped mentions: {dict(skipped)}")
    log(f"LLM cost: ${llm.COST['usd']:.3f} ({llm.COST['input_tokens']:,} in / {llm.COST['output_tokens']:,} out tokens)"
        f", searches: {len(done)}. Outputs: {out}")
    return run_id


def _save(conn, run_id: int, orgs: dict, pages: list[dict]) -> None:
    for p in pages:
        conn.execute("INSERT INTO sources (run_id, url, status, fetched_via, chars, page_date, injection_flag) "
                     "VALUES (?,?,?,?,?,?,?)", (run_id, p["url"], p["status"], p["via"], len(p["text"]),
                                                p["date"], p["injection"]))
        if p["injection"]:
            tracker.log(conn, "injection_skipped", f"{p['url']}: {p['injection']}")
    for n, o in orgs.items():
        verified = _verified(o)
        itype = o["types"].most_common(1)[0][0] if o["types"] else None
        removed = o["blocked"] or (None if verified else "no verified source")
        cur = conn.execute(
            "INSERT INTO investors (run_id, name, norm_name, investor_type, investor_group, evidence, india_link, "
            "stage, removed_reason) VALUES (?,?,?,?,?,?,?,?,?)",
            (run_id, o["name"], n, itype, discover.GROUP.get(itype), o["evidence"], o["india"],
             "removed" if removed else "verified", removed))
        for f in o["identity"] + o["facts"]:
            conn.execute("INSERT INTO facts (investor_id, field, value, source_url, quote, verified, reason, checked_at) "
                         "VALUES (?,?,?,?,?,?,?,CURRENT_TIMESTAMP)",
                         (cur.lastrowid, f["field"], f["value"], f["url"], f["quote"], int(f["verified"]), f.get("reason")))
    conn.commit()


def _lines(path: str) -> list[str]:
    return [l.strip() for l in Path(path).read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")  # Windows console can't print ₹ otherwise
    ap = argparse.ArgumentParser()
    ap.add_argument("--brief", default="config/brief.txt", help="path to a brief file, or the brief text itself")
    ap.add_argument("--exclusions", default="config/exclusions.txt")
    ap.add_argument("--spec", help="replay a saved brief_spec.json (edit its queries by hand if you like)")
    ap.add_argument("--fast", action="store_true", help="live-demo settings (rules.yaml fast_profile)")
    a = ap.parse_args()
    brief = Path(a.brief).read_text(encoding="utf-8").strip() if Path(a.brief).is_file() else a.brief
    spec = discover.BriefSpec.model_validate_json(Path(a.spec).read_text(encoding="utf-8")) if a.spec else None
    run(brief, _lines(a.exclusions) if Path(a.exclusions).is_file() else [], spec, fast=a.fast)
