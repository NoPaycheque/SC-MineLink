"""A required update never restarts SC MineLink in the middle of a game: it waits until Star Citizen closes.
Plus the updater's safety rails: a manifest only counts with a valid signature, an exe only installs when it
matches the signed hash, and a failed swap puts the original exe back."""
import base64
import hashlib
import io
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from app import update
from app.core import Companion
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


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


class ManifestSignatureTests(unittest.TestCase):
    """verify_manifest: only a manifest signed by the release key, naming this app, with a well-formed
    hash, is ever offered as an update."""

    @classmethod
    def setUpClass(cls):
        cls.sk = Ed25519PrivateKey.generate()
        cls.pub = base64.b64encode(cls.sk.public_key().public_bytes_raw()).decode()
        cls.manifest = {"app": "SCMineLink", "version": "9.9.9", "sha256": "ab" * 32, "size": 123,
                        "min_version": "0"}

    def sign(self, manifest) -> dict:
        sig = base64.b64encode(self.sk.sign(update.canonical(manifest))).decode()
        return {"manifest": manifest, "sig": sig}

    def test_valid_manifest_is_accepted(self):
        self.assertEqual(update.verify_manifest(self.sign(self.manifest), self.pub), self.manifest)

    def test_tampered_manifest_is_refused(self):
        doc = self.sign(self.manifest)
        doc["manifest"] = {**self.manifest, "version": "0.0.1"}     # the signature no longer covers it
        with self.assertRaises(ValueError):
            update.verify_manifest(doc, self.pub)

    def test_other_app_is_refused(self):
        m = {**self.manifest, "app": "SCDataLink"}
        with self.assertRaises(ValueError):
            update.verify_manifest(self.sign(m), self.pub)          # signed, but not for this app

    def test_malformed_is_refused(self):
        for doc in ({}, {"manifest": self.manifest}, {"sig": "x"},
                    self.sign({**self.manifest, "sha256": "nope"}),
                    self.sign({**self.manifest, "sha256": "ff" * 31})):
            with self.assertRaises(ValueError):
                update.verify_manifest(doc, self.pub)

    def test_wrong_key_is_refused(self):
        other = Ed25519PrivateKey.generate()
        pub = base64.b64encode(other.public_key().public_bytes_raw()).decode()
        with self.assertRaises(ValueError):
            update.verify_manifest(self.sign(self.manifest), pub)


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.cur = self.dir / "SCMineLink.exe"
        self.cur.write_bytes(b"old exe")
        self.payload = b"new exe bytes"
        self.sha = hashlib.sha256(self.payload).hexdigest()

    def updater(self):
        u = update.Updater(self.dir, threading.Event())
        u.available = {"version": "9.9.9", "sha256": self.sha, "size": len(self.payload)}
        u._exe_url = "https://example.invalid/SCMineLink.exe"
        return u

    def patches(self, replace=None):
        return [mock.patch.object(update.Updater, "frozen", new_callable=mock.PropertyMock, return_value=True),
                mock.patch.object(update, "sys", SimpleNamespace(executable=str(self.cur), frozen=True)),
                mock.patch.object(update.Updater, "_get",
                                  staticmethod(lambda url, timeout=20, accept=None: io.BytesIO(self.payload)))]

    def test_install_swaps_and_restarts(self):
        u = self.updater()
        restarted = []
        frozen, sysp, getp = self.patches()
        with frozen, sysp, getp:
            res = u.install(restarted.append)
        self.assertTrue(res["ok"])
        self.assertEqual(self.cur.read_bytes(), self.payload)
        self.assertEqual(self.cur.with_suffix(".old.exe").read_bytes(), b"old exe")   # kept for rollback
        self.assertEqual(restarted, [self.cur])

    def test_failed_swap_puts_the_original_back(self):
        u = self.updater()
        restarted = []
        # cur->old works, tmp->cur fails (an AV lock, whatever the reason), old->cur restores
        frozen, sysp, getp = self.patches()
        with frozen, sysp, getp, \
             mock.patch.object(update.os, "replace", side_effect=[None, OSError("locked"), None]) as rep:
            res = u.install(restarted.append)
        self.assertFalse(res["ok"])
        self.assertIn("update failed", u.status)
        self.assertEqual(rep.call_count, 3)
        self.assertEqual(restarted, [])

    def test_hash_mismatch_is_refused_before_touching_the_exe(self):
        u = self.updater()
        u.available["sha256"] = "0" * 64                    # the download doesn't match the signed manifest
        restarted = []
        frozen, sysp, getp = self.patches()
        with frozen, sysp, getp:
            res = u.install(restarted.append)
        self.assertFalse(res["ok"])
        self.assertIn("refused", u.status)
        self.assertEqual(self.cur.read_bytes(), b"old exe")
        self.assertFalse(self.cur.with_suffix(".old.exe").exists())
        self.assertEqual(restarted, [])


if __name__ == "__main__":
    unittest.main()
