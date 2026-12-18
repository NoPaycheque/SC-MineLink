"""ProcessMonitor must never die quietly: a failing sample or a misbehaving dashboard callback is
logged (throttled, so a broken state can't flood the log), and monitoring carries on."""
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from app.procmon import ProcessMonitor


class ProcmonTests(unittest.TestCase):
    def _run(self, on_status, run_side_effect, wait_calls, timeout=5.0):
        stop = threading.Event()
        m = ProcessMonitor(on_status, lambda s: None, stop, interval=0.01)
        with mock.patch("app.procmon.psutil", None), \
             mock.patch("app.procmon.subprocess.run", side_effect=run_side_effect):
            with self.assertLogs("scminelink.procmon", level="WARNING") as logs:
                m.start()
                end = time.time() + timeout
                while time.time() < end and not wait_calls():
                    time.sleep(0.01)
                stop.set()
                m.join(timeout=5)
        self.assertFalse(m.is_alive())
        return logs

    def test_callback_failure_is_logged_and_monitoring_continues(self):
        calls = []

        def on_status(running, info):
            calls.append(running)
            if len(calls) == 1:
                raise RuntimeError("dashboard hiccup")

        logs = self._run(on_status, lambda *a, **k: SimpleNamespace(stdout="StarCitizen.exe  1234 Console"),
                         wait_calls=lambda: len(calls) >= 2)
        self.assertTrue(any("dashboard hiccup" in line for line in logs.output))

    def test_sampling_errors_are_logged_once_not_every_tick(self):
        fails = []

        def boom(*a, **k):
            fails.append(1)
            raise OSError("psutil exploded")

        # every sample fails; the throttle must keep this to one warning, not one per 10 ms tick
        logs = self._run(lambda r, i: None, boom, wait_calls=lambda: len(fails) >= 5)
        self.assertGreaterEqual(len(fails), 5)
        self.assertLessEqual(len(logs.output), 2)
        self.assertTrue(all("psutil exploded" in line for line in logs.output))


if __name__ == "__main__":
    unittest.main()