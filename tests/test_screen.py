"""Screen-reading helpers that don't need a screen: the StarCitizen.exe PID cache's TTL (R4: a quick
alt-tab used to be missed for up to 2 s) and the availability check."""
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from app import screen


class _FakeProc:
    def __init__(self, pid, name):
        self.pid = pid
        self._name = name

    @property
    def info(self):
        return {"name": self._name}


class GamePidCacheTests(unittest.TestCase):
    def setUp(self):
        self._saved = screen._pid_cache
        self.addCleanup(lambda: setattr(screen, "_pid_cache", self._saved))
        screen._pid_cache = (0.0, set())

    def test_cache_is_short_enough_to_catch_an_alt_tab(self):
        now = [1000.0]
        scans = []

        def process_iter(attrs):
            scans.append(now[0])
            return [_FakeProc(1, "StarCitizen.exe"), _FakeProc(2, "chrome.exe")]

        fake = SimpleNamespace(process_iter=process_iter)
        with mock.patch.object(screen, "psutil", fake), \
             mock.patch.object(screen.time, "time", lambda: now[0]):
            self.assertEqual(screen.game_pids(), {1})
            self.assertEqual(screen.game_pids(), {1})       # within the TTL: served from the cache
            self.assertEqual(len(scans), 1)
            now[0] += 0.6                                    # past the 0.5 s TTL: a re-scan happens
            screen.game_pids()
            self.assertEqual(len(scans), 2)

    def test_no_psutil_means_no_pids(self):
        with mock.patch.object(screen, "psutil", None):
            self.assertEqual(screen.game_pids(), set())


if __name__ == "__main__":
    unittest.main()