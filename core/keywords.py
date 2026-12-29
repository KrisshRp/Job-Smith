"""Keyword planner and checker for ATS matching. Deterministic: no AI, no new dependency.

What an ATS looks for is the posting's own wording ("Node.js", "REST API"). This compares the posting's skill terms with the text
of the CV that is built for a job and sorts every term into one of:
  exact   the CV already uses the posting's wording (a plural or a longer phrase around it counts: "REST APIs" for "REST API")
  reword  the CV says the same skill another way (CV "NodeJS", posting "Node.js"): safe to switch to the posting's wording
  add     the profile evidences the skill but this CV leaves it out: it is added to a skills line
  close   the profile has only a close substitute: reported, never added
  gap     the profile does not show it: reported, never added
Only `reword` and `add` ever become edits, and an edit may only use terms the profile evidences (that is what keeps a later
AI step from inventing skills). `check_edit` verifies a rewritten line against its original."""
import json, re

from . import pipeline, skills

NICE_W = 0.4  # a nice-to-have keyword counts this much of a must-have


# Spellings that name the same thing. The vocabulary groups some different things under one name (Apache with Nginx, CNN with Deep
# Learning), so the posting's wording is only ever written onto the CV when it is the same entity as words the CV or profile uses.
SYNONYMS = [{"agentic ai", "ai agents", "ai agent"}, {"rest api", "rest apis", "restful api", "restful apis", "rest api development"},
            {"ci/cd", "cicd", "ci cd", "ci/cd pipelines", "ci/cd pipeline"}, {"postgresql", "postgres", "pgsql", "postgre sql"},
            {"machine learning", "ml"}, {"large language models", "large language model", "llm", "llms"}, {"javascript", "js"},
            {"typescript", "ts"}, {"kubernetes", "k8s"}, {"amazon web services", "aws"}, {"system design", "systems design"},
            {"retrieval-augmented generation", "retrieval augmented generation", "rag"}, {"vector db", "vector database", "vector databases", "vector dbs"},
            {"natural language processing", "nlp"}, {"node.js", "nodejs", "node js", "node"}, {"react", "react.js", "reactjs"},
            {"mongodb", "mongo db", "mongo"}, {"openai api", "openai"}, {"generative ai", "genai", "gen ai", "gen-ai"}]
# Proper form of words a posting often types carelessly.
CASED = {w.lower(): w for w in ("AI", "API", "APIs", "AWS", "CI/CD", "CSS", "CSS3", "DB", "DBs", "ETL", "Express.js", "GCP", "GenAI", "HTML", "HTML5", "JS",
                                "JWT", "LLM", "LLMs", "ML", "NLP", "Node.js", "NoSQL", "RAG", "React.js", "REST", "RESTful", "SQL", "UI", "UX")}
CASED.update(expressjs="Express.js", nodejs="Node.js", reactjs="React.js", tailwindcss="Tailwind CSS")
# Words that may follow a skill's name without making it another skill (Tailwind CSS, RAG pipelines; not GitHub, not Docker Compose).
TAILS = {"", "s", "js", "css", "db", "api", "apis", "development", "integration", "framework", "pipeline", "pipelines", "system", "systems", "workflow",
         "workflows", "programming", "methodology", "methodologies"}
ACTIVITY = ("development", "integration", "pipeline", "pipelines", "system", "systems", "workflow", "workflows", "programming", "framework")


def _n(s):
    s = re.sub(r"[^a-z0-9]", "", str(s).lower())
    s = re.sub(r"js$", "", s)
    return re.sub(r"\d+$", "", s) or s


def same_entity(form, canon):
    """True when `form` is another way to write `canon` (same product): same letters after dropping punctuation, a trailing .js,
    a version number or a plural; one is the other plus a word that does not change the skill (TAILS); or a known synonym."""
    a, b = form.lower().strip(), canon.lower().strip()
    if a == b or any(a in g and b in g for g in SYNONYMS):
        return True
    na, nb = _n(a), _n(b)
    if na == nb or na.rstrip("s") == nb.rstrip("s"):
        return True
    short, long = sorted((na, nb), key=len)
    return long.startswith(short) and long[len(short):] in TAILS


