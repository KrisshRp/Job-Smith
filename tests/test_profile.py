"""Profile validation and saving."""
import json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import profile  # noqa: E402

BASE = {"start_date": "2020-10", "summary": " Hi ", "skills": [{"name": "Python", "level": 4}], "projects": [{"name": "A"}],
        "custom_key": {"keep": 1}}


class ProfileTests(unittest.TestCase):
    def test_clean_trims_normalises_and_keeps_unknown_keys(self):
        p = profile.clean(dict(BASE, skills=[{"name": " Python ", "level": "4", "x": 1}, {"name": "python"}, {"name": ""}],
                               projects=[{"name": "A", "bullets": "one\n\n two ", "tech_stack": "py, js"}]))
        self.assertEqual(p["summary"], "Hi")
        self.assertEqual(p["skills"], [{"name": "Python", "group": "", "level": 4, "x": 1}])  # duplicate and empty dropped
        self.assertEqual(p["projects"][0]["bullets"], ["one", "two"])
        self.assertEqual(p["custom_key"], {"keep": 1})
        self.assertEqual(p["contact"], {"email": "", "phone": ""})

    def test_a_project_story_is_kept_trimmed_and_dropped_when_empty(self):
        p = profile.clean(dict(BASE, projects=[{"name": "A", "story": {"problem": " slow ", "hard": "  "}}, {"name": "B", "story": {"problem": ""}}]))
        self.assertEqual(p["projects"][0]["story"], {"problem": "slow"})
        self.assertNotIn("story", p["projects"][1])

    def test_old_ten_point_levels_become_five_point(self):
        p = profile.clean(dict(BASE, skills=[{"name": "A", "level": 9}, {"name": "B", "level": 6}, {"name": "C", "level": 7}, {"name": "D"}]))
        self.assertEqual([s["level"] for s in p["skills"]], [5, 3, 4, None])

    def test_rejects_bad_input(self):
        for bad, msg in [(dict(BASE, start_date="2020"), "start_date"), (dict(BASE, skills=[{"name": "X", "level": 0}]), "level"),
                         (dict(BASE, links=[{"url": "javascript:alert(1)"}]), "http"),
                         (dict(BASE, projects=[{"name": "A"}, {"name": "a"}]), "same name"), (dict(BASE, skills="nope"), "list")]:
            with self.assertRaises(ValueError, msg=msg):
                profile.clean(bad)

    def test_save_backs_up_and_merges_over_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "profile.json"
            f.write_text(json.dumps(dict(BASE, secret_note="keep me")), encoding="utf-8")
            new = profile.save(tmp, {"start_date": "2021-01", "summary": "New"})
            self.assertEqual(new["secret_note"], "keep me")  # editor does not know this key; it survives
            self.assertEqual(json.loads((Path(tmp) / "profile.json.bak").read_text(encoding="utf-8"))["start_date"], "2020-10")
            self.assertEqual(profile.load(tmp)["start_date"], "2021-01")


if __name__ == "__main__":
    unittest.main()
