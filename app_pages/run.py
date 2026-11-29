import threading
import time

import pandas as pd
import streamlit as st

from src import discover, pipeline
from src.config import ROOT, RULES


@st.cache_resource
def jobs() -> dict:
    """One pipeline job at a time (single-user local app). Lives across reruns and page switches."""
    return {"current": None}


def start_job(brief: str, exclusions: list[str], spec, fast: bool) -> None:
    job = {"log": [], "done": False, "error": None, "run_id": None, "started": time.time()}

    def log(msg: str) -> None:
        job["log"].append(f"{time.strftime('%H:%M:%S')}  {msg}")

    def work() -> None:
        try:
            pipeline.run(brief, exclusions, spec, fast=fast, log=log, on_start=lambda r: job.update(run_id=r))
        except Exception as e:  # show the error in the UI instead of losing it in a thread
            job["error"] = repr(e)
            log(f"ERROR: {e}")
        finally:
            job["done"] = True

    jobs()["current"] = job
    threading.Thread(target=work, daemon=True).start()


job = jobs()["current"]
running = bool(job and not job["done"])

st.caption("1) Type who you are looking for and any organisations to exclude. 2) Click Plan searches and check the plan. "
           "3) Click Run pipeline (Fast run takes about 5 minutes). Nothing is sent from here.")

default_brief = (ROOT / "config" / "brief.txt").read_text(encoding="utf-8").strip()
brief = st.text_area("Sourcing brief", value=default_brief, height=110, key="brief")
exclusions_text = st.text_area("Exclusion list (one organisation per line; acronyms and full names both match)",
                               height=100, key="exclusions")
exclusions = [line.strip() for line in exclusions_text.splitlines() if line.strip()]
fast = st.toggle(f"Fast run (live demo): {RULES['fast_profile']['queries_per_wave']} searches per wave, "
                 f"{RULES['fast_profile']['max_waves']} waves", key="fast")

if st.button("Plan searches", icon=":material/psychology:", disabled=running):
    n = RULES["fast_profile" if fast else "discovery"]["queries_per_wave"]
    with st.spinner("Reading the brief and planning searches..."):
        st.session_state.spec = discover.plan(brief, n, exclusions)

spec = st.session_state.get("spec")
if spec:
    with st.container(border=True):
        st.markdown(f"**Plan:** {spec.summary}")
        st.caption(f"Geography: {spec.geography} · Minimum commitment: ₹{spec.min_commitment_cr:,.0f} Cr · "
                   f"Types: {', '.join(spec.target_types)}")
        st.caption("Edit, add or delete queries before running. Code still checks every result.")
        edited = st.data_editor(
            pd.DataFrame([q.model_dump() for q in spec.queries]), key="queries", num_rows="dynamic", hide_index=True,
            column_config={"investor_type": st.column_config.SelectboxColumn("Investor type", options=discover.TYPES, required=True),
                           "query": st.column_config.TextColumn("Search query", required=True, width="large")})
        if st.button("Run pipeline", type="primary", icon=":material/play_arrow:", disabled=running):
            rows = edited.dropna().to_dict("records")
            start_job(brief, exclusions, spec.model_copy(update={"queries": [discover.Query(**r) for r in rows]}), fast)
            st.rerun()


@st.fragment(run_every=2 if running else None)
def progress() -> None:
    job = jobs()["current"]
    if not job:
        return
    elapsed = int(time.time() - job["started"])
    if job["error"]:
        st.error(job["error"], title="Run failed")
    elif job["done"]:
        st.success(f"Run {job['run_id']} finished in {elapsed // 60} min {elapsed % 60} s.", title="Done")
        if st.session_state.get("run_id") != job["run_id"]:
            st.session_state.run_id = job["run_id"]
            st.rerun(scope="app")  # refresh the sidebar run picker once
        st.page_link("app_pages/shortlist.py", label="Next: 2 · Review shortlist", icon=":material/arrow_forward:")
    else:
        st.info(f"Running for {elapsed // 60} min {elapsed % 60} s. You can switch pages; it keeps going.",
                title=f"Run {job['run_id'] or ''} in progress")
    with st.container(height=320):
        st.text("\n".join(job["log"][-200:]) or "starting...")


progress()
