"""The pipeline steps on top of the database: ingest, gate, export, import_scores, queue_md, build_data.

Each function takes the profile folder (Path) and returns a small result dict (also what the CLI prints).
No web code and no argparse here: the CLI (scripts/jobs.py) and the UI server both call these."""
import datetime as dt, json, re
from collections import Counter
from pathlib import Path

from . import db, fit, rules, scorer, skills, sources, store


def load_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def load_targets(prof):
    return load_json(Path(prof) / "targets.json")


def load_profile(prof):
    return load_json(Path(prof) / "profile.json")


# ---------- ingest (the fetch lane in core/fetch.py calls this) ----------
def ingest_records(conn, recs, t, log=print):
    new = merged = dropped = 0
    today = dt.date.today().isoformat()
    for r in recs:
        if not r["title"] or not sources.prefilter(r, t) or rules.freshness(r["date"], r["url"]) == "old":
            dropped += 1
            continue
        rec = dict(r, apply_url=r.get("direct") or ("" if r["source"] in sources.BOARDS else r["url"]))
        res = store.upsert_job(conn, rec, rules.make_key(r["title"], r["company"]), today)
        new += res == "new"
        merged += res == "merged"
    conn.commit()
    total = store.job_count(conn)
    log(f"ingest: new={new} merged_duplicates={merged} dropped_prefilter={dropped} total={total}")
    return dict(new=new, merged=merged, dropped=dropped, total=total)


def backfill_contacts(prof):
    """Jobs stored before contact extraction existed: pull a recruiter address out of the posting text. Returns how many were set."""
    n = 0
    with db.session(prof) as conn:
        for r in conn.execute("SELECT id, jd_text FROM jobs WHERE contact_email = '' AND jd_text != ''").fetchall():
            e = rules.find_email(r["jd_text"])
            if e:
                conn.execute("UPDATE jobs SET contact_email=? WHERE id=?", (e, r["id"]))
                n += 1
        conn.commit()
    return n


# ---------- gate ----------
def gate(prof, targets=None, redo=False, log=print):
    t = targets or load_targets(prof)
    years = rules.years_exp(load_profile(prof))
    counts = Counter()
    with db.session(prof) as conn:
        for r in conn.execute("SELECT * FROM jobs").fetchall():
            if r["gate"] and not redo:
                continue
            job = dict(title=r["title"], location=r["location"], job_type=r["job_type"], exp_raw=r["exp_raw"],
                       date_raw=r["date_raw"], url=r["url"])
            g, reason, fresh, posted = rules.decide_gate(job, r["jd_text"], t, years)
            store.set_gate(conn, r["id"], g, reason, fresh, posted)
            counts[g] += 1
        conn.commit()
    log(f"gate (profile years {years:.1f}, tolerance {t['years_tolerance']}): {dict(counts)}")
    return dict(counts)


# ---------- score export / import (the AI step happens outside, see commands/score.md) ----------
def export(prof, limit=30, gate_state="pass", include_old=False, log=print):
    batch = []
    with db.session(prof) as conn:
        ordered = sorted(store.all_jobs(conn),
                         key=lambda r: (r.get("date_posted", ""), bool(r.get("contact")), bool(r.get("apply_url"))), reverse=True)
        for r in ordered:
            if r["gate"] != gate_state or r["score"] is not None:
                continue
            if r["fresh"] == "maybe-dead" and not include_old:
                continue
            jd = store.get_jd(conn, r["key"])
            if not jd:
                continue
            batch.append(dict(key=r["key"], title=r["title"], company=r["company"], location=r["location"],
                              exp_raw=r["exp_raw"], jd=jd[:3500]))
            if len(batch) >= limit:
                break
    out = Path(prof) / "batch.json"
    out.write_text(json.dumps(batch, indent=1), encoding="utf-8")
    log(f"export: {len(batch)} jobs -> {out}")
    return dict(count=len(batch), path=str(out))


