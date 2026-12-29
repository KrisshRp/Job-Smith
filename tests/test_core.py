"""Tests for core/: config, rules, database, store, pipeline, migration. No network, no Google.
Run: .venv\\Scripts\\python -m unittest discover -s tests -v
"""
import csv, datetime as dt, json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import db, migrate, pipeline, rules, store  # noqa: E402
from core.config import Config, read_env_file  # noqa: E402

TODAY = dt.date(2026, 11, 20)
TARGETS = {"title_include": ["developer", "engineer"], "title_exclude": ["intern", "sales"],
           "locations": ["india", "pune"], "years_tolerance": 1, "min_band_floor": None}
PROFILE = {"start_date": "2020-10"}  # about 6.0 years on 2026-11-20


def make_profile(tmp):
    p = Path(tmp)
    (p / "profile.json").write_text(json.dumps(PROFILE), encoding="utf-8")
    (p / "targets.json").write_text(json.dumps(TARGETS), encoding="utf-8")
    return p


def rec(title, company="Acme Pvt Ltd", source="indeed", **kw):
    base = dict(title=title, company=company, location="Pune, India", url=f"https://x/{title}", source=source,
                date=dt.date.today().isoformat(), exp_raw="", direct="", contact="", jtype="", desc="Python Django REST. 3-5 years experience.")
    base.update(kw)
    return base


class ConfigTests(unittest.TestCase):
    def test_env_file_parse_and_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / ".env"
            f.write_text('# c\nAPP_NAME="My Jobs"\nPORT=9000\nAPP_AUTHOR=\nBAD LINE\n', encoding="utf-8")
            self.assertEqual(read_env_file(f)["APP_NAME"], "My Jobs")
            c = Config(f, environ={"PORT": "9100"})
            self.assertEqual(c.app_name, "My Jobs")
            self.assertEqual(c.port, 9100)  # real environment beats the file
            self.assertEqual(c.ai_providers, ["agy", "codex"])  # default
            self.assertNotIn("google_client_secret", json.dumps(c.public()))

    def test_missing_file_uses_defaults(self):
        c = Config(Path("does-not-exist.env"), environ={})
        self.assertEqual((c.host, c.port), ("127.0.0.1", 8765))


class RulesTests(unittest.TestCase):
    def test_key_ignores_company_suffix_and_case(self):
        self.assertEqual(rules.make_key("Python Developer", "Acme Pvt. Ltd."), rules.make_key("python developer", "ACME"))

    def test_naukri_date_and_best_date(self):
        url = "https://www.naukri.com/job-listings-x-pune-5-to-8-years-091126003135"
        self.assertEqual(rules.naukri_date(url), "2026-11-09")
        self.assertEqual(rules.best_date("2026-11-20", url), "2026-11-09")  # refresh date loses to the URL date
        self.assertEqual(rules.best_date("2026-11-18", "https://indeed/x"), "2026-11-18")

    def test_freshness_buckets(self):
        f = lambda days: rules.freshness((TODAY - dt.timedelta(days=days)).isoformat(), "", TODAY)
        self.assertEqual([f(0), f(3), f(4), f(7), f(8), f(30), f(31)],
                         ["new", "new", "recent", "recent", "maybe-dead", "maybe-dead", "old"])
        self.assertEqual(rules.freshness("", "", TODAY), "unknown")

    def test_parse_exp(self):
        self.assertEqual(rules.parse_exp("5-10 Yrs", ""), (5, 10))
        self.assertEqual(rules.parse_exp("", "We need 4+ years of experience in Python"), (4, None))
        self.assertEqual(rules.parse_exp("", "Over 30 years in business. Experience required: 3-5 years"), (3, 5))
        self.assertEqual(rules.parse_exp("", "nothing here"), (None, None))
        self.assertEqual(rules.parse_exp("", "50+ years of experience"), (None, None))  # absurd values ignored

    def test_overall_weights(self):
        self.assertEqual(rules.overall(100, 100, 100), 100)
        self.assertEqual(rules.overall(80, 60, 70), round(0.35 * 80 + 0.35 * 60 + 0.30 * 70))
        self.assertEqual([rules.verdict(s) for s in (80, 75, 74, 60, 59)], ["strong", "strong", "apply", "apply", "skip"])

    def test_gate_states(self):
        y = rules.years_exp(PROFILE, TODAY)
        job = dict(title="Python Developer", location="Pune, India", job_type="", exp_raw="3-5 Yrs",
                   date_raw=TODAY.isoformat(), url="https://x")
        g = lambda **kw: rules.decide_gate({**job, **kw}, "jd", TARGETS, y, TODAY)[:2]
        self.assertEqual(g()[0], "pass")
        self.assertEqual(g(exp_raw="9-12 Yrs")[0], "stretch")           # danger zone
        self.assertEqual(g(title="Sales Engineer")[0], "fail")
        self.assertEqual(g(title="Chef")[1], "title off-target")
        self.assertEqual(g(location="Paris, France")[0], "fail")
        self.assertEqual(g(date_raw=(TODAY - dt.timedelta(days=40)).isoformat())[1], "older than 30 days")