def says(cv_form, want):
    """True when the CV's words already contain the posting's: "REST APIs" for "REST API", "LLM Integration" for "LLM", "HTML5" for
    "HTML", or the same letters typed another way ("LangGraph" for "Lang Graph"): the CV keeps the proper spelling."""
    if re.search(r"(?<![A-Za-z0-9])" + re.escape(want) + r"s?\d*(?![A-Za-z0-9])", cv_form, re.I):
        return True
    a, b = (re.sub(r"[^a-z0-9]", "", x.lower()) for x in (cv_form, want))
    return a.startswith(b) and a[len(b):] in TAILS


def _plural(s):
    return re.search(r"[a-z]{2}(?<![sj])s$", s.lower()) is not None and not re.search(r"(css|aws|ops)$", s.lower())


def tidy(form, canon, known, sentence=False):
    """The posting's wording in proper case: the vocabulary's or the profile's spelling when it is the same word ("ci/cd" -> "CI/CD"),
    else word by word. Inside a sentence plain words stay lower case."""
    if form.lower() == canon.lower():
        return canon
    for k in known:
        if k.lower() == form.lower() and k != k.lower():
            return k
    return re.sub(r"[A-Za-z0-9./+#]+", lambda m: CASED.get(m[0].lower()) or (m[0].capitalize() if m[0].islower() and not sentence else m[0]), form)


def surfaces(vocab, text):
    """{canonical skill: [surface spellings as written, in order]} for every skill the text mentions."""
    out = {}
    for m in vocab.rx.finditer(text or ""):
        c = vocab.term_map[m.group(1).lower()]
        forms = out.setdefault(c, [])
        if m.group(1).lower() not in [f.lower() for f in forms]:
            forms.append(m.group(1))
    return out


HEADINGS = "Skill line names"


def cv_lines(profile, spec, domains):
    """The text of the CV that is built for one job as (where, text) lines: headline, summary, skill lines, the kept projects and
    every role. It mirrors what the Doc builder prints: `spec` may be the builder's own spec (cvedits.job_spec) with edited skill
    lines and bullets. The names of the skill lines are printed too, so they count (HEADINGS). A project's tech stack is not printed on
    the CV, so it does not count."""
    lines = [("Headline", spec.get("headline", "")), ("Summary", spec.get("summary", ""))]
    dom = (domains or {}).get(spec.get("domain"), {})
    for cat, text in (spec.get("skills") or dom.get("skills") or {}).items():
        lines.append((f"Skills: {cat}", text))
    keep = spec.get("keep_projects") or dom.get("keep_projects") or []
    for p in profile.get("projects", []):
        if p.get("name") in keep:
            lines += [(f"Project: {p['name']}", b) for b in p.get("bullets", [])]
    for r in profile.get("experience", []):
        lines += [(f"Role: {r.get('title', '')}", b) for b in r.get("bullets", [])]
    lines.append((HEADINGS, "; ".join(w[8:] for w, _ in lines if w.startswith("Skills: "))))
    edited = {before: after for before, after in spec.get("doc_edits") or []}
    return [(w, edited.get(t, t)) for w, t in lines if t]


def _profile_lines(profile, vocab):
    """Every profile line that can evidence a skill, with the skills it mentions: listed skills, then project and role lines. `listed` =
    the person named it as a skill or tool; a word in a sentence may mean something else (shipping containers)."""
    rows = [(dict(kind="skill", where="Profile skills", text=s["name"], group=s.get("group") or "", listed=True), s["name"]) for s in profile.get("skills", [])]
    for p in profile.get("projects", []):
        rows += [(dict(kind="project", where=p["name"], text=b, listed=i == 0), "P:" + p["name"]) for i, b in enumerate([", ".join(p.get("tech_stack") or [])] + p.get("bullets", []))]
    for i, r in enumerate(profile.get("experience", [])):
        rows += [(dict(kind="role", where=r.get("title", ""), text=b), f"R:{i}") for b in r.get("bullets", [])]
    return [(hit, block, surfaces(vocab, hit["text"])) for hit, block in rows]


