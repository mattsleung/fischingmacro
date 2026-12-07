# 🎣 Fisch AI Macro

**Update 1.4 (Mac test build):** Reel tracking now follows the fish line when
its color or visible length changes, keeps steering through brief missed
readings, and checks for the reel track so scenery is not mistaken for the
minigame. Balancing uses movement of both the fish and control bar. These
changes were checked against supplied recordings and automated tests; live
catch performance on your Mac still needs your test.

A hands-free **autopilot** for the Roblox game **Fisch**. It watches your screen with
a lightweight local vision engine and plays the whole fishing loop for you — cast,
shake, and reel — while an optional **Hugging Face cloud AI** grades each catch and
auto-favorites the good ones. All so you rack up as many good catches as possible
while AFK.

- **Hybrid "AI", built for weak PCs.**
  - **Local + featherweight:** the real-time cast/shake/reel control is plain
    [OpenCV](https://opencv.org/) color detection — ~1% CPU, **no GPU**, runs on
    any potato PC. (It reacts in milliseconds; a cloud call here would be far too
    slow, so this part stays local by design.)
  - **Cloud when it counts:** deciding *"is this a good catch?"* runs on the
    **[Hugging Face Inference API](https://huggingface.co/inference-api)** once per
    fish — so the heavy model runs on their servers, **not your PC**. Optional, and
    free-tier friendly.
- **Cross-platform.** Works on **Windows** and **macOS**. (Linux is intentionally
  not supported, per request.)
- **Fully automatic.** One hotkey starts it; it does the rest and prints a live
  catches-per-hour counter plus how many "good" catches it kept.

> ⚠️ **Please read before using.** Automating a Roblox game can violate Roblox's
> Terms of Service and may result in your account being banned. This tool only
> reads your screen and moves your real mouse (it does **not** inject code, read
> game memory, or modify Roblox). Use it at your own risk, ideally on an account
> you're willing to lose. You are responsible for how you use it.

---

## How it works

A tiny state machine drives everything:

```
CAST → WAIT FOR BITE → SHAKE (click the blue ring, if shown) → REEL (keep white bar on fish line)
     → [Hugging Face grades the catch → favorite if good] → repeat
```

1. **Cast** – clicks/holds at your cast point to throw the rod.
2. **Shake** – the vision engine finds the blue/cyan circular "Shake!" prompt
   in its configured region and clicks its center. Some rods skip this prompt;
   the macro can move directly to reeling when it sees the large reel track or
   its markers. It waits briefly for both the fish line and control bar before
   moving the mouse. Prompt clicks are spaced apart so the game can respond.
   If neither prompt nor reel UI appears for five seconds, it retries the cast
   up to three times before pausing with an explanation in Terminal.
3. **Reel** – it tracks the narrow fish line and wide control zone, which can
   turn dark red when it misses the fish. Holding left-click moves the zone
   right; releasing moves it left. The macro uses full input to catch up when
   far away and uses smaller corrections near the center of the fish. After the
   reel UI disappears, it waits for the catch animation before casting again.
   If that cast is not accepted, the shake/reel watchdog retries it.
4. **Grade (optional, cloud)** – it screenshots the caught-fish popup and asks the
   Hugging Face model whether it's a good/rare catch; if so, it presses your
   favorite key to keep it.

Everything the vision engine looks for (screen regions + colors) lives in
`config.json`, so you can tune it to any resolution or UI theme without editing code.

### Reel troubleshooting

If the bar still stops following the fish, set `debug.save_reel_frames` to
`true` in `config.json`, restart the macro, and make one short fishing attempt.
The `reel_debug` folder will contain up to 120 images of **only the reel area**,
spaced at least 0.25 seconds apart. A green line marks the detected fish, a
blue-orange line marks the control bar, and the text shows whether the macro
held or released the mouse. A missing line means that marker was not detected
in that frame. Set the option back to `false` after collecting the images;
delete the folder when you no longer need it. The macro does not upload these
images.

---

## Quick start

### Option A — standalone app / exe (no Python needed to run)

You can package everything into a **double-clickable `.exe` (Windows)** or **`.app`
(macOS)** so it runs on any machine without installing Python.

**Build it once:**

| OS | Do this |
|----|---------|
| Windows | Double-click **`build.bat`** |
| macOS | Run **`./build.command`** (or double-click it) |

When it finishes you'll find your programs in the **`dist/`** folder:

```
dist/FischMacro.exe      dist/FischCalibrate.exe        (Windows)
dist/FischMacro.app      dist/FischCalibrate.app        (macOS)
```

- **`FischMacro`** — the autopilot. Double-click it, focus Roblox, press **F8**.
- **`FischCalibrate`** — run once to tune regions/colors to your screen.
- A `config.json` (and `fischmacro.log` on macOS) is created next to the app on
  first launch — edit `config.json` any time to fine-tune.

> macOS note: the first time, **right-click the app → Open** to get past Gatekeeper,
> and grant **Accessibility** + **Screen Recording** to the app in
> *System Settings → Privacy & Security*. Because the `.app` has no console window,
> status is written to `fischmacro.log` next to the app.
> The `.exe`/`.app` must be built **on the OS you'll run it on** (build the `.exe`
> on Windows, the `.app` on macOS — PyInstaller does not cross-compile).

### Option B — run from source

### Windows
1. Install [Python 3.10+](https://www.python.org/downloads/) (check **"Add to PATH"**).
2. **Double-click `run.bat`.** First run auto-installs everything into a local `.venv`.
3. Open Roblox → Fisch, then in the macro window follow the hotkeys.

### macOS
1. Install Python 3.10+ (`brew install python` or python.org).
2. Grant your Terminal app permission under **System Settings → Privacy & Security**:
   - **Accessibility** (to move the mouse)
   - **Screen Recording** (to see the screen)
3. In Terminal: `./run.command` (or double-click it).
4. Open Roblox → Fisch and use the hotkeys.

### Hotkeys
| Key | Action |
|-----|--------|
| **F7** | Cast once, then return to idle without shaking or reeling |
| **F8** | Start / stop the autopilot |
| **F9** | Quit the program |

*(Change these in `config.json` under `"hotkeys"`.)*

### One cast without the fishing automation

In the regular macro, focus Roblox and press **Fn+F7** on a Mac to cast once.
The macro then returns to idle. **Fn+F8** starts the full fishing loop with a
quick timed cast, then watches for shake and reel. Its hold duration comes from
`timings.cast_hold_seconds` (default 0.35 seconds). It does not wait for a
Perfect rating or run cast-result OCR during automatic fishing.

**Fn+F7** uses the vertical cast meter's **white fill** rising toward its green
top. The detector uses several distinct meter positions to estimate how fast it is
rising. Starting with a 25 ms reaction lead, it predicts where the fill will be
when the mouse release takes effect, and releases while the bar is still rising.
Fast rises therefore get a larger *distance* lead than slow rises. If the first
rise falls short of the target, it can watch one more rise. It never waits for
a third rise, and releases safely after 4.5 seconds. The meter region, bottom
position, 99.5% top target, and `timings.perfect_cast_lead_ms` default are in
`config.json`.

With Tesseract installed, the macro reads the yellow result text above your
character after release. On a Mac with Homebrew, install it with:

```bash
brew install tesseract
```

If Tesseract is missing or the label is unclear, the result is **unconfirmed**
and the next guess stays the same. The reader recognizes Meh, Fine, Good,
Great, Amazing, and Perfect. A clear non-Perfect result adjusts the reaction
lead by 5 ms for the next cast, initially trying an earlier release because
your fast casts have been late. If a trial gets worse, it reverses direction.
One miss after a Perfect result does not change the saved lead. The label does
not say whether the cast was early or late, so this learning rule is an
experiment, not a guarantee.

Each visual cast appends a line to `cast_history.jsonl` in the project folder.
The line records the result and raw text, approximate hold time, every meter
fill, measured rise speed, predicted fill, OCR read times, and which pass was
used. The next reaction lead is saved in `cast_tuning.json` beside it. Both
files stay on your Mac and are ignored by Git. A saved Update 1.3 lead is
loaded **before the first cast after restarting**. Older tuning files used a
different rule, so Update 1.3 starts a new lead calibration once and keeps
the history file. To reset the lead deliberately, quit the macro and delete
`cast_tuning.json`. The separate cast button below still uses its fixed hold
time; it does not use these measurements. No timing rule can promise a Perfect
rating on every cast when game frames, input delay, or rod behavior change.

To see how many casts actually earned Perfect, including the first cast of
each day, run this read-only report from the project folder:

```bash
.venv-mac314/bin/python src/cast_report.py
```

The separate button window is also available if you prefer a clickable button:

To open the separate **Perfect Cast (once)** button, run
`python src/perfect_cast.py` from the project folder using the Python environment
where you installed `requirements.txt`. On the Apple Silicon setup described in
`docs/MAC_SETUP.md`, the command is:

```bash
.venv-mac314/bin/python src/perfect_cast.py
```

Click the button, then focus Roblox during the three-second countdown. The
window makes one cast and returns to idle. It never starts shake or reel
automation. Close any running autopilot first. You can click the button again
for another single cast. This separate window uses the fixed
`timings.perfect_cast_hold_seconds` setting and does not watch the meter.

If the window says Tkinter is unavailable, use a Python build with Tk support.

---

## Calibration (2 minutes — highly recommended)

Default settings are a starting guess. To make detection reliable on **your**
screen, run the calibrator once:

```bash
# Windows
.venv\Scripts\activate && python src\calibrate.py

# macOS
source .venv/bin/activate && python src/calibrate.py
```

- **Regions:** a screenshot opens — drag a box around (a) the area where the
  "Shake!" prompt appears, (b) the reeling bar, (c) optionally the progress bar.
  Press **Enter** to save each. A small popup confirms each save. Regions are
  written straight into `config.json`.
- **Colors:** for each named target (shake prompt, fish marker, control marker)
  click a few pixels of that color on the screenshot, then press **Q**. The tool
  writes the HSV range directly into `config.json` and shows a brief summary
  popup. Press **ESC** to skip a target. Everything works without a console —
  so it's safe to run as a double-clickable `.app`/`.exe` too.

---

## Hugging Face cloud brain (optional)

The local vision engine is enough for the real-time stuff (cast/shake/reel), but
**knowing whether a catch is good** is where a real model helps. We offload that
one question to [Hugging Face](https://huggingface.co/) — it runs on *their*
servers, so you don't need a good PC.

### 1. Get a free token

1. Create a free account at <https://huggingface.co/join>.
2. Go to **Settings → Access Tokens** and create a **Read** token.
3. Paste it into `config.json`:
   ```json
   "huggingface": {
     "enabled": true,
     "api_token": "hf_...your token...",
     ...
   }
   ```
   …or set the environment variable `HF_API_TOKEN=hf_...` (preferred — keeps
   the token out of the config file).

### 2. Configure what counts as "good"

`config.json` → `huggingface.candidate_labels` is the list of descriptions the
model scores the caught-fish popup against. Edit them to match the fish you
care about, then list the ones you want to keep in `good_labels`:

```json
"candidate_labels": [
  "a rare or legendary shiny fish",
  "a common ordinary fish",
  "junk trash or an old boot"
],
"good_labels": ["a rare or legendary shiny fish"],
"min_confidence": 0.45
```

### 3. Tell it what to do

`config.json` → `catch`:

```json
"catch": {
  "region": { "x": 0.33, "y": 0.30, "w": 0.34, "h": 0.40 },
  "favorite_key": "f",
  "act_on_good": true,
  "act_after_seconds": 0.4
}
```

- `region` — where the caught-fish popup appears on your screen (fractions 0..1).
- `favorite_key` — the key Fisch uses to favorite a fish (default `f`).
- `act_on_good` — if `true`, the macro presses `favorite_key` on good catches.
- `act_after_seconds` — how long to wait after the catch before screenshotting
  (so the popup has time to fully appear).

If HF is disabled or the call fails, the macro just keeps every catch — it never
blocks fishing.

---

## Tuning cheatsheet (`config.json`)

| Setting | What it does |
|--------|--------------|
| `cast.click_x_frac` / `click_y_frac` | Where the rod is cast (0..1 of screen). |
| `shake.hsv_lower/upper` | Color of the blue/cyan "Shake!" ring; dark circular prompts are detected separately. |
| `shake.min_blob_area` | Ignore blobs smaller than this (kills noise). |
| `shake.click_interval_seconds` | Minimum pause between shake clicks. |
| `reel.target_hsv_*` | Color of the narrow blue-gray fish line. |
| `reel.control_hsv_*` | Color of the wide white control zone. |
| `reel.control_dark_hsv_*` / `control_dark_wrap_hsv_*` | Both red hue ranges of the large moving bar after it misses the fish. |
| `reel.deadzone_frac` | Width of the central zone where the macro uses short clicks to steady the bar. |
| `reel.hold_bias` | Fraction of each central pulse spent holding (0..1, default 0.5). |
| `reel.lookahead_seconds` | How far ahead to predict the bar's position before switching direction. |
| `reel.pulse_seconds` | Length of each hold/release cycle near the fish line. |
| `reel.min_switch_seconds` | Minimum time between direction changes near the fish; large misses override it. |
| `reel.catchup_frac` | Distance from the fish beyond which the macro holds or releases continuously to catch up. |
| `reel.progress.enabled` | Experimental progress-bar detection; leave disabled until calibrated. |
| `timings.*` | All the delays/timeouts, in seconds. |
| `timings.shake_idle_retry_seconds` / `max_no_ui_retries` | How long to wait for shake/reel UI and how many casts to retry before pausing. Increase the wait for slow lure rods. |
| `timings.post_reel_cooldown_seconds` | Wait after the reel bar disappears before attempting the next cast. |
| `timings.reel_start_timeout_seconds` | Return to shake detection when a reel handoff was false and the large track is absent. |
| `timings.reel_marker_timeout_seconds` | Pause with a calibration hint if the large track remains visible but its fish/control markers cannot be read. |
| `catch.region` | Where the caught-fish popup appears (for the HF brain). |
| `catch.favorite_key` | Key to press on a good catch (Fisch's default: `f`). |
| `catch.act_on_good` | Auto-press favorite key when HF says "good". |
| `huggingface.enabled` | Turn on the cloud catch-grader. |
| `huggingface.api_token` | Your HF token (or set `HF_API_TOKEN` env var). |
| `huggingface.candidate_labels` | Descriptions the model scores the catch against. |
| `huggingface.good_labels` | Which of those count as "keep this fish". |
| `huggingface.min_confidence` | Minimum score (0..1) before we call it good. |

**Reeling too far right?** Lower `hold_bias`. **Too far left?** Raise it.
The controller also learns the observed left and right movement speeds and
adjusts its balance near the fish line.
**Still wobbling around the fish line?** Try a small change to `lookahead_seconds`
or `deadzone_frac`, then test one catch at a time.

---

## Project layout

```
config.json              # all tunable settings (regions, colors, timings, hotkeys)
requirements.txt         # dependencies
fischmacro.spec          # PyInstaller build recipe (exe / app)
build.bat                # Windows: build standalone .exe files
build.command            # macOS: build standalone .app bundles
run.bat                  # Windows one-click launcher (run from source)
run.command              # macOS one-click launcher (run from source)
src/
  macro.py               # state machine + entry point (run this)
  vision.py              # local CV "AI": shake/reel/progress detection
  hf_client.py           # optional Hugging Face cloud brain (catch grading)
  input_controller.py    # cross-platform mouse + keyboard control (Windows/macOS)
  calibrate.py           # interactive region + color calibration tool
  paths.py               # config/log path resolution (source & frozen builds)
```

---

## Troubleshooting

- **Clicks don't register in Roblox (Windows):** run the macro window "as
  Administrator" — some setups require it for input to reach the game.
- **Nothing happens on macOS:** you almost certainly need to grant
  Accessibility **and** Screen Recording permissions, then fully restart Terminal.
- **It clicks the wrong spot / never finds the prompt:** run `calibrate.py` and
  re-pick the regions/colors for your resolution.
- **Play windowed (not fullscreen)** and keep the fishing UI unobstructed for
  the most reliable detection.
- **HF says "no API token" but I set one:** make sure the token is either in
  `config.json` → `huggingface.api_token` **or** the `HF_API_TOKEN` environment
  variable — not both empty. Tokens are never printed or logged.
- **HF keeps returning errors / "keeping catch":** the free tier cold-starts
  models (~10-30 s first call) and rate-limits bursts. The macro treats every
  failure as "keep the catch" so fishing never stalls — if you see this
  constantly, lower the frequency by raising `catch.act_after_seconds` or
  temporarily setting `huggingface.enabled: false`.
