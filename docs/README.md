# SC MineLink developer docs

For whoever works on the code next, a person or an LLM. For what the app does from a player's point of view, see the
top-level [README](../README.md). For what changed in each release, see [CHANGELOG](../CHANGELOG.md).

SC MineLink was split off from [SC DataLink](https://github.com/NoPaycheque/SC-DataLink) 0.19.11 (2026-12-15): the
mining features, the wallet, groups and the updater came over; combat, servers, economy, clips, the FPS counter,
the PC advisor and USER.cfg stayed behind. Code that came over keeps its comments, so some mention DataLink history.

| Page | Read it when you're... |
|---|---|
| [mining.md](mining.md) | changing anything on the Mining tab: signature decoding, spawn data per location (and updating it each patch), reading the mining HUD, the group tally |
| [sharing-and-relay.md](sharing-and-relay.md) | touching groups (codes, encryption, Nostr relays, a group's own relay), compatibility with SC DataLink, or update downloads |
| [terms-of-service.md](terms-of-service.md) | **read before adding a feature**: what the app may read, share and never do |
| [settings-and-data.md](settings-and-data.md) | adding a setting, or looking for where something is stored |
| [testing.md](testing.md) | running and writing tests, replaying logs, smoke-testing the backend |
| [releasing.md](releasing.md) | building, signing and publishing a release, and the antivirus-safe build |
| [linux.md](linux.md) | running on Linux: what works there (no screen reading yet) |
| [gotchas.md](gotchas.md) | about to change something: mistakes already made once |

## The 30-second version
- **What it is:** one Windows exe (Python, PyInstaller). A Tk control window plus a local web dashboard at
  `http://127.0.0.1:3980` (3980-3989; SC DataLink uses 3970-3979, so both can run). Runs as the normal user.
- **Where the data comes from:**
  - `Game.log`: only who you are, your quantum jumps (where you are, which ship), leaving the pilot seat, Fleet
    Manager terminals opening, and rocks the log names near you. **The log has nothing about pings, scans or cargo.**
  - **Your screen** (Windows OCR): the ping signature, the RESULTS panel of a scanned rock, the CARGO panel, the
    mobiGlas balance.
  - **Spawn data** per location: `app/data/mining.json`, built from the Star Citizen Wiki's game data.
- **Groups:** SC DataLink's protocol, unchanged. Same codes, same keys, same envelope. SC MineLink only sends and
  accepts `mine` records (plus `hello`).
- **Updates:** signed GitHub releases of `NoPaycheque/SC-MineLink`, with SC MineLink's **own** Ed25519 key.

## How it fits together
`run.py` → `app/main.py:main()` builds one `Companion` (`app/core.py`), starts it, then runs the Tk `ControlWindow` on
the main thread. Closing the window stops everything (`Companion.stop()`, then `os._exit(0)`).

| Thread | Class (file) | Job |
|---|---|---|
| main (Tk) | `ControlWindow` (control_window.py) | Status window; refreshes once a second from `Companion.health()` |
| `LogTailer` | tailer.py | Polls `Game.log` every 0.5 s, hands new lines to `Companion._on_lines` |
| `StatePusher` | `Companion._push_loop` | Every 0.5 s: a snapshot to open dashboards if something changed; hourly update check; auto-close |
| HTTP server | `DashboardServer` (server.py) | Static files, JSON API, the SSE stream |
| `ProcessMonitor` | procmon.py | Is `StarCitizen.exe` running (also follows LIVE/PTU) |
| `MiningReader` | mining.py | OCRs the middle of the game window every 1.5 s (4 s when idle), in any ship with the game in front (hauls count only in a mining ship) |
| `WalletReader` | wallet.py | OCRs the mobiGlas bottom bar every 1.5 s while the game is in front |
| `PartyLoop` / `GroupNet` / `Nostr <url>` | core.py / party.py / nostr.py | The group link |

```
Game.log ─LogTailer─> Companion._on_lines ─> LineParser.feed (parsers/) ─> MineState.apply (state.py) ─> dirty
screen  ─MiningReader / WalletReader─> MiningLedger / WalletLedger ─> dirty
group   ─GroupNet─> MineState.apply_remote ─> core.mining_remote ─> MiningLedger.add_group ─> dirty
StatePusher: dirty and a tab open -> Broadcaster.send("state", MineState.snapshot()) -> app.js re-renders
```

## Module map
| File | Owns |
|---|---|
| `app/__init__.py` | `__version__`, `APP_NAME`, `APP_SLUG` (data folder / exe / update id). Bump `__version__` for every release |
| `app/main.py` | Startup and shutdown, CLI flags (`--log <file>`, `--no-browser`, `--wait-pid <pid>`) |
| `app/core.py` | `Companion`: builds everything, the group loop, the HTTP API's backend, `mining_info()` and `wallet_info()` views |
| `app/config.py` | `DEFAULT_SETTINGS`, `Settings`, `JsonFile`, `data_dir()`, `resource_path()` |
| `app/state.py` | `MineState` (you, where you are, rocks seen, remote mining records, the snapshot), `ShipTracker` |
| `app/parsers/` | `LineParser` and the five `LINE_RULES` in rules.py; timestamp and name helpers in common.py |
| `app/places.py` | Readable names for quantum destinations the mining data doesn't know |
| `app/mining.py` | `MiningData` (spawn data, `decode`, `chart`, `find_ore`), OCR parsers, `HaulTracker`, `MiningReader`, `MiningLedger`, `clean_record` |
| `app/wallet.py` | Balance / claim fee / landing price OCR, `WalletReader`, `WalletLedger` |
| `app/screen.py` | Finding the game window (DPI-aware), `OcrReader` (Windows OCR), the image helpers (`crop`, `prep`, `region_of`) and the `ScreenReader` scaffolding both screen readers share |
| `app/ocrtext.py` | The OCR misread-correction tables and number parsing shared by both screen readers (`fix_digits`, `GROUPED`, `num`, `scu_amount`, fee/price letter fixes) |
| `app/party.py`, `app/nostr.py` | Groups: codes, keys, envelope, relays (see [sharing-and-relay.md](sharing-and-relay.md)) |
| `app/update.py` | `Updater`: signed releases from GitHub |
| `app/server.py` | `DashboardServer`, `Broadcaster`, routes |
| `app/static/` | The dashboard: `index.html`, `app.js`, `style.css` |
| `app/browsers.py`, `app/game_paths.py`, `app/procmon.py`, `app/tailer.py`, `app/osinfo.py` | Opening the browser, finding installs, the game process, following the log, OS differences |
| `tools/update_mining_data.py` | Rebuilds `app/data/mining.json` from the wiki (once per patch) |
| `tools/release.py` | `genkey`, `publish` |

## API
GET: `/events` (SSE: `bootstrap`, `state`, `event`), `/api/health`, `/api/bootstrap`, `/api/installs`,
`/api/browsers`, `/api/mining_places`, `/api/mining_find?ore=&group=`, `/api/mining_decode?sig=&place=`,
`/api/mining_csv`.
POST: `/api/settings`, `/api/mining_tally`, `/api/group`, `/api/party_forget`, `/api/version`, `/api/update_check`,
`/api/update_install`, `/api/open_dashboard`, `/api/open_folder`.

Every request must be addressed to a loopback Host (DNS-rebinding guard). POSTs must also send
`Content-Type: application/json` and, if there's an `Origin`, a loopback one (CSRF guard: a cross-site page can't
send JSON without a CORS preflight, which the server never grants). Anything else gets 403.

The snapshot (`MineState.snapshot()`) holds `me`, `location`, `ship`, `game`, `rocks_seen`, `mining`, `wallet`,
`party`, `update`, `settings`, `default_nostr_relays`. It is re-sent on every change: keep every list in it bounded.
