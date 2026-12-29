"""Read models for the UI: one function per screen so the browser makes one call per screen. No writes here.

home()        control room: fetch strip, funnel, bands, queue, top picks, next actions
jobs_page()   paged, filtered job table
job_detail()  one job for the side panel: posting, requirements, application, mail
requirements()  years / location / skill badges for a job (also used by the swipe cards)"""
import datetime as dt, json, re

from . import db, fetch, gen, learn, mail, pipeline, rules, scorer, store

REMOTE = re.compile(r"\bremote\b|work from home|\bwfh\b", re.I)
HYBRID = re.compile(r"\bhybrid\b", re.I)
TAB_ORDER = ("apply", "danger", "liked", "pending", "dead", "skipped", "failed")
TAB_LABEL = dict(apply="Apply now", danger="Danger zone", liked="Liked", pending="Awaiting score", dead="May be dead",
                 skipped="Skipped", failed="Gated out")


def work_mode(title, location, jd):
    """remote | hybrid | onsite | '' from the posting text (first 1500 characters of the description)."""
    text = f"{title} {location} {(jd or '')[:1500]}"
    return "remote" if REMOTE.search(text) else "hybrid" if HYBRID.search(text) else "onsite" if scorer.ONSITE.search(text) else ""


# ---------- requirements badges ----------
def requirements(row, jd, ctx):
    """What the posting asks for, compared with the person: years, location, work mode, skills (have / close / missing)."""
    must, nice = ctx.vocab.split_must_nice(jd)
    have, voc = ctx.profile_skills, ctx.vocab

    def chip(s):
        c = voc.credit(s, have)
        return dict(name=s, state="have" if c == 1 else "close" if c else "missing" if voc.weight(s) == 1.0 else "minor")
    lo, hi = rules.parse_exp(row["exp_raw"], jd)
    tol = (ctx.targets or {}).get("years_tolerance", 1)
    if lo is None:
        ystate = "unknown"
    elif lo > ctx.years + tol:
        ystate = "over"
    elif lo > ctx.years:
        ystate = "stretch"
    else:
        ystate = "ok"
    loc = (row["location"] or "").lower()
    places = [p.lower() for p in (ctx.targets or {}).get("locations", [])]
    text = f"{row['title']} {row['location']} {jd[:1500]}"
    mode = work_mode(row["title"], row["location"], jd)
    return dict(years_lo=lo, years_hi=hi, you=round(ctx.years, 1), years_state=ystate,
                location=row["location"] or "", loc_ok=(not loc) or any(p in loc for p in places) or mode == "remote", mode=mode,
                contract=bool(scorer.CONTRACT.search(text)), immediate=bool(scorer.IMMEDIATE.search(jd)),
                must=[chip(s) for s in must][:14], nice=[chip(s) for s in nice][:10])


# ---------- swipe deck with requirement badges ----------
def deck(prof, kind="main"):
    d = learn.deck(prof, kind)
    with db.session(prof) as conn:
        ctx = pipeline._context(prof, conn)
        for c in d["cards"]:
            row = store.get_job(conn, c["key"])
            c["req"] = requirements(row, store.get_jd(conn, c["key"]), ctx)
    return d


# ---------- jobs table ----------
def _app_status(conn):
    return {r["key"]: r["status"] for r in conn.execute("SELECT j.key, a.status FROM applications a JOIN jobs j ON j.id=a.job_id")}


def _tab_ok(tab, r, mark, weak):
    live = r["fresh"] != "maybe-dead"
    sc = r["score"]
    if tab == "liked":
        return mark in ("apply", "applied")
    if tab == "skipped":
        return mark == "skip"
    if tab == "failed":
        return r["gate"] == "fail"
    if r["gate"] not in ("pass", "stretch") or mark:
        return False  # swiped jobs leave the working tabs; they live under Liked / Skipped
    if tab == "apply":
        return r["gate"] == "pass" and sc is not None and live and (weak or sc >= 60)
    if tab == "danger":
        return r["gate"] == "stretch" and sc is not None and live and (weak or pipeline.is_danger(r))
    if tab == "dead":
        return r["fresh"] == "maybe-dead" and (sc is None or sc >= 60 or bool(r.get("dead_at")))
    if tab == "pending":
        return sc is None and live
    return False


