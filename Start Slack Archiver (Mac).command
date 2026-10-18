#!/bin/bash
# Double-click this file to open Slack Archiver.
# The first time, it sets up a private Python environment in the ".venv" folder (needs internet, about a minute).
cd "$(dirname "$0")" || exit 1

VENV_PY=".venv/bin/python"

if [ ! -x "$VENV_PY" ]; then
    echo "Setting up Slack Archiver for the first time..."
    SYS_PY=""
    for candidate in python3 /usr/local/bin/python3 /opt/homebrew/bin/python3 python; do
        if command -v "$candidate" >/dev/null 2>&1 &&
           "$candidate" -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >/dev/null 2>&1; then
            SYS_PY="$candidate"
            break
        fi
    done
    if [ -z "$SYS_PY" ]; then
        echo
        echo "  Python 3.9 or newer (with Tk) was not found on this Mac."
        echo
        echo "  1. Download Python from https://www.python.org/downloads/ and install it."
        echo "  2. Then double-click this file again."
        echo
        open "https://www.python.org/downloads/"
        read -r -p "Press Return to close..."
        exit 1
    fi
    if ! "$SYS_PY" -m venv .venv; then
        echo "  Could not create the Python environment. See README.md, \"Troubleshooting\"."
        read -r -p "Press Return to close..."
        exit 1
    fi
fi

if ! "$VENV_PY" -c "import slack_sdk, PIL, certifi, tkinter" >/dev/null 2>&1; then
    echo "Installing the packages Slack Archiver needs (one time only)..."
    "$VENV_PY" -m pip install --disable-pip-version-check -q --upgrade pip
    if ! "$VENV_PY" -m pip install --disable-pip-version-check -r requirements.txt; then
        echo
        echo "  Installing packages failed. Check your internet connection and try again."
        echo "  If it keeps failing, delete the \".venv\" folder next to this file and try again."
        read -r -p "Press Return to close..."
        exit 1
    fi
fi

echo "Opening Slack Archiver... (you can close this Terminal window once the app is open)"
"$VENV_PY" slack_archiver_gui.py
