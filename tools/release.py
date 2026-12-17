"""SC MineLink release tool.

  python tools/release.py genkey                 create the release signing key (once; BACK IT UP)
  python tools/release.py publish                build, sign and publish the current version to GitHub
        --skip-build     publish dist/SCMineLink.exe as it is (already built and tested)
        --required       older apps (0.13.8+) install this release automatically
        --notes "..."    override the release notes (normally taken from CHANGELOG.md)

Release notes come from the `## [<version>]` section of CHANGELOG.md. Publishing refuses to run without
one, so every public release says what changed and why (see docs/releasing.md).

Signing: Ed25519. The private key lives in keys/release_signing_key.pem (git-ignored, never uploaded).
The app only installs an update whose manifest is signed by this key (public key in app/update.py),
and whose exe matches the signed SHA-256 - so a compromised GitHub/Cloudflare/token can't push malware.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parent.parent
KEY = ROOT / "keys" / "release_signing_key.pem"
OUT = ROOT / "release_out"
REPO_FILE = ROOT / "tools" / "github_repo.txt"   # "<owner>/SC-MineLink"


def canonical(manifest: dict) -> bytes:
    return json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()


def genkey():
    if KEY.exists():
        sys.exit(f"{KEY} already exists - refusing to overwrite (it would break updates for everyone).")
    KEY.parent.mkdir(exist_ok=True)
    k = Ed25519PrivateKey.generate()
    KEY.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    print("Private key:", KEY, "(BACK THIS UP somewhere safe and private)")
    print("Public key (goes in app/update.py RELEASE_PUBLIC_KEY):", base64.b64encode(pub).decode())


def load_key() -> Ed25519PrivateKey:
    return serialization.load_pem_private_key(KEY.read_bytes(), password=None)


def version() -> str:
    m = re.search(r'__version__ = "([^"]+)"', (ROOT / "app" / "__init__.py").read_text(encoding="utf-8"))
    return m.group(1)


def changelog_section(ver: str, text: str | None = None) -> str | None:
    """The body of '## [<ver>] ...' in CHANGELOG.md (up to the next '## ['), or None if there is none."""
    if text is None:
        path = ROOT / "CHANGELOG.md"
        if not path.exists():
            return None
        text = path.read_text(encoding="utf-8")
    m = re.search(rf"^## \[{re.escape(ver)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.S | re.M)
    body = m.group(1).strip() if m else ""
    return body or None


def sign_file(exe: Path, ver: str, notes: str, min_version: str | None = None, app: str = "SCMineLink",
              out_name: str = "manifest.json") -> Path:
    data = exe.read_bytes()
    manifest = {"app": app, "version": ver, "sha256": hashlib.sha256(data).hexdigest(),
                "size": len(data), "notes": notes, "date": time.strftime("%Y-%m-%d")}
    if min_version:
        manifest["min_version"] = min_version   # apps older than this install the update without asking
    sig = load_key().sign(canonical(manifest))
    OUT.mkdir(exist_ok=True)
    out = OUT / out_name
    out.write_text(json.dumps({"manifest": manifest, "sig": base64.b64encode(sig).decode()}, indent=1), encoding="utf-8")
    return out


def run(cmd, **kw):
    print(">", " ".join(map(str, cmd)))
    subprocess.run(cmd, check=True, cwd=ROOT, **kw)


def publish(notes: str, skip_build: bool, required: bool = False):
    ver = version()
    repo = REPO_FILE.read_text(encoding="utf-8").strip()
    if not notes:
        notes = changelog_section(ver)
        if not notes:
            sys.exit(f"CHANGELOG.md has no '## [{ver}] - <date>' section. Add what changed and why, then publish again.")
    if not skip_build:
        run(["cmd", "/c", str(ROOT / "build.bat")])  # full path: bare names aren't searched in the cwd everywhere
    exe = ROOT / "dist" / "SCMineLink.exe"
    # --required: every older app installs this release automatically
    manifest = sign_file(exe, ver, notes, min_version=ver if required else None)
    run(["git", "add", "-A"])
    subprocess.run(["git", "commit", "-m", f"Release v{ver}"], cwd=ROOT)  # may be 'nothing to commit'
    run(["git", "tag", "-f", f"v{ver}"])
    run(["git", "push", "origin", "main", "--force-with-lease"])
    run(["git", "push", "origin", f"refs/tags/v{ver}", "--force"])   # only this release's tag - never every local tag
    notes_file = OUT / "release_notes.md"   # a file, not --notes: keeps markdown and line breaks intact
    notes_file.write_text(notes + "\n\nFull history: see CHANGELOG.md in the repository.\n", encoding="utf-8")
    run(["gh", "release", "create", f"v{ver}", str(exe), str(manifest), "--repo", repo,
         "--title", f"SC MineLink v{ver}", "--notes-file", str(notes_file)])
    print(f"Published v{ver}. Apps offer it on their next update check (hourly).")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("genkey")
    p = sub.add_parser("publish")
    p.add_argument("--notes", default="", help="override the notes taken from CHANGELOG.md")
    p.add_argument("--skip-build", action="store_true")
    p.add_argument("--required", action="store_true",
                   help="older apps install this update automatically (apps 0.13.8 and newer)")
    a = ap.parse_args()
    genkey() if a.cmd == "genkey" else publish(a.notes, a.skip_build, a.required)
