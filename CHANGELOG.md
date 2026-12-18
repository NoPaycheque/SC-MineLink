# Changelog

All notable changes to SC MineLink. Each entry says what changed and why. `tools/release.py publish` uses the
section for the version being released as the GitHub release notes.

## [0.2.1] - 2026-12-17
### Changed
- **Screen reading works in any ship, not only mining ships.** Scouts can now ping and scan rocks, and the signature
  and the rock's RESULTS show up on their Mining tab, decoded for where they are.
  - **Why:** crews often fly a scout that finds the rocks for the miners, and its pings were never read.
  - Cargo growth still only counts as mined ore (the group tally) in a mining ship: Prospector, MOLE, ROC, Golem,
    Arrastra or Orion. Cargo loaded into a hauler or scout is shown but never shared as a haul.
  - In other ships the Control window and Mining tab say "pings and scans only". After a minute with nothing
    mining-related on screen, reads slow to every 4 s, as before.

## [0.2.0] - 2026-12-17
The first public release of SC MineLink. It's 0.1.0 plus the fixes from a code review before going public.

### Security
- **Other websites can no longer change SC MineLink's settings through your browser.** The dashboard server only
  answered requests addressed to `127.0.0.1`, but a web page open in another tab could still send it a plain form
  post. That could switch you into someone else's group (sending them your mining records) or change your settings.
  The server now only accepts the dashboard's own JSON requests from the dashboard itself.
  - **Why:** the dashboard listens on your PC while you browse. No page but its own should be able to control it.

### Fixed
- **The group link no longer fails every second while it's offline.** While the link to the relays was down or
  reconnecting, a missing import made the group loop error once a second. That filled `app.log`, and records waiting
  to be sent were never capped at 300.
- **Ores added by a mining-data refresh are recognised right away.** The screen reader learned the ore names only
  at startup, so after the daily data refresh a new patch's ores weren't read off rock scans and the cargo hold until
  the app was restarted.
- **A second copy of SC MineLink really moves to the next port.** On Windows, a second copy could bind 3980 alongside
  the first, so a dashboard tab reached either one at random. It now takes 3981 (up to 3989) as intended. It also
  writes its own `app.2.log` instead of emptying the first copy's log.
- **A refused request now always gets its answer.** The server used to close the connection without reading the
  request, and Windows then reset it, so the caller sometimes saw a dropped connection instead of the error.
- **Better checks behind the scenes:** a regression test for the group loop and tests for the new request guard.

### Changed
- **Built-in relay list:** `nostr.mom` stopped passing messages, so `nostr.bitcoiner.social` replaces it. Groups
  still connect with SC DataLink members, since only one relay in common is needed.
- **The version jumps to 0.2.0** to mark the first public release (0.1.x was never published).

## [0.1.0] - 2026-12-15
### Added
- **SC MineLink: the mining part of SC DataLink, as an app of its own.** For players who only want the mining tools,
  without combat stats, server tracking, the FPS counter and the rest. It brings over, unchanged:
  - **Live mining:** the ping signature read off your screen and decoded for where you are, the last rock scanned,
    your cargo hold, and the rocks the game log names near you.
  - **This location:** what spawns here, with odds, cluster sizes and the signature for 1-8 rocks; rocks you scanned.
  - **Ore finder:** every place an ore spawns, for ship, ROC and hand mining.
  - **Group tally:** how much each crew member mined, quality rocks (your own cutoff), CSV download and a summary for
    Discord.
  - **Wallet:** your balance read off the mobiGlas, now with how much it changed since the app started, and the claim
    fees and landing prices seen on screen.
- **Groups work with SC DataLink.** The group protocol is SC DataLink's, unchanged: a code from either app works in
  both, and a crew using both apps has one mining tally. SC MineLink only shares and accepts mining records.
  - **Why:** crews shouldn't have to pick one app to keep their tally together.
- **Its own updates:** signed releases from `NoPaycheque/SC-MineLink`, with SC MineLink's own signing key. An SC
  DataLink release is never installed over SC MineLink.

- **A screen-only mode: Settings → "read Game.log" can be switched off.** SC MineLink then never opens Game.log and
  works from your screen alone; you pick where you mine on the Mining tab, and your handle for the group is read off
  your mobiGlas (or typed in Settings).
  - **Why:** some players would rather no tool touched their game files at all.

### Changed (compared with SC DataLink)
- **Runs without administrator rights.** Only the FPS counter needed them, and it isn't part of SC MineLink.
- **Its own data folder and port** (`%LOCALAPPDATA%\SCMineLink`, dashboard on 3980), so both apps can be installed
  and run side by side.
