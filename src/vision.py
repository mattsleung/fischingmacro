"""
vision.py
---------
The local, forever-free "AI" of the macro: a computer-vision engine built on
OpenCV. No cloud, no API keys, no cost. It grabs pixels from your screen and
answers three questions the macro needs:

  1. find_shake_click()  -> center of the blue/cyan "Shake!" ring, if visible
  2. read_reel()         -> where is the target (fish) and the player marker?
  3. read_progress()     -> is the catch progress bar full yet?

Everything is driven by HSV color ranges in config.json so you can tune it to
your resolution / UI theme without touching code (use calibrate.py to help).
"""

from __future__ import annotations

from dataclasses import dataclass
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
            perimeter = cv2.arcLength(c, True)
            if perimeter == 0 or 4 * np.pi * area / (perimeter * perimeter) < 0.65:
                continue
            (cx, cy), radius = cv2.minEnclosingCircle(c)
            if radius < 10:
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
                    patch[center].mean() > 0.20 or patch[border].mean() < 0.20):
                continue
            best_area = area
            best = (cx, cy)

        if best is None:
            return None

        box = self._region_box(region)
        return (int(box["left"] + best[0]), int(box["top"] + best[1]))

    # ---- 2) reel minigame ----------------------------------------------
    def read_reel(self) -> ReelReading:
        r = self.cfg["reel"]
        region = r["region"]
        frame = self.grab(region)
        box = self._region_box(region)
        left = box["left"]
        right = box["left"] + box["width"]
        control = self._control_bar(frame, r)
        if control is None:
            return ReelReading(None, None, left, right)
        x, y, width, height = control
        control_x = left + x + width / 2
        target_x = self._fish_marker_x(frame, r, control, left)
        return ReelReading(target_x, control_x, left, right)

    def _control_bar(self, frame: np.ndarray, settings: dict):
        """Find the long bright movable zone, joining it across the fish line."""
        mask = self._mask(frame, settings["control_hsv_lower"],
                          settings["control_hsv_upper"])
        join_width = max(5, int(frame.shape[1] * 0.035))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE,
                                np.ones((3, join_width), np.uint8))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                                       cv2.CHAIN_APPROX_SIMPLE)
        candidates = []
        for contour in contours:
            x, y, width, height = cv2.boundingRect(contour)
            if (y < frame.shape[0] * 0.35 or width < frame.shape[1] * 0.08 or
                    height < 3 or width < height * 2.5):
                continue
            candidates.append((x, y, width, height))
        if not candidates:
            return None
        return max(candidates, key=lambda rect: rect[2] * rect[3])

    def _fish_marker_x(self, frame: np.ndarray, settings: dict,
                       control: tuple, left_offset: int) -> Optional[float]:
        """Find the tall blue-gray fish line where it crosses the track."""
        _, bar_y, _, bar_height = control
        mask = self._mask(frame, settings["target_hsv_lower"],
                          settings["target_hsv_upper"])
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
            if (height < max(10, bar_height * 0.8) or
                    width > max(20, bar_height * 1.5) or
                    y > bar_y + bar_height or y + height < bar_y):
                continue
            candidates.append((contour, x, y, width, height))
        if not candidates:
            return None
        contour, x, y, width, height = max(candidates,
                                           key=lambda item: item[4])
        # The fish icon above the track may lean. Use the straight portion
        # crossing the bar to locate the actual line.
        isolated = np.zeros_like(mask)
        cv2.drawContours(isolated, [contour], -1, 255, -1)
        crossing = isolated[max(y, bar_y):min(y + height, bar_y + bar_height),
                            x:x + width]
        positions = np.where(crossing > 0)[1]
        if positions.size == 0:
            return None
        return left_offset + x + float(np.median(positions))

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
