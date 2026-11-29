"""SQLite store. One file, five tables. `events` is the audit log of every decision and contact."""
import json
import sqlite3

from src.config import ROOT
from src.safety import norm_org

DB_PATH = ROOT / "arcadia.sqlite"

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY, brief TEXT, exclusions TEXT, started_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS investors (
  id INTEGER PRIMARY KEY, run_id INTEGER, name TEXT, norm_name TEXT, investor_type TEXT, investor_group TEXT,
  evidence TEXT,                            -- best verified evidence: commitment_to_a_fund / own_mandate_or_platform
  india_link TEXT,                          -- india_based / invests_in_india / none_stated
  stage TEXT DEFAULT 'discovered',          -- discovered/verified/ranked/drafted/approved/contacted/replied/meeting_set/do_not_contact/removed
  interest TEXT,                            -- hot/warm/cold/do_not_contact
  enriched INTEGER DEFAULT 0, website TEXT, active INTEGER, org_kind TEXT, location TEXT,
  contact_email TEXT, contact_page TEXT, has_phone INTEGER,
  score REAL, score_reasons TEXT, gate_reason TEXT, rank INTEGER, channel TEXT, channel_reason TEXT, angle TEXT,
  call_summary TEXT, next_step TEXT, removed_reason TEXT
);
CREATE TABLE IF NOT EXISTS facts (          -- every recorded fact carries its own source
  id INTEGER PRIMARY KEY, investor_id INTEGER, field TEXT, value TEXT, source_url TEXT, quote TEXT,
  verified INTEGER DEFAULT 0, reason TEXT, checked_at TEXT   -- reason = why verified or not
);
CREATE TABLE IF NOT EXISTS sources (        -- every page we read, and how it loaded
  id INTEGER PRIMARY KEY, run_id INTEGER, url TEXT, status TEXT, fetched_via TEXT, chars INTEGER,
  page_date TEXT, injection_flag TEXT, checked_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY, investor_id INTEGER, kind TEXT,  -- first_email/follow_up/call
  subject TEXT, body TEXT, compliance TEXT,    -- compliance = JSON list of check issues; empty = clean
  intended_to TEXT,                         -- the org's published contact (never actually used: sends go to the test address)
  status TEXT DEFAULT 'draft',              -- draft/approved/rejected/sent/stopped
  approved_by TEXT, approved_at TEXT, sent_at TEXT
);
CREATE TABLE IF NOT EXISTS do_not_contact (  -- permanent across runs and briefs
  norm_name TEXT PRIMARY KEY, name TEXT, reason TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, at TEXT DEFAULT CURRENT_TIMESTAMP, investor_id INTEGER, action TEXT, detail TEXT
);
"""


def connect(path=DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False, timeout=30)  # wait, don't fail, if another writer is busy
    conn.execute("PRAGMA journal_mode=WAL")  # the UI can read while a pipeline run writes
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def log(conn, action: str, detail: str = "", investor_id: int | None = None) -> None:
    conn.execute("INSERT INTO events (investor_id, action, detail) VALUES (?, ?, ?)", (investor_id, action, detail))
    conn.commit()


def opt_out(conn, name: str, reason: str) -> None:
    """Permanently mark an org do-not-contact, stop its pending messages, and log it."""
    n = norm_org(name)
    conn.execute("INSERT OR IGNORE INTO do_not_contact (norm_name, name, reason) VALUES (?, ?, ?)", (n, name, reason))
    ids = [r["id"] for r in conn.execute("SELECT id FROM investors WHERE norm_name = ?", (n,))]
    for i in ids:
        conn.execute("UPDATE investors SET stage='do_not_contact', interest='do_not_contact' WHERE id=?", (i,))
        conn.execute("UPDATE messages SET status='stopped' WHERE investor_id=? AND status IN ('draft','approved')", (i,))
    conn.commit()
    log(conn, "opt_out", f"{name}: {reason}")


def do_not_contact_names(conn) -> set[str]:
    return {r["name"] for r in conn.execute("SELECT name FROM do_not_contact")}


# ---------------- Exports (the deliverable CSVs) ----------------
def _csv(path, rows: list[dict]) -> None:
    import csv
    if rows:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig so Excel shows ₹ correctly
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)


def export(conn, run_id: int, out) -> None:
    """investors.csv: every org found (verified facts only, else 'missing'). ranked_top15.csv: the shortlist with reasons.
    facts.csv: every fact with its source link and quote. sources.csv: every page read."""
    import json

    from src.config import RULES
    from src.score import amounts_cr

    def org_row(inv) -> dict:
        facts = conn.execute("SELECT * FROM facts WHERE investor_id=? AND verified=1", (inv["id"],)).fetchall()
        pick = lambda field: next((f["value"] for f in facts if f["field"] == field), None)
        evidence = next((f["quote"] for f in facts if f["field"] == "identity"), None)
        cheque = pick("cheque_size_signal")
        cr = max(amounts_cr(cheque or ""), default=0)
        return {
            "rank": inv["rank"] or "", "name": inv["name"], "investor_type": inv["investor_type"],
            "group": inv["investor_group"], "score": inv["score"] if inv["score"] is not None else "",
            "status": inv["stage"], "why_not_ranked": inv["removed_reason"] or inv["gate_reason"] or "",
            "location": inv["location"] or pick("location") or "missing",
            "alternatives_track_record": pick("alternatives_track_record") or evidence or "missing",
            "likely_cheque_size": f"{cheque} (~₹{cr:,.0f} Cr)" if cr else (cheque or "missing"),
            "role_to_approach (suggested by type)": RULES["approach_roles"].get(inv["investor_type"], "missing"),
            "website": inv["website"] or "missing", "contact_email": inv["contact_email"] or "missing",
            "contact_page": inv["contact_page"] or "missing",
            "score_reasons": " | ".join(json.loads(inv["score_reasons"])) if inv["score_reasons"] else "",
            "sources": " ".join(sorted({f["source_url"] for f in facts if f["field"] == "identity"})),
        }

    invs = conn.execute("SELECT * FROM investors WHERE run_id=? ORDER BY rank IS NULL, rank, score DESC, name",
                        (run_id,)).fetchall()
    _csv(out / "investors.csv", [org_row(i) for i in invs])
    _csv(out / "ranked_top15.csv", [org_row(i) for i in invs if i["rank"]])
    _csv(out / "facts.csv", [dict(r) for r in conn.execute(
        "SELECT i.name AS investor, f.field, f.value, f.verified, f.source_url, f.quote FROM facts f "
        "JOIN investors i ON i.id=f.investor_id WHERE i.run_id=?", (run_id,))])
    from src.outreach import full_text
    _csv(out / "outreach_plan.csv", [dict(r) for r in conn.execute(
        "SELECT rank, name, investor_type, channel AS channel_first, channel_reason AS why_this_channel, angle, "
        "stage, interest, next_step, call_summary FROM investors WHERE run_id=? AND rank IS NOT NULL ORDER BY rank", (run_id,))])
    _csv(out / "email_drafts.csv", [dict(r) | {"full_text_as_sent": full_text(r["body"])} for r in conn.execute(
        "SELECT i.rank, i.name, m.id AS message_id, m.kind, m.status, m.subject, m.body, m.compliance AS check_issues, "
        "m.intended_to, m.approved_by, m.approved_at, m.sent_at FROM messages m JOIN investors i ON i.id=m.investor_id "
        "WHERE i.run_id=? ORDER BY i.rank, m.kind DESC", (run_id,))])
    _csv(out / "sources.csv", [dict(r) for r in conn.execute("SELECT * FROM sources WHERE run_id=?", (run_id,))])


# ---------------- Weekly partner summary (optional brief item) ----------------
def weekly_summary(conn, run_id: int) -> str:
    """Counts are plain code; the LLM only writes the short narrative from those rows."""
    from datetime import date
    from pydantic import BaseModel

    from src import llm

    class Note(BaseModel):
        headline: str
        highlights: list[str]
        risks: list[str]
        next_week: list[str]

    rows = [dict(r) for r in conn.execute(
        "SELECT rank, name, investor_type, channel, stage, interest, next_step, call_summary FROM investors "
        "WHERE run_id=? AND rank IS NOT NULL ORDER BY rank", (run_id,))]
    stages, interest = {}, {}
    for r in rows:
        stages[r["stage"]] = stages.get(r["stage"], 0) + 1
        interest[r["interest"] or "not yet"] = interest.get(r["interest"] or "not yet", 0) + 1
    week = {a: n for a, n in conn.execute(
        "SELECT action, COUNT(*) FROM events WHERE at >= datetime('now','-7 days') AND action IN "
        "('sent','call_analysed','reply','opt_out','approved') GROUP BY action")}
    note = llm.call("You write a short weekly investor-pipeline note for the partners of a fund. Use only the data given. "
                    "Never mention returns. Highlights and risks: at most 4 bullets each; name organisations, never people.",
                    json.dumps({"investors": rows, "stage_counts": stages, "interest_counts": interest,
                                "activity_last_7_days": week}, default=str), Note)
    table = "\n".join(f"| {k} | {v} |" for k, v in sorted(stages.items()))
    return (f"## Weekly pipeline summary, {date.today():%d %b %Y}\n\n**{note.headline}**\n\n"
            f"| Stage | Investors |\n|---|---|\n{table}\n\n"
            "Interest: " + ", ".join(f"{k} {v}" for k, v in sorted(interest.items())) + "\n\n"
            f"Activity in the last 7 days: " + (", ".join(f"{k} {v}" for k, v in week.items()) or "none") + "\n\n"
            "### Highlights\n" + "\n".join(f"- {h}" for h in note.highlights) +
            "\n\n### Risks\n" + "\n".join(f"- {h}" for h in note.risks) +
            "\n\n### Next week\n" + "\n".join(f"- {h}" for h in note.next_week) + "\n")
