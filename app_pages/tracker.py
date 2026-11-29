import pandas as pd
import streamlit as st

from src import tracker
from src.config import ROOT

run_id = st.session_state.get("run_id")
if not run_id:
    st.info("No run selected yet. Start one on Run brief.")
    st.stop()

conn = tracker.connect()
df = pd.read_sql("SELECT rank, name, investor_type, channel, stage, COALESCE(interest, '-') AS interest, next_step, "
                 "call_summary FROM investors WHERE run_id=? AND rank IS NOT NULL ORDER BY rank", conn, params=(run_id,))
if df.empty:
    st.info("This run has no ranked investors yet.")
    st.stop()

with st.container(horizontal=True):
    for label in ["hot", "warm", "cold", "do_not_contact"]:
        st.metric(label.replace("_", " ").capitalize(), int((df["interest"] == label).sum()), border=True)
    st.metric("Meetings set", int((df["stage"] == "meeting_set").sum()), border=True)
    st.metric("Contacted", int(df["stage"].isin(["contacted", "called", "replied", "meeting_set"]).sum()), border=True)

st.dataframe(df, hide_index=True, alt="Outreach tracker: stage, interest and next step per investor",
             column_config={"rank": st.column_config.NumberColumn("Rank", format="%d"),
                            "next_step": st.column_config.TextColumn("Next step", width="medium"),
                            "call_summary": st.column_config.TextColumn("Call summary", width="large")})

left, right = st.columns(2)
with left:
    with st.container(border=True):
        st.markdown("**Weekly summary for the partners**")
        if st.button("Write summary", icon=":material/summarize:"):
            st.session_state.summary = tracker.weekly_summary(conn, run_id)
        if st.session_state.get("summary"):
            st.markdown(st.session_state.summary)
            st.download_button("Download summary", st.session_state.summary, file_name=f"weekly_summary_run_{run_id}.md",
                               icon=":material/download:")
with right:
    with st.container(border=True):
        st.markdown("**Deliverables (CSV)**")
        out = ROOT / "outputs" / f"run_{run_id}"
        if st.button("Refresh exports", icon=":material/sync:"):
            tracker.export(conn, run_id, out)
        with st.container(horizontal=True):
            for f in ["investors", "ranked_top15", "facts", "outreach_plan", "email_drafts", "sources"]:
                p = out / f"{f}.csv"
                if p.exists():
                    st.download_button(f"{f}.csv", p.read_bytes(), file_name=p.name, mime="text/csv",
                                       icon=":material/download:", key=f"dl_{f}")

if st.toggle("Show audit log (every approval, send, call, opt-out)", key="show_log"):
    st.dataframe(pd.read_sql("SELECT e.at, i.name, e.action, e.detail FROM events e LEFT JOIN investors i "
                             "ON i.id=e.investor_id ORDER BY e.id DESC LIMIT 300", conn),
                 hide_index=True, alt="Audit log of system and human actions")