def import_scores(prof, scores=None, model_version="agent-v1", log=print):
    scores = scores if scores is not None else load_json(Path(prof) / "scores.json")
    n = 0
    with db.session(prof) as conn:
        for s in scores:
            sk, lv, al = (int(s[x]) for x in ("skills", "experience", "alignment"))
            ok = store.add_score(conn, s["key"], model_version, "agent", rules.overall(sk, lv, al), sk, lv, al,
                                 ", ".join(s.get("matched", [])), ", ".join(s.get("missing", [])), s.get("why", ""))
            if ok:
                n += 1
            else:
                log(f"  ! unknown key {s['key']}")
        conn.commit()
    log(f"import-scores: {n} updated")
    return dict(updated=n)


# ---------- views ----------
NO_SPLIT = {"ci/cd", "sql/nosql", "tcp/ip", "ui/ux", "a/b"}


def focus(jobs, top=15):
    """Missing skills across apply-now (60+) and scored danger-zone jobs, most requested first."""
    c = Counter()
    for r in jobs:
        if r["score"] is None or r["gate"] not in ("pass", "stretch"):
            continue
        if r["gate"] == "pass" and r["score"] < 60:
            continue
        for item in (r["missing"] or "").split(", "):
            for sk in ([item] if item.lower() in NO_SPLIT else item.split("/")):
                sk = re.sub(r"\(.*?\)|\.js$|\bdepth\b", "", sk.strip().lower()).strip()
                sk = {"vector databases": "vector dbs", "k8s": "kubernetes"}.get(sk, sk)
                if sk and not re.search(r"\d+\+? ?yrs|years?|onsite|location|jd text|not stated|unclear|thin", sk):
                    c[sk] += 1
    return c.most_common(top)


def is_danger(r):
    return r["gate"] == "stretch" and r["score"] is not None and (r["skills"] or 0) >= 50 and (r["alignment"] or 0) >= 50


def age_of(r):
    return rules.age_days(r["date_posted"], r["url"])


def card(r):
    """One job as the UI sees it (no posting text; that is fetched on demand)."""
    a = age_of(r)
    return dict(key=r["key"], title=r["title"], company=r["company"], location=r["location"], url=r["url"],
                sources=r["sources"], age=-1 if a is None else a, fresh=r["fresh"], apply_url=r["apply_url"],
                contact=r["contact"], gate=r["gate"], gate_reason=r["gate_reason"], score=r["score"],
                skills=r["skills"], level=r["experience"], alignment=r["alignment"],
                why=r["why"] or "", missing=r["missing"] or "", matched=r["matched"] or "", dead=bool(r.get("dead_at")))


def build_data(prof):
    """Everything the UI needs, as plain dicts."""
    prof = Path(prof)
    with db.session(prof) as conn:
        jobs = store.all_jobs(conn)
    live = lambda r: r["fresh"] != "maybe-dead"
    rows = [card(r) for r in jobs]
    scored = [r for r in jobs if r["score"] is not None]
    counts = dict(
        total=len(jobs),
        passed=sum(r["gate"] == "pass" for r in jobs), stretch=sum(r["gate"] == "stretch" for r in jobs),
        failed=sum(r["gate"] == "fail" for r in jobs), scored=len(scored),
        applyNow=sum(r["gate"] == "pass" and live(r) and r["score"] >= 60 for r in scored),
        maybeDead=sum(r["gate"] in ("pass", "stretch") and r["fresh"] == "maybe-dead" for r in jobs),
        pending=sum(r["gate"] in ("pass", "stretch") and r["score"] is None and live(r) for r in jobs),
        fresh3=sum(r["fresh"] == "new" for r in jobs))
    return dict(profile=prof.name, generated=dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                years=round(rules.years_exp(load_profile(prof)), 1), counts=counts, rows=rows,
                sources=Counter(x for r in jobs for x in r["sources"].split(";") if x).most_common(), focus=focus(jobs))


