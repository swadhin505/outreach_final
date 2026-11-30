"""Outreach: type your name, pick an investor, approve and send its email, or approve its AI call (then go to AI calls).
One investor at a time, one action at a time: nothing is sent in bulk from here."""
import json
import os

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

if flash := st.session_state.pop("flash", None):  # result of the last action, shown after the rerun
    st.success(flash, icon=":material/check_circle:")

# ---- 1. who approves ----
name = st.text_input("1 · Your name (recorded on every approval)", value=st.session_state.get("reviewer_name", ""),
                     placeholder="e.g. Partner name")
who = st.session_state.reviewer_name = name.strip()

# ---- 2. pick an investor ----
invs = {r["id"]: dict(r) for r in conn.execute(
    "SELECT * FROM investors WHERE run_id=? AND rank IS NOT NULL ORDER BY rank", (run_id,))}
if not invs:
    st.info("This run has no shortlist yet.")
    st.stop()
msgs = {}
for r in conn.execute("SELECT m.* FROM messages m JOIN investors i ON i.id=m.investor_id WHERE i.run_id=? ORDER BY m.id",
                      (run_id,)):
    msgs.setdefault(r["investor_id"], {})[r["kind"]] = dict(r)  # latest message of each kind


def first_step(inv) -> str:
    return "AI call" if inv["channel"] == "call_first" else "Email"


def where_now(inv) -> str:
    """Plain words for the picker: what has really happened, or what to do next."""
    mm = msgs.get(inv["id"], {})
    call, first = mm.get("call", {}).get("status"), mm.get("first_email", {}).get("status")
    if inv["stage"] in ("do_not_contact", "meeting_set", "replied"):
        return inv["stage"].replace("_", " ")
    if inv["stage"] == "called":
        return f"called, {inv['interest'] or 'no interest set'}"
    if first == "sent":
        return "email sent"
    if call == "approved":
        return "call approved: start it on AI calls"
    return "call to approve" if inv["channel"] == "call_first" and call == "draft" else "email to approve"


inv_id = st.selectbox("2 · Pick an investor", list(invs), key="out_pick",
                      format_func=lambda i: f"{invs[i]['rank']}. {invs[i]['name']}  ·  {first_step(invs[i])} first  ·  "
                                            f"{where_now(invs[i])}")
inv, m = invs[inv_id], msgs.get(inv_id, {})


def next_investor() -> None:
    ids = list(invs)
    st.session_state.out_pick = ids[(ids.index(st.session_state.out_pick) + 1) % len(ids)]

with st.container(border=True):
    st.subheader(f"{inv['rank']}. {inv['name']}")
    st.caption(f"{inv['investor_type']} · score {int(inv['score'] or 0)}/100 · "
               f"approach: {RULES['approach_roles'].get(inv['investor_type'], '')}")
    left, right = st.columns(2)
    with left:
        st.markdown(f"**First step: {first_step(inv)}**")
        st.caption(inv["channel_reason"] or "")
    with right:
        st.markdown("**Their published contact**")
        st.caption(inv["contact_email"] or inv["contact_page"] or "None found: use a partner introduction.")
        st.caption(f"Test mode: emails are delivered only to {test_to}.")

st.markdown("**3 · Approve and send**")
if not who:
    st.warning("Type your name in step 1 first.", icon=":material/badge:")
if inv["stage"] == "do_not_contact":
    st.error("This organisation opted out. It will never be contacted again.")
    st.stop()


