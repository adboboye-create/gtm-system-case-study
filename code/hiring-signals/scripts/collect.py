"""Collect job postings and leadership news per account.

Usage: python3 scripts/collect.py [--accounts pilot|all|"Name1;Name2"] [--date YYYY-MM-DD] [--treg-budget 0.10]

Reads sources/registry.csv, writes output/hiring/raw/<date>/<account>.jsonl and _status.json.
Every source either succeeds, fails with a reason, or is marked "manual check". Nothing is worked around.
"""
import argparse
import html
import json
import os
import re
import subprocess
import threading
import sys
import urllib.parse

import common as c

DB_API = "https://api-deutschebank.beesite.de/search/?data="
DB_HUMAN = "https://careers.db.com/professionals/search-roles/#/professional/job/{id}"
TREG_ID = "crawl4ai.linkedin.search.jobs"
TREG_QUERIES = ["security", "cyber", "resilience", "network", "DDoS"]
TREG_LOCK = threading.Lock()


def item(account, kind, source, **kw):
    base = {"account": account, "kind": kind, "source": source, "id": "", "title": "", "url": "",
            "posted": "", "date_basis": "", "location": "", "country": "", "text": "", "terms_in_text": None}
    base.update(kw)
    return base


# ---------- job collectors ----------

def collect_recruitee(acc, row):
    data = json.loads(c.http_get(row["endpoint"], accept="application/json"))
    out = []
    for o in data.get("offers", []):
        text = c.strip_html((o.get("description") or "") + "\n" + (o.get("requirements") or ""))
        out.append(item(acc, "posting", "careers_api (Recruitee)", id=str(o.get("id")), title=o.get("title", ""),
                        url=o.get("careers_url", ""), posted=(o.get("published_at") or "")[:10], date_basis="published_at",
                        location=o.get("location", ""), country=(o.get("country_code") or "").upper(), text=text))
    return out


def collect_sf_sitemap(acc, row):
    sm = c.http_get(row["endpoint"])
    entries = re.findall(r"<url>\s*<loc>(.*?)</loc>(?:\s*<lastmod>(.*?)</lastmod>)?", sm, re.S)
    out = []
    for url, lastmod in entries:
        if "/job/" not in url:
            continue
        try:
            b = c.http_get(url)
        except c.Blocked as e:
            out.append(item(acc, "error", "careers_page", url=url, text=str(e)))
            continue
        m = re.search(r'<meta property="og:title" content="([^"]+)"', b)
        title = c.strip_html(m.group(1)) if m else ""
        i = b.find('itemprop="description"')
        desc = c.strip_html(b[i:i + 40000]) if i >= 0 else c.strip_html(b)
        loc = re.search(r'zkb-job-header__cat--location[^>]*>(.*?)</', b, re.S)
        jid = re.search(r"/(\d{6,})/?$", url)
        out.append(item(acc, "posting", "careers_page (SuccessFactors)", id=jid.group(1) if jid else url, title=title,
                        url=url, posted=(lastmod or "")[:10], date_basis="sitemap lastmod (proxy)",
                        location=c.strip_html(loc.group(1)) if loc else "", country="CH", text=desc))
    return out


def collect_db_beesite(acc, row, kw):
    """The API matches description text but returns no description: query term by term, record hits."""
    # The API matches any word of a multi-word value ("red team" matches every job with "team"),
    # and quoting does not help (tested 2026-12-07). So only single-word terms are searchable here.
    terms = [t for cat in ("problem_strong", "problem_weak", "vendor", "leader_role") for t, _ in kw.get(cat, [])
             if not re.search(r"[\s\-/']", t)]
    terms += ["security", "Sicherheit", "cyber"]
    jobs = {}
    for term in dict.fromkeys(terms):
        first = 1
        while True:
            q = {"LanguageCode": "en", "SearchParameters": {"FirstItem": first, "CountItem": 100},
                 "SearchCriteria": [{"CriterionName": "PositionFormattedDescription.Content", "CriterionValue": term}]}
            data = json.loads(c.http_get(DB_API + urllib.parse.quote(json.dumps(q)), accept="application/json"))
            res = data.get("SearchResult", {})
            items = res.get("SearchResultItems", []) or []
            for it in items:
                d = it.get("MatchedObjectDescriptor", {})
                jid = str(d.get("PositionID"))
                locs = d.get("PositionLocation") or [{}]
                j = jobs.setdefault(jid, item(acc, "posting", "careers_api (DB jobs API)", id=jid,
                                              title=c.strip_html(d.get("PositionTitle", "")), url=DB_HUMAN.format(id=jid),
                                              posted=d.get("PublicationStartDate", ""), date_basis="PublicationStartDate",
                                              location=", ".join(filter(None, [locs[0].get("CityName"), locs[0].get("CountryName")])),
                                              country=(locs[0].get("CountryCode") or "").upper(),
                                              text=d.get("ProfessionName", "") or "", terms_in_text=[]))
                if term not in ("security", "Sicherheit", "cyber"):
                    j["terms_in_text"].append(term)
            total = int(res.get("SearchResultCountAll") or 0)
            first += 100
            if first > total or not items:
                break
    return list(jobs.values())


