# Building and releasing

## Version numbers
Bump the **patch** number for releases (0.1.1, 0.1.2, ... 0.1.10) before moving to the next minor; ask the owner before a minor bump.

## Every release
1. **Make the change and add tests.** Run `.venv\Scripts\python.exe -m unittest discover -s tests -q`.
2. **Bump `__version__`** in `app/__init__.py`.
3. **Add a CHANGELOG.md entry** at the top. If there's an `## [Unreleased]` section, rename it to the new version:
   ```
   ## [0.1.1] - 2026-12-20
   ### Fixed
   - What a player notices, in plain words.
   - **Why:** the reason, when it isn't obvious.
   ```
   - Sections: Added, Changed, Fixed, Removed, Security.
   - Write for players and future maintainers, not as a commit log. Say what changed and why.
   - These notes become the public GitHub release text.
4. **Build:** `build.bat`. If the user's app is running, rename `dist\SCMineLink.exe` to `SCMineLink.old.exe` first (Windows allows renaming a running exe, but not overwriting it).
5. **Commit** with a descriptive message, authored by the repo's configured identity (PartialLaugh). **No `Co-Authored-By` or AI-attribution lines.**
6. **Publish:** `.venv\Scripts\python.exe tools\release.py publish --skip-build`. This:
   - takes the notes from the CHANGELOG section for this version, and **refuses to publish if there isn't one**;
   - writes `release_out/manifest.json` (version, sha256, size, notes, date, and optionally `min_version`) and signs it with `keys/release_signing_key.pem`;
   - commits anything left, tags `v<version>`, and pushes;
   - creates the GitHub release with the exe and the manifest, using the CHANGELOG section as the body.
7. **Optional, `--required`:** every app installs this release automatically. Use it for fixes that matter to the whole group (e.g. wrong data being shared). An app waits until Star Citizen isn't running before installing it (`Companion._required_update`).

**Linux:** publishing the release starts `.github/workflows/linux.yml` on GitHub. It builds `SCMineLink-x86_64.AppImage`, checks that it starts, and attaches it to the same release a few minutes later. No key is needed, because the AppImage doesn't install updates itself. Check the Actions tab if it doesn't appear. See [linux.md](linux.md).

Apps pick up a new release at their next hourly check. The download link for people is always `https://github.com/NoPaycheque/SC-MineLink/releases/latest`.

## Before each release
- Run `tools\probe_nostr_relays.py`. If any relay in `nostr.DEFAULT_RELAYS` fails, swap it for one that passes. Members only need one relay in common, but the more that work, the better.

## Public repositories
- This repo is meant to be public, like SC DataLink and [SC-DataLink-RelayServer](https://github.com/NoPaycheque/SC-DataLink-RelayServer). It starts fresh at 0.1.0 (split from SC DataLink 0.19.11), with no earlier history.
- **Never commit:** group codes, private relay addresses, tokens, keys, or anyone's personal details. The release signing key lives only in `keys/`, which is git-ignored.
- **Licenses:** Apache-2.0 plus a `NOTICE` that credits the project, in both repos. `THIRD-PARTY-NOTICES.md` covers what's bundled in the exe. **Keep it current when a dependency is added.**
- **The GitHub social preview image** (Settings → General → Social preview) needs a PNG or JPG upload by hand. Export `branding/sc-minelink-github-banner-v2.svg` to a 1280×640 PNG for it.

## Keys and secrets
- **Release signing key:** `keys/release_signing_key.pem`. It is git-ignored and **must never be committed, uploaded or pasted anywhere**.
  - It is SC MineLink's **own** key (created 2026-12-15), not SC DataLink's. Back it up somewhere safe and private.
  - Losing it means no app can be updated again; they would all need a manual reinstall with a new public key.
  - The public key is `RELEASE_PUBLIC_KEY` in `app/update.py`.
  - `release.py genkey` refuses to overwrite an existing key.
- **GitHub:** the CLI (`gh`) is logged in on the publisher's PC. Releases go to `NoPaycheque/SC-MineLink` (`tools/github_repo.txt`).

## The antivirus-safe build
Browsers and antivirus engines (Elastic, SentinelOne, SecureAge on VirusTotal) flagged the app. The reason: PyInstaller's **stock pre-built launcher** is byte-identical in every PyInstaller app, including a lot of malware. The fixes:
- **A self-compiled launcher.**
  - `tools/build_bootloader.bat` runs `vcvars64`, sets `PYINSTALLER_COMPILE_BOOTLOADER=1`, and reinstalls PyInstaller from source. This needs VS 2022 C++ Build Tools, which are installed.
  - `build.bat` runs it automatically when PyInstaller is missing.
- **`tools/check_bootloader.py`** refuses to build if `runw.exe` matches a known stock hash.
  - **If you upgrade PyInstaller,** add the new version's stock `runw.exe` sha256 to `STOCK_RUNW` and rebuild the launcher.
- **A version resource.** `tools/version_info.py` writes `build/version_info.txt` (company PartialLaugh, product SC MineLink). An exe without one looks suspicious to ML scanners.
- **Code signing:** a self-signed certificate doesn't help, and a real code-signing certificate costs money (the user declined).
- **SmartScreen** "not commonly downloaded" warnings fade as more people download a given build.