def email_box(msg: dict, label: str) -> None:
    """One email: edit, see what goes out, then one button that approves + sends (or approves, for a follow-up)."""
    st.markdown(f"**{label}**")
    editable = msg["status"] in ("draft", "approved")
    subj = st.text_input("Subject", msg["subject"], key=f"s{msg['id']}", disabled=not editable)
    body = st.text_area("Email text", msg["body"], height=230, key=f"b{msg['id']}", disabled=not editable)
    with st.expander("Exactly what is sent (with signature and disclaimer)"):
        st.text(f"Subject: {subj}\n\n{outreach.full_text(body)}")
    issues = json.loads(msg["compliance"] or "[]")
    if issues:
        st.error("; ".join(issues), title="Blocked by the checks: edit the text, then save")

    if msg["status"] == "sent":
        st.success(f"Sent {msg['sent_at']} UTC, approved by {msg['approved_by']}. Delivered to {test_to}.",
                   icon=":material/mark_email_read:")
        return
    if msg["status"] in ("stopped", "rejected"):
        st.caption(f"{msg['status'].capitalize()}: will not be sent (reply or opt-out received).")
        return

    changed = subj != msg["subject"] or body != msg["body"]
    with st.container(horizontal=True):
        if changed and st.button("Save edits", key=f"save{msg['id']}", icon=":material/save:"):
            found = outreach.edit(conn, msg["id"], subj, body)
            st.session_state.flash = "Edits saved and re-checked." if not found else None
            st.rerun()
        ready = who and not issues and not changed
        if msg["kind"] == "first_email":
            if st.button("Approve and send", key=f"go{msg['id']}", type="primary", icon=":material/send:", disabled=not ready):
                with st.spinner(f"Sending to {test_to}..."):
                    try:
                        if msg["status"] == "draft":
                            outreach.approve(conn, msg["id"], who)
                        how = outreach.send(conn, msg["id"])
                        st.session_state.flash = f"Email 1 for {inv['name']} sent ({how})."
                    except (PermissionError, ValueError) as e:
                        st.session_state.flash = None
                        st.error(str(e))
                        st.stop()
                st.rerun()
        elif msg["status"] == "draft":
            first_sent = m.get("first_email", {}).get("status") == "sent"
            if not first_sent:
                st.caption("You can approve the follow-up after Email 1 is sent.")
            if st.button("Approve follow-up", key=f"go{msg['id']}", type="primary", icon=":material/check:",
                         disabled=not (ready and first_sent)):
                outreach.approve(conn, msg["id"], who)
                st.session_state.flash = f"Follow-up approved. It can be sent {days} days after Email 1 if there is no reply."
                st.rerun()
        else:  # approved follow-up: send only when due
            wait = outreach.why_not_sendable(conn, msg["id"])
            if st.button("Send follow-up", key=f"go{msg['id']}", type="primary", icon=":material/send:", disabled=bool(wait)):
                with st.spinner(f"Sending to {test_to}..."):
                    st.session_state.flash = f"Follow-up for {inv['name']} sent ({outreach.send(conn, msg['id'])})."
                st.rerun()
            if wait:
                st.caption(f"Approved. Waiting: {wait}.")
    if changed:
        st.caption("Save your edits before approving.")


def call_box() -> None:
    call = m.get("call")
    st.markdown("**AI first call**")
    st.caption("The assistant says it is an AI, asks permission, asks about interest, cheque size and timeline, "
               "and offers a partner meeting. You approve here, then talk to it on the AI calls page.")
    if not call or call["status"] == "sent":
        if call:
            st.success(f"Call done. Interest: {inv['interest'] or '-'}. {inv['next_step'] or ''}", icon=":material/call_end:")
        if st.button("Plan an AI call" if not call else "Plan another call", key="plan_call", icon=":material/add_call:"):
            outreach.queue_call(conn, inv_id)
            st.rerun()
    elif call["status"] == "draft":
        if st.button("Approve call and go to AI calls", type="primary", icon=":material/call:", disabled=not who):
            outreach.approve(conn, call["id"], who)
            st.session_state.call_msg = call["id"]
            st.switch_page("app_pages/calls.py")
    else:  # approved
        if st.button("Go to AI calls", type="primary", icon=":material/arrow_forward:"):
            st.session_state.call_msg = call["id"]
            st.switch_page("app_pages/calls.py")


with st.container(border=True):
    if inv["channel"] == "call_first":
        call_box()
        with st.expander("Emails (optional, e.g. after the call)"):
            for kind, label in [("first_email", "Email 1"), ("follow_up", f"Follow-up (if no reply after {days} days)")]:
                if kind in m:
                    email_box(m[kind], label)
    else:
        for kind, label in [("first_email", "Email 1"), ("follow_up", f"Follow-up (if no reply after {days} days)")]:
            if kind in m:
                email_box(m[kind], label)
                st.divider()
        with st.expander("Prefer to call first?"):
            call_box()

sent_any = any(x["status"] == "sent" for k, x in m.items() if k != "call")
with st.container(horizontal=True):
    st.button("Next investor", on_click=next_investor, icon=":material/arrow_forward:", type="primary")
    if st.button("Rewrite both emails with AI", icon=":material/edit_note:", disabled=sent_any,
                 help="Replaces the unsent drafts with fresh ones. They need approval again."):
        with st.spinner("Writing new drafts..."):
            outreach.redraft(conn, inv_id)
        st.session_state.flash = "New drafts written and checked."
        st.rerun()

with st.expander("They replied or asked to stop?", icon=":material/reply:"):
    with st.form("reply"):
        text = st.text_area(f"Reply from {inv['name']}", placeholder='"Thanks, send the deck" or "Please unsubscribe me"')
        if st.form_submit_button("Save reply"):
            st.session_state.flash = outreach.record_reply(conn, inv_id, text)
            st.rerun()
    if os.getenv("SMTP_APP_PASSWORD") and st.button("Read replies from my inbox", icon=":material/inbox:"):
        lines = []
        with st.spinner("Reading inbox..."):
            outreach.check_inbox(conn, log=lines.append)
        st.text("\n".join(lines) or "No new replies.")
