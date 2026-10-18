"""
Remembers the last token and output folder between runs.

Saved in your user profile, never in the archive folder, so sharing or backing up an archive
doesn't share your token:
    Windows: %APPDATA%\\SlackArchiver\\settings.json
    Mac:     ~/Library/Application Support/SlackArchiver/settings.json
    Linux:   ~/.config/SlackArchiver/settings.json
"""

import json
import os
import sys


def settings_dir():
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "SlackArchiver")


def settings_path():
    return os.path.join(settings_dir(), "settings.json")


def load():
    try:
        with open(settings_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(data):
    os.makedirs(settings_dir(), exist_ok=True)
    path = settings_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)
    if sys.platform != "win32":
        os.chmod(path, 0o600)  # readable only by you
