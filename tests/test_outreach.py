"""Approval, send gate, follow-up and opt-out rules. Offline: no LLM, no network. Run: python tests/test_outreach.py"""
import json
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import outreach, tracker  # importing loads .env, so test settings are applied AFTER the import

os.environ["TEST_EMAIL_ALLOWLIST"] = "me@test.com"
os.environ.pop("SMTP_USER", None)  # never send real email from tests: force the offline outbox
os.environ.pop("SMTP_APP_PASSWORD", None)
outreach.OUTBOX = Path(tempfile.mkdtemp())


def _setup(exclusions=()):
    conn = tracker.connect(":memory:")
    conn.execute("INSERT INTO runs (id, brief, exclusions) VALUES (1, 'b', ?)", (json.dumps(list(exclusions)),))
    conn.execute("INSERT INTO investors (id, run_id, name, norm_name, investor_type, stage, has_phone, rank) "
                 "VALUES (1, 1, 'Acme Family Office', 'acme family office', 'Family Office', 'drafted', 0, 1)")
    for mid, kind in [(1, "first_email"), (2, "follow_up")]:
        conn.execute("INSERT INTO messages (id, investor_id, kind, subject, body, compliance) VALUES (?,1,?,?,?,?)",
                     (mid, kind, "Arcadia venture debt", "Dear CIO, a short note.", "[]"))
    conn.commit()
    return conn


def _status(conn, mid):
    return conn.execute("SELECT status FROM messages WHERE id=?", (mid,)).fetchone()[0]


def test_nothing_sends_without_approval():
    conn = _setup()
    try:
        outreach.send(conn, 1)
        raise AssertionError("sent without approval")
    except PermissionError:
        pass


def test_failed_checks_cannot_be_approved():
    conn = _setup()
    conn.execute("UPDATE messages SET compliance=? WHERE id=1", (json.dumps(["return_talk: \"returns\""]),))
    try:
        outreach.approve(conn, 1, "me")
        raise AssertionError("approved a non-compliant draft")
    except ValueError:
        pass


def test_approved_sends_to_test_address_only_and_followup_waits():
    conn = _setup()
    outreach.approve(conn, 1, "me")
    outreach.approve(conn, 2, "me")
    assert "written to" in outreach.send(conn, 1)  # no SMTP -> outbox file
    eml = (outreach.OUTBOX / "message_1.eml").read_text()
    assert "To: me@test.com" in eml and "unsubscribe" in eml and "private placement" in eml
    assert "not due" in outreach.why_not_sendable(conn, 2)
    later = outreach._now() + timedelta(days=outreach.O["followup_after_days"] + 1)
    assert outreach.why_not_sendable(conn, 2, now=later) is None


def test_reply_stops_followup_and_optout_is_permanent():
    conn = _setup()
    outreach.approve(conn, 2, "me")
    assert "replied" in outreach.record_reply(conn, 1, "Thanks, interested. Send details.")
    assert _status(conn, 2) == "stopped"
    conn2 = _setup()
    assert "opted out" in outreach.record_reply(conn2, 1, "Please remove me from your list")
    assert _status(conn2, 1) == "stopped" and _status(conn2, 2) == "stopped"
    assert "Acme Family Office" in tracker.do_not_contact_names(conn2)


def test_excluded_org_is_blocked_even_if_approved():
    conn = _setup(exclusions=["Acme"])
    outreach.approve(conn, 1, "me")
    assert "exclusion" in outreach.why_not_sendable(conn, 1)


def test_approved_call_is_never_emailed():
    conn = _setup()
    call_id = outreach.queue_call(conn, 1, "angle")
    outreach.approve(conn, call_id, "me")
    outreach.approve(conn, 1, "me")
    try:
        outreach.send(conn, call_id)
        raise AssertionError("a call was sent as an email")
    except PermissionError:
        pass
    outreach.send_due(conn, 1, log=lambda _: None)  # bulk send: email 1 goes, the call stays approved
    assert _status(conn, 1) == "sent" and _status(conn, call_id) == "approved"


def test_draft_checks():
    allowed = "₹25 Cr minimum ₹10–75 Cr 24–36 month 20 committed INR 50 crore"
    assert outreach.check_draft("Hi", "Dear CIO, ₹25 Cr minimum, 24-36 month loans. A 20-minute call?", allowed, 160) == []
    issues = outreach.check_draft("Hi", "Dear CIO, we target 14% IRR since 2015.", allowed, 160)
    assert any("return" in i for i in issues) and any("2015" in i for i in issues)
    assert any("link" in i for i in outreach.check_draft("Hi", "See www.x.com", allowed, 160))


def test_channel_rules():
    fo = {"investor_type": "Family Office", "has_phone": 1}
    assert outreach.choose_channel(fo)[0] == "call_first"
    assert outreach.choose_channel(fo | {"has_phone": 0})[0] == "email_first"
    assert outreach.choose_channel({"investor_type": "Insurance Company", "has_phone": 1})[0] == "email_first"


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
