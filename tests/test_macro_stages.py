"""State transitions tested without a screen, keyboard hook, or mouse input."""

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from vision import ReelReading


def load_macro():
    pynput = types.ModuleType("pynput")
    pynput.keyboard = types.SimpleNamespace(Listener=object)
    input_controller = types.ModuleType("input_controller")
    input_controller.InputController = object
    with patch.dict(sys.modules, {"pynput": pynput, "input_controller": input_controller}):
        spec = importlib.util.spec_from_file_location("macro_for_stage_tests", ROOT / "src" / "macro.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class FakeInput:
    def __init__(self):
        self.clicks = []
        self.reel_actions = []
        self.cleaned = False

    def tap(self, x, y, settle=0):
        self.clicks.append((x, y))

    def move(self, x, y):
        self.clicks.append((x, y))

    def cleanup(self):
        self.cleaned = True

    def hold_left(self):
        self.reel_actions.append("hold")

    def release_left(self):
        self.reel_actions.append("release")


class FakeVision:
    def __init__(self, reel_after, prompt=None):
        self.calls = 0
        self.reel_after = reel_after
        self.prompt = prompt

    def read_reel(self):
        self.calls += 1
        if self.calls >= self.reel_after:
            return ReelReading(80, 50, 0, 100)
        return ReelReading(None, None, 0, 100)

    def find_shake_click(self):
        return self.prompt


class FakeReelVision:
    def __init__(self, readings):
        self.readings = iter(readings)

    def read_progress(self):
        return None

    def read_reel(self):
        return next(self.readings)


class StageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.macro_module = load_macro()

    def make_macro(self, vision, timeout=1):
        macro = self.macro_module.FischMacro.__new__(self.macro_module.FischMacro)
        macro.vision = vision
        macro.input = FakeInput()
        macro.cfg = {"shake": {"click_settle_seconds": 0},
                     "hotkeys": {"plaguereaver_toggle": "f7",
                                 "start_stop": "f8", "quit": "f9"}}
        macro._t = {"shake_scan_timeout_seconds": timeout}
        macro._debug = {"print_state": False}
        macro.running = True
        macro.alive = True
        macro.plaguereaver_running = False
        macro._plaguereaver_key_down = False
        macro._start_stop_key_down = False
        macro.state = self.macro_module.State.SHAKE
        return macro

    def test_f7_toggles_plaguereaver_and_ignores_key_repeat(self):
        macro = self.make_macro(FakeVision(reel_after=999))
        key = types.SimpleNamespace(name="f7")
        macro._on_key(key)
        self.assertTrue(macro.plaguereaver_running)
        self.assertFalse(macro.running)
        self.assertEqual(macro.state, self.macro_module.State.IDLE)
        macro._on_key(key)  # held key must not immediately turn the mode off
        self.assertTrue(macro.plaguereaver_running)
        macro._on_release(key)
        macro._on_key(key)
        self.assertFalse(macro.plaguereaver_running)
        self.assertTrue(macro.input.cleaned)

    def test_plaguereaver_cycles_half_second_down_and_up(self):
        macro = self.make_macro(FakeVision(reel_after=999))
        macro.plaguereaver_running = True
        macro.running = False
        clock = [0.0]
        with patch.object(self.macro_module.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(self.macro_module.time, "sleep",
                          side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)):
            macro._do_plaguereaver_cycle()
            macro._do_plaguereaver_cycle()
        self.assertAlmostEqual(clock[0], 2.0, places=6)
        self.assertEqual(macro.input.reel_actions, ["hold", "release", "hold", "release"])
        self.assertEqual(macro.input.clicks, [])

    def test_plaguereaver_sleep_does_not_go_negative_at_deadline(self):
        macro = self.make_macro(FakeVision(reel_after=999))
        macro.plaguereaver_running = True
        clock_readings = iter([0.0, 0.499, 0.501])
        sleeps = []
        with patch.object(self.macro_module.time, "monotonic",
                          side_effect=lambda: next(clock_readings)), \
             patch.object(self.macro_module.time, "sleep",
                          side_effect=lambda seconds: sleeps.append(seconds)):
            macro._sleep_plaguereaver(0.5)
        self.assertEqual(len(sleeps), 1)
        self.assertGreater(sleeps[0], 0)

    def test_full_loop_sleep_does_not_go_negative_at_deadline(self):
        macro = self.make_macro(FakeVision(reel_after=999))
        clock_readings = iter([0.0, 0.499, 0.501])
        sleeps = []
        with patch.object(self.macro_module.time, "time",
                          side_effect=lambda: next(clock_readings)), \
             patch.object(self.macro_module.time, "sleep",
                          side_effect=lambda seconds: sleeps.append(seconds)):
            macro._sleep_interruptible(0.5)
        self.assertEqual(len(sleeps), 1)
        self.assertGreater(sleeps[0], 0)

    def test_run_dispatches_plaguereaver_instead_of_fishing_stages(self):
        macro = self.make_macro(FakeVision(reel_after=999))
        macro.running = False

        class FakeListener:
            def __init__(self, on_press, on_release):
                self.on_press = on_press

            def start(self):
                self.on_press(types.SimpleNamespace(name="f7"))

            def stop(self):
                pass

        with patch.object(self.macro_module.keyboard, "Listener", FakeListener), \
             patch.object(macro, "_print_banner"), \
             patch.object(macro, "_step", side_effect=AssertionError("full loop started")), \
             patch.object(macro, "_do_plaguereaver_cycle", side_effect=macro.shutdown) as cycle:
            macro.run()
        cycle.assert_called_once()

    def test_stopping_plaguereaver_during_hold_releases_mouse(self):
        macro = self.make_macro(FakeVision(reel_after=999))
        key = types.SimpleNamespace(name="f7")
        macro._on_key(key)
        clock = [0.0]

        def stop_on_first_sleep(seconds):
            clock[0] += seconds
            macro._on_release(key)
            macro._on_key(key)

        with patch.object(self.macro_module.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(self.macro_module.time, "sleep", side_effect=stop_on_first_sleep):
            macro._do_plaguereaver_cycle()
        self.assertFalse(macro.plaguereaver_running)
        self.assertEqual(macro.input.reel_actions, ["hold", "release"])

    def test_f8_switches_from_plaguereaver_to_full_loop(self):
        macro = self.make_macro(FakeVision(reel_after=999))
        macro.toggle_plaguereaver()
        macro._on_key(types.SimpleNamespace(name="f8"))
        self.assertFalse(macro.plaguereaver_running)
        self.assertTrue(macro.running)
        self.assertEqual(macro.state, self.macro_module.State.CAST)

    def test_f9_stops_plaguereaver_and_releases_mouse(self):
        macro = self.make_macro(FakeVision(reel_after=999))
        macro.toggle_plaguereaver()
        macro._on_key(types.SimpleNamespace(name="f9"))
        self.assertFalse(macro.alive)
        self.assertFalse(macro.plaguereaver_running)
        self.assertTrue(macro.input.cleaned)

    def test_full_loop_cast_skips_perfect_meter_and_enters_wait(self):
        macro = self.make_macro(FakeVision(reel_after=999))
        macro.vision.frac_to_abs_point = lambda x, y: (50, 60)
        macro.cfg["cast"] = {"click_x_frac": .5, "click_y_frac": .6}
        macro._t["cast_hold_seconds"] = .2
        macro.stats = {"casts": 0}
        macro.alive = True
        macro.state = self.macro_module.State.CAST
        with patch.object(macro, "_sleep_interruptible") as sleep:
            macro._do_cast()
        sleep.assert_called_once_with(.2)
        self.assertEqual(macro.stats["casts"], 1)
        self.assertEqual(macro.input.clicks, [(50, 60)])
        self.assertEqual(macro.input.reel_actions, ["hold", "release"])
        self.assertEqual(macro.state, self.macro_module.State.WAIT_BITE)

    def test_fast_rod_can_skip_shake_and_enter_reel(self):
        macro = self.make_macro(FakeVision(reel_after=1))
        macro._do_shake()
        self.assertEqual(macro.state, self.macro_module.State.REEL)
        self.assertEqual(macro.input.clicks, [])

    def test_partial_reel_markers_end_shake_before_both_are_visible(self):
        class AppearingReel:
            def __init__(self):
                self.readings = iter([
                    ReelReading(None, None, 0, 100),
                    ReelReading(None, 60, 0, 100),
                    ReelReading(80, None, 0, 100),
                ])

            def read_reel(self):
                return next(self.readings)

            def find_shake_click(self):
                return None

        macro = self.make_macro(AppearingReel())
        macro._do_shake()
        self.assertEqual(macro.state, self.macro_module.State.REEL)
        self.assertEqual(macro.input.clicks, [])

    def test_large_reel_track_alone_ends_shake_after_three_frames(self):
        class TrackOnlyVision:
            def read_reel(self):
                return ReelReading(None, None, 0, 100, track_visible=True)

            def find_shake_click(self):
                return None

        macro = self.make_macro(TrackOnlyVision())
        macro._do_shake()
        self.assertEqual(macro.state, self.macro_module.State.REEL)

    def test_prompt_is_clicked_until_reel_appears(self):
        macro = self.make_macro(FakeVision(reel_after=3, prompt=(25, 35)))
        macro._do_shake()
        self.assertEqual(macro.state, self.macro_module.State.REEL)
        self.assertEqual(macro.input.clicks, [(25, 35)])

    def test_no_prompt_or_reel_retries_cast_before_stopping(self):
        macro = self.make_macro(FakeVision(reel_after=999), timeout=-1)
        macro._t["max_no_ui_retries"] = 1
        macro._do_shake()
        self.assertEqual(macro.state, self.macro_module.State.COOLDOWN)
        self.assertTrue(macro.running)
        self.assertTrue(macro.input.cleaned)
        macro._do_shake()
        self.assertEqual(macro.state, self.macro_module.State.IDLE)
        self.assertFalse(macro.running)

    def test_idle_shake_watchdog_recasts_before_long_timeout(self):
        macro = self.make_macro(FakeVision(reel_after=999), timeout=45)
        macro._t["shake_idle_retry_seconds"] = .12
        clock = [0.0]
        with patch.object(self.macro_module.time, "time", side_effect=lambda: clock[0]), \
             patch.object(self.macro_module.time, "sleep",
                          side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)):
            macro._do_shake()
        self.assertEqual(macro.state, self.macro_module.State.COOLDOWN)
        self.assertTrue(macro.running)
        self.assertLess(clock[0], 1.0)

    def test_shake_clicks_are_spaced_out(self):
        macro = self.make_macro(FakeVision(reel_after=12, prompt=(25, 35)))
        macro._t["shake_idle_retry_seconds"] = 2
        clock = [0.0]
        with patch.object(self.macro_module.time, "time", side_effect=lambda: clock[0]), \
             patch.object(self.macro_module.time, "sleep",
                          side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)):
            macro._do_shake()
        self.assertEqual(macro.state, self.macro_module.State.REEL)
        self.assertGreaterEqual(len(macro.input.clicks), 2)
        self.assertLessEqual(len(macro.input.clicks), 3)

    def test_f8_key_repeat_does_not_turn_macro_back_on(self):
        macro = self.make_macro(FakeVision(reel_after=999))
        macro._start_stop_key_down = False
        key = types.SimpleNamespace(name="f8")
        macro._on_key(key)
        macro._on_key(key)
        self.assertFalse(macro.running)
        macro._on_release(key)
        macro._on_key(key)
        self.assertTrue(macro.running)

    def test_reel_holds_right_releases_left_and_on_lost_tracking(self):
        readings = [
            ReelReading(80, 20, 0, 100),
            ReelReading(20, 80, 0, 100),
            ReelReading(None, None, 0, 100),
        ]
        macro = self.make_macro(FakeReelVision(readings))
        macro.cfg["reel"] = {"deadzone_frac": 0.04, "hold_bias": 0.5,
                             "progress": {"full_fraction": 0.85}}
        macro._t.update({"reel_timeout_seconds": 1,
                         "reel_tick_seconds": 0.001})
        calls = 0

        def stop_after_three(_):
            nonlocal calls
            calls += 1
            if calls == 3:
                macro.running = False

        with patch.object(self.macro_module.time, "sleep", side_effect=stop_after_three):
            macro._do_reel()
        self.assertEqual(macro.input.reel_actions,
                         ["hold", "release", "release", "release"])
        self.assertEqual(macro.state, self.macro_module.State.IDLE)

    def test_reel_timeout_does_not_claim_a_catch(self):
        macro = self.make_macro(FakeReelVision([]))
        macro.cfg["reel"] = {"progress": {"full_fraction": 0.85}}
        macro._t.update({"reel_timeout_seconds": -1,
                         "reel_tick_seconds": 0.001})
        macro.stats = {"catches": 0}
        macro._do_reel()
        self.assertEqual(macro.stats["catches"], 0)
        self.assertEqual(macro.state, self.macro_module.State.COOLDOWN)
        self.assertEqual(macro._next_cooldown_seconds, 3.5)

    def test_false_reel_handoff_returns_to_shake_before_recast(self):
        class NoReel:
            def read_progress(self):
                return None

            def read_reel(self):
                return ReelReading(None, None, 0, 100)

        macro = self.make_macro(NoReel())
        macro.cfg["reel"] = {"progress": {"full_fraction": .85}}
        macro._t.update({"reel_timeout_seconds": 30,
                         "reel_start_timeout_seconds": .15,
                         "reel_tick_seconds": .05})
        clock = [0.0]
        with patch.object(self.macro_module.time, "time", side_effect=lambda: clock[0]), \
             patch.object(self.macro_module.time, "sleep",
                          side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)):
            macro._do_reel()
        self.assertEqual(macro.state, self.macro_module.State.SHAKE)
        self.assertTrue(macro.running)
        self.assertLess(clock[0], 1)

    def test_post_reel_wait_is_followed_by_another_cast(self):
        macro = self.make_macro(FakeVision(reel_after=999))
        macro.vision.frac_to_abs_point = lambda x, y: (50, 60)
        macro.cfg["cast"] = {"click_x_frac": .5, "click_y_frac": .6}
        macro._t.update({"loop_cooldown_seconds": 1.2,
                         "post_reel_cooldown_seconds": 3.5,
                         "cast_hold_seconds": .2})
        macro._next_cooldown_seconds = 3.5
        macro.state = self.macro_module.State.COOLDOWN
        macro.alive = True
        macro.stats = {"casts": 0}
        with patch.object(macro, "_sleep_interruptible") as sleep:
            macro._step()
            self.assertEqual(macro.state, self.macro_module.State.CAST)
            macro._step()
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [3.5, .2])
        self.assertEqual(macro.state, self.macro_module.State.WAIT_BITE)
        self.assertEqual(macro.stats["casts"], 1)

    def test_lost_reel_bar_does_not_claim_a_catch(self):
        class VanishingVision:
            calls = 0

            def read_progress(self):
                return None

            def read_reel(self):
                self.calls += 1
                if self.calls == 1:
                    return ReelReading(50, 50, 0, 100)
                return ReelReading(None, None, 0, 100)

        macro = self.make_macro(VanishingVision())
        macro.cfg["reel"] = {"progress": {"full_fraction": .85}}
        macro._t.update({"reel_timeout_seconds": 3, "reel_tick_seconds": .1})
        macro.stats = {"catches": 0}
        clock = [0.0]

        def advance(seconds):
            clock[0] += seconds

        with patch.object(self.macro_module.time, "time", side_effect=lambda: clock[0]), \
             patch.object(self.macro_module.time, "sleep", side_effect=advance):
            macro._do_reel()
        self.assertEqual(macro.stats["catches"], 0)
        self.assertEqual(macro.state, self.macro_module.State.COOLDOWN)

    def test_visible_large_track_does_not_end_reeling_during_marker_gap(self):
        class TrackWithMissingMarkers:
            calls = 0

            def read_progress(self):
                return None

            def read_reel(self):
                self.calls += 1
                if self.calls == 1 or self.calls > 12:
                    return ReelReading(50, 50, 0, 100, track_visible=True)
                return ReelReading(None, None, 0, 100, track_visible=True)

        vision = TrackWithMissingMarkers()
        macro = self.make_macro(vision)
        macro.cfg["reel"] = {"progress": {"full_fraction": .85}}
        macro._t.update({"reel_timeout_seconds": 3, "reel_tick_seconds": .1})
        clock = [0.0]

        def advance(seconds):
            clock[0] += seconds
            if vision.calls >= 14:
                macro.running = False

        with patch.object(self.macro_module.time, "time", side_effect=lambda: clock[0]), \
             patch.object(self.macro_module.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(self.macro_module.time, "sleep", side_effect=advance):
            macro._do_reel()
        self.assertGreaterEqual(vision.calls, 14)
        self.assertEqual(macro.state, self.macro_module.State.IDLE)

    def test_large_track_without_readable_markers_pauses_in_reel(self):
        class UnreadableReel:
            def read_progress(self):
                return None

            def read_reel(self):
                return ReelReading(None, None, 0, 100, track_visible=True)

        macro = self.make_macro(UnreadableReel())
        macro.cfg["reel"] = {"progress": {"full_fraction": .85}}
        macro._t.update({"reel_timeout_seconds": 30,
                         "reel_start_timeout_seconds": .15,
                         "reel_marker_timeout_seconds": .3,
                         "reel_tick_seconds": .05})
        clock = [0.0]
        with patch.object(self.macro_module.time, "time", side_effect=lambda: clock[0]), \
             patch.object(self.macro_module.time, "sleep",
                          side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)):
            macro._do_reel()
        self.assertFalse(macro.running)
        self.assertEqual(macro.state, self.macro_module.State.IDLE)
        self.assertTrue(macro.input.cleaned)

    def test_visible_control_bar_keeps_reel_attempt_alive_when_fish_is_missed(self):
        class MissingFishVision:
            calls = 0

            def read_progress(self):
                return None

            def read_reel(self):
                self.calls += 1
                if self.calls == 1:
                    return ReelReading(80, 20, 0, 100)
                return ReelReading(None, 25, 0, 100)

        vision = MissingFishVision()
        macro = self.make_macro(vision)
        macro.cfg["reel"] = {"progress": {"full_fraction": .85}}
        macro._t.update({"reel_timeout_seconds": 1.0,
                         "reel_tick_seconds": .1})
        macro.stats = {"catches": 0}
        clock = [0.0]

        with patch.object(self.macro_module.time, "time", side_effect=lambda: clock[0]), \
             patch.object(self.macro_module.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(self.macro_module.time, "sleep",
                          side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)):
            macro._do_reel()
        self.assertGreaterEqual(vision.calls, 9)
        self.assertGreaterEqual(macro.input.reel_actions.count("hold"), 2)
        self.assertEqual(macro.stats["catches"], 0)
        self.assertEqual(macro.state, self.macro_module.State.COOLDOWN)


if __name__ == "__main__":
    unittest.main()
