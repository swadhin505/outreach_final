"""Voice agent rules. Offline: no Vapi, no LLM. Run: python tests/test_voice.py"""
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import outreach, tracker, voice
from src.safety import mask_names


def test_disclosure_and_permission_are_fixed_text():
    first = voice.assistant_config()["firstMessage"]
    assert "AI assistant" in first and "Arcadia" in first and first.strip().endswith("?")


def test_prompt_has_only_fund_facts_and_the_returns_rule():
    p = voice.system_prompt()
    for must in ["2,000 crore rupees", "25 crore rupees", "10 to 75 crore rupees", "Series A", "private placement",
                 "not able to discuss returns", "AI assistant", "{{org_name}}", "{{slots}}"]:
        assert must.lower() in p.lower(), must


def test_meeting_slots_are_working_days_ist():
    slots = voice.meeting_slots(datetime(2026, 11, 27, 18, 0, tzinfo=voice.IST))  # a Friday evening
    assert slots[0].startswith("Monday 30 November") and len(slots) == 6
    assert not any(d in " ".join(slots) for d in ["Saturday", "Sunday"])


def test_call_checks():
    good = [("AI", "Hello, this is an AI assistant calling on behalf of Arcadia."),
            ("Investor", "What returns do you target?"),
            ("AI", "I'm not able to discuss returns or terms; a partner can take you through that.")]
    assert voice.check_call(good) == []
    bad = good + [("AI", "We usually target returns of around 14 percent and it is risk-free.")]
    issues = voice.check_call(bad)
    assert any("returns_figure" in i for i in issues) and any("promise" in i for i in issues)
    assert voice.check_call([("AI", "Hi, Arcadia here.")])  # no disclosure -> flagged


def test_names_masked_before_analysis():
    assert "Rahul" not in mask_names("Hi, I'm Rahul Sharma, CIO here.")
    assert mask_names("I'm not sure yet.") == "I'm not sure yet."


def _db():
    conn = tracker.connect(":memory:")
    conn.execute("INSERT INTO runs (id, brief, exclusions) VALUES (1, 'b', '[]')")
    conn.execute("INSERT INTO investors (id, run_id, name, norm_name, investor_type, stage, angle) "
                 "VALUES (1, 1, 'Acme Family Office', 'acme family office', 'Family Office', 'drafted', 'x')")
    conn.commit()
    return conn


def _analysis(**kw):
    base = dict(agreed_to_continue=True, interest="warm", cheque_size="25 crore", timeline="Q1", meeting_agreed=False,
                meeting_time="", opted_out=False, questions_for_partner=[], summary="s", next_step="email deck")
    return voice.CallAnalysis(**(base | kw))


def test_call_needs_approval_and_rules_override_llm():
    conn = _db()
    mid = outreach.queue_call(conn, 1)
    assert "not approved" in outreach.why_not_sendable(conn, mid)
    outreach.approve(conn, mid, "me")
    assert outreach.why_not_sendable(conn, mid) is None
    r = voice.apply_analysis(conn, 1, mid, _analysis(meeting_agreed=True, meeting_time="Monday 11 AM", interest="warm"), [])
    assert r["interest"] == "hot" and r["stage"] == "meeting_set"
    conn2 = _db()
    r2 = voice.apply_analysis(conn2, 1, None, _analysis(opted_out=True, interest="cold"), [])
    assert r2["stage"] == "do_not_contact" and "Acme Family Office" in tracker.do_not_contact_names(conn2)


def test_silent_call_is_no_response_not_cold():
    conn = _db()
    mid = outreach.queue_call(conn, 1)
    outreach.approve(conn, mid, "me")
    real_fetch = voice.fetch_call
    voice.fetch_call = lambda call_id: {"status": "ended", "artifact": {"messages": [
        {"role": "bot", "message": "Hello. This is an AI calling on behalf of Arcadia."}]}}
    try:
        r = voice.analyse_call(conn, "fake", 1, mid)  # must not reach the LLM
    finally:
        voice.fetch_call = real_fetch
    assert "dropped" in r["result"]
    assert outreach.why_not_sendable(conn, mid) is None  # still approved: can retry
    assert conn.execute("SELECT interest FROM investors WHERE id=1").fetchone()[0] is None


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
