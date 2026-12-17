# Copyright 2026 PartialLaugh - https://github.com/NoPaycheque/SC-MineLink
# SPDX-License-Identifier: Apache-2.0   (see LICENSE and NOTICE)
"""Which browser opens the dashboard: Windows' default, or one picked in Settings ("browser").

SC MineLink itself runs as the normal user, but SC DataLink runs as administrator; this code stays so either works. A browser started straight from an elevated program would
run as administrator too: unsafe, and it often can't hand the link to the browser window that's already open. So:
  * the default browser opens through explorer.exe (which always runs as you, not as admin);
  * a chosen browser starts with the desktop shell's own (non-admin) token - CreateProcessWithTokenW, the usual
    way to start something "as the user" from an elevated program. If that fails, the default browser is used.
Installed browsers come from where Windows lists them: HKCU/HKLM SOFTWARE\\Clients\\StartMenuInternet.
"""
from __future__ import annotations

import ctypes
import logging
import os
import re
import shutil
import subprocess
import webbrowser

from .osinfo import IS_WINDOWS, child_env

try:
    import ctypes.wintypes as wt
except (ImportError, ValueError):  # not Windows
    wt = None

try:
    import winreg
except ImportError:  # pragma: no cover (not Windows)
    winreg = None

log = logging.getLogger("scminelink.browsers")

_REG_BASES = (r"SOFTWARE\Clients\StartMenuInternet", r"SOFTWARE\WOW6432Node\Clients\StartMenuInternet")


def _exe_from_command(cmd: str) -> str | None:
    """'"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" --single-argument %1' -> the exe path."""
    m = re.match(r'\s*"([^"]+\.exe)"', cmd or "", re.I) or re.match(r"\s*(\S+\.exe)", cmd or "", re.I)
    return m.group(1) if m else None


# Linux: the usual browser commands (distro packages); the first one found on PATH per name is listed.
LINUX_BROWSERS = [("Firefox", "firefox"), ("LibreWolf", "librewolf"), ("Google Chrome", "google-chrome"),
                  ("Google Chrome", "google-chrome-stable"), ("Chromium", "chromium"), ("Chromium", "chromium-browser"),
                  ("Brave", "brave-browser"), ("Brave", "brave"), ("Microsoft Edge", "microsoft-edge"),
                  ("Vivaldi", "vivaldi"), ("Opera", "opera"), ("Zen Browser", "zen-browser")]


def installed() -> list[dict]:
    """[{name, path}] of the installed browsers, without duplicates: the ones Windows lists, or on Linux the
    usual browser commands found on PATH."""
    if not IS_WINDOWS:
        found = {}
        for name, cmd in LINUX_BROWSERS:
            path = shutil.which(cmd)
            if path and name not in found:
                found[name] = {"name": name, "path": path}
        return sorted(found.values(), key=lambda b: b["name"].lower())
    if winreg is None:
        return []
    found: dict[str, dict] = {}
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for base in _REG_BASES:
            try:
                root = winreg.OpenKey(hive, base)
            except OSError:
                continue
            with root:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(root, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        name = winreg.QueryValue(root, sub) or sub
                    except OSError:
                        name = sub
                    try:
                        path = _exe_from_command(winreg.QueryValue(root, sub + r"\shell\open\command"))
                    except OSError:
                        path = None
                    if path and os.path.isfile(path) and path.lower() not in found:
                        found[path.lower()] = {"name": name, "path": path}
    return sorted(found.values(), key=lambda b: b["name"].lower())


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


if IS_WINDOWS:   # Win32 structures for run_as_user (the types don't exist elsewhere)
    class _STARTUPINFO(ctypes.Structure):
        _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR), ("lpTitle", wt.LPWSTR),
                    ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
                    ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                    ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                    ("lpReserved2", ctypes.c_void_p), ("hStdInput", wt.HANDLE), ("hStdOutput", wt.HANDLE),
                    ("hStdError", wt.HANDLE)]

    class _PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE), ("dwProcessId", wt.DWORD),
                    ("dwThreadId", wt.DWORD)]


def run_as_user(command_line: str) -> bool:
    """Start a program with the desktop shell's (non-admin) token. True if it started."""
    user32, k32, adv = ctypes.windll.user32, ctypes.windll.kernel32, ctypes.windll.advapi32
    k32.OpenProcess.restype = wt.HANDLE
    hwnd = user32.GetShellWindow()
    if not hwnd:
        return False
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc = k32.OpenProcess(0x1000, False, pid.value)           # PROCESS_QUERY_LIMITED_INFORMATION
    if not proc:
        return False
    tok, dup = wt.HANDLE(), wt.HANDLE()
    try:
        if not adv.OpenProcessToken(wt.HANDLE(proc), 0x0002, ctypes.byref(tok)):   # TOKEN_DUPLICATE
            return False
        # TOKEN_QUERY | TOKEN_DUPLICATE | TOKEN_ASSIGN_PRIMARY | TOKEN_ADJUST_DEFAULT | TOKEN_ADJUST_SESSIONID
        if not adv.DuplicateTokenEx(tok, 0x0008 | 0x0002 | 0x0001 | 0x0080 | 0x0100, None, 2, 1, ctypes.byref(dup)):
            return False
        si, pi = _STARTUPINFO(), _PROCESS_INFORMATION()
        si.cb = ctypes.sizeof(si)
        buf = ctypes.create_unicode_buffer(command_line)
        if not adv.CreateProcessWithTokenW(dup, 0, None, buf, 0, None, None, ctypes.byref(si), ctypes.byref(pi)):
            return False
        k32.CloseHandle(pi.hThread)
        k32.CloseHandle(pi.hProcess)
        return True
    finally:
        for h in (dup, tok):
            if h:
                k32.CloseHandle(h)
        k32.CloseHandle(wt.HANDLE(proc))


def open_url(url: str, browser: str = ""):
    """Open url in the chosen browser (an exe path from installed()), or the default one when browser is empty
    or no longer installed. Always as the normal user, never as administrator."""
    if browser and os.path.isfile(browser):
        try:
            if IS_WINDOWS and is_admin():
                started = run_as_user(f'"{browser}" "{url}"')
            else:
                started = bool(subprocess.Popen([browser, url], env=child_env(), start_new_session=not IS_WINDOWS))
            if started:
                return
        except OSError:
            pass
        log.warning("couldn't start %s - opening the default browser instead", browser)
    if not IS_WINDOWS:
        try:   # xdg-open, with the bundled libraries kept out of the browser's way (osinfo.child_env)
            subprocess.Popen(["xdg-open", url], env=child_env(), start_new_session=True)
            return
        except OSError:
            pass
    elif is_admin():
        try:
            subprocess.Popen(["explorer.exe", url])  # explorer hands it to the regular, non-elevated shell
            return
        except OSError:
            pass
    webbrowser.open(url)
