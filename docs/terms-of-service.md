# Staying inside the Star Citizen Terms of Service

SC MineLink is a companion app, not a cheat. Every feature has to fit the rules below. Check a new
feature against this page **before** building it. `tests/test_tos_compliance.py` guards the parts that can be tested.

## The rules that matter (read 2026-12-13)
- **EULA** (US 1.2), Section I. You may not use:
  - "cheats, automation software (bots), hacks, mods or any other unauthorized third party software designed to
    modify the Game experience **and/or give you an advantage over other players**";
  - "unauthorized third party software that intercepts, 'mines', or **otherwise collects information from or through
    the Game**". That includes reading game memory. RSI "may, at its sole and absolute discretion, allow the use of
    certain third party user interfaces".
- **Terms of Service** (2026-10-30), Section IV. No "bots, spiders, scrapers… data scraping or harvesting", including
  "**scraping or harvesting information about other users**", and no "auto" / "macro" / "cheat utility" software.
- **Precedent.** In 2023 CIG called SCGameLink (one pilot controlling several turrets) forbidden under the
  "advantage over other players" clause.
- **In practice.** Log readers and screen-reading tools (mining scanners, kill trackers, overlays) are posted openly on
  RSI's own forums and community hub. That is tolerance, not approval: CIG has no approved-tools list.

## What SC MineLink does
| Does | Why it's fine |
|---|---|
| Reads `Game.log`, the plain text file the game writes for you: only who you are, your own quantum jumps, leaving your pilot seat, Fleet Manager terminals opening, and rocks named near you | It's not game memory, nothing in the game is changed, and it's all about you. Same as every public log tool |
| Reads **your own screen** for the ping signature, rock scans, your cargo and your balance | It reads what you're looking at, the way community mining tools do |
| Shares with your group how much **you** mined from each rock | It's word of mouth ("got 3 SCU of quality 800 Quantainium"), end-to-end encrypted |
| Uses community data: the Star Citizen Wiki's game data for mining spawns | Public data that doesn't come from the game client |

**Screen only:** players who'd rather nothing read their `Game.log` can untick *Settings → read Game.log*
(`read_game_log`). The tailer is then never started; `tests/test_tos_compliance.py` (`ScreenOnlyTests`) checks it.

## What SC MineLink does NOT do
SC MineLink was split off from SC DataLink after DataLink's 0.19.4-0.19.5 Terms-of-Service clean-up, and inherits it:
- **No log lines naming players or ships the game doesn't show you** (elevator riders, entity clean-up, desync
  warnings, zone crossings, multi-tool users, ATC resets). That works like an ESP. `tests/test_tos_compliance.py`
  checks each format produces nothing.
- **Nothing about other people's fights**, and no combat parsing at all.
- **No sharing of who or what is around you.** It only takes `mine` records from the group; DataLink's other message
  kinds are ignored.
- **No RSI website look-ups.**
- **Never:** reading or writing game memory, changing game files, sending keypresses or mouse input to the game,
  touching game network traffic.

## Before adding a feature
Ask three questions:
1. Is it information the game already **shows you**, or is it about **you**?
2. Would sharing it be the same as a player **saying it** in voice chat?
3. Does it leave the game's memory, files, input and network alone, and RSI's website too?

If any answer is no, don't build it.
