"""Import a CV (PDF or Word) into the profile and the search targets.

Steps: read the file's text locally (pypdf for PDF; Word is read with the standard library), ask the AI provider to copy the
facts into a fixed JSON shape, then CHECK every item against the CV text before showing it (anything not found in the text is
dropped). Nothing is saved here: `analyse` returns a proposal for the review screen, `apply` merges the sections the person
ticked into profile.json / targets.json (each keeps a .bak copy)."""
import base64, io, json, re, tempfile, zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from . import ai, pipeline, profile as profile_io, targets as targets_io

MAX_BYTES = 6 * 1024 * 1024
MAX_CHARS = 30000
PROMPT_DIR = Path(__file__).resolve().parents[1] / "prompts"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
RELS = "{http://schemas.openxmlformats.org/package/2006/relationships}"


class CvError(Exception):
    pass


# ---------- read the file ----------
def _docx_text(data):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        root = ET.fromstring(z.read("word/document.xml"))
        links = []
        if "word/_rels/document.xml.rels" in z.namelist():
            for r in ET.fromstring(z.read("word/_rels/document.xml.rels")):
                if r.get("TargetMode") == "External" and str(r.get("Target", "")).startswith("http"):
                    links.append(r.get("Target"))
    except (zipfile.BadZipFile, KeyError, ET.ParseError):
        raise CvError("This does not look like a Word .docx file. Save the CV as .docx or PDF and try again.")
    lines = []
    for p in root.iter(W + "p"):
        t = "".join(x.text or "" if x.tag == W + "t" else "\t" if x.tag == W + "tab" else "" for x in p.iter())
        if t.strip():
            lines.append(t.strip())
    return "\n".join(lines), links


def _pdf_text(data):
    from pypdf import PdfReader
    try:
        rd = PdfReader(io.BytesIO(data))
        if rd.is_encrypted:
            raise CvError("This PDF is password protected. Remove the password and try again.")
        text, links = [], []
        for pg in rd.pages:
            text.append(pg.extract_text() or "")
            for a in pg.get("/Annots") or []:
                u = (a.get_object().get("/A") or {}).get("/URI")
                if u and str(u).startswith("http"):
                    links.append(str(u))
    except CvError:
        raise
    except Exception as e:
        raise CvError(f"Could not read this PDF ({type(e).__name__}).")
    return "\n".join(text), links


def read_cv(filename, data):
    """(text, links) from a .pdf or .docx. Raises CvError with a message fit for the screen."""
    if len(data) > MAX_BYTES:
        raise CvError("That file is larger than 6 MB.")
    ext = Path(filename or "").suffix.lower()
    if ext == ".pdf" or data[:5] == b"%PDF-":
        text, links = _pdf_text(data)
    elif ext == ".docx" or data[:2] == b"PK":
        text, links = _docx_text(data)
    elif ext == ".doc":
        raise CvError("Old .doc files are not supported. Save the CV as .docx or PDF and try again.")
    else:
        raise CvError("Upload a PDF or a Word .docx file.")
    text = re.sub(r"[ \t]+\n", "\n", text).strip()
    if len(text) < 200:
        raise CvError("No readable text found. A scanned PDF (a picture of a page) cannot be read; export the CV as a text PDF or .docx.")
    links = list(dict.fromkeys(links))
    if links:
        text += "\n\nLinks in the document:\n" + "\n".join(links)
    return text[:MAX_CHARS], links


# ---------- ask the AI ----------
def _arr(items, **props):
    return {"type": "array", "items": items}


S = {"type": "string"}
SL = {"type": "array", "items": S}


def _obj(**props):
    return {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}


def schema():
    return _obj(name=S, title=S, location=S, email=S, phone=S, summary=S, first_job_start=S,
                links=_arr(_obj(platform=S, url=S)), skills=_arr(_obj(name=S, group=S)),
                experience=_arr(_obj(org=S, title=S, period=S, bullets=SL)),
                projects=_arr(_obj(name=S, tech_stack=SL, bullets=SL)),
                education=_arr(_obj(degree=S, school=S, years=S)),
                target_titles=SL, target_locations=SL, target_title_words=SL)


def compose(text):
    system = (PROMPT_DIR / "system.md").read_text(encoding="utf-8")
    task = (PROMPT_DIR / "cv-import.md").read_text(encoding="utf-8")
    return f"{system}\n\n{task}\n\nCV:\n<<<CV\n{text}\nCV>>>"


