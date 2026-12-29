"""Database access: jobs, scores, decisions/marks, domain CVs. Functions take an open connection and return plain dicts."""
import datetime as dt

from . import rules

# Latest score per job (highest id wins) joined onto jobs.
JOBS_SQL = """
SELECT j.id, j.key, j.title, j.company, j.location, j.url, j.apply_url, j.contact_email AS contact, j.sources,
       j.date_raw, j.posted_at, j.first_seen, j.job_type, j.exp_raw, CASE WHEN j.dead_at != '' THEN 'maybe-dead' ELSE j.fresh END AS fresh, j.dead_at, j.gate, j.gate_reason,
       s.model_version, s.score, s.skills, s.level AS experience, s.alignment, s.matched, s.missing, s.why
FROM jobs j
LEFT JOIN (SELECT job_id, MAX(id) AS mid FROM scores GROUP BY job_id) m ON m.job_id = j.id
LEFT JOIN scores s ON s.id = m.mid
"""


def _row(r):
    d = dict(r)
    d["date_posted"] = d.pop("posted_at") or d.pop("date_raw")
    d.pop("date_raw", None)
    return d


def all_jobs(conn):
    return [_row(r) for r in conn.execute(JOBS_SQL + " ORDER BY j.id")]


def get_job(conn, key):
    r = conn.execute(JOBS_SQL + " WHERE j.key = ?", (key,)).fetchone()
    return _row(r) if r else None


def set_dead(conn, key, dead=True):
    """Mark a job dead (the posting is gone or applications are closed) or reopen it. A dead job counts as 'maybe-dead' everywhere:
    it leaves the swipe deck, the picks and the apply lists, and shows under May be dead."""
    r = conn.execute("SELECT id FROM jobs WHERE key = ?", (key,)).fetchone()
    if r is None:
        raise KeyError(key)
    conn.execute("UPDATE jobs SET dead_at = ? WHERE id = ?", (dt.datetime.now().isoformat(timespec="seconds") if dead else "", r["id"]))


def get_jd(conn, key):
    r = conn.execute("SELECT jd_text FROM jobs WHERE key = ?", (key,)).fetchone()
    return r["jd_text"] if r else ""


def job_count(conn):
    return conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]


def upsert_job(conn, rec, key, today=None):
    """Insert a fetched record or merge it into the existing job with the same key. Returns 'new' or 'merged'.

    rec fields: title, company, location, url, source, date, exp_raw, direct, contact, jtype, desc."""
    today = today or dt.date.today().isoformat()
    row = conn.execute("SELECT * FROM jobs WHERE key = ?", (key,)).fetchone()
    desc = rec.get("desc") or ""
    rec = dict(rec, contact=rules.find_email(f"{rec.get('contact') or ''} {desc}"))  # board field first, then an address in the posting
    if row is None:
        conn.execute(
            "INSERT INTO jobs (key, title, company, location, url, apply_url, contact_email, sources, date_raw, first_seen,"
            " job_type, exp_raw, jd_text) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (key, rec["title"], rec.get("company", ""), rec.get("location", ""), rec.get("url", ""),
             rec.get("apply_url", ""), rec.get("contact", ""), rec["source"], rec.get("date", ""), today,
             rec.get("jtype", ""), rec.get("exp_raw", ""), desc))
        return "new"
    sources = row["sources"].split(";")
    if rec["source"] not in sources:
        sources.append(rec["source"])
    upd = {"sources": ";".join(sources)}
    for col, val in (("exp_raw", rec.get("exp_raw")), ("apply_url", rec.get("apply_url")),
                     ("contact_email", rec.get("contact")), ("job_type", rec.get("jtype"))):
        if val and not row[col]:
            upd[col] = val
    if len(desc) > len(row["jd_text"]):  # keep the fullest description seen on any board
        upd["jd_text"] = desc
    conn.execute(f"UPDATE jobs SET {', '.join(k + '=?' for k in upd)} WHERE id = ?", (*upd.values(), row["id"]))
    return "merged"


def set_gate(conn, job_id, gate, reason, fresh, posted):
    conn.execute("UPDATE jobs SET gate=?, gate_reason=?, fresh=?, posted_at=? WHERE id=?",
                 (gate, reason, fresh, posted, job_id))


