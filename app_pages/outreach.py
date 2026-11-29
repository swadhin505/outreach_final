import json
import os

import pandas as pd
import streamlit as st

from src import outreach, tracker
from src.config import RULES

run_id = st.session_state.get("run_id")
if not run_id:
    st.info("No run yet. Start with step 1, Find investors.")
    st.stop()
conn = tracker.connect()
days = outreach.O["followup_after_days"]
test_to = os.getenv("TEST_EMAIL_ALLOWLIST", "your test address")

st.caption(f"For each investor: read the email, edit if needed, approve. Then press **Send**. "
           f"Test mode: every email is delivered only to **{test_to}**, never to the investor.")

# ---- who approves (kept across pages) ----
name = st.text_input("Your name (recorded on every approval)", value=st.session_state.get("reviewer_name", ""),
                     placeholder="e.g. Partner name")
st.session_state.reviewer_name = name.strip()

# ---- one row per investor ----
invs = [dict(r) for r in conn.execute("SELECT * FROM investors WHERE run_id=? AND rank IS NOT NULL ORDER BY rank", (run_id,))]
msgs = {}
for m in conn.execute("SELECT m.* FROM messages m JOIN investors i ON i.id=m.investor_id WHERE i.run_id=?", (run_id,)):
    msgs.setdefault(m["investor_id"], {})[m["kind"]] = dict(m)
if not invs:
    st.info("This run has no shortlist yet.")
    st.stop()

label = {"draft": "to review", "approved": "approved", "sent": "sent", "stopped": "stopped", "rejected": "rejected", None: "-"}
table = pd.DataFrame([{
    "Rank": i["rank"], "Investor": i["name"],
    "First step": "AI call" if i["channel"] == "call_first" else "Email",
    "Send to": i["contact_email"] or ("contact form" if i["contact_page"] else "no public contact"),
    "Email 1": label[msgs.get(i["id"], {}).get("first_email", {}).get("status")],
    "Follow-up": label[msgs.get(i["id"], {}).get("follow_up", {}).get("status")],
    "Status": (i["stage"] or "").replace("_", " "),
} for i in invs])
event = st.dataframe(table, hide_index=True, on_select="rerun", selection_mode="single-row", key="out_table",
                     alt="Investors on the shortlist and the state of their outreach")
pick = event.selection.rows[0] if event.selection.rows else 0
inv = invs[pick]
m = msgs.get(inv["id"], {})

