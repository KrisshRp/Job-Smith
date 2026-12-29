"""Search setup: targets validation and saving, boards catalog, query plan, remote boards."""
import json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).parent))
from core import db, pipeline, rules, sources, targets  # noqa: E402
from test_core import TARGETS, make_profile, rec  # noqa: E402

T = dict(TARGETS, titles=["Python Developer", "Node Developer"], sites=["indeed", "remotive", "remoteok"],
         ats_watchlist={"greenhouse": ["acme"], "lever": ["beta"], "ashby": []}, families={"x": ["y"]})


class TargetsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.prof = make_profile(self._tmp.name)
        (self.prof / "targets.json").write_text(json.dumps(T), encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_save_validates_backs_up_and_keeps_unknown_keys(self):
        new = targets.save(self.prof, dict(T, titles="Go Developer\n go developer \nRust Developer", years_tolerance="2"))
        self.assertEqual(new["titles"], ["Go Developer", "Rust Developer"])
        self.assertEqual((new["years_tolerance"], new["families"]), (2, {"x": ["y"]}))
        self.assertTrue((self.prof / "targets.json.bak").exists())
        self.assertEqual(json.loads((self.prof / "targets.json").read_text())["titles"], ["Go Developer", "Rust Developer"])

    def test_rejects_bad_input(self):
        for bad in (dict(T, titles=[]), dict(T, sites=["nope"]), dict(T, results_per_query=500), dict(T, hours_old=1),
                    dict(T, ats_watchlist={"greenhouse": ["bad slug!"]}), dict(T, ats_off=["x"])):
            with self.assertRaises(ValueError):
                targets.clean(bad)
        self.assertEqual(json.loads((self.prof / "targets.json").read_text())["titles"], T["titles"])  # untouched

    def test_plan_counts_requests_per_board(self):
        p = {r["id"]: r["queries"] for r in targets.plan(self.prof)["boards"]}
        self.assertEqual(p, {"indeed": 2, "remotive": 2, "remoteok": 1, "greenhouse": 1, "lever": 1})
        off = targets.plan(self.prof, targets.clean(dict(T, sites=[], ats_off=["lever"])))
        self.assertEqual({r["id"] for r in off["boards"]}, {"greenhouse"})
        self.assertGreater(targets.plan(self.prof)["secs"], 0)

    def test_indeed_searches_wider_than_the_other_boards(self):
        t = targets.clean(dict(T, sites=["indeed", "naukri"], ats_watchlist={}, results_per_query=12, hours_old=720,
                               indeed={"results_per_query": 50, "hours_old": 168, "extra_titles": ["AI Engineer", "python developer"]}))
        calls, orig = [], sources.jobspy_query
        sources.jobspy_query = lambda site, title, bt: calls.append((site, title, bt["results_per_query"], bt["hours_old"])) or []
        try:
            for _p, _q, fn in sources.units(t):
                fn()
        finally:
            sources.jobspy_query = orig
        self.assertEqual(calls, [("indeed", "Python Developer", 50, 168), ("indeed", "Node Developer", 50, 168), ("indeed", "AI Engineer", 50, 168),
                                 ("naukri", "Python Developer", 12, 720), ("naukri", "Node Developer", 12, 720)])
        self.assertEqual({r["id"]: r["queries"] for r in targets.plan(self.prof, t)["boards"]}, {"indeed": 3, "naukri": 2})

    def test_indeed_settings_are_optional_and_validated(self):
        self.assertNotIn("indeed", targets.clean(T))
        t = targets.clean(dict(T, results_per_query=12, hours_old=720, indeed={"hours_old": 168}))
        self.assertEqual(t["indeed"], {"results_per_query": 12, "hours_old": 168, "extra_titles": []})
        for bad in ([], {"results_per_query": 500}, {"hours_old": 1}):
            with self.assertRaises(ValueError):
                targets.clean(dict(T, indeed=bad))

    def test_boards_catalog_reflects_switches(self):
        b = {x["id"]: x for x in targets.boards(self.prof)["boards"]}
        self.assertTrue(b["indeed"]["on"] and not b["naukri"]["on"] and b["greenhouse"]["on"])
        self.assertEqual(b["greenhouse"]["companies"], 1)

    def test_remote_roles_pass_the_location_filter_and_gate(self):
        rec = dict(title="Python Developer", location=sources.REMOTE_TAG)
        self.assertTrue(sources.prefilter(rec, T))
        self.assertFalse(sources.prefilter(dict(rec, location="Remote, United States"), T))
        g, _, _, _ = rules.decide_gate(dict(title="Python Developer", location=sources.REMOTE_TAG, job_type="", exp_raw="", date_raw="", url=""),
                                       "Python", T, 5.0)
        self.assertNotEqual(g, "fail")

    def test_remote_fetchers_filter_to_open_roles(self):
        feed = [{"legal": "x"}, {"position": "Python Developer", "company": "A", "location": "Worldwide", "url": "u1", "date": "2026-11-01T00:00:00", "description": "<p>hi</p>"},
                {"position": "Python Developer", "company": "B", "location": "USA only", "url": "u2"}]
        orig = sources.http_json
        sources.http_json = lambda url: feed
        try:
            got = sources.remoteok_feed(T)
            self.assertEqual([r["company"] for r in got], ["A"])
            self.assertEqual(got[0]["desc"].strip(), "hi")
            sources.http_json = lambda url: {"jobs": [{"title": "T", "url": "u", "candidate_required_location": "Worldwide", "company_name": "C"},
                                                      {"title": "U", "url": "v", "candidate_required_location": "USA", "company_name": "D"}]}
            self.assertEqual([r["company"] for r in sources.remotive_query("python", dict(T, results_per_query=5))], ["C"])
        finally:
            sources.http_json = orig


class ContactTests(unittest.TestCase):
    def test_find_email(self):
        f = rules.find_email
        self.assertEqual(f("Send your CV to Careers@Acme.com or hr@acme.com"), "careers@acme.com")
        self.assertEqual(f("mail jane.doe@startup.io for details"), "jane.doe@startup.io")
        self.assertEqual(f("write to hr [at] acme [dot] in"), "hr@acme.in")
        self.assertEqual(f("noreply@acme.com, privacy@acme.com, logo@2x.png, support@jobs.naukri.com"), "")
        self.assertEqual(f("x@example.com recruiter@real.co"), "recruiter@real.co")
        self.assertEqual(f(""), "")

    def test_ingest_takes_contact_from_posting_and_backfill(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = make_profile(tmp)
            with db.session(prof) as c:
                pipeline.ingest_records(c, [rec("Python Developer", "Acme", desc="Python. Apply: talent@acme.com"), rec("Python Developer", "Beta", desc="Python")],
                                        TARGETS, log=lambda *_: None)
                self.assertEqual([r[0] for r in c.execute("SELECT contact_email FROM jobs ORDER BY company")], ["talent@acme.com", ""])
                c.execute("UPDATE jobs SET contact_email='' WHERE company='Acme'")
                c.commit()
            self.assertEqual(pipeline.backfill_contacts(prof), 1)
            with db.session(prof) as c:
                self.assertEqual(c.execute("SELECT contact_email FROM jobs WHERE company='Acme'").fetchone()[0], "talent@acme.com")


if __name__ == "__main__":
    unittest.main()
