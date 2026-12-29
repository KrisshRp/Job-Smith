"""Deterministic job scorer: local features -> logistic score, plus explanations. No AI calls, no network.

score = 100 * sigmoid(b + sum(w_i * x_i)). The weights are the model: a hand-set PRIOR at the start, later a
fitted version stored in the profile database (table model_versions). Every score row records its model version.

Features (each 0..1 unless noted):
  must_cov   share of the posting's must-have skills the profile evidences (smoothed; unknown = 0.5)
  nice_cov   same for nice-to-have skills
  years_fit  required years vs the person's years (smooth penalty)
  title_fit  title vs the target role families
  seniority  -1..0.2  lead/staff/principal pull down, junior pulls down a little
  friction   -1..1    recruiter email, direct apply link up; on-site only, contract, immediate joiner down
  fresh      posting age bucket
  sim        TF-IDF cosine between posting and profile text (scaled)
"""
import json, math, re
from collections import Counter
from dataclasses import dataclass, field

from . import fit, rules, skills

FEATURES = ["must_cov", "nice_cov", "years_fit", "title_fit", "seniority", "friction", "fresh", "sim"]
PRIOR = {"version": "det-prior", "b": -3.5,
         "w": {"must_cov": 2.0, "nice_cov": 0.5, "years_fit": 1.5, "title_fit": 1.2, "seniority": 0.6,
               "friction": 0.5, "fresh": 0.4, "sim": 1.0}}
# The earlier AI scores carry almost no information about friction, freshness, seniority or nice-to-have skills, so an
# unconstrained fit pushes those weights to zero or below. Product intent says low-friction, fresh, level-appropriate
# jobs matter, so fitted weights may not drop below these floors.
FLOORS = {"friction": 0.4, "fresh": 0.3}
FRESH_X = {"new": 1.0, "recent": 0.8, "maybe-dead": 0.3, "unknown": 0.6, "old": 0.0, "": 0.6}
STOP = set("a an and are as at be by for from has have in is it of on or that the to we will with you your our their this these "
           "was were who which can all any more not but if about into over such than then them they us job role work team "
           "experience years year skills strong ability including etc".split())
TOKEN_RE = re.compile(r"[a-z][a-z0-9+#.]{1,}")
SENIOR_DOWN = re.compile(r"\b(principal|staff|architect|head of|director|vp|distinguished)\b", re.I)
LEAD = re.compile(r"\b(lead|sr\.? staff)\b", re.I)
JUNIOR = re.compile(r"\b(junior|jr\.?|fresher|trainee|entry[- ]level|graduate)\b", re.I)
ONSITE = re.compile(r"work from office|\bwfo\b|on[- ]?site|in[- ]person|in office", re.I)
CONTRACT = re.compile(r"\bcontract(or)?\b|walk[- ]?in|freelance|c2h", re.I)
IMMEDIATE = re.compile(r"immediate joiner|immediate joining|join immediately", re.I)


def clip(v, lo=0.0, hi=1.0):
    return max(lo, min(hi, v))


def tokens(text):
    return [t.strip(".") for t in TOKEN_RE.findall((text or "").lower()) if t.strip(".") not in STOP and len(t.strip(".")) > 1]


@dataclass
class Context:
    vocab: skills.Vocab
    profile_skills: set
    years: float
    targets: dict
    idf: dict = field(default_factory=dict)
    profile_vec: dict = field(default_factory=dict)
    profile_norm: float = 1.0


def _vec(toks, idf):
    tf = Counter(toks)
    return {t: (1 + math.log(c)) * idf.get(t, 1.0) for t, c in tf.items()}


def _norm(v):
    return math.sqrt(sum(x * x for x in v.values())) or 1.0


def build_context(profile, targets, jd_texts, vocab=None):
    """jd_texts: every posting text in the database (for IDF). Cheap: one pass."""
    vocab = vocab or skills.load_vocab()
    df = Counter()
    for t in jd_texts:
        df.update(set(tokens(t)))
    n = max(1, len(jd_texts))
    idf = {t: math.log((n + 1) / (c + 1)) + 1 for t, c in df.items()}
    pv = _vec(tokens(skills.profile_text(profile)), idf)
    return Context(vocab, skills.profile_skills(profile, vocab), rules.years_exp(profile), targets, idf, pv, _norm(pv))


# ---------- feature pieces ----------
def years_fit(lo, hi, years):
    if lo is None:
        return 0.7  # not stated: neutral
    d = lo - years
    if d <= 0:
        base = 1.0
    elif d <= 1:
        base = 0.8
    elif d <= 2:
        base = 0.5
    elif d <= 4:
        base = 0.15
    else:
        base = 0.0
    if hi is not None and hi < years - 3:
        base = min(base, 0.6)  # band well below your level
    return base


def seniority(title):
    if SENIOR_DOWN.search(title):
        return -1.0
    if LEAD.search(title):
        return -0.4
    if JUNIOR.search(title):
        return -0.3
    return 0.0


def title_fit(title, targets):
    t = title.lower()
    for phrases in (targets.get("families") or {}).values():
        if any(p.lower() in t for p in phrases):
            return 1.0
    if any(re.search(r"\b" + re.escape(w.lower()), t) for w in targets.get("title_include", [])):
        return 0.5
    return 0.1


