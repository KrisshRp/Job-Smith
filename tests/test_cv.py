"""Per-job CV build with a fake Google (no network): spec merge, drops, replacements, saved links, waiting / failed states."""
import json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).parent))
import gdocs  # noqa: E402
from core import cvedits, db, gen, pipeline  # noqa: E402
from test_core import PROFILE, TARGETS, make_profile, rec  # noqa: E402
from test_gdocs import ROWS, TEMPLATE, make_doc  # noqa: E402

CFG = {"name_prefix": "CV", "template": TEMPLATE,
       "domains": {"backend": {"label": "Backend", "headline": "Backend Engineer", "summary": "Domain summary.",
                               "skills": {"AI": "Python, Gemini"}, "keep_projects": ["Alpha", "Beta"]}}}
CV = {"domain": "backend", "headline": "Python Engineer - Django", "summary": "Six years building Python services for hiring data.",
      "keep_projects": ["Alpha", "Unknown Project"]}


class FakeGoogle:
    def __init__(self):
        self.copies, self.batches, self.not_in_copy = [], [], ""
        outer = self

        class Exec:
            def __init__(s, v): s.v = v
            def execute(s): return s.v

        class Documents:
            def get(s, documentId): return Exec(make_doc(ROWS[:4] + [("OpenAI, Gemini", "NORMAL_TEXT")] + ROWS[4:]))
            def batchUpdate(s, documentId, body):
                outer.batches.append((documentId, body["requests"]))
                return Exec({"replies": [{"replaceAllText": {"occurrencesChanged": 0 if r["replaceAllText"]["containsText"]["text"] == outer.not_in_copy else 1}} if "replaceAllText" in r else {} for r in body["requests"]]})

        class Files:
            def copy(s, fileId, body, fields, supportsAllDrives): outer.copies.append(body); return Exec({"id": "NEWDOC"})

        self.docs = type("D", (), {"documents": lambda s: Documents()})()
        self.drive = type("V", (), {"files": lambda s: Files()})()


class CvTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.prof = make_profile(self._tmp.name)
        (self.prof / "cv_domains.json").write_text(json.dumps(CFG), encoding="utf-8")
        with db.session(self.prof) as c:
            pipeline.ingest_records(c, [rec("Python Developer", "Acme / Co", desc="Python required.")], TARGETS, log=lambda *_: None)
            self.key = c.execute("SELECT key FROM jobs").fetchone()[0]
            jid = c.execute("SELECT id FROM jobs").fetchone()[0]
            c.execute("INSERT INTO applications (job_id, status, cv_spec) VALUES (?, 'ready', ?)", (jid, json.dumps(CV)))
            c.commit()
        self.g = FakeGoogle()
        self._saved = (gdocs.services, gdocs.status, gdocs.load_settings)
        gdocs.services = lambda prof: (self.g.docs, self.g.drive)
        gdocs.status = lambda prof: {"connected": True}
        gdocs.load_settings = lambda prof: {"template_doc": "1" * 30, "drive_folder": "2" * 30}

    def tearDown(self):
        gdocs.services, gdocs.status, gdocs.load_settings = self._saved
        self._tmp.cleanup()

    def app(self):
        with db.session(self.prof) as c:
            return dict(c.execute("SELECT * FROM applications").fetchone())

    def test_job_spec_merges_and_ignores_unknown_projects(self):
        spec = cvedits.job_spec(CFG, CV)
        self.assertEqual(spec["headline"], CV["headline"])
        self.assertEqual(spec["keep_projects"], ["Alpha"])
        self.assertEqual(spec["skills"], {"AI": "Python, Gemini"})  # domain skill lines kept
        spec2 = cvedits.job_spec(CFG, dict(CV, keep_projects=["Nope"]))
        self.assertEqual(spec2["keep_projects"], ["Alpha", "Beta"])  # falls back to the domain's own list

    def test_a_template_project_missing_from_the_doc_stops_the_build(self):  # it could never be removed, so it would be on every CV
        (self.prof / "cv_domains.json").write_text(json.dumps(dict(CFG, template=dict(TEMPLATE, projects=TEMPLATE["projects"] + ["Alfa"]))), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "project Alfa"):
            gdocs.build_job_cv(self.prof, self.key)
        self.assertEqual(self.g.copies, [])

    def test_build_saves_links_drops_other_projects_and_names_the_copy(self):
        r = gdocs.build_job_cv(self.prof, self.key)
        self.assertEqual(self.g.copies[0]["name"], "CV - Acme   Co - Python Developer")  # "/" removed from the file name
        self.assertEqual(self.g.copies[0]["parents"], ["2" * 30])
        reqs = self.g.batches[0][1] + self.g.batches[1][1]
        kinds = [next(iter(q)) for q in reqs]
        self.assertEqual(kinds.count("deleteContentRange"), 2)  # Beta and Gamma removed, Alpha kept
        self.assertIn("Python Engineer - Django", json.dumps(reqs))
        a = self.app()
        self.assertEqual((a["cv_status"], a["cv_open_url"]), ("built", "https://docs.google.com/document/d/NEWDOC/edit"))
        self.assertTrue(a["cv_pdf_url"].endswith("export?format=pdf"))
        self.assertEqual(r["doc_id"], "NEWDOC")

    def test_not_connected_is_waiting_and_text_survives(self):
        gdocs.status = lambda prof: {"connected": False}
        self.assertFalse(gen.set_cv(self.prof, self.key, gdocs.build_job_cv))
        a = self.app()
        self.assertEqual((a["cv_status"], a["status"]), ("waiting", "ready"))
        self.assertIn("Connect Google", a["cv_error"])

    def test_google_failure_is_failed_with_reason(self):
        def boom(prof): raise RuntimeError("quota exceeded")
        gdocs.services = boom
        self.assertFalse(gen.set_cv(self.prof, self.key, gdocs.build_job_cv))
        a = self.app()
        self.assertEqual(a["cv_status"], "failed")
        self.assertIn("quota exceeded", a["cv_error"])

    def test_template_mismatch_is_reported_not_built(self):
        bad = dict(CFG, template=dict(TEMPLATE, headline="Text that is not in the Doc"))
        (self.prof / "cv_domains.json").write_text(json.dumps(bad), encoding="utf-8")
        self.assertFalse(gen.set_cv(self.prof, self.key, gdocs.build_job_cv))
        self.assertIn("Template text not found", self.app()["cv_error"])
        self.assertEqual(self.g.copies, [])  # nothing created in Drive

    def test_domain_cv_still_works(self):
        r = gdocs.build_domain_cv(self.prof, "backend")
        with db.session(self.prof) as c:
            self.assertEqual(c.execute("SELECT doc_id FROM domain_cvs WHERE domain='backend'").fetchone()[0], "NEWDOC")
        self.assertEqual(r["name"], "CV - Backend")


if __name__ == "__main__":
    unittest.main()
