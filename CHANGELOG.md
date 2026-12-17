# Changelog

All notable changes to SC MineLink. Each entry says what changed and why. `tools/release.py publish` uses the
section for the version being released as the GitHub release notes.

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
