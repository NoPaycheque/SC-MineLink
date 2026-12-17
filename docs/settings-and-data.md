# Settings and stored data

## Where things live
- **User data:** `%LOCALAPPDATA%\SCMineLink\` (`config.data_dir()`; `~/.local/share/SCMineLink` on Linux). It is
  separate from SC DataLink's folder on purpose (`OLD_SLUGS` is empty): both apps can be installed side by side.
- **To run a throwaway copy without touching the user's data**, point `LOCALAPPDATA` somewhere else (see
  [testing.md](testing.md)).

| Path | Written by | Holds |
|---|---|---|
| `settings.json` | `config.Settings` | Every setting (below). Written atomically, only when a value changes |
| `mining.json` | `MiningLedger` (mining.py) | Rocks you scanned `{scans: [...]}` (newest 2000), and the group mining log `{group: [...]}` (yours and your group's records, newest 5000). Not in any log: keep it |
| `mining_data.json` | `MiningData.refresh` | The latest spawn data from GitHub, at most a day old. Used when newer than the bundled copy; safe to delete |
| `wallet.json` | `WalletLedger` (wallet.py) | Balance readings `[{ts, value, opened, first}]` and screens seen `[{ts, last, kind, vehicle, fee, location, prices}]`. Not in any log: keep it |
| `identity.json` | `party.Identity` | This install's Ed25519 signing key for the group. **Never sent anywhere** |
| `party_peers.json` | `party.Pins` | Group members' public keys (trust on first use) |
| `updates\` | `Updater` | Downloads in progress |
| `app.log` | `main._setup_logging` | Debug log of this run. The previous run's is kept as `app.prev.log` |

**Moving from SC DataLink:** your mining history is in DataLink's `%LOCALAPPDATA%\SCDataLink\mining.json`. The file
format is the same; copy it into `SCMineLink\` (with SC MineLink closed) to bring your scans and group log over.
Group records also come back on their own: members re-send the last 12 hours.

## Settings (`config.DEFAULT_SETTINGS`)
**To add a setting, add it to `DEFAULT_SETTINGS` with a comment.** Keys not listed there are dropped silently.

| Key | Default | Meaning |
|---|---|---|
| `port` | 3980 | Dashboard port. The next free one up to 3989 is used if it's busy |
| `version`, `custom_paths` | `LIVE`, [] | Which install to follow; extra install folders. The app also follows the install being played |
| `alert_sound`, `theme` | true, dark | A beep when a group member mines a quality rock; dashboard theme |
| `window_pos` | null | Control window `[x, y]`, saved on close |
| `browser` | "" | Exe path of the browser that opens the dashboard (one of `browsers.installed()`); "" = Windows' default |
| `auto_close_minutes` | 60 | Close SC MineLink after this long without Star Citizen (0 = never), so a forgotten copy doesn't keep you "online" to the group |
| `read_game_log` | true | Follow Game.log. **false = screen only:** no `LogTailer`, the file is never opened (only its size/date is listed under installs). Who you are comes from `handle`, where you mine from `mining_place` |
| `handle` | "" | Your handle when Game.log isn't read (the group needs one). Filled in from the mobiGlas bottom bar (`WalletReader.on_handle`, two equal reads) when empty |
| `mining_ocr`, `mining_place` | true, "auto" | Read pings, scans and cargo off the screen; where you mine ("auto" = your last quantum jump, or a location slug) |
| `mining_hq_quality` | 700 | A mined rock with an ore of this quality or better is a "quality rock" in the group's log, CSV and feed (0-1000) |
| `mining_tally_since` | "" | Start of the group tally (UTC ISO), set by "Start a new tally"; "" = the last 12 hours |
| `wallet_ocr` | true | Read the balance off the mobiGlas, and claim fees and landing prices |
| `group_code` | "" | Group code; "" = no group. The same codes as SC DataLink |
| `party_share` | true | Share your mining records with the group |
| `nostr_relays` | null | Public Nostr relays to use; null = `nostr.DEFAULT_RELAYS` |
| `relay_url` | "" | The group's own relay (overrides Nostr) |
