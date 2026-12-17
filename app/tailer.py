"""Poll-based Game.log follower.

* keeps the partial trailing line until it is complete (no split lines),
* detects a new Game.log by file creation time, not only by shrinking,
* replays the existing file first and continues from that exact byte offset (no gap),
* only holds the file open for the duration of a read so the game can rotate it.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Callable

CHUNK = 4 * 1024 * 1024


class LogTailer(threading.Thread):
    """Follows one log file. on_lines(lines, replay) gets complete lines; on_event(kind, info) gets
    'found', 'missing', 'replay_done' and 'log_reset' (a new Game.log after a game restart)."""

    def __init__(self, path: str, on_lines: Callable[[list[str], bool], None],
                 on_event: Callable[[str, dict], None], stop: threading.Event,
                 interval: float = 0.5):
        super().__init__(name="LogTailer", daemon=True)
        self.path = path
        self.on_lines = on_lines
        self.on_event = on_event        # ("replay_done"|"log_reset"|"missing"|"found", info)
        self.stop_event = stop
        self.local_stop = threading.Event()
        self.interval = interval
        self.offset = 0
        self.lines_read = 0
        self.status = "starting"
        self.last_growth = time.time()

    def halt(self):
        self.local_stop.set()

    def _stopped(self) -> bool:
        return self.stop_event.is_set() or self.local_stop.is_set()

    def run(self):
        ident = None
        buf = b""
        replay = True          # first content we see (if the file already exists) is a replay
        first_check = True
        while not self._stopped():
            try:
                st = os.stat(self.path)
            except OSError:
                if ident is not None or first_check:
                    self.status = "waiting for Game.log"
                    self.on_event("missing", {"path": self.path})
                    if first_check:
                        self.on_event("replay_done", {"lines": 0})
                ident, buf, self.offset = None, b"", 0
                replay = False
                first_check = False
                self.stop_event.wait(1.0)
                continue

            new_ident = getattr(st, "st_birthtime", None) or st.st_ctime
            if ident is None:
                ident = new_ident
                self.on_event("found", {"path": self.path})
            elif new_ident != ident or st.st_size < self.offset:
                # Game restarted: a fresh Game.log was created.
                ident, buf, self.offset = new_ident, b"", 0
                replay = False
                self.on_event("log_reset", {"path": self.path})
            first_check = False

            if st.st_size > self.offset:
                try:
                    with open(self.path, "rb") as f:
                        f.seek(self.offset)
                        data = f.read(min(st.st_size - self.offset, CHUNK))
                except OSError:
                    self.stop_event.wait(self.interval)
                    continue
                self.offset += len(data)
                self.last_growth = time.time()
                parts = (buf + data).split(b"\n")
                buf = parts.pop()
                lines = [p.decode("utf-8", "replace").rstrip("\r") for p in parts]
                lines = [l for l in lines if l.strip()]
                self.lines_read += len(lines)
                self.status = "replaying" if replay else "live"
                if lines:
                    self.on_lines(lines, replay)
                if self.offset < st.st_size:
                    continue  # more to read right away
            elif buf and time.time() - self.last_growth > 2.0:
                # Flush a final line that never got its newline.
                line = buf.decode("utf-8", "replace").rstrip("\r")
                buf = b""
                if line.strip():
                    self.lines_read += 1
                    self.on_lines([line], replay)

            if replay:
                replay = False
                self.status = "live"
                self.on_event("replay_done", {"lines": self.lines_read})
            self.stop_event.wait(self.interval)
