"""Job-alert emails as a source: one parser per board on small synthetic mails shaped like the real ones, link handling, source wiring."""
import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import alerts, sources  # noqa: E402

NAUKRI = """<html><body><a href="https://www.naukri.com/durl/x">Get App</a>
<table><tr><td><a href="https://www.naukri.com/jd/job-listings-nodejs-developer-acme-1?utm_source=mail&x=1"></a>
<a href="https://www.naukri.com/jd/job-listings-nodejs-developer-acme-1?utm_source=mail&x=1">Nodejs Developer</a></td></tr>
<tr><td>Acme Software</td></tr><tr><td><a href="https://www.ambitionbox.com/r">4.2</a></td></tr><tr><td>Gurugram, Pune</td></tr><tr><td>Not disclosed</td></tr>
<tr><td><a href="https://www.naukri.com/jd/job-listings-nodejs-developer-acme-1?utm_source=mail">Apply</a></td></tr>
<tr><td><a href="https://www.naukri.com/jd/job-listings-python-lead-beta-2?utm_source=mail">Python Lead</a></td></tr><tr><td>Beta Labs</td></tr>
<tr><td>Hybrid - Hyderabad</td></tr><tr><td>5-10 Lacs PA</td></tr><tr><td><a href="https://www.naukri.com/jd/job-listings-python-lead-beta-2?x">Apply</a></td></tr>
<tr><td><a href="https://www.naukri.com/mnjuser/recommendedjobs">Yes</a></td></tr></table></body></html>"""

WELLFOUND = """<html><body><a href="https://links.wellfound.com/s/c/AAA">Unsubscribe from this alert</a>
<div><a href="https://links.wellfound.com/s/c/J1">Senior Backend Developer</a></div><div>Recurpay / 11-50 Employees</div>
<div>₹12L – ₹15L • No equity | Bangalore Urban | 5 years of exp</div><div>Actively Hiring</div><a href="https://links.wellfound.com/s/c/V1">View job</a>
<div><a href="https://links.wellfound.com/s/c/J2">Mulesoft Developer</a></div><div>Techrevive / 1-10 Employees</div><div>Pune | 3 years of exp</div><a href="https://links.wellfound.com/s/c/V2">View job</a>
</body></html>"""

INDEED = """<html><body><a href="https://in.indeed.com/">Find Jobs</a>
<a href="https://in.indeed.com/pagead/clk/dl?jrtk=abc&from=x">Python Developer</a><div>Acme Tech</div><div>Pune, Maharashtra</div><div>₹30,000 - ₹50,000 a month</div><div>Easily apply</div>
<a href="https://in.indeed.com/pagead/clk/dl?jrtk=def&from=x">Sales Executive</a><div>Shop Co</div><div>Mumbai</div>
<a href="https://in.indeed.com/?utm=1">View more jobs</a></body></html>"""

FOUNDIT_LINKED = """<html><body><a href="https://www.foundit.in/rio/autoLogin/seeker/SECRETTOKEN123">View all Jobs →</a>
<a href="https://www.foundit.in/rio/autoLogin/seeker/SECRETTOKEN123">Project Manager</a><div>Thomar Interiors</div><div>Palghat</div>
<a href="https://www.foundit.in/rio/autoLogin/seeker/SECRETTOKEN123">Apply now</a></body></html>"""

FOUNDIT_TEXT = """<html><body><div>Mailer</div><div>Hi Ann, we curated jobs</div><a href="https://www.foundit.in/rio/autoLogin/seeker/SECRETTOKEN123">View all Jobs →</a>
<a href="https://www.foundit.in/rio/autoLogin/seeker/SECRETTOKEN123"></a><div>Team Leader</div><div>Mvr Placement</div><div>Remote</div>
<a href="https://www.foundit.in/rio/autoLogin/seeker/SECRETTOKEN123">Quick Apply</a><div>Update your profile to stay on top of recruiter searches!</div>
<a href="https://www.foundit.in/rio/autoLogin/seeker/SECRETTOKEN123">Update Profile</a></body></html>"""


