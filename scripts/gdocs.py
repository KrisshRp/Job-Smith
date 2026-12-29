"""Google connection + domain-CV builder (Docs/Drive).

Design:
- Pure functions (plan_*, locate) work on plain dicts so they can be unit-tested without Google.
- Google calls are thin wrappers and import the google libraries lazily.
- The original template Doc is never edited: it is copied (Drive files.copy) and only the copy is changed.
- Every replacement reports how many places changed; zero is an error, never a silent success.

Per-profile files (all git-ignored): google_credentials.json (OAuth client, unless GOOGLE_CLIENT_ID/SECRET are set
in .env), google_token.json (written after the user clicks "Connect with Google"), settings.json. Built CV links are
stored in the profile database (domain_cvs).
"""
import json, re, sys, threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import cvedits, db, store  # noqa: E402
from core.gen import CvNotReady  # noqa: E402
from core.config import cfg  # noqa: E402

SCOPES = ["https://www.googleapis.com/auth/documents", "https://www.googleapis.com/auth/drive",
          "https://www.googleapis.com/auth/gmail.readonly"]  # gmail: read-only, for reply tracking (N8)
_connect_state = {}  # profile dir -> {"status": "idle|waiting|done|error", "message": str}


# ---------- paths / settings ----------
def client_file(prof): return Path(prof) / "google_credentials.json"


