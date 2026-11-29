# Arcadia investor outreach agent

Finds investors for Arcadia Venture Debt Fund I on the public web, checks every fact against its source,
ranks the best 15, drafts emails and runs an AI first call. A person approves every contact.

AI reads and writes. Plain code checks and decides. A person approves.

## Architecture

![How the system is built](docs/architecture.png)

## How it works

![What happens when you run a brief](docs/how_it_works.png)

## Setup

Python 3.11+. Keys: OpenAI and Tavily (required), Vapi and a Gmail app password (optional).

```bash
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env          # then fill in the keys
streamlit run app.py
```

Emails and calls only ever go to the addresses in `TEST_EMAIL_ALLOWLIST` / `TEST_PHONE_ALLOWLIST`.
For real phone calls to your own phone, import a Twilio number into Vapi and put its id in `VAPI_PHONE_NUMBER_ID`;
otherwise calls run in the browser.

## Using it

The app opens on **Start here**, which shows your next step. Then follow the numbered pages:

1. **Find investors**: type a brief and exclusions, click *Plan searches*, check the queries, click *Run pipeline*
   (*Fast run* takes about 5 minutes).
2. **Review shortlist**: the best 15. Click one to see why it scored that, and the source link and quote for each fact.
3. **Outreach**: type your name, pick an investor. Email-first investors: check Email 1, click *Approve and send*
   (one email, to your test address). Call-first investors: click *Approve call and go to AI calls*.
   *Rewrite both emails with AI* gives fresh drafts.
4. **AI calls**: the call you approved is selected. Click *Start browser call* and talk to it. The tracker updates when you hang up.
5. **Tracker**: hot / warm / cold, next step, audit log, weekly summary, CSV downloads.

## Changing it

Almost everything is in two files:

- `config/fund.yaml`: the only fund facts emails and calls may use.
- `config/rules.yaml`: search settings, scoring points, which channel each investor type gets, email rules,
  voice settings and banned phrases.

After editing scores, click *Re-rank* on the shortlist page (or `python -m src.score --run 1`).
After editing fund facts or voice settings, restart the app.

## Project layout

```
app.py, app_pages/   the app
src/                 discover, verify, enrich, score, outreach, voice, safety, tracker
config/              fund facts, rules, default brief and exclusion list
tests/               offline tests
eval.py              evaluation report
docs/                diagrams, design note, test report
outputs/submitted/   results of the submitted run and practice-call transcripts (new runs go to outputs/run_N)
```

## Tests

```bash
python tests/test_safety.py
python tests/test_score.py
python tests/test_outreach.py
python tests/test_voice.py
python eval.py --run 1          # evaluate your run 1 -> outputs/run_1/eval_report.md
```
