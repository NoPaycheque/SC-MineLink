"""SC MineLink closes itself after auto_close_minutes without Star Citizen (core.Companion.auto_close_in)."""
import time
import unittest
from types import SimpleNamespace

from app.core import Companion


def companion(minutes, running, seen_ago):
    return SimpleNamespace(settings=SimpleNamespace(get=lambda k: minutes),
                           state=SimpleNamespace(game_running=running), _game_seen=time.time() - seen_ago)


class AutoCloseTests(unittest.TestCase):
    def test_countdown(self):
        left = Companion.auto_close_in(companion(60, False, 10 * 60))
        self.assertAlmostEqual(left, 50 * 60, delta=2)
        self.assertLessEqual(Companion.auto_close_in(companion(60, False, 61 * 60)), 0)   # time to close

    def test_never_while_playing_or_when_off(self):
        self.assertIsNone(Companion.auto_close_in(companion(60, True, 5 * 3600)))
        self.assertIsNone(Companion.auto_close_in(companion(0, False, 5 * 3600)))
        self.assertIsNone(Companion.auto_close_in(companion("bad", False, 5 * 3600)))


if __name__ == "__main__":
    unittest.main()
