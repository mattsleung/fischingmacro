#!/bin/bash
# ============================================================
#  Fisch AI Macro - macOS launcher
#  Double-click (or run in Terminal) to set up and start.
#  NOTE: macOS needs Accessibility + Screen Recording permission
#        granted to your Terminal app (System Settings > Privacy).
# ============================================================
cd "$(dirname "$0")" || exit 1

if [ ! -d ".venv" ]; then
    echo "[setup] Creating virtual environment..."
    python3 -m venv .venv
    source .venv/bin/activate
    echo "[setup] Installing dependencies..."
    python -m pip install --upgrade pip
    pip install -r requirements.txt
else
    source .venv/bin/activate
fi

echo
echo "Starting macro. Focus Roblox: F7 toggles Plaguereaver (0.5s hold/release), F8 starts/stops fishing, F9 quits."
echo
python src/macro.py
