"""Apply the tier rules in signals/hiring.md to raw items.

Usage: python3 scripts/classify.py [--date YYYY-MM-DD]
Reads output/hiring/raw/<date>/*.jsonl, writes output/hiring/classified_<date>.csv.
Outcomes: tier1, tier2, review, ignore, out_of_scope, expired, error. Never guesses: unclear cases go to review.
"""
import argparse
import datetime as dt
import glob
import os
import re

import common as c

FIELDS = ["run_date", "account", "kind", "source", "outcome", "signal_type", "title", "posted", "date_basis",
          "location", "country", "url", "id", "strong_terms", "weak_terms", "vendors", "reason"]
LABEL_T1 = "New CISO / resilience / IT risk leader"
LABEL_T2 = "Job posting: red team, WAF, DORA, resilience"
WINDOW = {"tier1": 180, "tier2": 180}  # tier2 raised from 90 on 2026-12-07 (decisions.md)
DATE_RX = re.compile(r"(\d{1,2})[./](\d{1,2})[./](20\d{2})|(20\d{2})-(\d{2})-(\d{2})")


def parse_date(s):
    try:
        return dt.date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def classify(it, kw, run_date):
    r = {k: it.get(k, "") for k in FIELDS if k in it}
    r.update(run_date=run_date, account=it["account"], kind=it["kind"], source=it["source"], signal_type="")
    if it["kind"] == "error":
        r.update(outcome="error", reason=it.get("text", ""))
        return r

    title, text = it.get("title", ""), it.get("text", "")
    if it.get("terms_in_text") is not None:  # DB API: description terms known from term-by-term search
        hits = set(it["terms_in_text"])

        def cat(k):
            return sorted({t for t, _ in kw.get(k, []) if t in hits} | set(c.find_terms(title, kw, k)))
    else:
        full = title + "\n" + text
        cat = lambda k: c.find_terms(full, kw, k)
    strong, weak, vendors = cat("problem_strong"), cat("problem_weak"), cat("vendor")
    leader_title = c.find_terms(title, kw, "leader_role")
    ignore_title = c.find_terms(title, kw, "ignore_role")
    sec_title = c.find_terms(title, kw, "security_title")
    r.update(strong_terms="; ".join(strong), weak_terms="; ".join(weak), vendors="; ".join(vendors))

    if it["kind"] == "news":
        verbs = c.find_terms(title + " " + text, kw, "appointment_verb")
        m = DATE_RX.search(title + " " + text)
        if leader_title and verbs and m:
            r.update(outcome="review", signal_type=LABEL_T1,
                     reason=f"Possible Tier 1: leader role {leader_title}, verb {verbs}, date found. Confirm person name and start date from the source before accepting.")
        elif leader_title:
            r.update(outcome="review", signal_type=LABEL_T1,
                     reason=f"News item mentions leader role {leader_title} but no clear appointment verb or date.")
        else:
            r.update(outcome="out_of_scope", reason="news item without leader role")
        return r

    # job posting
    posted = parse_date(it.get("posted"))
    in_region = (it.get("country") or "") in c.REGION or not it.get("country")
    if not in_region:  # rule A (decisions.md 2026-12-07)
        r.update(outcome="ignore", reason=f"Outside DACH/LI ({it.get('location')}); counted only")
        return r
    if leader_title:
        note = " Possible Tier 2: strong terms present." if strong else ""
        r.update(outcome="review", signal_type=LABEL_T2 if strong else "",
                 reason=f"Open leader vacancy {leader_title} (a vacancy is not a hire).{note}")
    elif strong and not (sec_title or ignore_title or c.find_terms(title, kw, "problem_strong")):  # rule C
        r.update(outcome="ignore", reason=f"Strong terms ({', '.join(strong)}) in a role that is not security or network by title")
    elif strong:
        r.update(outcome="tier2", signal_type=LABEL_T2, reason=f"Strong terms: {', '.join(strong)}")
        if not posted:
            r.update(outcome="review", reason=r["reason"] + "; no posting date")
    elif weak and (sec_title or ignore_title):  # rule B
        r.update(outcome="ignore", reason=f"Only weak terms ({', '.join(weak)}) in a security role")
    elif sec_title or ignore_title:
        r.update(outcome="ignore", reason=f"Generic security role ({', '.join(ignore_title or sec_title)}), no problem terms")
    else:
        r.update(outcome="out_of_scope", reason="not a security role, no problem terms")

    if r["outcome"] in ("tier2", "review") and posted:  # window applies to review items too
        age = (dt.date.fromisoformat(run_date) - posted).days
        if age > WINDOW["tier2"]:
            r.update(outcome="expired", reason=r["reason"] + f"; posted {age} days ago (> {WINDOW['tier2']})")
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=c.today())
    a = ap.parse_args()
    kw = c.load_keywords()
    rows, seen = [], set()
    for p in sorted(glob.glob(c.path("output", "hiring", "raw", a.date, "*.jsonl"))):
        for it in c.load_jsonl(p):
            key = (it["account"], it.get("id") or it.get("url"))
            if it["kind"] != "error" and key in seen:  # same posting returned by several queries
                continue
            seen.add(key)
            rows.append(classify(it, kw, a.date))
    out = c.path("output", "hiring", f"classified_{a.date}.csv")
    c.write_csv(out, rows, FIELDS)
    from collections import Counter
    print(Counter((r["account"], r["outcome"]) for r in rows))
    print("wrote", os.path.relpath(out, c.ROOT))


if __name__ == "__main__":
    main()
