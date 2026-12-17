"""Settings, data directories and bundled-resource paths."""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

from . import APP_SLUG, OLD_SLUGS
from .osinfo import data_root


DEFAULT_SETTINGS = {
    "port": 3980,               # dashboard port (3980-3989; SC DataLink uses 3970-3979, so both can run at once)
    "version": "LIVE",          # LIVE / PTU / EPTU / TECHPREVIEW / HOTFIX / CUSTOM
    "custom_paths": [],         # extra StarCitizen install folders
    "alert_sound": True,        # a short beep when a group member mines a quality rock
    "theme": "dark",
    "window_pos": None,         # [x, y] of the control window, restored on start (and after updates)
    "browser": "",              # exe path of the browser that opens the dashboard; "" = Windows' default (browsers.py)
    "auto_close_minutes": 60,   # close SC MineLink after this long without Star Citizen running (0 = never)
    "read_game_log": True,      # follow Game.log (who/where/which ship). False = screen only: the log is never opened
    "handle": "",               # your handle when Game.log isn't read (for the group); filled from the mobiGlas if empty
    "mining_ocr": True,         # read mining signatures, rock scans and cargo off the screen (mining.py)
    "mining_place": "auto",     # where you mine: "auto" = where your last quantum jump went, or a location slug
    "mining_hq_quality": 700,   # a mined rock with an ore of this quality or better goes in the group's rock log
    "mining_tally_since": "",   # start of the group mining tally (UTC ISO); "" = the last 12 hours
    "wallet_ocr": True,         # read your aUEC balance off the mobiGlas, and claim fees / landing prices (wallet.py)
    "group_code": "",           # group code ("" = no group). The same codes as SC DataLink: one group, both apps
    "party_share": True,        # share your mining records with your group
    "relay_url": "",            # empty = public Nostr relays (nostr_relays); a URL = your group's own relay (SC-DataLink-RelayServer)
    "nostr_relays": None,       # None = the built-in list (nostr.DEFAULT_RELAYS); otherwise your own list
}


def resource_path(*parts: str) -> Path:
    """Path to a bundled resource (works from source and from a PyInstaller exe)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base.joinpath(*parts)


def data_dir() -> Path:
    root = data_root()
    global _DATA_DIR
    if _DATA_DIR is not None and root == _DATA_DIR.parent:
        return _DATA_DIR                     # decided once per run: every part of the app uses the same folder
    _DATA_DIR = _pick_data_dir(root)
    return _DATA_DIR


_DATA_DIR: Path | None = None


def _pick_data_dir(root: Path) -> Path:
    d = root / APP_SLUG
    if not d.exists():
        for old in OLD_SLUGS:  # carry the data over from an earlier app name (none yet)
            if (root / old).is_dir():
                try:
                    (root / old).rename(d)
                except OSError:
                    # Something still holds a file in it (e.g. the previous version hasn't fully exited yet):
                    # keep using the old folder this time rather than starting empty; the move is retried next start.
                    return root / old
                break
    d.mkdir(parents=True, exist_ok=True)
    return d


def _atomic_write_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class Settings:
    """settings.json, thread-safe. Only keys in DEFAULT_SETTINGS are kept (unknown keys are dropped on load
    and on update), so a new setting must be added there first. Writes are atomic and only on real changes."""

    def __init__(self, path: Path | None = None):
        self.path = path or data_dir() / "settings.json"
        self._lock = threading.Lock()
        self.values = dict(DEFAULT_SETTINGS)
        try:
            # utf-8-sig: also accept files saved by editors/PowerShell with a byte-order mark
            loaded = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                self.values.update({k: v for k, v in loaded.items() if k in DEFAULT_SETTINGS})
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            # Unreadable file: keep a copy instead of silently overwriting the user's settings with defaults.
            try:
                bad = self.path.with_suffix(".unreadable.json")
                if not bad.exists():
                    os.replace(self.path, bad)
            except OSError:
                pass

    def get(self, key):
        return self.values.get(key, DEFAULT_SETTINGS.get(key))

    def update(self, changes: dict) -> dict:
        with self._lock:
            real = {k: v for k, v in changes.items() if k in DEFAULT_SETTINGS and self.values.get(k) != v}
            if real:  # only touch the file when something actually changed
                self.values.update(real)
                _atomic_write_json(self.path, self.values)
            return dict(self.values)


class JsonFile:
    """Small persistent JSON dict (wallet.json, mining.json)."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(self.data, dict):
                self.data = {}
        except (OSError, ValueError):
            self.data = {}

    def save(self):
        with self._lock:
            _atomic_write_json(self.path, self.data)
