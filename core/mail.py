"""Reply tracking (N8): match inbox mail to the jobs you liked / applied to and label it. Deterministic, no AI.

Pure logic: `sync(prof, fetch)` takes a `fetch(since_epoch)` function that yields plain message dicts (scripts/gmail.py
supplies the real one, tests supply a fake). Only messages that match one of your jobs are stored, and only the sender,
subject, a short snippet and the date: never the body, never unrelated mail."""
import datetime as dt, re

from . import db, store

LABELS = ("offer", "rejected", "interview", "assessment", "viewed", "acknowledged", "sent", "other")
# First match wins, so "unfortunately ... after the interview" is a rejection, not an interview invite.
RULES = [
    ("offer", r"offer letter|pleased to offer|happy to offer|glad to offer|job offer|we would like to offer"),
    ("rejected", r"unfortunately|regret to inform|not (?:be )?moving forward|will not be (?:moving|proceeding)|not selected|"
                 r"other candidates|position (?:has been|is) filled|not shortlisted|unable to (?:offer|proceed)|decided not to"),
    ("interview", r"interview|shortlisted|schedule a (?:call|discussion|meeting)|technical round|next round|"
                  r"discussion with|call with|available for a call|your availability|virtual meet"),
    ("assessment", r"assessment|coding (?:test|challenge|round)|take[- ]home|assignment|hackerrank|codility|hackerearth|mettl"),
    ("viewed", r"(?:application|profile|resume|cv) (?:was |has been )?viewed|viewed your (?:application|profile|resume)|"
               r"recruiter viewed|employer viewed"),
    ("acknowledged", r"thank you for applying|thanks for applying|received your application|application (?:was )?received|"
                     r"successfully applied|we have received your|application submitted"),
]
BOARDS = ("naukri.com", "indeed.com", "linkedin.com", "foundit.in", "monsterindia.com", "glassdoor.com", "shine.com",
          "ziprecruiter.com", "instahyre.com", "wellfound.com", "cutshort.io", "internshala.com", "apna.co")
GENERIC = set("pvt ltd limited private inc llp llc corp corporation company co technologies technology solutions services "
              "software systems india the and group labs consulting global digital infotech infosystems tech".split())
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def classify(subject, snippet):
    text = f"{subject} {snippet}".lower()
    for label, rx in RULES:
        if re.search(rx, text):
            return label
    return "other"


def _addr(s):
    m = EMAIL_RE.search(s or "")
    return m.group(0).lower() if m else ""


def _tokens(company):
    return [t for t in re.findall(r"[a-z0-9]+", company.lower()) if len(t) >= 3 and t not in GENERIC]


def _has_word(text, word):
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text) is not None


def match_job(msg, jobs):
    """(job, how) or (None, ''). jobs: dicts with key, title, company, contact, since (ISO date you liked / applied).
    Order: exact recruiter address, then company name (only in the From name / domain / subject for job-board mail)."""
    sender = _addr(msg["from"])
    peer = sender if msg["direction"] == "in" else _addr(msg.get("to", ""))
    for j in jobs:
        if j["contact"] and peer == j["contact"].lower():
            return j, "contact"
    board = any(sender.endswith(b) for b in BOARDS) and msg["direction"] == "in"
    hay = f"{msg['subject']} {msg['from']}".lower() if board else f"{msg['from']} {msg['subject']} {msg['snippet']}".lower()
    hits = [j for j in jobs if (t := _tokens(j["company"])) and any(_has_word(hay, x) for x in t)]
    if msg["direction"] == "out":
        hits = [j for j in hits if j["contact"] and _addr(msg.get("to", "")) == j["contact"].lower()]
    if not hits:
        return None, ""
    if len(hits) > 1:  # same company, several jobs: the one whose title words appear in the mail, else the latest liked
        words = lambda j: {w for w in re.findall(r"[a-z]{4,}", j["title"].lower()) if w not in GENERIC}
        low = f"{msg['subject']} {msg['snippet']}".lower()
        hits.sort(key=lambda j: (-sum(w in low for w in words(j)), -int(j["since"].replace("-", "") or 0)))
    return hits[0], "company"