def friction(job, jd):
    f = 0.0
    if job.get("contact"):
        f += 0.4
    if job.get("apply_url"):
        f += 0.25
    head = (jd or "")[:600] + " " + (job.get("job_type") or "")
    if ONSITE.search(jd or "") or ONSITE.search(job.get("location") or ""):
        f -= 0.4
    if CONTRACT.search(head) or CONTRACT.search(job.get("title") or ""):
        f -= 0.6
    if IMMEDIATE.search(jd or ""):
        f -= 0.2
    return clip(f, -1.0, 1.0)


def similarity(jd, ctx):
    if not jd:
        return 0.0
    v = _vec(tokens(jd), ctx.idf)
    dot = sum(x * ctx.profile_vec.get(t, 0.0) for t, x in v.items())
    cos = dot / (_norm(v) * ctx.profile_norm)
    return clip(cos * 3.0)  # raw cosines sit around 0.05-0.35


def features(job, jd, ctx):
    """job: dict with title, location, job_type, exp_raw, contact, apply_url, fresh. Returns (x, details)."""
    must, nice = ctx.vocab.split_must_nice(jd)
    have, voc = ctx.profile_skills, ctx.vocab
    mh = [s for s in must if s in have]
    nh = [s for s in nice if s in have]

    def cover(items):
        """Weighted coverage with partial credit for close substitutes; generic skills (Agile, Git...) count less."""
        num = sum(voc.weight(s) * voc.credit(s, have) for s in items)
        den = sum(voc.weight(s) for s in items)
        return (num + 0.5) / (den + 1)
    lo, hi = rules.parse_exp(job.get("exp_raw"), jd)
    x = {
        "must_cov": cover(must),
        "nice_cov": cover(nice),
        "years_fit": years_fit(lo, hi, ctx.years),
        "title_fit": title_fit(job["title"], ctx.targets),
        "seniority": seniority(job["title"]),
        "friction": friction(job, jd),
        "fresh": FRESH_X.get(job.get("fresh", ""), 0.6),
        "sim": similarity(jd, ctx),
    }
    det = dict(must=must, nice=nice, matched=[s for s in mh + nh if voc.weight(s) == 1.0] or mh + nh,
               missing=[s for s in must if s not in have and voc.weight(s) == 1.0], lo=lo, hi=hi, has_jd=bool(jd))
    return x, det


def constrain(w, X, y):
    """Apply FLOORS to a weight vector ordered like FEATURES + [bias], then re-fit the bias on (X, y) so the
    scores stay calibrated after the clamp. X rows end with the constant 1."""
    cw = [max(v, FLOORS.get(f, 0.0)) for f, v in zip(FEATURES, w[:-1])]
    bias = sum(t - sum(a * b for a, b in zip(r[:-1], cw)) for r, t in zip(X, y)) / len(X)
    return cw + [bias]


def vector(x):
    return [x[f] for f in FEATURES]


def apply_model(x, model):
    z = model["b"] + sum(model["w"][f] * x[f] for f in FEATURES)
    return 100.0 * fit.sigmoid(z)


def subscores(x):
    skills_sub = 100 * clip(0.65 * x["must_cov"] + 0.2 * x["nice_cov"] + 0.15 * x["sim"])
    level_sub = 100 * clip(0.7 * x["years_fit"] + 0.3 * clip(1 + x["seniority"] * 0.6, 0.2, 1.0))
    align_sub = 100 * clip(0.8 * x["title_fit"] + 0.2 * x["sim"])
    return round(skills_sub), round(level_sub), round(align_sub)


def explain(x, det, ctx, job):
    parts = []
    if not det["has_jd"]:
        parts.append("No posting text: skills not checked.")
    else:
        if det["matched"]:
            parts.append("Matched " + ", ".join(det["matched"][:4]) + ".")
        if det["missing"]:
            parts.append("Missing " + ", ".join(det["missing"][:3]) + ".")
    lo, hi = det["lo"], det["hi"]
    if lo is not None:
        band = f"{lo}-{hi}" if hi else f"{lo}+"
        parts.append(f"Asks {band} yrs, you have {ctx.years:.0f}.")
    if job.get("contact"):
        parts.append("Recruiter email given.")
    elif job.get("apply_url"):
        parts.append("Direct apply link.")
    if x["friction"] <= -0.3:
        parts.append("Friction: on-site, contract or immediate-joiner wording.")
    if job.get("fresh") == "maybe-dead":
        parts.append("Posted 8+ days ago.")
    return " ".join(parts)


def score_job(job, jd, ctx, model):
    x, det = features(job, jd, ctx)
    s, lv, al = subscores(x)
    return dict(score=round(apply_model(x, model)), skills=s, level=lv, alignment=al,
                matched=det["matched"][:6], missing=det["missing"][:5], why=explain(x, det, ctx, job),
                features=x, model_version=model["version"])


# ---------- model storage ----------
def load_model(conn):
    """Latest stored model (det-vN fitted to AI seeds, or swipe-vN learned from the user's swipes), else the prior."""
    r = conn.execute("SELECT version, weights FROM model_versions WHERE version LIKE 'det-v%' OR version LIKE 'swipe-v%' "
                     "ORDER BY id DESC LIMIT 1").fetchone()
    if r is None:
        return dict(PRIOR)
    m = json.loads(r["weights"])
    m["version"] = r["version"]
    return m


def save_model(conn, version, model, trained_on, metrics):
    conn.execute("INSERT INTO model_versions (version, weights, trained_on, metrics) VALUES (?,?,?,?)",
                 (version, json.dumps({"b": model["b"], "w": model["w"]}), trained_on, json.dumps(metrics)))
