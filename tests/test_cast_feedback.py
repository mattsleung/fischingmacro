import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cast_feedback import adjusted_guess, append_history, classify_result


class CastFeedbackTests(unittest.TestCase):
    def test_classifies_clear_labels_and_rejects_unknown(self):
        self.assertEqual(classify_result("Perfect!"), "Perfect")
        self.assertEqual(classify_result("Good!"), "Good")
        self.assertEqual(classify_result("Fine."), "Fine")
        self.assertEqual(classify_result("Meh.."), "Meh")
        self.assertEqual(classify_result("Mert."), "Meh")
        self.assertIsNone(classify_result("potatoes and monkeys"))

    def test_adjusts_only_from_recognized_feedback(self):
        self.assertEqual(adjusted_guess(.97, 1, None, None, -1), (.97, 1, -1))
        self.assertEqual(adjusted_guess(.97, 1, "Fine", None, -1), (.97, 2, -1))
        self.assertEqual(adjusted_guess(.97, 2, "Good", "Fine", -1), (.98, 2, 1))
        self.assertEqual(adjusted_guess(.96, 2, "Meh", "Good", -1), (.97, 1, 1))
        self.assertEqual(adjusted_guess(.995, 2, "Meh", "Fine", -1),
                         (.985, 1, -1))
        self.assertEqual(adjusted_guess(.97, 1, "Perfect", "Good", -1), (.97, 1, -1))

    def test_history_records_data(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "history.jsonl"
            append_history(path, {"result": "Good", "hold_ms": 612})
            self.assertEqual(json.loads(path.read_text()),
                             {"hold_ms": 612, "result": "Good"})


if __name__ == "__main__":
    unittest.main()
