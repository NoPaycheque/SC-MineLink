# Copyright 2026 PartialLaugh - https://github.com/NoPaycheque/SC-MineLink
# SPDX-License-Identifier: Apache-2.0   (see LICENSE and NOTICE)
"""Readable names for quantum destination ids from Game.log (taken from SC DataLink's intel.py).

Mining locations are named by mining.MiningData.place_for first; this covers everything else you jump to
(stations, rest stops, mission beacons, moons the mining data doesn't list)."""
from __future__ import annotations

import re




def _sys(s: str) -> str:
    return {"stan": "Stanton"}.get(s.lower(), s.capitalize())


# quantum destination ids seen in the user's 4.x logs -> readable names (first match wins)
DEST_RULES = [
    (r"^(PartyMemberMarker|NavPoint_Dynamic)", None),                  # a marker: says nothing about the place
    (r"^MISSION_QT_Distress", "a distress beacon"),
    (r"^MISSION_QT", "a mission beacon"),
    (r"rs_(?:ext|entry|int)_(\w+?)-leo(\d)", lambda m: f"{m[1].upper()}-L{m[2]} station"),
    (r"(?i)^spaceport_", "a spaceport"),
    (r"(?i)^reststop_|^rs_entry", "a rest stop"),
    (r"rs_ext_pyro(\d)_l(\d)", lambda m: f"Pyro {m[1]} L{m[2]} station"),
    (r"rs_ext_pyro(\d)_leo", lambda m: f"Pyro {m[1]} station"),
    (r"rs_ext_(\w+?)-(\w+?)_jp\d", lambda m: f"{_sys(m[1])}-{_sys(m[2])} jump point"),
    (r"^ObjectContainer_RestStop", "a rest stop"),
    (r"(?i)grimhex", "GrimHEX"), (r"(?i)levski", "Levski"), (r"(?i)orison", "Orison"), (r"(?i)area18", "Area18"),
    (r"(?i)lorville", "Lorville"), (r"(?i)new_?babbage", "New Babbage"),
    (r"(?i)^rayari_cluster", "a Rayari cluster"),
    (r"(?i)^ab_mine_(stanton|pyro)(\d)", lambda m: f"a mining base ({m[1].capitalize()} {m[2]})"),
    (r"(?i)^ab_collector_gas", "a gas collector"),
    (r"^OOC_[A-Za-z]+_\w+?_([A-Za-z]+)$", lambda m: m[1].capitalize() if m[1].islower() or m[1][1:].islower() else m[1]),
    (r"^LOC_RR_S(\d)_L(\d)", lambda m: f"S{m[1]} L{m[2]}"),
]


def pretty_dest(dest: str) -> str | None:
    """A quantum destination id from the log, readable (OOC_Stanton_2c_Yela -> Yela, rs_ext_cru-leo1 ->
    CRU-L1 station). Mining locations are named by MiningData.place_for first. None for party / nav markers."""
    for pat, name in DEST_RULES:
        m = re.search(pat, dest)
        if m:
            return name(m) if callable(name) else name
    d = re.sub(r"\{[^}]*\}|\.socpak$", "", dest)
    d = re.sub(r"^(LOC_|OOC_)", "", d)
    return re.sub(r"\s+", " ", d.replace("_", " ")).strip()[:40] or None