def _evidence(lines, term, use):
    """Where the profile shows `use` (the posting's word for `term`): lines that say the same thing, not just something grouped with
    it. One hit per skill, project or role, first three."""
    hits = {}
    for hit, block, forms in lines:
        if block not in hits and any(same_entity(f, use) or says(f, use) for f in forms.get(term, [])):
            hits[block] = hit
    return list(hits.values())[:3]


def _reword(term, want, cv_forms, where_form):
    """(CV word, posting's word, (where, line)) for a swap that keeps the meaning, or None. In a sentence the new word must also fit the
    grammar: no plural for a singular ("LLM integration" -> "LLMs integration") and no added activity ("building REST API development")."""
    last = lambda s: s.lower().split()[-1]
    fits = lambda f, w: (_plural(f) or not _plural(w)) and (last(w) not in ACTIVITY or last(w) == last(f))
    for w in want:
        for f in cv_forms:
            at = where_form[(term, f.lower())]
            if at[0] != HEADINGS and same_entity(f, w) and (at[0].startswith("Skills: ") or fits(f, w)):
                return f, w, at
    return None


def plan(profile, jd, spec, domains, vocab):
    """The keyword plan for one posting against one CV. Returns coverage numbers, one entry per posting term, and the edit list."""
    must, nice = vocab.split_must_nice(jd)
    jd_forms = surfaces(vocab, jd)
    lines = cv_lines(profile, spec, domains)
    cv_forms = {}
    where_form = {}  # (canon, form lower) -> (where, text) using it: a skills line when there is one, else the first
    for w, t in sorted(lines, key=lambda x: 0 if x[0].startswith("Skills: ") else 2 if x[0] == HEADINGS else 1):
        for c, forms in surfaces(vocab, t).items():
            for f in forms:
                cv_forms.setdefault(c, [])
                if f.lower() not in [x.lower() for x in cv_forms[c]]:
                    cv_forms[c].append(f)
                where_form.setdefault((c, f.lower()), (w, t))
    have = skills.profile_skills(profile, vocab)
    shown = surfaces(vocab, skills.profile_text(profile))  # the profile's own words for each skill
    proof = _profile_lines(profile, vocab)
    terms, edits = [], []
    for level, group in (("must", must), ("nice", nice)):
        for c in group:
            want = jd_forms.get(c, [c])
            cvf = cv_forms.get(c, [])
            w = vocab.weight(c) * (1.0 if level == "must" else NICE_W)
            use, ev = next(((f, e) for f in want for e in [_evidence(proof, c, f)] if e), ("", []))
            if any(says(f, x) for f in cvf for x in want):
                st, note = "exact", ""
            elif swap := _reword(c, want, cvf, where_form):
                st, to = "reword", tidy(swap[1], c, shown.get(c, []), sentence=not swap[2][0].startswith(("Skills: ", "Headline")))
                note = f"CV says “{swap[0]}”, the posting says “{to}”"
                edits.append(dict(type="reword", term=c, level=level, **{"from": swap[0], "to": to}, where=swap[2][0], line=swap[2][1]))
            elif ev:
                st = "add"
                on_cv = [e for e in ev if e["kind"] == "project" and not any(w_ == f"Project: {e['where']}" for w_, _ in lines)]
                note = "In your profile but not on this CV" + (f" (in project {on_cv[0]['where']}, which this CV leaves out)" if on_cv else "")
                use = next((f for f in shown.get(c, []) if says(f, use)), use)  # the profile's own fuller words: "Agentic AI" for "agentic"
                sure = any(e.get("listed") for e in ev) or any(same_entity(f, use) for f in cvf)
                edits.append(dict(type="add", term=c, level=level, use=tidy(use, c, shown.get(c, [])), evidence=ev, sure=sure, keep_project=on_cv[0]["where"] if on_cv else ""))
            elif c in have and c not in shown:
                st, note = "close", "Only implied by your other skills, not written anywhere in your profile: not added"
            elif c in have or cvf or vocab.credit(c, have):
                st, note = "close", f"Posting says “{want[0]}”; you have something close or related, not the same thing"
            else:
                st, note = "gap", "Not in your profile: not added"
            terms.append(dict(term=c, jd_form=want[0], level=level, status=st, weight=w, note=note))

    def pct(sel, ok):
        tot = sum(t["weight"] for t in terms if sel(t))
        return round(100 * sum(t["weight"] for t in terms if sel(t) and ok(t)) / tot) if tot else None
    now = lambda t: t["status"] == "exact"
    after = lambda t: t["status"] in ("exact", "reword", "add")
    count = lambda st, lv=None: sum(1 for t in terms if t["status"] == st and (lv is None or t["level"] == lv))
    cov = dict(must_total=len(must), nice_total=len(nice), must_now=count("exact", "must"), must_after=sum(count(s, "must") for s in ("exact", "reword", "add")),
               score_now=pct(lambda t: True, now), score_after=pct(lambda t: True, after),
               by_status={s: count(s) for s in ("exact", "reword", "add", "close", "gap")})
    return dict(coverage=cov, terms=terms, edits=edits, lines=len(lines))


