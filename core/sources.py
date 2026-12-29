"""Where jobs come from. Each fetcher returns a list of plain dicts:
title, company, location, url, desc, date, exp_raw, source, direct, contact, jtype.
One failing query or board never stops the others; failures go to `log`."""
import datetime as dt, html, json, re, sqlite3, sys, time, urllib.request

from . import linkedin

BOARDS = ("indeed", "linkedin", "naukri", "glassdoor")


def clean(v):
    return "" if v is None or (isinstance(v, float) and v != v) else html.unescape(str(v))


def _log(msg):
    print(msg, file=sys.stderr)


def _linkedin_search(scrape_jobs, kw, t):
    """Cards only (core/linkedin.py fetches descriptions later). A refusal is raised so Run details shows it, and ends LinkedIn for this run."""
    if t.get("_li_blocked"):
        raise linkedin.Blocked("skipped: LinkedIn refused an earlier query in this run")
    kw["hours_old"] = t.get("_li_hours") or kw["hours_old"]
    with linkedin.watch() as messages:
        df = scrape_jobs(**kw)
    if linkedin.is_blocked(messages):
        t["_li_blocked"] = True
        if not len(df):
            raise linkedin.Blocked(linkedin.TRY_LATER)
    else:
        linkedin.pause(linkedin.QUERY_PAUSE)
    return df


def jobspy_query(site, title, t):
    """One board, one search term. Raises on failure (the runner records the error text)."""
    from jobspy import scrape_jobs  # lazy: other commands run without it
    kw = dict(site_name=site, search_term=title, location="India", results_wanted=t["results_per_query"],
              hours_old=t["hours_old"], country_indeed="India", verbose=0)
    if site == "naukri":
        kw["fetch_description"] = True
    if site == "linkedin":
        df = _linkedin_search(scrape_jobs, kw, t)
    else:
        df = scrape_jobs(**kw)
    return [dict(title=clean(r.get("title")), company=clean(r.get("company")),
                 location=clean(r.get("location")), url=clean(r.get("job_url")),
                 desc=clean(r.get("description")), date=clean(r.get("date_posted")),
                 exp_raw=clean(r.get("experience_range")), source=site,
                 direct=clean(r.get("job_url_direct")), contact=clean(r.get("emails")),
                 jtype=clean(r.get("job_type"))) for r in df.to_dict("records")]


def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "job-pipeline/0.2"})
    return json.load(urllib.request.urlopen(req, timeout=40))


def ats_board(kind, slug):
    """One company board on Greenhouse, Lever or Ashby."""
    out = []
    if kind == "greenhouse":
        d = http_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
        for j in d["jobs"]:
            out.append(dict(title=j["title"], company=slug, location=(j.get("location") or {}).get("name", ""),
                            url=j["absolute_url"], desc=html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(j.get("content", "")))),
                            date=(j.get("first_published") or j.get("updated_at") or "")[:10], exp_raw="", source="greenhouse"))
    elif kind == "lever":
        for j in http_json(f"https://api.lever.co/v0/postings/{slug}?mode=json"):
            out.append(dict(title=j["text"], company=slug, location=(j.get("categories") or {}).get("location") or "",
                            url=j["hostedUrl"], desc=j.get("descriptionPlain", ""),
                            date=(dt.datetime.fromtimestamp(j["createdAt"] / 1000).date().isoformat() if j.get("createdAt") else ""),
                            exp_raw="", source="lever"))
    elif kind == "ashby":
        for j in http_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")["jobs"]:
            out.append(dict(title=j["title"], company=slug, location=j.get("location") or "",
                            url=j.get("jobUrl", ""), desc=j.get("descriptionPlain", ""),
                            date=(j.get("publishedAt") or "")[:10], exp_raw="", source="ashby"))
    return out


REMOTE_TAG = "Remote (Worldwide)"
REMOTE_OK = re.compile(r"worldwide|anywhere|global|india|apac|asia|^\s*$", re.I)  # roles open to a candidate in India


def _strip(h):
    return html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(h or "")))


def remotive_query(title, t):
    """Remotive remote-jobs API, one search term. Only roles open to candidates in India are kept."""
    from urllib.parse import quote
    d = http_json(f"https://remotive.com/api/remote-jobs?search={quote(title)}&limit={int(t['results_per_query']) * 3}")
    return [dict(title=j["title"], company=j.get("company_name", ""), location=REMOTE_TAG, url=j["url"], desc=_strip(j.get("description")),
                 date=(j.get("publication_date") or "")[:10], exp_raw="", source="remotive", jtype=j.get("job_type", ""))
            for j in d.get("jobs", []) if REMOTE_OK.search(j.get("candidate_required_location") or "")][:int(t["results_per_query"])]


