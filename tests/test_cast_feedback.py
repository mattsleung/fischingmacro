import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cast_feedback import adjusted_lead, append_history, classify_result


class CastFeedbackTests(unittest.TestCase):
    def test_classifies_clear_labels_and_rejects_unknown(self):
        self.assertEqual(classify_result("Perfect!"), "Perfect")
        self.assertEqual(classify_result("Amazing!"), "Amazing")
        self.assertEqual(classify_result("Great!"), "Great")
        self.assertEqual(classify_result("Good!"), "Good")
        self.assertEqual(classify_result("Fine."), "Fine")
        self.assertEqual(classify_result("Meh.."), "Meh")
        self.assertEqual(classify_result("Mert."), "Meh")
        self.assertIsNone(classify_result("potatoes and monkeys"))

    def test_adjusts_only_from_recognized_feedback(self):
        self.assertEqual(adjusted_lead(25, None, None, 1), (25, 1))
        self.assertEqual(adjusted_lead(25, "Amazing", None, 1), (30, 1))
        self.assertEqual(adjusted_lead(30, "Good", "Amazing", 1), (25, -1))
        self.assertEqual(adjusted_lead(25, "Perfect", "Amazing", 1), (25, 1))
        self.assertEqual(adjusted_lead(25, "Amazing", "Perfect", 1), (25, 1))

    def test_history_records_data(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "history.jsonl"
            append_history(path, {"result": "Good", "hold_ms": 612})
            self.assertEqual(json.loads(path.read_text()),
                             {"hold_ms": 612, "result": "Good"})


if __name__ == "__main__":
    unittest.main()
