"""Swipe deck, decisions, learning from swipes, vocabulary proposals. No AI, no network.

Learning: like = 1, dislike = 0, on jobs that passed the gate (danger-zone swipes are interest, not fit, so they do
not train). Logistic regression with L2 shrinkage toward the base model (latest det-vN, else the prior). The final
weights blend base and swipe fit with alpha = min(1, swipes / 150), so the prior dominates early. FLOORS still apply.
A new swipe-vN model is stored after every 10 new swipes once there are at least 20 swipes with 3 of each kind."""
import json, re
from pathlib import Path

from . import db, fit, gen, pipeline, scorer, skills, store

MIN_SWIPES, EVERY, FULL, LAM, MIN_EACH = 20, 10, 150, 2.0, 3
EXPLORE_EVERY = 5   # every 5th deck card comes from below the score threshold, so the model also sees weak matches
DECK_MIN = 50


# ---------- decisions ----------
def swipe(prof, key, decision):
    """Record like / dislike. Returns the retrain result (or None)."""
    if decision not in ("like", "dislike"):
        raise ValueError("decision must be like or dislike")
    with db.session(prof) as conn:
        store.set_mark(conn, key, "apply" if decision == "like" else "skip")
        conn.commit()
    if decision == "like":
        gen.enqueue(prof, key)       # only gate-pass jobs; danger-zone likes are a watchlist
    else:
        gen.drop_queued(prof, key)
    return retrain(prof)


def unmark(prof, key):
    """Undo any decision on one job (Undo toast, Liked / Skipped tabs). A like also drops its queued generation."""
    with db.session(prof) as conn:
        store.set_mark(conn, key, "")
        conn.commit()
    gen.drop_queued(prof, key)


def undo(prof):
    """Undo the most recent active swipe. Returns its job key, or None."""
    with db.session(prof) as conn:
        r = conn.execute("SELECT d.job_id, j.key FROM decisions d JOIN jobs j ON j.id = d.job_id "
                         "WHERE d.undone_at IS NULL ORDER BY d.id DESC LIMIT 1").fetchone()
        if r is None:
            return None
        store.set_mark(conn, r["key"], "")
        conn.commit()
    gen.drop_queued(prof, r["key"])
    return r["key"]


MAX_BULK = 10


def swipe_many(prof, keys, decision="like"):
    """Like (or skip) several jobs at once, e.g. from the Home picks. Capped so one click cannot queue dozens of AI calls."""
    keys = list(dict.fromkeys(keys))[:MAX_BULK]
    retrained = None
    for k in keys:
        retrained = swipe(prof, k, decision) or retrained
    return dict(done=len(keys), retrained=retrained, capped=len(keys) < len(set(keys)))


# ---------- deck ----------
def deck(prof, kind="main", limit=30):
    """Unswiped live jobs, best first. Main deck: gate pass. Danger deck: gate stretch with decent skills and alignment."""
    with db.session(prof) as conn:
        jobs = store.all_jobs(conn)
        marks = store.get_marks(conn)
        watch = conn.execute("SELECT COUNT(*) FROM decisions d JOIN jobs j ON j.id=d.job_id WHERE d.undone_at IS NULL "
                             "AND d.decision='like' AND j.gate='stretch'").fetchone()[0]
    live = [r for r in jobs if r["key"] not in marks and r["score"] is not None and r["fresh"] != "maybe-dead"]
    main = [r for r in live if r["gate"] == "pass"]
    danger = [r for r in live if pipeline.is_danger(r)]

    def age(r):
        a = pipeline.age_of(r)
        return 99 if a is None else a
    order = lambda rs: sorted(rs, key=lambda r: (-r["score"], age(r)))
    if kind == "danger":
        pick = order(danger)[:limit]
    else:
        top, low = order([r for r in main if r["score"] >= DECK_MIN]), order([r for r in main if r["score"] < DECK_MIN])
        pick = []
        while (top or low) and len(pick) < limit:
            use_low = low and (len(pick) % EXPLORE_EVERY == EXPLORE_EVERY - 1 or not top)
            pick.append((low if use_low else top).pop(0))
    return dict(kind=kind, cards=[pipeline.card(r) for r in pick], remaining=len(danger if kind == "danger" else main),
                main_left=len(main), good_left=sum(1 for r in main if r["score"] >= 60), danger_left=len(danger), watchlist=watch, learn=learn_status(prof))


