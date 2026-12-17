# Copyright 2026 PartialLaugh - https://github.com/NoPaycheque/SC-MineLink
# SPDX-License-Identifier: Apache-2.0   (see LICENSE and NOTICE)
"""Which OS we run on, and the few things that differ between Windows and Linux (docs/linux.md).

Linux runs the same app: the log reader, the dashboard and the group tally. Windows-only parts are switched off
there: Windows OCR (screen reading: pings, scans, cargo, balance) and self-installing updates (the AppImage tells you about a new version instead).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")


def data_root() -> Path:
    """Where the app's data folder goes: %LOCALAPPDATA% on Windows, $XDG_DATA_HOME (~/.local/share) on Linux."""
    if IS_WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA") or str(Path.home()))
    return Path(os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share"))


def child_env() -> dict:
    """Environment for programs we start (browser, xdg-open). A PyInstaller build on Linux points LD_LIBRARY_PATH
    at its own bundled libraries; a browser started with that can crash, so the original value is put back."""
    env = dict(os.environ)
    if IS_LINUX and getattr(sys, "frozen", False):
        orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if orig is not None:
            env["LD_LIBRARY_PATH"] = orig
        else:
            env.pop("LD_LIBRARY_PATH", None)
    return env
