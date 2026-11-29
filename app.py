"""Arcadia investor outreach: Streamlit UI.  Run:  streamlit run app.py
The UI only calls the same functions as the CLI (src/*), so every rule and gate is shared."""
import os

import streamlit as st

from src import tracker, voice

st.set_page_config(page_title="Arcadia outreach", page_icon=":material/handshake:", layout="wide")


@st.cache_resource
def call_room() -> tuple[str | None, str]:
    """Start the browser call room once, alongside the app (port 8765)."""
    if not (os.getenv("VAPI_API_KEY") and os.getenv("VAPI_PUBLIC_KEY")):
        return None, "Vapi keys not set in .env"
    try:
        return voice.start_background()
    except Exception as e:  # Vapi unreachable: the rest of the app still works
        return None, f"could not start: {str(e)[:120]}"


conn = tracker.connect()
runs = conn.execute("SELECT id, brief, started_at FROM runs ORDER BY id DESC").fetchall()
if "run_id" not in st.session_state:
    st.session_state.run_id = runs[0]["id"] if runs else None

page = st.navigation(
    [
        st.Page("app_pages/home.py", title="Start here", icon=":material/home:", default=True,
                help="What the system does and your next step."),
        st.Page("app_pages/run.py", title="1 · Find investors", icon=":material/travel_explore:",
                help="Type a brief and an exclusion list, check the search plan, run it."),
        st.Page("app_pages/shortlist.py", title="2 · Review shortlist", icon=":material/leaderboard:",
                help="The best 15, why each scored what it did, and the proof behind every fact."),
        st.Page("app_pages/outreach.py", title="3 · Outreach", icon=":material/mail:",
                help="Read, edit and approve each investor's emails, then send them."),
        st.Page("app_pages/calls.py", title="4 · AI calls", icon=":material/call:",
                help="Start approved AI first calls in the browser and read the transcripts."),
        st.Page("app_pages/tracker.py", title="5 · Tracker", icon=":material/monitoring:",
                help="Stage, interest and next step per investor; audit log; weekly summary; downloads."),
    ],
    position="top",
)

with st.sidebar:
    st.markdown("**Arcadia Credit Partners**")
    st.caption("Investor outreach · Venture Debt Fund I")
    if runs:
        ids = [r["id"] for r in runs]
        labels = {r["id"]: f"Run {r['id']} · {r['started_at'][5:16]} · {r['brief'][:32]}…" for r in runs}
        st.session_state.run_id = st.selectbox(
            "Working on", ids, index=ids.index(st.session_state.run_id) if st.session_state.run_id in ids else 0,
            format_func=labels.get)
    else:
        st.caption("No runs yet. Start one on Run brief.")
    st.divider()
    url, note = call_room()
    st.session_state.call_room_url = url
    st.caption(":material/alternate_email: Test address: " + os.getenv("TEST_EMAIL_ALLOWLIST", "not set"))
    st.caption(":material/mail: " + ("Email via Gmail" if os.getenv("SMTP_APP_PASSWORD") else "Email saved to outputs/outbox"))
    st.caption(":material/call: " + (f"Call room ready ({url})" if url else f"Call room off: {note}"))

st.title(page.title, icon=page.icon)
page.run()
