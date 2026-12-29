"""LinkedIn rate limits: descriptions only for new jobs, stop at the first refusal, say so in the run."""
import datetime as dt, logging, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import linkedin, sources  # noqa: E402

PAGE = '<div class="show-more-less-html__markup"><p>Python and Django.</p><p>Apply to hr@acme.com</p></div>'


def rec(n, desc=""):
    return {"title": f"Dev {n}", "company": "Acme", "url": f"https://www.linkedin.com/jobs/view/{n}", "desc": desc, "source": "linkedin"}


def ok(url):
    return 200, url, PAGE


class DetailTests(unittest.TestCase):
    def test_fills_only_the_missing_descriptions(self):
        recs = [rec(1), rec(2, "already there")]
        self.assertEqual(linkedin.fill(recs, get=ok, sleep=lambda s: None), 1)
        self.assertIn("Python and Django.", recs[0]["desc"])
        self.assertEqual(recs[1]["desc"], "already there")

    def test_first_refusal_stops_and_keeps_what_was_read(self):
        calls = []

        def get(url):
            calls.append(url)
            return ok(url) if len(calls) == 1 else (429, url, "")
        recs = [rec(1), rec(2), rec(3)]
        with self.assertRaisesRegex(linkedin.Blocked, "Got 1 of 3"):
            linkedin.fill(recs, get=get, sleep=lambda s: None)
        self.assertEqual(len(calls), 2)
        self.assertTrue(recs[0]["desc"])

    def test_sign_in_wall_counts_as_refusal_but_a_removed_job_does_not(self):
        with self.assertRaises(linkedin.Blocked):
            linkedin.description("x", lambda u: (200, "https://www.linkedin.com/authwall?x=1", ""))
        self.assertEqual(linkedin.description("x", lambda u: (404, "https://www.linkedin.com/jobs/view/1", "")), "")

    def test_at_most_forty_per_run(self):
        calls = []
        linkedin.fill([rec(i) for i in range(60)], get=lambda u: (calls.append(u), ok(u))[1], sleep=lambda s: None)
        self.assertEqual(len(calls), linkedin.DETAILS_MAX)


class SearchTests(unittest.TestCase):
    def setUp(self):
        self._pause = linkedin.pause
        linkedin.pause = lambda *a, **k: None

    def tearDown(self):
        linkedin.pause = self._pause

    def test_a_swallowed_429_becomes_an_error_and_skips_the_later_queries(self):
        calls = []

        def scrape(**kw):
            calls.append(kw)
            logging.getLogger("jobspy.linkedin").error("response status code 429 (blocked: use a proxy)")
            return []
        t = {"_li_hours": 72}
        with self.assertRaises(linkedin.Blocked):
            sources._linkedin_search(scrape, {"hours_old": 720}, t)
        with self.assertRaisesRegex(linkedin.Blocked, "skipped"):
            sources._linkedin_search(scrape, {"hours_old": 720}, t)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["hours_old"], 72)

    def test_search_window_follows_the_last_successful_run(self):
        now = dt.datetime(2026, 12, 14, 12)
        self.assertEqual(linkedin.hours_since(None, 720, now), 720)
        self.assertEqual(linkedin.hours_since("2026-12-14T06:00:00", 720, now), 72)
        self.assertEqual(linkedin.hours_since("2026-12-04T12:00:00", 720, now), 252)
        self.assertEqual(linkedin.hours_since("2026-01-01T00:00:00", 720, now), 720)


if __name__ == "__main__":
    unittest.main()