# ---------- learning ----------
def _rows(conn, ctx):
    """(X, y) for jobs with an active decision that passed the gate. X rows end with the constant 1."""
    X, y = [], []
    q = ("SELECT j.*, d.decision FROM jobs j JOIN decisions d ON d.id = "
         "(SELECT MAX(id) FROM decisions WHERE job_id = j.id AND undone_at IS NULL) WHERE j.gate = 'pass'")
    for r in conn.execute(q).fetchall():
        x, _ = scorer.features(pipeline._job_dict(r), r["jd_text"], ctx)
        X.append(scorer.vector(x) + [1.0])
        y.append(1.0 if r["decision"] == "like" else 0.0)
    return X, y


def logistic(X, y, base, lam=LAM, iters=400):
    """Gradient descent on log-loss + lam*|w-base|^2 (bias unpenalised). Pure Python; a few hundred rows is instant."""
    n, d = len(X), len(X[0])
    w = base[:]
    lr = 1.0 / (0.25 * n * d + 2 * lam)
    for _ in range(iters):
        g = [0.0] * d
        for r, t in zip(X, y):
            p = fit.sigmoid(sum(a * b for a, b in zip(r, w)))
            for j in range(d):
                g[j] += (p - t) * r[j]
        for j in range(d - 1):
            g[j] += 2 * lam * (w[j] - base[j])
        w = [a - lr * b for a, b in zip(w, g)]
    return w


def _base_model(conn):
    r = conn.execute("SELECT version, weights FROM model_versions WHERE version LIKE 'det-v%' ORDER BY id DESC LIMIT 1").fetchone()
    if r is None:
        return dict(scorer.PRIOR), scorer.PRIOR["version"]
    return json.loads(r["weights"]), r["version"]


def _last_swipe_model(conn):
    return conn.execute("SELECT version, trained_on, metrics FROM model_versions WHERE version LIKE 'swipe-v%' "
                        "ORDER BY id DESC LIMIT 1").fetchone()


def learn_status(prof):
    with db.session(prof) as conn:
        n = conn.execute("SELECT COUNT(*) FROM decisions d JOIN jobs j ON j.id=d.job_id "
                         "WHERE d.undone_at IS NULL AND j.gate='pass'").fetchone()[0]
        last = _last_swipe_model(conn)
        model = scorer.load_model(conn)
    trained = last["trained_on"] if last else 0
    m = json.loads(last["metrics"]) if last else {}
    nxt = max(0, EVERY - (n - trained)) if n >= MIN_SWIPES else MIN_SWIPES - n
    return dict(swipes=n, model=model["version"], trained_on=trained, next_in=nxt, alpha=round(min(1, n / FULL), 2),
                cv_accuracy=m.get("cv_accuracy"), like_rate=m.get("like_rate"))


def retrain(prof, force=False, log=lambda *_: None):
    """Fit a new swipe model when enough new swipes arrived. Returns {version, ...} or None."""
    with db.session(prof) as conn:
        ctx = pipeline._context(prof, conn)
        X, y = _rows(conn, ctx)
        n, likes = len(y), int(sum(y))
        last = _last_swipe_model(conn)
        trained = last["trained_on"] if last else 0
        if not force and (n < MIN_SWIPES or n - trained < EVERY):
            return None
        if likes < MIN_EACH or n - likes < MIN_EACH:
            return None
        base, base_v = _base_model(conn)
        bw = [base["w"][f] for f in scorer.FEATURES] + [base["b"]]
        ws = logistic(X, y, bw)
        alpha = min(1.0, n / FULL)
        w = [(1 - alpha) * a + alpha * b for a, b in zip(bw, ws)]
        w = [max(v, scorer.FLOORS.get(f, 0.0)) for f, v in zip(scorer.FEATURES, w[:-1])] + [w[-1]]
        hit = 0  # 5-fold accuracy of the swipe fit alone (p >= 0.5 = like); each job predicted by a model that never saw it
        for k in range(5):
            tr = [i for i in range(n) if i % 5 != k]
            te = [i for i in range(n) if i % 5 == k]
            wk = logistic([X[i] for i in tr], [y[i] for i in tr], bw, iters=150)
            hit += sum((fit.sigmoid(sum(a * b for a, b in zip(X[i], wk))) >= 0.5) == (y[i] == 1.0) for i in te)
        k_ver = conn.execute("SELECT COUNT(*) FROM model_versions WHERE version LIKE 'swipe-v%'").fetchone()[0] + 1
        version = f"swipe-v{k_ver}"
        metrics = dict(n=n, likes=likes, like_rate=round(likes / n, 2), alpha=round(alpha, 2), base=base_v,
                       cv_accuracy=round(hit / n, 2), weights={f: round(v, 2) for f, v in zip(scorer.FEATURES, w)})
        scorer.save_model(conn, version, {"b": w[-1], "w": dict(zip(scorer.FEATURES, w[:-1]))}, n, metrics)
        conn.commit()
    pipeline.score_all(prof, log=log)  # new version re-scores everything, locally, in seconds
    return dict(version=version, **metrics)


