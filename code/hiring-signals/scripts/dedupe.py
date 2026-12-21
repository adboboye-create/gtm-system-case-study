"""Mark which strong and review items are new, using output/hiring/seen.csv as state.

Usage: python3 scripts/dedupe.py [--date YYYY-MM-DD]
A posting seen before (same source id, else same URL) is not a new signal. A repost with the same
account, normalised title and location within 30 days of the last sighting is also not new.
Adds column is_new to classified_<date>.csv and updates seen.csv.
"""
import argparse
import datetime as dt
import re

import common as c

SEEN_FIELDS = ["key", "title_key", "account", "title", "url", "outcome", "first_seen", "last_seen"]
TRACKED = {"tier1", "tier2", "review"}
REPOST_DAYS = 30


def norm_title(account, title, location):
    t = re.sub(r"\(.*?\)|[^a-z0-9äöüéèàç ]", " ", (title or "").lower())
    t = re.sub(r"\b(m|w|d|f|x|all genders|wmd|fmd|mwd|100|80)\b", " ", t)
    return f"{account}|{' '.join(t.split())}|{(location or '').lower().strip()}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=c.today())
    a = ap.parse_args()
    run = dt.date.fromisoformat(a.date)
    seen_p = c.path("output", "hiring", "seen.csv")
    try:
        seen = c.read_csv(seen_p)
    except FileNotFoundError:
        seen = []
    by_key = {s["key"]: s for s in seen}
    by_title = {s["title_key"]: s for s in seen}

    cls_p = c.path("output", "hiring", f"classified_{a.date}.csv")
    rows = c.read_csv(cls_p)
    new_count = 0
    for r in rows:
        r["is_new"] = ""
        if r["outcome"] not in TRACKED:
            continue
        key = f"{r['account']}|{r['id'] or r['url']}"
        tkey = norm_title(r["account"], r["title"], r["location"])
        prev = by_key.get(key)
        if not prev and tkey in by_title:
            last = dt.date.fromisoformat(by_title[tkey]["last_seen"])
            if (run - last).days <= REPOST_DAYS and by_title[tkey]["last_seen"] != a.date:
                prev = by_title[tkey]
        if prev and prev["first_seen"] != a.date:
            r["is_new"] = "no"
            prev["last_seen"] = a.date
        else:
            r["is_new"] = "yes"
            new_count += 1
            entry = prev or {"key": key, "title_key": tkey, "account": r["account"], "title": r["title"],
                             "url": r["url"], "outcome": r["outcome"], "first_seen": a.date}
            entry["last_seen"] = a.date
            by_key[key] = entry
            by_title[tkey] = entry

    c.write_csv(cls_p, rows, list(rows[0].keys()) if rows else ["is_new"])
    c.write_csv(seen_p, list(by_key.values()), SEEN_FIELDS)
    print(f"new tracked items: {new_count}; seen.csv now {len(by_key)} entries")


if __name__ == "__main__":
    main()