def jobs_page(prof, tab="apply", q="", src="", fresh="", sort="score", page=1, size=25, weak=False):
    size = size if size in (10, 25, 50, 100) else 25
    with db.session(prof) as conn:
        jobs = store.all_jobs(conn)
        marks = store.get_marks(conn)
        apps = _app_status(conn)
    # search, source and age filters apply first, so every tab's number is what that tab will list
    found = jobs
    ql = q.lower().strip()
    if ql:
        found = [r for r in found if ql in f"{r['title']} {r['company']} {r['location']}".lower()]
    if src:
        found = [r for r in found if src in r["sources"].split(";")]
    if fresh.isdigit():
        found = [r for r in found if (pipeline.age_of(r) is not None and pipeline.age_of(r) <= int(fresh))]
    counts = {t: sum(bool(_tab_ok(t, r, marks.get(r["key"], ""), weak)) for r in found) for t in TAB_ORDER}
    rows = [r for r in found if _tab_ok(tab, r, marks.get(r["key"], ""), weak)]
    age = lambda r: 999 if pipeline.age_of(r) is None else pipeline.age_of(r)
    rows.sort(key=(lambda r: (age(r), -(r["score"] or 0))) if sort == "new" else (lambda r: (-(r["score"] if r["score"] is not None else -1), age(r))))
    total = len(rows)
    pages = max(1, -(-total // size))
    page = min(max(1, page), pages)
    out = []
    shown = rows[(page - 1) * size: page * size]
    with db.session(prof) as conn:  # first 1500 characters of the posting, only for the rows on this page
        heads = {k: t for k, t in conn.execute(f"SELECT key, substr(jd_text, 1, 1500) FROM jobs WHERE key IN ({','.join('?' * len(shown))})",
                                               [r["key"] for r in shown])} if shown else {}
    for r in shown:
        c = pipeline.card(r)
        for k in ("why", "missing", "matched"):
            c.pop(k)
        c.update(mark=marks.get(r["key"], ""), app=apps.get(r["key"], ""), mode=work_mode(r["title"], r["location"], heads.get(r["key"], "")))
        out.append(c)
    srcs = sorted({s for r in jobs for s in r["sources"].split(";") if s})
    return dict(rows=out, total=total, page=page, pages=pages, size=size, tab=tab, counts=counts,
                tabs=[[t, TAB_LABEL[t]] for t in TAB_ORDER], sources=srcs)


# ---------- one job ----------
def job_detail(prof, key):
    with db.session(prof) as conn:
        row = store.get_job(conn, key)
        if row is None:
            raise KeyError(key)
        jd = store.get_jd(conn, key)
        marks = store.get_marks(conn)
        ctx = pipeline._context(prof, conn)
        a = conn.execute("SELECT a.* FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.key=?", (key,)).fetchone()
        mails = conn.execute("SELECT e.* FROM emails e JOIN jobs j ON j.id=e.job_id WHERE j.key=? ORDER BY e.received_at DESC", (key,)).fetchall()
    card = pipeline.card(row)
    card.update(mark=marks.get(key, ""), jd=jd, req=requirements(dict(row, exp_raw=row["exp_raw"]), jd, ctx))
    app = None
    if a:
        app = {k: a[k] for k in ("status", "cover_letter", "email_subject", "email_body", "cv_open_url", "cv_pdf_url", "cv_status",
                                 "cv_error", "provider", "error")}
        app["cv_spec"] = json.loads(a["cv_spec"]) if a["cv_spec"] else None
    return dict(job=card, app=app, mails=[dict(m) for m in mails], can_generate=row["gate"] == "pass")


# ---------- applications table ----------
APP_FILTERS = (("all", "All"), ("action", "Needs action"), ("ready", "Ready"), ("queue", "In queue"), ("applied", "Applied"),
               ("converted", "Converted"), ("replies", "Replies"), ("failed", "Failed"))


def apps_page(prof, f="all", page=1, size=25):
    g = gen.status(prof)
    ms = mail.status(prof)
    top = {j["key"]: j for j in ms["jobs"]}
    with db.session(prof) as conn:
        marks = store.get_marks(conn)
    rank = {"offer": 0, "interview": 1, "assessment": 2}
    rows = []
    for it in g["items"]:
        m = top.get(it["key"])
        live_in = [e for e in (m["emails"] if m else []) if e["direction"] == "in" and not e["dismissed"]]
        applied = marks.get(it["key"]) == "applied" or it["status"] == "applied"
        rows.append(dict(key=it["key"], title=it["title"], company=it["company"], location=it["location"], status=it["status"], dead=bool(it["dead_at"]), sources=it["sources"],
                         cv_status=it["cv_status"], cv_open_url=it["cv_open_url"], applied=applied, contact=bool(it["contact"]),
                         apply_url=it["apply_url"] or it["url"], updated=it["updated_at"], error=it["error"],
                         reply=(m["top"] if m else ""), replies=len(live_in), hot=bool(m and m["top"] in rank)))

    def ok(r, flt):
        open_ = not r["dead"]  # a closed posting needs nothing from you
        return (flt == "all" or (flt == "action" and not r["hot"] and ((open_ and r["status"] == "ready" and not r["applied"]) or (open_ and r["status"] == "failed")))  # converted ones have their own filter
                or (flt == "ready" and open_ and r["status"] == "ready" and not r["applied"]) or (flt == "queue" and r["status"] in ("queued", "generating"))
                or (flt == "applied" and r["applied"]) or (flt == "converted" and r["hot"]) or (flt == "replies" and r["replies"]) or (flt == "failed" and r["status"] == "failed"))
    order = lambda r: (0 if r["hot"] else 1, 0 if r["status"] in ("ready",) and not r["applied"] else 1, r["updated"] or "")
    counts = {k: sum(bool(ok(r, k)) for r in rows) for k, _ in APP_FILTERS}  # jobs, not replies
    shown = sorted([r for r in rows if ok(r, f)], key=lambda r: r["updated"] or "", reverse=True)
    shown.sort(key=lambda r: (0 if r["hot"] else 1))
    labels = {}
    for j in ms["jobs"]:
        if j["top"]:
            labels[j["top"]] = labels.get(j["top"], 0) + 1
    size = max(5, min(int(size), 200))
    pages = max(1, -(-len(shown) // size))
    page = max(1, min(int(page), pages))
    return dict(rows=shown[(page - 1) * size: page * size], total=len(shown), page=page, pages=pages, size=size, counts=counts,
                filters=[list(x) for x in APP_FILTERS], filter=f, hot=ms["hot"], last_run=ms["last_run"], labels=labels)


def focus_list(prof):
    """Every missing skill across good matches and danger-zone jobs, most requested first: [[skill, jobs], ...]."""
    with db.session(prof) as conn:
        jobs = store.all_jobs(conn)
    return pipeline.focus(jobs, None)


# ---------- home ----------
def _ago(iso):
    if not iso:
        return ""
    s = (dt.datetime.now() - dt.datetime.fromisoformat(iso)).total_seconds()
    return "just now" if s < 90 else f"{int(s // 60)} min ago" if s < 5400 else f"{int(s // 3600)} h ago" if s < 172800 else f"{int(s // 86400)} days ago"


def home(prof, picks=8, days=14):
    fs = fetch.status(prof, history=1)
    with db.session(prof) as conn:
        jobs = store.all_jobs(conn)
        marks = store.get_marks(conn)
        apps = _app_status(conn)
        short_by_day = {r[0]: r[1] for r in conn.execute("SELECT date(at, 'localtime'), COUNT(*) FROM decisions "
                                                         "WHERE decision = 'like' AND undone_at IS NULL GROUP BY 1")}
        applied_by_day = {r[0]: r[1] for r in conn.execute("SELECT substr(applied_at, 1, 10), COUNT(*) FROM applications "
                                                           "WHERE applied_at != '' GROUP BY 1")}
        replied = conn.execute("SELECT COUNT(DISTINCT job_id) FROM emails WHERE direction='in' AND dismissed=0 "
                               "AND label NOT IN ('other')").fetchone()[0]
    live = lambda r: r["fresh"] != "maybe-dead"
    open_ = [r for r in jobs if r["key"] not in marks and r["score"] is not None and live(r)]
    pickrows = sorted([r for r in open_ if r["gate"] == "pass" and r["score"] >= 60], key=lambda r: (-r["score"], pipeline.age_of(r) or 99))
    bands = dict(strong=sum(1 for r in open_ if r["gate"] == "pass" and r["score"] >= 75),
                 good=sum(1 for r in open_ if r["gate"] == "pass" and 60 <= r["score"] < 75),
                 weak=sum(1 for r in open_ if r["gate"] == "pass" and r["score"] < 60),
                 danger=sum(1 for r in open_ if pipeline.is_danger(r)),
                 dead=sum(1 for r in jobs if r["gate"] in ("pass", "stretch") and r["fresh"] == "maybe-dead"))
    liked = [k for k, m in marks.items() if m in ("apply", "applied")]
    funnel = [["Fetched", len(jobs)], ["Passed", sum(r["gate"] in ("pass", "stretch") for r in jobs)],
              ["Good match", sum(1 for r in jobs if r["gate"] == "pass" and (r["score"] or 0) >= 60)],
              ["Liked", len(liked)], ["Applied", sum(m == "applied" for m in marks.values())], ["Replied", replied]]
    today = dt.date.today()
    days = days if days in (7, 14, 30) else 14
    day = lambda i: (today - dt.timedelta(days=i)).isoformat()
    ap = lambda i: applied_by_day.get(day(i), 0)
    # date, shortlisted (liked), applied, 7-day average of applied (the days before the window count too)
    perday = [[day(i), short_by_day.get(day(i), 0), ap(i), round(sum(ap(j) for j in range(i, i + 7)) / 7, 1)] for i in range(days - 1, -1, -1)]
    stats = dict(week=sum(ap(i) for i in range(7)), prev_week=sum(ap(i) for i in range(7, 14)),
                 avg=round(sum(p[2] for p in perday) / days, 1))
    g = gen.status(prof)
    lanes = dict(queued=[], writing=[], ready=[], done=[])
    for it in g["items"]:
        if it["status"] == "applied":
            continue
        lane = {"queued": "queued", "generating": "writing"}.get(it["status"], "")
        if not lane and it["status"] == "ready":
            lane = "done" if it["cv_status"] == "built" else "ready"
        if lane:
            lanes[lane].append(dict(key=it["key"], title=it["title"], company=it["company"], cv=it["cv_status"]))
    failed = [i for i in g["items"] if i["status"] == "failed"]
    ms = mail.status(prof)
    ready_unsent = sum(1 for i in g["items"] if i["status"] == "ready" and not i["dead_at"])
    last = fs["history"][0] if fs["history"] else None
    nxt = []
    if ms["hot"]:
        nxt.append(dict(kind="replies", n=ms["hot"], text=f"{ms['hot']} repl{'y needs' if ms['hot'] == 1 else 'ies need'} your attention", go="apps?f=converted"))
    if ready_unsent:
        nxt.append(dict(kind="send", n=ready_unsent, text=f"{ready_unsent} application{'s are' if ready_unsent != 1 else ' is'} ready to send", go="apps?f=ready"))
    if pickrows:
        nxt.append(dict(kind="swipe", n=len(pickrows), text=f"{len(pickrows)} good match{'es' if len(pickrows) != 1 else ''} waiting for a decision", go="swipe"))
    if failed:
        nxt.append(dict(kind="failed", n=len(failed), text=f"{len(failed)} application{'s' if len(failed) != 1 else ''} failed: retry", go="apps?f=failed"))
    if not last or not last["finished_at"] or (dt.datetime.now() - dt.datetime.fromisoformat(last["finished_at"])).total_seconds() > 86400:
        nxt.append(dict(kind="fetch", n=0, text="Fetch fresh jobs" + (f" (last run {_ago(last['finished_at'])})" if last and last["finished_at"] else ""), go="fetch"))
    run = fs["run"]
    return dict(
        fetch=dict(active=bool(fs["active"]), run=None if not run else dict(
            id=run["id"], status=run["status"], stage=run["stage"], found=run["found"], new=run["new"], merged=run["merged"],
            dropped=run["dropped"], errors=run["errors"], started_at=run["started_at"], finished_at=run["finished_at"],
            done=sum(e["status"] in ("done", "error", "cancelled") for e in run["events"]), total=len(run["events"]),
            ago=_ago(run["finished_at"]), platforms=run["platforms"])),
        picks=[dict(pipeline.card(r), mark="", app="") for r in pickrows[:picks]], picks_total=len(pickrows),
        bands=bands, funnel=funnel, perday=perday, stats=stats, counts=dict(ready=ready_unsent, swipe=len(pickrows), failed=len(failed)), focus=pipeline.focus(jobs, 8), lanes=lanes,
        apps=dict(total=len(g["items"]), by={s: sum(1 for i in g["items"] if i["status"] == s) for s in ("queued", "generating", "ready", "failed", "applied")}),
        learn=learn.learn_status(prof), next=nxt[:3], hot=ms["hot"], gmail_last=ms["last_run"])
