"""Verify storage and cache behavior using temporary SQLite databases."""

import concurrent.futures
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import storage
from server import Telemetry


class KilnRegressions(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.database = Path(scratch.name) / "kiln.sqlite3"
        self.initial = storage.seed(self.database)

    def observation(self, sequence, temperature=149.5):
        return ("K03", "regression-firing", sequence, "2026-11-26T00:00:00.000Z",
                "heating", temperature)

    def test_concurrent_writers_store_one_copy(self):
        ready = threading.Barrier(2, timeout=5)

        def write():
            ready.wait()
            return storage.ingest(self.database, [self.observation(1)])

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(write) for _ in range(2)]
            receipts = sorted((r["accepted"], r["duplicates"]) for r in (job.result() for job in jobs))
        self.assertEqual(receipts, [(0, 1), (1, 0)])
        self.assertEqual(storage.status(self.database)["revision"], self.initial["revision"] + 1)
        self.assertEqual(len(storage.series(self.database, "K03", "regression-firing")["points"]), 1)

    def test_conflict_rolls_back_earlier_rows_and_revision(self):
        storage.ingest(self.database, [self.observation(1)])
        before = storage.status(self.database)
        with self.assertRaises(storage.Conflict):
            storage.ingest(self.database, [self.observation(2), self.observation(1, 150.0)])
        self.assertEqual(storage.status(self.database), before)
        points = storage.series(self.database, "K03", "regression-firing")["points"]
        self.assertEqual([(p["sequence"], p["temperature_c"]) for p in points], [(1, 149.5)])
        retry = storage.ingest(self.database, [self.observation(2)])
        self.assertEqual((retry["accepted"], retry["duplicates"]), (1, 0))

    def test_both_cached_collectors_refresh_after_commit(self):
        collectors = [Telemetry(self.database, label, 30, b"unused")
                      for label in ("test-collector-1", "test-collector-2")]
        for collector in collectors:
            self.assertEqual(collector.get_summary()[1], "MISS")
            self.assertEqual(collector.get_summary()[1], "HIT")

        storage.ingest(self.database, [self.observation(1)])
        for collector in collectors:
            body, decision = collector.get_summary()
            self.assertEqual(decision, "MISS")
            self.assertEqual(collector.metrics()["origin_reads"], 2)
            result = json.loads(body)
            self.assertEqual(result["reading_count"], self.initial["reading_count"] + 1)
            self.assertEqual(result["revision"], self.initial["revision"] + 1)
            self.assertEqual(collector.get_summary()[1], "HIT")


if __name__ == "__main__":
    unittest.main()
