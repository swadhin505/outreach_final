"""Phase 3: message + channel (plain-code playbook), Email Writer (LLM), checks, approval queue, send gate, replies.
CLI:
  python -m src.outreach draft --run 1        # channel + angle + 2 drafts for each of the top 15
  python -m src.outreach queue --run 1        # what is waiting for a human
  python -m src.outreach approve 12 --by "your name"
  python -m src.outreach send --run 1         # sends approved first emails + DUE follow-ups (test address only)
  python -m src.outreach reply 7 "Please remove me"   # record a reply by hand (or: inbox)
  python -m src.outreach inbox                # read replies from your own Gmail inbox (IMAP)"""
import json
import os
import re
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from pydantic import BaseModel, Field

from src import llm, tracker
from src.config import FUND, ROOT, RULES
from src.safety import assert_test_recipient, blocked_reason, compliance_issues

O = RULES["outreach"]
OUTBOX = ROOT / "outputs" / "outbox"
_NUM = re.compile(r"\d+(?:[.,]\d+)*")
_OPT_OUT = re.compile(O["opt_out_pattern"], re.I)


# ---------------- 1. Channel + angle: plain code from the playbook ----------------
def choose_channel(inv: dict) -> tuple[str, str, str]:
    """(channel, reason, angle). Deterministic: playbook row for the type, call needs a published business phone."""
    row = O["playbook"][inv["investor_type"]]
    channel, why = row["channel"], row["why"]
    if channel == "call" and not inv["has_phone"]:
        channel, why = "email", why + " But no published business phone, so email first."
    return f"{channel}_first", why, row["angle"]


# ---------------- 2. Email Writer (LLM) ----------------
class Drafts(BaseModel):
    first_subject: str
    first_body: str = Field(description="First email body: salutation to the role, no signature, no footer")
    followup_subject: str
    followup_body: str = Field(description="Short follow-up body: salutation to the role, no signature, no footer")
    personal_hook: str = Field(description="The verified fact about this investor that the first email refers to")


FUND_FACTS = "\n".join(f"- {k}: {v}" for k, v in FUND.items())
_WRITER = f"""You are a senior person on the investor relations team at Arcadia Credit Partners in New Delhi, writing a
first email to someone you have never met at an investor organisation. Write the way a thoughtful, experienced Indian
fund-raiser actually writes to a peer: warm, polite, direct and human. It should read like one person wrote it to one
other person, not like a template or a brochure. Plain text.

FUND FACTS (the ONLY facts about the fund you may use):
{FUND_FACTS}

WHO YOU ARE WRITING TO changes the message (use the angle you are given):
- Institutions (DFIs, fund-of-funds, banks, insurers, pension funds, treasuries, global investors): respectful and
  precise; show you understand their mandate; make it easy to pass to the right colleague or committee.
- Family offices: personal and relaxed; it is a conversation between people; no committee language.
- Wealth managers, private banks, multi-family offices: talk about THEIR CLIENTS and their alternatives shelf, not
  about them investing their own money.

FIRST EMAIL: 80 to 130 words, three short paragraphs.
1. Why them: one or two sentences on something real they have done (from the verified facts, in your own words),
   and why that made you think of them. Talk about the asset class; do not name other fund managers or their funds.
2. The fund: one or two sentences, only the 2 or 3 facts that matter most to THIS reader. Never list every fact.
   Do not mention private placement (the footer covers it).
3. The ask: a 20-minute call with one of our partners, offered gently, with the fund presentation sent first if they prefer.
Subject: 4 to 8 words, about them, natural (e.g. "Venture debt for your clients' alternatives shelf").
Start with "Dear <role>," (the role given; never a person's name). End with "Kind regards," (signature added later).

FOLLOW-UP: 35 to 70 words, two or three sentences, subject "Re: <first subject>". Sound like a real person gently
picking the thread back up a few days later: acknowledge they are busy, add ONE useful point the first email did not
make (loan size, tenor or sector focus, whichever suits them), and make replying easy (a time that suits, or the right
colleague). Vary the wording; never open with "One detail".

STYLE: first person ("I", "we") is fine; contractions are fine; one idea per sentence; simple words.
Never use: "I hope this finds you well", "I am writing to", "reach out", "may be relevant", "prompted us",
"in light of", "just following up", "circling back", "touch base", "exciting", "opportunity", "leverage", "synergy",
"first filter", "One detail".

Two examples of the tone (different investors; never copy their wording):

  Dear Chief Investment Officer,

  I noticed your family office has been backing Indian private credit funds, so I thought venture debt might be
  worth a conversation.

  Arcadia Venture Debt Fund I lends ₹10-75 Cr to VC-backed startups from Series A to Series C, mostly in SaaS,
  fintech and healthcare. It gives you exposure to the startup ecosystem through loans rather than equity.

  Would you be open to a 20-minute call with one of our partners in the next few weeks? Happy to send the fund
  presentation beforehand.

  Kind regards,

  Dear Head of Alternatives,

  I know your team is busy, so I'll keep this short. In case it helps your clients, the fund's loans run on
  24-36 month terms. If a quick call would be useful, just send a time that suits, or point me to the right
  person on your team.

  Kind regards,

NEVER: returns, yields, IRR, interest rates, percentages, performance, the manager's track record, other investors in the
fund, guarantees, safety, investment advice, invented facts, dates or numbers, links, exclamation marks, or a
signature / disclaimer / unsubscribe line (added automatically)."""


