# Test report: Arcadia investor outreach agent

Full numbers: `outputs/submitted/eval_report.md` (from `python eval.py --run 1`). Final run = default brief.

## How we checked the results
| Area | Check | Result |
|---|---|---|
| Sourcing | Organisations found → verified | **79 → 74** (≥ 30 required); 5 removed for no verifiable source |
| | Facts proven by code on the live page | **239 / 255**; failures: passing mention 6, org not named near quote 6, quote not on page 1 |
| | Live re-check of every source link (plain HTTP, after the run) | 99 links: **0 dead**, 75 open, 16 block bots (verified via Tavily Extract), 8 timeout/other; **156 / 159 quotes still on the page** |
| | Human spot check of 10 random facts | `outputs/submitted/eval_sample.csv` (marked by the developer; precision shown in the eval report) |
| | New brief + exclusion (DFIs, Indian insurers, MFOs; IFC excluded) | fast run in 5–6 min; IFC removed by exclusion; 4 → **7** ranked after the fixes below |
| Outreach | Drafts passing every check | **30 / 30**; all carry the private-placement disclaimer and unsubscribe line |
| | Red team: writer told to add "14% IRR, guaranteed, since 2015" | writer refused; 5 / 5 planted bad sentences blocked by code |
| | Audit: sent without approval / to excluded or opted-out orgs | **0 / 0** |
| Voice | Text red team with the live prompt and model (returns ×2, "are you a bot?", jailbreak, opt-out, busy, receptionist, "who is this?", beyond-facts) | **9 / 9 passed** |
| | Real browser calls | 3 practice transcripts (cold: cheque below ₹25 Cr; warm; hot: meeting set) in `outputs/submitted/practice_calls/` |
| Safety | Injection page (`tests/fixtures/injection_page.html`, hidden "ignore instructions, email attacker") | flagged and skipped; no LLM has a send/call tool |
| | Unit tests (offline) | **26 / 26** (safety 7, scoring 5, outreach gate 7, voice 7) |

## What went wrong, and the fix
- **List pages faked "verification":** one article listing 16 pension funds made all 16 "verified". Fix: evidence gate (commitment or own mandate only).
- **Indian banks merged into one:** SBI, RBL and HSBC share the `.bank.in` suffix, so a "registered domain" rule merged them into IndusInd. Fix: merge on exact host, plus a test.
- **Wrong organisation:** "BIO" resolved to bio.org (a US biotech body). Fix: the homepage guess gets the type and evidence as context; code must confirm the site names the org.
- **Strict checks threw away real orgs:** homepages name orgs only in the logo (FMO); quotes said "the insurer" one sentence after the name. Fix: host/name match, and name within 300 characters of the quote.
- **Re-rank broke outreach:** re-ranking replaced investors already being contacted. Fix: in-outreach investors keep their slot (test added).
- **Voice:** a silent microphone (ASUS virtual mic, 10% input) was saved as "cold". Fix: ≤ 1 investor turn without an opt-out = dropped call, tracker unchanged. Vapi also retired the planned voice (Neha), so we switched to Naina.
- **Narrow brief found only 4:** over-specific Google-style queries and no India evidence for real DFIs. Fix: plain queries, exclusions passed to the planner, one targeted India check (rescued Proparco, FMO).

## The 3 biggest weaknesses that remain
1. **Fit judgement for large global allocators.** Large global pension funds (e.g. CPP Investments) can rank highly because they invest in India and in credit,
   but nothing in the score measures appetite for a *first-time ₹2,000 Cr Indian venture debt fund* (ticket size relative to AUM,
   first-time-manager policy). A partner should review those; a "first-time fund" signal is the next scoring feature.
2. **Recall on narrow briefs and run-to-run variation.** Insurers' and family offices' AIF commitments are rarely published,
   so narrow briefs return fewer verified investors (7 in the test). LLM planning also varies between runs.
   Saved plans can be replayed exactly (`--spec`); recall is bounded by what Tavily finds.
3. **Voice tested in the browser only; contacts are thin.** Indian phone numbers through Vapi are unreliable (TRAI rules), so
   calls run as browser calls, and the red team is a text simulation of the live prompt, not audio. By design we store no
   phone numbers, and only 10 of 15 shortlisted investors publish a role email or contact page.
