# GTM system case study: from a hiring signal to a deal

> Read it on Notion: https://abounding-random-6ce.notion.site/GTM-system-case-study-from-a-hiring-signal-to-a-deal-4381b751cd3481a3bf60d390a101c484  
> Landing-page version: [index.html](index.html)  
> Code: [hiring-signal pipeline and n8n workflow](code/README.md)

> An outbound system for a Swiss cybersecurity startup, built in under two weeks. Job postings that name the problem start it. Clay qualifies the account, scores it and finds one decision maker. n8n routes every lead into a sheet the team works from, and HubSpot carries qualified contacts through to a deal. Every stage has run on real data.

**Stack:** Python, Clay (tables, Audiences, Workflows), n8n Cloud, Google Sheets, HubSpot, Claude Code

| 852 | 44 | 16 / 16 | 11 |
| --- | --- | --- | --- |
| accounts scanned for hiring signals | accounts scored by a Clay Workflow: 34 Tier 1, 10 Nurture | leads routed by n8n into the sheet | contacts pushed to HubSpot; a test lead went all the way to closed won |

## The company and the problem

**What they sell.** The startup runs controlled DDoS tests against a customer's own systems, using real devices and smartphones instead of datacenter IPs, and delivers a signed report a regulator can read.

**Who buys.** Regulated firms: Swiss banks under FINMA, and banks, insurers and payment firms in Germany, Austria and Liechtenstein under DORA. Both rules ask them to test their resilience, not just own a protection product.

**The GTM challenge.**

- No customer yet, so no reference and no lookalike list to copy.
- Fewer than a thousand fitting companies across four countries, so spraying a list would burn it.
- The buyer (a CISO or head of resilience) is busy and sceptical. Outreach has to arrive when the problem is visibly on their desk.

The system's job: find that moment, reach one right person per company, and hand them to sales with the reason attached.

## ICP and signals

### Who we target

| Segment | Who | Motion |
| --- | --- | --- |
| A | Swiss banks in FINMA categories 1 to 3; DORA banks in DE, AT, LI | Direct outbound |
| B | Insurers, fintechs, market infrastructure, IT providers to banks | Only with a live signal |
| C | Energy, telecom, public bodies | Events and partners, no cold email |
| Out | Healthcare, e-commerce, SaaS, or below the size floor | Dropped |

The size floor follows the regulation: FINMA's testing rule skips categories 4 and 5, and NIS2 starts at 50 staff.

### The signals I chose, and why

| Signal | Why it matters |
| --- | --- |
| Job posting | A posting that names DDoS, WAF, red team, TIBER or operational resilience is a public, dated admission of the exact problem. It also names the vendors in their stack. |
| New leader | A newly appointed CISO or resilience head reviews the programme in their first months. Only an external hire counts. |

**Who gets the message:** the head of the hiring function, defaulting to the CISO. Technical users like network engineers aren't contacted, because they point to a tech stack, not a budget.

## The system

![The GTM system on a Claude Whiteboard. Blue: live and tested with real rows. Grey: source, decision or exit. Outlined: designed, not built yet.](gtm-system-whiteboard.png)

*The GTM system on a Claude Whiteboard. Blue: live and tested with real rows. Grey: source, decision or exit. Outlined: designed, not built yet.*

1. **Signal.** Each week a Python pipeline reads public job feeds, classifies postings with 176 EN, DE and FR keywords in a fixed rule order, and writes a digest. Anything unclear goes to a person.
2. **Qualify.** Clay pulls companies by country, industry and size. An AI column assigns the segment, and formulas apply the size floor, regulation and exclusions. Only accounts that pass are scored.
3. **Score and route.** A Clay Workflow on an Audiences segment scores each account (segment 40, regulation 20, open postings 20, size 20) and routes it to Tier 1 (70+), Nurture or Review.
4. **Reach.** One decision maker per company, then an email waterfall. Leads go to n8n, which routes them hot, other or review and logs every run. Contacts with an email are created in HubSpot.
5. **Hand off.** HubSpot turns a flagged lead into an MQL with an owner and a call task, and an SQL into a deal with an amount set by company size.

