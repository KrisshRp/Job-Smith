"""Keyword planner and edit checker (deterministic)."""
import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import keywords, skills  # noqa: E402

VOCAB = skills.load_vocab()
PROFILE = {"summary": "Backend developer", "title": "Backend Developer",
           "skills": [{"name": "Python", "level": 4}, {"name": "Docker", "level": 3}, {"name": "PostgreSQL", "level": 4}],
           "experience": [{"title": "Developer", "org": "Acme", "bullets": ["Built REST APIs with Node.js for internal tools."]}],
           "projects": [{"name": "Scout", "tech_stack": ["Python", "SQLite"], "bullets": ["Scraper in Python storing data in SQLite, deployed with Docker."]},
                        {"name": "Cache Lab", "tech_stack": ["Redis"], "bullets": ["Added Redis caching to cut response time."]}]}
DOMAINS = {"backend": {"skills": {"Languages": "Python, JavaScript", "Databases": "PgSql, SQLite"}, "keep_projects": ["Scout"]}}
SPEC = {"domain": "backend", "headline": "Backend Developer - Python, Node.js", "summary": "Backend developer building APIs.", "keep_projects": ["Scout"]}
JD = ("Requirements:\nMust have: Node.js, PostgreSQL, Docker, Redis, Laravel.\nNice to have: Kubernetes, Python.\n")


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.p = keywords.plan(PROFILE, JD, SPEC, DOMAINS, VOCAB)
        self.st = {t["term"]: t["status"] for t in self.p["terms"]}

    def test_every_posting_term_gets_one_honest_status(self):
        self.assertEqual(self.st["Node.js"], "exact")          # the CV headline already says Node.js
        self.assertEqual(self.st["PostgreSQL"], "reword")      # CV says PgSql
        self.assertEqual(self.st["Docker"], "exact")          # the kept Scout bullet already says Docker
        self.assertEqual(self.st["Redis"], "add")              # in project Cache Lab, which this CV leaves out
        self.assertEqual(self.st["Laravel"], "gap")            # not in the profile: never added
        self.assertEqual(self.st["Kubernetes"], "close")        # you have Docker: close, never claimed

    def test_edits_only_use_profile_evidenced_terms_and_name_the_source(self):
        by = {e["term"]: e for e in self.p["edits"]}
        self.assertEqual((by["PostgreSQL"]["from"], by["PostgreSQL"]["to"], by["PostgreSQL"]["where"]), ("PgSql", "PostgreSQL", "Skills: Databases"))
        self.assertEqual(by["Redis"]["keep_project"], "Cache Lab")
        self.assertTrue(all(e["evidence"] for e in self.p["edits"] if e["type"] == "add"))
        self.assertNotIn("Laravel", by)
        self.assertNotIn("Kubernetes", by)

    def test_coverage_counts_and_bounds(self):
        c = self.p["coverage"]
        self.assertEqual(c["must_total"], 5)
        self.assertLessEqual(c["score_now"], c["score_after"])
        self.assertEqual(sum(c["by_status"].values()), len(self.p["terms"]))
        self.assertLess(c["score_after"], 100)  # Laravel stays a gap

    def test_an_unrelated_tool_grouped_by_the_vocabulary_is_not_written_onto_the_cv(self):
        self.assertFalse(keywords.same_entity("Apache", "Nginx"))
        for a, b in [("HTML5", "HTML"), ("NodeJS", "Node.js"), ("AI agents", "Agentic AI"), ("REST API development", "REST API"), ("Express.js", "Express"), ("PgSql", "PostgreSQL")]:
            self.assertTrue(keywords.same_entity(a, b), (a, b))


    def status(self, cv_line, jd_word):
        prof = dict(PROFILE, skills=[{"name": s} for s in cv_line.split(", ")], projects=[], experience=[])
        p = keywords.plan(prof, f"Requirements:\nMust have: {jd_word}.\n", {"domain": "x", "headline": "", "summary": ""}, {"x": {"skills": {"Skills": cv_line}}}, VOCAB)
        return p["terms"][0]["status"], [(e.get("from"), e.get("to")) for e in p["edits"]]

    def test_a_swap_never_changes_the_meaning(self):
        for cv, jd in [("CNN", "Deep Learning"), ("Transformers", "Hugging Face"), ("Schema Design", "Data Modeling"), ("Git", "GitHub")]:
            self.assertEqual(self.status(cv, jd)[1], [], (cv, jd))
        self.assertEqual(self.status("GenAI", "Generative AI"), ("reword", [("GenAI", "Generative AI")]))

    def test_words_already_on_the_cv_are_not_swapped_and_case_is_proper(self):
        self.assertEqual(self.status("REST APIs", "REST API"), ("exact", []))
        self.assertEqual(self.status("HTML5", "html"), ("exact", []))
        self.assertEqual(self.status("PgSql", "postgresql"), ("reword", [("PgSql", "PostgreSQL")]))
        self.assertEqual(self.status("Express", "expressjs"), ("reword", [("Express", "Express.js")]))


class CheckEditTests(unittest.TestCase):
    ORIG = "Built REST APIs with Node.js for internal tools used by the support team."

    def test_a_light_reword_with_an_allowed_skill_passes(self):
        self.assertEqual(keywords.check_edit(self.ORIG, "Built REST APIs with Node.js and PostgreSQL for internal tools used by the support team.", VOCAB, {"PostgreSQL", "REST API"}), [])

    def test_a_digit_in_a_skill_name_is_not_a_new_number(self):
        self.assertEqual(keywords.check_edit("React, Node.js, Django, HTML, Git", "React, Node.js, Django, HTML5, Git", VOCAB, {"HTML"}), [])

    def test_new_numbers_new_skills_and_heavy_changes_are_rejected(self):
        c = keywords.check_edit
        self.assertTrue(any("numbers" in x for x in c(self.ORIG, self.ORIG.replace("tools", "10 tools"), VOCAB, set())))
        self.assertTrue(any("not allowed" in x for x in c(self.ORIG, self.ORIG + " Used Kubernetes.", VOCAB, {"PostgreSQL"})))
        self.assertTrue(c(self.ORIG, "Led a team that shipped a payments platform for banks worldwide in record time.", VOCAB, set()))
        self.assertTrue(c(self.ORIG, "", VOCAB, set()))


if __name__ == "__main__":
    unittest.main()