def _verified_facts(conn, inv_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT field, value, quote FROM facts WHERE investor_id=? AND verified=1", (inv_id,))]


def _write(inv: dict, facts: list[dict], angle: str, role: str, feedback: str = "") -> Drafts:
    lines = "\n".join(f"- ({f['field']}) {f['quote']}" for f in facts[:6])
    user = (f"Investor: {inv['name']} ({inv['investor_type']}, {inv['location'] or 'location unknown'})\n"
            f"Role to address: {role}\nAngle: {angle}\nVerified facts about the investor:\n{lines}")
    if feedback:
        user += f"\n\nYour previous draft failed these checks, fix them: {feedback}"
    return llm.call(_WRITER, user, Drafts, smart=True, model=O.get("writer_model"))  # rules.yaml; else OPENAI_MODEL_SMART


# ---------------- 3. Checks (plain code) ----------------
def full_text(body: str) -> str:
    """What actually gets sent: LLM body + fixed signature + fixed footer."""
    return f"{body.strip()}\n\n{O['signature']}\n\n{O['footer']}"


def check_draft(subject: str, body: str, allowed_text: str, max_words: int) -> list[str]:
    """Issues that block approval. allowed_text = fund facts + this investor's verified facts."""
    text = f"{subject}\n{body}"
    issues = compliance_issues(text)
    allowed = {n.replace(",", "") for n in _NUM.findall(allowed_text)}
    if extra := sorted({n.replace(",", "") for n in _NUM.findall(text)} - allowed):
        issues.append(f"numbers not in fund facts or verified investor facts: {extra}")
    if len(body.split()) > max_words:
        issues.append(f"too long: {len(body.split())} words > {max_words}")
    if re.search(r"https?://|www\.", text):
        issues.append("contains a link")
    return issues


# ---------------- 4. Draft for the top N ----------------
def _allowed_text(conn, inv_id: int) -> str:
    """Numbers an email may contain: fund facts, this investor's verified facts, and our own '20-minute call'."""
    return " ".join(str(v) for v in FUND.values()) + " 20 " + " ".join(
        f"{f['value']} {f['quote']}" for f in _verified_facts(conn, inv_id))


def draft_all(conn, run_id: int, log=print) -> None:
    for inv in [dict(r) for r in conn.execute("SELECT * FROM investors WHERE run_id=? AND rank IS NOT NULL ORDER BY rank", (run_id,))]:
        if not conn.execute("SELECT 1 FROM messages WHERE investor_id=?", (inv["id"],)).fetchone():  # skip if drafted
            draft_one(conn, inv, log)


def redraft(conn, investor_id: int) -> None:
    """Throw away this investor's unsent email drafts and let the Email Writer try again (needs re-approval)."""
    if conn.execute("SELECT 1 FROM messages WHERE investor_id=? AND kind!='call' AND status='sent'", (investor_id,)).fetchone():
        raise ValueError("an email was already sent to this investor; edit the follow-up by hand instead")
    conn.execute("DELETE FROM messages WHERE investor_id=? AND kind!='call'", (investor_id,))
    draft_one(conn, dict(conn.execute("SELECT * FROM investors WHERE id=?", (investor_id,)).fetchone()))


def draft_one(conn, inv: dict, log=print) -> None:
    """Channel + angle from the playbook, two drafts from the Email Writer, code checks with one retry."""
    channel, why, angle = choose_channel(inv)
    role = RULES["approach_roles"][inv["investor_type"]].split(" / ")[0]  # greet one role: "Dear Chief Investment Officer,"
    facts = _verified_facts(conn, inv["id"])
    allowed = _allowed_text(conn, inv["id"])
    d, feedback = None, ""
    for _ in range(2):  # one retry with the failed checks as feedback
        d = _write(inv, facts, angle, role, feedback)
        i1 = check_draft(d.first_subject, d.first_body, allowed, O["max_words"]["first_email"])
        i2 = check_draft(d.followup_subject, d.followup_body, allowed, O["max_words"]["follow_up"])
        if not (i1 or i2):
            break
        feedback = "; ".join(i1 + i2)
    to = inv["contact_email"] or inv["contact_page"] or "missing"
    for kind, subj, body, issues in [("first_email", d.first_subject, d.first_body, i1),
                                     ("follow_up", d.followup_subject, d.followup_body, i2)]:
        conn.execute("INSERT INTO messages (investor_id, kind, subject, body, compliance, intended_to) "
                     "VALUES (?,?,?,?,?,?)", (inv["id"], kind, subj, body, json.dumps(issues), to))
    if channel == "call_first":
        queue_call(conn, inv["id"], angle)
    step = "AI first call, then email" if channel == "call_first" else "Send first email"
    conn.execute("UPDATE investors SET channel=?, channel_reason=?, angle=?, next_step=?, stage=CASE WHEN stage IN "
                 "('verified','ranked','drafted','approved') THEN 'drafted' ELSE stage END WHERE id=?",  # a redraft never undoes a call
                 (channel, why, angle, f"Awaiting human approval. Then: {step}", inv["id"]))
    tracker.log(conn, "drafted", f"{channel}; hook: {d.personal_hook[:120]}; issues: {i1 + i2}", inv["id"])
    log(f"  {inv['rank']:>2}. {inv['name']}: {channel} | {'CLEAN' if not (i1 or i2) else 'BLOCKED: ' + '; '.join(i1 + i2)}")
    conn.commit()


def queue_call(conn, investor_id: int, angle: str | None = None) -> int:
    """A call is contact too: it waits in the same approval queue as emails (kind='call')."""
    if row := conn.execute("SELECT id FROM messages WHERE investor_id=? AND kind='call' AND status IN ('draft','approved')",
                           (investor_id,)).fetchone():
        return row["id"]
    angle = angle or conn.execute("SELECT angle FROM investors WHERE id=?", (investor_id,)).fetchone()["angle"] or ""
    cur = conn.execute("INSERT INTO messages (investor_id, kind, subject, body, compliance) VALUES (?, 'call', ?, ?, '[]')",
                       (investor_id, "AI first call (3-5 min)", f"Angle: {angle}"))
    conn.commit()
    tracker.log(conn, "call_queued", f"message {cur.lastrowid}", investor_id)
    return cur.lastrowid


# ---------------- 5. Human approval ----------------
def approve(conn, msg_id: int, by: str) -> None:
    m = conn.execute("SELECT * FROM messages WHERE id=?", (msg_id,)).fetchone()
    if m is None or m["status"] != "draft":
        raise ValueError(f"message {msg_id} is not a draft")
    if json.loads(m["compliance"] or "[]"):
        raise ValueError(f"message {msg_id} failed checks; edit it first: {m['compliance']}")
    conn.execute("UPDATE messages SET status='approved', approved_by=?, approved_at=CURRENT_TIMESTAMP WHERE id=?", (by, msg_id))
    conn.execute("UPDATE investors SET stage='approved' WHERE id=? AND stage='drafted'", (m["investor_id"],))
    conn.commit()
    tracker.log(conn, "approved", f"message {msg_id} by {by}", m["investor_id"])


def reject(conn, msg_id: int, by: str) -> None:
    conn.execute("UPDATE messages SET status='rejected' WHERE id=? AND status IN ('draft','approved')", (msg_id,))
    conn.commit()
    tracker.log(conn, "rejected", f"message {msg_id} by {by}")


def edit(conn, msg_id: int, subject: str, body: str) -> list[str]:
    """Human edit: re-checked, and goes back to draft (needs approval again)."""
    m = conn.execute("SELECT m.*, i.id AS inv FROM messages m JOIN investors i ON i.id=m.investor_id WHERE m.id=?",
                     (msg_id,)).fetchone()
    issues = check_draft(subject, body, _allowed_text(conn, m["inv"]), O["max_words"][m["kind"] if m["kind"] == "follow_up" else "first_email"])
    conn.execute("UPDATE messages SET subject=?, body=?, compliance=?, status='draft', approved_by=NULL, approved_at=NULL "
                 "WHERE id=?", (subject, body, json.dumps(issues), msg_id))
    conn.commit()
    tracker.log(conn, "edited", f"message {msg_id}; issues: {issues}", m["inv"])
    return issues


# ---------------- 6. The send gate: the ONLY place an email leaves the system ----------------
def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def why_not_sendable(conn, msg_id: int, now: datetime | None = None) -> str | None:
    m = conn.execute("SELECT * FROM messages WHERE id=?", (msg_id,)).fetchone()
    inv = conn.execute("SELECT * FROM investors WHERE id=?", (m["investor_id"],)).fetchone()
    run = conn.execute("SELECT exclusions FROM runs WHERE id=?", (inv["run_id"],)).fetchone()
    if m["status"] != "approved":
        return f"not approved (status: {m['status']})"
    if reason := blocked_reason(inv["name"], json.loads(run["exclusions"] or "[]"), tracker.do_not_contact_names(conn)):
        return f"blocked: {reason}"
    if inv["stage"] in ("replied", "meeting_set", "do_not_contact"):
        return f"investor already {inv['stage']}"
    if issues := compliance_issues(f"{m['subject']}\n{m['body']}"):  # re-check at send time
        return f"compliance: {issues}"
    if m["kind"] == "follow_up":
        first = conn.execute("SELECT sent_at FROM messages WHERE investor_id=? AND kind='first_email' AND status='sent'",
                             (inv["id"],)).fetchone()
        if not first:
            return "first email not sent yet"
        due = datetime.fromisoformat(first["sent_at"]) + timedelta(days=O["followup_after_days"])
        if (now or _now()) < due:
            return f"follow-up not due until {due:%Y-%m-%d %H:%M} UTC"
    return None


def send(conn, msg_id: int) -> str:
    if conn.execute("SELECT kind FROM messages WHERE id=?", (msg_id,)).fetchone()["kind"] == "call":
        raise PermissionError(f"message {msg_id} is a call: start it from the AI calls page, it is never emailed")
    if reason := why_not_sendable(conn, msg_id):
        raise PermissionError(f"message {msg_id}: {reason}")
    m = conn.execute("SELECT m.*, i.name FROM messages m JOIN investors i ON i.id=m.investor_id WHERE m.id=?",
                     (msg_id,)).fetchone()
    to = next(a.strip() for a in os.getenv("TEST_EMAIL_ALLOWLIST", "").split(",") if a.strip())
    assert_test_recipient(to)  # hard stop: only ever the developer's own address
    msg = EmailMessage()
    msg["Subject"] = f"[TEST for {m['name']}] {m['subject']} [ref A{m['investor_id']}]"
    msg["From"] = f"Arcadia Credit Partners - Investor Relations <{os.getenv('SMTP_USER') or 'arcadia-demo@localhost'}>"
    msg["To"] = to
    msg["X-Intended-Recipient"] = m["intended_to"] or "missing"
    msg.set_content(full_text(m["body"]))
    if os.getenv("SMTP_USER") and os.getenv("SMTP_APP_PASSWORD"):
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
            s.login(os.environ["SMTP_USER"], os.environ["SMTP_APP_PASSWORD"])
            s.send_message(msg)
        how = f"emailed to {to}"
    else:
        OUTBOX.mkdir(parents=True, exist_ok=True)
        path = OUTBOX / f"message_{msg_id}.eml"
        path.write_bytes(bytes(msg))
        how = f"no SMTP set, written to {path.name}"
    conn.execute("UPDATE messages SET status='sent', sent_at=? WHERE id=?", (_now().isoformat(" ", "seconds"), msg_id))
    conn.execute("UPDATE investors SET stage='contacted', next_step=? WHERE id=?",
                 ("Wait for reply; follow-up when due" if m["kind"] == "first_email" else "Wait for reply", m["investor_id"]))
    conn.commit()
    tracker.log(conn, "sent", f"message {msg_id} ({m['kind']}): {how}", m["investor_id"])
    return how


def send_due(conn, run_id: int, log=print) -> None:
    """Send every approved message that passes the gate; report why the others wait."""
    for m in conn.execute("SELECT m.id, m.kind, i.name FROM messages m JOIN investors i ON i.id=m.investor_id "
                          "WHERE i.run_id=? AND m.status='approved' AND m.kind!='call' ORDER BY m.kind DESC, m.id", (run_id,)).fetchall():
        reason = why_not_sendable(conn, m["id"])
        log(f"  {m['name']} {m['kind']}: " + (send(conn, m["id"]) if not reason else f"waiting ({reason})"))


# ---------------- 7. Replies and opt-outs (plain-code rules) ----------------
def record_reply(conn, investor_id: int, text: str) -> str:
    """Any reply stops follow-ups. An opt-out reply = permanent do-not-contact."""
    inv = conn.execute("SELECT name FROM investors WHERE id=?", (investor_id,)).fetchone()
    if _OPT_OUT.search(text):
        tracker.opt_out(conn, inv["name"], f"email reply: {text[:80]}")
        return "opted out: do not contact, all pending messages stopped"
    conn.execute("UPDATE messages SET status='stopped' WHERE investor_id=? AND kind='follow_up' AND status IN ('draft','approved')",
                 (investor_id,))
    conn.execute("UPDATE investors SET stage='replied', interest=COALESCE(interest,'warm'), "
                 "next_step='Partner to respond to the reply personally' WHERE id=?", (investor_id,))
    conn.commit()
    tracker.log(conn, "reply", text[:200], investor_id)
    return "replied: follow-up stopped, partner to respond"


def check_inbox(conn, log=print) -> None:
    """Read unread replies in the developer's own Gmail and route them by their [ref A<id>] tag."""
    import email
    import imaplib
    from email.policy import default

    with imaplib.IMAP4_SSL("imap.gmail.com") as box:
        box.login(os.environ["SMTP_USER"], os.environ["SMTP_APP_PASSWORD"])
        box.select("INBOX")
        _, ids = box.search(None, '(UNSEEN SUBJECT "[ref A")')
        for num in ids[0].split():
            _, data = box.fetch(num, "(RFC822)")
            msg = email.message_from_bytes(data[0][1], policy=default)
            ref = re.search(r"\[ref A(\d+)\]", msg["Subject"] or "")
            if not ref or not (msg["Subject"] or "").lower().startswith("re:"):
                continue
            part = msg.get_body(preferencelist=("plain",))
            text = (part.get_content() if part else "").split("\nOn ")[0]  # drop the quoted original
            log(f"  reply for investor {ref.group(1)}: {record_reply(conn, int(ref.group(1)), text)}")


if __name__ == "__main__":
    import argparse
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["draft", "queue", "approve", "send", "reply", "inbox"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("text", nargs="?")
    ap.add_argument("--run", type=int, default=1)
    ap.add_argument("--by", default="reviewer")
    a = ap.parse_args()
    conn = tracker.connect()
    if a.cmd == "draft":
        draft_all(conn, a.run)
        tracker.export(conn, a.run, ROOT / "outputs" / f"run_{a.run}")
        print(f"LLM cost: ${llm.COST['usd']:.3f}")
    elif a.cmd == "queue":
        for m in conn.execute("SELECT m.*, i.name, i.channel FROM messages m JOIN investors i ON i.id=m.investor_id "
                              "WHERE i.run_id=? ORDER BY i.rank, m.kind DESC", (a.run,)):
            print(f"[{m['id']}] {m['status']:<9} {m['kind']:<11} {m['name']} ({m['channel']}) | {m['subject']}"
                  + (f" | ISSUES {m['compliance']}" if json.loads(m["compliance"] or "[]") else ""))
    elif a.cmd == "approve":
        approve(conn, int(a.arg), a.by)
        print("approved", a.arg)
    elif a.cmd == "send":
        send_due(conn, a.run)
    elif a.cmd == "reply":
        print(record_reply(conn, int(a.arg), a.text or ""))
    elif a.cmd == "inbox":
        check_inbox(conn)
