"""Fetch lane tests: per-query events, live classification, single-flight, cancel, crash recovery. No network."""
import json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).parent))
from core import db, fetch  # noqa: E402
from test_core import PROFILE, TARGETS, make_profile, rec  # noqa: E402

TARGETS = dict(TARGETS, sites=[], titles=[], results_per_query=5, hours_old=720, ats_watchlist={})


def boom():
    raise RuntimeError("HTTP Error 429: Too Many Requests")


class FetchTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.prof = make_profile(self._tmp.name)
        (self.prof / "targets.json").write_text(json.dumps(TARGETS), encoding="utf-8")
        (self.prof / "profile.json").write_text(json.dumps(dict(PROFILE, summary="Python developer",
                                                                skills=[{"name": "Python", "level": 4}])), encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def go(self, units):
        tid, created = fetch.enqueue(self.prof, "running")
        self.assertTrue(created)
        fetch.run(self.prof, tid, units=units)
        return tid, fetch.status(self.prof)

    def test_events_counts_and_error_isolation(self):
        a = [rec("Python Developer", source="indeed"), rec("Python Developer", source="indeed"), rec("Sales Intern")]
        b = [rec("Python Developer", source="naukri"), rec("Go Engineer", source="naukri")]
        tid, st = self.go([("indeed", "python", lambda: a), ("linkedin", "python", boom), ("naukri", "python", lambda: b)])
        run = st["run"]
        self.assertEqual(run["status"], "done")
        self.assertEqual((run["found"], run["new"], run["merged"], run["dropped"], run["errors"]), (5, 2, 2, 1, 1))
        ev = {e["platform"]: e for e in run["events"]}
        self.assertEqual(ev["linkedin"]["status"], "error")
        self.assertIn("429", ev["linkedin"]["error"])
        self.assertEqual((ev["naukri"]["new"], ev["naukri"]["merged"]), (1, 1))  # duplicate seen on an earlier board
        with db.session(self.prof) as c:  # stored rows match the counts
            self.assertEqual(c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], run["new"])
            self.assertEqual(c.execute("SELECT status FROM tasks WHERE id=?", (tid,)).fetchone()[0], "done")
        self.assertEqual({p["platform"] for p in run["platforms"]}, {"indeed", "linkedin", "naukri"})

    def test_single_flight_and_second_run_sees_duplicates(self):
        tid, created = fetch.enqueue(self.prof)
        self.assertEqual(fetch.enqueue(self.prof), (tid, False))
        fetch.run(self.prof, tid, units=[("indeed", "q", lambda: [rec("Python Developer")])])
        tid2, created2 = fetch.enqueue(self.prof)
        self.assertTrue(created2)
        fetch.run(self.prof, tid2, units=[("indeed", "q", lambda: [rec("Python Developer")])])
        r = fetch.status(self.prof)["run"]
        self.assertEqual((r["new"], r["merged"]), (0, 1))

    def test_cancel_saves_collected_and_skips_rest(self):
        def first():
            fetch.cancel(self.prof)  # user clicks Cancel while query 1 is in flight
            return [rec("Python Developer")]
        tid, st = self.go([("indeed", "a", first), ("naukri", "b", lambda: [rec("Go Engineer")])])
        run = st["run"]
        self.assertEqual(run["status"], "cancelled")
        self.assertEqual([e["status"] for e in run["events"]], ["done", "cancelled"])
        with db.session(self.prof) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)
        self.assertIsNone(st["active"])

    def test_cancel_queued_and_recover(self):
        tid, _ = fetch.enqueue(self.prof)
        self.assertTrue(fetch.cancel(self.prof))
        self.assertIsNone(fetch.status(self.prof)["active"])
        tid, _ = fetch.enqueue(self.prof, "running")  # crashed mid-run
        fetch.recover(self.prof)
        with db.session(self.prof) as c:
            self.assertEqual(c.execute("SELECT status FROM tasks WHERE id=?", (tid,)).fetchone()[0], "queued")
            c.execute("UPDATE tasks SET status='running', attempts=2 WHERE id=?", (tid,))
            c.commit()
        fetch.recover(self.prof)
        with db.session(self.prof) as c:
            self.assertEqual(c.execute("SELECT status FROM tasks WHERE id=?", (tid,)).fetchone()[0], "failed")


if __name__ == "__main__":
    unittest.main()
