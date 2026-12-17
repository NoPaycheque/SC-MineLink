"""Auto-updater: the latest release of the public GitHub repo (PUBLIC_REPO), straight from GitHub. No login, no
credentials in the app (GitHub allows 60 anonymous API requests an hour per address; we make one).

An update is installed only if:
  1. its manifest is signed by the release key (Ed25519, public key below - private key never leaves
     the publisher's PC), and
  2. the downloaded exe matches the SHA-256 in that signed manifest.
So even a compromised GitHub account or token cannot push a bad exe.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__
from .osinfo import IS_WINDOWS

log = logging.getLogger("scminelink.update")

RELEASE_PUBLIC_KEY = "DMq04c/1/QSaLY7EgkNKPmhQPzH3qajqblf46xhQv3k="   # SC MineLink's own key (not DataLink's)
CHECK_EVERY = 3600   # one tiny request an hour per app (GitHub allows 60/hour per address without login)
PUBLIC_REPO = "NoPaycheque/SC-MineLink"
GITHUB_API = "https://api.github.com"   # (tests point this at a local stand-in)
MANIFEST_APPS = ("SCMineLink",)   # release id: an SC DataLink manifest is never installed over SC MineLink
EXE_ASSETS = ("SCMineLink.exe",)


def parse_version(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "0")[:4])


def canonical(manifest: dict) -> bytes:
    return json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()


def verify_manifest(doc: dict, public_key_b64: str = RELEASE_PUBLIC_KEY) -> dict:
    """Returns the manifest if the signature is valid, else raises ValueError."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    manifest, sig = doc.get("manifest"), doc.get("sig")
    if not isinstance(manifest, dict) or not sig:
        raise ValueError("update manifest malformed")
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64)).verify(
            base64.b64decode(sig), canonical(manifest))
    except (InvalidSignature, ValueError) as e:
        raise ValueError("update signature INVALID - refusing it") from e
    if manifest.get("app") not in MANIFEST_APPS or not re.fullmatch(r"[0-9a-f]{64}", manifest.get("sha256", "")):
        raise ValueError("update manifest malformed")
    return manifest


