"""Skill vocabulary: find skills in posting text (split into must-have and nice-to-have) and in the profile.

Vocabulary = core/data/skills.json plus an optional profiles/<user>/vocab.json (same shape; extends or overrides).
Matching is case-insensitive, whole-word, longest term first (so 'javascript' is never read as 'java')."""
import json, re
from pathlib import Path

DATA = Path(__file__).parent / "data" / "skills.json"
NICE_RE = re.compile(r"preferred|nice[- ]to[- ]have|good[- ]to[- ]have|bonus|desirable|optional|added advantage|"
                     r"a plus|is plus|plus point|advantageous|secondary skills|would be an advantage|an advantage", re.I)
MUST_RE = re.compile(r"required|requirements?|must[- ]have|mandatory|minimum qualifications|essential|primary skills|"
                     r"key skills|core skills|you will bring|you'll bring|qualifications|what we need|skills and experience", re.I)
SEGMENT_RE = re.compile(r"[\n\r]+|\s[*•]\s|(?<=[.;])\s+(?=[A-Z])")


class Vocab:
    def __init__(self, raw):
        nomatch = set(raw.get("_nomatch_name", []))
        self.implies = {k: list(v) for k, v in raw.get("_implies", {}).items()}
        self.generic = set(raw.get("_generic", []))
        self.related = {}  # skill -> set of skills in its related groups (partial-credit substitutes)
        for grp in raw.get("_related", []):
            for a in grp:
                self.related.setdefault(a, set()).update(b for b in grp if b != a)
        self.canon = [k for k in raw if not k.startswith("_")]
        term_map = {}
        for name in self.canon:
            terms = [a.lower() for a in raw[name]]
            if name not in nomatch:
                terms.append(name.lower())
            for t in terms:
                term_map.setdefault(t, name)
        self.term_map = term_map
        alt = "|".join(re.escape(t) for t in sorted(term_map, key=len, reverse=True))
        self.rx = re.compile(r"(?<![A-Za-z0-9])(" + alt + r")(?![A-Za-z0-9])", re.I)

    def mentions(self, text):
        """Canonical skills in order of first mention, with the character offset of each."""
        seen, out = set(), []
        for m in self.rx.finditer(text or ""):
            c = self.term_map[m.group(1).lower()]
            if c not in seen:
                seen.add(c)
                out.append((c, m.start()))
        return out

    def split_must_nice(self, text):
        """(must, nice): ordered lists of canonical skills. A skill is nice-to-have only if every mention is under a
        'preferred / good to have / plus' cue; the default is must-have."""
        mode = "must"
        must, nice = [], []
        for seg in SEGMENT_RE.split(text or ""):
            if not seg.strip():
                continue
            short = len(seg) < 90
            inline_nice = bool(NICE_RE.search(seg))
            if short and inline_nice:
                mode = "nice"
            elif short and MUST_RE.search(seg):
                mode = "must"
            level = "nice" if (mode == "nice" or inline_nice) else "must"
            for c, _ in self.mentions(seg):
                (must if level == "must" else nice).append(c)
        must = list(dict.fromkeys(must))
        nice = [c for c in dict.fromkeys(nice) if c not in must]
        return must, nice

    def credit(self, skill, have):
        """1.0 if the person has the skill, 0.5 if they have a close substitute (Selenium for Playwright), else 0."""
        if skill in have:
            return 1.0
        return 0.5 if self.related.get(skill, set()) & have else 0.0

    def weight(self, skill):
        return 0.3 if skill in self.generic else 1.0

    def expand(self, skills):
        """Add implied skills (owning Express implies Node.js, and so on)."""
        out = set(skills)
        for _ in range(3):
            for s in list(out):
                out.update(self.implies.get(s, []))
        return out


def load_vocab(prof=None):
    raw = json.loads(DATA.read_text(encoding="utf-8"))
    if prof is not None and (Path(prof) / "vocab.json").exists():
        extra = json.loads((Path(prof) / "vocab.json").read_text(encoding="utf-8"))
        for k, v in extra.items():
            if k == "_implies":
                raw.setdefault("_implies", {}).update(v)
            elif k in ("_nomatch_name", "_generic", "_related"):
                raw.setdefault(k, []).extend(v)
            elif not k.startswith("_"):
                raw[k] = v
    return Vocab(raw)


def profile_text(profile):
    """All text that evidences what the person can do: skill names, summary, roles, project bullets."""
    parts = [profile.get("summary", ""), profile.get("title", ""), profile.get("extra_details", "")]
    parts += [s["name"] for s in profile.get("skills", [])]
    for r in profile.get("experience", []):
        parts += [r.get("title", "")] + r.get("bullets", [])
    for p in profile.get("projects", []):
        parts += [p.get("name", "")] + p.get("bullets", []) + list(p.get("tech_stack") or [])
    return "\n".join(x for x in parts if x)


def profile_skills(profile, vocab):
    """Canonical skills the profile evidences: listed skills, anything named in roles/projects, plus implications."""
    found = {c for c, _ in vocab.mentions(profile_text(profile))}
    return vocab.expand(found)
