"""Read cast-result text and adjust future releases only from clear feedback."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np


def classify_result(text: str) -> str | None:
    words = re.findall(r"[A-Z]+", text.upper())
    if any("PERFECT" in word for word in words):
        return "Perfect"
    if any("GOOD" in word for word in words):
        return "Good"
    # Tesseract sometimes reads the stylized "Meh.." as "Mert.".
    if any(word == "FINE" for word in words):
        return "Fine"
    if any(word in {"MEH", "MERT"}
           for word in words):
        return "Meh"
    return None


def recognize_result(png: bytes | None) -> tuple[str | None, str]:
    """OCR the small yellow result label; unclear text stays unconfirmed."""
    if not shutil.which("tesseract"):
        return None, "tesseract unavailable"
    if not png:
        return None, "capture unavailable"
    frame = cv2.imdecode(np.frombuffer(png, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        return None, "invalid image"
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array([15, 25, 100], np.uint8),
                       np.array([50, 255, 255], np.uint8))
    if cv2.countNonZero(mask) < 20:
        return None, "no yellow result text"
    mask = cv2.resize(mask, None, fx=5, fy=5,
                      interpolation=cv2.INTER_NEAREST)
    ok, encoded = cv2.imencode(".png", mask)
    if not ok:
        return None, "image encoding failed"
    try:
        process = subprocess.run(
            ["tesseract", "stdin", "stdout", "--psm", "7"],
            input=encoded.tobytes(), capture_output=True, timeout=3,
            check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"OCR failed: {exc}"
    raw = process.stdout.decode("utf-8", errors="replace").strip()
    return classify_result(raw), raw


def adjusted_guess(target: float, pass_number: int, result: str | None,
                   previous: str | None, direction: int) -> tuple[float, int, int]:
    """Try a second rise after a bad first pass, then tune the fill threshold.

    Results cannot tell us whether a cast was early or late. This is a bounded
    experiment, not a guarantee of a Perfect rating.
    """
    scores = {"Meh": 0, "Fine": 1, "Good": 2, "Perfect": 3}
    if result not in scores or result == "Perfect":
        return target, pass_number, direction
    if pass_number == 1:
        return target, 2, direction
    if previous in scores and scores[result] <= scores[previous]:
        direction = -direction
        pass_number = 1
    candidate = target + direction * .01
    if not .97 <= candidate <= .995:
        direction = -direction
        candidate = target + direction * .01
    return round(max(.97, min(.995, candidate)), 3), pass_number, direction


def append_history(path: Path, record: dict) -> None:
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, sort_keys=True) + "\n")
