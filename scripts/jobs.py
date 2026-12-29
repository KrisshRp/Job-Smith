#!/usr/bin/env python
"""CLI for the job pipeline (use case 1: run from a terminal or from Codex / Claude Code / agy).

    python scripts/jobs.py <command> --profile <folder or name>   (use the project .venv)

Commands: migrate | fetch | gate | score | learn | vocab | generate | mail | backtest | explain | export | import-scores | queue | status
The AI scoring step between `export` and `import-scores` is described in commands/score.md.
All logic lives in core/; the UI server calls the same functions.
"""
import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).parent))
import gdocs  # noqa: E402
import gmail  # noqa: E402
from core import db, fetch, gen, learn, mail, migrate, pipeline, store  # noqa: E402
from core.config import cfg  # noqa: E402


def resolve(profile):
    p = Path(profile)
    return p if p.is_dir() else cfg.profiles_dir / profile


def status(prof):
    c = pipeline.build_data(prof)["counts"]
    print(", ".join(f"{k}={v}" for k, v in c.items()))


def fetch_now(prof):
    """Same run as the UI Fetch button (fetch, save, gate, score), in this process, with a line per query."""
    tid, created = fetch.enqueue(prof, "running")
    if not created:
        sys.exit("a fetch is already queued or running for this profile")
    fetch.run(prof, tid, log=print)
    s = fetch.status(prof)["run"]
    print(f"run {s['id']} {s['status']}: found={s['found']} new={s['new']} duplicates={s['merged']} dropped={s['dropped']} errors={s['errors']}")


def generate_now(prof, key):
    """Harness use: queue (optionally one job by --key) and run every queued generate task in this process."""
    if key:
        print("queued" if gen.enqueue(prof, key) else "not queued (not a gate-pass job, or already queued / ready)")
    while True:
        with db.session(prof) as c:
            row = c.execute("SELECT id FROM tasks WHERE kind='generate' AND status='queued' ORDER BY id LIMIT 1").fetchone()
        if not row:
            return
        print("task", row["id"], "ok" if gen.run_task(prof, row["id"], log=print, cv=gdocs.build_job_cv) else "FAILED")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["migrate", "fetch", "gate", "score", "learn", "vocab", "generate", "mail", "backtest", "explain", "export", "import-scores", "queue", "status"])
    ap.add_argument("--profile", default=cfg.default_profile, required=not cfg.default_profile)
    ap.add_argument("--limit", type=int, default=30, help="export: max jobs in the batch")
    ap.add_argument("--all", action="store_true", help="gate: redo every job; queue: include weak matches")
    ap.add_argument("--include-old", action="store_true", help="export: also score may-be-dead (8-30 day old) jobs")
    ap.add_argument("--gate", default="pass", choices=["pass", "stretch"], help="export: which gate state to score")
    ap.add_argument("--redo", action="store_true", help="score: re-score jobs already scored by the current model")
    ap.add_argument("--fit", action="store_true", help="backtest: store the fitted weights as the next det-vN model")
    ap.add_argument("--key", help="explain / generate: job key")
    a = ap.parse_args()
    prof = resolve(a.profile)
    {
        "migrate": lambda: migrate.migrate(prof),
        "fetch": lambda: fetch_now(prof),
        "gate": lambda: pipeline.gate(prof, redo=a.all),
        "score": lambda: pipeline.score_all(prof, a.redo),
        "learn": lambda: print(learn.retrain(prof, force=True, log=print) or "not enough swipes yet: " + str(learn.learn_status(prof))),
        "vocab": lambda: print("\n".join(f"{t['jobs_seen']:4d}  {t['term']}" for t in learn.propose(prof))),
        "generate": lambda: generate_now(prof, a.key),
        "mail": lambda: print(mail.sync(prof, gmail.make_fetch(prof), log=print)),
        "backtest": lambda: pipeline.backtest(prof, save=a.fit),
        "explain": lambda: print(json.dumps(pipeline.explain_job(prof, a.key), indent=1, default=str)),
        "export": lambda: pipeline.export(prof, a.limit, a.gate, a.include_old),
        "import-scores": lambda: pipeline.import_scores(prof),
        "queue": lambda: pipeline.queue_md(prof, a.all),
        "status": lambda: status(prof),
    }[a.cmd]()


if __name__ == "__main__":
    main()
