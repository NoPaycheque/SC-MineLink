# Gotchas and lessons learned

Short rules, each learned from a real bug or incident (most of them in SC DataLink, before the split).

## Parsing and state
- **The log has nothing about mining.** Pings, scans, fractures and cargo are only on screen. Don't go looking for
  them in `Game.log` again (checked 2026-12-12 on 4.10.3).
- **Sitting down isn't logged.** "The ship you're in" is a best guess from quantum jumps and leaving the pilot seat;
  say so in the UI ("ship:" vs "flying").
- **Since 5.0 the login line says `STATE_UNSPECIFIED`**, so the character comes from the `nickname="…" playerGEID=`
  connection line.
- **The first matching rule in `LINE_RULES` wins.**

## Screen reading
- **The HUD's slashed zero reads as ø, e or O,** and "/" in "CARGO x / y SCU" is often read as "1". The parsers in
  mining.py tolerate these (`fix_digits`, `cargo_anchor`); keep the real OCR lines in tests when you change them.
- **The mining laser's panel sits at the same height as CARGO, on the left.** Read the cargo list from the word
  CARGO rightwards, or ore names break.
- **A reading must repeat once before it counts** (`_confirmed`), and a balance only counts when two reads agree.
- **DPI.** Screen capture must be DPI-aware (`screen._make_dpi_aware`), or window rectangles are scaled wrongly at
  125% or 150%.
- **OCR costs CPU.** ~0.25 s of one core per read at 4K, so the mining reader only runs with the game in front, and
  slows down after a minute with nothing seen. It runs in every ship (scouts ping and scan for the miners), but cargo
  growth only counts as a mined haul in a mining ship (`MINING_SHIP_RE`): a hauler loading cargo isn't mining.

## Threads
- **Tk only on the main thread.** Other threads leave requests the control window polls in `refresh()`
  (`quit_requested`).
- **Hold `MineState.lock`** when touching state from outside `apply()` (OCR, the group, the process monitor).

## Groups
- **Don't change the group protocol on your own.** It's shared with SC DataLink and the relay server
  ([sharing-and-relay.md](sharing-and-relay.md)).
- **Be a good citizen on public Nostr relays:** bundle, de-duplicate, one message per ~5 s at most, ephemeral kinds
  only, everything identifying inside the encryption.

## Windows
- **A running exe can be renamed, but not overwritten.** The updater and the build both rely on this (`*.old.exe`).
- **Encodings.** PowerShell's `Set-Content` writes ANSI and `Out-File` writes a UTF-8 BOM. Settings are read with
  `utf-8-sig` for that reason.

## Process
- **Automate instead of asking the user to type things.** If data is missing, look in the log, use OCR, or ask for a
  test capture session.
- **Secrets never go into the repo, chat or commands:** the signing key, `GITHUB_TOKEN`, group codes.
- **Every release gets a CHANGELOG entry** that says what changed and why. `release.py` enforces this.