class ParseTests(unittest.TestCase):
    def test_naukri_keeps_a_clean_public_link(self):
        r = alerts.parse("naukri", NAUKRI, "2026-11-20T10:00:00")
        self.assertEqual([(x["title"], x["company"], x["location"]) for x in r],
                         [("Nodejs Developer", "Acme Software", "Gurugram, Pune"), ("Python Lead", "Beta Labs", "Hybrid - Hyderabad")])
        self.assertEqual(r[0]["url"], "https://www.naukri.com/jd/job-listings-nodejs-developer-acme-1")  # tracking query dropped
        self.assertEqual((r[0]["source"], r[0]["date"]), ("naukri-alert", "2026-11-20"))

    def test_wellfound_reads_company_place_and_experience(self):
        r = alerts.parse("wellfound", WELLFOUND)
        self.assertEqual([(x["title"], x["company"], x["location"], x["exp_raw"]) for x in r],
                         [("Senior Backend Developer", "Recurpay", "Bangalore Urban", "5 years"), ("Mulesoft Developer", "Techrevive", "Pune", "3 years")])

    def test_indeed_company_and_place(self):
        r = alerts.parse("indeed", INDEED)
        self.assertEqual([(x["title"], x["company"], x["location"]) for x in r], [("Python Developer", "Acme Tech", "Pune, Maharashtra"), ("Sales Executive", "Shop Co", "Mumbai")])

    def test_foundit_both_layouts_and_the_login_token_is_never_kept(self):
        a, b = alerts.parse("foundit", FOUNDIT_LINKED), alerts.parse("foundit", FOUNDIT_TEXT)
        self.assertEqual([(x["title"], x["company"], x["location"]) for x in a], [("Project Manager", "Thomar Interiors", "Palghat")])
        self.assertEqual([(x["title"], x["company"], x["location"]) for x in b], [("Team Leader", "Mvr Placement", "Remote")])
        for x in a + b:
            self.assertNotIn("SECRETTOKEN", str(x))
            self.assertTrue(x["url"].startswith("https://www.foundit.in/srp/results?query="))

    def test_junk_and_empty_mails_give_nothing_and_duplicates_collapse(self):
        self.assertEqual(alerts.parse("naukri", "<html><body>Nothing here</body></html>"), [])
        self.assertEqual(alerts.parse("wellfound", ""), [])
        r = alerts.parse("indeed", INDEED) * 2
        self.assertEqual(len(alerts.dedupe(r)), 2)


class SourceTests(unittest.TestCase):
    T = {"titles": ["Python Developer"], "sites": ["alert_naukri", "alert_foundit"], "results_per_query": 5, "hours_old": 720, "ats_watchlist": {}, "_profile": "p",
         "locations": ["Pune"], "title_include": ["Developer"], "alert_days": 7}

    def setUp(self):
        self._reader = sources.ALERT_READER

    def tearDown(self):
        sources.ALERT_READER = self._reader

    def test_alert_units_exist_only_for_switched_on_boards_with_a_profile(self):
        plats = [u[0] for u in sources.units(self.T)]
        self.assertEqual(plats, ["alert_naukri", "alert_foundit"])
        self.assertEqual([u[0] for u in sources.units(dict(self.T, sites=["alert_indeed"]))], ["alert_indeed"])
        self.assertEqual(sources.units({k: v for k, v in self.T.items() if k != "_profile"}), [])

    def test_unit_reads_through_the_registered_reader(self):
        calls = []
        sources.ALERT_READER = lambda prof, board, days: (calls.append((prof, board, days)) or [{"date": "2026-11-20T09:00:00", "html": NAUKRI}])
        recs = sources.units(self.T)[0][2]()
        self.assertEqual(calls, [("p", "naukri", 7)])
        self.assertEqual(len(recs), 2)
        self.assertTrue(all(sources.prefilter(r, self.T) is not None for r in recs))
        sources.ALERT_READER = None
        with self.assertRaises(RuntimeError):
            sources.units(self.T)[0][2]()


if __name__ == "__main__":
    unittest.main()
