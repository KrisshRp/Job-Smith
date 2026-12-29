"""Concrete CV edits for one job, from the keyword plan: propose them, keep their state (proposed / applied / reverted / failed),
and fold the applied ones into the spec the Doc builder uses. Deterministic: no AI. Every edit is a plain substitution or an
appended skill name, shown as before and after, checked by `keywords.check_edit`, and only ever uses a term the profile evidences.

Edits live in applications.cv_edits (JSON). The CV is rebuilt from the stored cv_spec plus the edits that are `applied`, so a revert
is just a rebuild without that edit. Several edits may change one line: each works on the line as the edits before it left it. A spec
edit (headline, summary, skills line) only applies while the text it was made from is still the CV's own text: after the application
text is regenerated an old edit goes `stale` instead of overwriting the new text. An edit that cannot be applied says why."""
import hashlib, json, re
from pathlib import Path

from . import db, keywords, pipeline, skills

STATES = ("proposed", "applied", "reverted", "failed", "stale")
TOOLS = {"CI/CD", "Nginx", "Linux", "Git", "Docker", "Kubernetes", "Terraform", "Ansible"}  # at home on a DevOps / tools line


def _eid(e):
    return hashlib.sha1(f"{e['type']}|{e['term']}|{e['where']}|{e['before'][:80]}|{e['after'][:80]}".encode()).hexdigest()[:10]


def _swap(line, old, new):
    """Replace `old` with `new` once, case-sensitive: where it stands alone in a list ("CSS" but not "Tailwind CSS"), else the first whole word."""
    for rx in (r"(?:(?<=[,;:/|(•])|(?<=[,;:/|(•] )|^)" + re.escape(old) + r"(?=\s*(?:[,;/|)]|\.?$))", r"(?<![A-Za-z0-9])" + re.escape(old) + r"(?!\.?[A-Za-z0-9])"):
        out, n = re.subn(rx, lambda m: new, line, count=1)
        if n:
            return out
    return line


def _category(vocab, lines, term, evidence=()):
    """(skills line for a new skill, sure?): the line named like the skill's group in the profile, else the line with the skill in its
    name, else the line whose skills are most related to it, else the line with most of the skills it was used with. Otherwise a
    tools-like line, which is only a guess for anything but the usual tools."""
    for g in [e.get("group") for e in evidence]:
        if g in lines:
            return g, True
    for cat in lines:
        if term in {c for c, _ in vocab.mentions(cat)}:
            return cat, True
    related = lambda c: (c in vocab.related.get(term, ()) or term in vocab.related.get(c, ()) or c in vocab.implies.get(term, []) or term in vocab.implies.get(c, []))
    used_with = {c for e in evidence if e["kind"] != "skill" for c, _ in vocab.mentions(e["text"])}
    for near in (related, lambda c: c in used_with):
        score = {cat: sum(1 for c, _ in vocab.mentions(text) if c != term and near(c)) for cat, text in lines.items()}
        if score and max(score.values()):
            return max(score, key=score.get), True
    tools = [c for c in lines if re.search(r"tool|devops|other", c, re.I)]
    return ((tools or list(lines))[-1] if lines else None), bool(tools) and term in TOOLS


def _append(line, term):
    body = line.rstrip()
    return (body[:-1] + f", {term}.") if body.endswith(".") else f"{body}, {term}"


def _change(e):
    """(old word, new word) of a reword, ("", skill) of an added skill. Edits stored before these fields existed: read from the lines."""
    if e.get("to") or e.get("use"):
        return e.get("from", ""), e.get("to") or e["use"]
    a, b = e["before"], e["after"]
    if e["type"] == "add":
        return "", b[len(a.rstrip().rstrip(".")):].strip(" ,").rstrip(".")
    i = j = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    while i and a[i - 1].isalnum():  # back to the start of the word
        i -= 1
    while j < min(len(a), len(b)) - i and a[-1 - j] == b[-1 - j]:
        j += 1
    while j and a[len(a) - j].isalnum():  # forward to the end of the word
        j -= 1
    return a[i:len(a) - j], b[i:len(b) - j]


