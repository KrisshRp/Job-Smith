"""Job-alert emails as a job source: Naukri, Indeed, Wellfound and Foundit send "new jobs for you" mails. This turns the HTML body of
one such mail into job records (title, company, location, link, experience, a short text), the same shape every other source returns.

Only the four sender addresses in SENDERS are ever read, and only these fields are kept; the mail itself is not stored.
Links: Naukri job links are public pages and are kept without their tracking query. Wellfound and Indeed links are click-tracking
redirects without a login and are kept as they are. Foundit links carry the person's auto-login token, so they are never stored: the
record gets a public Foundit search link for the title instead."""
import re
from html.parser import HTMLParser
from urllib.parse import quote, urlparse

SENDERS = {"naukri": "naukrialerts@naukri.com", "indeed": "donotreply@match.indeed.com",
           "wellfound": "team@hi.wellfound.com", "foundit": "jobmessenger@monsterindia.com"}
ACTIONS = {"apply", "view job", "apply now", "quick apply", "easily apply", "view all jobs", "view more jobs", "get app", "yes", "no", "sign in",
           "find jobs", "unsubscribe", "update profile", "report fraud", "pause these emails", "help centre"}
INVISIBLE = dict.fromkeys(map(ord, "͏­​‌‍﻿"), None)


class _Tokens(HTMLParser):
    """The mail as an ordered list of ("a", href, text) and ("t", text) tokens; each block-level tag starts a new text line."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tok, self.skip, self.cur, self.line = [], 0, None, []

    def _flush(self):
        t = " ".join("".join(self.line).split())
        self.line = []
        if t:
            self.tok.append(("t", t))

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "a":
            self._flush()
            self.cur = [dict(attrs).get("href") or "", []]
        elif tag in ("br", "tr", "p", "div", "td", "li", "table"):
            self._flush() if self.cur is None else None

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip -= 1
        elif tag == "a" and self.cur is not None:
            text = " ".join("".join(self.cur[1]).split())
            if text:
                self.tok.append(("a", self.cur[0], text))
            self.cur = None
        elif tag in ("tr", "p", "div", "td", "li", "table") and self.cur is None:
            self._flush()

    def handle_data(self, d):
        if self.skip:
            return
        d = d.translate(INVISIBLE)
        (self.cur[1] if self.cur is not None else self.line).append(d)


def tokens(html):
    p = _Tokens()
    p.feed(html or "")
    p._flush()
    return p.tok


def _is_title(board, href, text):
    low = text.lower().strip().rstrip(" →»>").strip()
    if low in ACTIONS or len(text) < 4 or re.fullmatch(r"[\d.\s]+", text):
        return False
    h, host = href or "", (urlparse(href or "").netloc or "").lower()
    if board == "naukri":
        return "/jd/job-listings-" in h
    if board == "indeed":
        return "/pagead/clk" in h
    if board == "wellfound":
        return host == "links.wellfound.com" and low not in ("ready to interview", "open to offers", "closed to offers", "unsubscribe from this alert")
    if board == "foundit":
        return "foundit.in" in host and "/autologin/" in h.lower() and not low.startswith("http")
    return False


def _blocks(board, toks):
    """[(title, href, [text lines until the next job or action])]."""
    out, cur = [], None
    for t in toks:
        if t[0] == "a":
            if _is_title(board, t[1], t[2]) and (cur is None or t[2] != cur[0] or t[1] != cur[1]):
                cur = [t[2], t[1], []]
                out.append(cur)
            elif t[2].lower().rstrip(" →»>").strip() in ACTIONS or t[1].startswith("mailto"):
                cur = None if t[2].lower().rstrip(" →»>").strip() in ACTIONS else cur
        elif cur is not None and len(cur[2]) < 6:
            cur[2].append(t[1])
    return [(a, b, c) for a, b, c in out if c]


SALARY = re.compile(r"lacs|lakh|not disclosed|\bpa\b|₹|rs\.? ?\d|a month|a year|per (month|year)", re.I)


def _naukri(title, href, lines):
    lines = [x for x in lines if not re.fullmatch(r"\d(\.\d)?", x)]
    company = lines[0]
    rest = [x for x in lines[1:] if not SALARY.search(x)]
    return dict(company=company, location=rest[0] if rest else "", exp_raw="", url=href.split("?")[0])


def _indeed(title, href, lines):
    return dict(company=lines[0], location=lines[1] if len(lines) > 1 and not SALARY.search(lines[1]) else "", exp_raw="", url=href)


def _wellfound(title, href, lines):
    company = lines[0].split(" / ")[0].strip()
    parts = [p.strip() for p in (lines[1].split("|") if len(lines) > 1 else [])]
    exp = next((re.search(r"(\d+)\s*\+?\s*years?", p) for p in parts if "exp" in p.lower()), None)
    money = re.compile(r"[\u20b9$\u20ac\u00a3]|equity|\bk\b|\d\s*[lk]\b", re.I)  # the salary part comes first when there is one
    loc = ", ".join(p for p in parts if p and "exp" not in p.lower() and not money.search(p))
    return dict(company=company, location=loc, exp_raw=f"{exp.group(1)} years" if exp else "", url=href)


def _foundit(title, href, lines):
    return dict(company=lines[0], location=lines[1] if len(lines) > 1 else "", exp_raw="",
               url="https://www.foundit.in/srp/results?query=" + quote(title))  # the mail's own link holds an auto-login token: not stored


BOILER = ("update your profile", "wishing you", "beware of", "last updated", "have a question", "please do not", "you have received", "©", "how is the search",
          "top job matching", "hi ", "mailer")


def _foundit_text_jobs(toks):
    """Foundit's other layout: the title, company and place are plain text lines that follow a button link, not a link themselves."""
    out, i = [], 0
    while i < len(toks):
        if toks[i][0] == "a" and toks[i][2].lower().rstrip(" →»>").strip() in ACTIONS | {""}:
            j, lines = i + 1, []
            while j < len(toks) and toks[j][0] == "t" and len(lines) < 4:
                lines.append(toks[j][1])
                j += 1
            if len(lines) >= 3 and not any(lines[0].lower().startswith(b) for b in BOILER) and len(lines[0]) < 120:
                out.append((lines[0], "", lines[1:]))
            i = j
        else:
            i += 1
    return out


PARSERS = {"naukri": _naukri, "indeed": _indeed, "wellfound": _wellfound, "foundit": _foundit}


def parse(board, html, date=""):
    """Job records found in one alert mail. `date` = the mail's date (ISO), used as the posting date."""
    out, toks = [], tokens(html)
    blocks = _blocks(board, toks)
    if board == "foundit":
        blocks += [b for b in _foundit_text_jobs(toks) if b[0] not in {x[0] for x in blocks}]
    for title, href, lines in blocks:
        try:
            d = PARSERS[board](title, href, lines)
        except IndexError:
            continue
        if not d["company"]:
            continue
        out.append(dict(title=title.strip(), company=d["company"].strip(), location=d["location"].strip(), url=d["url"], desc=" · ".join(lines)[:400],
                        date=(date or "")[:10], exp_raw=d["exp_raw"], source=f"{board}-alert", direct="", contact="", jtype=""))
    return out


def dedupe(recs):
    seen, out = set(), []
    for r in recs:
        k = (r["title"].lower(), r["company"].lower())
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out
