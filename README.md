# SC MineLink

A mining companion for Star Citizen on Windows. It is the mining part of
[SC DataLink](https://github.com/NoPaycheque/SC-DataLink), on its own: no combat stats, no server tracking, no FPS
counter. Just what you need while you mine, and a running tally for your crew.

It runs next to the game: a small control window plus a dashboard in your browser (`http://127.0.0.1:3980`).

## What it does
- **What's that ping?** Ping your radar near a mining area. The number over a cluster is *base signature × number of
  rocks*, so 11,565 at CRU-L1 is **3 × Titanium**. SC MineLink reads that number off your screen and lists what it can
  be **where you are**, with the odds, before you fly over. You can also type any signature in.
- **Where am I?** Taken from your last quantum jump in the game's log (or pick the place yourself).
- **What spawns here:** each deposit at your location, its odds, the cluster sizes it spawns in and the signature for
  1-8 rocks. Data from the Star Citizen Wiki's game data, updated each patch.
- **Rock scans:** scan a rock in mining mode and its RESULTS panel is read and kept: ore, mass, resistance,
  instability, each material's share and quality.
- **Cargo hold:** the CARGO panel of your mining ship's HUD, and how much you actually got from each rock.
- **Ore finder:** pick an ore and see every place it spawns, for ship, ROC or hand mining.
- **Group tally:** everyone in your group shares how much they mined from each rock. Quality rocks (700+ by default,
  your own cutoff) go in the group's rock log. Download it as CSV or copy a summary for Discord.
- **Wallet:** your aUEC balance, read off your mobiGlas, and how much it changed this session (e.g. after selling ore).

Screen reading uses Windows' own OCR. It only looks while Star Citizen is in front and you're in a mining ship
(Prospector, MOLE, ROC, Golem, Arrastra, Orion), and nothing leaves your PC except your group's encrypted mining
records.

## Groups work with SC DataLink
SC MineLink uses SC DataLink's group protocol unchanged. **A group code from either app works in both**, so a crew
where some use SC DataLink and some use SC MineLink ends up with one mining tally. Groups run over public
[Nostr](https://nostr.com) relays by default (no server to run, no port forwarding) or your group's own
[relay server](https://github.com/NoPaycheque/SC-DataLink-RelayServer). Messages are end-to-end encrypted and signed.

## Install
Download `SCMineLink.exe` from the [latest release](https://github.com/NoPaycheque/SC-MineLink/releases/latest) and
run it. It doesn't need administrator rights. It updates itself: new versions are signed, and the app only installs
an update whose signature checks out.

Both apps can be installed side by side: SC MineLink keeps its own data folder (`%LOCALAPPDATA%\SCMineLink`) and port.

## Staying inside the rules
SC MineLink reads the log file the game writes for you and your own screen. It never touches the game's memory,
files, input or network, and it doesn't read or share anything about other players. See
[docs/terms-of-service.md](docs/terms-of-service.md).

**Rather not have anything read Game.log?** Untick **Settings → read Game.log**. SC MineLink then never opens the
file and works from your screen alone. You pick where you mine on the Mining tab, and your handle for the group is
read off your mobiGlas (or typed in Settings). What you lose: the automatic location and ship, the rocks the log names
near you, and the claim-fee prompt when a Fleet Manager terminal opens.

## For developers
Start at [docs/README.md](docs/README.md). Run from source with `.venv\Scripts\python.exe run.py`, build with
`build.bat`.

## License
Apache-2.0 (see [LICENSE](LICENSE) and [NOTICE](NOTICE)). Star Citizen® is a trademark of Cloud Imperium Rights LLC.
SC MineLink is a fan-made tool, not affiliated with or endorsed by Cloud Imperium Games.
