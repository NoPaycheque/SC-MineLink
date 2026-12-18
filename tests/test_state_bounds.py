"""The snapshot is re-sent on every change (up to twice a second), so every list that goes into it -
and every list the ledgers keep - must stay bounded no matter how long a session runs."""
import tempfile
import threading
import unittest
from collections import Counter
from pathlib import Path

from app import mining as M
from app import wallet as W
from app.config import Settings
from app.state import MineState


class SnapshotBoundTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = MineState(Settings(Path(self.tmp.name) / "settings.json"))

    def test_feed_is_bounded(self):
        for i in range(500):
            self.state.feed.append({"ts": f"t{i}", "title": f"event {i}"})
        self.assertLessEqual(len(self.state.feed), 200)
        self.assertLessEqual(len(self.state.feed_list()), 200)

    def test_rocks_seen_is_bounded_and_places_capped(self):
        for i in range(100):
            self.state.rock_seen[f"rock{i}"] = {
                "rock": f"Rock {i}", "kind": "Asteroid", "n": 1,
                "first": f"2026-01-01T00:{i % 60:02d}:00.000Z", "last": f"2026-01-02T00:{i % 60:02d}:00.000Z",
                "places": Counter({f"place{j}": j for j in range(6)}),
            }
        seen = self.state.snapshot()["rocks_seen"]
        self.assertLessEqual(len(seen), 40)
        for r in seen:
            self.assertLessEqual(len(r["places"]), 3)     # only the 3 most-visited places per rock

    def test_new_game_log_clears_seen_rocks(self):
        self.state.rock_seen["x"] = {"rock": "X", "kind": "Asteroid", "n": 1, "first": "f", "last": "l",
                                     "places": Counter({"p": 1})}
        self.state.new_game_log()
        self.assertEqual(self.state.rock_seen, {})
        self.assertEqual(self.state.rock_ids, set())


class LedgerBoundTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_scans_are_capped(self):
        led = M.MiningLedger(Path(self.tmp.name) / "mining.json")
        led._save = lambda: None                      # stress the cap, not the disk
        for i in range(M.MiningLedger.MAX + 50):
            led.add_scan({"rock": f"Rock {i}", "mass": i, "place": "cru-l1", "ts": f"t{i}"})
        self.assertLessEqual(len(led.scans), M.MiningLedger.MAX)
        self.assertEqual(led.scans[-1]["mass"], M.MiningLedger.MAX + 49)   # the newest survive

    def test_group_records_are_capped(self):
        led = M.MiningLedger(Path(self.tmp.name) / "mining.json")
        led._save = lambda: None
        for i in range(M.MiningLedger.MAX_GROUP + 50):
            led.add_group({"id": f"id{i}", "player": "Me", "e": "haul", "ts": f"2026-01-01T{i % 24:02d}:00:00Z",
                           "scu": 1.0})
        self.assertLessEqual(len(led.group), M.MiningLedger.MAX_GROUP)
        self.assertIn("id" + str(M.MiningLedger.MAX_GROUP + 49), led._ids)   # the newest survive

    def test_wallet_readings_are_capped(self):
        led = W.WalletLedger(Path(self.tmp.name) / "wallet.json")
        led.file.save = lambda: None                  # stress the cap, not the disk
        import time
        base = 1_767_225_600                          # a fixed epoch
        for i in range(W.WalletLedger.MAX + 50):
            # spaced past SAME_BALANCE_GAP so no reading is deduped away - the cap is what's under test
            ts = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(base + i * 5000))
            led.add_balance(1000 + i, ts=ts)
        self.assertLessEqual(len(led.readings), W.WalletLedger.MAX)
        self.assertEqual(led.readings[-1]["value"], 1000 + W.WalletLedger.MAX + 49)   # the newest survive


if __name__ == "__main__":
    unittest.main()