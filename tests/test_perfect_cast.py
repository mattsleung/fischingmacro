"""The one-shot cast cannot enter the macro's shake or reel stages."""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from perfect_cast import cast_at_meter_target, cast_once


class FakeInput:
    def __init__(self):
        self.actions = []

    def move(self, x, y):
        self.actions.append(("move", x, y))

    def hold_left(self):
        self.actions.append("hold")

    def release_left(self):
        self.actions.append("release")


class PerfectCastTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((ROOT / "config.json").read_text())
        self.monitor = {"left": 100, "top": 200, "width": 1000, "height": 800}

    def test_exactly_one_cast_and_no_other_input(self):
        device = FakeInput()
        delays = []
        cast_once(self.config, device, self.monitor, sleep=delays.append)
        self.assertEqual(device.actions, [("move", 600, 680), "hold", "release"])
        self.assertEqual(delays, [0.35])

    def test_releases_mouse_if_sleep_fails(self):
        device = FakeInput()

        def fail(_):
            raise RuntimeError("interrupted")

        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            cast_once(self.config, device, self.monitor, sleep=fail)
        self.assertEqual(device.actions[-1], "release")

    def test_rejects_unreasonable_hold_time_before_input(self):
        self.config["timings"]["perfect_cast_hold_seconds"] = -1
        device = FakeInput()
        with self.assertRaises(ValueError):
            cast_once(self.config, device, self.monitor)
        self.assertEqual(device.actions, [])

    def test_visual_fill_releases_at_green_target(self):
        device = FakeInput()
        clock = [0.0]
        readings = []
        fills = iter([None, .2, .4, .6, .8, .92, .96, 1.0])

        def read_fill():
            value = next(fills, 1.0)
            readings.append(value)
            return value

        def advance(seconds):
            clock[0] += seconds

        found = cast_at_meter_target(self.config, device, self.monitor,
                                   read_fill,
                                   now=lambda: clock[0], sleep=advance)
        self.assertEqual(found, 1)
        self.assertEqual(readings[-2:], [.96, 1.0])
        self.assertEqual(device.actions, [("move", 600, 680), "hold", "release"])

    def test_visual_peak_timeout_releases_safely(self):
        device = FakeInput()
        clock = [0.0]
        self.config["timings"]["perfect_cast_max_hold_seconds"] = .2

        def advance(seconds):
            clock[0] += seconds

        found = cast_at_meter_target(self.config, device, self.monitor,
                                   lambda: None, now=lambda: clock[0],
                                   sleep=advance)
        self.assertFalse(found)
        self.assertEqual(device.actions[-1], "release")

    def test_second_pass_waits_for_reset_and_next_rise(self):
        device = FakeInput()
        clock = [0.0]
        readings = []
        fills = iter([.2, .5, .9, 1.0, .9, .68, .5, .8, .96, 1.0])

        def read_fill():
            fill = next(fills)
            readings.append(fill)
            return fill

        def advance(seconds):
            clock[0] += seconds

        found = cast_at_meter_target(self.config, device, self.monitor,
                                     read_fill, pass_number=2,
                                     now=lambda: clock[0], sleep=advance)
        self.assertEqual(found, 2)
        self.assertEqual(readings, [.2, .5, .9, 1.0, .9, .68, .5, .8, .96, 1.0])
        self.assertEqual(device.actions[-1], "release")

    def test_near_top_first_pass_waits_for_second_rise(self):
        device = FakeInput()
        clock = [0.0]
        fills = iter([.3, .9, .98, .7, .6, .8, 1.0])
        readings = []

        def read_fill():
            value = next(fills)
            readings.append(value)
            return value

        found = cast_at_meter_target(self.config, device, self.monitor,
                                     read_fill, now=lambda: clock[0],
                                     sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
        self.assertEqual(found, 2)
        self.assertEqual(readings[-1], 1.0)

    def test_never_waits_past_two_missed_passes(self):
        device = FakeInput()
        clock = [0.0]
        fills = iter([.85, .95, .6, .85, .95, .6])
        found = cast_at_meter_target(self.config, device, self.monitor,
                                     lambda: next(fills), pass_number=2,
                                     now=lambda: clock[0],
                                     sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
        self.assertFalse(found)
        self.assertEqual(device.actions[-1], "release")

    def test_falling_fill_does_not_claim_perfect(self):
        device = FakeInput()
        clock = [0.0]
        self.config["timings"]["perfect_cast_max_hold_seconds"] = .2
        fills = iter([.9, .8, .7, .6])

        def advance(seconds):
            clock[0] += seconds

        found = cast_at_meter_target(self.config, device, self.monitor,
                                     lambda: next(fills, None),
                                     now=lambda: clock[0], sleep=advance)
        self.assertFalse(found)


if __name__ == "__main__":
    unittest.main()
