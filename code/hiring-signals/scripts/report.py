"""Write the run outputs from classified_<date>.csv.

Usage: python3 scripts/report.py [--date YYYY-MM-DD] [--no-linkcheck]
Writes in output/hiring/:
  signals_<date>.csv  new Tier 1/2 signals, columns exactly: Date,Account,Signal type,Detail,Source / link,Logged by
  review_<date>.csv   new uncertain items for /review-signals
  run_<date>.md       what was checked, what failed, what needs a manual look, counts per account
  digest_<date>.md    skeleton; Claude fills in the angle lines during /scan-hiring
"""
import argparse
import json
from collections import Counter, defaultdict

import common as c

SIGNAL_FIELDS = ["Date", "Account", "Signal type", "Detail", "Source / link", "Logged by"]
REVIEW_FIELDS = ["account", "title", "posted", "location", "source", "url", "strong_terms", "weak_terms", "vendors",
                 "reason", "decision", "decided_by", "decision_note"]


def first_contact(r):
    s = (r["strong_terms"] + " " + r["title"]).lower()
    if r["signal_type"].startswith("New CISO"):
        return "The newly appointed leader"
    if any(t in s for t in ["red team", "tlpt", "tiber", "purple", "adversary"]):
        return "Head of Red Team / Offensive Security (else CISO)"
    if any(t in s for t in ["ddos", "waf", "load balanc", "loadbalancer", "rate limiting", "network", "netzwerk", "réseau", "scrubbing", "bot management", "lastverteilung"]):
        return "Head of Network Security (else CISO)"
    if any(t in s for t in ["resilien", "résilience", "dora"]):
        return "Head of Operational Resilience (else CISO)"
    return "CISO"


def detail(r):
    parts = [r["title"]]
    if r["location"]:
        parts.append(r["location"])
    if r["posted"]:
        parts.append(f"posted {r['posted']}" + (" (sitemap date)" if "proxy" in r["date_basis"] else ""))
    if r["strong_terms"]:
        parts.append(f"terms: {r['strong_terms']}")
    if r["vendors"]:
        parts.append(f"vendors: {r['vendors']}")
    if r["source"].startswith("via treg"):
        parts.append("via treg/LinkedIn")
    return c.no_em_dash(" | ".join(parts))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=c.today())
    ap.add_argument("--no-linkcheck", action="store_true")
    a = ap.parse_args()
    rows = c.read_csv(c.path("output", "hiring", f"classified_{a.date}.csv"))
    with open(c.path("output", "hiring", "raw", a.date, "_status.json"), encoding="utf-8") as f:
        status = json.load(f)

    new = [r for r in rows if r.get("is_new") == "yes"]
    signals, review, broken = [], [], []
    for r in new:
        if r["outcome"] in ("tier1", "tier2"):
            ok = True if a.no_linkcheck else c.url_ok(r["url"])
            if ok is False:
                broken.append(r)
                r = dict(r, outcome="review", reason=r["reason"] + "; source link did not load")
            else:
                signals.append(r)
                continue
        if r["outcome"] == "review":
            review.append(r)

    c.write_csv(c.path("output", "hiring", f"signals_{a.date}.csv"),
                [{"Date": a.date, "Account": r["account"], "Signal type": r["signal_type"], "Detail": detail(r),
                  "Source / link": r["url"], "Logged by": "Claude"} for r in signals], SIGNAL_FIELDS)
    c.write_csv(c.path("output", "hiring", f"review_{a.date}.csv"),
                [{**{k: r.get(k, "") for k in REVIEW_FIELDS}, "decision": "", "decided_by": "", "decision_note": ""}
                 for r in review], REVIEW_FIELDS)

    # run report
    cnt = Counter((r["account"], r["outcome"]) for r in rows)
    accounts = list(status["accounts"].keys())
    L = [f"# Hiring scan run {a.date}", "", "## Counts per account", "",
         "| Account | Jobs source | Postings | News items | Tier 1 | Tier 2 | Review | Ignore | Expired | Out of scope | Errors |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for acc in accounts:
        st = status["accounts"][acc]
        L.append(f"| {acc} | {st['jobs']['method']}: {st['jobs']['result']} | {st['jobs']['count']} | {st['news']['count']} | "
                 f"{cnt[(acc,'tier1')]} | {cnt[(acc,'tier2')]} | {cnt[(acc,'review')]} | {cnt[(acc,'ignore')]} | "
                 f"{cnt[(acc,'expired')]} | {cnt[(acc,'out_of_scope')]} | {cnt[(acc,'error')]} |")
    L += ["", f"New signals: {len(signals)}. New review items: {len(review)}. treg spend: ${status.get('treg_spent', 0):.5f}.", "",
          "## Failed", ""]
    fails = [(acc, k, st[k]["result"]) for acc, st in status["accounts"].items() for k in ("jobs", "news")
             if st[k]["result"].startswith(("failed", "blocked"))]
    fails += [(r["account"], "item", r["reason"]) for r in rows if r["outcome"] == "error"]
    fails += [(r["account"], "link", f"source link did not load: {r['url']}") for r in broken]
    L += [f"- {a_} ({k}): {msg}" for a_, k, msg in fails] or ["- none"]
    L += ["", "## Needs a manual look", ""]
    L += [f"- {acc}: {m}" for acc, st in status["accounts"].items() for m in st["manual_checks"]] or ["- none"]
    L += ["- Job boards: see sources/job_boards.csv (jobs.ch, StepStone, karriere.at are manual checks)"]
    with open(c.path("output", "hiring", f"run_{a.date}.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")

    # digest skeleton
    by_acc = defaultdict(list)
    for r in signals:
        by_acc[r["account"]].append(r)
    ranked = sorted(by_acc.items(), key=lambda kv: (-sum(x["outcome"] == "tier1" for x in kv[1]), -len(kv[1])))
    D = [f"# Hiring signals digest {a.date}", "",
         f"{len(signals)} new signals across {len(by_acc)} accounts. {len(review)} items wait in review (/review-signals).", "",
         "## Top accounts this week", ""]
    for i, (acc, rs) in enumerate(ranked, 1):
        D += [f"### {i}. {acc}", "",
              "Why: " + "; ".join(f"{x['title']} ({x['strong_terms'] or x['signal_type']})" for x in rs[:3]),
              "", f"First contact role: {first_contact(rs[0])}", "", "Angle: ANGLE_TODO", ""]
        vend = sorted({v for x in rs for v in x["vendors"].split("; ") if v})
        if vend:
            D += [f"Tech stack clues: {', '.join(vend)}", ""]
    if not ranked:
        D += ["No new signals this week.", ""]
    with open(c.path("output", "hiring", f"digest_{a.date}.md"), "w", encoding="utf-8") as f:
        f.write(c.no_em_dash("\n".join(D)) + "\n")
    print(f"signals: {len(signals)}, review: {len(review)}, broken links: {len(broken)}")


if __name__ == "__main__":
    main()