# ---------- ATS readers for auto-detected accounts (sources/registry_auto.csv) ----------

RELEVANT_TITLE = re.compile(r"secur|cyber|sicherheit|s[ée]curit|network|netzwerk|r[ée]seau|resilien|risk|risiko|infrastru|cloud|"
                            r"platform|devops|sre|site reliab|red team|pentest|penetration|soc\b|ciso|it[- ]?ops|betrieb|edge|cdn|waf", re.I)


def _date_ms(ms):
    import datetime as _dt
    try:
        return _dt.datetime.utcfromtimestamp(int(ms) / 1000).date().isoformat()
    except Exception:
        return ""


def collect_greenhouse(acc, row):
    data = json.loads(c.http_get(row["endpoint"], accept="application/json"))
    out = []
    for j in data.get("jobs", []):
        text = c.strip_html(html.unescape(j.get("content") or ""))
        out.append(item(acc, "posting", "careers_api (Greenhouse)", id=str(j.get("id")), title=j.get("title", ""),
                        url=j.get("absolute_url", ""), posted=(j.get("first_published") or j.get("updated_at") or "")[:10],
                        date_basis="first_published" if j.get("first_published") else "updated_at (proxy)",
                        location=(j.get("location") or {}).get("name", ""), country="", text=text))
    return out


def collect_lever(acc, row):
    data = json.loads(c.http_get(row["endpoint"], accept="application/json"))
    out = []
    for j in data if isinstance(data, list) else []:
        parts = [j.get("descriptionPlain") or ""] + [c.strip_html(l.get("text", "") + "\n" + l.get("content", "")) for l in j.get("lists") or []]
        parts.append(j.get("additionalPlain") or "")
        out.append(item(acc, "posting", "careers_api (Lever)", id=j.get("id", ""), title=j.get("text", ""),
                        url=j.get("hostedUrl", ""), posted=_date_ms(j.get("createdAt")), date_basis="createdAt",
                        location=(j.get("categories") or {}).get("location", ""), country=(j.get("country") or "").upper(),
                        text="\n".join(parts)))
    return out


def collect_personio(acc, row):
    x = c.http_get(row["endpoint"])
    base = row["endpoint"].split("/xml")[0]
    out = []
    for pos in re.findall(r"<position>(.*?)</position>", x, re.S):
        g = lambda tag: (re.search(rf"<{tag}>(.*?)</{tag}>", pos, re.S) or [None, ""])[1]
        cdata = lambda v: re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", v, flags=re.S)
        jid = g("id")
        desc = " ".join(cdata(v) for v in re.findall(r"<value>(.*?)</value>", pos, re.S))
        out.append(item(acc, "posting", "careers_api (Personio)", id=jid, title=c.strip_html(cdata(g("name"))),
                        url=f"{base}/job/{jid}", posted=g("createdAt")[:10], date_basis="createdAt",
                        location=c.strip_html(cdata(g("office"))), country="", text=c.strip_html(html.unescape(desc))))
    return out


