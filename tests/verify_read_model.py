"""Check the incremental read model against the original query and backup format."""

import concurrent.futures
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import storage


def original_kilns(connection):
    return [dict(row) for row in connection.execute("""
        WITH ranked AS (
            SELECT *, ROW_NUMBER() OVER (
                        PARTITION BY kiln_id ORDER BY observed_at DESC, firing_id DESC, sequence DESC
                      ) AS position,
                   MAX(temperature_c) OVER (PARTITION BY kiln_id) AS peak_c,
                   COUNT(*) OVER (PARTITION BY kiln_id) AS reading_count
              FROM readings
         )
         SELECT kiln_id, firing_id, sequence, observed_at, phase, temperature_c, peak_c, reading_count
           FROM ranked WHERE position = 1 ORDER BY kiln_id
    """)]


class ReadModelTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.db = self.root / "kiln.sqlite3"
        storage.seed(self.db)

    def legacy(self):
        with closing(storage.connect(self.db, "rw")) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DROP TRIGGER readings_insert_summary")
            conn.execute("DROP TABLE kiln_summary")
            conn.execute("DROP INDEX readings_curve_time")

    def assert_original_summary(self, db):
        with closing(storage.connect(db, "ro")) as conn:
            expected = original_kilns(conn)
        self.assertEqual(storage.summary(db)["kilns"], expected)
        self.assertEqual(storage.summary(db)["reading_count"], sum(k["reading_count"] for k in expected))

    def test_concurrent_legacy_backfill_preserves_rows_and_revision(self):
        self.legacy()
        before = storage.status(self.db)
        barrier = threading.Barrier(2, timeout=5)

        def prepare():
            barrier.wait()
            storage.prepare(self.db)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            migrations = [pool.submit(prepare) for _ in range(2)]
            for migration in migrations:
                migration.result()
        self.assertEqual(storage.status(self.db), before)
        self.assert_original_summary(self.db)

    def test_late_data_ties_duplicate_and_conflict_preserve_projection(self):
        latest = "2099-12-01T01:00:00.000000Z"
        earlier = "2000-01-01T01:00:00.000000Z"
        rows = [
            ("K03", "a-run", 1, latest, "heating", 210.0),
            ("K03", "b-run", 1, latest, "heating", 310.0),
            ("K03", "b-run", 2, latest, "holding", 320.0),
            ("K03", "a-run", 4, earlier, "cooling", 1500.0),
        ]
        storage.ingest(self.db, rows[:1])
        storage.ingest(self.db, list(reversed(rows[1:])))
        before = storage.summary(self.db)
        self.assert_original_summary(self.db)
        kiln = next(k for k in before["kilns"] if k["kiln_id"] == "K03")
        self.assertEqual((kiln["firing_id"], kiln["sequence"], kiln["peak_c"]), ("b-run", 2, 1500.0))
        duplicate = storage.ingest(self.db, rows)
        self.assertEqual((duplicate["accepted"], duplicate["duplicates"]), (0, 4))
        with self.assertRaises(storage.Conflict):
            storage.ingest(self.db, [("K03", "b-run", 4, latest, "holding", 500.0),
                                     (*rows[2][:-1], 400.0)])
        self.assertEqual(storage.summary(self.db), before)

    def test_legacy_and_current_backups_restore_consistent_models(self):
        for schema in ("legacy", "current"):
            with self.subTest(schema=schema):
                if schema == "legacy":
                    self.legacy()
                else:
                    storage.prepare(self.db)
                snapshot = self.root / f"{schema}-backup.sqlite3"
                restored = self.root / f"{schema}-restored.sqlite3"
                storage.copy_snapshot(self.db, snapshot, restore=False)
                storage.copy_snapshot(snapshot, restored, restore=True)
                storage.prepare(restored)
                self.assertEqual(storage.status(restored), storage.status(self.db))
                self.assert_original_summary(restored)


if __name__ == "__main__":
    unittest.main()
