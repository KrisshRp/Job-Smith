"""Keyword edits: proposal, apply, rebuild, revert, stale and missing-line handling (fake Google, no network)."""
import json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).parent))
import gdocs  # noqa: E402
from core import cvedits, db, keywords, pipeline, skills  # noqa: E402
from test_core import TARGETS, make_profile, rec  # noqa: E402
from test_cv import CFG, FakeGoogle  # noqa: E402

PROFILE = {"start_date": "2019-01", "summary": "Python developer", "title": "Developer",
           "skills": [{"name": "Python"}, {"name": "Django"}, {"name": "Docker", "group": "AI"}, {"name": "Kubernetes", "group": "AI"}, {"name": "REST API"}],
           "experience": [], "education": [],
           "projects": [{"name": "Alpha", "tech_stack": [], "bullets": ["alpha bullet one"]}, {"name": "Beta", "tech_stack": [], "bullets": ["beta bullet"]}]}
CV = {"domain": "backend", "headline": "Python Engineer - Django", "summary": "Six years building Python services and REST APIs for hiring data.",
      "keep_projects": ["Alpha"]}
JD = "Requirements:\nMust have: Python, Django, Docker, Kubernetes, RESTful APIs.\n"


class EditTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.prof = make_profile(self._tmp.name)
        (self.prof / "cv_domains.json").write_text(json.dumps(CFG), encoding="utf-8")
        (self.prof / "profile.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        with db.session(self.prof) as c:
            pipeline.ingest_records(c, [rec("Python Developer", "Acme", desc=JD)], TARGETS, log=lambda *_: None)
            self.key = c.execute("SELECT key FROM jobs").fetchone()[0]
            jid = c.execute("SELECT id FROM jobs").fetchone()[0]
            c.execute("INSERT INTO applications (job_id, status, cv_spec, cv_open_url) VALUES (?, 'ready', ?, 'https://x')", (jid, json.dumps(CV)))
            c.commit()
        self.g = FakeGoogle()
        self._saved = (gdocs.services, gdocs.status, gdocs.load_settings)
        gdocs.services = lambda prof: (self.g.docs, self.g.drive)
        gdocs.status = lambda prof: {"connected": True}
        gdocs.load_settings = lambda prof: {"template_doc": "1" * 30, "drive_folder": "2" * 30}

    def tearDown(self):
        gdocs.services, gdocs.status, gdocs.load_settings = self._saved
        self._tmp.cleanup()

    def by_term(self, edits):
        return {e["term"]: e for e in edits}

    def replace_texts(self):
        return [r["replaceAllText"]["replaceText"] for _, reqs in self.g.batches for r in reqs if "replaceAllText" in r]

    def test_proposals_are_plain_substitutions_with_before_and_after(self):
        edits, plan = cvedits.propose(self.prof, self.key)
        by = self.by_term(edits)
        self.assertEqual(by["Docker"]["after"], by["Docker"]["before"] + ", Docker")  # appended to the skills line
        self.assertEqual(by["Docker"]["where"], "Skills: AI")
        self.assertIn("RESTful APIs", by["REST API"]["after"])
        self.assertEqual(by["REST API"]["where"], "Summary")
        self.assertTrue(all(e["state"] == "proposed" and e["id"] for e in edits))
        self.assertEqual(edits, cvedits.propose(self.prof, self.key)[0])  # stable ids

    def test_apply_rebuilds_with_the_edits_and_revert_removes_one(self):
        edits, _ = cvedits.propose(self.prof, self.key)
        by = self.by_term(edits)
        cvedits.set_applied(self.prof, self.key, [by["Docker"]["id"], by["REST API"]["id"]])
        gdocs.build_job_cv(self.prof, self.key)
        texts = self.replace_texts()
        self.assertIn("Python, Gemini, Docker", texts)
        self.assertTrue(any("RESTful APIs" in t for t in texts))
        self.g.batches.clear()
        cvedits.revert(self.prof, self.key, by["Docker"]["id"])
        gdocs.build_job_cv(self.prof, self.key)
        texts = self.replace_texts()
        self.assertNotIn("Python, Gemini, Docker", texts)
        self.assertTrue(any("RESTful APIs" in t for t in texts))
        states = {e["term"]: e["state"] for e in cvedits.propose(self.prof, self.key)[0]}
        self.assertEqual((states["Docker"], states["REST API"]), ("reverted", "applied"))

    def states(self):
        return {e["term"]: e["state"] for e in cvedits.propose(self.prof, self.key)[0]}

    def test_two_edits_on_one_line_are_both_built_and_one_can_be_reverted(self):
        by = self.by_term(cvedits.propose(self.prof, self.key)[0])
        self.assertEqual(by["Docker"]["where"], by["Kubernetes"]["where"])
        cvedits.set_applied(self.prof, self.key, [by["Docker"]["id"], by["Kubernetes"]["id"]])
        gdocs.build_job_cv(self.prof, self.key)
        self.assertTrue({"Python, Gemini, Docker, Kubernetes", "Python, Gemini, Kubernetes, Docker"} & set(self.replace_texts()))
        self.assertEqual((self.states()["Docker"], self.states()["Kubernetes"]), ("applied", "applied"))
        self.g.batches.clear()
        cvedits.revert(self.prof, self.key, by["Docker"]["id"])
        gdocs.build_job_cv(self.prof, self.key)
        self.assertIn("Python, Gemini, Kubernetes", self.replace_texts())

    def test_the_score_is_of_the_cv_as_built(self):
        before = keywords.analyse(self.prof, self.key)["coverage"]["score_now"]
        self.assertEqual(cvedits.auto_apply(self.prof, self.key), 3)
        after = keywords.analyse(self.prof, self.key)
        self.assertGreater(after["coverage"]["score_now"], before)
        self.assertEqual({t["status"] for t in after["terms"]}, {"exact"})

    def test_auto_apply_leaves_reverted_and_optional_edits_alone(self):
        did = self.by_term(cvedits.propose(self.prof, self.key)[0])["Docker"]["id"]
        cvedits.set_applied(self.prof, self.key, [did])
        cvedits.revert(self.prof, self.key, did)
        cvedits.auto_apply(self.prof, self.key)
        self.assertEqual((self.states()["Docker"], self.states()["Kubernetes"]), ("reverted", "applied"))

    def test_an_edit_lost_to_the_old_same_line_clash_is_offered_again(self):
        by = self.by_term(cvedits.propose(self.prof, self.key)[0])
        old = {k: v for k, v in by["Docker"].items() if k != "use"}  # stored before the skill itself was kept
        self.store([dict(old, state="stale", note="x")])
        self.assertEqual(self.states()["Docker"], "proposed")
        self.store([dict(old, state="applied"), dict(by["Kubernetes"], state="applied")])
        gdocs.build_job_cv(self.prof, self.key)
        self.assertIn("Python, Gemini, Docker, Kubernetes", self.replace_texts())

    def test_a_word_another_edit_already_changed_gives_the_true_reason(self):
        line = "React, HTML/CSS"
        mk = lambda to: dict(type="reword", term="React", where="Skills: Web", before=line, after=line.replace("React", to), surface="spec", state="applied", id=to, **{"from": "React", "to": to})
        spec, _, problems = cvedits.apply_to_spec({"skills": {"Web": line}}, None, [mk("ReactJS"), mk("Preact")])
        self.assertEqual(spec["skills"]["Web"], "ReactJS, HTML/CSS")
        self.assertEqual(problems["Preact"][0], "failed")
        self.assertIn("React", problems["Preact"][1])

    def test_swap_changes_the_word_that_stands_alone_and_nothing_else(self):
        self.assertEqual(cvedits._swap("Tailwind CSS, HTML/CSS", "CSS", "CSS3"), "Tailwind CSS, HTML/CSS3")
        self.assertEqual(cvedits._swap("OpenAI, Gemini, OpenAI Agent Tool", "OpenAI", "OpenAI API"), "OpenAI API, Gemini, OpenAI Agent Tool")
        self.assertEqual(cvedits._swap("Built React.js pages", "React", "React.js"), "Built React.js pages")

    def test_old_stored_rewords_are_read_from_their_lines(self):
        self.assertEqual(cvedits._change(dict(type="reword", before="HTML/CSS, PgSql, Git", after="HTML/CSS, PostgreSQL, Git")), ("PgSql", "PostgreSQL"))
        self.assertEqual(cvedits._change(dict(type="add", before="Git, AWS.", after="Git, AWS, Docker.")), ("", "Docker"))

    def test_a_new_skill_goes_on_the_line_of_its_profile_group(self):
        lines = {"AI": "Python, Gemini", "DevOps": "Git"}
        self.assertEqual(cvedits._category(skills.load_vocab(), lines, "Gemma", [dict(kind="skill", text="Gemma", group="DevOps")]), ("DevOps", True))
        self.assertEqual(cvedits._category(skills.load_vocab(), lines, "Agile", [dict(kind="skill", text="Agile", group="Management")]), ("DevOps", False))

    def store(self, edits):
        with db.session(self.prof) as c:
            c.execute("UPDATE applications SET cv_edits=?", (json.dumps(edits),))
            c.commit()

    def test_edit_made_from_old_text_goes_stale_instead_of_overwriting_new_text(self):
        edits, _ = cvedits.propose(self.prof, self.key)
        rid = self.by_term(edits)["REST API"]["id"]
        cvedits.set_applied(self.prof, self.key, [rid])
        with db.session(self.prof) as c:  # the application text is written again
            c.execute("UPDATE applications SET cv_spec=?", (json.dumps(dict(CV, summary="A different summary written later, for hiring data work.")),))
            c.commit()
        stored = json.loads(self.app()["cv_edits"])
        gdocs.build_job_cv(self.prof, self.key)
        self.assertNotIn("A different summary written later, for hiring data work.".replace("later", "X"), self.replace_texts())
        self.assertEqual(json.loads(self.app()["cv_edits"])[0]["state"], "stale")
        self.assertEqual(len(stored), 1)

    def test_bullet_edit_not_found_in_the_doc_is_marked_failed_not_applied(self):
        e = dict(type="reword", term="REST API", level="must", where="Project: Alpha", before="not a line in the doc at all", after="x", surface="doc", state="applied")
        e["id"] = cvedits._eid(e)
        with db.session(self.prof) as c:
            c.execute("UPDATE applications SET cv_edits=?", (json.dumps([e]),))
            c.commit()
        gdocs.build_job_cv(self.prof, self.key)
        got = json.loads(self.app()["cv_edits"])[0]
        self.assertEqual(got["state"], "failed")
        self.assertIn("not found", got["note"])

    def test_bullet_edit_of_a_project_that_was_removed_from_the_copy_is_marked_failed(self):
        line = "OpenAI, Gemini"  # in the base Doc, but replaced nowhere in the copy
        self.g.not_in_copy = line
        e = dict(type="reword", term="OpenAI", level="must", where="Project: Beta", before=line, after="OpenAI API, Gemini", surface="doc", state="applied", id="b1", **{"from": "OpenAI", "to": "OpenAI API"})
        self.store([e])
        gdocs.build_job_cv(self.prof, self.key)
        got = json.loads(self.app()["cv_edits"])[0]
        self.assertEqual(got["state"], "failed")
        self.assertIn("project is not on this CV", got["note"])

    def test_no_application_text_means_no_proposals(self):
        with db.session(self.prof) as c:
            c.execute("UPDATE applications SET cv_spec=''")
            c.commit()
        self.assertEqual(cvedits.propose(self.prof, self.key), (None, None))

    def app(self):
        with db.session(self.prof) as c:
            return dict(c.execute("SELECT * FROM applications").fetchone())


if __name__ == "__main__":
    unittest.main()