def collect_smartrecruiters(acc, row):
    out, offset = [], 0
    while True:
        d = json.loads(c.http_get(f"{row['endpoint']}?limit=100&offset={offset}", accept="application/json"))
        content = d.get("content") or []
        for j in content:
            title = j.get("name", "")
            loc = j.get("location") or {}
            base = item(acc, "posting", "careers_api (SmartRecruiters)", id=str(j.get("id")), title=title,
                        url=f"https://jobs.smartrecruiters.com/{(j.get('company') or {}).get('identifier', '')}/{j.get('id')}",
                        posted=(j.get("releasedDate") or "")[:10], date_basis="releasedDate",
                        location=", ".join(filter(None, [loc.get("city"), loc.get("country")])), country=(loc.get("country") or "").upper())
            if RELEVANT_TITLE.search(title):
                try:
                    det = json.loads(c.http_get(f"{row['endpoint']}/{j.get('id')}", accept="application/json"))
                    sec = ((det.get("jobAd") or {}).get("sections") or {})
                    base["text"] = c.strip_html(" ".join((sec.get(k) or {}).get("text", "") for k in
                                                         ("jobDescription", "qualifications", "additionalInformation")))
                    base["url"] = det.get("postingUrl") or base["url"]
                except c.Blocked as e:
                    out.append(item(acc, "error", "careers_api (SmartRecruiters)", url=base["url"], text=str(e)))
            out.append(base)
        offset += 100
        if offset >= int(d.get("totalFound") or 0) or not content:
            break
    return out


