"""Shared helpers for the hiring-signals pipeline. Standard library only."""
import csv
import datetime as dt
import html
import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "output", "hiring")
USER_AGENT = "Mozilla/5.0 (compatible; gtm-hiring-signals/0.1)"
MIN_DELAY_S = 3.0  # per host
REGION = {"CH", "DE", "AT", "LI"}

_CAFILE = "/etc/ssl/cert.pem" if os.path.exists("/etc/ssl/cert.pem") else None
SSL_CTX = ssl.create_default_context(cafile=_CAFILE)
_last_hit = {}
_robots = {}


class Blocked(Exception):
    """Site refused us (robots.txt, 403/429, bot challenge). Never worked around."""


def today():
    return dt.date.today().isoformat()


def path(*parts):
    return os.path.join(ROOT, *parts)


def read_csv(p):
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(p, rows, fields):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def slug(name):
    s = re.sub(r"[^a-z0-9]+", "-", name.lower().replace("ü", "ue").replace("ö", "oe").replace("ä", "ae"))
    return s.strip("-")


_host_locks = {}
_locks_guard = threading.Lock()


def _throttle(host):
    """At most one request per host every MIN_DELAY_S, also across threads."""
    with _locks_guard:
        lock = _host_locks.setdefault(host, threading.Lock())
    with lock:
        wait = MIN_DELAY_S - (time.time() - _last_hit.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        _last_hit[host] = time.time()


def _raw_get(url, accept=None, timeout=30):
    headers = {"User-Agent": USER_AGENT}
    if accept:
        headers["Accept"] = accept
    req = urllib.request.Request(url, headers=headers)
    return urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX)


def robots_allows(url):
    """True if robots.txt allows our user agent to fetch url. Missing robots.txt means allowed."""
    p = urllib.parse.urlsplit(url)
    base = f"{p.scheme}://{p.netloc}"
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            _throttle(p.netloc)
            with _raw_get(base + "/robots.txt") as r:
                rp.parse(r.read().decode("utf-8", "replace").splitlines())
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                rp.disallow_all = True
            else:
                rp.allow_all = True
        except Exception:
            rp.allow_all = True
        _robots[base] = rp
    return _robots[base].can_fetch(USER_AGENT, url)


def http_get(url, accept=None):
    """Polite GET: robots.txt check, per-host delay, no retries around blocks."""
    if not robots_allows(url):
        raise Blocked(f"robots.txt disallows {url}")
    host = urllib.parse.urlsplit(url).netloc
    _throttle(host)
    try:
        with _raw_get(url, accept) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in (403, 429) or e.headers.get("Cf-Mitigated"):
            raise Blocked(f"HTTP {e.code} {e.headers.get('Cf-Mitigated') or ''} at {url}".strip())
        raise


def http_post_json(url, body):
    """Polite JSON POST, same rules as http_get (used where the site's own page POSTs, e.g. Workday search)."""
    if not robots_allows(url):
        raise Blocked(f"robots.txt disallows {url}")
    host = urllib.parse.urlsplit(url).netloc
    _throttle(host)
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"User-Agent": USER_AGENT, "Content-Type": "application/json",
                                          "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30, context=SSL_CTX) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code in (403, 429) or e.headers.get("Cf-Mitigated"):
            raise Blocked(f"HTTP {e.code} {e.headers.get('Cf-Mitigated') or ''} at {url}".strip())
        raise


def url_ok(url):
    """Lightweight link check for report.py. LinkedIn links are not fetched (rule: no LinkedIn scraping)."""
    if "linkedin.com" in url:
        return None
    try:
        http_get(url)
        return True
    except Exception:
        return False


def strip_html(s):
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s or "")
    s = re.sub(r"(?s)<br\s*/?>|</p>|</li>|</h\d>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"[ \t\r\f\v]+", " ", s).strip()


def load_keywords():
    rows = read_csv(path("signals", "keywords.csv"))
    kw = {}
    for r in rows:
        term = r["term"].strip()
        rx = re.compile(r"(?<![\w-])" + re.escape(term) + r"(?![\w])", re.IGNORECASE)
        kw.setdefault(r["category"], []).append((term, rx))
    return kw


def find_terms(text, kw, category):
    return sorted({t for t, rx in kw.get(category, []) if rx.search(text or "")})


def load_jsonl(p):
    with open(p, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(p, items):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")


def no_em_dash(s):
    return (s or "").replace("—", " - ").replace("–", "-")
