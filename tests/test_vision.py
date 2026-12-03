import json
import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from vision import ReelReading, Vision, should_hold_reel


class VisionTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((ROOT / "config.json").read_text())
        self.vision = Vision.__new__(Vision)
        self.vision.cfg = self.config
        self.vision.origin_x = 0
        self.vision.origin_y = 0
        self.vision.screen_w = 400
        self.vision.screen_h = 400

    def test_shake_ring_on_different_backgrounds(self):
        self.config["shake"]["region"] = {"x": 0, "y": 0, "w": 1, "h": 1}
        for background in ((40, 30, 45), (20, 80, 120)):
            with self.subTest(background=background):
                frame = np.full((400, 400, 3), background, dtype=np.uint8)
                cv2.circle(frame, (230, 150), 65, (255, 210, 90), 14)
                # A colored rectangle should not be treated as the prompt.
                cv2.rectangle(frame, (10, 10), (70, 45), (255, 210, 90), -1)
                self.vision.grab = lambda region: frame
                point = self.vision.find_shake_click()
                self.assertIsNotNone(point)
                self.assertLessEqual(abs(point[0] - 230), 2)
                self.assertLessEqual(abs(point[1] - 150), 2)

    def test_solid_colored_patch_is_not_shake_prompt(self):
        self.config["shake"]["region"] = {"x": 0, "y": 0, "w": 1, "h": 1}
        frame = np.zeros((400, 400, 3), dtype=np.uint8)
        cv2.circle(frame, (200, 200), 65, (255, 210, 90), -1)
        self.vision.grab = lambda region: frame
        self.assertIsNone(self.vision.find_shake_click())

    def test_reel_tracks_distinct_markers(self):
        self.config["reel"]["region"] = {"x": 0, "y": 0, "w": 1, "h": 1}
        frame = np.full((400, 400, 3), (85, 75, 90), dtype=np.uint8)
        cv2.rectangle(frame, (40, 300), (360, 326), (29, 27, 34), -1)
        cv2.rectangle(frame, (125, 301), (245, 325), (238, 238, 238), -1)
        cv2.rectangle(frame, (195, 290), (201, 332), (79, 65, 57), -1)
        self.vision.grab = lambda region: frame
        reading = self.vision.read_reel()
        self.assertTrue(reading.valid)
        self.assertAlmostEqual(reading.control_x, 185, delta=2)
        self.assertAlmostEqual(reading.target_x, 198, delta=2)

    def test_reel_rejects_missing_marker(self):
        self.config["reel"]["region"] = {"x": 0, "y": 0, "w": 1, "h": 1}
        frame = np.zeros((400, 400, 3), dtype=np.uint8)
        cv2.rectangle(frame, (125, 301), (245, 325), (238, 238, 238), -1)
        self.vision.grab = lambda region: frame
        reading = self.vision.read_reel()
        self.assertFalse(reading.valid)
        self.assertIsNone(reading.target_x)

    def test_reel_rejects_screen_without_control_bar(self):
        frame = np.full((400, 400, 3), (85, 75, 90), dtype=np.uint8)
        cv2.rectangle(frame, (195, 290), (201, 332), (79, 65, 57), -1)
        self.vision.grab = lambda region: frame
        reading = self.vision.read_reel()
        self.assertFalse(reading.valid)
        self.assertIsNone(reading.control_x)

    def test_reel_control_direction_and_deadzone(self):
        self.assertTrue(should_hold_reel(ReelReading(80, 20, 0, 100), 0.04, 0.5))
        self.assertFalse(should_hold_reel(ReelReading(20, 80, 0, 100), 0.04, 0.5))
        self.assertTrue(should_hold_reel(ReelReading(52, 50, 0, 100), 0.04, 0.5))
        self.assertFalse(should_hold_reel(ReelReading(52, 50, 0, 100), 0.04, 0.4))
        with self.assertRaises(ValueError):
            should_hold_reel(ReelReading(None, 50, 0, 100), 0.04, 0.5)


if __name__ == "__main__":
    unittest.main()