def analyse(prof, key):
    """Plan for a liked job whose application text exists, scored on the CV as it is built: with its applied edits. Returns None when
    there is no CV spec yet."""
    from . import cvedits
    r = cvedits.load(prof, key)
    if not r["cv_spec"]:
        return None
    cfg = cvedits.load_cfg(prof)
    spec = cvedits.built(cfg, json.loads(r["cv_spec"]), json.loads(r["cv_edits"] or "[]"))
    return plan(pipeline.load_profile(prof), r["jd_text"] or "", spec, cfg["domains"], skills.load_vocab(prof))


# ---------- the checker for a rewritten line ----------
WORD = re.compile(r"[A-Za-z0-9+#.]+")
NUM = re.compile(r"\d+(?:\.\d+)?")


def check_edit(original, edited, vocab, allowed, max_change=0.4, max_len=0.3):
    """Problems with a rewritten CV line (empty list = fine). `allowed` = canonical skills this edit may introduce (planned terms the
    profile evidences). Rules: no new numbers, no skill the original lacked unless allowed, length within 30%, and at most
    `max_change` of the words changed (so the meaning and structure stay)."""
    p = []
    ow, ew = WORD.findall(original.lower()), WORD.findall(edited.lower())
    if not edited.strip():
        return ["the line is empty"]
    nums = lambda s: set(NUM.findall(vocab.rx.sub(" ", s)))  # a digit in a skill name (HTML5, n8n) is not a claim
    new_nums = nums(edited) - nums(original)
    if new_nums:
        p.append("new numbers: " + ", ".join(sorted(new_nums)))
    added = {c for c, _ in vocab.mentions(edited)} - {c for c, _ in vocab.mentions(original)}
    bad = sorted(added - set(allowed))
    if bad:
        p.append("skills not allowed here: " + ", ".join(bad))
    if not 1 - max_len <= len(edited) / max(1, len(original)) <= 1 + max_len:
        p.append(f"length changed by more than {round(max_len * 100)}%")
    keep = sum(1 for w in ew if w in set(ow)) / max(1, len(ew))
    if 1 - keep > max_change:
        p.append(f"{round((1 - keep) * 100)}% of the words changed (limit {round(max_change * 100)}%)")
    return p
