"""Screen-reading helpers that don't need a screen: the StarCitizen.exe PID cache's TTL (R4: a quick
alt-tab used to be missed for up to 2 s), the availability check, and the ScreenReader scaffolding the
mining and wallet readers share (R2)."""
import threading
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


class ScreenReaderBaseTests(unittest.TestCase):
    """The scaffolding MiningReader and WalletReader share (R2): availability status, the mss session
    lifecycle, region grabbing and the same-reading-twice confirmation."""

    def test_availability_sets_the_status(self):
        with mock.patch.object(screen, "available", return_value=(False, "no OCR here")):
            r = screen.ScreenReader("TestReader", threading.Event())
        self.assertFalse(r._ok)
        self.assertEqual(r.status, "no OCR here")
        with mock.patch.object(screen, "available", return_value=(True, "ready")):
            r2 = screen.ScreenReader("TestReader", threading.Event())
        self.assertTrue(r2._ok)
        self.assertEqual(r2.status, "idle")

    def test_confirmed_needs_the_same_value_twice(self):
        r = screen.ScreenReader("TestReader", threading.Event())
        self.assertFalse(r.confirmed("sig", 8000))          # first sight
        self.assertFalse(r.confirmed("sig", 8001))          # changed: not confirmed
        self.assertTrue(r.confirmed("sig", 8001))           # the same again
        self.assertFalse(r.confirmed("cargo", "x"))         # kinds are independent: cargo starts over
        self.assertTrue(r.confirmed("cargo", "x"))

    def test_screen_session_is_recreated_after_dropping(self):
        created = []

        class FakeMSS:
            def __init__(s):
                created.append(1)

        r = screen.ScreenReader("TestReader", threading.Event())
        with mock.patch.object(screen, "mss", SimpleNamespace(MSS=FakeMSS)):
            s1 = r.screen()
            s2 = r.screen()                 # the same session is reused
            r.drop_screen()                 # ...until a failed grab drops it
            s3 = r.screen()
        self.assertIs(s1, s2)
        self.assertIsNot(s1, s3)
        self.assertEqual(len(created), 2)

    def test_grab_offsets_the_region_by_the_window(self):
        class _Img:
            bgra = b"\x00\x00\x00\x00" * 4
            width, height = 2, 2

        class _Sct:
            def __init__(s):
                s.mon = None

            def grab(s, m):
                s.mon = m
                return _Img()

        sct = _Sct()
        raw, w, h = screen.ScreenReader.grab(sct, {"left": 10, "top": 20, "width": 100, "height": 50},
                                             (0.5, 0.5, 1.0, 1.0))
        self.assertEqual(sct.mon, {"left": 60, "top": 45, "width": 50, "height": 25})
        self.assertEqual((w, h), (2, 2))


if __name__ == "__main__":
    unittest.main()