"""A one-shot, timed cast window. It never runs shake or reel automation."""

from __future__ import annotations

import json
import statistics
import time
from collections import deque
from pathlib import Path
from typing import Callable


def cast_once(config: dict, input_device, monitor: dict,
              sleep: Callable[[float], None] = time.sleep) -> None:
    """Make exactly one cast, then always release the mouse button."""
    cast = config["cast"]
    hold = float(config["timings"].get(
        "perfect_cast_hold_seconds", config["timings"]["cast_hold_seconds"]))
    if not 0.05 <= hold <= 5.0:
        raise ValueError("Perfect cast hold time must be between 0.05 and 5 seconds.")
    x = int(monitor["left"] + float(cast["click_x_frac"]) * monitor["width"])
    y = int(monitor["top"] + float(cast["click_y_frac"]) * monitor["height"])
    input_device.move(x, y)
    try:
        input_device.hold_left()
        sleep(hold)
    finally:
        input_device.release_left()


def cast_at_meter_target(config: dict, input_device, monitor: dict,
                         read_fill: Callable[[], float | None],
                       pass_number: int = 1,
                       now: Callable[[], float] = time.monotonic,
                       sleep: Callable[[float], None] = time.sleep,
                       lead_ms: float | None = None,
                       on_sample: Callable[[dict], None] | None = None,
                       should_continue: Callable[[], bool] | None = None) -> int:
    """Return the release pass (1 or 2), or 0 when the target was not reached."""
    cast = config["cast"]
    limit = float(config["timings"].get("perfect_cast_max_hold_seconds", 1.5))
    target = float(config["timings"].get("perfect_cast_target_fill", .97))
    lead = float(config["timings"].get("perfect_cast_lead_ms", 25)
                 if lead_ms is None else lead_ms)
    max_speed = float(config["timings"].get(
        "perfect_cast_max_meter_speed_per_s", 4))
    if not 0.2 <= limit <= 5.0:
        raise ValueError("Perfect cast maximum hold must be between 0.2 and 5 seconds.")
    if not .9 <= target <= 1.0:
        raise ValueError("Cast target must be between 0.9 and 1.0.")
    if pass_number not in (1, 2):
        raise ValueError("Cast pass must be 1 or 2.")
    if not 0 <= lead <= 100:
        raise ValueError("Cast reaction lead must be between 0 and 100 ms.")
    if not 1 <= max_speed <= 100:
        raise ValueError("Maximum meter speed must be between 1 and 100 per second.")
    x = int(monitor["left"] + float(cast["click_x_frac"]) * monitor["width"])
    y = int(monitor["top"] + float(cast["click_y_frac"]) * monitor["height"])
    input_device.move(x, y)
    start = now()
    pass_high = False
    passes_completed = 0
    recent_positions = deque(maxlen=5)
    try:
        input_device.hold_left()
        while now() - start < limit:
            if should_continue is not None and not should_continue():
                return 0
            read_start = now()
            fill = read_fill()
            read_end = now()
            sample_time = (read_start + read_end) / 2
            velocity = 0.0
            projected = None
            missed_two = False
            reached = False
            accepted = True
            if fill is not None:
                fill = max(0.0, min(1.0, fill))
                previous = recent_positions[-1] if recent_positions else None
                dt = sample_time - previous[0] if previous is not None else 0
                accepted = not (previous is not None and .003 <= dt <= .25
                                and abs(fill - previous[1]) > max_speed * dt + .05)
                changed = accepted and (previous is None or abs(fill - previous[1]) >= .003)
                if changed:
                    recent_positions.append((sample_time, fill))
                if changed and previous is not None:
                    points = list(recent_positions)
                    slopes = [(b[1] - a[1]) / (b[0] - a[0])
                              for a, b in zip(points[:-1], points[1:])
                              if .003 <= b[0] - a[0] <= .25]
                    if slopes:
                        velocity = max(-max_speed, min(max_speed,
                                       statistics.median(slopes[-3:])))
                # The captured pixels are slightly older than the end of the
                # read. Add that measured age to the calibrated input lead.
                effective_lead = lead / 1000 + max(0.0, read_end - sample_time)
                projected = min(1.0, fill + max(0.0, velocity) * effective_lead)
                if accepted and fill >= .85:
                    pass_high = True
                if accepted and pass_high and fill < .70:
                    pass_high = False
                    passes_completed += 1
                    if passes_completed >= 2:
                        missed_two = True
                rising = changed and (previous is None or fill > previous[1])
                reached = (rising and fill >= target) or (rising and fill >= .85
                           and velocity > .05 and projected >= target)
            if on_sample is not None:
                on_sample({"time_ms": round((read_end - start) * 1000, 2),
                           "read_ms": round((read_end - read_start) * 1000, 2),
                           "fill": None if fill is None else round(fill, 4),
                           "accepted": accepted,
                           "velocity_per_s": round(velocity, 3),
                           "projected_fill": None if projected is None else round(projected, 4)})
            if missed_two:
                return 0
            if reached and (pass_number == 1 or passes_completed >= 1):
                return passes_completed + 1
            sleep(.005)
        return 0
    finally:
        input_device.release_left()


def main() -> None:
    try:
        import tkinter as tk
    except ImportError as exc:
        raise SystemExit("Tkinter is unavailable. Install a Python build with Tk support.") from exc

    from mss import mss
    from input_controller import InputController
    from paths import resolve_config_path

    config_path = Path(resolve_config_path())
    config = json.loads(config_path.read_text(encoding="utf-8"))

    root = tk.Tk()
    root.title("Fisch: Cast Once")
    root.resizable(False, False)
    status = tk.StringVar(value="Press the button, then focus Roblox during the countdown.")
    tk.Label(root, text="One cast only — no shaking or reeling", padx=20,
             pady=10).pack()
    tk.Label(root, text="Perfect timing must be calibrated on your Mac.",
             padx=20).pack()
    tk.Label(root, textvariable=status, padx=20, pady=8,
             wraplength=360).pack()

    def do_cast() -> None:
        try:
            with mss() as screen:
                monitors = screen.monitors
                index = int(config.get("monitor", 1))
                if index < 1 or index >= len(monitors):
                    raise ValueError(f"Monitor {index} is unavailable. Check config.json.")
                cast_once(config, InputController(), monitors[index])
            status.set("Cast complete. Idle; press the button for another cast.")
        except Exception as exc:
            status.set(f"Cast failed: {exc}")
        finally:
            button.config(state="normal")

    def countdown(seconds: int) -> None:
        if seconds == 0:
            status.set("Casting once…")
            root.update_idletasks()
            do_cast()
        else:
            status.set(f"Focus Roblox now. Casting in {seconds}…")
            root.after(1000, countdown, seconds - 1)

    def start() -> None:
        button.config(state="disabled")
        countdown(max(0, int(config.get("perfect_cast", {}).get(
            "focus_delay_seconds", 3))))

    button = tk.Button(root, text="Perfect Cast (once)", command=start,
                       padx=20, pady=10)
    button.pack(pady=(8, 20))
    root.mainloop()


if __name__ == "__main__":
    main()
