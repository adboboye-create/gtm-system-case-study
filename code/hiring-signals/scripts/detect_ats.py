"""Find which job platform (ATS) each account uses, from the company's own website.

Usage: python3 scripts/detect_ats.py --accounts-file output/data/w1_ready_accounts.csv [--workers 12] [--only-new]

Reads a CSV with columns account,domain (others ignored). For each domain it fetches the home page and
up to 3 career links found on it (plus /karriere and /careers if none), all through common.http_get
(robots.txt respected, per-host delay, no workarounds). It looks for links to a known job platform.
Writes sources/registry_auto.csv in the registry format. Readable platforms get a fetch_method that
collect.py supports; everything else is "manual check" with the reason.
"""
import argparse
import concurrent.futures as cf
import os
import re
import urllib.parse

import json

import common as c

FIELDS = ["account", "domain", "careers_url", "ats", "fetch_method", "endpoint", "robots_ok", "news_url",
          "news_method", "status", "checked_on", "notes", "fallback"]

# platform -> (regex on page html, fetch_method or None if not readable yet, endpoint builder)
PLATFORMS = [
    ("Personio", re.compile(r"https?://([a-z0-9-]+)\.jobs\.personio\.(?:de|com)", re.I), "personio",
     lambda m: f"https://{m.group(1).lower()}.jobs.personio.de/xml?language=en"),
    ("Greenhouse", re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board(?:/js)?\?for=)?([A-Za-z0-9_-]+)", re.I),
     "greenhouse", lambda m: f"https://boards-api.greenhouse.io/v1/boards/{m.group(1).lower()}/jobs?content=true"),
    ("Lever", re.compile(r"jobs\.(eu\.)?lever\.co/([A-Za-z0-9_-]+)", re.I), "lever",
     lambda m: f"https://api.{'eu.' if m.group(1) else ''}lever.co/v0/postings/{m.group(2)}?mode=json"),
    ("Recruitee", re.compile(r"https?://([a-z0-9-]+)\.recruitee\.com", re.I), "recruitee",
     lambda m: f"https://{m.group(1).lower()}.recruitee.com/api/offers/"),
    # SmartRecruiters: api.smartrecruiters.com disallows /v1/ in robots.txt (checked 2026-12-09): manual check.
    ("SmartRecruiters", re.compile(r"(?:careers|jobs)\.smartrecruiters\.com/[A-Za-z0-9_-]+", re.I), None, None),
    ("Workday", re.compile(r"https?://([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)", re.I),
     "workday", lambda m: f"https://{m.group(1)}.{m.group(2)}.myworkdayjobs.com/wday/cxs/{m.group(1)}/{m.group(3)}"),
    # Detected but no reader yet: manual check, with the platform named.
    ("SuccessFactors", re.compile(r"career\d*\.successfactors\.(?:com|eu)|jobs\.sap\.com|\.jobs2web\.com", re.I), None, None),
    ("softgarden", re.compile(r"[a-z0-9-]+\.softgarden\.io", re.I), None, None),
    ("d.vinci", re.compile(r"[a-z0-9-]+\.dvinci(?:-hr)?\.(?:de|com)", re.I), None, None),
    ("rexx", re.compile(r"[a-z0-9-]+\.rexx-systems\.com", re.I), None, None),
    ("JOIN", re.compile(r"join\.com/companies/[a-z0-9-]+", re.I), None, None),
    ("Taleo", re.compile(r"\.taleo\.net", re.I), None, None),
    ("Avature", re.compile(r"\.avature\.net", re.I), None, None),
    ("umantis", re.compile(r"\.umantis\.com", re.I), None, None),
]
BAD_SLUGS = {"embed", "js", "v1", "api", "www", "jobs", "careers", "static"}
CAREER_LINK = re.compile(r'href="([^"#]+)"[^>]*>(?:(?!</a>).){0,200}?(karriere|career|jobs|stellen|offene stellen|join us|vacanc)', re.I | re.S)
JOBS_LINK = re.compile(r'href="([^"#]+)"[^>]*>(?:(?!</a>).){0,200}?(alle jobs|all jobs|offene stellen|open positions|open roles|stellenangebote|view jobs|jobs ansehen|zu den jobs|job openings|aktuelle jobs|stellenb[oö]rse|jobb[oö]rse)', re.I | re.S)
CAREER_HREF = re.compile(r'href="([^"#]*(?:karriere|career|jobs|stellen|vacanc)[^"#]*)"', re.I)


