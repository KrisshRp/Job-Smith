"""Reply tracking: classification, job matching, sync storage, sent mail marks applied, dismiss. No Gmail access."""
import datetime as dt, json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).parent))
import gmail  # noqa: E402
from core import db, mail, pipeline  # noqa: E402
from test_core import TARGETS, make_profile, rec  # noqa: E402

NOW = int(dt.datetime.now().timestamp())


def msg(i, frm, subject, snippet="", direction="in", to="me@x.com"):
    return dict(id=i, thread="t" + i, epoch=NOW, date="2026-11-22T10:00:00+00:00", direction=direction,
                **{"from": frm, "to": to}, subject=subject, snippet=snippet)


class ClassifyTests(unittest.TestCase):
    def test_labels_and_priority(self):
        c = mail.classify
        self.assertEqual(c("Interview invite", "Please share your availability"), "interview")
        self.assertEqual(c("Update", "Unfortunately we will not be moving forward after the interview"), "rejected")
        self.assertEqual(c("Offer letter", "We are pleased to offer you"), "offer")
        self.assertEqual(c("Coding assessment", "HackerRank link"), "assessment")
        self.assertEqual(c("Your application was viewed", ""), "viewed")
        self.assertEqual(c("Thank you for applying", ""), "acknowledged")
        self.assertEqual(c("Weekly newsletter", "tips"), "other")


class MatchTests(unittest.TestCase):
    JOBS = [dict(id=1, key="k1", title="Python Developer", company="Acme Technologies Pvt Ltd", contact="hr@acme.com", since="2026-11-20"),
            dict(id=2, key="k2", title="Data Engineer", company="Acme Technologies Pvt Ltd", contact="", since="2026-11-21"),
            dict(id=3, key="k3", title="Go Engineer", company="Zenith Labs", contact="", since="2026-11-20")]

    def test_contact_address_wins(self):
        j, how = mail.match_job(msg("1", "Pri <hr@acme.com>", "Hello"), self.JOBS)
        self.assertEqual((j["key"], how), ("k1", "contact"))

    def test_company_word_and_title_disambiguation(self):
        j, how = mail.match_job(msg("2", "Recruiter <a@acme-hiring.io>", "Data Engineer round at Acme"), self.JOBS)
        self.assertEqual((j["key"], how), ("k2", "company"))
        j, _ = mail.match_job(msg("3", "x@gmail.com", "Hello from Acme", "no title words"), self.JOBS)
        self.assertEqual(j["key"], "k2")  # latest liked of that company when nothing else separates them

    def test_generic_words_and_unrelated_mail_do_not_match(self):
        self.assertEqual(mail.match_job(msg("4", "news@tech.com", "Technologies and Solutions Pvt Ltd weekly"), self.JOBS), (None, ""))

    def test_job_board_mail_matches_on_subject_only(self):
        self.assertEqual(mail.match_job(msg("5", "alerts@naukri.com", "10 new jobs", "Zenith Labs and others"), self.JOBS), (None, ""))
        j, how = mail.match_job(msg("6", "alerts@naukri.com", "Zenith Labs viewed your application"), self.JOBS)
        self.assertEqual(j["key"], "k3")

    def test_word_boundary(self):
        self.assertEqual(mail.match_job(msg("7", "a@b.com", "Zenithal event"), self.JOBS), (None, ""))


class SyncTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.prof = make_profile(self._tmp.name)
        with db.session(self.prof) as c:
            pipeline.ingest_records(c, [rec("Python Developer", "Acme Pvt Ltd", contact="hr@acme.com", desc="Python required"),
                                        rec("Go Developer", "Zenith Labs", desc="Go required")], TARGETS, log=lambda *_: None)
            for r in c.execute("SELECT id FROM jobs").fetchall():
                c.execute("INSERT INTO applications (job_id, status, created_at) VALUES (?, 'ready', '2026-11-20')", (r["id"],))
            c.commit()

    def tearDown(self):
        self._tmp.cleanup()

    def run_sync(self, msgs):
        return mail.sync(self.prof, lambda since: iter(msgs))

    def test_stores_only_matches_labels_them_and_is_idempotent(self):
        msgs = [msg("a", "HR <hr@acme.com>", "Interview invite", "Are you free Friday?"),
                msg("b", "x@spam.com", "Cheap watches"),
                msg("c", "careers@zenith.io", "Update on your application", "Unfortunately Zenith Labs will not be moving forward")]
        r = self.run_sync(msgs)
        self.assertEqual((r["scanned"], r["matched"]), (3, 2))
        s = mail.status(self.prof)
        tops = {j["company"]: j["top"] for j in s["jobs"]}
        self.assertEqual(tops, {"Acme Pvt Ltd": "interview", "Zenith Labs": "rejected"})
        self.assertEqual(s["hot"], 1)
        self.assertEqual(self.run_sync(msgs)["matched"], 0)  # same ids again: nothing new
        with db.session(self.prof) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM emails").fetchone()[0], 2)

    def test_sent_mail_to_recruiter_marks_applied_without_losing_text(self):
        with db.session(self.prof) as c:
            c.execute("UPDATE applications SET cover_letter='my letter' WHERE job_id=(SELECT id FROM jobs WHERE company='Acme Pvt Ltd')")
            c.commit()
        r = self.run_sync([msg("s", "me@x.com", "Python Developer, 6 years", direction="out", to="Hr <hr@acme.com>")])
        self.assertEqual(r["applied"], 1)
        with db.session(self.prof) as c:
            a = c.execute("SELECT a.status, a.cover_letter FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.company='Acme Pvt Ltd'").fetchone()
        self.assertEqual((a["status"], a["cover_letter"]), ("applied", "my letter"))

    def test_interview_jobs_are_converted_not_needs_action(self):
        from core import views
        self.run_sync([msg("a", "HR <hr@acme.com>", "Interview invite")])
        conv = [r["company"] for r in views.apps_page(self.prof, "converted")["rows"]]
        act = [r["company"] for r in views.apps_page(self.prof, "action")["rows"]]
        self.assertEqual(conv, ["Acme Pvt Ltd"])
        self.assertEqual(act, ["Zenith Labs"])  # the other ready one still needs sending
        d = views.apps_page(self.prof, "all")
        self.assertEqual((d["counts"]["converted"], d["counts"]["action"]), (1, 1))
        self.assertIn(["converted", "Converted"], [list(f) for f in d["filters"]])
        self.run_sync([msg("a2", "HR <hr@acme.com>", "Interview invite again")])  # two mails, still one job
        self.assertEqual(views.apps_page(self.prof, "all")["counts"]["replies"], 1)

    def test_dismiss_removes_from_top_label(self):
        self.run_sync([msg("a", "HR <hr@acme.com>", "Interview invite")])
        mail.dismiss(self.prof, "a")
        self.assertEqual(mail.status(self.prof)["jobs"][0]["top"], "")
        self.assertEqual(mail.status(self.prof)["hot"], 0)

    def test_no_liked_jobs_is_a_noop(self):
        with db.session(self.prof) as c:
            c.execute("DELETE FROM applications")
            c.commit()
        self.assertEqual(self.run_sync([msg("a", "x@y.com", "hi")])["note"], "no liked jobs yet")


class GmailParseTests(unittest.TestCase):
    def test_to_msg_reads_headers_only(self):
        raw = {"id": "m1", "threadId": "t1", "internalDate": "1767225600000", "snippet": "hello", "labelIds": ["INBOX"],
               "payload": {"headers": [{"name": "From", "value": "A <a@b.com>"}, {"name": "Subject", "value": "Hi"}]}}
        m = gmail.to_msg(raw)
        self.assertEqual((m["from"], m["subject"], m["direction"], m["epoch"]), ("A <a@b.com>", "Hi", "in", 1767225600))
        raw["labelIds"] = ["SENT"]
        self.assertEqual(gmail.to_msg(raw)["direction"], "out")


if __name__ == "__main__":
    unittest.main()
