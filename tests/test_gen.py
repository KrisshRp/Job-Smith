"""Generate lane: queueing, prompt composition, validation, retry with feedback, failure, hashes. No AI is called."""
import json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).parent))
from core import ai, db, gen, learn, pipeline  # noqa: E402
from test_core import PROFILE, TARGETS, make_profile, rec  # noqa: E402

PROFILE_FULL = dict(PROFILE, summary="Python developer", skills=[{"name": "Python", "level": 4}, {"name": "Django", "level": 4}],
                    projects=[{"name": "Trail Log", "bullets": ["Built a scraper in Python"]},
                              {"name": "CRM", "bullets": ["Django CRM"]}], experience=[], education=[])
DOMAINS = {"domains": {"backend": {"label": "Backend", "headline": "Backend Engineer"},
                       "fullstack": {"label": "Full stack", "headline": "Full Stack"}}}
LETTER = ("Hello,\n\n" + "I build Python and Django services and have done so for six years. " * 6 +
          "\n\n" + "At Trail Log I built a Python scraper that collects postings from many boards each day. " * 2 +
          "\n\nI would welcome a short call.\nRegards,")
EMAIL = {"subject": "Python Developer, 6 years Django", "body": "Hello, " + "I build Python and Django services for a living. " * 6 +
         "My CV is attached.\nRegards,"}


def good(with_email=True):
    return {"cv": {"domain": "backend", "headline": "Python Developer - Python, Django", "keep_projects": ["Trail Log"],
                   "summary": "Python developer who builds Django services and scrapers for hiring data, with six years of work."},
            "cover_letter": LETTER, "email": EMAIL if with_email else None}


class SignTests(unittest.TestCase):
    def test_name_replaces_whatever_follows_regards(self):
        self.assertEqual(gen.sign("Hi.\nRegards,\nSomeone Else", "Ann Lee"), "Hi.\n\nRegards,\nAnn Lee")
        self.assertEqual(gen.sign("Hi.\nregards,", "Ann Lee"), "Hi.\n\nRegards,\nAnn Lee")
        self.assertEqual(gen.sign("Hi.", "Ann Lee"), "Hi.\n\nRegards,\nAnn Lee")
        self.assertEqual(gen.sign("Hi.\nRegards,\nX", ""), "Hi.\n\nRegards,")


class GenTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.prof = make_profile(self._tmp.name)
        (self.prof / "profile.json").write_text(json.dumps(PROFILE_FULL), encoding="utf-8")
        (self.prof / "cv_domains.json").write_text(json.dumps(DOMAINS), encoding="utf-8")
        recs = [rec("Python Developer", "Acme", contact="hr@acme.com", desc="Python Django required. 3-5 years experience."),
                rec("Django Developer", "Beta", desc="Python Django required. 3-5 years experience.")]
        with db.session(self.prof) as c:
            pipeline.ingest_records(c, recs, TARGETS, log=lambda *_: None)
        pipeline.gate(self.prof, TARGETS, log=lambda *_: None)
        pipeline.score_all(self.prof, log=lambda *_: None)
        with db.session(self.prof) as c:
            self.k_email = c.execute("SELECT key FROM jobs WHERE company='Acme'").fetchone()[0]
            self.k_plain = c.execute("SELECT key FROM jobs WHERE company='Beta'").fetchone()[0]

    def tearDown(self):
        self._tmp.cleanup()

    def app(self, key):
        with db.session(self.prof) as c:
            return dict(c.execute("SELECT a.* FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.key=?", (key,)).fetchone())

    def test_like_queues_one_task_and_undo_drops_it(self):
        learn.swipe(self.prof, self.k_email, "like")
        learn.swipe(self.prof, self.k_email, "like")  # twice: still one task
        self.assertEqual(len(gen.status(self.prof)["queue"]), 1)
        learn.undo(self.prof)
        self.assertEqual(gen.status(self.prof)["queue"], [])
        self.assertEqual(gen.status(self.prof)["items"], [])
        learn.swipe(self.prof, self.k_plain, "dislike")
        self.assertEqual(gen.status(self.prof)["queue"], [])

    def test_stretch_like_is_watchlist_not_generation(self):
        with db.session(self.prof) as c:
            c.execute("UPDATE jobs SET gate='stretch' WHERE key=?", (self.k_plain,))
            c.commit()
        learn.swipe(self.prof, self.k_plain, "like")
        self.assertEqual(gen.status(self.prof)["queue"], [])

    def test_success_stores_text_spec_provider_and_prompt_hashes(self):
        tid = gen.enqueue(self.prof, self.k_email)
        calls = []
        ok = gen.run_task(self.prof, tid, call=lambda *a, **k: (calls.append(a[0]) or good(), "agy"))
        a = self.app(self.k_email)
        self.assertTrue(ok)
        self.assertEqual((a["status"], a["provider"], a["email_subject"]), ("ready", "agy", EMAIL["subject"]))
        self.assertEqual(json.loads(a["cv_spec"])["domain"], "backend")
        self.assertEqual(set(json.loads(a["prompt_hashes"])), set(gen.FILES))
        self.assertEqual(len(calls), 1)  # one AI call per job
        self.assertIn("untrusted", calls[0])
        self.assertIn("hr@acme.com" if False else "Python Developer", calls[0])

    def test_no_contact_means_email_null(self):
        tid = gen.enqueue(self.prof, self.k_plain)
        self.assertTrue(gen.run_task(self.prof, tid, call=lambda *a, **k: (good(with_email=False), "codex")))
        a = self.app(self.k_plain)
        self.assertEqual((a["email_subject"], a["email_body"], a["provider"]), ("", "", "codex"))

    def test_bad_output_rejected_then_retried_with_feedback(self):
        bad = good()
        bad["cover_letter"] = LETTER + "\nI also know Kubernetes and Rust, and 15 years of Go."
        seen = []

        def fake(text, sch, want=None, **kw):
            seen.append(text)
            return (bad if len(seen) == 1 else good()), "agy"
        tid = gen.enqueue(self.prof, self.k_email)
        self.assertTrue(gen.run_task(self.prof, tid, call=fake))
        self.assertEqual(len(seen), 2)
        self.assertIn("YOUR PREVIOUS ANSWER WAS REJECTED", seen[1])
        self.assertIn("Kubernetes", seen[1])
        self.assertIn("15", seen[1])

    def test_two_bad_answers_fail_with_reason_and_retry_requeues(self):
        bad = good()
        bad["cv"]["keep_projects"] = ["Made Up Project"]
        tid = gen.enqueue(self.prof, self.k_email)
        self.assertFalse(gen.run_task(self.prof, tid, call=lambda *a, **k: (bad, "agy")))
        a = self.app(self.k_email)
        self.assertEqual(a["status"], "failed")
        self.assertIn("keep_projects", a["error"])
        self.assertTrue(gen.retry(self.prof, self.k_email))
        self.assertEqual(self.app(self.k_email)["status"], "queued")

    def test_only_projects_in_the_base_cv_can_be_picked(self):
        cfg = dict(DOMAINS, template={"projects": ["Trail Log"]})
        self.assertEqual(gen.cv_projects(PROFILE_FULL, cfg), ["Trail Log"])
        self.assertEqual(gen.cv_projects(PROFILE_FULL, DOMAINS), ["Trail Log", "CRM"])
        (self.prof / "cv_domains.json").write_text(json.dumps(cfg), encoding="utf-8")
        bad, texts = good(), []
        bad["cv"]["keep_projects"] = ["CRM"]
        self.assertFalse(gen.run_task(self.prof, gen.enqueue(self.prof, self.k_email), call=lambda t, *a, **k: (texts.append(t) or bad, "agy")))
        self.assertIn("keep_projects", self.app(self.k_email)["error"])
        self.assertIn("\n- Trail Log\n", texts[0].split("cv.keep_projects (the others")[1] + "\n")

    def test_safe_suggestions_are_applied_before_the_first_cv_build(self):
        (self.prof / "cv_domains.json").write_text(json.dumps({"domains": {"backend": {"label": "B", "skills": {"Backend": "Flask"}}}}), encoding="utf-8")
        (self.prof / "profile.json").write_text(json.dumps(dict(PROFILE_FULL, skills=[{"name": "Python"}, {"name": "Django", "group": "Backend"}])), encoding="utf-8")
        out, seen = good(), []
        out["cv"].update(headline="Backend Developer", summary="Developer who builds services and scrapers for hiring data, with six years of work.", keep_projects=["Trail Log"])
        build = lambda prof, key: seen.append([(e["term"], e["state"]) for e in json.loads(self.app(key)["cv_edits"])])
        self.assertTrue(gen.run_task(self.prof, gen.enqueue(self.prof, self.k_email), call=lambda *a, **k: (out, "agy"), cv=build))
        self.assertIn(("Django", "applied"), seen[0])

    def test_provider_failure_marks_failed(self):
        def boom(*a, **k):
            raise ai.AIError("agy: timed out; codex: exit 1")
        tid = gen.enqueue(self.prof, self.k_email)
        self.assertFalse(gen.run_task(self.prof, tid, call=boom))
        self.assertIn("timed out", self.app(self.k_email)["error"])

    def test_profile_prompt_override_changes_hash(self):
        base = gen.prompt_hashes(gen.load_prompts(self.prof))
        (self.prof / "prompts").mkdir()
        (self.prof / "prompts" / "tone.md").write_text("<!-- version: 2 -->\nVery formal.", encoding="utf-8")
        new = gen.prompt_hashes(gen.load_prompts(self.prof))
        self.assertNotEqual(base["tone"], new["tone"])
        self.assertEqual(base["system"], new["system"])

    def test_claude_provider_is_haiku_only_with_no_tools(self):
        calls, orig, model = [], ai._run, ai.cfg._v["CLAUDE_MODEL"]
        ai._run = lambda cmd, tmp, timeout, stdin=None: (calls.append((cmd, stdin)) or
                                                          (0, json.dumps({"structured_output": {"cover_letter": json.dumps({"cover_letter": "hi"})}}), ""))
        try:
            out, name = ai.run("the prompt", {"type": "object"}, want="cover_letter", providers=["claude"])
            self.assertEqual((out, name), ({"cover_letter": "hi"}, "claude"))  # nested JSON text is unwrapped
            cmd, stdin = calls[0]
            self.assertEqual(stdin, "the prompt")
            self.assertEqual(cmd[cmd.index("--model") + 1], "claude-haiku-5-5")
            self.assertEqual(cmd[cmd.index("--tools") + 1], "")
            ai.cfg._v["CLAUDE_MODEL"] = "claude-sonnet-5-5"
            with self.assertRaises(ai.AIError):
                ai.run("x", {}, providers=["claude"])
            self.assertEqual(len(calls), 1)  # a non-Haiku model never reaches the CLI
        finally:
            ai._run, ai.cfg._v["CLAUDE_MODEL"] = orig, model

    def test_unknown_provider_rejected_and_extract_json_handles_wrappers(self):
        with self.assertRaises(ai.AIError):
            ai.run("x", {}, providers=["gpt"])
        inner = json.dumps({"cover_letter": "hi"})
        self.assertEqual(ai.extract_json(json.dumps({"result": inner}), "cover_letter"), {"cover_letter": "hi"})
        self.assertEqual(ai.extract_json("```json\n" + inner + "\n```", "cover_letter"), {"cover_letter": "hi"})
        self.assertEqual(ai.extract_json(json.dumps({"structured_output": {"cover_letter": "z"}}), "cover_letter"), {"cover_letter": "z"})
        self.assertIsNone(ai.extract_json("no json here", "cover_letter"))


if __name__ == "__main__":
    unittest.main()
