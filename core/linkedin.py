"""LinkedIn without tripping its rate limit. The search asks for job cards only; descriptions are fetched afterwards, slowly, and only
for new jobs that pass the title and place filter. The first refusal (429, sign-in wall) stops LinkedIn for the rest of the run."""
import datetime as dt, logging, random, re, time
from contextlib import contextmanager
from urllib.parse import urlparse

DETAILS_MAX = 40                 # descriptions per run
QUERY_PAUSE = (6, 10)            # seconds after a search query
DETAIL_PAUSE = (3, 6)            # seconds between descriptions
MIN_HOURS = 72                   # never ask for less than three days of postings
BLOCKED = re.compile(r"\b(429|403|999)\b|blocked|unexpected page", re.I)
TRY_LATER = "LinkedIn is limiting requests. Try again in a few hours."


class Blocked(RuntimeError):
    pass


@contextmanager
def watch():
    """Collect what the jobspy LinkedIn scraper logs: it swallows its errors and returns an empty list."""
    messages = []
    handler = logging.Handler()
    handler.emit = lambda record: messages.append(record.getMessage())
    log = logging.getLogger("jobspy.linkedin")
    log.addHandler(handler)
    try:
        yield messages
    finally:
        log.removeHandler(handler)


def is_blocked(messages):
    return any(BLOCKED.search(m) for m in messages)


def pause(span, sleep=time.sleep):
    sleep(random.uniform(*span))


def hours_since(last_run_iso, hours_old, now=None):
    """How far back to search: since the last run that got LinkedIn results (plus half a day), at least three days, never more than asked."""
    if not last_run_iso:
        return hours_old
    now = now or dt.datetime.now()
    gap = (now - dt.datetime.fromisoformat(last_run_iso)).total_seconds() / 3600 + 12
    return int(min(hours_old, max(MIN_HOURS, gap)))


def _session_get():
    from jobspy.linkedin import LinkedIn, RequestsRotating, ScraperInput, create_session, headers  # the client the search itself uses
    from jobspy.model import Site
    session = create_session(RequestsRotating(None, clear_cookies=True), ScraperInput(site_type=[Site.LINKEDIN]), headers)

    def get(url):
        r = session.get(url)
        return r.status_code, str(r.url), r.text
    return get


def description(url, get):
    """The posting text of one job page; '' when the page has none. Raises Blocked when LinkedIn refuses."""
    status, final, text = get(url)
    path = urlparse(final).path
    if status in (403, 429, 999) or re.search(r"authwall|/login|/signup|/uas/", path):
        raise Blocked(TRY_LATER)
    if status != 200:
        return ""
    from bs4 import BeautifulSoup
    div = BeautifulSoup(text, "html.parser").find("div", class_="show-more-less-html__markup")
    return div.get_text("\n", strip=True) if div else ""


def fill(records, log=lambda *_: None, get=None, sleep=time.sleep, cancelled=lambda: False):
    """Put the description into the records that have none, in place. Returns how many were filled; raises Blocked (the ones
    filled before stay filled)."""
    todo = [r for r in records if not r.get("desc") and "/jobs/view/" in r.get("url", "")]
    if len(todo) > DETAILS_MAX:
        log(f"linkedin: {len(todo)} new jobs need a description, reading the first {DETAILS_MAX}")
    todo = todo[:DETAILS_MAX]
    if not todo:
        return 0
    get = get or _session_get()
    done = 0
    for i, rec in enumerate(todo):
        if cancelled():
            break
        if i:
            pause(DETAIL_PAUSE, sleep)
        try:
            rec["desc"] = description(rec["url"], get)
        except Blocked:
            raise Blocked(f"{TRY_LATER} Got {done} of {len(todo)} descriptions.")
        except Exception as e:  # one slow or broken page does not stop the others
            log(f"linkedin: {rec['url']}: {type(e).__name__}")
            continue
        done += bool(rec["desc"])
    return done
