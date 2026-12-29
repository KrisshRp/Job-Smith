"""Fetch lane: one run = every source query, reported per (platform, query), saved together at the end.

A run is a row in `tasks` (kind 'fetch') plus `fetch_runs` / `fetch_events` for the insight page. One run at a time per
profile (single-flight). The UI server runs queued tasks on a worker thread (`worker`); the CLI runs one directly.
Cancel = status 'cancelling': the run stops before the next query, saves what it already collected, ends 'cancelled'.
A query that is already in flight cannot be interrupted."""
import datetime as dt, time

from . import db, linkedin, pipeline, rules, sources

MAX_ATTEMPTS = 2
ACTIVE = ("queued", "running", "cancelling")


def _now():
    return dt.datetime.now().isoformat(timespec="seconds")


def _active(conn):
    return conn.execute("SELECT * FROM tasks WHERE kind='fetch' AND status IN ('queued','running','cancelling') "
                        "ORDER BY id DESC LIMIT 1").fetchone()


def enqueue(prof, status="queued"):
    """Create a fetch task unless one is already active. Returns (task_id, created)."""
    with db.session(prof) as c:
        a = _active(c)
        if a:
            return a["id"], False
        cur = c.execute("INSERT INTO tasks (kind, status, created_at) VALUES ('fetch', ?, ?)", (status, _now()))
        c.commit()
        return cur.lastrowid, True


def cancel(prof):
    with db.session(prof) as c:
        a = _active(c)
        if not a:
            return False
        new = "cancelled" if a["status"] == "queued" else "cancelling"
        c.execute("UPDATE tasks SET status=?, finished_at=? WHERE id=?",
                  (new, _now() if new == "cancelled" else "", a["id"]))
        c.commit()
        return True


def recover(prof):
    """After a crash: tasks left 'running' go back to the queue (2 attempts), then fail."""
    with db.session(prof) as c:
        c.execute("UPDATE tasks SET status='queued' WHERE status IN ('running','cancelling') AND attempts < ?", (MAX_ATTEMPTS,))
        c.execute("UPDATE tasks SET status='failed', error='interrupted', finished_at=? "
                  "WHERE status IN ('running','cancelling')", (_now(),))
        c.execute("UPDATE fetch_runs SET status='failed', error='interrupted', finished_at=? WHERE status='running'", (_now(),))
        c.commit()


def _linkedin_details(prof, task_id, t, want, log):
    """The last LinkedIn step of a run; returns no records, it fills the ones already found."""
    if t.get("_li_blocked"):
        raise linkedin.Blocked("skipped: LinkedIn refused a search in this run")
    linkedin.fill(want, log, cancelled=lambda: _cancelled(prof, task_id))
    return []


def classify(rec, t, seen):
    """What ingest will do with this record: dropped, new or merged (a duplicate). `seen` = job keys known so far."""
    if not rec.get("title") or not sources.prefilter(rec, t) or rules.freshness(rec["date"], rec["url"]) == "old":
        return "dropped"
    key = rules.make_key(rec["title"], rec["company"])
    if key in seen:
        return "merged"
    seen.add(key)
    return "new"


def _cancelled(prof, task_id):
    with db.session(prof) as c:
        return c.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()["status"] == "cancelling"


