"""Database backup and export. A backup is a consistent copy of jobs.db taken with SQLite's own backup API (safe while the
app is running); the export is a CSV of every job with its latest score and your mark, readable in a spreadsheet."""
import csv
import datetime as dt
import io
import sqlite3
from pathlib import Path

from core import db

KEEP = 7  # newest backups kept per profile


def folder(prof):
    return Path(prof) / "backups"


def list_backups(prof):
    d = folder(prof)
    return sorted((p for p in d.glob("jobs-*.db")), reverse=True) if d.is_dir() else []


def make(prof, keep=KEEP):
    """Copy jobs.db to backups/jobs-<stamp>.db and drop the oldest beyond `keep`. Returns the new path."""
    d = folder(prof)
    d.mkdir(exist_ok=True)
    dest = d / f"jobs-{dt.datetime.now():%Y%m%d-%H%M%S}.db"
    src = sqlite3.connect(db.db_path(prof), timeout=30)
    try:
        out = sqlite3.connect(dest)
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()
    for old in list_backups(prof)[keep:]:
        old.unlink(missing_ok=True)
    return dest


def daily(prof):
    """Make one backup per calendar day (called at server start). Returns the path or None when today's exists."""
    today = f"jobs-{dt.date.today():%Y%m%d}"
    if db.db_path(prof).exists() and not any(p.name.startswith(today) for p in list_backups(prof)):
        return make(prof)
    return None


def info(prof):
    bs = list_backups(prof)
    return {"count": len(bs), "latest": bs[0].name if bs else "", "folder": str(folder(prof)),
            "size_kb": round(bs[0].stat().st_size / 1024) if bs else 0}


def export_csv(prof):
    """Every job with its latest score, your decision and application status, as CSV text."""
    cols = ["key", "title", "company", "location", "url", "apply_url", "contact_email", "sources", "posted_at", "first_seen", "gate",
            "fresh", "dead_at", "score", "decision", "application"]
    sql = ("SELECT j.key, j.title, j.company, j.location, j.url, j.apply_url, j.contact_email, j.sources, j.posted_at, j.first_seen,"
           " j.gate, j.fresh, j.dead_at, s.score,"
           " (SELECT decision FROM decisions d WHERE d.job_id = j.id AND d.undone_at IS NULL ORDER BY d.id DESC LIMIT 1) AS decision,"
           " (SELECT status FROM applications a WHERE a.job_id = j.id) AS application"
           " FROM jobs j LEFT JOIN scores s ON s.id = (SELECT MAX(id) FROM scores WHERE job_id = j.id) ORDER BY j.id")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    with db.session(prof) as c:
        for r in c.execute(sql):
            w.writerow([r[k] if r[k] is not None else "" for k in cols])
    return buf.getvalue()
