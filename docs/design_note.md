# Design note: Arcadia investor outreach agent

**Principle: LLMs read and write; plain code decides and enforces; a person approves every contact.**
Diagram: `docs/architecture.png`.

## How it is built
A plain-English brief goes through five stages, each saved in SQLite and shown in a Streamlit app:
1. **Discover.** The *Brief Planner* turns the brief into search queries, which a person can edit. They "follow the money":
   who committed capital to comparable Indian venture debt and private credit funds. Tavily searches; code fetches each page
   (httpx + trafilatura, Tavily Extract only when a site blocks bots). The *Page Reader* lists organisations with exact quotes.
2. **Verify (plain code).** A quote counts only if it is on the live page (fuzzy match ≥ 90) **and every number is identical**;
   the organisation must be named in or near the quote. A passing mention never counts. Unproven facts are dropped,
   never guessed. Exclusions match names and acronyms ("SIDBI" = full name). Pages with hidden instructions are skipped.
3. **Enrich and rank.** Official website live and naming the org = currently active. Role emails are taken by regex.
   An India check runs where needed. A 100-point table in `rules.yaml` gives a reason line per point, then the top 15.
4. **Email outreach.** A playbook by investor type sets channel and angle, with reasons (institutions decide in committee
   from documents, so email first; family offices and wealth teams in conversation, so call first). The *Email Writer*
   drafts two emails. Code blocks any returns talk or any number not in the fund facts or verified facts, and adds the
   disclaimer and unsubscribe line. A person approves; a single send gate sends to the test address only.
5. **AI call and tracker.** A Vapi assistant generated from YAML says it is an AI first, asks permission, qualifies
   interest, cheque size and timeline, and offers partner slots in working hours. The *Call Analyst* reads the
   name-masked transcript; hard rules update the tracker (opt-out = never contacted again; meeting = hot).

## Why this split between agents, tools and code
- **Agents only where judgement on messy text is needed:** Brief Planner, Page Reader, Email Writer, voice agent, Call
  Analyst, plus two tiny enrichment steps (guess a homepage, classify a website), each checked by code.
- **Code for every decision a reviewer must trust:** verification, scoring, channel choice, approval, opt-outs.
  Same facts + same YAML = same result, and most live changes are a YAML edit plus a re-rank that takes seconds.
- **Safety by construction:** no LLM holds a tool that can email or call. A poisoned web page can at worst produce a
  draft, which code checks and a person reviews.

## Models and tools
| Role | Choice | Why |
|---|---|---|
| Extraction, call analysis | OpenAI `gpt-6-luna` | fastest and cheapest; extracted verbatim quotes correctly in a 4-model smoke test |
| Planning | OpenAI `gpt-6.2-sol` | better judgement for search plans; ~3 calls per run |
| Emails | OpenAI `gpt-6.2-astra` | most natural writing; only 15 calls per run (~$0.33), set in `rules.yaml` |
| Voice LLM | `gpt-5.6-sol` on Vapi | best tier Vapi supports; Terra sounded weak in practice calls |
| Voice stack | Vapi, Cartesia ink-2 STT, voice Naina, smart endpointing | control from code; browser calls avoid Vapi's unreliable Indian phone routing |
| Search | Tavily (search + extract) | built for agents; free tier |
| Pages | httpx + trafilatura; rapidfuzz | independent link check; deterministic quote matching |
| Store, UI | SQLite (WAL), Streamlit | one file with an audit log; native UI, no custom front end |

Plain Python with no agent framework: the flow is fixed, so explicit code is easier to explain and change.

## Cost of reaching one investor
Measured on the final run (default brief, 157 pages, 15 ranked): LLM **≈ $0.45** (incl. emails on gpt-6.2-astra),
search **88 Tavily credits ≈ $0.66**, so about **$0.08 per investor** to find, verify, rank and draft. Email is free.
An AI first call costs **≈ $0.075 per minute** on Vapi (measured over 14 practice calls: platform $0.049, STT $0.013,
LLM $0.008, voice $0.007), so a 3–5 minute call is **$0.22–0.37**. Total: **≈ $0.08 per investor by email,
≈ $0.38 with a 4-minute call**. A full run takes about 7 minutes; a "fast" run on a new brief about 5–6 minutes.
