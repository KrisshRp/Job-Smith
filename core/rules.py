"""Pure rules: keys, dates, freshness, years parsing, the gate. No I/O, no database."""
import datetime as dt, hashlib, re

FRESH_DAYS, STALE_DAYS, DROP_DAYS = 3, 7, 30  # <=3 new, <=7 recent, <=30 may be dead, >30 dropped
BANDS = [(75, "strong"), (60, "apply"), (0, "skip")]
SUFFIX = re.compile(r"\b(pvt|private|ltd|limited|llp|inc|llc|corp|corporation|technologies|technology|solutions)\b")
EXP_RE = re.compile(r"(\d{1,2})\s*(?:\+|(?:-|–|to)\s*(\d{1,2}))?\s*\+?\s*(?:years|yrs|year|yr)\b", re.I)
SCORE_WEIGHTS = (0.35, 0.35, 0.30)  # skills, level, alignment


def norm(s):
    s = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())
    s = SUFFIX.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def make_key(title, company):
    return hashlib.sha1(f"{norm(title)}|{norm(company)}".encode()).hexdigest()[:10]


def years_exp(profile, today=None):
    """Years since start_date (YYYY-MM). A missing or placeholder date (a new profile) counts as 0 years."""
    try:
        y, m = map(int, str(profile.get("start_date", "")).split("-"))
        return max(0.0, ((today or dt.date.today()) - dt.date(y, m, 1)).days / 365.25)
    except (ValueError, TypeError):
        return 0.0


def overall(skills, level, alignment):
    a, b, c = SCORE_WEIGHTS
    return round(a * skills + b * level + c * alignment)


def verdict(score):
    return next(v for lim, v in BANDS if score >= lim)


# ---------- dates ----------
def naukri_date(url):
    """Naukri job URLs end in DDMMYY + 6-digit serial: the original posting day (the page date is a refresh date)."""
    m = re.search(r"-(\d{2})(\d{2})(\d{2})\d{6}$", url or "")
    if not m:
        return ""
    try:
        return dt.date(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
    except ValueError:
        return ""


def best_date(date_raw, url):
    """Earliest trustworthy posting date as ISO text, or ''."""
    d = (date_raw or "")[:10]
    nd = naukri_date(url)
    return min(d, nd) if d and nd else (nd or d)


def age_days(date_raw, url, today=None):
    try:
        return ((today or dt.date.today()) - dt.date.fromisoformat(best_date(date_raw, url))).days
    except ValueError:
        return None


def freshness(date_raw, url, today=None):
    a = age_days(date_raw, url, today)
    if a is None:
        return "unknown"
    return "new" if a <= FRESH_DAYS else "recent" if a <= STALE_DAYS else "maybe-dead" if a <= DROP_DAYS else "old"


# ---------- years required ----------
def parse_exp(raw, jd):
    """(min, max) years required, or (None, None). Prefer the structured field, else text near 'experience'."""
    m = EXP_RE.search(raw or "")
    if m and int(m.group(1)) <= 25:
        return int(m.group(1)), (int(m.group(2)) if m.group(2) else None)
    jd = jd or ""
    for m in EXP_RE.finditer(jd):
        before = jd[max(0, m.start() - 25): m.start()].lower()
        if re.search(r"\b(over|for|more than|last|past|since)\s*$", before):
            continue  # "over 30 years" = company history, not a requirement
        ctx = jd[max(0, m.start() - 80): m.end() + 60].lower()
        if int(m.group(1)) <= 25 and any(w in ctx for w in (
                "experience", "exp", "required", "requirement", "minimum", "proven", "hands-on", "engineering", "development")):
            return int(m.group(1)), (int(m.group(2)) if m.group(2) else None)
    return None, None


# ---------- gate ----------
def decide_gate(job, jd, targets, years, today=None):
    """job: dict with title, location, job_type, exp_raw, date_raw, url. Returns (gate, reason, fresh, posted_iso).

    gate: pass | stretch (asks for more years than you have: the 'danger zone') | fail."""
    title, loc = job["title"].lower(), (job.get("location") or "").lower()
    lo, hi = parse_exp(job.get("exp_raw"), jd)
    fresh = freshness(job.get("date_raw"), job.get("url"), today)
    posted = best_date(job.get("date_raw"), job.get("url"))
    reason = ""
    if any(x in title for x in targets["title_exclude"]):
        reason = "title excluded"
    elif not any(re.search(r"\b" + re.escape(w.lower()), title) for w in targets["title_include"]):
        reason = "title off-target"
    elif "intern" in (job.get("job_type") or "").lower():
        reason = "internship"
    elif loc and loc != "remote (worldwide)" and not any(x.lower() in loc for x in targets["locations"]):  # remote boards: open to India
        reason = f"location '{job.get('location')}'"
    elif lo is not None and lo > years + targets["years_tolerance"]:
        reason = f"needs {lo}+ yrs, have {years:.1f}"
    elif targets.get("min_band_floor") is not None and hi is not None and hi < targets["min_band_floor"]:
        reason = f"band {lo}-{hi} yrs below floor {targets['min_band_floor']}"
    if not reason and fresh == "old":
        reason = f"older than {DROP_DAYS} days"
    gate = "stretch" if reason.startswith("needs ") else "fail" if reason else "pass"
    note = reason or ("no JD text" if not jd else (f"exp {lo}-{hi or '+'} yrs" if lo is not None else ""))
    return gate, note, fresh, posted


# ---------- contact email found in a posting ----------
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_OBF = ((re.compile(r"\s*[\[(]\s*at\s*[\])]\s*", re.I), "@"), (re.compile(r"\s*[\[(]\s*dot\s*[\])]\s*", re.I), "."))
_BAD_LOCAL = re.compile(r"^(no[-_.]?reply|do[-_.]?not[-_.]?reply|privacy|unsubscribe|abuse|webmaster|postmaster|mailer-daemon|"
                        r"notifications?|newsletter|legal|dpo|gdpr|press|billing|support|help|feedback|security|accommodations?|accessibility|diversity|inclusion|ombuds(man)?|compliance|ethics)$")
_BAD_DOMAIN = re.compile(r"(^|\.)(example\.(com|org)|sentry\.io|wixpress\.com|naukri\.com|indeed\.com|linkedin\.com|glassdoor\.[a-z.]+|"
                         r"foundit\.in|monster(india)?\.com|shine\.com|instahyre\.com|wellfound\.com|angel\.co|jobspy\.[a-z]+)$")
_BAD_TLD = {"png", "jpg", "jpeg", "gif", "svg", "webp", "css", "js", "ico", "pdf", "woff", "woff2"}
_HR = re.compile(r"(hr|career|careers|job|jobs|recruit|recruiter|recruitment|talent|hiring|apply|resume|cv|people|join)")


def find_email(text):
    """The most likely recruiter address in `text` (a posting or a board's email field), lower case, or ''.
    Skips no-reply, privacy, board and image-like addresses; prefers hr / careers / jobs style names."""
    t = text or ""
    for rx, to in _OBF:
        t = rx.sub(to, t)
    good = []
    for m in EMAIL.findall(t):
        e = m.strip(".").lower()
        local, _, dom = e.partition("@")
        if _BAD_LOCAL.match(local) or _BAD_DOMAIN.search(dom) or dom.rsplit(".", 1)[-1] in _BAD_TLD:
            continue
        good.append(e)
    return next((e for e in good if _HR.search(e.split("@")[0])), good[0] if good else "")
