import json

import pandas as pd
import streamlit as st

from src import score, tracker
from src.config import RULES

run_id = st.session_state.get("run_id")
if not run_id:
    st.info("No run yet. Start with step 1, Find investors.")
    st.stop()
conn = tracker.connect()
st.caption("The best 15 investors. Click one to see why it scored what it did and the proof behind it.")

found = conn.execute("SELECT COUNT(*), SUM(stage!='removed') FROM investors WHERE run_id=?", (run_id,)).fetchone()
facts_n = conn.execute("SELECT COUNT(*), SUM(f.verified) FROM facts f JOIN investors i ON i.id=f.investor_id "
                       "WHERE i.run_id=?", (run_id,)).fetchone()
with st.container(horizontal=True):
    st.metric("Organisations found", found[0] or 0, border=True)
    st.metric("Verified", found[1] or 0, border=True)
    st.metric("Facts proven on the live page", f"{facts_n[1] or 0} / {facts_n[0] or 0}", border=True)

df = pd.read_sql("SELECT id, rank, name, investor_type, score, channel, location, website FROM investors "
                 "WHERE run_id=? AND rank IS NOT NULL ORDER BY rank", conn, params=(run_id,))
if df.empty:
    st.info("No shortlist yet: the run may still be going.")
    st.stop()
df["channel"] = df["channel"].map({"call_first": "AI call", "email_first": "Email"}).fillna("-")
event = st.dataframe(
    df, key="top_table", on_select="rerun", selection_mode="single-row", hide_index=True,
    alt="The 15 best investors with score and first step",
    column_config={"id": None, "rank": st.column_config.NumberColumn("Rank", format="%d"), "name": "Investor",
                   "investor_type": "Type", "channel": "First step", "location": "Location",
                   "score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%d"),
                   "website": st.column_config.LinkColumn("Website")})

inv = df.iloc[event.selection.rows[0] if event.selection.rows else 0]
row = conn.execute("SELECT * FROM investors WHERE id=?", (int(inv["id"]),)).fetchone()
left, right = st.columns([2, 3])
with left:
    with st.container(border=True):
        st.markdown(f"**{inv['name']}: {int(inv['score'])} / 100**")
        st.markdown("\n".join(f"- {r}" for r in json.loads(row["score_reasons"] or "[]")))
        st.caption(f"Suggested person to approach: {RULES['approach_roles'].get(row['investor_type'], '-')}")
with right:
    with st.container(border=True):
        st.markdown("**Proof (every fact has its link and the exact quote)**")
        facts = pd.read_sql("SELECT verified, field, source_url, quote FROM facts WHERE investor_id=? ORDER BY verified DESC",
                            conn, params=(int(inv["id"]),))
        st.dataframe(facts, hide_index=True, alt="Facts and sources for the selected investor",
                     column_config={"verified": st.column_config.CheckboxColumn("Proven"), "field": "Fact",
                                    "source_url": st.column_config.LinkColumn("Source"),
                                    "quote": st.column_config.TextColumn("Quote on the page", width="large")})

with st.container(horizontal=True, vertical_alignment="center"):
    if st.button("Re-rank after editing rules.yaml", icon=":material/refresh:"):
        score.reload_rules()
        score.rank(conn, run_id)
        st.toast("Re-ranked from config/rules.yaml")
        st.rerun()
    show_all = st.toggle("Show every organisation found, and why some were dropped", key="show_all")
if show_all:
    st.dataframe(pd.read_sql("SELECT name, investor_type, stage, COALESCE(removed_reason, gate_reason, '') AS reason "
                             "FROM investors WHERE run_id=? ORDER BY rank IS NULL, rank, name", conn, params=(run_id,)),
                 hide_index=True, alt="All organisations found and the reason they are not on the shortlist")

st.page_link("app_pages/outreach.py", label="Next: 3 · Outreach (approve the emails)", icon=":material/arrow_forward:")
