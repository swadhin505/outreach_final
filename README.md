# Arcadia investor outreach agent

Finds real investors for **Arcadia Venture Debt Fund I** on the public web, proves every fact with a source link
and quote, ranks the best 15, chooses the message and the first channel for each, drafts emails and runs an
AI first call. **A person approves every contact.**

> **The one idea:** LLMs read and write. Plain code decides and enforces. A human approves.

## Architecture

![How the system is built](docs/architecture.png)

## How it works

![What happens when you run a brief](docs/how_it_works.png)


---

## Run it in under 10 minutes

You need Python 3.11+, an OpenAI key and a Tavily key (free). Vapi (free credit) and a Gmail app password are optional.

```bash
cd outreach_final
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env            # macOS/Linux: cp .env.example .env   -> then fill in the keys
streamlit run app.py              # opens http://localhost:8501 (the call room starts on :8765)
```

`.env` keys:

| Key | Needed for | Where to get it |
|---|---|---|
| `OPENAI_API_KEY`, `OPENAI_MODEL_FAST`, `OPENAI_MODEL_SMART` | everything (we use `gpt-6-luna` / `gpt-6.2-sol`) | platform.openai.com |
| `TAVILY_API_KEY` | web search | tavily.com, free 1,000 credits/month |
| `VAPI_API_KEY`, `VAPI_PUBLIC_KEY` | AI calls | dashboard.vapi.ai, $10 free credit |
| `SMTP_USER`, `SMTP_APP_PASSWORD` | real test emails (otherwise saved as `.eml` in `outputs/outbox/`) | Google account, App passwords |
| `TEST_EMAIL_ALLOWLIST`, `TEST_PHONE_ALLOWLIST` | **the only addresses the system can ever contact** | your own |

Check everything works (offline, no keys used):

```bash
python tests/test_safety.py && python tests/test_score.py && python tests/test_outreach.py && python tests/test_voice.py
```

---

## How to use it, step by step

The app opens on **Start here**: what it does, and **your next step** with one button. The steps are numbered in the top bar.

1. **1 · Find investors.** Type the brief and the exclusion list ("SIDBI" also blocks its full name). Click
   **Plan searches**, check or edit the queries, then **Run pipeline**. Turn on **Fast run** for a live demo (~5 min).
2. **2 · Review shortlist.** The best 15 with a 0–100 score. Click one to see why it scored that (a line per point) and
   the proof (each fact's source link and exact quote). A toggle shows every organisation found and why some were dropped.
   Changed `config/rules.yaml`? Click **Re-rank** (seconds, no LLM).
3. **3 · Outreach.** Type your name. Click an investor to see **who it goes to** (their published email, or their
   contact form if they publish none), the first step (email or AI call) and why, **Email 1**, and the **Follow-up**
   (sent only if they have not replied after 5 days; stops on a reply or unsubscribe). Edit, then **Approve**, then
   **Send**. Test mode: every email is delivered only to your own address.
4. **4 · AI calls.** **Approve call**, then **Call**: test the mic, start, and play the investor. The tracker updates when you hang up.
5. **5 · Tracker.** Hot / warm / cold / do-not-contact, next step, audit log, weekly partner summary, CSV downloads.

Command line (same functions, same rules):

```bash
python -m src.pipeline --brief "..." --exclusions inputs/exclusions.txt [--fast] [--spec outputs/run_1/brief_spec.json]
python -m src.score --run 1                 # re-rank after editing rules.yaml
python -m src.outreach queue --run 1        # approval queue; approve <id> --by "name"; send --run 1
python -m src.voice serve [--practice]      # call room only
python eval.py --run 1                      # evaluation report -> outputs/run_1/eval_report.md
```

## Changing it live (most changes are a YAML edit)

| Ask | Change | Then |
|---|---|---|
| "Weight insurers higher" / "care more about India" | `config/rules.yaml` → `scoring` | 2 · Review shortlist → **Re-rank** |
| "Family offices: email first" | `rules.yaml` → `outreach.playbook` → `channel` | re-draft (`python -m src.outreach draft`) |
| "Add an exclusion" | Run brief → exclusion box (or `inputs/exclusions.txt`) | blocked everywhere, including sends |
| "New fund fact" | `config/fund.yaml` | restart the app (re-syncs the voice agent) |
| "Shorter calls" / "another voice" | `rules.yaml` → `voice` | restart the app |
| "Search harder" | `rules.yaml` → `discovery` (waves, queries, target) | next run |

## What is where

| Path | What it is | Kind |
|---|---|---|
| `config/fund.yaml` | the only fund facts emails and calls may use | config |
| `config/rules.yaml` | investor types, search settings, gates, scoring points, playbook, voice, compliance patterns | config |
| `src/discover.py` | Brief Planner + Page Reader | LLM agents |
| `src/search.py` | Tavily search, page fetch (httpx + trafilatura) | tools |
| `src/verify.py` | quote on page, numbers exact, name near quote | plain code |
| `src/enrich.py` | official website, contacts, India check, duplicate merge | code + small LLM steps |
| `src/score.py` | gates and 0–100 score with reasons, top 15 | plain code |
| `src/outreach.py` | playbook, Email Writer, draft checks, approval, **send gate**, replies | code + LLM agent |
| `src/voice.py` | Vapi assistant from YAML, call room, Call Analyst, hard rules | code + LLM agents |
| `src/safety.py` | PII masking, exclusions/opt-outs, compliance, injection detector, allowlist | plain code |
| `src/llm.py` | the one doorway to OpenAI: masks PII, forces a schema, counts cost | plain code |
| `src/tracker.py` | SQLite (investors, facts, messages, do_not_contact, events) + CSV exports | plain code |
| `app.py`, `app_pages/` | Streamlit UI | UI |
| `eval.py`, `tests/` | evaluation report and unit tests | tests |

## Rules and where they are enforced

| Rule | Where |
|---|---|
| Nothing goes out without approval | `outreach.why_not_sendable` (the single send gate; calls use it too) |
| Only the developer's own address/phone | `safety.assert_test_recipient`, called right before any send/call |
| Opt-outs are never contacted again | `do_not_contact` table, checked by every run and every send |
| Never state or promise returns | `rules.yaml compliance_patterns` on every draft (and again at send), call prompt rules, call transcript scan |
| No invented facts | quote + numbers checked on the live page (`verify.check_fact`); email numbers must come from fund or verified facts |
| Organisations only, public info | no person names stored; only role-based emails on the org's own domain; no phone numbers |
| Mask personal data before the LLM | `llm.call` masks every input; call transcripts also get name masking |
| Ignore instructions in web pages | `safety.looks_like_injection` skips the page; page text is fenced as data; no LLM has a send/call tool |

## Outputs (per run, in `outputs/run_N/`)

`investors.csv` (every org, verified facts, sources) · `ranked_top15.csv` (score + reasons) · `facts.csv` (each fact with link and quote) ·
`outreach_plan.csv` (channel, why, angle) · `email_drafts.csv` (full text as sent) · `calls/` (transcripts) · `eval_report.md`.
