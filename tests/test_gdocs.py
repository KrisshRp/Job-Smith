"""Unit tests for the Docs planning logic using a synthetic documents.get structure (no Google access).
Run: .venv\\Scripts\\python -m unittest discover -s tests -v
"""
import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import gdocs  # noqa: E402


def make_doc(rows):
    """rows: list of (text, style). Builds startIndex/endIndex like the Docs API (each paragraph ends with \\n)."""
    content, idx = [], 1
    for text, style in rows:
        t = text + "\n"
        content.append({"startIndex": idx, "endIndex": idx + len(t),
                        "paragraph": {"elements": [{"textRun": {"content": t}}],
                                      "paragraphStyle": {"namedStyleType": style}}})
        idx += len(t)
    return {"body": {"content": content}}


ROWS = [
    ("NAME", "TITLE"),
    ("GenAI – Engineer - Python", "NORMAL_TEXT"),          # en dash in the doc, hyphen in our template text
    ("SUMMARY", "NORMAL_TEXT"),
    ("Six years building things.", "NORMAL_TEXT"),
    ("SELECTED PROJECTS", "NORMAL_TEXT"),
    ("Alpha", "HEADING_3"), ("alpha bullet one", "NORMAL_TEXT"), ("alpha bullet two", "NORMAL_TEXT"),
    ("Beta", "HEADING_3"), ("beta bullet", "NORMAL_TEXT"),
    ("Gamma", "HEADING_3"), ("gamma bullet", "NORMAL_TEXT"),
    ("EDUCATION", "NORMAL_TEXT"), ("MCA", "NORMAL_TEXT"),
]
TEMPLATE = {"headline": "GenAI - Engineer - Python", "summary": "Six years building  things.",
            "skills": {"AI": "OpenAI, Gemini"}, "projects": ["Alpha", "Beta", "Gamma"]}


class LocateTests(unittest.TestCase):
    def test_exact(self):
        self.assertEqual(gdocs.locate("a b c", "b"), "b")

    def test_dash_and_space_variants(self):
        self.assertEqual(gdocs.locate("GenAI – Engineer", "GenAI - Engineer"), "GenAI – Engineer")
        self.assertEqual(gdocs.locate("Six  years   here", "Six years here"), "Six  years   here")

    def test_missing(self):
        self.assertIsNone(gdocs.locate("hello", "world"))


class DropTests(unittest.TestCase):
    def test_drops_only_unkept_blocks_descending(self):
        doc = make_doc(ROWS)
        reqs = gdocs.plan_drops(doc, TEMPLATE["projects"], keep=["Beta"])
        ranges = [r["deleteContentRange"]["range"] for r in reqs]
        self.assertEqual(len(ranges), 2)
        self.assertGreater(ranges[0]["startIndex"], ranges[1]["startIndex"])  # descending
        paras = {t.strip(): (s, e) for s, e, t, _ in gdocs.paragraphs(doc)}
        # Gamma block ends where EDUCATION starts; Alpha block ends where Beta starts
        self.assertEqual(ranges[0], {"startIndex": paras["Gamma"][0], "endIndex": paras["EDUCATION"][0]})
        self.assertEqual(ranges[1], {"startIndex": paras["Alpha"][0], "endIndex": paras["Beta"][0]})

    def test_last_block_never_deletes_final_newline(self):
        doc = make_doc([("PROJECTS", "NORMAL_TEXT"), ("Alpha", "HEADING_3"), ("x", "NORMAL_TEXT")])
        reqs = gdocs.plan_drops(doc, ["Alpha"], keep=[])
        last_end = list(gdocs.paragraphs(doc))[-1][1]
        self.assertEqual(reqs[0]["deleteContentRange"]["range"]["endIndex"], last_end - 1)

    def test_keep_all_is_noop(self):
        self.assertEqual(gdocs.plan_drops(make_doc(ROWS), TEMPLATE["projects"], keep=TEMPLATE["projects"]), [])


class ReplaceTests(unittest.TestCase):
    def test_replacements_use_real_doc_text_and_report_misses(self):
        doc = make_doc(ROWS)
        pairs = [("headline", TEMPLATE["headline"], "New headline"),
                 ("summary", TEMPLATE["summary"], "New summary"),
                 ("skills: AI", TEMPLATE["skills"]["AI"], "x")]
        reqs, report = gdocs.plan_replacements(doc, pairs)
        self.assertEqual([r["label"] for r in report if not r["found"]], ["skills: AI"])
        texts = [r["replaceAllText"]["containsText"]["text"] for r in reqs]
        self.assertEqual(len(reqs), 2)
        self.assertTrue(texts[0].startswith("GenAI") and "–" in texts[0])  # real en dash preserved for matching


class SpecTests(unittest.TestCase):
    def test_parse_drive_id(self):
        self.assertEqual(gdocs.parse_drive_id("https://docs.google.com/document/d/1EXAMPLE_fake-document-id_000000000000000000/edit?usp=sharing"),
                         "1EXAMPLE_fake-document-id_000000000000000000")
        self.assertEqual(gdocs.parse_drive_id("https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUvWxYz?usp=sharing"),
                         "1AbCdEfGhIjKlMnOpQrStUvWxYz")
        self.assertEqual(gdocs.parse_drive_id("short"), "")
        self.assertEqual(gdocs.parse_drive_id(""), "")

    def test_plan_cv_end_to_end(self):
        spec = {"headline": "H", "summary": "S", "skills": {"AI": "Y"}, "keep_projects": ["Alpha"]}
        tpl = dict(TEMPLATE, skills={"AI": "building"})
        drops, reps, report = gdocs.plan_cv(make_doc(ROWS), tpl, spec)
        self.assertEqual(len(drops), 2)  # Beta and Gamma dropped
        self.assertTrue(all(r["found"] for r in report))


if __name__ == "__main__":
    unittest.main()
