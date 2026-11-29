import os

import streamlit as st

from src import outreach, tracker, voice
from src.config import ROOT

run_id = st.session_state.get("run_id")
if not run_id:
    st.info("No run yet. Start with step 1, Find investors.")
    st.stop()
conn = tracker.connect()
url = st.session_state.get("call_room_url")
my_phone = os.getenv("TEST_PHONE_ALLOWLIST", "").split(",")[0].strip()
can_ring = bool(os.getenv("VAPI_PHONE_NUMBER_ID") and my_phone)
st.caption(f"Approve a call, then click **Call my phone**: the AI rings **{my_phone or 'your test number'}** and you play "
           "the investor. It says it is an AI, asks interest, cheque size and timeline, and offers a partner meeting. "
           "When you hang up, the tracker updates itself (refresh after about 30 seconds).")
if not can_ring:
    st.info("Phone calls need VAPI_PHONE_NUMBER_ID in .env (see README). Until then, use the browser call.",
            icon=":material/info:")

who = st.session_state.get("reviewer_name", "")
calls = [dict(r) for r in conn.execute(
    "SELECT m.id, m.status, i.id AS inv, i.name, i.investor_type, i.stage, i.interest FROM messages m "
    "JOIN investors i ON i.id=m.investor_id WHERE m.kind='call' AND i.run_id=? ORDER BY i.rank", (run_id,))]
for c in calls:
    with st.container(border=True, horizontal=True, vertical_alignment="center"):
        st.markdown(f"**{c['name']}** · {c['investor_type']} · call **{c['status']}** · "
                    f"{(c['stage'] or '').replace('_', ' ')} · interest {c['interest'] or '-'}")
        if c["status"] == "draft":
            if st.button("Approve call", key=f"a{c['id']}", disabled=not who, icon=":material/check:"):
                outreach.approve(conn, c["id"], who)
                st.rerun()
        elif c["status"] == "approved":
            if can_ring and st.button("Call my phone", key=f"p{c['id']}", type="primary", icon=":material/phone_in_talk:"):
                try:
                    voice.phone_call_and_track(c["id"], my_phone)
                    st.success("Calling your phone now. Pick up and play the investor.")
                except Exception as e:
                    st.error(str(e)[:300], title="Could not place the call")
            if url:
                st.link_button("Browser call", f"{url}/call/{c['id']}", icon=":material/headset_mic:")
if calls and not who:
    st.caption("Type your name on step 3 · Outreach to approve calls.")

with st.form("queue_call"):
    ranked = dict(conn.execute("SELECT id, name FROM investors WHERE run_id=? AND rank IS NOT NULL ORDER BY rank",
                               (run_id,)).fetchall())
    pick = st.selectbox("Plan an AI call for another investor", list(ranked), format_func=ranked.get)
    if st.form_submit_button("Add call", icon=":material/add_call:"):
        outreach.queue_call(conn, pick)
        st.rerun()

st.subheader("Transcripts", icon=":material/description:")
files = sorted((ROOT / "outputs" / f"run_{run_id}" / "calls").glob("*.txt"), reverse=True)
if files:
    f = st.selectbox("Call", files, format_func=lambda p: p.stem)
    with st.container(height=380, border=True):
        st.text(f.read_text(encoding="utf-8"))
else:
    st.caption("No finished calls yet.")

st.page_link("app_pages/tracker.py", label="Next: 5 · Tracker", icon=":material/arrow_forward:")
