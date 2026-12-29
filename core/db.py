"""SQLite storage (stdlib sqlite3), one database per profile: profiles/<user>/jobs.db.

Schema changes go in MIGRATIONS (append only). PRAGMA user_version records how many have run, so a database
from an older version is upgraded automatically when opened. Later milestones add their own tables the same way.
"""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

MIGRATIONS = [
    # v1: core tables for jobs, scores, decisions, applications, domain CVs
    """
    CREATE TABLE jobs (
        id INTEGER PRIMARY KEY,
        key TEXT NOT NULL UNIQUE,            -- sha1(title+company)[:10]; same job on two boards = one row
        title TEXT NOT NULL, company TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '',
        url TEXT NOT NULL DEFAULT '', apply_url TEXT NOT NULL DEFAULT '', contact_email TEXT NOT NULL DEFAULT '',
        sources TEXT NOT NULL DEFAULT '',    -- ';'-joined platform names
        date_raw TEXT NOT NULL DEFAULT '',   -- posting date as the source reported it
        posted_at TEXT NOT NULL DEFAULT '',  -- best estimate of the original posting day (ISO)
        first_seen TEXT NOT NULL DEFAULT '', job_type TEXT NOT NULL DEFAULT '', exp_raw TEXT NOT NULL DEFAULT '',
        jd_text TEXT NOT NULL DEFAULT '',
        fresh TEXT NOT NULL DEFAULT '', gate TEXT NOT NULL DEFAULT '', gate_reason TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE scores (
        id INTEGER PRIMARY KEY,
        job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        model_version TEXT NOT NULL,         -- 'ai-seed' (migrated), 'agent-v1' (harness import), later 'det-vN'
        source TEXT NOT NULL DEFAULT '',
        score INTEGER NOT NULL, skills INTEGER, level INTEGER, alignment INTEGER,
        matched TEXT NOT NULL DEFAULT '', missing TEXT NOT NULL DEFAULT '', why TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX idx_scores_job ON scores(job_id, id);
    CREATE TABLE decisions (
        id INTEGER PRIMARY KEY,
        job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        decision TEXT NOT NULL CHECK (decision IN ('like', 'dislike')),
        at TEXT NOT NULL DEFAULT (datetime('now')),
        undone_at TEXT
    );
    CREATE INDEX idx_decisions_job ON decisions(job_id, id);
    CREATE TABLE applications (
        job_id INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        status TEXT NOT NULL DEFAULT 'queued', -- queued | generating | ready | failed | applied
        cv_open_url TEXT NOT NULL DEFAULT '', cv_pdf_url TEXT NOT NULL DEFAULT '',
        cover_letter TEXT NOT NULL DEFAULT '', email_subject TEXT NOT NULL DEFAULT '', email_body TEXT NOT NULL DEFAULT '',
        prompt_hashes TEXT NOT NULL DEFAULT '', provider TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT (datetime('now')), updated_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE domain_cvs (
        domain TEXT PRIMARY KEY, name TEXT NOT NULL, doc_id TEXT NOT NULL,
        open_url TEXT NOT NULL, pdf_url TEXT NOT NULL, built_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    """,
    # v2: versioned scoring weights (deterministic scorer, N2)
    """
    CREATE TABLE model_versions (
        id INTEGER PRIMARY KEY,
        version TEXT NOT NULL UNIQUE,        -- det-v1, det-v2 ...
        weights TEXT NOT NULL,               -- json {"b": .., "w": {feature: weight}}
        trained_on INTEGER NOT NULL DEFAULT 0,
        metrics TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    """,
    # v3: task queue + fetch run insights (N3)
    """
    CREATE TABLE tasks (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,                  -- fetch | generate (N5)
        status TEXT NOT NULL DEFAULT 'queued', -- queued | running | cancelling | done | failed | cancelled
        attempts INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, started_at TEXT NOT NULL DEFAULT '', finished_at TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE fetch_runs (
        id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        stage TEXT NOT NULL DEFAULT 'fetching', -- fetching | saving | scoring | done
        status TEXT NOT NULL DEFAULT 'running', -- running | done | cancelled | failed
        found INTEGER NOT NULL DEFAULT 0, new INTEGER NOT NULL DEFAULT 0, merged INTEGER NOT NULL DEFAULT 0,
        dropped INTEGER NOT NULL DEFAULT 0, errors INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
        started_at TEXT NOT NULL, finished_at TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE fetch_events (
        id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES fetch_runs(id) ON DELETE CASCADE,
        platform TEXT NOT NULL, query TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'queued', -- queued | running | done | error | cancelled
        found INTEGER NOT NULL DEFAULT 0, new INTEGER NOT NULL DEFAULT 0, merged INTEGER NOT NULL DEFAULT 0,
        dropped INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', ms INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_events_run ON fetch_events(run_id);
    """,
    # v4: skill-vocabulary proposals (N4)
    """
    CREATE TABLE vocab_candidates (
        term TEXT PRIMARY KEY,
        jobs_seen INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'proposed', -- proposed | accepted | rejected
        updated_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    """,
    # v5: generate lane (N5): tasks point at a job; applications keep the CV spec
    """
    ALTER TABLE tasks ADD COLUMN job_id INTEGER REFERENCES jobs(id) ON DELETE CASCADE;
    ALTER TABLE applications ADD COLUMN cv_spec TEXT NOT NULL DEFAULT '';
    CREATE INDEX idx_tasks_kind ON tasks(kind, status);
    """,
    # v6: per-job CV state (N6)
    """
    ALTER TABLE applications ADD COLUMN cv_status TEXT NOT NULL DEFAULT '';  -- '' | built | waiting | failed
    ALTER TABLE applications ADD COLUMN cv_error TEXT NOT NULL DEFAULT '';
    """,
    # v7: matched mail (N8). Only mail that matches a liked job is stored, with sender, subject and a short snippet.
    """
    CREATE TABLE emails (
        id TEXT PRIMARY KEY,                 -- Gmail message id
        thread_id TEXT NOT NULL DEFAULT '',
        job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        direction TEXT NOT NULL,             -- in | out
        sender TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '', snippet TEXT NOT NULL DEFAULT '',
        received_at TEXT NOT NULL DEFAULT '',
        label TEXT NOT NULL DEFAULT 'other', -- offer | rejected | interview | assessment | viewed | acknowledged | sent | other
        matched_by TEXT NOT NULL DEFAULT '', -- contact | company
        dismissed INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_emails_job ON emails(job_id, received_at);
    """,
    # v8: the moment a job was marked applied (drives the applied-per-day chart). Older applied rows get their last update time.
    """
    ALTER TABLE applications ADD COLUMN applied_at TEXT NOT NULL DEFAULT '';
    UPDATE applications SET applied_at = replace(updated_at, ' ', 'T') WHERE status = 'applied';
    """,
    # v9: keyword edits applied to a job's CV (before / after text and their state), see core/cvedits.py
    """
    ALTER TABLE applications ADD COLUMN cv_edits TEXT NOT NULL DEFAULT '[]';
    """,
    # v10: a job the person marked dead (posting gone / applications closed). Kept apart from jobs.fresh, which every re-gate recomputes.
    """
    ALTER TABLE jobs ADD COLUMN dead_at TEXT NOT NULL DEFAULT '';
    """,
]


def db_path(prof):
    return Path(prof) / "jobs.db"


def connect(prof):
    """Open (and upgrade) the profile database. Rows come back as sqlite3.Row (dict-like)."""
    p = Path(prof)
    if not p.is_dir():
        raise FileNotFoundError(f"profile folder not found: {p}")
    conn = sqlite3.connect(db_path(p), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")  # readers (UI) do not block the writer (worker, ingest)
    upgrade(conn)
    return conn


def upgrade(conn):
    v = conn.execute("PRAGMA user_version").fetchone()[0]
    for i in range(v, len(MIGRATIONS)):
        conn.executescript(f"BEGIN;{MIGRATIONS[i]}PRAGMA user_version = {i + 1};COMMIT;")
    return len(MIGRATIONS)


@contextmanager
def session(prof):
    """Open the profile database and always close it (Windows keeps late-closed files locked)."""
    conn = connect(prof)
    try:
        yield conn
    finally:
        conn.close()
