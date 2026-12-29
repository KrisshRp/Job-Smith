"""The search setup: what to look for (titles, filters) and where (boards). Reads, validates and saves
profiles/<user>/targets.json. Unknown keys (for example `families`) survive a save. Every save first copies the old
file to targets.json.bak."""
import json, os, re, time
from pathlib import Path

from . import db, pipeline, sources

# id, label, kind, note shown on the Boards tab
CATALOG = (
    ("indeed", "Indeed", "search", "Largest source for India. Reliable."),
    ("naukri", "Naukri", "search", "Strong for India. Gives the experience range."),
    ("linkedin", "LinkedIn", "search", "Rate-limited and slow. Keep results per query low."),
    ("glassdoor", "Glassdoor", "search", "Needs a location filter and often returns little."),
    ("remotive", "Remotive", "remote", "Remote jobs. Only roles open to India are kept."),
    ("remoteok", "RemoteOK", "remote", "Remote jobs, one request for the whole feed. Roles open to India are kept."),
    ("alert_naukri", "Naukri job-alert emails", "alerts", "Reads your Naukri alert mails in Gmail (title, company, place, link only)."),
    ("alert_indeed", "Indeed job-alert emails", "alerts", "Reads your Indeed alert mails in Gmail. Many alerts are off-target; the title filter drops those."),
    ("alert_wellfound", "Wellfound job-alert emails", "alerts", "Startup jobs from your Wellfound alerts, with the experience asked."),
    ("alert_foundit", "Foundit job-alert emails", "alerts", "Foundit has no public feed: its alert mails are the way in."),
    ("greenhouse", "Greenhouse company boards", "company", "Direct from the company career page."),
    ("lever", "Lever company boards", "company", "Direct from the company career page."),
    ("ashby", "Ashby company boards", "company", "Direct from the company career page."),
)
SEARCH_IDS = [c[0] for c in CATALOG if c[2] != "company"]
ATS = ("greenhouse", "lever", "ashby")
SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,59}$")
GUESS_SECS = dict(alert_naukri=8, alert_indeed=8, alert_wellfound=8, alert_foundit=8, indeed=25, naukri=30, linkedin=45, glassdoor=25, remotive=3, remoteok=6, greenhouse=3, lever=3, ashby=3)


def _strs(v, what, lo=0, hi=60, maxlen=80):
    items = v if isinstance(v, list) else str(v or "").splitlines()
    out, seen = [], set()
    for x in items:
        x = str(x).strip()
        if x and x.lower() not in seen:
            seen.add(x.lower())
            out.append(x[:maxlen])
    if not lo <= len(out) <= hi:
        raise ValueError(f"{what}: need {lo} to {hi} entries (have {len(out)})")
    return out


def _int(v, what, lo, hi):
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a number")
    if not lo <= n <= hi:
        raise ValueError(f"{what} must be {lo} to {hi}")
    return n


def clean(data, existing=None):
    """Validated copy of `data` merged over `existing`."""
    if not isinstance(data, dict):
        raise ValueError("targets must be an object")
    out = dict(existing or {})
    out.update(data)
    out["titles"] = _strs(out.get("titles"), "Search titles", 1, 30)
    out["locations"] = _strs(out.get("locations"), "Locations", 1, 60)
    out["title_include"] = _strs(out.get("title_include"), "Title must include one of", 1, 80)
    out["title_exclude"] = _strs(out.get("title_exclude"), "Title must not contain", 0, 120)
    out["years_tolerance"] = _int(out.get("years_tolerance", 1), "Years tolerance", 0, 10)
    out["results_per_query"] = _int(out.get("results_per_query", 12), "Results per query", 1, 50)
    out["hours_old"] = _int(out.get("hours_old", 720), "Freshness window (hours)", 24, 2160)
    own = out.get("indeed")
    if own is not None:  # optional: Indeed searches wider than the other boards (sources.indeed_targets)
        if not isinstance(own, dict):
            raise ValueError("indeed must be an object")
        out["indeed"] = dict(results_per_query=_int(own.get("results_per_query", out["results_per_query"]), "Indeed results per query", 1, 50),
                             hours_old=_int(own.get("hours_old", out["hours_old"]), "Indeed freshness window (hours)", 24, 2160),
                             extra_titles=_strs(own.get("extra_titles"), "Indeed extra titles", 0, 30))
    floor = out.get("min_band_floor")
    out["min_band_floor"] = None if floor in (None, "") else _int(floor, "Minimum band floor", 0, 30)
    sites = out.get("sites") or []
    if not isinstance(sites, list) or any(s not in SEARCH_IDS for s in sites):
        raise ValueError("unknown board in sites")
    out["sites"] = [s for s in SEARCH_IDS if s in sites]
    off = out.get("ats_off") or []
    if not isinstance(off, list) or any(k not in ATS for k in off):
        raise ValueError("unknown company board type")
    out["ats_off"] = [k for k in ATS if k in off]
    out["alert_days"] = _int(out.get("alert_days", 14), "Alert mail window (days)", 1, 90)
    wl = out.get("ats_watchlist") or {}
    if not isinstance(wl, dict):
        raise ValueError("company list must be an object")
    clean_wl = {}
    for kind in ATS:
        slugs = _strs(wl.get(kind, []), f"{kind} companies", 0, 100, 60)
        bad = [s for s in slugs if not SLUG.match(s)]
        if bad:
            raise ValueError(f"{kind}: '{bad[0]}' is not a valid company id (letters, digits, - _ . only)")
        clean_wl[kind] = slugs
    out["ats_watchlist"] = clean_wl
    return out


