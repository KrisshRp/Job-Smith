"""Swipe deck, undo, learning from swipes, vocabulary proposals. No network."""
import json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).parent))
from core import db, learn, pipeline, store  # noqa: E402
from test_core import PROFILE, TARGETS, make_profile, rec  # noqa: E402

GOOD = "Python Django REST APIs required. 3-5 years experience. Apply by email hr@x.com"
BAD = "Java Spring Kafka required. 3-5 years experience."


class LearnTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.prof = make_profile(self._tmp.name)
        (self.prof / "profile.json").write_text(json.dumps(dict(PROFILE, summary="Python developer",
            skills=[{"name": "Python", "level": 4}, {"name": "Django", "level": 4}])), encoding="utf-8")
        recs = [rec(f"Python Developer {i}", f"Co{i}", desc=GOOD + f" Uses ZorbKit" if i < 6 else GOOD) for i in range(12)]
        recs += [rec(f"Java Engineer {i}", f"Corp{i}", desc=BAD) for i in range(12)]
        with db.session(self.prof) as c:
            pipeline.ingest_records(c, recs, TARGETS, log=lambda *_: None)
        pipeline.gate(self.prof, TARGETS, log=lambda *_: None)
        pipeline.score_all(self.prof, log=lambda *_: None)

    def tearDown(self):
        self._tmp.cleanup()

    def keys(self, word):
        with db.session(self.prof) as c:
            return [r["key"] for r in c.execute("SELECT key FROM jobs WHERE title LIKE ?", (f"%{word}%",))]

    def test_swipe_persists_hides_card_and_undo(self):
        k = learn.deck(self.prof)["cards"][0]["key"]
        learn.swipe(self.prof, k, "like")
        self.assertNotIn(k, [c["key"] for c in learn.deck(self.prof)["cards"]])
        self.assertEqual(learn.undo(self.prof), k)
        self.assertIn(k, [c["key"] for c in learn.deck(self.prof, limit=100)["cards"]])
        self.assertIsNone(learn.undo(self.prof))
        with self.assertRaises(ValueError):
            learn.swipe(self.prof, k, "maybe")

    def test_deck_order_best_first(self):
        cards = learn.deck(self.prof, limit=100)["cards"]
        self.assertTrue(len(cards) >= 20)
        self.assertGreaterEqual(cards[0]["score"], cards[1]["score"])

    def test_retrain_after_enough_swipes_and_new_version_scores(self):
        py, jv = self.keys("Python"), self.keys("Java")
        out = []
        for k in py[:10]:
            out.append(learn.swipe(self.prof, k, "like"))
        for k in jv[:9]:
            out.append(learn.swipe(self.prof, k, "dislike"))
        self.assertTrue(all(o is None for o in out))  # 19 swipes: below the 20 minimum
        self.assertEqual(learn.learn_status(self.prof)["next_in"], 1)
        r = learn.swipe(self.prof, jv[9], "dislike")  # swipe 20
        self.assertEqual(r["version"], "swipe-v1")
        self.assertEqual(r["n"], 20)
        st = learn.learn_status(self.prof)
        self.assertEqual((st["model"], st["trained_on"], st["next_in"]), ("swipe-v1", 20, 10))
        with db.session(self.prof) as c:
            self.assertGreater(c.execute("SELECT COUNT(*) FROM scores WHERE model_version='swipe-v1'").fetchone()[0], 0)
            w = json.loads(c.execute("SELECT weights FROM model_versions WHERE version='swipe-v1'").fetchone()[0])["w"]
        self.assertGreaterEqual(w["friction"], 0.4)  # floors hold
        self.assertIsNone(learn.swipe(self.prof, jv[10], "dislike"))  # next retrain only after 10 more

    def test_danger_swipes_do_not_train_and_do_count_as_watchlist(self):
        with db.session(self.prof) as c:
            jid = c.execute("SELECT key FROM jobs LIMIT 1").fetchone()[0]
            c.execute("UPDATE jobs SET gate='stretch' WHERE key=?", (jid,))
            c.commit()
        learn.swipe(self.prof, jid, "like")
        self.assertEqual(learn.learn_status(self.prof)["swipes"], 0)
        self.assertEqual(learn.deck(self.prof)["watchlist"], 1)

    def test_vocab_proposals_accept_and_reject(self):
        terms = {t["term"]: t["jobs_seen"] for t in learn.propose(self.prof)}
        self.assertEqual(terms.get("ZorbKit"), 6)
        self.assertNotIn("Python", terms)
        learn.decide_term(self.prof, "ZorbKit", "accepted")
        v = json.loads((self.prof / "vocab.json").read_text(encoding="utf-8"))
        self.assertIn("ZorbKit", v)
        self.assertNotIn("ZorbKit", [t["term"] for t in learn.propose(self.prof)])
        for t in learn.propose(self.prof):
            learn.decide_term(self.prof, t["term"], "rejected")
        self.assertEqual(learn.propose(self.prof), [])  # rejected terms do not return


if __name__ == "__main__":
    unittest.main()