def client_config():
    """OAuth client from .env (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET), or None to fall back to the profile's file."""
    if cfg.google_client_id and cfg.google_client_secret:
        return {"installed": {"client_id": cfg.google_client_id, "client_secret": cfg.google_client_secret,
                              "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                              "token_uri": "https://oauth2.googleapis.com/token", "redirect_uris": ["http://localhost"]}}
    return None


def has_client(prof):
    return client_config() is not None or client_file(prof).exists()
def token_file(prof): return Path(prof) / "google_token.json"


def load_settings(prof):
    p = Path(prof) / "settings.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def save_settings(prof, patch):
    s = load_settings(prof); s.update(patch)
    (Path(prof) / "settings.json").write_text(json.dumps(s, indent=1), encoding="utf-8")
    return s


def parse_drive_id(text):
    """Accept a Drive/Docs URL or a bare id; return the id or ''."""
    text = (text or "").strip()
    m = re.search(r"/(?:folders|d)/([A-Za-z0-9_-]{20,})", text) or re.search(r"[?&]id=([A-Za-z0-9_-]{20,})", text)
    if m:
        return m.group(1)
    return text if re.fullmatch(r"[A-Za-z0-9_-]{20,}", text) else ""


# ---------- OAuth ----------
def credentials(prof):
    """Return valid google Credentials or None (refreshes an expired token)."""
    tf = token_file(prof)
    if not tf.exists():
        return None
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    creds = Credentials.from_authorized_user_file(str(tf))  # the scopes the user actually granted
    if creds.valid:
        return creds
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        tf.write_text(creds.to_json(), encoding="utf-8")
        return creds
    return None


def granted(prof):
    """Scopes stored in the token (a token from before N8 has no Gmail scope)."""
    tf = token_file(prof)
    try:
        return set(json.loads(tf.read_text(encoding="utf-8")).get("scopes") or []) if tf.exists() else set()
    except ValueError:
        return set()


def status(prof):
    st = {"client_file": has_client(prof), "connected": False, "gmail": False,
          "connect": _connect_state.get(str(prof), {"status": "idle", "message": ""})}
    try:
        st["connected"] = credentials(prof) is not None
        st["gmail"] = st["connected"] and SCOPES[2] in granted(prof)
    except Exception as e:  # corrupt token, offline refresh, etc.
        st["error"] = f"{type(e).__name__}: {str(e)[:120]}"
    return st


def start_connect(prof):
    """Open Google's consent page in the user's browser and store the token when they approve.
    Runs in a background thread so the UI stays responsive; poll status() for the outcome."""
    key = str(prof)
    if not has_client(prof):
        _connect_state[key] = {"status": "error", "message": "No Google OAuth client: set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env, or save google_credentials.json in the profile folder"}
        return _connect_state[key]
    if _connect_state.get(key, {}).get("status") == "waiting":
        return _connect_state[key]
    _connect_state[key] = {"status": "waiting", "message": "Approve access in the browser window that opened (3 min limit)."}

    def run():
        try:
            from google_auth_oauthlib.flow import InstalledAppFlow
            conf = client_config()
            flow = (InstalledAppFlow.from_client_config(conf, SCOPES) if conf
                    else InstalledAppFlow.from_client_secrets_file(str(client_file(prof)), SCOPES))
            creds = flow.run_local_server(port=0, open_browser=True, timeout_seconds=180,
                                          authorization_prompt_message="", success_message="Connected. You can close this tab.")
            token_file(prof).write_text(creds.to_json(), encoding="utf-8")
            _connect_state[key] = {"status": "done", "message": "Connected."}
        except Exception as e:
            _connect_state[key] = {"status": "error", "message": f"{type(e).__name__}: {str(e)[:160]}"}

    threading.Thread(target=run, daemon=True).start()
    return _connect_state[key]


def disconnect(prof):
    token_file(prof).unlink(missing_ok=True)
    _connect_state[str(prof)] = {"status": "idle", "message": ""}


# ---------- text matching (tolerant of dash/space/quote differences) ----------
def _norm(s):
    s = (s or "").replace("–", "-").replace("—", "-").replace("‘", "'").replace("’", "'")
    s = s.replace("“", '"').replace("”", '"').replace(" ", " ")
    return re.sub(r"\s+", " ", s).strip()


def locate(real_text, find):
    """Return the exact substring of real_text that matches `find` ignoring dash/space/quote variants, or None."""
    if find in real_text:
        return find
    pat = ""
    for ch in _norm(find):
        if ch == " ":
            pat += r"\s+"
        elif ch == "-":
            pat += "[-–—]"
        elif ch == "'":
            pat += "[‘’']"
        elif ch == '"':
            pat += '["“”]'
        else:
            pat += re.escape(ch)
    m = re.search(pat, real_text.replace(" ", " "), flags=re.S)
    return m.group(0) if m else None


# ---------- Docs structure helpers ----------
def paragraphs(doc):
    """Yield (start, end, text, style) for each top-level paragraph of a documents.get response."""
    for el in doc.get("body", {}).get("content", []):
        p = el.get("paragraph")
        if not p:
            continue
        text = "".join(e.get("textRun", {}).get("content", "") for e in p.get("elements", []))
        yield el["startIndex"], el["endIndex"], text, p.get("paragraphStyle", {}).get("namedStyleType", "")


def doc_text(doc):
    return "\n".join(t for _, _, t, _ in paragraphs(doc))


def plan_drops(doc, project_names, keep, section_stop=None):
    """deleteContentRange requests (descending) removing project blocks not in `keep`.

    A block runs from its heading paragraph to the next heading paragraph or ALL-CAPS section label.
    The final newline of the document is never included."""
    paras = list(paragraphs(doc))
    last_end = paras[-1][1] if paras else 0
    keep_n = {_norm(k).lower() for k in keep}
    names = {_norm(n).lower() for n in project_names}

    def is_boundary(text, style):
        t = _norm(text)
        return style.startswith("HEADING") or style == "TITLE" or (len(t) > 3 and t.isupper() and len(t) < 60)

    reqs = []
    for i, (s, e, text, style) in enumerate(paras):
        n = _norm(text).lower()
        if n in names and n not in keep_n and style.startswith("HEADING"):
            end = last_end - 1
            for s2, _, t2, st2 in paras[i + 1:]:
                if is_boundary(t2, st2):
                    end = s2
                    break
            reqs.append({"deleteContentRange": {"range": {"startIndex": s, "endIndex": min(end, last_end - 1)}}})
    return sorted(reqs, key=lambda r: -r["deleteContentRange"]["range"]["startIndex"])


def plan_replacements(doc, pairs):
    """replaceAllText requests plus a list of (label, found?) so callers can report misses."""
    all_text = "\n".join(t for _, _, t, _ in paragraphs(doc))
    reqs, report = [], []
    for label, find, new in pairs:
        real = None
        for _, _, t, _ in paragraphs(doc):
            real = locate(t, find)
            if real:
                break
        if real is None:
            real = locate(all_text, find)
        report.append({"label": label, "found": real is not None})
        if real is not None and real != new:
            reqs.append({"replaceAllText": {"containsText": {"text": real, "matchCase": True}, "replaceText": new}})
    return reqs, report


def spec_pairs(template, spec):
    """(label, find, replace) from the template description and one domain spec."""
    pairs = []
    if spec.get("headline"):
        pairs.append(("headline", template["headline"], spec["headline"]))
    if spec.get("summary"):
        pairs.append(("summary", template["summary"], spec["summary"]))
    for label, new in (spec.get("skills") or {}).items():
        pairs.append((f"skills: {label}", template["skills"][label], new))
    return pairs


def plan_cv(doc, template, spec):
    """Full plan for one domain CV on a documents.get response. Returns (drop_reqs, replace_reqs, report)."""
    drops = plan_drops(doc, template["projects"], spec.get("keep_projects", template["projects"]))
    reps, report = plan_replacements(doc, spec_pairs(template, spec))
    headings = {_norm(t).lower() for _, _, t, style in paragraphs(doc) if style.startswith("HEADING")}
    report += [{"label": f"project {p}", "found": _norm(p).lower() in headings} for p in template["projects"]]  # an unknown heading would stay on every CV
    return drops, reps, report


# ---------- Google calls ----------
def services(prof):
    from googleapiclient.discovery import build
    creds = credentials(prof)
    if creds is None:
        raise RuntimeError("Not connected to Google. Use 'Connect with Google' in Settings.")
    return build("docs", "v1", credentials=creds, cache_discovery=False), build("drive", "v3", credentials=creds, cache_discovery=False)


def _build(prof, cfg, name, spec, dry_run=False):
    """Copy the template Doc into the Drive folder and apply one spec to the copy. Returns the result dict."""
    st = load_settings(prof)
    template_id = parse_drive_id(st.get("template_doc", ""))
    folder_id = parse_drive_id(st.get("drive_folder", ""))
    if not template_id:
        raise CvNotReady("Set the base CV (template) Google Doc link in Settings first.")
    if not status(prof)["connected"]:
        raise CvNotReady("Connect Google in Settings first.")
    docs, drive = services(prof)
    # read the TEMPLATE only to plan; edits go to the copy
    tdoc = docs.documents().get(documentId=template_id).execute()
    drops, reps, report = plan_cv(tdoc, cfg["template"], spec)
    ereps, ereport = plan_replacements(tdoc, [(before, before, after) for before, after in spec.get("doc_edits") or []])  # keyword edits to bullet text
    reps = reps + ereps
    result = {"name": name, "report": report, "edit_report": ereport, "drops": len(drops), "replacements": len(reps)}
    missing = [r["label"] for r in report if not r["found"]]
    if missing:
        raise ValueError("Template text not found for: " + ", ".join(missing) + ". Update the 'template' text in cv_domains.json.")
    if dry_run:
        result["dry_run"] = True
        return result
    body = {"name": name}
    if folder_id:
        body["parents"] = [folder_id]
    copy = drive.files().copy(fileId=template_id, body=body, fields="id,webViewLink", supportsAllDrives=True).execute()
    doc_id = copy["id"]
    if drops:
        docs.documents().batchUpdate(documentId=doc_id, body={"requests": drops}).execute()
    if reps:
        res = docs.documents().batchUpdate(documentId=doc_id, body={"requests": reps}).execute()
        changed = [r.get("replaceAllText", {}).get("occurrencesChanged", 0) for r in res.get("replies", [])]
        if any(c == 0 for c in changed):
            result["warning"] = "some replacements changed 0 places; open the Doc and check"
        for rep, req, n in zip([x for x in ereport if x["found"]], ereps, changed[len(reps) - len(ereps):]):
            rep["found"] = n > 0  # the line was in the base CV but not in this copy
    result.update(doc_id=doc_id, open_url=f"https://docs.google.com/document/d/{doc_id}/edit",
                  pdf_url=f"https://docs.google.com/document/d/{doc_id}/export?format=pdf")
    return result


def build_domain_cv(prof, domain, dry_run=False):
    """A job-independent CV for one specialism (cv_domains.json), saved to domain_cvs."""
    prof = Path(prof)
    cfg = json.loads((prof / "cv_domains.json").read_text(encoding="utf-8"))
    spec = cfg["domains"][domain]
    result = _build(prof, cfg, f"{cfg.get('name_prefix', 'CV')} - {spec.get('label', domain)}", spec, dry_run)
    result["domain"] = domain
    if not dry_run:
        with db.session(prof) as conn:
            store.save_domain_cv(conn, domain, result["name"], result["doc_id"], result["open_url"], result["pdf_url"])
            conn.commit()
    return result


def build_job_cv(prof, key, dry_run=False):
    """A CV for one liked job from its stored cv spec plus the keyword edits that are applied; saves the links on the application."""
    prof = Path(prof)
    cfg = json.loads((prof / "cv_domains.json").read_text(encoding="utf-8"))
    with db.session(prof) as c:
        r = c.execute("SELECT a.cv_spec, a.cv_edits, j.title, j.company, j.id FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.key=?", (key,)).fetchone()
    if r is None or not r["cv_spec"]:
        raise ValueError("this job has no CV spec yet (generate the application text first)")
    name = re.sub(r"[\/:*?\"<>|]", " ", f"{cfg.get('name_prefix', 'CV')} - {r['company']} - {r['title']}")[:100].strip()
    stored = json.loads(r["cv_edits"] or "[]")
    spec = cvedits.job_spec(cfg, json.loads(r["cv_spec"]), stored)
    result = _build(prof, cfg, name, spec, dry_run)
    if not dry_run:
        found = {x["label"]: x["found"] for x in result.get("edit_report", [])}
        for e in stored:  # an edit that could not be applied is flagged with the reason instead of silently lost
            if e["id"] in spec.get("edit_problems", {}):
                e["state"], e["note"] = spec["edit_problems"][e["id"]]
            elif e.get("state") == "applied" and e.get("surface") == "doc" and not found.get(e["before"], True):
                e["state"], e["note"] = "failed", "This line was not found in the CV Doc: the base CV has other words here, or its project is not on this CV."
        with db.session(prof) as c:
            c.execute("UPDATE applications SET cv_open_url=?, cv_pdf_url=?, cv_status='built', cv_error='', cv_edits=?, "
                      "updated_at=datetime('now') WHERE job_id=?", (result["open_url"], result["pdf_url"], json.dumps(stored, ensure_ascii=False), r["id"]))
            c.commit()
    return result
