"""Stage 12 housekeeping: no duplicate score rows, entity clean-up, backups and the CSV export."""
import csv, io, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import backup, db, store  # noqa: E402


def job(title="Dev & Co", company="Acme"):
    return dict(title=title, company=company, location="Pune", url="http://x", source="t", date="2026-11-01", desc="python")


class HousekeepingTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.prof = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def _job(self, c, title="Dev & Co", company="Acme"):
        rec = job(title, company)
        key = (title + company)[:10].replace(" ", "_")
        store.upsert_job(c, rec, key)
        return key

    def test_rescoring_replaces_the_row_of_the_same_model(self):
        with db.session(self.prof) as c:
            k = self._job(c)
            for s in (50, 60, 70):
                store.add_score(c, k, "det-v1", "deterministic", s, 1, 1, 1)
            store.add_score(c, k, "ai-seed", "ai-seed", 40, 1, 1, 1)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM scores").fetchone()[0], 2)
            self.assertEqual(c.execute("SELECT score FROM scores WHERE model_version='det-v1'").fetchone()[0], 70)

    def test_tidy_drops_old_duplicates_and_unescapes_titles(self):
        with db.session(self.prof) as c:
            k = self._job(c, title="R&amp;D Engineer")
            jid = c.execute("SELECT id FROM jobs WHERE key=?", (k,)).fetchone()["id"]
            for s in (10, 20, 30):  # raw inserts, as older versions left them
                c.execute("INSERT INTO scores (job_id, model_version, source, score) VALUES (?, 'det-v1', 'deterministic', ?)", (jid, s))
            removed, fixed = store.tidy(c)
            self.assertEqual((removed, fixed), (2, 1))
            self.assertEqual(c.execute("SELECT score FROM scores").fetchone()[0], 30)
            self.assertEqual(c.execute("SELECT title FROM jobs").fetchone()[0], "R&D Engineer")
            self.assertEqual(store.tidy(c), (0, 0))

    def test_backup_copies_data_and_keeps_only_the_newest(self):
        with db.session(self.prof) as c:
            self._job(c)
            c.commit()
        for i in range(4):
            (self.prof / "backups").mkdir(exist_ok=True)
            (self.prof / "backups" / f"jobs-2020010{i}-000000.db").write_bytes(b"x")
        p = backup.make(self.prof, keep=3)
        self.assertEqual(len(backup.list_backups(self.prof)), 3)
        self.assertEqual(backup.list_backups(self.prof)[0], p)
        import sqlite3
        self.assertEqual(sqlite3.connect(p).execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)
        self.assertIsNone(backup.daily(self.prof))  # one per day

    def test_export_has_a_row_per_job(self):
        with db.session(self.prof) as c:
            k = self._job(c)
            store.add_score(c, k, "det-v1", "deterministic", 77, 1, 1, 1)
            store.set_mark(c, k, "apply")
            c.commit()
        rows = list(csv.DictReader(io.StringIO(backup.export_csv(self.prof))))
        self.assertEqual((len(rows), rows[0]["score"], rows[0]["decision"]), (1, "77", "like"))


if __name__ == "__main__":
    unittest.main()
