"""CV import: reading PDF / Word, checking the AI's answer against the CV text, applying ticked sections."""
import io, json, sys, tempfile, unittest, zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).parent))
from core import cvimport, profile, targets  # noqa: E402
from test_core import TARGETS, make_profile  # noqa: E402

CV_LINES = ["Ann Lee", "Backend Engineer | Pune, India", "ann@example.org | +91 98765 43210",
            "Summary: Backend engineer who builds Python and Django services for hiring data and automation workflows.",
            "Skills: Python, Django, PostgreSQL, Docker, Redis",
            "Experience", "Acme Corp, Backend Engineer, Jan 2021 - Present",
            "Built a Python scraper that collects 5000 postings every day and stores them in PostgreSQL.",
            "Reduced API latency by 40 percent with Redis caching in Django services.",
            "Projects", "Trail Log: browser extension with a Fastify backend and SQLite storage.",
            "Education", "B.Tech Computer Science, Anna University, 2016-2020"]
CV_TEXT = "\n".join(CV_LINES)


def make_docx(lines, link=None):
    body = "".join(f"<w:p><w:r><w:t>{x}</w:t></w:r></w:p>" for x in lines)
    doc = f'<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>'
    rels = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + (f'<Relationship Id="r1" Type="x" Target="{link}" TargetMode="External"/>' if link else "") + "</Relationships>")
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/_rels/document.xml.rels", rels)
    return b.getvalue()


def make_pdf(lines):
    """A tiny one-page text PDF written by hand (Helvetica), enough for pypdf to read."""
    stream = "BT /F1 10 Tf 40 780 Td 12 TL " + " ".join(f"({x.replace('(', '[').replace(')', ']')}) Tj T*" for x in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 800] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, pos = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        pos.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + "".join(f"{p:010d} 00000 n \n" for p in pos).encode()
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF".encode()


GOOD = dict(name="Ann Lee", title="Backend Engineer", location="Pune, India", email="ann@example.org", phone="+91 98765 43210",
            summary="Backend engineer who builds Python and Django services for hiring data and automation workflows.", first_job_start="2021-01",
            links=[], skills=[{"name": "Python", "group": "Languages"}, {"name": "Django", "group": ""}, {"name": "Kubernetes", "group": ""}],
            experience=[{"org": "Acme Corp", "title": "Backend Engineer", "period": "Jan 2021 - Present",
                         "bullets": ["Built a Python scraper that collects 5000 postings every day and stores them in PostgreSQL.",
                                     "Cut latency by 90 percent with Redis caching.", "Reduced API latency by 40 percent with Redis caching in Django services."]}],
            projects=[{"name": "Trail Log", "tech_stack": ["Fastify", "SQLite", "Rust"], "bullets": []}, {"name": "Moon Base", "tech_stack": [], "bullets": []}],
            education=[{"degree": "B.Tech Computer Science", "school": "Anna University", "years": "2016-2020"}],
            target_titles=["Backend Developer", "Python Developer"], target_locations=["Pune", "India"], target_title_words=["Backend", "Python"])


class ReadTests(unittest.TestCase):
    def test_reads_docx_with_links_and_pdf(self):
        text, links = cvimport.read_cv("cv.docx", make_docx(CV_LINES, "https://github.com/ann"))
        self.assertIn("Acme Corp", text)
        self.assertEqual(links, ["https://github.com/ann"])
        self.assertIn("https://github.com/ann", text)
        ptext, _ = cvimport.read_cv("cv.pdf", make_pdf(CV_LINES))
        self.assertIn("Built a Python scraper", ptext)

    def test_rejects_bad_files(self):
        for name, data, word in [("cv.doc", b"x" * 300, ".doc"), ("cv.txt", b"hello", "PDF"), ("cv.docx", b"not a zip at all" * 20, "docx"),
                                 ("big.pdf", b"%PDF" + b"0" * (7 * 1024 * 1024), "6 MB"), ("scan.pdf", make_pdf(["x"]), "readable")]:
            with self.assertRaises(cvimport.CvError, msg=name) as cm:
                cvimport.read_cv(name, data)
            self.assertIn(word, str(cm.exception))