def find_platform(page):
    for name, rx, method, build in PLATFORMS:
        for m in rx.finditer(page):
            slug = (m.groups() or [""])[-1] if method else ""
            if method and slug.lower() in BAD_SLUGS:
                continue
            return name, method, build(m) if build else "", m.group(0)
    return None


def fetch(url):
    try:
        return c.http_get(url), None
    except c.Blocked as e:
        return None, f"blocked: {e}"
    except Exception as e:
        return None, f"{type(e).__name__}"


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower().replace("ü", "u").replace("ö", "o").replace("ä", "a"))


def _name_match(account, name):
    a, n = _norm(account), _norm(name)
    return bool(a and n) and (a.startswith(n) or n.startswith(a) or a[:8] == n[:8])


def probe(acc, domain):
    """Ask public job-platform APIs whether a board exists under the company's own name.
    Accepted only if the platform names the company, or the slug is exactly the domain's main label."""
    root = domain.split(".")[-2] if domain.count(".") >= 1 else domain
    slugs = list(dict.fromkeys([root, _norm(acc.split("|")[0])]))
    for s in slugs:
        if len(s) < 4:
            continue
        exact = s == root
        try:
            b = json.loads(c.http_get(f"https://boards-api.greenhouse.io/v1/boards/{s}", accept="application/json"))
            if b.get("name") and (_name_match(acc, b["name"]) or exact):
                return "Greenhouse", "greenhouse", f"https://boards-api.greenhouse.io/v1/boards/{s}/jobs?content=true", f"board name {b['name']}"
        except Exception:
            pass
        if exact:
            for host in ("api.lever.co", "api.eu.lever.co"):
                try:
                    d = json.loads(c.http_get(f"https://{host}/v0/postings/{s}?mode=json&limit=1", accept="application/json"))
                    if isinstance(d, list) and d:
                        return "Lever", "lever", f"https://{host}/v0/postings/{s}?mode=json", f"slug {s} = domain"
                except Exception:
                    pass
            try:
                x = c.http_get(f"https://{s}.jobs.personio.de/xml?language=en")
                if "<workzag-jobs" in x and "<position>" in x:
                    return "Personio", "personio", f"https://{s}.jobs.personio.de/xml?language=en", f"slug {s} = domain"
            except Exception:
                pass
            try:
                d = json.loads(c.http_get(f"https://{s}.recruitee.com/api/offers/", accept="application/json"))
                if d.get("offers"):
                    return "Recruitee", "recruitee", f"https://{s}.recruitee.com/api/offers/", f"slug {s} = domain"
            except Exception:
                pass
    return None