def _apply_to_line(line, e):
    """The line with one edit applied, or None when the word it changes is not there any more."""
    old, new = _change(e)
    if e["type"] == "add":
        return line if re.search(r"(?<![A-Za-z0-9])" + re.escape(new) + r"(?![A-Za-z0-9])", line, re.I) else _append(line, new)
    out = _swap(line, old, new) if old else line
    return out if out != line else None


def load_cfg(prof):
    """cv_domains.json, or an empty setup when the profile has none yet."""
    f = Path(prof) / "cv_domains.json"
    return {"domains": {}, "template": {}, **(json.loads(f.read_text(encoding="utf-8")) if f.exists() else {})}


def job_spec(cfg, cv, edits=None):
    """What the CV Doc is built from: the domain's skill lines and projects, with the AI's headline, summary and project choice for this
    job on top, then the applied edits. `doc_edits` lists changed bullets, `edit_problems` the edits that could not be applied."""
    spec = dict(cfg["domains"][cv["domain"]], headline=cv["headline"], summary=cv["summary"])
    known = (cfg.get("template") or {}).get("projects")
    keep = [k for k in cv.get("keep_projects", []) if known is None or k in known]
    if keep:  # names the template does not know cannot be kept; fall back to the domain's own list
        spec["keep_projects"] = keep
    if edits:
        spec, spec["doc_edits"], spec["edit_problems"] = apply_to_spec(spec, spec.get("skills"), edits)
    return spec


def built(cfg, cv, edits=None):
    """job_spec, or the bare text when the CV's domain is not set up."""
    return job_spec(cfg, cv, edits) if cv.get("domain") in cfg["domains"] else dict(cv)


def load(prof, key):
    with db.session(prof) as c:
        r = c.execute("SELECT j.jd_text, a.cv_spec, a.cv_edits FROM jobs j LEFT JOIN applications a ON a.job_id=j.id WHERE j.key=?", (key,)).fetchone()
    if r is None:
        raise KeyError(key)
    return r


def propose(prof, key):
    """(edits, plan) or (None, None) when the application text does not exist yet. Always made from the CV text without edits, so an
    applied edit stays in the list and can be reverted. Stored states are merged in."""
    r = load(prof, key)
    if not r["cv_spec"]:
        return None, None
    cfg = load_cfg(prof)
    profile, vocab, spec = pipeline.load_profile(prof), skills.load_vocab(prof), built(cfg, json.loads(r["cv_spec"]))
    plan = keywords.plan(profile, r["jd_text"] or "", spec, cfg["domains"], vocab)
    skill_lines = dict(spec.get("skills") or {})
    template_projects = set((cfg.get("template") or {}).get("projects") or [])
    out, blocked = [], []
    for e in plan["edits"]:
        if e["type"] == "reword":
            after = _swap(e["line"], e["from"], e["to"])
            where = e["where"]
            surface = "spec" if where in ("Headline", "Summary") or where.startswith("Skills: ") else "doc"
            ed = dict(type="reword", term=e["term"], level=e["level"], where=where, before=e["line"], after=after, surface=surface, **{"from": e["from"], "to": e["to"]})
        else:  # add: append the skill name to the best skills line (only terms the profile evidences reach here)
            cat, sure = _category(vocab, skill_lines, e["term"], e["evidence"])
            if not cat:
                continue
            ed = dict(type="add", term=e["term"], level=e["level"], where=f"Skills: {cat}", before=skill_lines[cat], after=_append(skill_lines[cat], e["use"]), surface="spec",
                      use=e["use"], **({} if sure and e["sure"] else {"optional": True}))
            if e.get("keep_project") and e["keep_project"] in template_projects:
                out.append(dict(type="keep_project", term=e["term"], level=e["level"], where="Projects", before="Project left out of this CV: " + e["keep_project"],
                                after="Keep project " + e["keep_project"], surface="projects", project=e["keep_project"], optional=True))
        words = ed["where"].startswith(("Skills: ", "Headline"))  # a short list of words: one more word may double it, so no size limit
        problems = keywords.check_edit(ed["before"], ed["after"], vocab, {e["term"]}, max_change=1.0 if words else 0.5, max_len=float("inf") if words else 0.3)
        if problems or ed["after"] == ed["before"]:
            blocked.append(dict(ed, problems=problems or ["no change"]))
            continue
        out.append(ed)
    for ed in out:
        ed["id"] = _eid(ed)
        ed["state"] = "proposed"
    stored = {s["id"]: s for s in json.loads(r["cv_edits"] or "[]")}
    for ed in out:
        s = stored.pop(ed["id"], None)
        if s and s["state"] != "stale":  # stale although its text is current: lost when two edits met on one line, so offer it again
            ed["state"], ed["note"] = s["state"], s.get("note", "")
    text = {w: t for w, t in keywords.cv_lines(profile, spec, cfg["domains"]) if w in ("Headline", "Summary") or w.startswith("Skills: ")}
    old = [s for s in stored.values() if s["state"] == "applied" and (s["surface"] != "spec" or text.get(s["where"]) == s["before"])]
    on_cv = {s["term"] for s in old if s["type"] != "keep_project"}  # applied earlier with other wording: still on the CV, so list that one
    return old + [e for e in out if e["type"] == "keep_project" or e["term"] not in on_cv], dict(plan, blocked=len(blocked))