def queue_md(prof, show_all=False, log=print):
    """Plain-text queue (queue.md) for the harness use case."""
    with db.session(prof) as conn:
        jobs = store.all_jobs(conn)
    scored = sorted([r for r in jobs if r["score"] is not None], key=lambda r: -r["score"])
    n = lambda g: sum(r["gate"] == g for r in jobs)
    pending = [r for r in jobs if r["gate"] in ("pass", "stretch") and r["score"] is None]
    e = lambda x: (x or "").replace("|", "/")
    age = lambda r: "?" if age_of(r) is None else f"{age_of(r)}d"

    def rows(rs, danger=False):
        out = []
        for r in rs:
            apply = f"[direct]({r['apply_url']})" if r["apply_url"] else "board"
            if r["contact"]:
                apply += f" / email {e(r['contact'])}"
            out.append(f"| {r['score']} | [{e(r['title'])}]({r['url']}) | {e(r['company'])} | {e(r['location'])} | "
                       f"{age(r)} | {e(r['gate_reason']) if danger else apply} | {e(r['why'])} | {e(r['missing'])} | |")
        return out

    hdr = ["| Score | Role | Company | Location | Age | {} | Why | Missing | Mine |", "|---|---|---|---|---|---|---|---|---|"]
    live = lambda r: r["fresh"] != "maybe-dead"
    apply_now = [r for r in scored if r["gate"] == "pass" and live(r) and (show_all or r["score"] >= 60)]
    dead = [r for r in scored if r["gate"] == "pass" and not live(r) and r["score"] >= 60]
    danger = [r for r in scored if is_danger(r) and live(r)]
    L = [f"# Job queue - {dt.date.today().isoformat()}", "",
         f"Ingested {len(jobs)} | passed {n('pass')} | danger zone {n('stretch')} | gated out {n('fail')} | "
         f"scored {len(scored)} | awaiting score {len(pending)}", "",
         "## Apply now", "", hdr[0].format("Apply"), hdr[1], *rows(apply_now), "",
         "## May be dead (posted 8-30 days ago, fit is 60+)", "", hdr[0].format("Apply"), hdr[1], *rows(dead), "",
         "## Danger zone (fits skills, asks for more years than you have)", "", hdr[0].format("Gap"), hdr[1], *rows(danger, True), "",
         "## Skill focus (missing skills, most requested first)", "", "| Skill | Jobs |", "|---|---|",
         *[f"| {sk} | {c} |" for sk, c in focus(jobs)]]
    out = Path(prof) / "queue.md"
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    log(f"queue: wrote {out} (apply-now {len(apply_now)}, danger {len(danger)})")
    return dict(apply_now=len(apply_now), danger=len(danger), path=str(out))


# ---------- deterministic scoring (N2): no AI, no network ----------
def _context(prof, conn):
    jds = [r[0] for r in conn.execute("SELECT jd_text FROM jobs WHERE jd_text != ''")]
    return scorer.build_context(load_profile(prof), load_targets(prof), jds, skills.load_vocab(prof))


def _job_dict(r):
    return dict(title=r["title"], location=r["location"], job_type=r["job_type"], exp_raw=r["exp_raw"],
                contact=r["contact_email"], apply_url=r["apply_url"], fresh=r["fresh"])


def score_all(prof, redo=False, log=print):
    """Score every pass/stretch job with the current model. Skips jobs already scored by the same model version."""
    import time
    t0 = time.time()
    n = 0
    with db.session(prof) as conn:
        ctx = _context(prof, conn)
        model = scorer.load_model(conn)
        done = set() if redo else {r[0] for r in conn.execute(
            "SELECT DISTINCT job_id FROM scores WHERE model_version = ?", (model["version"],))}
        for r in conn.execute("SELECT * FROM jobs WHERE gate IN ('pass', 'stretch')").fetchall():
            if r["id"] in done:
                continue
            res = scorer.score_job(_job_dict(r), r["jd_text"], ctx, model)
            store.add_score(conn, r["key"], res["model_version"], "deterministic", res["score"], res["skills"], res["level"],
                            res["alignment"], ", ".join(res["matched"]), ", ".join(res["missing"]), res["why"])
            n += 1
        store.tidy(conn)
        conn.commit()
    secs = time.time() - t0
    log(f"score: {n} jobs with {model['version']} in {secs:.1f}s (no AI calls)")
    return dict(scored=n, model=model["version"], seconds=round(secs, 2))


