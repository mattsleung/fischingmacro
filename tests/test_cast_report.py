"""Check that the local report counts day starts and streaks accurately."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cast_report import summarize


class CastReportTests(unittest.TestCase):
    def test_counts_results_first_casts_and_current_streak(self):
        records = [
            {"at_utc": "2026-12-01T12:00:00+00:00", "result": "Amazing"},
            {"at_utc": "2026-12-01T13:00:00+00:00", "result": "Perfect"},
            {"at_utc": "2026-12-02T12:00:00+00:00", "result": "Perfect"},
            {"at_utc": "2026-12-02T13:00:00+00:00", "result": "Perfect"},
        ]
        report = summarize(records)
        self.assertEqual(report["total"], 4)
        self.assertEqual(report["counts"]["Perfect"], 3)
        self.assertEqual(report["perfect_first_days"], 1)
        self.assertEqual(report["perfect_streak"], 3)


if __name__ == "__main__":
    unittest.main()
