"""Tests for the deterministic scorer (N2): vocabulary, numeric helpers, features, model storage, batch scoring.
No network and no AI: one test blocks sockets while scoring to prove it.
Run: .venv\\Scripts\\python -m unittest discover -s tests -v
"""
import json, math, random, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import db, fit, pipeline, rules, scorer, skills, store  # noqa: E402

TARGETS = {"title_include": ["developer", "engineer"], "title_exclude": ["intern"], "locations": ["india"],
           "years_tolerance": 1, "min_band_floor": None,
           "families": {"backend": ["backend", "python developer"], "fullstack": ["full stack", "node.js"]}}
PROFILE = {"start_date": "2020-10", "summary": "Python and Node.js engineer building REST APIs with MongoDB and Docker.",
           "skills": [{"name": "Python"}, {"name": "Node.js"}, {"name": "Express.js"}, {"name": "MongoDB"}, {"name": "Docker"},
                      {"name": "REST API Development"}, {"name": "Selenium"}],
           "experience": [{"title": "Developer", "bullets": ["Built FastAPI services with PostgreSQL."]}],
           "projects": [{"name": "Tool", "bullets": ["React dashboard."], "tech_stack": ["Fastify"]}]}
VOCAB = skills.load_vocab()


class VocabTests(unittest.TestCase):
    def test_whole_word_longest_match(self):
        got = [c for c, _ in VOCAB.mentions("We use JavaScript, Java, C++, C#, .NET Core and golang with k8s")]
        self.assertEqual(got, ["JavaScript", "Java", "C++", "C#", ".NET", "Go", "Kubernetes"])
        self.assertEqual([c for c, _ in VOCAB.mentions("rest of the team will go home")], [])  # plain words are not skills

    def test_must_vs_nice_by_section_and_inline_cue(self):
        jd = ("Requirements:\n* Python and Django\n* Docker\nGood to have:\n* React, Kubernetes\n"
              "Responsibilities\n* Build APIs. Knowledge of Terraform is a plus. Redis experience.")
        must, nice = VOCAB.split_must_nice(jd)
        self.assertTrue({"Python", "Django", "Docker"} <= set(must))
        self.assertTrue({"React", "Kubernetes", "Terraform"} <= set(nice))
        self.assertFalse(set(must) & set(nice))

    def test_profile_skills_include_implied_and_text_mentions(self):
        have = skills.profile_skills(PROFILE, VOCAB)
        self.assertTrue({"Python", "Node.js", "JavaScript", "SQL", "PostgreSQL", "FastAPI", "React", "Fastify"} <= have)
        self.assertNotIn("Java", have)

    def test_credit_for_close_substitute(self):
        have = {"Selenium"}
        self.assertEqual(VOCAB.credit("Selenium", have), 1.0)
        self.assertEqual(VOCAB.credit("Playwright", have), 0.5)
        self.assertEqual(VOCAB.credit("Java", have), 0.0)
        self.assertLess(VOCAB.weight("Agile"), VOCAB.weight("Python"))

    def test_user_vocab_extends(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "vocab.json").write_text(json.dumps({"Zig": ["ziglang"]}), encoding="utf-8")
            v = skills.load_vocab(tmp)
            self.assertEqual([c for c, _ in v.mentions("we write ziglang")], ["Zig"])