# ---- the investor card ----
with st.container(border=True):
    st.subheader(f"{inv['rank']}. {inv['name']}")
    st.caption(f"{inv['investor_type']} · score {int(inv['score'] or 0)}/100 · "
               f"approach: {RULES['approach_roles'].get(inv['investor_type'], '')}")
    left, right = st.columns(2)
    with left:
        st.markdown("**Who it goes to**")
        if inv["contact_email"]:
            st.markdown(f"To: `{inv['contact_email']}` (published on their website)")
        elif inv["contact_page"]:
            st.markdown(f"No public email address. Their contact form: [{inv['contact_page']}]({inv['contact_page']})")
        else:
            st.markdown("No public business contact found. Use a partner introduction.")
        st.markdown(f"From: Investor Relations Team, Arcadia Credit Partners")
        st.caption(f"Test mode: actually delivered to {test_to}")
    with right:
        st.markdown(f"**First step: {'AI call' if inv['channel'] == 'call_first' else 'email'}**")
        st.caption(inv["channel_reason"] or "")
        st.markdown(f"**Message angle:** {inv['angle'] or '-'}")

    tabs = st.tabs(["Email 1", f"Follow-up (after {days} days)", "AI call"])
    for tab, kind in zip(tabs[:2], ["first_email", "follow_up"]):
        with tab:
            msg = m.get(kind)
            if not msg:
                st.caption("No draft.")
                continue
            if kind == "follow_up":
                st.info(f"Sent only if they have not replied {days} days after Email 1. "
                        "Stops automatically if they reply or unsubscribe.", icon=":material/schedule:")
            editable = msg["status"] in ("draft", "approved")
            subj = st.text_input("Subject", msg["subject"], key=f"s{msg['id']}", disabled=not editable)
            body = st.text_area("Email text", msg["body"], height=260, key=f"b{msg['id']}", disabled=not editable)
            issues = json.loads(msg["compliance"] or "[]")
            if issues:
                st.error("; ".join(issues), title="Can't be approved yet: fix this text")
            with st.expander("What the investor receives (with signature and disclaimer)"):
                st.text(f"Subject: {subj}\n\n{outreach.full_text(body)}")
            st.caption(f"Status: **{label[msg['status']]}**" + (f" by {msg['approved_by']}" if msg["approved_by"] else "")
                       + (f" · sent {msg['sent_at']}" if msg["sent_at"] else ""))
            if editable and (subj != msg["subject"] or body != msg["body"]):
                if st.button("Save my edits", key=f"save{msg['id']}", icon=":material/save:"):
                    found = outreach.edit(conn, msg["id"], subj, body)
                    st.toast("Saved and re-checked." if not found else f"Saved, but blocked: {found}")
                    st.rerun()
    with tabs[2]:
        call = m.get("call")
        if call:
            st.markdown(f"AI first call: **{label[call['status']]}**")
            st.caption("The assistant says it is an AI, asks permission, asks interest, cheque size and timeline, "
                       "and offers a partner meeting. Start it on step 4.")
        else:
            st.caption("No call planned for this investor.")
            if st.button("Plan an AI first call", key=f"q{inv['id']}", icon=":material/add_call:"):
                outreach.queue_call(conn, inv["id"])
                st.rerun()

    drafts = [x for x in m.values() if x["status"] == "draft"]
    blocked = [x for x in drafts if json.loads(x["compliance"] or "[]")]
    with st.container(horizontal=True):
        if st.button(f"Approve ({len(drafts)})", type="primary", icon=":material/check:", key="approve_all",
                     disabled=not drafts or bool(blocked) or not st.session_state.reviewer_name):
            for x in drafts:
                outreach.approve(conn, x["id"], st.session_state.reviewer_name)
            st.toast(f"Approved {len(drafts)} for {inv['name']}")
            st.rerun()
        if st.button("Reject", icon=":material/close:", key="reject_all", disabled=not drafts):
            for x in drafts:
                outreach.reject(conn, x["id"], st.session_state.reviewer_name or "reviewer")
            st.rerun()
    if drafts and not st.session_state.reviewer_name:
        st.caption("Type your name above to approve.")

# ---- send + replies ----
st.subheader("Send", icon=":material/send:")
ready = sum(1 for i in invs for x in msgs.get(i["id"], {}).values()
            if x["status"] == "approved" and x["kind"] != "call" and not outreach.why_not_sendable(conn, x["id"]))
st.caption(f"{ready} approved email(s) ready now. Email 1 goes immediately; a follow-up goes only when it is due. "
           f"Everything is delivered to {test_to}.")
if st.button(f"Send {ready} email(s)", type="primary", icon=":material/send:", disabled=not ready):
    lines = []
    outreach.send_due(conn, run_id, log=lines.append)
    st.success("\n".join(line for line in lines if "waiting" not in line) or "Nothing sent.")
    st.rerun()

with st.expander("They replied or asked to stop?", icon=":material/reply:"):
    names = {i["id"]: i["name"] for i in invs}
    with st.form("reply"):
        who = st.selectbox("Investor", list(names), format_func=names.get)
        text = st.text_area("Their reply", placeholder='"Thanks, send the deck" or "Please unsubscribe me"')
        if st.form_submit_button("Save reply"):
            st.success(outreach.record_reply(conn, who, text))
    if os.getenv("SMTP_APP_PASSWORD") and st.button("Read replies from my inbox", icon=":material/inbox:"):
        lines = []
        outreach.check_inbox(conn, log=lines.append)
        st.text("\n".join(lines) or "No new replies.")

st.page_link("app_pages/calls.py", label="Next: 4 · AI calls", icon=":material/arrow_forward:")
