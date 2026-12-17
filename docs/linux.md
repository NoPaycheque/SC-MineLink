# SC MineLink on Linux

Star Citizen runs on Linux through Wine / Proton (most people use the community's
[LUG Helper](https://github.com/starcitizen-lug/lug-helper) or Lutris). SC MineLink reads the game's `Game.log`
inside that Wine prefix, so the same app works there.

> **Status: new and lightly tested.** It builds, passes every test, and starts on Ubuntu (checked automatically on
> each release), but it hasn't been played with on Linux much yet. Please report what works and what doesn't.

## What works, and what doesn't (yet)

| Works on Linux | Windows only, for now |
|---|---|
| Reading `Game.log` live: where you are (quantum jumps), which ship | **Screen reading**: pings, rock scans, cargo, the balance. That is most of what SC MineLink does, so on Linux it's mainly the location data, the ore finder, typing in signatures, and the group tally. (A Tesseract OCR version could come later; on Wayland, screen capture is blocked anyway) |
| The location chart, the ore finder, decoding a signature you type in | **Installing updates itself.** The AppImage tells you when a new version is out; download it from the release page |
| The group tally (Nostr relays, your group's own relay) | |

## Getting it

### Option 1: the AppImage (easiest)
1. Download `SCMineLink-x86_64.AppImage` from the [latest release](https://github.com/NoPaycheque/SC-MineLink/releases/latest).
2. Make it executable and run it:
   ```
   chmod +x SCMineLink-x86_64.AppImage
   ./SCMineLink-x86_64.AppImage
   ```
   If it says FUSE is missing: install `libfuse2` (Ubuntu/Debian: `sudo apt install libfuse2`), or run it with
   `APPIMAGE_EXTRACT_AND_RUN=1 ./SCMineLink-x86_64.AppImage`.

### Option 2: run it from the source code
Needs Python 3.10 or newer with `venv` and `tkinter`:
- Debian / Ubuntu: `sudo apt install git python3-venv python3-tk`
- Fedora: `sudo dnf install git python3-tkinter`
- Arch: `sudo pacman -S git python tk`

```
git clone https://github.com/NoPaycheque/SC-MineLink.git
cd SC-MineLink
./packaging/linux/run_from_source.sh          # sets itself up the first time, then starts
./packaging/linux/run_from_source.sh --menu   # also adds "SC MineLink" to your applications menu
```
To update: `git pull`, then start it again.

### Option 3: build the AppImage yourself
```
./packaging/linux/build_appimage.sh     # -> dist/SCMineLink-x86_64.AppImage
```
It needs the same packages as option 2, plus `curl`. It runs the tests, builds with PyInstaller, then wraps the
result with [appimagetool](https://github.com/AppImage/appimagetool).

## Where it looks for the game
It searches these Wine prefixes for `drive_c/Program Files/Roberts Space Industries/StarCitizen/<LIVE|PTU|...>`:
- `$WINEPREFIX`, if set;
- `~/Games/star-citizen` (the LUG Helper's and Lutris's default), and any other folder in `~/Games`;
- `~/.wine`, Lutris prefixes in `~/.local/share/lutris/prefixes`, Steam/Proton prefixes.

Somewhere else? In the dashboard: Settings -> custom paths. Add the prefix (e.g. `/mnt/games/sc-prefix`), its
`drive_c`, or the `StarCitizen` folder itself.

## Where it keeps its data
`~/.local/share/SCMineLink` (or `$XDG_DATA_HOME/SCMineLink`): settings, your group, your mining log.
The log of each run is `app.log` there.

## For developers
- `app/osinfo.py`: `IS_WINDOWS` / `IS_LINUX`, the data folder, and `child_env()`. The PyInstaller build sets
  `LD_LIBRARY_PATH` to its bundled libraries, and a browser started with that can crash, so it's put back.
- Windows-only parts are switched off with `IS_WINDOWS`: `screen.available()` (so the mining and wallet readers
  report themselves unavailable) and `Updater.frozen`.
- **The process name under Wine is still `StarCitizen.exe`.** Linux keeps 15 characters of a process name, and
  that one is exactly 15.
- **CI:** `.github/workflows/linux.yml` runs the tests on Ubuntu for every push. For releases it also builds the
  AppImage, starts it on a virtual screen (`xvfb-run`), checks that the dashboard answers, and attaches it to the
  release. It's built on Ubuntu 22.04 so it runs on older distros too.
- Tests that are Windows only are marked `@unittest.skipUnless(os.name == "nt", ...)`.