def add_score(conn, key, model_version, source, score, skills, level, alignment, matched="", missing="", why=""):
    r = conn.execute("SELECT id FROM jobs WHERE key = ?", (key,)).fetchone()
    if r is None:
        return False
    # one row per job, model version and source: a re-score replaces the old row instead of piling up
    conn.execute("DELETE FROM scores WHERE job_id = ? AND model_version = ? AND source = ?", (r["id"], model_version, source))
    conn.execute(
        "INSERT INTO scores (job_id, model_version, source, score, skills, level, alignment, matched, missing, why)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)", (r["id"], model_version, source, score, skills, level, alignment, matched, missing, why))
    return True


def tidy(conn):
    """Housekeeping, safe to repeat: drop duplicate score rows (keep the newest per job/model/source) and unescape HTML entities
    that older fetches left in titles, companies and places. Returns (scores_removed, rows_fixed)."""
    import html
    n0 = conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0]
    conn.execute("DELETE FROM scores WHERE id NOT IN (SELECT MAX(id) FROM scores GROUP BY job_id, model_version, source)")
    removed = n0 - conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0]
    fixed = 0
    for r in conn.execute("SELECT id, title, company, location FROM jobs WHERE title LIKE '%&%;%' OR company LIKE '%&%;%' OR location LIKE '%&%;%'").fetchall():
        new = [html.unescape(r[c]) for c in ("title", "company", "location")]
        if new != [r["title"], r["company"], r["location"]]:
            conn.execute("UPDATE jobs SET title=?, company=?, location=? WHERE id=?", (*new, r["id"]))
            fixed += 1
    return removed, fixed


# ---------- decisions / marks ----------
# 'marks' is the UI's current vocabulary: apply -> like, skip -> dislike, applied -> like + application row 'applied'.
def get_marks(conn):
    out = {}
    for r in conn.execute(
            "SELECT j.key, d.decision FROM jobs j JOIN decisions d ON d.id = "
            "(SELECT MAX(id) FROM decisions WHERE job_id = j.id AND undone_at IS NULL)"):
        out[r["key"]] = "apply" if r["decision"] == "like" else "skip"
    for r in conn.execute("SELECT j.key FROM applications a JOIN jobs j ON j.id = a.job_id WHERE a.status = 'applied'"):
        out[r["key"]] = "applied"
    return out


def set_mark(conn, key, mark):
    r = conn.execute("SELECT id FROM jobs WHERE key = ?", (key,)).fetchone()
    if r is None:
        raise KeyError(f"unknown job {key}")
    jid = r["id"]
    conn.execute("UPDATE decisions SET undone_at = datetime('now') WHERE job_id = ? AND undone_at IS NULL", (jid,))
    conn.execute("DELETE FROM applications WHERE job_id = ? AND status = 'applied' AND cover_letter = '' AND cv_open_url = ''", (jid,))
    if mark in ("apply", "applied"):
        conn.execute("INSERT INTO decisions (job_id, decision) VALUES (?, 'like')", (jid,))
    elif mark == "skip":
        conn.execute("INSERT INTO decisions (job_id, decision) VALUES (?, 'dislike')", (jid,))
    if mark == "applied":
        conn.execute("INSERT INTO applications (job_id, status) VALUES (?, 'applied') "
                     "ON CONFLICT(job_id) DO UPDATE SET status='applied', updated_at=datetime('now')", (jid,))
    # the applied time is kept while the job stays applied and cleared when it stops being applied
    conn.execute("UPDATE applications SET applied_at = CASE WHEN status = 'applied' THEN COALESCE(NULLIF(applied_at, ''), ?) ELSE '' END "
                 "WHERE job_id = ?", (dt.datetime.now().isoformat(timespec="seconds"), jid))


# ---------- domain CVs ----------
def save_domain_cv(conn, domain, name, doc_id, open_url, pdf_url):
    conn.execute("INSERT INTO domain_cvs (domain, name, doc_id, open_url, pdf_url) VALUES (?,?,?,?,?) "
                 "ON CONFLICT(domain) DO UPDATE SET name=excluded.name, doc_id=excluded.doc_id, "
                 "open_url=excluded.open_url, pdf_url=excluded.pdf_url, built_at=datetime('now')",
                 (domain, name, doc_id, open_url, pdf_url))


def get_domain_cvs(conn):
    return {r["domain"]: {"name": r["name"], "doc_id": r["doc_id"], "open_url": r["open_url"], "pdf_url": r["pdf_url"]}
            for r in conn.execute("SELECT * FROM domain_cvs")}