class Updater:
    """Checks GitHub for a newer signed release (hourly, maybe_check), exposes it to the UI (info), and
    installs it (install: download, verify hash, swap exe, restart). A manifest whose min_version is newer
    than this app makes the update required: it is installed automatically (auto_install)."""

    def __init__(self, data_dir: Path, stop: threading.Event, on_change=lambda: None,
                 public_key: str = RELEASE_PUBLIC_KEY, auto_install=lambda: None):
        self.public_key = public_key
        self.auto_install = auto_install    # called (in a thread) when a required update is available
        self.required = False
        self.dir = data_dir / "updates"
        self.stop_event = stop
        self.on_change = on_change
        self.status = "not checked yet"
        self.available: dict | None = None  # verified manifest of a newer version
        self.busy = False
        self._last_check = 0.0
        self._exe_url: str | None = None    # public source: where the release's exe is downloaded from
        self._lock = threading.Lock()
        self._cleanup_old()

    # ---------------------------------------------------------------- helpers
    @property
    def frozen(self) -> bool:
        """A Windows exe that can install updates itself. The Linux AppImage only says a new version is out (it
        links to the release); its file isn't in the signed manifest."""
        return bool(getattr(sys, "frozen", False)) and IS_WINDOWS

    @staticmethod
    def _get(url: str, timeout=20, accept: str | None = None):
        headers = {"User-Agent": f"SCMineLink/{__version__}"}
        if accept:
            headers["Accept"] = accept
        return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout)

    def _public_latest(self) -> dict:
        """The signed manifest of the latest public GitHub release (and remember where its exe is)."""
        with self._get(f"{GITHUB_API}/repos/{PUBLIC_REPO}/releases/latest",
                       accept="application/vnd.github+json") as r:
            rel = json.loads(r.read())
        assets = {a.get("name"): a.get("browser_download_url") for a in rel.get("assets") or []}
        exe = next((assets[n] for n in EXE_ASSETS if assets.get(n)), None)
        if not assets.get("manifest.json") or not exe:
            raise FileNotFoundError("release has no manifest.json / SCMineLink.exe")
        with self._get(assets["manifest.json"]) as r:
            doc = json.loads(r.read())
        self._exe_url = exe
        return doc

    def _cleanup_old(self):
        if self.frozen:
            old = Path(sys.executable).with_suffix(".old.exe")
            for _ in range(3):
                try:
                    if old.exists():
                        old.unlink()
                    break
                except OSError:
                    time.sleep(0.5)

    # ------------------------------------------------------------------ check
    def check(self) -> dict:
        with self._lock:
            self._last_check = time.time()
            try:
                doc = self._public_latest()
                manifest = verify_manifest(doc, self.public_key)
            except urllib.error.HTTPError as e:
                e.close()
                self.status = {404: "no public release yet", 403: "GitHub busy - will retry"}.get(
                    e.code, f"GitHub error {e.code}")
                return self.info()
            except FileNotFoundError as e:
                self.status = str(e)
                return self.info()
            except ValueError as e:
                self.status = str(e)
                return self.info()
            except Exception as e:
                self.status = f"couldn't reach the update server ({e.__class__.__name__})"
                return self.info()
            if parse_version(manifest["version"]) > parse_version(__version__):
                self.available = manifest
                # The publisher can mark a release required (signed, so nobody else can): anything older than
                # min_version installs it right away instead of waiting for a click.
                self.required = parse_version(__version__) < parse_version(manifest.get("min_version") or "0")
                self.status = f"v{manifest['version']} available" + (" (required - installing)" if self.required else "")
                if self.required and self.frozen and not self.busy:
                    threading.Thread(target=self.auto_install, name="RequiredUpdate", daemon=True).start()
            else:
                self.available = None
                self.status = f"up to date (v{__version__})"
            self.on_change()
            return self.info()

    def maybe_check(self):
        if time.time() - self._last_check > CHECK_EVERY:
            threading.Thread(target=self.check, name="UpdateCheck", daemon=True).start()

    def info(self) -> dict:
        return {"status": self.status, "current": __version__, "available": self.available,
                "busy": self.busy, "can_install": self.frozen, "required": self.required}

    # ---------------------------------------------------------------- install
    def install(self, on_restart) -> dict:
        """Download, verify and swap the exe, then call on_restart(new_exe_path)."""
        m = self.available
        if not m:
            return {"ok": False, "error": "no update available"}
        if not self.frozen:
            return {"ok": False, "error": "running from source - pull the new code instead"}
        self.busy = True
        self.status = f"downloading v{m['version']}…"
        self.on_change()
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = self.dir / f"SCMineLink-{m['version']}.download"
            h = hashlib.sha256()
            if not self._exe_url:
                raise ValueError("check for updates first")
            with self._get(self._exe_url, timeout=120) as r, open(tmp, "wb") as f:
                while chunk := r.read(1 << 16):
                    h.update(chunk)
                    f.write(chunk)
            if h.hexdigest() != m["sha256"] or tmp.stat().st_size != m["size"]:
                tmp.unlink(missing_ok=True)
                raise ValueError("downloaded file doesn't match the signed release - refused")
            cur = Path(sys.executable)
            old = cur.with_suffix(".old.exe")
            if old.exists():
                old.unlink()
            os.replace(cur, old)            # a running exe can be renamed, just not overwritten
            try:
                os.replace(tmp, cur)
            except OSError:
                os.replace(old, cur)        # put the original back
                raise
            self.status = f"installed v{m['version']} - restarting"
            self.on_change()
            on_restart(cur)
            return {"ok": True}
        except Exception as e:
            self.status = f"update failed: {e}"
            self.busy = False
            self.on_change()
            return {"ok": False, "error": str(e)}


def restart_into(exe: Path):
    """Start the new exe (it inherits our admin rights); it waits for this process to exit before
    binding the dashboard port. The caller then shuts down."""
    subprocess.Popen([str(exe), "--wait-pid", str(os.getpid())], close_fds=True,
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))


def wait_for_pid(pid: int, timeout: float = 20.0):
    try:
        import psutil
    except ImportError:
        time.sleep(3)
        return
    end = time.time() + timeout
    while time.time() < end and psutil.pid_exists(pid):
        time.sleep(0.2)