# ---------- check against the CV text ----------
def _norm(s):
    return re.sub(r"[^a-z0-9+#.]+", " ", str(s).lower()).strip()


class Checker:
    def __init__(self, text):
        self.flat = " " + re.sub(r"\s+", " ", _norm(text)) + " "
        self.tokens = set(self.flat.split())
        self.digits = re.sub(r"\D", "", text)
        self.nums = set(re.findall(r"\d+(?:\.\d+)?", text))
        self.warn = []

    def has(self, s, cover=0.75):
        n = _norm(s)
        if not n:
            return False
        if f" {n} " in self.flat:
            return True
        toks = n.split()
        return len(toks) >= 3 and sum(t in self.tokens for t in toks) / len(toks) >= cover

    def bullet(self, b):
        return self.has(b, 0.7) and all(n in self.nums for n in re.findall(r"\d+(?:\.\d+)?", b))

    def phone(self, p):
        d = re.sub(r"\D", "", p)
        return len(d) >= 7 and d in self.digits


def check(out, text):
    """Keep only what the CV text supports. Returns (proposal, warnings)."""
    c, warns = Checker(text), []

    def drop(kind, what):
        warns.append(f"Dropped {kind} not found in your CV text: {what}")
    pf = {k: str(out.get(k) or "").strip() for k in ("name", "title", "location", "summary")}
    if pf["name"] and not c.has(pf["name"]):
        drop("name", pf["name"]); pf["name"] = ""
    email = str(out.get("email") or "").strip().lower()
    if email and email not in text.lower():
        drop("email", email); email = ""
    phone = str(out.get("phone") or "").strip()
    if phone and not c.phone(phone):
        drop("phone", phone); phone = ""
    pf["contact"] = {"email": email, "phone": phone}
    start = str(out.get("first_job_start") or "").strip()
    if not re.fullmatch(r"(19|20)\d\d-(0[1-9]|1[0-2])", start) or start[:4] not in text:
        if start:
            drop("start date", start)
        start = ""
    pf["start_date"] = start
    links = []
    for l in out.get("links") or []:
        u = str(l.get("url", "")).strip()
        if u.startswith("http") and u.lower().rstrip("/") in text.lower():
            links.append({"platform": str(l.get("platform", "")).strip(), "url": u})
        elif u:
            drop("link", u)
    skills, seen = [], set()
    for s in out.get("skills") or []:
        n = str(s.get("name", "")).strip()
        if not n or n.lower() in seen:
            continue
        if c.has(n):
            seen.add(n.lower())
            skills.append({"name": n, "group": str(s.get("group", "")).strip(), "level": None, "source": "cv"})
        else:
            drop("skill", n)
    exp = []
    for r in out.get("experience") or []:
        org, title = str(r.get("org", "")).strip(), str(r.get("title", "")).strip()
        if not (c.has(org) or c.has(title)):
            drop("job", f"{title} at {org}"); continue
        bl = [b.strip() for b in r.get("bullets") or [] if str(b).strip()]
        good = [b for b in bl if c.bullet(b)]
        if len(good) < len(bl):
            warns.append(f"{len(bl) - len(good)} bullet(s) in '{title}' were dropped (wording or numbers not found in the CV).")
        exp.append({"org": org, "title": title, "period": str(r.get("period", "")).strip(), "tags": [], "bullets": good})
    proj = []
    for r in out.get("projects") or []:
        n = str(r.get("name", "")).strip()
        if not c.has(n):
            drop("project", n); continue
        bl = [b.strip() for b in r.get("bullets") or [] if str(b).strip()]
        good = [b for b in bl if c.bullet(b)]
        if len(good) < len(bl):
            warns.append(f"{len(bl) - len(good)} bullet(s) in project '{n}' were dropped (wording or numbers not found in the CV).")
        proj.append({"name": n, "tech_stack": [t for t in r.get("tech_stack") or [] if c.has(t)], "bullets": good})
    edu = []
    for r in out.get("education") or []:
        d, s_ = str(r.get("degree", "")).strip(), str(r.get("school", "")).strip()
        if c.has(d) or c.has(s_):
            edu.append({"degree": d, "school": s_, "years": str(r.get("years", "")).strip()})
        else:
            drop("education", f"{d} {s_}")
    lst = lambda k, n: list(dict.fromkeys(str(x).strip()[:60] for x in out.get(k) or [] if str(x).strip()))[:n]
    tg = {"titles": lst("target_titles", 8), "locations": lst("target_locations", 12), "title_include": lst("target_title_words", 20)}
    prof = dict(pf, links=links, skills=skills, experience=exp, projects=proj, education=edu)
    return {"profile": prof, "targets": tg}, warns


