"""Read, validate and save profiles/<user>/profile.json (the person's facts: the only source the AI may use).

Unknown top-level keys and unknown keys inside list items are kept, so a hand-edited file never loses data. Every save
first copies the old file to profile.json.bak."""
import json, os, re
from pathlib import Path

STR = ("name", "title", "location", "summary", "start_date", "extra_details", "template_doc_note")
SOURCES = ("cv", "portfolio", "manual", "")


def _s(v):
    return str(v if v is not None else "").strip()


def _lines(v):
    items = v if isinstance(v, list) else str(v or "").splitlines()
    return [x for x in (_s(i) for i in items) if x]


def _items(v, what):
    if v is None:
        return []
    if not isinstance(v, list) or any(not isinstance(i, dict) for i in v):
        raise ValueError(f"{what} must be a list of objects")
    return v


def clean(data, existing=None):
    """Validated copy of `data` merged over `existing` (so keys the editor does not know about survive)."""
    if not isinstance(data, dict):
        raise ValueError("profile must be an object")
    out = dict(existing or {})
    for k, v in data.items():
        out[k] = v
    for k in STR:
        if k in out:
            out[k] = _s(out[k])
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", out.get("start_date", "")):
        raise ValueError("start_date must look like 2021-06 (year-month of your first professional job)")
    c = out.get("contact") or {}
    if not isinstance(c, dict):
        raise ValueError("contact must be an object")
    out["contact"] = {**c, "email": _s(c.get("email")), "phone": _s(c.get("phone"))}
    out["links"] = [{**l, "platform": _s(l.get("platform")), "url": _s(l.get("url"))}
                    for l in _items(out.get("links"), "links") if _s(l.get("url"))]
    for l in out["links"]:
        if not re.match(r"https?://", l["url"], re.I):
            raise ValueError(f"link '{l['url']}' must start with http:// or https://")
    skills, seen = [], set()
    items = _items(out.get("skills"), "skills")
    old_scale = any(str(x.get("level", "")).strip().isdigit() and int(x["level"]) > 5 for x in items)  # any level above 5: file is on the old 0-10 scale
    for s in items:
        name = _s(s.get("name"))
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        lv = s.get("level")
        lv = None if lv in (None, "") else int(lv)
        if lv is not None and old_scale:
            lv = max(1, (lv + 1) // 2)  # the old 0-10 scale becomes 1-5
        if lv is not None and not 1 <= lv <= 5:
            raise ValueError(f"skill '{name}': level must be 1-5 or empty")
        skills.append({**s, "name": name, "group": _s(s.get("group")), "level": lv})
    out["skills"] = skills
    out["experience"] = [{**r, "org": _s(r.get("org")), "title": _s(r.get("title")), "period": _s(r.get("period")),
                          "tags": _lines(r.get("tags")), "bullets": _lines(r.get("bullets"))}
                         for r in _items(out.get("experience"), "experience") if _s(r.get("org")) or _s(r.get("title"))]
    projects = []
    for p in _items(out.get("projects"), "projects"):
        if not _s(p.get("name")):
            continue
        story = {k: _s(v) for k, v in (p.get("story") or {}).items() if _s(v)}  # the person's own account, used in cover letters
        projects.append({**{k: v for k, v in p.items() if k != "story"}, "name": _s(p["name"]), "tech_stack": _lines(p.get("tech_stack")),
                         "bullets": _lines(p.get("bullets")), **({"story": story} if story else {})})
    if len({p["name"].lower() for p in projects}) != len(projects):
        raise ValueError("two projects have the same name")
    out["projects"] = projects
    out["education"] = [{**e, "degree": _s(e.get("degree")), "school": _s(e.get("school")), "years": _s(e.get("years"))}
                        for e in _items(out.get("education"), "education") if _s(e.get("degree")) or _s(e.get("school"))]
    out["domains"] = _lines(out.get("domains"))
    out["roles_held"] = _lines(out.get("roles_held"))
    return out


def load(prof):
    return json.loads((Path(prof) / "profile.json").read_text(encoding="utf-8"))


def save(prof, data):
    """Validate and write. Returns the cleaned profile."""
    prof = Path(prof)
    f = prof / "profile.json"
    old = load(prof) if f.exists() else {}
    new = clean(data, old)
    if f.exists():
        (prof / "profile.json.bak").write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
    tmp = prof / "profile.json.tmp"
    tmp.write_text(json.dumps(new, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, f)
    return new
