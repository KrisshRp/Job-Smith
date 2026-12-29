"""One-way import of the old file-based profile (jobs.csv, jd/<key>.md, marks.json, cvs.json) into jobs.db.

Idempotent: running it again skips rows that are already there. The old files are left untouched."""
import csv, json
from pathlib import Path

from . import db, store


def _int(v):
    return int(v) if str(v or "").strip() != "" else None


def migrate(prof, log=print):
    prof = Path(prof)
    src = prof / "jobs.csv"
    if not src.exists():
        raise FileNotFoundError(f"{src} not found; nothing to migrate")
    with db.session(prof) as conn:
        return _migrate(conn, prof, src, log)


def _migrate(conn, prof, src, log):
    with src.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    added = skipped = scores = 0
    for r in rows:
        if conn.execute("SELECT 1 FROM jobs WHERE key = ?", (r["key"],)).fetchone():
            skipped += 1
            continue
        jd_file = prof / "jd" / f"{r['key']}.md"
        jd = jd_file.read_text(encoding="utf-8") if jd_file.exists() else ""
        conn.execute(
            "INSERT INTO jobs (key, title, company, location, url, apply_url, contact_email, sources, date_raw, posted_at,"
            " first_seen, job_type, exp_raw, jd_text, fresh, gate, gate_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (r["key"], r["title"], r["company"], r["location"], r["url"], r.get("apply_url", ""), r.get("contact", ""),
             r["sources"], r.get("date_posted", ""), r.get("date_posted", ""), r.get("first_seen", ""),
             r.get("job_type", ""), r.get("exp_raw", ""), jd, r.get("fresh", ""), r.get("gate", ""), r.get("gate_reason", "")))
        added += 1
        if _int(r.get("score")) is not None:
            store.add_score(conn, r["key"], "ai-seed", "ai-seed", _int(r["score"]), _int(r.get("skills")),
                            _int(r.get("experience")), _int(r.get("alignment")), r.get("matched", ""),
                            r.get("missing", ""), r.get("why", ""))
            scores += 1
    marks = {}
    mf = prof / "marks.json"
    if mf.exists():
        for key, mark in json.loads(mf.read_text(encoding="utf-8")).items():
            if mark and conn.execute("SELECT 1 FROM jobs WHERE key = ?", (key,)).fetchone():
                store.set_mark(conn, key, mark)
                marks[key] = mark
    cvs = 0
    cf = prof / "cvs.json"
    if cf.exists():
        for domain, v in json.loads(cf.read_text(encoding="utf-8")).items():
            store.save_domain_cv(conn, domain, v["name"], v["doc_id"], v["open_url"], v["pdf_url"])
            cvs += 1
    conn.commit()
    result = dict(csv_rows=len(rows), added=added, skipped=skipped, scores=scores, marks=len(marks), domain_cvs=cvs,
                  db_jobs=store.job_count(conn),
                  db_scores=conn.execute("SELECT COUNT(DISTINCT job_id) FROM scores").fetchone()[0],
                  db_jd=conn.execute("SELECT COUNT(*) FROM jobs WHERE jd_text != ''").fetchone()[0])
    log("migrate: " + ", ".join(f"{k}={v}" for k, v in result.items()))
    return result
