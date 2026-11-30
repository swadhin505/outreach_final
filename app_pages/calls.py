"""AI calls: pick an approved call (the one you just approved is pre-selected), start it, read the transcript."""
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
who = st.session_state.get("reviewer_name", "")

calls = {r["id"]: dict(r) for r in conn.execute(
    "SELECT m.id, m.status, i.id AS inv, i.name, i.investor_type, i.angle, i.stage, i.interest, i.next_step, i.call_summary "
    "FROM messages m JOIN investors i ON i.id=m.investor_id WHERE m.kind='call' AND i.run_id=? "
    "ORDER BY m.status='approved' DESC, i.rank", (run_id,))}
if not calls:
    st.info("No AI calls planned yet. On 3 · Outreach, pick an investor and click Approve call.")
    st.stop()

ids = list(calls)
want = st.session_state.pop("call_msg", None)
status = {"draft": "waiting for approval", "approved": "ready to call", "sent": "done", "stopped": "stopped",
          "rejected": "rejected"}
cid = st.selectbox("Call", ids, index=ids.index(want) if want in ids else 0, key="call_pick",
                   format_func=lambda i: f"{calls[i]['name']}  ·  {status[calls[i]['status']]}")
c = calls[cid]

with st.container(border=True):
    st.subheader(c["name"])
    st.caption(f"{c['investor_type']} · angle: {c['angle'] or '-'}")
    if c["status"] == "draft":
        if not who:
            who = st.text_input("Your name (recorded on the approval)").strip()
        if st.button("Approve call", type="primary", icon=":material/check:", disabled=not who):
            outreach.approve(conn, cid, who)
            st.session_state.call_msg = cid
            st.rerun()
    elif c["status"] == "approved":
        st.markdown("1. Click **Start browser call** (opens a new tab).  \n"
                    "2. Click **Test microphone**: the green bar should move when you speak.  \n"
                    "3. Click **Start call** and play the investor. The AI says it is an AI and asks permission first.  \n"
                    "4. Click **End call**. This page updates by itself with the summary and transcript.")
        with st.container(horizontal=True):
            if url:
                st.link_button("Start browser call", f"{url}/call/{cid}", type="primary", icon=":material/headset_mic:")
            if can_ring and st.button("Call my phone", icon=":material/phone_in_talk:"):
                with st.spinner(f"Ringing {my_phone}..."):
                    try:
                        voice.phone_call_and_track(cid, my_phone)
                        st.success("Calling your phone now. Pick up and play the investor.")
                    except Exception as e:
                        st.error(str(e)[:300], title="Could not place the call")
        if not url:
            st.error("Call room is off (see the sidebar): check the Vapi keys in .env.")

        @st.fragment(run_every=4)
        def wait_for_call() -> None:
            """Poll the database; when the call room has saved the result, redraw the page with it."""
            row = tracker.connect().execute("SELECT status FROM messages WHERE id=?", (cid,)).fetchone()
            if row["status"] != "approved":
                st.session_state.call_msg = cid
                st.rerun(scope="app")
            st.caption(":material/hourglass_top: Waiting for a finished call. Not started yet? Click Start browser call "
                       "above. Call dropped or failed? Just start it again.")

        wait_for_call()
        if st.button("Undo approval", icon=":material/undo:", help="Put this call back to 'waiting for approval'."):
            conn.execute("UPDATE messages SET status='draft', approved_by=NULL, approved_at=NULL WHERE id=?", (cid,))
            conn.execute("UPDATE investors SET stage='drafted' WHERE id=? AND stage='approved'", (c["inv"],))
            conn.commit()
            tracker.log(conn, "approval_undone", f"message {cid}", c["inv"])
            st.session_state.call_msg = cid
            st.rerun()
    else:
        st.success(f"Call {status[c['status']]}. Interest: **{c['interest'] or '-'}** · Next step: {c['next_step'] or '-'}")
        if c["call_summary"]:
            st.caption(c["call_summary"])
        if st.button("Plan another call", icon=":material/add_call:"):
            st.session_state.call_msg = outreach.queue_call(conn, c["inv"])
            st.rerun()

st.subheader("Transcripts", icon=":material/description:")
files = sorted((ROOT / "outputs" / f"run_{run_id}" / "calls").glob(f"call_{c['inv']}_*.txt"),
               key=lambda p: p.stat().st_mtime, reverse=True)  # newest call first
if files:
    f = st.selectbox("Transcript", files, format_func=lambda p: p.stem)
    with st.container(height=380, border=True):
        st.text(f.read_text(encoding="utf-8"))
else:
    st.caption(f"No finished calls for {c['name']} yet.")

st.page_link("app_pages/tracker.py", label="Next: 5 · Tracker", icon=":material/arrow_forward:")