class CheckTests(unittest.TestCase):
    def test_check_drops_what_the_cv_text_does_not_support(self):
        prop, warns = cvimport.check(dict(GOOD, email="other@evil.com", phone="+1 555 000 1111"), CV_TEXT)
        p = prop["profile"]
        self.assertEqual([s["name"] for s in p["skills"]], ["Python", "Django"])  # Kubernetes is not in the CV
        self.assertEqual(p["experience"][0]["bullets"], [CV_LINES[7], CV_LINES[8]])  # the invented 90 percent bullet is gone
        self.assertEqual(p["projects"][0]["tech_stack"], ["Fastify", "SQLite"])
        self.assertEqual([x["name"] for x in p["projects"]], ["Trail Log"])  # Moon Base dropped
        self.assertEqual(p["contact"], {"email": "", "phone": ""})
        self.assertEqual((p["name"], p["start_date"]), ("Ann Lee", "2021-01"))
        self.assertEqual(prop["targets"]["titles"], ["Backend Developer", "Python Developer"])
        self.assertTrue(any("Kubernetes" in w for w in warns) and any("email" in w for w in warns))

    def test_check_keeps_supported_contact_and_drops_unsupported_start_date(self):
        prop, _ = cvimport.check(dict(GOOD, first_job_start="2012-03"), CV_TEXT)
        self.assertEqual(prop["profile"]["contact"], {"email": "ann@example.org", "phone": "+91 98765 43210"})
        self.assertEqual(prop["profile"]["start_date"], "")


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.prof = make_profile(self._tmp.name)
        (self.prof / "targets.json").write_text(json.dumps(dict(TARGETS, titles=["Go Developer"], sites=["indeed"])), encoding="utf-8")
        (self.prof / "profile.json").write_text(json.dumps({"start_date": "2019-05", "name": "", "summary": "Old", "contact": {"email": "", "phone": ""},
                                                            "skills": [{"name": "Go", "level": 4}, {"name": "Python", "level": 3}],
                                                            "projects": [{"name": "Old One", "bullets": []}]}), encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_analyse_with_a_fake_ai_and_apply_sections(self):
        calls = []
        res = cvimport.analyse(self.prof, "cv.docx", make_docx(CV_LINES), call=lambda *a, **k: (calls.append(k) or (GOOD, "fake")))
        self.assertEqual(calls[0]["want"], "name")
        self.assertEqual(res["provider"], "fake")
        self.assertEqual(res["current"]["profile"]["summary"], "Old")
        out = cvimport.apply(self.prof, res["proposal"], {"personal": "add", "skills": "add", "projects": "replace", "experience": "skip",
                                                           "targets_titles": "add", "targets_locations": "skip"})
        self.assertEqual(out["saved"], ["profile", "search targets"])
        p = profile.load(self.prof)
        self.assertEqual(p["summary"], "Old")  # 'add' fills empty fields only
        self.assertEqual((p["name"], p["contact"]["email"]), ("Ann Lee", "ann@example.org"))
        self.assertEqual({s["name"]: s["level"] for s in p["skills"]}, {"Go": 4, "Python": 3, "Django": None})  # existing levels kept
        self.assertEqual([x["name"] for x in p["projects"]], ["Trail Log"])  # replaced
        self.assertEqual(p["experience"], [])  # skipped
        self.assertEqual(targets.load(self.prof)["titles"], ["Go Developer", "Backend Developer", "Python Developer"])
        self.assertTrue((self.prof / "profile.json.bak").exists() and (self.prof / "targets.json.bak").exists())

    def test_replace_keeps_levels_and_skip_changes_nothing(self):
        res = cvimport.analyse(self.prof, "cv.pdf", make_pdf(CV_LINES), call=lambda *a, **k: (GOOD, "fake"))
        self.assertEqual(cvimport.apply(self.prof, res["proposal"], {}), {"saved": []})
        cvimport.apply(self.prof, res["proposal"], {"skills": "replace"})
        self.assertEqual({s["name"]: s["level"] for s in profile.load(self.prof)["skills"]}, {"Python": 3, "Django": None})

    def test_replacing_projects_keeps_the_stories_you_wrote(self):
        cur = {"projects": [{"name": "Trail Log", "story": {"problem": "copying by hand"}}, {"name": "Old one", "story": {"hard": "x"}}]}
        out = cvimport.merge_profile(cur, {"projects": [{"name": "trail log", "bullets": ["new"]}, {"name": "New"}]}, {"projects": "replace"})
        self.assertEqual(out["projects"], [{"name": "trail log", "bullets": ["new"], "story": {"problem": "copying by hand"}}, {"name": "New"}])

    def test_ai_failure_becomes_a_screen_message(self):
        from core import ai

        def boom(*a, **k):
            raise ai.AIError("agy: timed out")
        with self.assertRaises(cvimport.CvError) as cm:
            cvimport.analyse(self.prof, "cv.docx", make_docx(CV_LINES), call=boom)
        self.assertIn("timed out", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