def collect_workday(acc, row):
    """Same JSON the Workday careers page itself uses: search by title words, then read each matching job."""
    jobs = {}
    for q in ["security", "cyber", "network", "resilience", "Sicherheit", "Netzwerk", "risk"]:
        d = c.http_post_json(row["endpoint"] + "/jobs", {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": q})
        for p in d.get("jobPostings") or []:
            if p.get("externalPath"):
                jobs.setdefault(p["externalPath"], p)
    out = []
    host = row["endpoint"].split("/wday/")[0]
    site = row["endpoint"].rstrip("/").split("/")[-1]
    for path_, p in jobs.items():
        if not RELEVANT_TITLE.search(p.get("title", "")):
            continue
        try:
            det = json.loads(c.http_get(row["endpoint"] + path_, accept="application/json"))
        except c.Blocked as e:
            out.append(item(acc, "error", "careers_api (Workday)", url=host + path_, text=str(e)))
            continue
        info = det.get("jobPostingInfo") or {}
        out.append(item(acc, "posting", "careers_api (Workday)", id=info.get("jobReqId") or path_, title=info.get("title", ""),
                        url=info.get("externalUrl") or f"{host}/{site}{path_}", posted=(info.get("startDate") or "")[:10],
                        date_basis="startDate", location=info.get("location", ""),
                        country=((info.get("country") or {}).get("alpha2Code") or "").upper(),
                        text=c.strip_html(info.get("jobDescription") or "")))
    return out


def treg_price():
    r = subprocess.run(["treg", "catalog", "get", TREG_ID], capture_output=True, text=True, env=treg_env(), timeout=60)
    m = re.search(r"^price:\s*\$([0-9.]+)", r.stdout, re.M)
    return float(m.group(1)) if m else None


def treg_env():
    env = dict(os.environ)
    env.setdefault("TREG_CONFIG", c.path(".treg", "config.json"))
    env["TREG_TELEMETRY"] = "0"
    return env


def collect_treg_linkedin(acc, row, budget, endpoint=None):
    """Fallback for accounts whose careers site is a manual check, or for terms the primary
    source can't search (spec keys: company, location, terms). Rows tagged via treg/LinkedIn."""
    price = treg_price()
    if price is None:
        raise RuntimeError("could not read treg price")
    spec = dict(p.split("=", 1) for p in (endpoint or row["endpoint"]).split("|") if "=" in p)
    company = spec.get("company") or acc.split()[0]
    locations = spec.get("location", "Switzerland").split(";")
    queries = spec["terms"].split(";") if spec.get("terms") else TREG_QUERIES
    out, spent = [], 0.0
    for loc in locations:
        for q in queries:
            with TREG_LOCK:  # reserve the price before calling, so parallel calls can't overspend
                if price > budget["left"]:
                    out.append(item(acc, "error", "treg/LinkedIn", text=f"treg budget reached before '{q}' in {loc}"))
                    return out, spent
                budget["left"] -= price
            body = json.dumps({"query": f"{company} {q}", "location": loc, "posted": "month", "limit": 25})
            r = subprocess.run(["treg", "call", TREG_ID, "--method", "POST", "--data", body],
                               capture_output=True, text=True, env=treg_env(), timeout=180)
            m = re.search(r"charged \$([0-9.]+)", r.stderr + r.stdout)
            cost = float(m.group(1)) if m else price
            spent += cost
            with TREG_LOCK:
                budget["left"] += price - cost  # settle the reservation to the real charge
            s = r.stdout
            try:
                data, _ = json.JSONDecoder().raw_decode(s[s.find("{"):])
            except Exception:
                out.append(item(acc, "error", "treg/LinkedIn", text=f"unparseable treg reply for '{q}' in {loc}"))
                continue
            for j in data.get("rows") or []:
                if company.lower() not in (j.get("company") or "").lower():
                    continue
                url = (j.get("url") or "").split("?")[0]
                out.append(item(acc, "posting", "via treg/LinkedIn", id=str(j.get("job_id") or url), title=j.get("title", ""),
                                url=url, posted=(j.get("posted_on") or "")[:10], date_basis="LinkedIn posted_on",
                                location=j.get("location", ""), country="", text=j.get("description") or ""))
    return out, spent


# ---------- treg market sweep (W1, decisions.md 2026-12-09) ----------

LEGAL = re.compile(r"\b(ag|se|gmbh|eg|e g|sa|s a|kgaa|plc|ltd)\b")  # legal forms only: country words tell entities apart


def norm_company(name):
    n = (name or "").lower().split("|")[0]
    n = n.replace("ü", "u").replace("ö", "o").replace("ä", "a").replace("é", "e").replace("&", " ")
    n = re.sub(r"[^a-z0-9 ]", " ", n)
    n = LEGAL.sub(" ", n)
    return re.sub(r"\s+", " ", n).strip()


def treg_sweep(kw, account_names, skip, budget, max_pages=4):
    """Search LinkedIn jobs (via treg) by each strong problem term and country, keep jobs whose
    company matches a ready account. Returns {account: [items]} and the dollars spent."""
    index = {}
    for a_ in account_names:
        if a_ not in skip and norm_company(a_):
            index.setdefault(norm_company(a_), a_)  # Clay names are LinkedIn company names
    def match(company):
        return index.get(norm_company(company))  # exact only: prefixes merge different entities
    price = treg_price()
    if price is None:
        raise RuntimeError("could not read treg price")
    plan = []
    langs = {r["term"].strip(): (r.get("lang") or "").strip().lower()
             for r in c.read_csv(c.path("signals", "keywords.csv")) if r.get("category") == "problem_strong"}
    for term, _rx in kw.get("problem_strong", []):
        lang = langs.get(term, "")
        countries = {"fr": ["Switzerland"], "de": ["Germany", "Austria", "Switzerland"]}.get(
            lang, ["Germany", "Austria", "Switzerland", "Liechtenstein"])
        plan += [(term, loc) for loc in countries]
    found, seen, spent = {}, set(), 0.0
    stop = False

    def one(term, loc):
        nonlocal spent, stop
        for page in range(max_pages):
            with TREG_LOCK:
                if stop or price > budget["left"]:
                    stop = True
                    return
                budget["left"] -= price
            body = json.dumps({"query": term, "location": loc, "limit": 25, "start": page * 25})
            r = subprocess.run(["treg", "call", TREG_ID, "--method", "POST", "--data", body],
                               capture_output=True, text=True, env=treg_env(), timeout=180)
            m = re.search(r"charged \$([0-9.]+)", r.stderr + r.stdout)
            cost = float(m.group(1)) if m else price
            try:
                data, _ = json.JSONDecoder().raw_decode(r.stdout[r.stdout.find("{"):])
                rows_ = data.get("rows") or []
            except Exception:
                rows_ = []
                cost = 0.0  # failed runs are free (treg price note)
            with TREG_LOCK:
                spent += cost
                budget["left"] += price - cost
                for j in rows_:
                    acc = match(j.get("company"))
                    url = (j.get("url") or "").split("?")[0]
                    if not acc or url in seen:
                        continue
                    seen.add(url)
                    found.setdefault(acc, []).append(item(
                        acc, "posting", "via treg/LinkedIn", id=str(j.get("job_id") or url), title=j.get("title", ""),
                        url=url, posted=(j.get("posted_on") or "")[:10], date_basis="LinkedIn posted_on",
                        location=j.get("location", ""), country="", text=j.get("description") or ""))
            if len(rows_) < 25:
                return

    import concurrent.futures as cf
    with cf.ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda tl: one(*tl), plan))
    return found, spent


