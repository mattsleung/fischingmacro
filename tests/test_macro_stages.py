"""State transitions tested without a screen, keyboard hook, or mouse input."""

import importlib.util
import json
import sys
import tempfile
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
        macro.cfg = {"shake": {"click_settle_seconds": 0}}
        macro._t = {"shake_scan_timeout_seconds": timeout}
        macro._debug = {"print_state": False}
        macro.running = True
        macro.state = self.macro_module.State.SHAKE
        return macro

    def test_f7_casts_once_then_returns_to_idle(self):
        macro = self.make_macro(FakeVision(reel_after=999))
        macro.vision.mon = {"left": 0, "top": 0, "width": 100, "height": 100}
        macro.vision.read_cast_meter_fill = lambda: .5
        macro.cfg["hotkeys"] = {"perfect_cast_once": "f7", "start_stop": "f8",
                                 "quit": "f9"}
        macro.cfg["timings"] = {"perfect_cast_target_fill": .97}
        macro.alive = True
        macro.stats = {"casts": 0}
        macro._one_cast_pending = False
        macro._one_cast_active = False
        macro._one_cast_key_down = False
        key = types.SimpleNamespace(name="f7")

        macro._on_key(key)
        macro._on_key(key)  # key repeat must not queue another cast
        self.assertTrue(macro._one_cast_pending)
        self.assertFalse(macro.running)
        with patch.object(self.macro_module, "cast_at_meter_target", return_value=1) as one_cast, \
             patch.object(macro, "_do_shake", side_effect=AssertionError("shake started")), \
             patch.object(macro, "_do_reel", side_effect=AssertionError("reel started")):
            macro._do_one_cast()
        one_cast.assert_called_once()
        self.assertEqual(one_cast.call_args.args[:3],
                         (macro.cfg, macro.input, macro.vision.mon))
        self.assertTrue(callable(one_cast.call_args.args[3]))
        self.assertEqual(macro.state, self.macro_module.State.IDLE)
        self.assertFalse(macro.running)
        self.assertEqual(macro.stats["casts"], 1)
        macro._on_release(key)
        self.assertFalse(macro._one_cast_key_down)

    def test_cast_records_rating_and_tunes_next_lead(self):
        macro = self.make_macro(FakeVision(reel_after=999))
        macro.vision.mon = {"left": 0, "top": 0, "width": 100, "height": 100}
        macro.vision.read_cast_meter_fill = lambda: .995
        macro.vision.capture_png = lambda region: b"frame"
        macro.cfg = {"timings": {"perfect_cast_target_fill": .995},
                     "perfect_cast": {"result_region": {"x": .4}}}
        macro.stats = {"casts": 0}
        macro._one_cast_active = False
        macro._one_cast_pending = True
        macro._cast_lead_ms = 25
        macro._cast_direction = 1
        macro._last_cast_result = None
        with tempfile.TemporaryDirectory() as directory:
            macro._cast_feedback_dir = Path(directory)

            def cast_once(_config, _input, _monitor, read_fill, lead_ms,
                          on_sample, should_continue):
                self.assertEqual(lead_ms, 25)
                self.assertTrue(should_continue())
                on_sample({"time_ms": 100, "read_ms": 3, "fill": .97,
                           "accepted": True, "velocity_per_s": 1.2,
                           "projected_fill": 1.0})
                return 1

            with patch.object(self.macro_module, "cast_at_meter_target", side_effect=cast_once), \
                 patch.object(self.macro_module, "recognize_result", return_value=("Fine", "Fine.")), \
                 patch.object(self.macro_module.time, "sleep"):
                macro._do_one_cast()

            record = json.loads((Path(directory) / "cast_history.jsonl").read_text())
            tuning = json.loads((Path(directory) / "cast_tuning.json").read_text())
            self.assertEqual(record["result"], "Fine")
            self.assertEqual(record["meter_reads"], 1)
            self.assertEqual(record["next_lead_ms"], 30)
            self.assertIsNotNone(record["result_seen_ms"])
            self.assertEqual(tuning["lead_ms"], 30)
            self.assertEqual(macro.state, self.macro_module.State.IDLE)

    def test_full_loop_cast_skips_perfect_meter_and_enters_wait(self):
        macro = self.make_macro(FakeVision(reel_after=999))
        macro.vision.frac_to_abs_point = lambda x, y: (50, 60)
        macro.cfg["cast"] = {"click_x_frac": .5, "click_y_frac": .6}
        macro._t["cast_hold_seconds"] = .2
        macro.stats = {"casts": 0}
        macro.alive = True
        macro.state = self.macro_module.State.CAST
        with patch.object(macro, "_perform_visual_cast") as visual_cast, \
             patch.object(macro, "_sleep_interruptible") as sleep:
            macro._do_cast()
        visual_cast.assert_not_called()
        sleep.assert_called_once_with(.2)
        self.assertEqual(macro.stats["casts"], 1)
        self.assertEqual(macro.input.clicks, [(50, 60)])
        self.assertEqual(macro.input.reel_actions, ["hold", "release"])
        self.assertEqual(macro.state, self.macro_module.State.WAIT_BITE)

    def test_saved_lead_is_loaded_for_first_cast_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            config_path.write_text(json.dumps({"timings": {"perfect_cast_lead_ms": 25},
                                               "debug": {}}))
            (Path(directory) / "cast_tuning.json").write_text(json.dumps({
                "schema_version": 2, "lead_ms": 40, "direction": -1,
                "last_result": "Amazing"}))
            with patch.object(self.macro_module, "Vision", return_value=object()), \
                 patch.object(self.macro_module, "InputController", return_value=object()), \
                 patch.object(self.macro_module, "HuggingFaceBrain", return_value=object()):
                macro = self.macro_module.FischMacro(str(config_path))
            self.assertEqual(macro._cast_lead_ms, 40)
            self.assertEqual(macro._cast_direction, -1)
            self.assertEqual(macro._last_cast_result, "Amazing")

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
        macro.cfg["hotkeys"] = {"perfect_cast_once": "f7", "start_stop": "f8",
                                 "quit": "f9"}
        macro._start_stop_key_down = False
        macro._one_cast_pending = False
        macro._one_cast_active = False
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
