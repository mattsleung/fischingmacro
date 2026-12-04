"""A one-shot, timed cast window. It never runs shake or reel automation."""

from __future__ import annotations

import json
import time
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
                       now: Callable[[], float] = time.monotonic,
                       sleep: Callable[[float], None] = time.sleep) -> bool:
    """Release as rising white fill approaches green; False on timeout."""
    cast = config["cast"]
    limit = float(config["timings"].get("perfect_cast_max_hold_seconds", 1.5))
    target = float(config["timings"].get("perfect_cast_target_fill", .97))
    lead = float(config["timings"].get("perfect_cast_release_lead_seconds", .04))
    if not 0.2 <= limit <= 5.0:
        raise ValueError("Perfect cast maximum hold must be between 0.2 and 5 seconds.")
    if not .7 <= target <= 1.0 or not 0 <= lead <= .15:
        raise ValueError("Cast target must be 0.7..1.0 and release lead 0..0.15 seconds.")
    x = int(monitor["left"] + float(cast["click_x_frac"]) * monitor["width"])
    y = int(monitor["top"] + float(cast["click_y_frac"]) * monitor["height"])
    input_device.move(x, y)
    last_fill = None
    last_time = None
    valid_frames = 0
    start = now()
    try:
        input_device.hold_left()
        while now() - start < limit:
            fill = read_fill()
            current_time = now()
            if fill is not None:
                valid_frames += 1
                velocity = 0.0
                if last_fill is not None and current_time > last_time:
                    velocity = max(-3.0, min(3.0,
                        (fill - last_fill) / (current_time - last_time)))
                if valid_frames >= 2 and velocity >= 0 and \
                        fill + velocity * lead >= target:
                    return True
                last_fill, last_time = fill, current_time
            else:
                valid_frames = 0
                last_fill = last_time = None
            sleep(.015)
        return False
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