def run(prof, task_id, units=None, log=lambda *_: None):
    """Execute one fetch task to the end. `units` is only for tests; normally sources.units(targets)."""
    t = dict(pipeline.load_targets(prof), _profile=str(prof))  # _profile lets the alert-mail sources find the right Gmail connection
    want = []  # new LinkedIn records that still need their description
    if units is None:
        units = sources.units(t)
        if any(u[0] == "linkedin" for u in units):
            units.append(("linkedin", "descriptions of new jobs", lambda: _linkedin_details(prof, task_id, t, want, log)))
    with db.session(prof) as c:
        last = c.execute("SELECT MAX(r.started_at) FROM fetch_events e JOIN fetch_runs r ON r.id = e.run_id "
                         "WHERE e.platform = 'linkedin' AND e.found > 0 AND r.status = 'done'").fetchone()[0]
        t["_li_hours"] = linkedin.hours_since(last, t.get("hours_old", 720))
        c.execute("UPDATE tasks SET status='running', attempts=attempts+1, started_at=?, error='' WHERE id=?", (_now(), task_id))
        run_id = c.execute("INSERT INTO fetch_runs (task_id, started_at) VALUES (?, ?)", (task_id, _now())).lastrowid
        ev_ids = [c.execute("INSERT INTO fetch_events (run_id, platform, query) VALUES (?,?,?)", (run_id, p, q)).lastrowid
                  for p, q, _ in units]
        seen = {r[0] for r in c.execute("SELECT key FROM jobs")}
        blank = {r[0] for r in c.execute("SELECT key FROM jobs WHERE jd_text = ''")}
        c.commit()

    def patch(table, rid, **kv):
        with db.session(prof) as c:
            c.execute(f"UPDATE {table} SET {', '.join(k + '=?' for k in kv)} WHERE id=?", (*kv.values(), rid))
            c.commit()

    batch, tot = [], dict(found=0, new=0, merged=0, dropped=0, errors=0)
    stopped = False
    try:
        for (plat, q, fn), ev in zip(units, ev_ids):
            if stopped or _cancelled(prof, task_id):
                stopped = True
                patch("fetch_events", ev, status="cancelled")
                continue
            patch("fetch_events", ev, status="running")
            t0 = time.time()
            try:
                recs, err = fn(), ""
            except Exception as e:  # one bad query (HTTP 429, timeout) never stops the run
                recs, err = [], f"{type(e).__name__}: {str(e)[:200]}"
            c = dict(new=0, merged=0, dropped=0)
            for r in recs:
                kind = classify(r, t, seen)
                c[kind] += 1
                if r.get("source") == "linkedin" and not r.get("desc") and (kind == "new" or (kind == "merged" and rules.make_key(r["title"], r["company"]) in blank)):
                    want.append(r)
            batch += recs
            for k, v in c.items():
                tot[k] += v
            tot["found"] += len(recs)
            tot["errors"] += bool(err)
            patch("fetch_events", ev, status="error" if err else "done", found=len(recs), error=err,
                  ms=int((time.time() - t0) * 1000), **c)
            patch("fetch_runs", run_id, **tot)
            log(f"{plat} {q}: {len(recs)} found" + (f"  ERROR {err}" if err else ""))
        patch("fetch_runs", run_id, stage="saving")
        with db.session(prof) as conn:  # all results land together
            pipeline.ingest_records(conn, batch, t, log)
        patch("fetch_runs", run_id, stage="scoring")
        pipeline.gate(prof, t, log=log)
        pipeline.score_all(prof, log=log)
        status = "cancelled" if stopped else "done"
        patch("fetch_runs", run_id, stage="done", status=status, finished_at=_now())
        patch("tasks", task_id, status=status, finished_at=_now())
    except Exception as e:
        err = f"{type(e).__name__}: {str(e)[:300]}"
        patch("fetch_runs", run_id, status="failed", error=err, finished_at=_now())
        patch("tasks", task_id, status="failed", error=err, finished_at=_now())
    return run_id


def _run_row(c, r):
    d = dict(r)
    d["events"] = [dict(e) for e in c.execute("SELECT * FROM fetch_events WHERE run_id=? ORDER BY id", (r["id"],))]
    d["platforms"] = _by_platform(d["events"])
    return d


def _by_platform(events):
    out = {}
    for e in events:
        p = out.setdefault(e["platform"], dict(platform=e["platform"], queries=0, finished=0, found=0, new=0, merged=0,
                                               dropped=0, errors=0, ms=0, last_error=""))
        p["queries"] += 1
        p["finished"] += e["status"] in ("done", "error", "cancelled")
        for k in ("found", "new", "merged", "dropped", "ms"):
            p[k] += e[k]
        if e["status"] == "error":
            p["errors"] += 1
            p["last_error"] = e["error"]
    return list(out.values())


def status(prof, history=8):
    """Latest run with per-query events and per-platform totals, plus a short history."""
    with db.session(prof) as c:
        act = _active(c)
        last = c.execute("SELECT * FROM fetch_runs ORDER BY id DESC LIMIT 1").fetchone()
        hist = c.execute("SELECT id, status, found, new, merged, dropped, errors, started_at, finished_at "
                         "FROM fetch_runs ORDER BY id DESC LIMIT ?", (history,)).fetchall()
        return dict(active=dict(act) if act else None, run=_run_row(c, last) if last else None,
                    history=[dict(h) for h in hist])


def worker(profiles, stop, log=lambda *_: None):
    """Server worker loop: run queued fetch tasks one at a time. `profiles()` lists profile folders."""
    while not stop.is_set():
        for prof in profiles():
            try:
                with db.session(prof) as c:
                    row = c.execute("SELECT id FROM tasks WHERE kind='fetch' AND status='queued' ORDER BY id LIMIT 1").fetchone()
                if row:
                    run(prof, row["id"], log=log)
            except Exception as e:  # never let the worker die
                log(f"worker error: {e}")
        stop.wait(1.0)