class FitTests(unittest.TestCase):
    def test_ridge_recovers_weights(self):
        rnd = random.Random(1)
        true = [2.0, -1.0, 0.5]
        X = [[rnd.random(), rnd.random(), 1.0] for _ in range(200)]
        y = [r[0] * true[0] + r[1] * true[1] + true[2] for r in X]
        w = fit.ridge(X, y, lam=1e-6)
        for a, b in zip(w, true):
            self.assertAlmostEqual(a, b, places=3)

    def test_ridge_shrinks_toward_prior(self):
        X = [[1.0, 1.0], [0.0, 1.0]]
        w_free = fit.ridge(X, [5.0, 0.0], lam=0.0001, prior=[0.0, 0.0])
        w_prior = fit.ridge(X, [5.0, 0.0], lam=1000.0, prior=[1.0, 0.0])
        self.assertGreater(w_free[0], 4.0)
        self.assertLess(abs(w_prior[0] - 1.0), abs(w_free[0] - 1.0))

    def test_spearman_overlap_sigmoid(self):
        self.assertAlmostEqual(fit.spearman([1, 2, 3, 4], [10, 20, 30, 40]), 1.0)
        self.assertAlmostEqual(fit.spearman([1, 2, 3, 4], [4, 3, 2, 1]), -1.0)
        self.assertAlmostEqual(fit.spearman([1, 1, 2], [1, 1, 2]), 1.0)  # ties
        self.assertEqual(fit.top_overlap([9, 8, 1, 0], [9, 1, 8, 0], k=2), 0.5)
        self.assertAlmostEqual(fit.sigmoid(0), 0.5)
        self.assertTrue(math.isfinite(fit.logit(0.0)) and math.isfinite(fit.logit(1.0)))

    def test_kfold_is_out_of_fold_and_deterministic(self):
        rnd = random.Random(2)
        X = [[rnd.random(), 1.0] for _ in range(40)]
        y = [3 * r[0] for r in X]
        a = fit.kfold_predict(X, y, 0.01, 5)
        self.assertEqual(a, fit.kfold_predict(X, y, 0.01, 5))
        self.assertLess(max(abs(p - t) for p, t in zip(a, y)), 0.1)


class FeatureTests(unittest.TestCase):
    def setUp(self):
        self.ctx = scorer.build_context(PROFILE, TARGETS, ["python django rest api", "java spring banking"], VOCAB)
        self.model = dict(scorer.PRIOR)

    def job(self, **kw):
        return dict(title="Python Developer", location="India", job_type="", exp_raw="", contact="", apply_url="", fresh="new", **kw)

    def test_years_fit_curve(self):
        f = lambda lo, hi=None: scorer.years_fit(lo, hi, 6.0)
        self.assertEqual((f(3), f(6), f(7), f(8), f(12)), (1.0, 1.0, 0.8, 0.5, 0.0))
        self.assertEqual(f(None), 0.7)
        self.assertLessEqual(f(1, 2), 0.6)  # band far below your level

    def test_seniority_and_title_fit(self):
        self.assertEqual([scorer.seniority(t) for t in ("Principal Engineer", "Lead Developer", "Junior Developer", "Developer")],
                         [-1.0, -0.4, -0.3, 0.0])
        self.assertEqual(scorer.title_fit("Python Developer", TARGETS), 1.0)
        self.assertEqual(scorer.title_fit("QA Developer", TARGETS), 0.5)   # only the generic include word
        self.assertEqual(scorer.title_fit("Chef", TARGETS), 0.1)

    def test_friction_signals(self):
        base = self.job()
        self.assertEqual(scorer.friction(base, "plain posting"), 0.0)
        self.assertGreater(scorer.friction(dict(base, contact="hr@x.test"), ""), scorer.friction(dict(base, apply_url="https://x"), ""))
        self.assertLess(scorer.friction(base, "Work from office only. Immediate joiner."), 0.0)
        self.assertLess(scorer.friction(dict(base, job_type="contract"), ""), 0.0)

    def test_relevant_job_outranks_irrelevant_one(self):
        good = scorer.score_job(self.job(), "Requirements: Python, Node.js, REST APIs, MongoDB, Docker. 3-5 years experience.", self.ctx, self.model)
        bad = scorer.score_job(dict(self.job(), title="Java Developer"), "Requirements: Java, Spring Boot, Oracle, COBOL. 10+ years experience.", self.ctx, self.model)
        self.assertGreater(good["score"], bad["score"] + 30)
        self.assertGreater(good["skills"], bad["skills"])
        self.assertIn("Python", good["matched"])
        self.assertIn("Java", bad["missing"])
        self.assertIn("Matched", good["why"])

    def test_no_posting_text_is_flagged_not_crashed(self):
        r = scorer.score_job(self.job(), "", self.ctx, self.model)
        self.assertIn("No posting text", r["why"])
        self.assertTrue(0 <= r["score"] <= 100)

    def test_floors_and_bias_refit(self):
        X = [[0.5] * 8 + [1.0] for _ in range(10)]
        y = [0.0] * 10
        w = [1.0] * 5 + [-1.0, -1.0, 1.0] + [0.0]       # friction and fresh start below their floors
        cw = scorer.constrain(w, X, y)
        names = scorer.FEATURES
        self.assertGreaterEqual(cw[names.index("friction")], scorer.FLOORS["friction"])
        self.assertGreaterEqual(cw[names.index("fresh")], scorer.FLOORS["fresh"])
        pred = fit.predict(X, cw)
        self.assertAlmostEqual(sum(pred) / len(pred), 0.0, places=6)  # bias re-fit keeps calibration


class ScoreAllTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.prof = Path(self._tmp.name)
        (self.prof / "profile.json").write_text(json.dumps(PROFILE), encoding="utf-8")
        (self.prof / "targets.json").write_text(json.dumps(TARGETS), encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def add_jobs(self, n, seed_ai=0):
        rnd = random.Random(3)
        pool = ["Python", "Node.js", "Docker", "MongoDB", "Java", "Spring Boot", "Angular", "Kubernetes", "COBOL"]
        with db.session(self.prof) as conn:
            for i in range(n):
                jd = "Requirements: " + ", ".join(rnd.sample(pool, 4)) + f". {rnd.randint(1, 9)}-{rnd.randint(9, 12)} years experience."
                key = rules.make_key(f"Developer {i}", f"Co{i}")
                conn.execute("INSERT INTO jobs (key,title,company,location,jd_text,fresh,gate) VALUES (?,?,?,?,?,?,?)",
                             (key, f"Developer {i}", f"Co{i}", "India", jd, "new", "pass"))
                if i < seed_ai:
                    store.add_score(conn, key, "ai-seed", "ai-seed", rnd.randint(5, 95), 50, 50, 50)
            conn.commit()

    def test_scores_stored_with_version_and_skip_on_rerun(self):
        self.add_jobs(5)
        a = pipeline.score_all(self.prof, log=lambda *_: None)
        self.assertEqual((a["scored"], a["model"]), (5, "det-prior"))
        self.assertEqual(pipeline.score_all(self.prof, log=lambda *_: None)["scored"], 0)
        self.assertEqual(pipeline.score_all(self.prof, redo=True, log=lambda *_: None)["scored"], 5)
        with db.session(self.prof) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(DISTINCT source) FROM scores").fetchone()[0], 1)
            self.assertEqual(store.all_jobs(conn)[0]["model_version"], "det-prior")

    def test_scoring_makes_no_network_calls_and_is_fast_for_500_jobs(self):
        self.add_jobs(500)
        with mock.patch("socket.socket", side_effect=RuntimeError("network used")), \
                mock.patch("subprocess.Popen", side_effect=RuntimeError("process spawned")):
            t0 = time.time()
            res = pipeline.score_all(self.prof, log=lambda *_: None)
        self.assertEqual(res["scored"], 500)
        self.assertLess(time.time() - t0, 5.0)

    def test_stored_model_is_used_after_backtest_fit(self):
        self.add_jobs(40, seed_ai=40)
        res = pipeline.backtest(self.prof, save=True, log=lambda *_: None)
        self.assertEqual(res["metrics"]["version"], "det-v1")
        self.assertTrue(all(res["model"]["w"][f] >= v for f, v in scorer.FLOORS.items()))
        with db.session(self.prof) as conn:
            self.assertEqual(scorer.load_model(conn)["version"], "det-v1")
        self.assertEqual(pipeline.score_all(self.prof, log=lambda *_: None)["model"], "det-v1")

    def test_backtest_needs_enough_seed_scores(self):
        self.add_jobs(10, seed_ai=10)
        with self.assertRaises(ValueError):
            pipeline.backtest(self.prof, log=lambda *_: None)

    def test_explain_job(self):
        self.add_jobs(1)
        key = rules.make_key("Developer 0", "Co0")
        res = pipeline.explain_job(self.prof, key)
        self.assertEqual(set(res["contributions"]), set(scorer.FEATURES))
        with self.assertRaises(KeyError):
            pipeline.explain_job(self.prof, "nope")


if __name__ == "__main__":
    unittest.main()
