"""A required update never restarts SC MineLink in the middle of a game: it waits until Star Citizen closes."""
import unittest
from types import SimpleNamespace
from unittest import mock

from app.core import Companion


def fake(running=False):
    c = SimpleNamespace(state=SimpleNamespace(game_running=running), _update_waiting=False,
                        updater=SimpleNamespace(available={"version": "9.9.9"}, status=""), installed=[])
    c._game_live = lambda: Companion._game_live(c)
    c._mark_dirty = lambda: None
    c.update_install = lambda: c.installed.append(True)
    return c


class RequiredUpdateTests(unittest.TestCase):
    def test_required_update_waits_for_the_game(self):
        c = fake(running=True)
        Companion._required_update(c)
        self.assertEqual(c.installed, [])
        self.assertTrue(c._update_waiting)
        self.assertIn("installs when you close Star Citizen", c.updater.status)
        c.state.game_running = False
        with mock.patch("psutil.process_iter", return_value=[]):
            Companion._required_update(c)
        self.assertEqual(c.installed, [True])
        self.assertFalse(c._update_waiting)


if __name__ == "__main__":
    unittest.main()
