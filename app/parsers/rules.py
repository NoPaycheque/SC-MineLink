"""Single-line Game.log rules: only what the mining and wallet features need.

Every pattern comes from SC DataLink, where it was matched against real 4.x / 5.0 Game.log lines (the sample
lines are in tests/test_parsers.py). Each handler returns an event dict (type + cat + fields) or None.

What the log gives SC MineLink:
  * who you are         - <AccountLoginCharacterStatus_Character> / the nickname="..." playerGEID=... line
  * where you are       - your own quantum jumps (<Player Selected Quantum Target> ... selected point X)
  * which ship          - the quantum lines name the ship; <Vehicle Control Flow> ClearDriver = left the pilot seat
  * Fleet Manager open  - <OnRequestFetchVehicles> (wakes the wallet reader for the claim fee)
  * rocks near you      - 'MineableRock_<kind>_<ore>_...' entity lines (only some rocks, and not where)

The log has NOTHING about pings, scans, fractures or ore in your hold: that is read off the screen (mining.py).

Adding a marker:
  1. copy a real line from Game.log into a test in tests/test_parsers.py;
  2. add a regex here and an entry (needle, regex, handler) to LINE_RULES - the needle is a cheap substring
     test before the regex runs, and the FIRST matching entry wins;
  3. handle the new event type in MineState._on_<type> (state.py)."""
from __future__ import annotations

import re

from .common import pretty_rock, pretty_ship

# ---------------------------------------------------------------- session ---
LOGIN_RE = re.compile(
    r"<AccountLoginCharacterStatus_Character> Character: .*?geid (\d+) .*?- name (\S+) - state STATE_CURRENT")
NICK_RE = re.compile(r'nickname="([^"]+)" playerGEID=(\d+)')

# ------------------------------------------------------------ your ships ---
# Leaving the pilot seat (the only "you were flying X" line 4.x writes).
VEHICLE_RELEASE_RE = re.compile(
    r"<Vehicle Control Flow> CVehicleMovementBase::ClearDriver: Local client node \[(\d+)\] releasing control "
    r"token for '([A-Za-z0-9_]+?)_(\d{9,})' \[(\d+)\]")
# A Fleet Manager (ASOP) terminal loaded your ship list. Claims and their fees are NOT logged - this only tells
# the wallet reader (wallet.py) when to look at the screen.
ASOP_OPEN_RE = re.compile(r"<OnRequestFetchVehicles> Fetching player vehicle list")
# Client-side quantum travel of the ship you are in.
QT_RE = re.compile(r"<(Player Selected Quantum Target|Quantum Drive Arrived)[^>]*> .*?\| (?:NOT )?AUTH \| "
                   r"([A-Za-z0-9_]+?)_(\d{9,})\[\d+\]\|")
QT_DEST_RE = re.compile(r"selected point (\S+) as their destination")   # e.g. LOC_RR_S2_L1 (= CRU-L1)

# ----------------------------------------------------------------- mining ---
ROCK_RE = re.compile(r"Class\((MineableRock_[^)]+)\)")
ROCK_ID_RE = re.compile(r"'MineableRock_\S+?_(\d{9,}) ")


def _rock(m):
    idm = ROCK_ID_RE.search(m.string)
    return {"type": "rock_nearby", "cat": "mining", "rock_class": m.group(1),
            "rock": pretty_rock(m.group(1)), "entity_id": idm.group(1) if idm else None}


# (quick substring prefilter, regex, handler(match))
LINE_RULES = [
    ("<AccountLoginCharacterStatus_Character>", LOGIN_RE,
     lambda m: {"type": "login", "cat": "session", "geid": m.group(1), "name": m.group(2)}),
    ("MineableRock_", ROCK_RE, _rock),
    ("<Vehicle Control Flow>", VEHICLE_RELEASE_RE,
     lambda m: {"type": "vehicle_release", "cat": "ship", "geid": m.group(1), "vehicle_class": m.group(2),
                "vehicle_id": m.group(4), "ship": pretty_ship(m.group(2))}),
    ("<OnRequestFetchVehicles>", ASOP_OPEN_RE, lambda m: {"type": "asop_open", "cat": "economy"}),
    ("Quantum", QT_RE,
     lambda m: {"type": "qt", "cat": "ship", "stage": "select" if m.group(1).startswith("Player") else "arrive",
                "vehicle_class": m.group(2), "vehicle_id": m.group(3), "ship": pretty_ship(m.group(2)),
                "dest": (QT_DEST_RE.search(m.string) or [None, None])[1]}),
]