def remoteok_feed(t):
    """RemoteOK public feed (the whole feed in one request; the title filter runs at ingest). Keep the link back to RemoteOK."""
    d = http_json("https://remoteok.com/api")
    return [dict(title=j["position"], company=j.get("company", ""), location=REMOTE_TAG, url=j.get("url") or j.get("apply_url", ""),
                 desc=_strip(j.get("description")), date=(j.get("date") or "")[:10], exp_raw="", source="remoteok")
            for j in d if isinstance(j, dict) and j.get("position") and REMOTE_OK.search(j.get("location") or "")]


ALERT_BOARDS = ("naukri", "indeed", "wellfound", "foundit")
ALERT_READER = None  # set by scripts/gmail.py: (profile dir, board, days) -> [{"date", "html"}, ...] newest first


def alert_jobs(board, t):
    """Jobs from one board's job-alert emails in the person's Gmail. Needs the Gmail connection (scripts/gmail.py registers the reader)."""
    from . import alerts
    if ALERT_READER is None:
        raise RuntimeError("The Gmail reader is not loaded (start the UI server, and connect Google with Gmail allowed).")
    recs = []
    for m in ALERT_READER(t["_profile"], board, int(t.get("alert_days", 14))):
        recs += alerts.parse(board, m["html"], m["date"])
    return alerts.dedupe(recs)


def job_scout(t):
    """Read Job-Scout's SQLite file read-only. It stores only short snippets."""
    c = sqlite3.connect(f"file:{t['job_scout_db']}?mode=ro", uri=True)
    try:
        rows = c.execute("select title, company, location, jobUrl, snippet, capturedAt, sourceBoard from jobs").fetchall()
    finally:
        c.close()
    return [dict(title=a, company=b, location=l, url=u, desc=s or "", date=(ts or "")[:10],
                 exp_raw="", source=f"scout-{sb}") for a, b, l, u, s, ts, sb in rows]


def indeed_targets(t):
    """Targets as Indeed searches them. Indeed returns up to 100 jobs per request, so it can search wider than the other boards:
    `indeed` in targets.json replaces results_per_query and hours_old and adds extra_titles, for Indeed only."""
    own = t.get("indeed") or {}
    have = {x.lower() for x in t["titles"]}
    return dict(t, **{k: own[k] for k in ("results_per_query", "hours_old") if k in own},
                titles=t["titles"] + [x for x in own.get("extra_titles", []) if x.lower() not in have])


def units(t):
    """The fetch plan: a list of (platform, query label, callable returning records). One unit = one request that can
    fail on its own; the runner reports each unit separately."""
    sites = t["sites"]
    out = []
    for site in (s for s in sites if s in BOARDS):
        bt = indeed_targets(t) if site == "indeed" else t
        out += [(site, title, lambda site=site, title=title, bt=bt: jobspy_query(site, title, bt)) for title in bt["titles"]]
    if "remotive" in sites:
        out += [("remotive", title, lambda title=title: remotive_query(title, t)) for title in t["titles"]]
    if "remoteok" in sites:
        out.append(("remoteok", "feed", lambda: remoteok_feed(t)))
    for kind in ("greenhouse", "lever", "ashby"):
        if kind not in t.get("ats_off", []):
            out += [(kind, slug, lambda kind=kind, slug=slug: ats_board(kind, slug)) for slug in t.get("ats_watchlist", {}).get(kind, [])]
    for b in ALERT_BOARDS:
        if f"alert_{b}" in sites and t.get("_profile"):
            out.append((f"alert_{b}", "inbox", lambda b=b: alert_jobs(b, t)))
    if t.get("job_scout_db"):
        out.append(("job-scout", "snapshot", lambda: job_scout(t)))
    return out


def prefilter(rec, t):
    """Cheap filter before storing, so an ATS board with 800 jobs does not flood the database."""
    loc = rec["location"].lower()
    if loc and loc != REMOTE_TAG.lower() and not any(x.lower() in loc for x in t["locations"]):
        return False
    title = rec["title"].lower()
    return any(re.search(rf"\b{re.escape(w.lower())}", title) for w in t["title_include"])