def save_states(prof, key, edits):
    """Store the edits that have left `proposed` (applied, reverted, failed)."""
    keep = [e for e in edits if e["state"] != "proposed"]
    with db.session(prof) as c:
        c.execute("UPDATE applications SET cv_edits=? WHERE job_id=(SELECT id FROM jobs WHERE key=?)", (json.dumps(keep, ensure_ascii=False), key))
        c.commit()


def set_applied(prof, key, ids):
    """Mark exactly these ids applied (others that were applied stay applied; reverted stay reverted). Returns the merged edit list."""
    edits, _ = propose(prof, key)
    if edits is None:
        raise ValueError("this job has no application text yet")
    ids = set(ids)
    for e in edits:
        if e["id"] in ids and e["state"] in ("proposed", "reverted", "failed", "stale"):
            e["state"], e["note"] = "applied", ""
    save_states(prof, key, edits)
    return edits


def auto_apply(prof, key):
    """Before the first build of a CV text: apply every suggestion that is ticked by default. An edit the person reverted stays reverted."""
    edits, _ = propose(prof, key)
    ids = [e["id"] for e in edits or [] if e["state"] == "proposed" and not e.get("optional")]
    if ids:
        set_applied(prof, key, ids)
    return len(ids)


def revert(prof, key, eid):
    edits, _ = propose(prof, key)
    if edits is None:
        raise ValueError("this job has no application text yet")
    hit = [e for e in edits if e["id"] == eid]
    if not hit:
        raise KeyError(eid)
    hit[0]["state"] = "reverted"
    save_states(prof, key, edits)
    return edits


def apply_to_spec(spec, domain_skills, edits):
    """The builder spec with the applied edits folded in, one after another. Returns (spec, doc_edits, problems).
    doc_edits = [(before, after)] for bullet lines that live only in the template Doc; problems = {edit id: (state, reason)}."""
    spec = dict(spec)
    own = {"Headline": spec.get("headline"), "Summary": spec.get("summary"), **{f"Skills: {k}": v for k, v in (spec.get("skills") or domain_skills or {}).items()}}
    now, doc, problems = dict(own), {}, {}
    for e in edits:
        if e.get("state") != "applied":
            continue
        w = e["where"]
        if e["surface"] == "projects":
            keep = list(spec.get("keep_projects") or [])
            if keep and e.get("project") and e["project"] not in keep:  # no list means every project is kept already
                spec["keep_projects"] = keep + [e["project"]]
            continue
        if e["surface"] != "doc" and own.get(w) != e["before"]:
            problems[e["id"]] = ("stale", "The text this suggestion was made from has changed.")
            continue
        lines, at = (doc, e["before"]) if e["surface"] == "doc" else (now, w)
        line = _apply_to_line(lines.get(at, e["before"]), e)
        if line is None:
            problems[e["id"]] = ("failed", f"“{_change(e)[0]}” is not on this line any more: another suggestion already changed it.")
        else:
            lines[at] = line
    spec["headline"], spec["summary"] = now.pop("Headline"), now.pop("Summary")
    if now:
        spec["skills"] = {k[8:]: v for k, v in now.items()}
    return spec, list(doc.items()), problems
