import json
import math
import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from vision import ReelController, ReelReading, Vision, should_hold_reel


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

    def test_dark_shake_prompt_from_new_game_theme(self):
        self.config["shake"]["region"] = {"x": 0, "y": 0, "w": 1, "h": 1}
        frame = np.full((400, 400, 3), (130, 110, 100), dtype=np.uint8)
        cv2.circle(frame, (230, 255), 33, (50, 55, 65), -1)
        cv2.circle(frame, (230, 255), 31, (170, 175, 180), 1)
        cv2.putText(frame, "SHAKE", (205, 260), cv2.FONT_HERSHEY_SIMPLEX,
                    .3, (225, 225, 225), 1)
        self.vision.grab = lambda region: frame
        point = self.vision.find_shake_click()
        self.assertIsNotNone(point)
        self.assertAlmostEqual(point[0], 230, delta=2)
        self.assertAlmostEqual(point[1], 255, delta=2)

    def test_cast_meter_tip_requires_green_cap_and_dark_body(self):
        self.config["cast"]["meter_region"] = {"x": 0, "y": 0, "w": 1, "h": 1}
        self.config["cast"]["meter_bottom_y_frac"] = .65
        frame = np.full((400, 400, 3), (200, 190, 180), dtype=np.uint8)
        cv2.rectangle(frame, (225, 105), (235, 260), (80, 75, 90), -1)
        cv2.rectangle(frame, (226, 210), (234, 260), (235, 235, 235), -1)
        cv2.rectangle(frame, (225, 95), (235, 105), (80, 170, 80), -1)
        self.vision.grab = lambda region: frame
        self.assertEqual(self.vision.read_cast_meter_tip(), 95)
        self.assertAlmostEqual(self.vision.read_cast_meter_fill(), .33, delta=.05)
        cv2.rectangle(frame, (226, 106), (234, 260), (195, 195, 195), -1)
        self.assertEqual(self.vision.read_cast_meter_fill(), 1.0)

    def test_cast_meter_accepts_slightly_tinted_white_fill(self):
        self.config["cast"]["meter_region"] = {"x": 0, "y": 0, "w": 1, "h": 1}
        frame = np.full((400, 400, 3), (100, 90, 80), dtype=np.uint8)
        cv2.rectangle(frame, (225, 105), (235, 260), (80, 75, 90), -1)
        tint = cv2.cvtColor(np.uint8([[[20, 35, 220]]]),
                            cv2.COLOR_HSV2BGR)[0, 0]
        cv2.rectangle(frame, (226, 210), (234, 260), tuple(map(int, tint)), -1)
        cv2.rectangle(frame, (225, 95), (235, 105), (80, 170, 80), -1)
        self.vision.grab = lambda region: frame
        self.assertAlmostEqual(self.vision.read_cast_meter_fill(), .33, delta=.05)

    def test_plain_dark_circle_is_not_shake_prompt(self):
        self.config["shake"]["region"] = {"x": 0, "y": 0, "w": 1, "h": 1}
        frame = np.full((400, 400, 3), 150, dtype=np.uint8)
        cv2.circle(frame, (230, 255), 33, (50, 55, 65), -1)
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
        self.assertTrue(reading.on_fish)

    def test_reel_tracks_dark_control_zone_after_white_zone(self):
        self.config["reel"]["region"] = {"x": 0, "y": 0, "w": 1, "h": 1}
        frame = np.full((400, 400, 3), (85, 75, 90), dtype=np.uint8)
        cv2.rectangle(frame, (125, 301), (245, 325), (238, 238, 238), -1)
        cv2.rectangle(frame, (195, 290), (201, 332), (79, 65, 57), -1)
        self.vision.grab = lambda region: frame
        self.assertTrue(self.vision.read_reel().valid)
        cv2.rectangle(frame, (125, 301), (245, 325), (37, 41, 74), -1)
        cv2.rectangle(frame, (270, 300), (390, 329), (37, 41, 74), -1)
        self.vision.grab = lambda region: frame
        reading = self.vision.read_reel()
        self.assertTrue(reading.valid)
        self.assertAlmostEqual(reading.control_x, 185, delta=2)
        self.assertFalse(reading.on_fish)

    def test_missed_fish_requires_full_hold_toward_fish(self):
        self.config["reel"]["region"] = {"x": 0, "y": 0, "w": 1, "h": 1}
        frame = np.full((400, 400, 3), (85, 75, 90), dtype=np.uint8)
        cv2.rectangle(frame, (40, 300), (360, 326), (26, 22, 27), -1)
        cv2.rectangle(frame, (70, 301), (190, 325), (37, 41, 74), -1)
        cv2.rectangle(frame, (325, 290), (331, 332), (79, 65, 57), -1)
        self.vision.grab = lambda region: frame
        reading = self.vision.read_reel()
        self.assertTrue(reading.valid)
        self.assertFalse(reading.on_fish)
        self.assertAlmostEqual(reading.control_x, 130, delta=2)
        self.assertAlmostEqual(reading.target_x, 328, delta=2)
        self.assertTrue(ReelController().decide(reading, 0.0))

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

    def test_reel_controller_anticipates_motion_and_pulses_at_center(self):
        controller = ReelController(.01, .5)
        self.assertTrue(controller.decide(ReelReading(60, 40, 0, 100), 0.0))
        # Keep full speed while far away even when already moving right.
        self.assertTrue(controller.decide(ReelReading(60, 53, 0, 100), .06))
        # Near the target, reverse early when the bar is still moving right.
        self.assertFalse(controller.decide(ReelReading(60, 61, 0, 100), .12))
        controller.reset()
        self.assertTrue(controller.decide(ReelReading(50, 50, 0, 100), 1.0))
        self.assertFalse(controller.decide(ReelReading(50, 50, 0, 100), 1.05))
        self.assertTrue(controller.decide(ReelReading(50, 50, 0, 100), 1.09))

    def test_reel_controller_stays_nearer_moving_fish_in_simple_model(self):
        def mean_distance(control):
            position = 400.0
            distances = []
            for step in range(500):
                now = step * .01
                fish = 400 + 70 * math.sin(now * .8)
                reading = ReelReading(fish, position, 0, 800)
                held = control(reading, now)
                position += (180 if held else -180) * .01
                distances.append(abs(fish - position))
            return sum(distances) / len(distances)

        old = mean_distance(lambda reading, now: should_hold_reel(reading, .04, .5))
        controller = ReelController(.01, .5)
        improved = mean_distance(controller.decide)
        self.assertLess(improved, old * .6)

    def test_reel_controller_learns_unequal_left_and_right_speeds(self):
        controller = ReelController()
        position = 400.0
        for step in range(500):
            held = controller.decide(ReelReading(400, position, 0, 800),
                                     step * .01)
            position += (100 if held else -300) * .01
        self.assertAlmostEqual(controller.right_speed, 100, delta=2)
        self.assertAlmostEqual(controller.left_speed, 300, delta=2)
        self.assertLess(abs(position - 400), 20)


if __name__ == "__main__":
    unittest.main()
