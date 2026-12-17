"""LineParser: turns raw Game.log lines into event dicts (only the few that mining needs - see rules.py)."""
from __future__ import annotations

from .common import parse_ts
from .rules import LINE_RULES, NICK_RE


class LineParser:
    """Stateful line -> events parser (one per log file; reset() on a new file). feed(line) returns a list of
    event dicts, usually 0 or 1. LINE_RULES are checked first (the first match wins), then the nickname line."""

    def __init__(self):
        self.reset()

    def reset(self):
        self._nick_done = False
        self.lines_seen = 0

    def flush(self) -> list[dict]:
        """End of a file. Every rule is a single line, so nothing is ever waiting."""
        return []

    def feed(self, line: str) -> list[dict]:
        self.lines_seen += 1
        for needle, rx, fn in LINE_RULES:
            if needle in line:
                m = rx.search(line)
                if m:
                    ev = fn(m)
                    if ev:
                        ev["ts"] = parse_ts(line)
                        return [ev]
                    return []
        if "nickname=" in line and not self._nick_done:
            m = NICK_RE.search(line)
            if m:
                self._nick_done = True
                return [{"type": "nickname", "cat": "session", "ts": parse_ts(line), "name": m.group(1),
                         "geid": m.group(2)}]
        return []