ATS_READERS = {"greenhouse": collect_greenhouse, "lever": collect_lever, "personio": collect_personio,
               "smartrecruiters": collect_smartrecruiters, "workday": collect_workday}


# ---------- news collector ----------

def collect_news_links(acc, row, kw):
    b = c.http_get(row["news_url"])
    out = []
    for href, inner in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', b, re.S):
        text = c.strip_html(inner)
        if len(text) < 15:
            continue
        if c.find_terms(text, kw, "leader_role"):
            url = urllib.parse.urljoin(row["news_url"], href)
            out.append(item(acc, "news", "press page", id=url, title=text, url=url, text=text))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--accounts", default="pilot")
    ap.add_argument("--date", default=c.today())
    ap.add_argument("--treg-budget", type=float, default=0.10)
    ap.add_argument("--accounts-file", help="CSV with an account column (e.g. the Clay ready list); overrides --accounts")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--treg-sweep", action="store_true",
                    help="search LinkedIn jobs via treg by strong term and country, match to the accounts file")
    ap.add_argument("--treg-manual", action="store_true",
                    help="treg LinkedIn fallback (security, resilience) for auto-registry accounts still on manual check")
    a = ap.parse_args()

    accounts = c.read_csv(c.path("accounts.csv"))
    if a.accounts_file:
        names = {r["account"] for r in c.read_csv(a.accounts_file)}
    elif a.accounts == "pilot":
        names = {r["account"] for r in accounts if r.get("pilot") == "yes"}
    elif a.accounts == "all":
        names = {r["account"] for r in accounts}
    else:
        names = set(a.accounts.split(";"))
    kw = c.load_keywords()
    budget = {"left": a.treg_budget}
    status = {"date": a.date, "accounts": {}, "treg_spent": 0.0}
    rawdir = c.path("output", "hiring", "raw", a.date)

    rows = c.read_csv(c.path("sources", "registry.csv"))
    hand = {r["account"] for r in rows}
    auto_p = c.path("sources", "registry_auto.csv")
    if os.path.exists(auto_p):
        rows += [r for r in c.read_csv(auto_p) if r["account"] not in hand]
    rows = [r for r in rows if r["account"] in names]
    if a.treg_manual and a.accounts_file:
        cc = {r["account"]: r.get("country", "") for r in c.read_csv(a.accounts_file)}
        cname = {"CH": "Switzerland", "DE": "Germany", "AT": "Austria", "LI": "Liechtenstein"}
        for r in rows:
            if r["account"] not in hand and r["fetch_method"] == "manual" and not r.get("fallback"):
                short = re.sub(r"\s*[|(].*$", "", r["account"])
                short = re.sub(r"\b(AG|SE|GmbH|eG|e\.G\.|S\.A\.|SA|KGaA|plc|Group|Holding)\b\.?", "", short).strip(" ,-")
                r["fallback"] = f"treg_linkedin|company={short}|location={cname.get(cc.get(r['account']), 'Germany')}|terms=security;resilience"
    lock = threading.Lock()
    sweep = {}
    if a.treg_sweep:
        readable = {"recruitee", "sf_sitemap", "db_beesite"} | set(ATS_READERS)
        skip = {r["account"] for r in rows if r["fetch_method"] in readable}
        print(f"treg sweep over {len(names) - len(skip)} accounts ...", flush=True)
        sweep, sp = treg_sweep(kw, names, skip, budget)
        status["treg_spent"] += sp
        status["treg_sweep"] = {"spent": round(sp, 5), "accounts_matched": len(sweep),
                                "postings": sum(len(v) for v in sweep.values())}
        print(f"treg sweep: ${sp:.5f}, {status['treg_sweep']['postings']} postings at {len(sweep)} accounts", flush=True)

    def run_one(row):
        acc = row["account"]
        st = {"jobs": {"method": row["fetch_method"], "result": "", "count": 0},
              "news": {"method": row["news_method"], "result": "", "count": 0}, "manual_checks": []}
        items = []
        print(f"[{acc}] jobs via {row['fetch_method']} ...", flush=True)
        try:
            if row["fetch_method"] == "recruitee":
                got = collect_recruitee(acc, row)
            elif row["fetch_method"] == "sf_sitemap":
                got = collect_sf_sitemap(acc, row)
            elif row["fetch_method"] == "db_beesite":
                got = collect_db_beesite(acc, row, kw)
            elif row["fetch_method"] in ATS_READERS:
                got = ATS_READERS[row["fetch_method"]](acc, row)
            elif row["fetch_method"] == "treg_linkedin":
                got, spent = collect_treg_linkedin(acc, row, budget)
                with lock:
                    status["treg_spent"] += spent
                st["manual_checks"].append(f"Careers site: {row['careers_url']} ({row['notes'][:120]})")
            else:
                got = []
                st["manual_checks"].append(f"Careers site: {row['careers_url']}")
            items += got
            st["jobs"].update(result="ok", count=sum(1 for i in got if i["kind"] == "posting"))
            errs = [i for i in got if i["kind"] == "error"]
            if errs:
                st["jobs"]["result"] = f"ok with {len(errs)} errors"
        except c.Blocked as e:
            st["jobs"]["result"] = f"blocked: {e}"
            st["manual_checks"].append(f"Careers site blocked: {row['careers_url']}")
        except Exception as e:
            st["jobs"]["result"] = f"failed: {type(e).__name__}: {e}"
        fb = row.get("fallback") or ""
        if fb.startswith("treg_linkedin|"):
            print(f"[{acc}] fallback via treg_linkedin ...", flush=True)
            try:
                got, spent = collect_treg_linkedin(acc, row, budget, endpoint=fb)
                with lock:
                    status["treg_spent"] += spent
                items += got
                st["fallback"] = {"method": "treg_linkedin", "result": "ok", "count": sum(1 for i in got if i["kind"] == "posting"),
                                  "spent": round(spent, 5)}
            except Exception as e:
                st["fallback"] = {"method": "treg_linkedin", "result": f"failed: {type(e).__name__}: {e}", "count": 0}
        if acc in sweep:
            items += sweep[acc]
            st["treg_sweep"] = len(sweep[acc])
        if "(Erste Digital only)" in (row.get("status") or ""):
            st["manual_checks"].append(f"Main careers portal: {row['careers_url']}")

        print(f"[{acc}] news via {row['news_method']} ...", flush=True)
        try:
            if row.get("news_method") == "html_links":
                got = collect_news_links(acc, row, kw)
                items += got
                st["news"].update(result="ok", count=len(got))
            elif row.get("news_url"):
                st["news"]["result"] = "manual check"
                st["manual_checks"].append(f"Press page: {row['news_url']}")
            else:
                st["news"]["result"] = "not set up"
        except c.Blocked as e:
            st["news"]["result"] = f"blocked: {e}"
            st["manual_checks"].append(f"Press page blocked: {row['news_url']}")
        except Exception as e:
            st["news"]["result"] = f"failed: {type(e).__name__}: {e}"
            st["manual_checks"].append(f"Press page failed: {row['news_url']}")

        if items:  # no file for accounts with nothing found (keeps raw/ readable)
            c.write_jsonl(os.path.join(rawdir, c.slug(acc) + ".jsonl"), items)
        with lock:
            status["accounts"][acc] = st
        print(f"[{acc}] jobs: {st['jobs']['result']} ({st['jobs']['count']}), news: {st['news']['result']} ({st['news']['count']})", flush=True)

    import concurrent.futures as cf
    os.makedirs(rawdir, exist_ok=True)
    treg_rows = [r for r in rows if r["fetch_method"] == "treg_linkedin" or (r.get("fallback") or "").startswith("treg_linkedin|")]
    other = [r for r in rows if r not in treg_rows]
    with cf.ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(run_one, other))
    with cf.ThreadPoolExecutor(min(a.workers, 6)) as ex:  # budget reserved under TREG_LOCK
        list(ex.map(run_one, treg_rows))
    with open(os.path.join(rawdir, "_status.json"), "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=2)
    print(f"treg spent: ${status['treg_spent']:.5f}")


if __name__ == "__main__":
    sys.exit(main())
