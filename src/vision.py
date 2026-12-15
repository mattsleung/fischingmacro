"""
vision.py
---------
The local, forever-free "AI" of the macro: a computer-vision engine built on
OpenCV. No cloud, no API keys, no cost. It grabs pixels from your screen and
answers three questions the macro needs:

  1. find_shake_click()  -> center of a colored or dark "Shake!" prompt
  2. read_reel()         -> where is the target (fish) and the player marker?
  3. read_progress()     -> is the catch progress bar full yet?

Everything is driven by HSV color ranges in config.json so you can tune it to
your resolution / UI theme without touching code (use calibrate.py to help).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

import cv2
import numpy as np
from mss import mss


@dataclass
class ReelReading:
    target_x: Optional[float]      # absolute screen x of the fish/target center
    control_x: Optional[float]     # absolute screen x of the player marker
    region_left: int
    region_right: int
    on_fish: Optional[bool] = None  # white/overlapping; dark red means a miss
    track_visible: bool = False     # broad reel track behind both markers

    @property
    def valid(self) -> bool:
        return self.target_x is not None and self.control_x is not None


def should_hold_reel(reading: ReelReading, deadzone_frac: float,
                     hold_bias: float) -> bool:
    """Move the control marker right toward the fish; release to drift left."""
    if not reading.valid:
        raise ValueError("Both reel markers must be visible before controlling input")
    span = max(1.0, reading.region_right - reading.region_left)
    error = (reading.target_x - reading.control_x) / span
    if error > deadzone_frac:
        return True
    if error < -deadzone_frac:
        return False
    return hold_bias >= 0.5


class ReelController:
    """Anticipate bar motion and pulse the button near the fish line.

    The game has only two inputs: held moves right, released moves left.
    Short pulses near the target approximate a steady position.
    """

    def __init__(self, deadzone_frac: float = 0.01, hold_bias: float = 0.5,
                 lookahead_seconds: float = 0.04,
                 pulse_seconds: float = 0.08,
                 catchup_frac: float = 0.04,
                 min_switch_seconds: float = 0.015) -> None:
        self.deadzone_frac = deadzone_frac
        self.hold_bias = min(1.0, max(0.0, hold_bias))
        self.lookahead_seconds = lookahead_seconds
        self.pulse_seconds = pulse_seconds
        self.catchup_frac = catchup_frac
        self.min_switch_seconds = min_switch_seconds
        self.reset()

    def reset(self) -> None:
        self.last_x: Optional[float] = None
        self.last_target_x: Optional[float] = None
        self.last_time: Optional[float] = None
        self.velocity = 0.0
        self.target_velocity = 0.0
        self.pulse_start: Optional[float] = None
        self.last_action: Optional[bool] = None
        self.last_switch_time: Optional[float] = None
        self.last_duty = self.hold_bias
        self.right_speed: Optional[float] = None
        self.left_speed: Optional[float] = None

    def _set_action(self, desired: bool, now: float,
                    urgent: bool = False) -> bool:
        # Avoid down/up chatter faster than the game can render a frame.
        # A large miss still changes direction immediately.
        if (not urgent and self.last_action is not None and
                desired != self.last_action and
                self.last_switch_time is not None and
                now - self.last_switch_time < self.min_switch_seconds):
            return self.last_action
        if desired != self.last_action:
            self.last_switch_time = now
        self.last_action = desired
        return desired

    def decide(self, reading: ReelReading, now: float) -> bool:
        if not reading.valid:
            self.reset()
            raise ValueError("Both reel markers must be visible before controlling input")
        span = max(1.0, reading.region_right - reading.region_left)
        if self.last_time is not None and now > self.last_time:
            dt = now - self.last_time
            if dt <= 0.25:
                measured = (reading.control_x - self.last_x) / dt
                # A bad detection must not produce a huge prediction.
                measured = max(-span * 3, min(span * 3, measured))
                self.velocity = 0.6 * self.velocity + 0.4 * measured
                target_motion = (reading.target_x - self.last_target_x) / dt
                target_motion = max(-span * .75, min(span * .75, target_motion))
                self.target_velocity = (0.6 * self.target_velocity +
                                        0.4 * target_motion)
                if self.last_action is True and measured > 0:
                    self.right_speed = (measured if self.right_speed is None else
                                        .8 * self.right_speed + .2 * measured)
                elif self.last_action is False and measured < 0:
                    speed = -measured
                    self.left_speed = (speed if self.left_speed is None else
                                       .8 * self.left_speed + .2 * speed)
            else:
                self.velocity = 0.0
                self.target_velocity = 0.0
        self.last_x = reading.control_x
        self.last_target_x = reading.target_x
        self.last_time = now

        raw_error = (reading.target_x - reading.control_x) / span
        # Far from the fish, use the full input. Early reversals here make the
        # bar look slow and prevent it from catching up with a moving fish.
        if raw_error > self.catchup_frac:
            self.pulse_start = None
            self.last_duty = 1.0
            return self._set_action(True, now, urgent=True)
        if raw_error < -self.catchup_frac:
            self.pulse_start = None
            self.last_duty = 0.0
            return self._set_action(False, now, urgent=True)
        # Brake before overshooting the fish, accounting for fish movement.
        anticipation = max(-self.catchup_frac * .5,
                           min(self.catchup_frac * .5,
                               (self.velocity - self.target_velocity) *
                               self.lookahead_seconds / span))
        error = raw_error - anticipation
        if error < -self.deadzone_frac:
            self.pulse_start = None
            self.last_duty = 0.0
            return self._set_action(False, now)
        if error > self.deadzone_frac:
            self.pulse_start = None
            self.last_duty = 1.0
            return self._set_action(True, now)
        if self.pulse_start is None:
            self.pulse_start = now
        if self.right_speed and self.left_speed:
            duty = self.left_speed / (self.right_speed + self.left_speed)
            duty = max(.15, min(.85, duty))
        else:
            duty = self.hold_bias
        # The neutral duty only cancels the bar's left/right drift. Nudge it
        # toward the fish even inside the deadzone so the fish stays nearer
        # the center instead of waiting for a large error before correcting.
        if self.deadzone_frac > 0:
            duty += .2 * max(-1.0, min(1.0, error / self.deadzone_frac))
        duty = max(.15, min(.85, duty))
        self.last_duty = duty
        if self.pulse_seconds <= 0:
            return self._set_action(duty >= .5, now)
        phase = ((now - self.pulse_start) % self.pulse_seconds) / self.pulse_seconds
        return self._set_action(phase < duty, now)

    def recover(self, reading: ReelReading, now: float,
                grace_seconds: float = .22) -> Optional[bool]:
        """Keep steering briefly through a missed detection without relearning speeds."""
        if self.last_time is None or self.last_x is None or self.last_target_x is None:
            return None
        age = now - self.last_time
        if age < 0 or age > grace_seconds:
            return None
        if reading.target_x is None and reading.control_x is None:
            # The track can remain visible while effects briefly obscure
            # both markers. Keep the previous direction for a short window;
            # once the track is gone, release sooner for the catch transition.
            limit = .18 if reading.track_visible else .08
            return self.last_action if age <= limit else None
        target = (reading.target_x if reading.target_x is not None else
                  self.last_target_x + self.target_velocity * age)
        control = (reading.control_x if reading.control_x is not None else
                   self.last_x + self.velocity * age)
        span = max(1.0, reading.region_right - reading.region_left)
        error = (target - control) / span
        if error > self.deadzone_frac:
            return self._set_action(True, now, urgent=error > self.catchup_frac)
        elif error < -self.deadzone_frac:
            return self._set_action(False, now, urgent=error < -self.catchup_frac)
        return self.last_action


class Vision:
    def __init__(self, config: dict) -> None:
        self.cfg = config
        self._sct = mss()
        monitors = self._sct.monitors
        idx = int(config.get("monitor", 1))
        idx = idx if 0 <= idx < len(monitors) else 1
        self.mon = monitors[idx]
        self.screen_w = self.mon["width"]
        self.screen_h = self.mon["height"]
        self.origin_x = self.mon["left"]
        self.origin_y = self.mon["top"]

    # ---- geometry helpers ----------------------------------------------
    def frac_to_abs_point(self, xf: float, yf: float) -> Tuple[int, int]:
        return (
            int(self.origin_x + xf * self.screen_w),
            int(self.origin_y + yf * self.screen_h),
        )

    def _region_box(self, region: dict) -> dict:
        return {
            "left": int(self.origin_x + region["x"] * self.screen_w),
            "top": int(self.origin_y + region["y"] * self.screen_h),
            "width": max(1, int(region["w"] * self.screen_w)),
            "height": max(1, int(region["h"] * self.screen_h)),
        }

    def grab(self, region: dict) -> np.ndarray:
        box = self._region_box(region)
        raw = np.asarray(self._sct.grab(box))     # BGRA
        return cv2.cvtColor(raw, cv2.COLOR_BGRA2BGR)

    def capture_png(self, region: dict) -> Optional[bytes]:
        """Grab a region and encode it as PNG bytes (for the HF cloud brain)."""
        frame = self.grab(region)
        ok, buf = cv2.imencode(".png", frame)
        return buf.tobytes() if ok else None

    def read_cast_meter_tip(self, frame: Optional[np.ndarray] = None) -> Optional[float]:
        """Return the screen y of the small green cap on the cast meter."""
        region = self.cfg["cast"]["meter_region"]
        frame = self.grab(region) if frame is None else frame
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, np.array([35, 45, 45], np.uint8),
                           np.array([95, 255, 255], np.uint8))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                                       cv2.CHAIN_APPROX_SIMPLE)
        candidates = []
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            if 5 <= w <= max(25, self.screen_w * .02) and \
                    4 <= h <= max(25, self.screen_h * .025) and \
                    w * h >= 45:
                below = hsv[y + h:min(frame.shape[0], y + h + 70), x + w // 2]
                dark_body = below.shape[0] >= 30 and np.mean(below[:, 2] < 185) >= .25
                white_body = below.shape[0] >= 30 and np.mean(
                    (below[:, 1] < 25) & (below[:, 2] >= 180)) >= .60
                if dark_body or white_body:
                    candidates.append((x, y, w, h))
        if not candidates:
            return None
        previous_x = getattr(self, "_cast_meter_x", None)
        if previous_x is not None:
            nearby = [c for c in candidates if abs(c[0] + c[2] / 2 - previous_x) < 25]
            if not nearby:
                return None
            candidates = nearby
        x, y, w, h = max(candidates, key=lambda c: c[2] * c[3])
        self._cast_meter_x = x + w / 2
        self._cast_meter_tip_y = self._region_box(region)["top"] + y
        return self._region_box(region)["top"] + y

    def read_cast_meter_fill(self) -> Optional[float]:
        """Measure white fill between the meter bottom and green target."""
        region = self.cfg["cast"]["meter_region"]
        frame = self.grab(region)
        tip = self.read_cast_meter_tip(frame)
        if tip is None:
            return None
        box = self._region_box(region)
        x = int(self._cast_meter_x)
        top = int(tip - box["top"] + 12)
        bottom = int(self.cfg["cast"].get("meter_bottom_y_frac", .65) * self.screen_h
                     + self.origin_y - box["top"])
        bottom = min(frame.shape[0] - 2, bottom)
        if bottom - top < 40 or not 0 <= x < frame.shape[1]:
            return None
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        columns = hsv[top:bottom, max(0, x - 1):min(frame.shape[1], x + 2)]
        # Compression and translucent UI can tint the white bar slightly.
        bright = np.mean((columns[:, :, 1] < 40) &
                         (columns[:, :, 2] >= 180), axis=1) >= .5
        # Follow the low-saturation white segment upward to the green cap.
        if bright[-12:].mean() < .7:
            return None
        dark = 0
        fill_top = top
        for index in range(len(bright) - 1, -1, -1):
            dark = 0 if bright[index] else dark + 1
            if dark >= 4:
                fill_top = top + index + 4
                break
        return max(0.0, min(1.0, (bottom - fill_top) / max(1, bottom - top)))

    @staticmethod
    def _mask(bgr: np.ndarray, lower, upper) -> np.ndarray:
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        return cv2.inRange(hsv, np.array(lower, np.uint8), np.array(upper, np.uint8))

    # ---- 1) shake detection --------------------------------------------
    def find_shake_click(self) -> Optional[Tuple[int, int]]:
        s = self.cfg["shake"]
        region = s["region"]
        frame = self.grab(region)
        mask = self._mask(frame, s["hsv_lower"], s["hsv_upper"])
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN,
                                np.ones((3, 3), np.uint8))

        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                                       cv2.CHAIN_APPROX_SIMPLE)
        best = None
        best_area = float(s.get("min_blob_area", 300))
        for c in contours:
            area = cv2.contourArea(c)
            if area < best_area:
                continue
            (cx, cy), radius = cv2.minEnclosingCircle(c)
            x, y, width, height = cv2.boundingRect(c)
            # A mouse pointer can cover part of the ring and make its contour
            # very jagged. Its square outline and hollow colored center are
            # more stable than contour circularity in that case.
            if (not .78 <= width / max(1, height) <= 1.22 or
                    not 10 <= radius <= max(100, .11 * self.screen_h)):
                continue
            y0, y1 = max(0, int(cy - radius)), min(mask.shape[0], int(cy + radius) + 1)
            x0, x1 = max(0, int(cx - radius)), min(mask.shape[1], int(cx + radius) + 1)
            yy, xx = np.ogrid[y0:y1, x0:x1]
            distance = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) / radius
            patch = mask[y0:y1, x0:x1] > 0
            center = distance < 0.55
            border = (distance >= 0.78) & (distance <= 1.02)
            # The colored border is present; the middle must not be a solid
            # colored disc or a large patch of similarly colored scenery.
            if (not center.any() or not border.any() or
                    patch[center].mean() > 0.20 or patch[border].mean() < 0.28):
                continue
            best_area = area
            best = (cx, cy)

        if best is None:
            best = self._dark_shake_prompt(frame)
        if best is None:
            return None

        box = self._region_box(region)
        return (int(box["left"] + best[0]), int(box["top"] + best[1]))

    def _dark_shake_prompt(self, frame: np.ndarray) -> Optional[Tuple[float, float]]:
        """Find the charcoal circular prompt seen in the recorded Mac game UI."""
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        mask = cv2.inRange(gray, 0, 95)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE,
                                np.ones((5, 5), np.uint8))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                                       cv2.CHAIN_APPROX_SIMPLE)
        best = None
        best_score = 0.0
        for contour in contours:
            area = cv2.contourArea(contour)
            x, y, w, h = cv2.boundingRect(contour)
            if area < 900 or not 0.78 <= w / max(h, 1) <= 1.22:
                continue
            perimeter = cv2.arcLength(contour, True)
            circularity = 4 * np.pi * area / (perimeter * perimeter) if perimeter else 0
            if circularity < 0.78:
                continue
            cx, cy = x + w / 2, y + h / 2
            radius = (w + h) / 4
            if not 0.025 * self.screen_h <= radius <= 0.09 * self.screen_h:
                continue
            # The recorded prompt has a dark interior. Its thin outline can
            # be obscured by scenery and video compression, so shape is the
            # more reliable signal here.
            y0, y1 = max(0, int(cy - radius)), min(gray.shape[0], int(cy + radius) + 1)
            x0, x1 = max(0, int(cx - radius)), min(gray.shape[1], int(cx + radius) + 1)
            yy, xx = np.ogrid[y0:y1, x0:x1]
            distance = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) / radius
            patch = gray[y0:y1, x0:x1]
            inner = patch[distance < 0.65]
            if inner.size == 0:
                continue
            if np.median(inner) > 90:
                continue
            # The word SHAKE is bright inside the otherwise dark disc.
            text_y0, text_y1 = max(0, int(cy - radius * .25)), min(gray.shape[0], int(cy + radius * .25))
            text_x0, text_x1 = max(0, int(cx - radius * .75)), min(gray.shape[1], int(cx + radius * .75))
            text_band = gray[text_y0:text_y1, text_x0:text_x1]
            if text_band.size == 0 or np.mean(text_band > 150) < .04:
                continue
            if area > best_score:
                best_score = area
                best = (cx, cy)
        return best

    # ---- 2) reel minigame ----------------------------------------------
    def read_reel(self) -> ReelReading:
        r = self.cfg["reel"]
        region = r["region"]
        frame = self.grab(region)
        self._last_reel_frame = frame
        box = self._region_box(region)
        left = box["left"]
        right = box["left"] + box["width"]
        if not self._reel_track_present(frame):
            # On a bright scene the translucent track can lose its dark
            # background, even though the control zone and fish line remain
            # visible. Require the pale control zone, the fish marker, and a
            # horizontal band behind the zone so scenery cannot start reeling.
            detection = self._control_bar(frame, r)
            if detection is not None:
                control, on_fish = detection
                x, y, width, height = control
                if on_fish and self._light_reel_track_present(frame, control):
                    target_x = self._fish_marker_x(frame, r, control, left)
                    if target_x is not None:
                        self._track_misses = 0
                        return ReelReading(target_x, left + x + width / 2,
                                           left, right, on_fish)
            self._track_misses = getattr(self, "_track_misses", 0) + 1
            if self._track_misses >= 3:
                self._last_control_x = None
                self._last_control_rect = None
                self._last_target_x = None
            return ReelReading(None, None, left, right)
        self._track_misses = 0
        detection = self._control_bar(frame, r)
        if detection is None:
            # The fish line can still be visible when the movable bar changes
            # color or is briefly covered. Keep the two readings independent.
            previous_bar = getattr(self, "_last_control_rect", None)
            target_x = (self._fish_marker_x(frame, r, previous_bar, left)
                        if previous_bar is not None else None)
            return ReelReading(target_x, None, left, right, track_visible=True)
        control, on_fish = detection
        self._last_control_rect = control
        x, y, width, height = control
        control_x = left + x + width / 2
        target_x = self._fish_marker_x(frame, r, control, left)
        return ReelReading(target_x, control_x, left, right, on_fish,
                           track_visible=True)

    def save_reel_debug(self, path: Path, reading: ReelReading,
                        held: bool) -> None:
        """Save only the reel crop, with measured positions and input marked."""
        source = getattr(self, "_last_reel_frame", None)
        if source is None:
            return
        frame = source.copy()
        left = self._region_box(self.cfg["reel"]["region"])["left"]
        for position, color in ((reading.target_x, (0, 255, 0)),
                                (reading.control_x, (255, 180, 0))):
            if position is not None:
                x = round(position - left)
                cv2.line(frame, (x, 0), (x, frame.shape[0] - 1), color, 2)
        cv2.putText(frame, "HOLD RIGHT" if held else "RELEASE LEFT",
                    (8, 20), cv2.FONT_HERSHEY_SIMPLEX, .5, (255, 255, 255), 1)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(path), frame):
            raise OSError(f"Could not save reel debug frame to {path}")

    @staticmethod
    def _reel_track_present(frame: np.ndarray) -> bool:
        """Find the dark horizontal reel track without accepting a blank screen."""
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        dark_per_row = np.mean(gray < 55, axis=1)
        band = dark_per_row[int(frame.shape[0] * .4):int(frame.shape[0] * .9)]
        if not band.size:
            return False
        peak = float(np.max(band))
        surrounding = float(np.median(dark_per_row[:max(1, int(frame.shape[0] * .25))]))
        return .28 <= peak <= .9 and peak - surrounding >= .18

    @staticmethod
    def _light_reel_track_present(frame: np.ndarray, control: tuple) -> bool:
        """Check for a lighter track extending beyond a pale control zone."""
        x, y, width, height = control
        if width >= frame.shape[1] * .65 or y < 12:
            return False
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        center_y = min(gray.shape[0] - 1, y + height // 2)
        above_y = y - 12
        sides = ((max(0, x - 40), max(0, x - 8)),
                 (min(gray.shape[1], x + width + 8),
                  min(gray.shape[1], x + width + 40)))
        for start, end in sides:
            if end - start < 12:
                continue
            if (np.median(gray[above_y, start:end]) -
                    np.median(gray[center_y, start:end]) >= 12):
                return True
        return False

    def _control_bar(self, frame: np.ndarray, settings: dict):
        """Find the large movable zone; dark red means it missed the fish."""
        all_candidates = []
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        for lower_key, upper_key in (("control_hsv_lower", "control_hsv_upper"),
                                     ("control_dark_hsv_lower", "control_dark_hsv_upper"),
                                     ("control_dark_wrap_hsv_lower", "control_dark_wrap_hsv_upper")):
            if lower_key not in settings or upper_key not in settings:
                continue
            mask = self._mask(frame, settings[lower_key], settings[upper_key])
            join_width = max(5, int(frame.shape[1] * 0.035))
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE,
                                    np.ones((3, join_width), np.uint8))
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                                           cv2.CHAIN_APPROX_SIMPLE)
            candidates = []
            for contour in contours:
                x, y, width, height = cv2.boundingRect(contour)
                if (y < frame.shape[0] * 0.35 or
                        y > frame.shape[0] * 0.82 or
                        y + height > frame.shape[0] * 0.90 or
                        width < frame.shape[1] * 0.08 or
                        height < min(12, max(5, frame.shape[0] * .10)) or
                        width < height * 2.5):
                    continue
                # The dark track itself can acquire a reddish tint. The
                # movable red zone is visibly brighter than that track.
                if lower_key != "control_hsv_lower" and \
                        np.median(gray[y:y + height, x:x + width]) < 38:
                    continue
                candidates.append((x, y, width, height))
            # Prefer a white zone when present, but keep dark candidates for
            # tracking after the game's failure state changes its color.
            all_candidates.extend((rect, lower_key == "control_hsv_lower")
                                  for rect in candidates)
        if not all_candidates:
            return None
        previous = getattr(self, "_last_control_rect", None)
        def score(item):
            rect, bright = item
            x, y, width, height = rect
            if previous is None:
                return (bright, width * height)
            px, py, pw, ph = previous
            # The bar can jump farther than 20% of the crop between frames.
            # Prefer its familiar size and row, but allow a distant match.
            return (bright,
                    -abs(width - pw) * .4 - abs(y - py) * 2
                    - abs((x + width / 2) - (px + pw / 2)) * .03
                    + width * height / max(1, frame.size) * 10)
        rect, on_fish = max(all_candidates, key=score)
        self._last_control_x = rect[0] + rect[2] / 2
        self._control_misses = 0
        return rect, on_fish

    def _fish_marker_x(self, frame: np.ndarray, settings: dict,
                       control: tuple, left_offset: int) -> Optional[float]:
        """Find the tall blue-gray fish line where it crosses the track."""
        _, bar_y, _, bar_height = control
        raw_mask = self._mask(frame, settings["target_hsv_lower"],
                              settings["target_hsv_upper"])
        mask = raw_mask
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN,
                                np.ones((3, 3), np.uint8))
        # Screen-recording compression can split the dark fish line into short
        # pieces. Reconnect vertical fragments without joining nearby bars.
        join_height = max(7, int(frame.shape[0] * 0.30))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE,
                                np.ones((join_height, 3), np.uint8))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                                       cv2.CHAIN_APPROX_SIMPLE)
        candidates = []
        for contour in contours:
            x, y, width, height = cv2.boundingRect(contour)
            if (height < max(8, bar_height * 0.25) or
                    width > max(20, bar_height * 1.5) or
                    y > bar_y + bar_height or y + height < bar_y):
                continue
            candidates.append((contour, x, y, width, height))
        if not candidates:
            # The fish line sometimes touches the blue avatar bubble. Then
            # contour detection sees one wide blob. A narrow, tall spike in
            # the original color mask still locates the line.
            y0 = max(0, bar_y - 12)
            y1 = min(frame.shape[0], bar_y + bar_height + 12)
            counts = np.count_nonzero(raw_mask[y0:y1], axis=0)
            strong = np.flatnonzero(counts >= max(12, bar_height * 1.2))
            if strong.size:
                peaks = []
                for group in np.split(strong, np.where(np.diff(strong) > 1)[0] + 1):
                    if group.size > max(20, bar_height * .6):
                        continue
                    x = int(group[np.argmax(counts[group])])
                    neighbors = np.r_[counts[max(0, x - 30):max(0, x - 12)],
                                      counts[min(len(counts), x + 12):min(len(counts), x + 30)]]
                    if neighbors.size and counts[x] >= max(1.5 * np.median(neighbors),
                                                          max(12, bar_height * 1.2)):
                        peaks.append(x)
                if peaks:
                    previous = getattr(self, "_last_target_x", None)
                    x = (min(peaks, key=lambda p: abs(left_offset + p - previous))
                         if previous is not None else
                         max(peaks, key=lambda p: counts[p]))
                    target_x = left_offset + x
                    self._last_target_x = target_x
                    self._target_misses = 0
                    return target_x
            self._target_misses = getattr(self, "_target_misses", 0) + 1
            return None
        previous = getattr(self, "_last_target_x", None)
        if previous is not None:
            nearby = [item for item in candidates
                      if abs(left_offset + item[1] + item[3] / 2 - previous)
                      < frame.shape[1] * .18]
            if nearby:
                candidates = nearby
            # Fish can dart across more than 18% of the crop in one frame.
            # Do not drop a visible line merely because it moved quickly.
        contour, x, y, width, height = max(
            candidates,
            key=lambda item: (item[4] - (abs(left_offset + item[1] + item[3] / 2
                                             - previous) * .05 if previous is not None else 0)))
        # The fish icon above the track may lean. Use the straight portion
        # crossing the bar to locate the actual line.
        isolated = np.zeros_like(mask)
        cv2.drawContours(isolated, [contour], -1, 255, -1)
        crossing = isolated[max(y, bar_y):min(y + height, bar_y + bar_height),
                            x:x + width]
        positions = np.where(crossing > 0)[1]
        if positions.size == 0:
            self._target_misses = getattr(self, "_target_misses", 0) + 1
            return None
        target_x = left_offset + x + float(np.median(positions))
        self._last_target_x = target_x
        self._target_misses = 0
        return target_x

    # ---- 3) progress bar -----------------------------------------------
    def read_progress(self) -> Optional[float]:
        p = self.cfg["reel"].get("progress", {})
        if not p.get("enabled", False):
            return None
        frame = self.grab(p["region"])
        mask = self._mask(frame, p["hsv_lower"], p["hsv_upper"])
        filled = float((mask > 0).sum())
        total = float(mask.size)
        return filled / total if total else 0.0