def analyse(prof, filename, data, call=ai.run, log=None):
    """Read, ask, check. `call` is injectable for tests. Returns the proposal plus what the profile has today."""
    text, _links = read_cv(filename, data)
    try:
        out, provider = call(compose(text), schema(), want="name", log=log)
    except ai.AIError as e:
        raise CvError(f"The AI provider could not read the CV: {str(e)[:300]}")
    proposal, warns = check(out, text)
    if not (proposal["profile"]["experience"] or proposal["profile"]["skills"] or proposal["profile"]["name"]):
        raise CvError("Nothing usable was found in this file. Is it a CV?")
    return dict(proposal=proposal, warnings=warns, provider=provider, chars=len(text),
                current=dict(profile=profile_io.load(prof) if (Path(prof) / "profile.json").exists() else {},
                             targets=targets_io.load(prof) if (Path(prof) / "targets.json").exists() else {}))


# ---------- apply the ticked sections ----------
LISTS = {"links": lambda x: x.get("url", "").lower(), "skills": lambda x: x.get("name", "").lower(),
         "experience": lambda x: f"{x.get('org', '')}|{x.get('title', '')}".lower(), "projects": lambda x: x.get("name", "").lower(),
         "education": lambda x: f"{x.get('degree', '')}|{x.get('school', '')}".lower()}
PERSONAL = ("name", "title", "location", "summary", "start_date")


def merge_profile(cur, prop, choices):
    """choices: {section: 'skip' | 'add' | 'replace'}; sections: personal + the five lists. Returns a new profile dict."""
    out = json.loads(json.dumps(cur))
    mode = choices.get("personal", "skip")
    if mode != "skip":
        for k in PERSONAL:
            if prop.get(k) and (mode == "replace" or not str(out.get(k) or "").strip()):
                out[k] = prop[k]
        c = dict(out.get("contact") or {})
        for k in ("email", "phone"):
            if prop["contact"].get(k) and (mode == "replace" or not str(c.get(k) or "").strip()):
                c[k] = prop["contact"][k]
        out["contact"] = c
    for sec, key in LISTS.items():
        mode, new = choices.get(sec, "skip"), prop.get(sec) or []
        if mode == "replace":
            out[sec] = new
            if sec == "skills":  # keep the levels you already set for skills that are still listed
                lv = {x.get("name", "").lower(): x.get("level") for x in cur.get("skills") or []}
                for x in out[sec]:
                    x["level"] = lv.get(x["name"].lower(), x.get("level"))
            if sec == "projects":  # a CV never holds the stories you wrote: keep them for projects that are still listed
                st = {x.get("name", "").lower(): x["story"] for x in cur.get("projects") or [] if x.get("story")}
                out[sec] = [dict(x, story=st[x["name"].lower()]) if x["name"].lower() in st else x for x in new]
        elif mode == "add":
            have = {key(x) for x in out.get(sec) or []}
            out[sec] = (out.get(sec) or []) + [x for x in new if key(x) not in have]
    return out


def merge_targets(cur, prop, choices):
    out = dict(cur)
    for k, sec in (("titles", "titles"), ("locations", "locations"), ("title_include", "title_include")):
        mode = choices.get(f"targets_{sec}", "skip")
        new = prop.get(k) or []
        if mode == "replace" and new:
            out[k] = new
        elif mode == "add":
            low = {x.lower() for x in out.get(k) or []}
            out[k] = list(out.get(k) or []) + [x for x in new if x.lower() not in low]
    return out


def apply(prof, proposal, choices):
    """Save the ticked sections. Returns a short summary of what changed."""
    prof = Path(prof)
    done = []
    if any(choices.get(s, "skip") != "skip" for s in ("personal", *LISTS)):
        cur = profile_io.load(prof) if (prof / "profile.json").exists() else {}
        profile_io.save(prof, merge_profile(cur, proposal["profile"], choices))
        done.append("profile")
    if any(choices.get(f"targets_{s}", "skip") != "skip" for s in ("titles", "locations", "title_include")):
        targets_io.save(prof, merge_targets(targets_io.load(prof), proposal["targets"], choices))
        done.append("search targets")
    return dict(saved=done)