def tracked_jobs(conn):
    """Jobs you liked (queued / ready / applied): the only jobs mail is matched against."""
    rows = conn.execute("SELECT j.id, j.key, j.title, j.company, j.contact_email, a.status, a.created_at FROM applications a "
                        "JOIN jobs j ON j.id = a.job_id").fetchall()
    return [dict(id=r["id"], key=r["key"], title=r["title"], company=r["company"], contact=r["contact_email"],
                 status=r["status"], since=(r["created_at"] or "")[:10]) for r in rows]


def _meta(conn, key, default=""):
    r = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def _set_meta(conn, key, value):
    conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def sync(prof, fetch, log=lambda *_: None):
    """Fetch mail since the last check (or since your first liked job), store matches, mark emailed jobs as applied."""
    with db.session(prof) as conn:
        jobs = tracked_jobs(conn)
        if not jobs:
            return dict(scanned=0, matched=0, applied=0, note="no liked jobs yet")
        first = min(j["since"] for j in jobs if j["since"]) if any(j["since"] for j in jobs) else dt.date.today().isoformat()
        last = _meta(conn, "mail_synced_to")
        start = max(first, last) if last else first
        since = int(dt.datetime.fromisoformat(start).timestamp()) - 86400  # one day of overlap; stored ids dedupe
        known = {r[0] for r in conn.execute("SELECT id FROM emails")}
    scanned = matched = applied = 0
    newest = since
    rows = []
    for m in fetch(since):
        if m["id"] in known:
            continue
        scanned += 1
        newest = max(newest, m["epoch"])
        j, how = match_job(m, jobs)
        if j is None:
            continue
        label = "sent" if m["direction"] == "out" else classify(m["subject"], m["snippet"])
        rows.append((m, j, how, label))
    with db.session(prof) as conn:
        for m, j, how, label in rows:
            conn.execute("INSERT OR IGNORE INTO emails (id, thread_id, job_id, direction, sender, subject, snippet, received_at, label, matched_by) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?)", (m["id"], m.get("thread", ""), j["id"], m["direction"], m["from"][:200],
                                                         m["subject"][:200], m["snippet"][:240], m["date"], label, how))
            matched += 1
            if label == "sent" and j["status"] in ("queued", "ready", "failed"):
                store.set_mark(conn, j["key"], "applied")  # you emailed the recruiter: that is applying
                j["status"] = "applied"
                applied += 1
        _set_meta(conn, "mail_synced_to", dt.datetime.fromtimestamp(newest).date().isoformat())
        _set_meta(conn, "mail_last_run", dt.datetime.now().isoformat(timespec="seconds"))
        conn.commit()
    log(f"mail: scanned {scanned}, matched {matched}, marked applied {applied}")
    return dict(scanned=scanned, matched=matched, applied=applied)


def dismiss(prof, email_id, on=True):
    with db.session(prof) as conn:
        conn.execute("UPDATE emails SET dismissed=? WHERE id=?", (1 if on else 0, email_id))
        conn.commit()


def status(prof):
    """Everything the Replies page needs: matches grouped by job (newest first) and counts."""
    with db.session(prof) as conn:
        rows = conn.execute(
            "SELECT e.*, j.key, j.title, j.company FROM emails e JOIN jobs j ON j.id = e.job_id ORDER BY e.received_at DESC").fetchall()
        last = _meta(conn, "mail_last_run")
    by_job = {}
    for r in rows:
        d = dict(r)
        g = by_job.setdefault(d["key"], dict(key=d["key"], title=d["title"], company=d["company"], emails=[]))
        g["emails"].append(d)
    rank = {l: i for i, l in enumerate(LABELS)}
    jobs = []
    for g in by_job.values():
        live = [e for e in g["emails"] if not e["dismissed"] and e["direction"] == "in"]
        g["top"] = min((e["label"] for e in live), key=lambda l: rank[l], default="")
        g["latest"] = g["emails"][0]["received_at"]
        jobs.append(g)
    jobs.sort(key=lambda g: g["latest"], reverse=True)
    hot = sum(1 for g in jobs if g["top"] in ("offer", "interview", "assessment"))
    return dict(jobs=jobs, hot=hot, last_run=last)
