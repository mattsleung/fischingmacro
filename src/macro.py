"""
macro.py
--------
The brain. A small state machine that plays Fisch on autopilot:

    IDLE ──(F8)──► CAST ──► WAIT_BITE ──► SHAKE ──► REEL ──► (loop) ──► CAST
                    ▲                                             │
                    └─────────────────────────────────────────────┘

  CAST      : make a short timed cast so the full loop can reach shake quickly.
  WAIT_BITE : short pause while the bobber lands / a fish bites.
  SHAKE     : the vision engine hunts the blue/cyan "Shake!" ring and clicks it
              repeatedly until it disappears (bite secured).
  REEL      : the control loop. Vision reads the fish (target) and the player
              marker; we hold/release left-click to keep the marker on the fish
              until the catch completes or times out.

Hotkeys (global, work even when Roblox is focused):
    F7  -> toggle the Plaguereaver hold/release cycle
    F8  -> start / stop the autopilot
    F9  -> quit the program

The goal: catch as many good fish as possible, hands-free.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections import deque
from enum import Enum, auto
from pathlib import Path

from pynput import keyboard

# Allow running as `python src/macro.py` or `python -m src.macro`
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hf_client import HuggingFaceBrain          # noqa: E402
from input_controller import InputController  # noqa: E402
from paths import resolve_config_path, setup_logging  # noqa: E402
from vision import ReelController, Vision     # noqa: E402


class State(Enum):
    IDLE = auto()
    CAST = auto()
    WAIT_BITE = auto()
    SHAKE = auto()
    REEL = auto()
    COOLDOWN = auto()


def load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


class FischMacro:
    def __init__(self, config_path: str) -> None:
        self.cfg = load_config(config_path)
        self.vision = Vision(self.cfg)
        self.input = InputController()
        self.brain = HuggingFaceBrain(self.cfg)

        self.running = False           # is the autopilot actively fishing?
        self.alive = True              # is the program itself alive?
        self.state = State.IDLE
        self.plaguereaver_running = False
        self._plaguereaver_key_down = False
        self._start_stop_key_down = False
        self._shake_retries = 0

        self.stats = {"casts": 0, "catches": 0, "good": 0, "start": time.time()}
        self._t = self.cfg["timings"]
        self._debug = self.cfg.get("debug", {})
        self._cast_feedback_dir = Path(config_path).parent

    def _plaguereaver_hotkey(self) -> str:
        hotkeys = self.cfg["hotkeys"]
        return hotkeys.get("plaguereaver_toggle",
                           hotkeys.get("perfect_cast_once", "f7"))

    # ---- hotkeys --------------------------------------------------------
    def _on_key(self, key) -> None:
        name = getattr(key, "name", None) or getattr(key, "char", None)
        if name is None:
            return
        name = name.lower()
        if name == self._plaguereaver_hotkey():
            if not self._plaguereaver_key_down:
                self._plaguereaver_key_down = True
                self.toggle_plaguereaver()
        elif name == self.cfg["hotkeys"]["start_stop"]:
            if not self._start_stop_key_down:
                self._start_stop_key_down = True
                self.toggle()
        elif name == self.cfg["hotkeys"]["quit"]:
            self.shutdown()

    def _on_release(self, key) -> None:
        name = getattr(key, "name", None) or getattr(key, "char", None)
        if name and name.lower() == self._plaguereaver_hotkey():
            self._plaguereaver_key_down = False
        if name and name.lower() == self.cfg["hotkeys"]["start_stop"]:
            self._start_stop_key_down = False

    def toggle(self) -> None:
        if self.plaguereaver_running:
            self.plaguereaver_running = False
            self.input.cleanup()
        self.running = not self.running
        if self.running:
            self.state = State.CAST
            self._shake_retries = 0
            self._next_cooldown_seconds = None
            print("\n[▶] Autopilot ON — fishing started.")
        else:
            self.input.cleanup()
            self.state = State.IDLE
            print("\n[⏸] Autopilot OFF — idle. (press F8 to resume)")

    def toggle_plaguereaver(self) -> None:
        if self.plaguereaver_running:
            self.plaguereaver_running = False
            self.input.cleanup()
            print("\n[PLAGUEREAVER] OFF — mouse released.")
            return
        self.running = False
        self.state = State.IDLE
        self.input.cleanup()
        self.plaguereaver_running = True
        print("\n[PLAGUEREAVER] ON — hold 0.5s, release 0.5s. Press F7 to stop.")

    def _sleep_plaguereaver(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while self.alive and self.plaguereaver_running:
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.02, remaining))

    def _do_plaguereaver_cycle(self) -> None:
        if not self.alive or not self.plaguereaver_running:
            return
        try:
            self.input.hold_left()
            self._sleep_plaguereaver(0.5)
        except Exception as exc:
            self.plaguereaver_running = False
            print(f"[PLAGUEREAVER] Mouse input failed: {exc}. Mode stopped; "
                  "check Accessibility permission for Terminal/Python.")
        finally:
            try:
                self.input.release_left()
            except Exception as exc:
                self.plaguereaver_running = False
                self.input.cleanup()
                print(f"[PLAGUEREAVER] Could not release the mouse: {exc}. "
                      "Mode stopped; check Accessibility permission.")
        if self.alive and self.plaguereaver_running:
            self._sleep_plaguereaver(0.5)

    def shutdown(self) -> None:
        print("\n[✗] Quitting…")
        self.running = False
        self.plaguereaver_running = False
        self.alive = False
        self.input.cleanup()

    # ---- main loop ------------------------------------------------------
    def run(self) -> None:
        self._print_banner()
        listener = keyboard.Listener(on_press=self._on_key,
                                     on_release=self._on_release)
        listener.start()

        try:
            while self.alive:
                if self.plaguereaver_running:
                    self._do_plaguereaver_cycle()
                    continue
                if not self.running:
                    time.sleep(0.05)
                    continue
                self._step()
        finally:
            self.input.cleanup()
            listener.stop()

    def _step(self) -> None:
        if self.state == State.CAST:
            self._do_cast()
        elif self.state == State.WAIT_BITE:
            self._do_wait_bite()
        elif self.state == State.SHAKE:
            self._do_shake()
        elif self.state == State.REEL:
            self._do_reel()
        elif self.state == State.COOLDOWN:
            seconds = getattr(self, "_next_cooldown_seconds", None)
            self._next_cooldown_seconds = None
            if seconds is None:
                seconds = self._t["loop_cooldown_seconds"]
            self._log(f"waiting {seconds:g}s before next cast")
            self._sleep_interruptible(seconds)
            if self.running:
                self.state = State.CAST

    # ---- states ---------------------------------------------------------
    def _do_cast(self) -> None:
        self._log("cast")
        try:
            # The continuous loop uses a short timed cast to reach shake/reel.
            cast = self.cfg["cast"]
            x, y = self.vision.frac_to_abs_point(
                float(cast["click_x_frac"]), float(cast["click_y_frac"]))
            hold = float(self._t["cast_hold_seconds"])
            if not .05 <= hold <= 5:
                raise ValueError("cast_hold_seconds must be between 0.05 and 5.")
            self.input.move(x, y)
            try:
                self.input.hold_left()
                self._sleep_interruptible(hold)
            finally:
                self.input.release_left()
            self._last_cast_release_at = time.monotonic()
            self.stats["casts"] += 1
        except Exception as exc:
            print(f"[CAST] Automatic cast failed: {exc}")
            self.input.cleanup()
            self.running = False
            self.state = State.IDLE
            return
        self.state = State.WAIT_BITE if self.running and self.alive else State.IDLE

    def _do_wait_bite(self) -> None:
        self._log("wait for bite")
        elapsed = time.monotonic() - getattr(self, "_last_cast_release_at", time.monotonic())
        remaining = max(0, self._t["wait_after_cast_seconds"] - elapsed)
        self._sleep_interruptible(remaining)
        if self.running:
            self.state = State.SHAKE

    def _do_shake(self) -> None:
        self._log("scanning for shake prompt")
        self.vision._last_control_x = None
        self.vision._control_misses = 0
        self.vision._last_control_rect = None
        self.vision._last_target_x = None
        self.vision._target_misses = 0
        self.vision._track_misses = 0
        deadline = time.time() + self._t["shake_scan_timeout_seconds"]
        last_activity = time.time()
        next_click_at = 0.0
        clicks = 0
        reel_evidence = deque(maxlen=3)
        track_evidence = deque(maxlen=3)
        settle = self.cfg["shake"].get("click_settle_seconds", 0.05)
        click_interval = max(0.05, float(self.cfg["shake"].get(
            "click_interval_seconds", 0.18)))
        idle_retry = float(self._t.get("shake_idle_retry_seconds", 5.0))

        while self.running and time.time() < deadline:
            # The large reel track and one marker can appear before the fish
            # line and control bar are both readable. Two nearby partial
            # readings are enough to hand off; reel mode waits for both.
            reading = self.vision.read_reel()
            reel_evidence.append(reading.target_x is not None or
                                 reading.control_x is not None)
            track_evidence.append(reading.track_visible)
            if sum(reel_evidence) >= 2 or sum(track_evidence) >= 3:
                print("[SHAKE] Reel UI detected; starting reel control.")
                self.state = State.REEL
                return
            if reel_evidence[-1] or track_evidence[-1]:
                # Do not click a lingering prompt while confirming the reel UI.
                time.sleep(0.03)
                continue
            point = self.vision.find_shake_click()
            if point and time.time() >= next_click_at:
                self.input.tap(point[0], point[1], settle=settle)
                clicks += 1
                last_activity = time.time()
                next_click_at = last_activity + click_interval
            else:
                time.sleep(0.03)
            if time.time() - last_activity >= idle_retry:
                break

        if self.running:
            self.input.cleanup()
            self._shake_retries = getattr(self, "_shake_retries", 0) + 1
            max_retries = int(self._t.get("max_no_ui_retries", 3))
            if self._shake_retries <= max_retries:
                print(f"[SHAKE] No reel bar after {clicks} prompt clicks. "
                      f"Retrying cast ({self._shake_retries}/{max_retries}).")
                self.state = State.COOLDOWN
                return
            print(f"[SHAKE] No shake or reel UI after {max_retries} retries. "
                  "Paused; check that Roblox is focused and the rod is equipped. "
                  "Check the shake/reel regions if the UI was visible.")
            self.running = False
        self.state = State.IDLE

    def _do_reel(self) -> None:
        self._log("reeling")
        r = self.cfg["reel"]
        deadzone_frac = float(r.get("deadzone_frac", 0.01))
        hold_bias = float(r.get("hold_bias", 0.5))
        controller = ReelController(deadzone_frac, hold_bias,
                                    float(r.get("lookahead_seconds", 0.04)),
                                    float(r.get("pulse_seconds", 0.08)),
                                    float(r.get("catchup_frac", 0.04)),
                                    float(r.get("min_switch_seconds", 0.015)))
        tick = self._t["reel_tick_seconds"]

        deadline = time.time() + self._t["reel_timeout_seconds"]
        entered_at = time.time()
        last_ui_visible = entered_at
        last_valid_at = entered_at
        seen_valid = False
        last_missing_log = entered_at
        empty_streak = 0

        while self.running and time.time() < deadline:
            # progress-bar based completion (optional)
            prog = self.vision.read_progress()
            if prog is not None and prog >= r["progress"]["full_fraction"]:
                self._catch_done("progress full")
                return

            reading = self.vision.read_reel()
            if not reading.valid:
                recovery = controller.recover(reading, time.monotonic(),
                                              float(r.get("recovery_seconds", .22)))
                held = recovery is True
                if held:
                    self.input.hold_left()
                else:
                    self.input.release_left()
                self._maybe_save_reel_debug(reading, held)
                empty_streak = empty_streak + 1 if (
                    not reading.track_visible and reading.control_x is None and
                    reading.target_x is None) else 0
                now = time.time()
                if not empty_streak:
                    last_ui_visible = now
                if (reading.track_visible and
                        now - last_valid_at >= self._t.get(
                            "reel_marker_timeout_seconds", 6.0)):
                    print("[REEL] Large reel bar is visible, but the fish line or "
                          "control bar cannot be tracked. Paused; check reel colors "
                          "and region in config.json.")
                    self.input.cleanup()
                    self.running = False
                    self.state = State.IDLE
                    return
                if (not seen_valid and now - last_ui_visible >= self._t.get(
                        "reel_start_timeout_seconds", 2.5)):
                    print("[REEL] Reel markers did not settle; checking shake stage again.")
                    self.input.release_left()
                    self.state = State.SHAKE
                    return
                if now - last_missing_log >= 5:
                    missing = []
                    if reading.target_x is None:
                        missing.append("fish target")
                    if reading.control_x is None:
                        missing.append("control marker")
                    print(f"[REEL] Cannot see {', '.join(missing)}; check the reel region and colors.")
                    last_missing_log = now
                # A missing fish line while the control bar is still visible
                # is a tracking gap, not the end of the minigame.
                if seen_valid and now - last_ui_visible > 0.8 and empty_streak > 8:
                    print("[REEL] Reel UI disappeared; catch unconfirmed. "
                          "Waiting for the catch animation, then casting again.")
                    self.input.release_left()
                    self._next_cooldown_seconds = self._t.get(
                        "post_reel_cooldown_seconds", 3.5)
                    self.state = State.COOLDOWN
                    return
                time.sleep(tick)
                continue

            empty_streak = 0
            seen_valid = True
            last_valid_at = time.time()
            self._shake_retries = 0
            last_ui_visible = time.time()

            held = controller.decide(reading, time.monotonic())
            if held:
                self.input.hold_left()
            else:
                self.input.release_left()
            self._maybe_save_reel_debug(reading, held)

            time.sleep(tick)

        # timed out or stopped
        self.input.release_left()
        if self.running:
            print("[REEL] Timed out; catch not confirmed. Check marker detection and timing.")
            self._next_cooldown_seconds = self._t.get(
                "post_reel_cooldown_seconds", 3.5)
            self.state = State.COOLDOWN
        else:
            self.state = State.IDLE

    def _maybe_save_reel_debug(self, reading, held: bool) -> None:
        if not self._debug.get("save_reel_frames", False):
            return
        now = time.monotonic()
        saved = getattr(self, "_reel_debug_saved", 0)
        if saved >= 120 or now < getattr(self, "_reel_debug_next", 0):
            return
        path = self._cast_feedback_dir / "reel_debug" / f"reel_{saved:03d}.png"
        try:
            self.vision.save_reel_debug(path, reading, held)
        except Exception as exc:
            print(f"[REEL] Could not save debug frame: {exc}")
            self._debug["save_reel_frames"] = False
            return
        self._reel_debug_saved = saved + 1
        self._reel_debug_next = now + .25

    # ---- helpers --------------------------------------------------------
    def _catch_done(self, reason: str) -> None:
        self.input.release_left()
        self.stats["catches"] += 1
        elapsed = time.time() - self.stats["start"]
        rate = self.stats["catches"] / (elapsed / 3600) if elapsed > 0 else 0
        print(f"[🎣] Catch #{self.stats['catches']} ({reason}) "
              f"| casts={self.stats['casts']} | good={self.stats['good']} "
              f"| ~{rate:.0f}/hr")
        self._evaluate_catch()
        self._next_cooldown_seconds = self._t.get(
            "post_reel_cooldown_seconds", 3.5)
        self.state = State.COOLDOWN

    def _evaluate_catch(self) -> None:
        """Ask the Hugging Face cloud brain whether this catch is a good one and,
        if so, favorite it. Silently no-ops if HF is disabled/unreachable."""
        if not self.brain.ready:
            return
        catch_cfg = self.cfg.get("catch", {})
        region = catch_cfg.get("region")
        if not region:
            return

        # let the catch popup fully appear before screenshotting
        self._sleep_interruptible(float(catch_cfg.get("act_after_seconds", 0.4)))
        image_png = self.vision.capture_png(region)
        verdict = self.brain.classify_catch(image_png)
        if verdict is None:
            return

        tag = "GOOD" if verdict.is_good else "skip"
        print(f"[🧠] HF verdict: '{verdict.label}' "
              f"({verdict.score:.2f}) -> {tag}")

        if verdict.is_good:
            self.stats["good"] += 1
            if catch_cfg.get("act_on_good", True):
                self.input.press_key(catch_cfg.get("favorite_key", "f"))
                print(f"[⭐] Favorited good catch "
                      f"(key '{catch_cfg.get('favorite_key', 'f')}').")

    def _sleep_interruptible(self, seconds: float) -> None:
        end = time.time() + seconds
        while self.running and self.alive:
            remaining = end - time.time()
            if remaining <= 0:
                return
            time.sleep(min(0.03, remaining))

    def _log(self, msg: str) -> None:
        if self._debug.get("print_state", True):
            print(f"[{self.state.name:<9}] {msg}")

    def _print_banner(self) -> None:
        sk = self.cfg["hotkeys"]["start_stop"].upper()
        qk = self.cfg["hotkeys"]["quit"].upper()
        print("=" * 58)
        print("  FISCH AI MACRO — local computer-vision autopilot")
        print("=" * 58)
        print(f"  Input backend : {self.input.backend}")
        print(f"  Monitor       : {self.vision.screen_w}x{self.vision.screen_h}")
        brain = (f"Hugging Face ({self.brain.model})" if self.brain.ready
                 else "off (keeping every catch)")
        print(f"  Catch brain   : {brain}")
        print(f"  Start / Stop  : {sk}")
        print(f"  Plaguereaver  : {self._plaguereaver_hotkey().upper()} (toggle)")
        print(f"  Quit          : {qk}")
        print("-" * 58)
        print("  Focus the Roblox window, then press START.")
        print("=" * 58)


def main() -> None:
    setup_logging()
    cfg_path = sys.argv[1] if len(sys.argv) > 1 else resolve_config_path()
    FischMacro(cfg_path).run()


if __name__ == "__main__":
    main()
