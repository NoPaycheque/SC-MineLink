"""Watches StarCitizen.exe: running or not, plus live CPU / RAM samples for the perf tab."""
from __future__ import annotations

import logging
import subprocess
import threading
import time

try:
    import psutil
except ImportError:  # psutil is optional; fall back to tasklist (no CPU/RAM samples)
    psutil = None

log = logging.getLogger("scminelink.procmon")

PROC_NAME = "StarCitizen.exe"
ERR_LOG_EVERY = 60.0   # s - a persistently failing sample must not flood the log every interval


class ProcessMonitor(threading.Thread):
    """Every `interval` s: on_status(running, {pid, cpu, ram_mb}) and, while the game runs, on_sample({t, cpu,
    ram_mb}). CPU is a share of the whole machine (psutil per-process % divided by the core count)."""

    def __init__(self, on_status, on_sample, stop: threading.Event, interval: float = 2.0):
        super().__init__(name="ProcessMonitor", daemon=True)
        self.on_status = on_status
        self.on_sample = on_sample
        self.stop_event = stop
        self.interval = interval
        self._proc = None
        self._exe: tuple[int, str] | None = None   # (pid, full path of StarCitizen.exe) - read once per process
        self._last_err = 0.0

    def _note_error(self, e: Exception):
        """Throttled: log what went wrong, at most once a minute, instead of swallowing it silently."""
        if time.time() - self._last_err > ERR_LOG_EVERY:
            self._last_err = time.time()
            log.warning("process monitor: %s: %s", e.__class__.__name__, e)

    def _find(self):
        if self._proc is not None:
            try:
                if self._proc.is_running() and self._proc.name().lower() == PROC_NAME.lower():
                    return self._proc
            except psutil.Error:
                pass
            self._proc = None
        for p in psutil.process_iter(["name"]):
            if (p.info.get("name") or "").lower() == PROC_NAME.lower():
                self._proc = p
                p.cpu_percent(None)  # prime
                return p
        return None

    def _exe_of(self, p) -> str:
        """Full path of StarCitizen.exe (e.g. StarCitizen/PTU/Bin64/StarCitizen.exe): which install is being played."""
        if not self._exe or self._exe[0] != p.pid:
            try:
                self._exe = (p.pid, p.exe())
            except psutil.Error:
                self._exe = (p.pid, "")
        return self._exe[1]

    def run(self):
        ncpu = (psutil.cpu_count() if psutil else 1) or 1
        while not self.stop_event.is_set():
            got = None   # (running, info, sample) once a reading is complete
            try:
                if psutil:
                    p = self._find()
                    if p:
                        with p.oneshot():
                            cpu = p.cpu_percent(None) / ncpu
                            rss = p.memory_info().rss / (1024 * 1024)
                        info = {"pid": p.pid, "cpu": round(cpu, 1), "ram_mb": round(rss), "exe": self._exe_of(p)}
                        got = (True, info, {"t": time.time(), "cpu": round(cpu, 1), "ram_mb": round(rss)})
                    else:
                        got = (False, {}, None)
                else:
                    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {PROC_NAME}", "/NH"],
                                         capture_output=True, text=True,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
                    got = (PROC_NAME.lower() in out.lower(), {}, None)
            except Exception as e:  # never let monitoring kill the app
                self._proc = None
                self._note_error(e)
            if got is None:
                self.stop_event.wait(self.interval)
                continue
            running, info, perf = got
            try:
                # callbacks run outside the monitoring try above: a dashboard hiccup shouldn't be logged
                # as a psutil failure, and shouldn't cost us the process we just found
                self.on_status(running, info)
                if perf:
                    self.on_sample(perf)
            except Exception as e:
                self._note_error(e)
            self.stop_event.wait(self.interval)
