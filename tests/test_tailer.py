"""LogTailer: replays then follows Game.log, keeps partial trailing lines back, and notices the file
going missing, being truncated or being replaced by a new one after a game restart."""
import tempfile
import threading
import time
import unittest
from pathlib import Path

from app.tailer import LogTailer


class TailerHarness:
    """Runs one LogTailer against a temp file and collects what it reports."""

    def __init__(self, path: Path):
        self.path = path
        self.lines: list[tuple[list[str], bool]] = []     # (lines, replay) per delivery
        self.events: list[tuple[str, dict]] = []
        self.stop = threading.Event()
        self.tailer = LogTailer(str(path), self._lines, self._event, self.stop, interval=0.02)
        self.tailer.start()

    def _lines(self, lines, replay):
        self.lines.append((lines, replay))

    def _event(self, kind, info):
        self.events.append((kind, info))

    def wait_for(self, predicate, timeout=5.0) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def all_lines(self) -> list[str]:
        return [l for batch, _ in self.lines for l in batch]

    def kinds(self) -> list[str]:
        return [k for k, _ in self.events]

    def close(self):
        self.stop.set()
        self.tailer.join(timeout=5)


class TailerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "Game.log"

    def test_replays_then_follows(self):
        self.path.write_text("line one\nline two\n", encoding="utf-8")
        h = TailerHarness(self.path)
        self.addCleanup(h.close)
        self.assertTrue(h.wait_for(lambda: "replay_done" in h.kinds() and len(h.all_lines()) >= 2))
        self.assertTrue(all(replay for _, replay in h.lines), "the first content is a replay")
        with self.path.open("a", encoding="utf-8") as f:
            f.write("line three\n")
        self.assertTrue(h.wait_for(lambda: "line three" in h.all_lines()))
        self.assertTrue(any(not replay for _, replay in h.lines), "later content is live")

    def test_missing_file_then_found(self):
        h = TailerHarness(self.path)             # the file doesn't exist yet
        self.addCleanup(h.close)
        self.assertTrue(h.wait_for(lambda: "missing" in h.kinds()))
        self.assertIn("replay_done", h.kinds())  # a tail that never saw a log is done "replaying" nothing
        self.path.write_text("hello\n", encoding="utf-8")
        self.assertTrue(h.wait_for(lambda: "found" in h.kinds() and "hello" in h.all_lines()))

    def test_truncated_file_resets(self):
        self.path.write_text("one\n_two\nthree\n", encoding="utf-8")
        h = TailerHarness(self.path)
        self.addCleanup(h.close)
        self.assertTrue(h.wait_for(lambda: len(h.all_lines()) >= 3))
        # a game restart wrote a shorter new Game.log: smaller than our offset, so it must reset
        self.path.write_text("fresh\n", encoding="utf-8")
        self.assertTrue(h.wait_for(lambda: "log_reset" in h.kinds()))
        self.assertTrue(h.wait_for(lambda: "fresh" in h.all_lines()))

    def test_partial_line_waits_for_its_newline(self):
        self.path.write_text("half a line", encoding="utf-8")      # no newline yet
        h = TailerHarness(self.path)
        self.addCleanup(h.close)
        time.sleep(0.2)
        self.assertEqual(h.all_lines(), [], "an incomplete line is held back")
        with self.path.open("a", encoding="utf-8") as f:
            f.write(" and done\n")
        self.assertTrue(h.wait_for(lambda: h.all_lines() == ["half a line and done"]))

    def test_halt_stops_the_thread(self):
        self.path.write_text("x\n", encoding="utf-8")
        h = TailerHarness(self.path)
        self.assertTrue(h.wait_for(lambda: "x" in h.all_lines()))
        h.tailer.halt()
        h.tailer.join(timeout=5)
        self.assertFalse(h.tailer.is_alive())


if __name__ == "__main__":
    unittest.main()