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
    if any("AMAZING" in word for word in words):
        return "Amazing"
    if any("GREAT" in word for word in words):
        return "Great"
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


def adjusted_lead(lead_ms: float, result: str | None,
                  previous: str | None, direction: int) -> tuple[float, int]:
    """Tune reaction lead cautiously from clear ratings, starting earlier.

    A grade alone does not reveal early versus late. If a trial gets worse,
    reverse direction. Preserve a proven Perfect setting through one miss.
    """
    scores = {"Meh": 0, "Fine": 1, "Good": 2, "Great": 3,
              "Amazing": 4, "Perfect": 5}
    if result not in scores or result == "Perfect" or previous == "Perfect":
        return lead_ms, direction
    if previous in scores and scores[result] < scores[previous]:
        direction = -direction
    candidate = lead_ms + direction * 5
    if not 0 <= candidate <= 70:
        direction = -direction
        candidate = lead_ms + direction * 5
    return max(0, min(70, candidate)), direction


def append_history(path: Path, record: dict) -> None:
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, sort_keys=True) + "\n")