def explain_job(prof, key):
    with db.session(prof) as conn:
        r = conn.execute("SELECT * FROM jobs WHERE key = ?", (key,)).fetchone()
        if r is None:
            raise KeyError(key)
        ctx = _context(prof, conn)
        model = scorer.load_model(conn)
        res = scorer.score_job(_job_dict(r), r["jd_text"], ctx, model)
        res["title"] = r["title"]
        res["contributions"] = {f: round(model["w"][f] * res["features"][f], 2) for f in scorer.FEATURES}
        return res


def backtest(prof, lams=(0.3, 1.0, 3.0, 10.0), folds=5, save=False, log=print):
    """Compare the deterministic scorer with the earlier AI scores (model_version 'ai-seed').

    Reports: hand-set prior, cross-validated fitted model (each job scored by a model that never saw it), in-sample fit.
    With save=True the fitted weights are stored as the next det-vN model."""
    with db.session(prof) as conn:
        ctx = _context(prof, conn)
        rows = conn.execute(
            "SELECT j.*, s.score AS ai, s.skills AS ai_sk, s.level AS ai_lv, s.alignment AS ai_al FROM jobs j "
            "JOIN scores s ON s.job_id = j.id WHERE s.model_version = 'ai-seed'").fetchall()
        if len(rows) < 20:
            raise ValueError(f"only {len(rows)} AI-seed scores; need at least 20 to backtest")
        X, ai, subs = [], [], []
        for r in rows:
            x, _ = scorer.features(_job_dict(r), r["jd_text"], ctx)
            X.append(scorer.vector(x) + [1.0])
            ai.append(r["ai"])
            subs.append(scorer.subscores(x) + (r["ai_sk"], r["ai_lv"], r["ai_al"]))
        prior_w = [scorer.PRIOR["w"][f] for f in scorer.FEATURES] + [scorer.PRIOR["b"]]
        mae = lambda pred: sum(abs(p - a) for p, a in zip(pred, ai)) / len(ai)
        to_score = lambda z: [100 * fit.sigmoid(v) for v in z]
        prior_pred = to_score(fit.predict(X, prior_w))
        y = [fit.logit(a / 100) for a in ai]
        best = None
        for lam in lams:
            oof = to_score(fit.kfold_predict(X, y, lam, folds, prior_w, post=scorer.constrain))
            sp = fit.spearman(oof, ai)
            if best is None or sp > best[0]:
                best = (sp, lam, oof)
        sp, lam, oof = best
        w = scorer.constrain(fit.ridge(X, y, lam, prior_w), X, y)
        insample = to_score(fit.predict(X, w))
        metrics = dict(n=len(ai), prior_spearman=round(fit.spearman(prior_pred, ai), 3), prior_top20=fit.top_overlap(prior_pred, ai),
                       prior_mae=round(mae(prior_pred), 1), cv_spearman=round(sp, 3), cv_top20=fit.top_overlap(oof, ai),
                       cv_mae=round(mae(oof), 1), lam=lam, insample_spearman=round(fit.spearman(insample, ai), 3),
                       skills_rho=round(fit.spearman([s[0] for s in subs], [s[3] for s in subs]), 3),
                       level_rho=round(fit.spearman([s[1] for s in subs], [s[4] for s in subs]), 3),
                       alignment_rho=round(fit.spearman([s[2] for s in subs], [s[5] for s in subs]), 3))
        model = {"b": w[-1], "w": dict(zip(scorer.FEATURES, w[:-1]))}
        if save:
            n = conn.execute("SELECT COUNT(*) FROM model_versions WHERE version LIKE 'det-v%'").fetchone()[0]
            metrics["version"] = f"det-v{n + 1}"
            scorer.save_model(conn, metrics["version"], model, len(ai), metrics)
            conn.commit()
        for k, v in metrics.items():
            log(f"  {k}: {v}")
        return dict(metrics=metrics, model=model)
