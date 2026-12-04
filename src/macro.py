"""
macro.py
--------
The brain. A small state machine that plays Fisch on autopilot:

    IDLE ──(F8)──► CAST ──► WAIT_BITE ──► SHAKE ──► REEL ──► (loop) ──► CAST
                    ▲                                             │
                    └─────────────────────────────────────────────┘

  CAST      : click at the cast point to throw the rod.
  WAIT_BITE : short pause while the bobber lands / a fish bites.
  SHAKE     : the vision engine hunts the blue/cyan "Shake!" ring and clicks it
              repeatedly until it disappears (bite secured).
  REEL      : the control loop. Vision reads the fish (target) and the player
              marker; we hold/release left-click to keep the marker on the fish
              until the catch completes or times out.

Hotkeys (global, work even when Roblox is focused):
    F8  -> start / stop the autopilot
    F9  -> quit the program

The goal: catch as many good fish as possible, hands-free.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from enum import Enum, auto
from pathlib import Path

from pynput import keyboard

# Allow running as `python src/macro.py` or `python -m src.macro`
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hf_client import HuggingFaceBrain          # noqa: E402
from cast_feedback import adjusted_guess, append_history, recognize_result  # noqa: E402
from input_controller import InputController  # noqa: E402
from perfect_cast import cast_at_meter_target   # noqa: E402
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
        self._one_cast_pending = False
        self._one_cast_active = False
        self._one_cast_key_down = False

        self.stats = {"casts": 0, "catches": 0, "good": 0, "start": time.time()}
        self._t = self.cfg["timings"]
        self._debug = self.cfg.get("debug", {})
        self._cast_feedback_dir = Path(config_path).parent
        self._cast_direction = -1
        self._cast_pass = 1
        self._last_cast_result = None
        tuning_path = self._cast_feedback_dir / "cast_tuning.json"
        try:
            tuning = json.loads(tuning_path.read_text(encoding="utf-8"))
            target = float(tuning["target_fill"])
            if .97 <= target <= .995:
                self.cfg["timings"]["perfect_cast_target_fill"] = target
            self._cast_direction = 1 if tuning.get("direction") == 1 else -1
            self._cast_pass = 2 if tuning.get("pass_number") == 2 else 1
            self._last_cast_result = tuning.get("last_result")
        except (OSError, ValueError, KeyError, TypeError):
            pass

    # ---- hotkeys --------------------------------------------------------
    def _on_key(self, key) -> None:
        name = getattr(key, "name", None) or getattr(key, "char", None)
        if name is None:
            return
        name = name.lower()
        if name == self.cfg["hotkeys"].get("perfect_cast_once", "f7"):
            if not self._one_cast_key_down:
                self._one_cast_key_down = True
                self.request_one_cast()
        elif name == self.cfg["hotkeys"]["start_stop"]:
            self.toggle()
        elif name == self.cfg["hotkeys"]["quit"]:
            self.shutdown()

    def _on_release(self, key) -> None:
        name = getattr(key, "name", None) or getattr(key, "char", None)
        if name and name.lower() == self.cfg["hotkeys"].get("perfect_cast_once", "f7"):
            self._one_cast_key_down = False

    def toggle(self) -> None:
        if self._one_cast_pending or self._one_cast_active:
            print("[CAST] One-time cast is in progress; wait for it to finish.")
            return
        self.running = not self.running
        if self.running:
            self.state = State.CAST
            print("\n[▶] Autopilot ON — fishing started.")
        else:
            self.input.cleanup()
            self.state = State.IDLE
            print("\n[⏸] Autopilot OFF — idle. (press F8 to resume)")

    def request_one_cast(self) -> None:
        if self._one_cast_pending or self._one_cast_active or not self.alive:
            return
        self.running = False
        self.input.cleanup()
        self.state = State.IDLE
        self._one_cast_pending = True
        print("\n[CAST] One cast requested. Full fishing loop is off.")

    def _do_one_cast(self) -> None:
        self._one_cast_pending = False
        self._one_cast_active = True
        try:
            self.vision._cast_meter_x = None
            started = time.monotonic()
            samples = []

            def read_fill():
                before = time.monotonic()
                fill = self.vision.read_cast_meter_fill()
                samples.append({"time_ms": round((time.monotonic() - started) * 1000),
                                "read_ms": round((time.monotonic() - before) * 1000, 2),
                                "fill": None if fill is None else round(fill, 3)})
                return fill

            target = float(self.cfg["timings"]["perfect_cast_target_fill"])
            requested_pass = getattr(self, "_cast_pass", 1)
            release_pass = cast_at_meter_target(self.cfg, self.input,
                                            self.vision.mon,
                                            read_fill, pass_number=requested_pass)
            found_target = bool(release_pass)
            release_ms = round((time.monotonic() - started) * 1000)
            self.stats["casts"] += 1
            if found_target:
                print(f"[CAST] Released on meter pass {release_pass}. Idle; no shaking or reeling.")
            else:
                print("[CAST] Meter target missed after two passes or time limit. Released safely.")
            result = None
            raw_text = ""
            result_seen_ms = None
            ocr_attempts = []
            region = self.cfg.get("perfect_cast", {}).get("result_region")
            if region and hasattr(self.vision, "capture_png"):
                for _ in range(8):
                    time.sleep(.15)
                    before = time.monotonic()
                    result, raw_text = recognize_result(self.vision.capture_png(region))
                    ocr_attempts.append({"time_ms": round((time.monotonic() - started) * 1000),
                                         "read_ms": round((time.monotonic() - before) * 1000, 2),
                                         "text": raw_text, "result": result})
                    if result or raw_text == "tesseract unavailable":
                        if result:
                            result_seen_ms = ocr_attempts[-1]["time_ms"]
                        break
            print(f"[CAST] Result: {result or 'unconfirmed'}; hold {release_ms} ms; "
                  f"meter reads {len(samples)}; target {target:.3f}; pass {release_pass or 'none'}.")
            if not result:
                print(f"[CAST] Result reason: {raw_text or 'no readable result label in the configured area'}.")
            next_target = target
            next_pass = requested_pass
            if found_target and result:
                next_target, next_pass, self._cast_direction = adjusted_guess(
                    target, int(release_pass), result, self._last_cast_result,
                    self._cast_direction)
                self._cast_pass = next_pass
                self._last_cast_result = result
                self.cfg["timings"]["perfect_cast_target_fill"] = next_target
            record = {"at_utc": datetime.now(timezone.utc).isoformat(),
                      "result": result or "unconfirmed", "ocr_text": raw_text,
                      "hold_ms": release_ms, "meter_reads": len(samples),
                      "result_seen_ms": result_seen_ms,
                      "ocr_attempts": ocr_attempts,
                      "first_meter_ms": next((s["time_ms"] for s in samples
                                              if s["fill"] is not None), None),
                      "release_fill": next((s["fill"] for s in reversed(samples)
                                            if s["fill"] is not None), None),
                      "target_fill": target, "next_target_fill": next_target,
                      "requested_pass": requested_pass, "release_pass": release_pass,
                      "next_pass_number": next_pass,
                      "target_reached": found_target, "samples": samples}
            if hasattr(self, "_cast_feedback_dir"):
                try:
                    append_history(self._cast_feedback_dir / "cast_history.jsonl", record)
                    (self._cast_feedback_dir / "cast_tuning.json").write_text(
                        json.dumps({"target_fill": next_target,
                                    "pass_number": next_pass,
                                    "direction": self._cast_direction,
                                    "last_result": self._last_cast_result}, indent=2),
                        encoding="utf-8")
                except OSError as exc:
                    print(f"[CAST] Could not write cast history: {exc}")
        except Exception as exc:
            print(f"[CAST] One cast failed: {exc}")
        finally:
            self.input.cleanup()
            self.running = False
            self.state = State.IDLE
            self._one_cast_active = False

    def shutdown(self) -> None:
        print("\n[✗] Quitting…")
        self.running = False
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
                if self._one_cast_pending:
                    self._do_one_cast()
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
            self._log("cooldown")
            self._sleep_interruptible(self._t["loop_cooldown_seconds"])
            if self.running:
                self.state = State.CAST

    # ---- states ---------------------------------------------------------
    def _do_cast(self) -> None:
        cx, cy = self.vision.frac_to_abs_point(
            self.cfg["cast"]["click_x_frac"],
            self.cfg["cast"]["click_y_frac"],
        )
        self._log("cast")
        self.input.move(cx, cy)
        self.input.hold_left()
        self._sleep_interruptible(self._t["cast_hold_seconds"])
        self.input.release_left()
        if not self.running:
            self.state = State.IDLE
            return
        self.stats["casts"] += 1
        self.state = State.WAIT_BITE

    def _do_wait_bite(self) -> None:
        self._log("wait for bite")
        self._sleep_interruptible(self._t["wait_after_cast_seconds"])
        if self.running:
            self.state = State.SHAKE

    def _do_shake(self) -> None:
        self._log("scanning for shake prompt")
        self.vision._last_control_x = None
        deadline = time.time() + self._t["shake_scan_timeout_seconds"]
        clicks = 0
        reel_frames = 0
        settle = self.cfg["shake"].get("click_settle_seconds", 0.05)

        while self.running and time.time() < deadline:
            # A fast rod may open the reel bar before the shake search expires.
            # Require several consecutive readings to avoid a one-frame match.
            reel_frames = reel_frames + 1 if self.vision.read_reel().valid else 0
            if reel_frames >= 3:
                self.state = State.REEL
                return
            if reel_frames:
                # Do not click a lingering prompt while confirming the reel UI.
                time.sleep(0.03)
                continue
            point = self.vision.find_shake_click()
            if point:
                self.input.tap(point[0], point[1], settle=settle)
                clicks += 1
            else:
                time.sleep(0.03)

        if self.running:
            print(f"[SHAKE] Timed out after {clicks} prompt clicks without seeing the reel bar. "
                  "Stopped; check the shake and reel regions and colors.")
            self.running = False
            self.input.cleanup()
        self.state = State.IDLE

    def _do_reel(self) -> None:
        self._log("reeling")
        r = self.cfg["reel"]
        deadzone_frac = float(r.get("deadzone_frac", 0.01))
        hold_bias = float(r.get("hold_bias", 0.5))
        controller = ReelController(deadzone_frac, hold_bias,
                                    float(r.get("lookahead_seconds", 0.04)),
                                    float(r.get("pulse_seconds", 0.08)),
                                    float(r.get("catchup_frac", 0.04)))
        tick = self._t["reel_tick_seconds"]

        deadline = time.time() + self._t["reel_timeout_seconds"]
        last_valid = time.time()
        seen_valid = False
        last_missing_log = 0.0
        empty_streak = 0

        while self.running and time.time() < deadline:
            # progress-bar based completion (optional)
            prog = self.vision.read_progress()
            if prog is not None and prog >= r["progress"]["full_fraction"]:
                self._catch_done("progress full")
                return

            reading = self.vision.read_reel()
            if not reading.valid:
                self.input.release_left()
                controller.reset()
                empty_streak += 1
                now = time.time()
                if now - last_missing_log >= 5:
                    missing = []
                    if reading.target_x is None:
                        missing.append("fish target")
                    if reading.control_x is None:
                        missing.append("control marker")
                    print(f"[REEL] Cannot see {', '.join(missing)}; check the reel region and colors.")
                    last_missing_log = now
                # A lost bar can also mean a detection failure. Do not claim
                # a catch unless an explicit completion signal was observed.
                if seen_valid and now - last_valid > 0.6 and empty_streak > 8:
                    print("[REEL] Bar disappeared; catch unconfirmed. Stopping this reel attempt.")
                    self.state = State.COOLDOWN
                    return
                time.sleep(tick)
                continue

            empty_streak = 0
            seen_valid = True
            last_valid = time.time()

            if controller.decide(reading, time.monotonic()):
                self.input.hold_left()
            else:
                self.input.release_left()

            time.sleep(tick)

        # timed out or stopped
        self.input.release_left()
        if self.running:
            print("[REEL] Timed out; catch not confirmed. Check marker detection and timing.")
            self.state = State.COOLDOWN
        else:
            self.state = State.IDLE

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
        while time.time() < end:
            if not self.running or not self.alive:
                return
            time.sleep(min(0.03, end - time.time()))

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
        print(f"  Cast once     : {self.cfg['hotkeys'].get('perfect_cast_once', 'f7').upper()}")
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
