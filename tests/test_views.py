"""Read models behind the redesigned UI: jobs paging, job detail, requirement badges, home, applications, bulk like, unmark."""
import json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).parent))
from core import db, gen, learn, pipeline, views  # noqa: E402
from test_core import PROFILE, TARGETS, make_profile, rec  # noqa: E402

PROFILE_FULL = dict(PROFILE, summary="Python developer", skills=[{"name": "Python", "level": 4}, {"name": "Django", "level": 4}],
                    projects=[{"name": "A", "bullets": ["x"]}], experience=[], education=[])
JD = "Python and Django required. Kubernetes is a plus. 8-10 years experience. Remote friendly."


class ViewTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.prof = make_profile(self._tmp.name)
        (self.prof / "profile.json").write_text(json.dumps(PROFILE_FULL), encoding="utf-8")
        recs = [rec(f"Python Developer {i}", f"Co{i}", desc="Python Django required. 3-5 years experience.") for i in range(30)]
        recs.append(rec("Python Developer Lead", "Senior Co", desc=JD))
        with db.session(self.prof) as c:
            pipeline.ingest_records(c, recs, TARGETS, log=lambda *_: None)
        pipeline.gate(self.prof, TARGETS, log=lambda *_: None)
        pipeline.score_all(self.prof, log=lambda *_: None)

    def tearDown(self):
        self._tmp.cleanup()

    def test_jobs_page_paginates_filters_and_counts(self):
        a = views.jobs_page(self.prof, "apply", size=10)
        self.assertEqual((len(a["rows"]), a["page"]), (10, 1))
        self.assertGreater(a["pages"], 1)
        last = views.jobs_page(self.prof, "apply", size=10, page=99)
        self.assertEqual(last["page"], last["pages"])  # page is clamped
        s = views.jobs_page(self.prof, "apply", q="co7", size=100)
        self.assertTrue(s["total"] >= 1 and all("co7" in (r["company"] + r["title"]).lower() for r in s["rows"]))
        self.assertEqual(a["counts"]["liked"], 0)
        self.assertNotIn("why", a["rows"][0])  # the table carries no long text

    def test_swiped_jobs_leave_working_tabs_and_show_in_liked_and_skipped(self):
        rows = views.jobs_page(self.prof, "apply", size=100)["rows"]
        learn.swipe(self.prof, rows[0]["key"], "like")
        learn.swipe(self.prof, rows[1]["key"], "dislike")
        after = views.jobs_page(self.prof, "apply", size=100)
        self.assertEqual(after["total"], len(rows) - 2)
        self.assertEqual([r["key"] for r in views.jobs_page(self.prof, "liked")["rows"]], [rows[0]["key"]])
        self.assertEqual(views.jobs_page(self.prof, "liked")["rows"][0]["app"], "queued")
        self.assertEqual([r["key"] for r in views.jobs_page(self.prof, "skipped")["rows"]], [rows[1]["key"]])
        learn.unmark(self.prof, rows[0]["key"])  # undo like: back in the list, generation dropped
        self.assertEqual(views.jobs_page(self.prof, "liked")["total"], 0)
        self.assertEqual(gen.status(self.prof)["queue"], [])

    def test_requirements_badges(self):
        with db.session(self.prof) as c:
            key = c.execute("SELECT key FROM jobs WHERE title='Python Developer Lead'").fetchone()[0]
        d = views.job_detail(self.prof, key)
        r = d["job"]["req"]
        self.assertEqual((r["years_lo"], r["years_hi"], r["years_state"]), (8, 10, "over"))  # you have about 6
        self.assertEqual(r["mode"], "remote")
        states = {c["name"]: c["state"] for c in r["must"] + r["nice"]}
        self.assertEqual(states.get("Python"), "have")
        self.assertEqual(states.get("Kubernetes"), "missing")
        self.assertIn("Kubernetes", [c["name"] for c in r["nice"]])
        self.assertIn("Python and Django", d["job"]["jd"])
        self.assertIsNone(d["app"])

    def test_applied_at_is_stamped_cleared_and_counted_per_day(self):
        k = views.jobs_page(self.prof, "apply", size=100)["rows"][0]["key"]
        learn.swipe(self.prof, k, "like")
        with db.session(self.prof) as c:
            from core import store
            store.set_mark(c, k, "applied"); c.commit()
            at = c.execute("SELECT applied_at FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.key=?", (k,)).fetchone()[0]
        self.assertTrue(at.startswith(__import__("datetime").date.today().isoformat()))
        h = views.home(self.prof)
        self.assertEqual(h["perday"][-1][1:3], [1, 1])  # shortlisted today, applied today
        self.assertEqual(h["perday"][-1][3], round(1 / 7, 1))  # 7-day average of applied
        self.assertEqual((h["stats"]["week"], h["stats"]["prev_week"]), (1, 0))
        self.assertEqual(set(h["counts"]), {"ready", "swipe", "failed"})
        learn.unmark(self.prof, k)
        self.assertEqual(views.home(self.prof)["perday"][-1][2], 0)

    def test_focus_list_is_the_full_missing_skill_list(self):
        full = views.focus_list(self.prof)
        self.assertTrue(all(len(x) == 2 and x[1] >= 1 for x in full))
        self.assertEqual([x[1] for x in full], sorted((x[1] for x in full), reverse=True))
        self.assertGreaterEqual(len(full), len(views.home(self.prof)["focus"]))

    def test_marking_a_job_dead_hides_it_everywhere_and_reopen_brings_it_back(self):
        from core import store
        k = views.home(self.prof)["picks"][0]["key"]

        learn.swipe(self.prof, k, "like")
        self.assertEqual(len(gen.status(self.prof)["queue"]), 1)
        with db.session(self.prof) as c:
            store.set_dead(c, k, True); c.commit()
        gen.drop_queued(self.prof, k)
        self.assertEqual(gen.status(self.prof)["queue"], [])
        d = views.job_detail(self.prof, k)
        self.assertTrue(d["job"]["dead"])
        self.assertEqual(d["job"]["fresh"], "maybe-dead")
        with db.session(self.prof) as c:
            store.set_dead(c, k, False); c.commit()
        self.assertFalse(views.job_detail(self.prof, k)["job"]["dead"])
        k2 = views.home(self.prof)["picks"][0]["key"]
        with db.session(self.prof) as c:
            store.set_dead(c, k2, True); c.commit()
        self.assertNotIn(k2, [p["key"] for p in views.home(self.prof)["picks"]])
        self.assertIn(k2, [r["key"] for r in views.jobs_page(self.prof, "dead")["rows"]])  # an unswiped dead job is listed as may-be-dead
        self.assertNotIn(k2, [r["key"] for r in views.deck(self.prof)["cards"]])

    def test_job_rows_carry_work_mode(self):
        with db.session(self.prof) as c:
            c.execute("UPDATE jobs SET jd_text = 'Hybrid role, 3 days in office. ' || jd_text WHERE title='Python Developer Lead'")
            c.commit()
        rows = views.jobs_page(self.prof, "danger", size=100, weak=True)["rows"]
        lead = [r for r in rows if r["title"] == "Python Developer Lead"]
        self.assertTrue(lead and lead[0]["mode"] in ("hybrid", "remote"))  # JD also says "remote friendly"
        self.assertTrue(all("mode" in r for r in rows))

    def test_deck_cards_carry_requirements(self):
        d = views.deck(self.prof)
        self.assertTrue(d["cards"] and "years_state" in d["cards"][0]["req"] and d["cards"][0]["req"]["must"])

    def test_bulk_like_is_capped_and_queues_generation(self):
        keys = [r["key"] for r in views.jobs_page(self.prof, "apply", size=100)["rows"]][:15]
        res = learn.swipe_many(self.prof, keys)
        self.assertEqual(res["done"], learn.MAX_BULK)
        self.assertEqual(len(gen.status(self.prof)["queue"]), learn.MAX_BULK)

    def test_tab_counts_follow_the_filters_and_match_the_list(self):
        for kw in (dict(), dict(fresh="3"), dict(q="python"), dict(src="nosuch")):
            counts = views.jobs_page(self.prof, "apply", size=100, **kw)["counts"]
            for tab, n in counts.items():
                self.assertEqual(n, views.jobs_page(self.prof, tab, size=100, **kw)["total"], (kw, tab))
        self.assertEqual(sum(views.jobs_page(self.prof, "apply", src="nosuch")["counts"].values()), 0)

    def test_home_and_apps_summaries(self):
        h = views.home(self.prof)
        self.assertTrue(h["picks"] and h["picks_total"] >= len(h["picks"]))
        self.assertEqual([f[0] for f in h["funnel"]], ["Fetched", "Passed", "Good match", "Liked", "Applied", "Replied"])
        self.assertEqual((len(h["perday"]), len(h["perday"][0])), (14, 4))
        self.assertEqual(len(views.home(self.prof, days=30)["perday"]), 30)
        self.assertEqual(sum(p[2] for p in h["perday"]), 0)
        self.assertEqual(h["next"][0]["kind"], "swipe")
        k = h["picks"][0]["key"]
        learn.swipe(self.prof, k, "like")
        h2 = views.home(self.prof)
        self.assertEqual([x["key"] for x in h2["lanes"]["queued"]], [k])
        a = views.apps_page(self.prof)
        self.assertEqual((a["counts"]["all"], a["counts"]["queue"], a["rows"][0]["status"]), (1, 1, "queued"))
        self.assertEqual(views.apps_page(self.prof, "ready")["rows"], [])
        self.assertEqual((a["total"], a["page"], a["pages"]), (1, 1, 1))

    def test_apps_paging_clamps(self):
        keys = [r["key"] for r in views.jobs_page(self.prof, "apply", size=100)["rows"]][:8]
        for k in keys:
            learn.swipe(self.prof, k, "like")
        p = views.apps_page(self.prof, "all", page=9, size=5)
        self.assertEqual((p["total"], p["pages"], p["page"], len(p["rows"])), (8, 2, 2, 3))


if __name__ == "__main__":
    unittest.main()