class DbTests(unittest.TestCase):
    def test_schema_created_and_upgrade_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            with db.session(tmp) as conn:
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertTrue({"jobs", "scores", "decisions", "applications", "domain_cvs", "meta"} <= tables)
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], len(db.MIGRATIONS))
                db.upgrade(conn)  # no-op the second time
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], len(db.MIGRATIONS))

    def test_missing_profile_folder_is_an_error(self):
        with self.assertRaises(FileNotFoundError):
            db.connect("no/such/folder")


class StoreAndPipelineTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.prof = make_profile(self._tmp.name)
        self.conn = db.connect(self.prof)

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()

    def ingest(self, recs):
        return pipeline.ingest_records(self.conn, recs, TARGETS, log=lambda *_: None)

    def test_ingest_dedupes_across_boards_and_merges(self):
        r = self.ingest([rec("Python Developer", source="indeed"),
                         rec("Python Developer", company="ACME", source="naukri", exp_raw="3-5 Yrs", contact="hr@acme.test",
                             desc="A much longer description of the same job " * 5),
                         rec("Chef"),                                   # off-target title: dropped
                         rec("Backend Engineer", location="Berlin")])   # wrong place: dropped
        self.assertEqual((r["new"], r["merged"], r["dropped"], r["total"]), (1, 1, 2, 1))
        job = store.get_job(self.conn, rules.make_key("Python Developer", "Acme"))
        self.assertEqual(job["sources"], "indeed;naukri")
        self.assertEqual((job["exp_raw"], job["contact"]), ("3-5 Yrs", "hr@acme.test"))
        self.assertIn("much longer", store.get_jd(self.conn, job["key"]))   # fullest description kept

    def test_too_old_is_dropped_at_ingest(self):
        old = (dt.date.today() - dt.timedelta(days=45)).isoformat()
        self.assertEqual(self.ingest([rec("Python Developer", date=old)])["total"], 0)

    def test_gate_then_scores_and_views(self):
        self.ingest([rec("Python Developer"), rec("Staff Engineer", company="Big", exp_raw="12-15 Yrs", url="https://x/big")])
        counts = pipeline.gate(self.prof, TARGETS, log=lambda *_: None)
        self.assertEqual(counts, {"pass": 1, "stretch": 1})
        key = rules.make_key("Python Developer", "Acme")
        pipeline.import_scores(self.prof, [dict(key=key, skills=80, experience=70, alignment=60, matched=["Python"],
                                                missing=["React"], why="ok"), dict(key="nope", skills=1, experience=1, alignment=1)],
                               log=lambda *_: None)
        pipeline.import_scores(self.prof, [dict(key=key, skills=90, experience=90, alignment=90)], model_version="agent-v2",
                               log=lambda *_: None)  # newer score wins, old one kept as history
        j = store.get_job(self.conn, key)
        self.assertEqual((j["score"], j["model_version"]), (90, "agent-v2"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0], 2)
        data = pipeline.build_data(self.prof)
        self.assertEqual((data["counts"]["total"], data["counts"]["scored"], data["counts"]["applyNow"],
                          data["counts"]["stretch"], data["counts"]["pending"]), (2, 1, 1, 1, 1))

    def test_export_skips_scored_and_respects_gate_state(self):
        self.ingest([rec("Python Developer"), rec("Backend Engineer", company="Beta")])
        pipeline.gate(self.prof, TARGETS, log=lambda *_: None)
        key = rules.make_key("Python Developer", "Acme")
        pipeline.import_scores(self.prof, [dict(key=key, skills=50, experience=50, alignment=50)], log=lambda *_: None)
        out = pipeline.export(self.prof, limit=10, log=lambda *_: None)
        batch = json.loads(Path(out["path"]).read_text(encoding="utf-8"))
        self.assertEqual([b["title"] for b in batch], ["Backend Engineer"])

    def test_marks_map_to_decisions_and_undo(self):
        self.ingest([rec("Python Developer")])
        key = rules.make_key("Python Developer", "Acme")
        store.set_mark(self.conn, key, "apply")
        self.assertEqual(store.get_marks(self.conn), {key: "apply"})
        store.set_mark(self.conn, key, "skip")
        self.assertEqual(store.get_marks(self.conn), {key: "skip"})
        store.set_mark(self.conn, key, "applied")
        self.assertEqual(store.get_marks(self.conn), {key: "applied"})
        store.set_mark(self.conn, key, "")   # undo everything
        self.assertEqual(store.get_marks(self.conn), {})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM decisions WHERE undone_at IS NULL").fetchone()[0], 0)
        with self.assertRaises(KeyError):
            store.set_mark(self.conn, "missing", "apply")

    def test_regate_is_stable(self):
        self.ingest([rec("Python Developer")])
        a = pipeline.gate(self.prof, TARGETS, log=lambda *_: None)
        b = pipeline.gate(self.prof, TARGETS, redo=True, log=lambda *_: None)
        self.assertEqual(a, b)