# ---------- vocabulary proposals ----------
CAMEL = re.compile(r"\b[A-Z][A-Za-z0-9]*[a-z0-9][A-Z][A-Za-z0-9]*\b")                  # PostgreSQL, LangChain
DOTTED = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:\.(?:js|ts|py|net|io|ai)\b|\+\+|#)")    # Node.js, C#
CAPS = re.compile(r"(?<![.\w])[A-Z]{3,6}\b")
CAPS_STOP = set("""USA INR LPA PVT LTD EEO HR CEO CTO CFO IT US UK UAE AND OR OF TO THE FOR WITH JD PF ESI CTC HRA MBA BE BTECH MTECH
 BCA MCA BSC MSC ASAP FAQ ETC NOT ALL ANY NEW YOU WE OUR YOUR ARE BUT WFH WFO IST PST EST AM PM KPI KPIS OKR SLA SLAS B2B B2C
 NA TBD FYI USD EUR MNC SME PMO ROI QA CRM SDLC UAT MVC XML JSON LTD INC LLP""".split())
CAMEL_STOP = {"LinkedIn", "YouTube", "FinTech", "HealthTech", "EdTech", "JavaScript", "TypeScript", "GitHub"}
MIN_DF = 4


def _terms(text, known):
    out = set()
    for rx in (CAMEL, DOTTED, CAPS):
        for m in rx.finditer(text or ""):
            t = m.group(0)
            if (rx is CAPS and t in CAPS_STOP) or t in CAMEL_STOP:
                continue
            if t.lower() not in known:
                out.add(t)
    return out


def propose(prof):
    """Terms that look like technologies, are not in the vocabulary, and appear in >= 4 postings. Accepted and
    rejected terms never come back as proposals."""
    known = set(skills.load_vocab(prof).term_map)
    df = {}
    with db.session(prof) as conn:
        for r in conn.execute("SELECT jd_text FROM jobs WHERE gate IN ('pass', 'stretch') AND jd_text != ''"):
            for t in _terms(r[0], known):
                df[t] = df.get(t, 0) + 1
        conn.execute("DELETE FROM vocab_candidates WHERE status = 'proposed'")  # re-derived from the current postings
        for t, n in df.items():
            if n >= MIN_DF:
                conn.execute("INSERT INTO vocab_candidates (term, jobs_seen) VALUES (?, ?) "
                             "ON CONFLICT(term) DO UPDATE SET jobs_seen=excluded.jobs_seen, updated_at=datetime('now')", (t, n))
        conn.commit()
        rows = conn.execute("SELECT term, jobs_seen FROM vocab_candidates WHERE status='proposed' "
                            "ORDER BY jobs_seen DESC, term").fetchall()
    return [dict(r) for r in rows]


def decide_term(prof, term, status):
    """accepted: add the term to profiles/<user>/vocab.json and re-score locally. rejected: never propose again."""
    if status not in ("accepted", "rejected"):
        raise ValueError("status must be accepted or rejected")
    with db.session(prof) as conn:
        if conn.execute("SELECT 1 FROM vocab_candidates WHERE term=?", (term,)).fetchone() is None:
            raise KeyError(term)
        conn.execute("UPDATE vocab_candidates SET status=?, updated_at=datetime('now') WHERE term=?", (status, term))
        conn.commit()
    if status == "accepted":
        f = Path(prof) / "vocab.json"
        extra = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        extra.setdefault(term, [])
        f.write_text(json.dumps(extra, indent=1, ensure_ascii=False), encoding="utf-8")
        pipeline.score_all(prof, redo=True)