## The build

| Part | What it does | Proof |
| --- | --- | --- |
| Repo: the Context OS | ICP, personas, signal rules, messaging, decisions log, weekly work log and all scripts in Git. Every rule change is logged with its reason. | Private repo; walkthrough on request |
| Clay table: W1 resilience posting | Companies, Postings, Leaders and Contacts tables: AI segment, gates, regulation, fit_score, n8n body and an HTTP column that posts to n8n | 1,461 companies, 47 contacts, 16 sent to n8n |
| Clay Audience and Workflow | Accounts in Audiences, a dynamic ICP segment, and two Workflows: account scoring, and decision-maker enrichment and routing | 44 accounts, 24 decision makers |
| HubSpot pipeline | Dedicated deal pipeline with six stages, a lead flag property, a review list, and two workflows: Clay lead to MQL, and SQL to deal | Tested end to end from lead to closed won |
| n8n workflow | Webhook with header auth, required-field checks, route decision, Google Sheets append with RAW cells, run log, one end node per route | 9 nodes, 0 validation errors, live |
| Hiring-signal pipeline | Six Python scripts: ATS detection, collect, classify, dedupe and report, run each week with one command | About 1,200 lines; $0.20 of paid data per run |

## What worked and what broke

| Result | Number |
| --- | --- |
| New signals from 1,545 postings | 26, at 17 accounts |
| Clay credits to segment 1,406 companies with AI | 271 (about $3.70) |
| Credits to score 44 accounts, including one rescore | 50 |
| Work emails found for decision makers | 11 of 23, 11 credits |
| Leads written to the sheet after the fix | 16 of 16 |

> 🔧 **Broke: every call returned 200, but 9 of 16 rows were missing.** Clay sent 16 leads to n8n at once, and simultaneous appends to one Google Sheet overwrote each other with no error. Only 7 landed. Fix: a rate limit of 1 request per second on the Clay column, then a resend of the 9 missing rows one at a time. Lesson: compare counts after every bulk run, because a 200 alone doesn't prove the write happened.

> 🔧 **Broke: one careers API turned "red team" into "team".** A bank's job API matched any word of a phrase, so the first pilot run reported 1,084 false signals. Fix: single-word terms on that API, with phrases moved to a licensed job-search fallback at about $0.002 a run. The repeat run found 2 real signals across all five pilot accounts.

> 🔧 **Broke: enriched headcounts sank real banks.** Clay's company enrichment gave banks with 201 to 500 staff headcounts as low as 1, so about a dozen lost their size points. Fix: score size from the LinkedIn size band and use the enriched count only for the 1,000+ bonus. Tier 1 went from 21 to 34 accounts.

> ✅ **Worked: a person's judgement became the rules.** The pilot sent 14 unclear postings to review. Their decisions became four written rules, and a dry run then matched the person exactly: 3 signals, 0 left in review. Unclear cases still go to a person rather than being guessed.

**Still open:** no real lead has reached the hot route yet. The top-scoring contacts are in Germany and Austria, where email lookups wait for a legal check.

## What I would do next

1. **Close the loop.** Send each week's new signals straight into the Clay table with n8n, so no one has to import a CSV.
2. **Start the sequence.** Connect PlusVibe for email and LinkedIn touches, and sync replies back to HubSpot through n8n.
3. **Make failures visible.** Add an n8n error workflow that fills the Runs log's error column and alerts the owner.
4. **Scale carefully.** Clear the legal check for DE and AT emails, then grow from 44 scored accounts to the full ready list. Feed the reasons for won and lost deals back into the ICP each week.

---

*Account names, contact names, system URLs and IDs are left out on purpose. Every number comes from logged runs between 7 and 16 December 2026.*