def load(prof):
    return pipeline.load_targets(prof)


def save(prof, data):
    prof = Path(prof)
    f = prof / "targets.json"
    old = load(prof) if f.exists() else {}
    new = clean(data, old)
    if f.exists():
        (prof / "targets.json.bak").write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
    tmp = prof / "targets.json.tmp"
    tmp.write_text(json.dumps(new, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, f)
    return new


def _avg_secs(prof):
    """Average seconds per query per platform over the last 40 finished queries (real numbers beat guesses)."""
    out = {}
    try:
        with db.session(prof) as c:
            for r in c.execute("SELECT platform, AVG(ms) a FROM (SELECT platform, ms FROM fetch_events WHERE status='done' AND ms>0 "
                               "ORDER BY id DESC LIMIT 400) GROUP BY platform"):
                out[r["platform"]] = r["a"] / 1000
    except Exception:
        pass
    return out


def plan(prof, t=None):
    """How many requests a fetch would make per board and a rough time. Uses the unsaved `t` when given."""
    t = dict(t or load(prof), _profile=str(prof))
    secs = _avg_secs(prof)
    per = {}
    for plat, _q, _fn in sources.units(t):
        per[plat] = per.get(plat, 0) + 1
    rows = [dict(id=p, queries=n, secs=round(n * secs.get(p, GUESS_SECS.get(p, 5)))) for p, n in per.items()]
    return dict(boards=rows, queries=sum(r["queries"] for r in rows), secs=sum(r["secs"] for r in rows))


def boards(prof):
    """Boards tab data: catalog + on/off + last run numbers per board."""
    t = load(prof)
    last = {}
    with db.session(prof) as c:
        run = c.execute("SELECT id FROM fetch_runs ORDER BY id DESC LIMIT 1").fetchone()
        if run:
            for r in c.execute("SELECT platform, COUNT(*) q, SUM(found) f, SUM(new) n, SUM(status='error') e, MAX(CASE WHEN status='error' "
                               "THEN error END) err FROM fetch_events WHERE run_id=? GROUP BY platform", (run["id"],)):
                last[r["platform"]] = dict(queries=r["q"], found=r["f"] or 0, new=r["n"] or 0, errors=r["e"] or 0, error=r["err"] or "")
    rows = []
    for bid, label, kind, note in CATALOG:
        on = bid in t.get("sites", []) if kind != "company" else bid not in t.get("ats_off", [])
        extra = len(t.get("ats_watchlist", {}).get(bid, [])) if kind == "company" else None
        rows.append(dict(id=bid, label=label, kind=kind, note=note, on=on, companies=extra, last=last.get(bid)))
    return dict(boards=rows, plan=plan(prof, t),
                soon=[])


def probe(prof, board):
    """Try one query on one board without saving anything. Returns found count, sample titles, error and time."""
    t = dict(load(prof), _profile=str(prof))
    t = dict(t, sites=[board] if board in SEARCH_IDS else [], ats_off=[k for k in ATS if k != board])
    if board in ATS:
        t["ats_watchlist"] = {board: t["ats_watchlist"].get(board, [])[:1]}
    t["titles"] = t["titles"][:1]
    units = sources.units(t)
    if not units:
        return dict(ok=False, error="Nothing to try: this board is not set up.")
    t0 = time.time()
    try:
        recs = units[0][2]()
        err = ""
    except Exception as e:
        recs, err = [], f"{type(e).__name__}: {str(e)[:200]}"
    return dict(ok=not err, found=len(recs), sample=[r["title"] for r in recs[:3]], error=err, ms=int((time.time() - t0) * 1000), query=units[0][1])


def reapply(prof):
    """Run the gate again over stored jobs with the saved filters (local, no network)."""
    counts = pipeline.gate(prof, redo=True, log=lambda *_: None)
    return counts