class MigrationTests(unittest.TestCase):
    def test_csv_to_sqlite_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = make_profile(tmp)
            cols = ["key", "title", "company", "location", "url", "sources", "date_posted", "exp_raw", "apply_url", "contact",
                    "job_type", "first_seen", "fresh", "gate", "gate_reason", "status", "score", "skills", "experience",
                    "alignment", "matched", "missing", "why"]
            rows = [dict(key="k1", title="Python Developer", company="Acme", location="Pune, India", url="https://x/1",
                         sources="indeed;naukri", date_posted="2026-11-19", fresh="new", gate="pass", score="80",
                         skills="70", experience="80", alignment="90", matched="Python", missing="React", why="good"),
                    dict(key="k2", title="Backend Engineer", company="Beta", location="India", url="https://x/2",
                         sources="lever", date_posted="2026-11-01", fresh="maybe-dead", gate="stretch", gate_reason="needs 9+ yrs")]
            with (p / "jobs.csv").open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(rows)
            (p / "jd").mkdir()
            (p / "jd" / "k1.md").write_text("Python Django REST", encoding="utf-8")
            (p / "marks.json").write_text(json.dumps({"k1": "apply", "ghost": "skip"}), encoding="utf-8")
            (p / "cvs.json").write_text(json.dumps({"backend": dict(name="CV - Backend", doc_id="d1", open_url="o", pdf_url="p")}),
                                        encoding="utf-8")
            res = migrate.migrate(p, log=lambda *_: None)
            self.assertEqual((res["csv_rows"], res["added"], res["db_jobs"], res["db_scores"], res["db_jd"], res["marks"],
                              res["domain_cvs"]), (2, 2, 2, 1, 1, 1, 1))
            again = migrate.migrate(p, log=lambda *_: None)   # idempotent
            self.assertEqual((again["added"], again["skipped"], again["db_jobs"], again["db_scores"]), (0, 2, 2, 1))
            with db.session(p) as conn:
                j = store.get_job(conn, "k1")
                self.assertEqual((j["score"], j["model_version"], j["experience"], j["sources"]), (80, "ai-seed", 80, "indeed;naukri"))
                self.assertEqual(store.get_marks(conn), {"k1": "apply"})
                self.assertEqual(store.get_domain_cvs(conn)["backend"]["doc_id"], "d1")
                self.assertEqual(store.get_jd(conn, "k1"), "Python Django REST")



class YearsTests(unittest.TestCase):
    def test_years_exp_tolerates_missing_or_placeholder_start_date(self):
        from core import rules
        for p in ({}, {"start_date": "YYYY-MM"}, {"start_date": ""}):
            self.assertEqual(rules.years_exp(p), 0.0)
        self.assertGreater(rules.years_exp({"start_date": "2020-01"}), 5)

if __name__ == "__main__":
    unittest.main()
