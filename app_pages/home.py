import streamlit as st

from src import tracker
from src.config import FUND

conn = tracker.connect()
run_id = st.session_state.get("run_id")
st.markdown(f"Finds investors for **{FUND['name']}** on the web, proves every fact, picks the best 15, "
            "and prepares emails and AI calls. **Nothing is sent until you approve it.**")


def n(sql: str) -> int:
    return (conn.execute(sql, (run_id,)).fetchone()[0] or 0) if run_id else 0


ranked = n("SELECT COUNT(*) FROM investors WHERE run_id=? AND rank IS NOT NULL")
to_review = n("SELECT COUNT(*) FROM messages m JOIN investors i ON i.id=m.investor_id WHERE i.run_id=? AND m.status='draft'")
approved = n("SELECT COUNT(*) FROM messages m JOIN investors i ON i.id=m.investor_id WHERE i.run_id=? "
             "AND m.status='approved' AND m.kind!='call'")
calls = n("SELECT COUNT(*) FROM messages m JOIN investors i ON i.id=m.investor_id WHERE i.run_id=? "
          "AND m.kind='call' AND m.status='approved'")

# ---- the one thing to do next ----
if not run_id or not ranked:
    nxt = ("Find investors: type a brief and run it.", "app_pages/run.py")
elif to_review:
    nxt = (f"Review and approve {to_review} draft(s).", "app_pages/outreach.py")
elif approved:
    nxt = (f"Send {approved} approved email(s).", "app_pages/outreach.py")
elif calls:
    nxt = (f"Make {calls} approved AI call(s).", "app_pages/calls.py")
else:
    nxt = ("Check the tracker and the weekly summary.", "app_pages/tracker.py")
with st.container(border=True):
    st.markdown(f"**Your next step:** {nxt[0]}")
    st.page_link(nxt[1], label="Go", icon=":material/arrow_forward:")

st.subheader("How it works", icon=":material/route:")
steps = [
    ("1 · Find investors", "app_pages/run.py", "Type who you want. It searches the web and keeps only facts it can prove."),
    ("2 · Review shortlist", "app_pages/shortlist.py", "The best 15, why each scored what it did, and the proof."),
    ("3 · Outreach", "app_pages/outreach.py", "Read each email, edit, approve. Then send (to your own address in test mode)."),
    ("4 · AI calls", "app_pages/calls.py", "The assistant says it is an AI, qualifies interest and offers a partner meeting."),
    ("5 · Tracker", "app_pages/tracker.py", "Hot, warm or cold; next step; weekly summary; downloads."),
]
for col, (title, page, what) in zip(st.columns(len(steps)), steps):
    with col.container(border=True, height="stretch"):
        st.page_link(page, label=title)
        st.caption(what)

st.caption("Rules it always follows: a person approves every email and call · sends only to your test address · "
           "opt-outs are never contacted again · never talks about returns · every fact has a source and quote · "
           "hidden instructions in web pages are ignored.")