def detect(acc, domain):
    tried, notes, blocked = [], [], False
    home = f"https://{domain}/"
    page, err = fetch(home)
    if page is None:
        page, err2 = fetch(f"https://www.{domain}/")
        home = f"https://www.{domain}/"
        if page is None:
            notes.append(f"home page: {err2 or err}")
            blocked = "blocked" in (err2 or err or "")
    pages = []
    if page:
        pages.append((home, page))
        links = [h.replace("&amp;", "&") for h, _ in CAREER_LINK.findall(page)] + [h.replace("&amp;", "&") for h in CAREER_HREF.findall(page)]
        seen = []
        for h in links:
            u = urllib.parse.urljoin(home, h)
            if u not in seen and not u.startswith("mailto:") and "linkedin.com" not in u:
                seen.append(u)
        for u in seen[:3]:
            p2, e2 = fetch(u)
            tried.append(u)
            if p2:
                pages.append((u, p2))
                if find_platform(p2):
                    break
                for h, _ in JOBS_LINK.findall(p2)[:2]:
                    u3 = urllib.parse.urljoin(u, h.replace("&amp;", "&"))
                    if u3 in tried or "linkedin.com" in u3:
                        continue
                    tried.append(u3)
                    p3, _ = fetch(u3)
                    if p3:
                        pages.append((u3, p3))
                        if find_platform(p3):
                            break
                if any(find_platform(p) for _, p in pages):
                    break
            elif e2:
                notes.append(f"{u}: {e2}")
    if not any(find_platform(p) for _, p in pages):
        for suffix in ("karriere", "careers"):
            u = urllib.parse.urljoin(home, suffix)
            if u in tried:
                continue
            p2, e2 = fetch(u)
            if p2:
                pages.append((u, p2))
                if find_platform(p2):
                    break
    for url, p in pages:
        hit = find_platform(p)
        if hit:
            name, method, endpoint, evidence = hit
            row = {"account": acc, "domain": domain, "careers_url": url, "ats": name, "endpoint": endpoint,
                   "robots_ok": "checked per request", "news_url": "", "news_method": "manual",
                   "checked_on": c.today(), "fallback": ""}
            if method:
                row.update(fetch_method=method, status="automated", notes=f"Detected from {url} ({evidence[:80]})")
            else:
                row.update(fetch_method="manual", status="manual check",
                           notes=f"{name} detected from {url}; no reader for {name} yet")
            return row
    hit = probe(acc, domain)
    if hit:
        name, method, endpoint, evidence = hit
        return {"account": acc, "domain": domain, "careers_url": next((u for u, _ in pages[1:]), ""), "ats": name,
                "fetch_method": method, "endpoint": endpoint, "robots_ok": "checked per request", "news_url": "",
                "news_method": "manual", "status": "automated", "checked_on": c.today(), "fallback": "",
                "notes": f"Found by asking {name} directly ({evidence})"}
    careers = next((u for u, _ in pages[1:]), "")
    why = "; ".join(notes) or ("no job platform link found on the home page or career pages" if pages else "site not reachable")
    return {"account": acc, "domain": domain, "careers_url": careers, "ats": "unknown", "fetch_method": "manual",
            "endpoint": "", "robots_ok": "blocked" if blocked else "", "news_url": "", "news_method": "manual",
            "status": "manual check", "checked_on": c.today(), "notes": why[:300], "fallback": ""}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--accounts-file", required=True)
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--only-new", action="store_true", help="skip domains already in registry_auto.csv")
    a = ap.parse_args()
    out_path = c.path("sources", "registry_auto.csv")
    done = {r["domain"]: r for r in c.read_csv(out_path)} if os.path.exists(out_path) else {}
    hand = {r["account"] for r in c.read_csv(c.path("sources", "registry.csv"))}
    todo = [r for r in c.read_csv(a.accounts_file)
            if r.get("domain") and r["account"] not in hand and not (a.only_new and r["domain"] in done)]
    rows = dict(done)
    with cf.ThreadPoolExecutor(a.workers) as ex:
        futs = {ex.submit(detect, r["account"], r["domain"].strip().lower()): r for r in todo}
        for i, f in enumerate(cf.as_completed(futs), 1):
            r = futs[f]
            try:
                row = f.result()
            except Exception as e:
                row = {"account": r["account"], "domain": r["domain"], "fetch_method": "manual", "status": "manual check",
                       "ats": "unknown", "checked_on": c.today(), "notes": f"detect failed: {type(e).__name__}"}
            rows[row["domain"]] = row
            print(f"[{i}/{len(todo)}] {row['account']}: {row['ats']} ({row['status']})", flush=True)
            if i % 25 == 0:
                c.write_csv(out_path, sorted(rows.values(), key=lambda x: x["account"]), FIELDS)
    c.write_csv(out_path, sorted(rows.values(), key=lambda x: x["account"]), FIELDS)
    n = sum(1 for r in rows.values() if r["status"] == "automated")
    print(f"done: {len(rows)} accounts, {n} automated, {len(rows) - n} manual check -> {out_path}")


if __name__ == "__main__":
    main()
