# Code from the GTM system

Two working parts of the system described in the [case study](../README.md). Account lists, keyword rules, run outputs, credentials and system URLs are not included.

## Hiring-signal pipeline (`hiring-signals/`)

Six Python scripts, standard library only. They read public careers feeds, classify postings by keyword, drop repeats and write a weekly digest.

| Script | What it does |
| --- | --- |
| `detect_ats.py` | Finds which applicant tracking system each account's careers site uses and how to fetch it, respecting robots.txt |
| `collect.py` | Pulls postings per account from public ATS feeds, sitemaps or a paid job-search fallback (treg CLI), within a per-run budget |
| `classify.py` | Matches posting text against EN, DE and FR keyword categories in a fixed rule order: Tier 1 leader hire, Tier 2 problem posting, ignore, or review |
| `dedupe.py` | Keeps only postings not seen in earlier runs |
| `report.py` | Writes the signals CSV, the review list, a run report and a digest |
| `common.py` | Shared helpers: polite HTTP (robots.txt check, per-host delay, no retries around blocks), CSV and keyword loading |

Run order: `detect_ats.py --accounts-file <csv>` once to build `sources/registry_auto.csv`, then `collect.py`, `classify.py`, `dedupe.py` and `report.py`. Each of the last four takes `--date YYYY-MM-DD` (default: today).

Inputs you supply (paths are relative to `hiring-signals/`, not included here):

| File | Columns |
| --- | --- |
| `accounts.csv` | `account,country,segment,domain,finma_category,pilot` |
| `sources/registry.csv` | `account,careers_url,ats,fetch_method,endpoint,robots_ok,news_url,news_method,status,checked_on,notes,fallback` |
| `signals/keywords.csv` | `term,lang,category,note`. Categories: `problem_strong`, `problem_weak`, `leader_role`, `appointment_verb`, `security_title`, `ignore_role`, `vendor` |

The treg fallback reads its login from `.treg/config.json`, which is never committed.

## n8n lead routing (`n8n/clay-to-sheet.json`)

Importable n8n workflow, 9 nodes. A webhook with header auth receives a lead from Clay, checks the required fields, routes it hot (fit score 70 or more), other or review, appends it to a Google Sheet with RAW cells and logs the run. Credentials are referenced by name only and the sheet ID is left blank: create your own Header Auth and Google Sheets credentials in n8n after import.
