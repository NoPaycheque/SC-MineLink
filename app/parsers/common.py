"""Shared helpers: timestamps, ship and rock names."""
from __future__ import annotations

import re
from datetime import datetime

TS_RE = re.compile(r"^<(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)>")
TS_PREFIX_RE = re.compile(r"^<\d{4}-\d{2}-\d{2}T[^>]+> ?")
ID_SUFFIX_RE = re.compile(r"_\d{9,}$")

MANUFACTURERS = {
    "AEGS": "Aegis", "ANVL": "Anvil", "ARGO": "Argo", "BANU": "Banu", "CNOU": "C.O.",
    "CRUS": "Crusader", "DRAK": "Drake", "ESPR": "Esperia", "GAMA": "Gatac",
    "GRIN": "Greycat", "KRIG": "Kruger", "KLWE": "Kruger", "MISC": "MISC", "MRAI": "Mirai",
    "ORIG": "Origin", "RSI": "RSI", "TMBL": "Tumbril", "VNCL": "Vanduul", "XIAN": "Aopoa",
    "XNAA": "Aopoa", "CRSD": "Crusader",
}


def parse_ts(line: str) -> str | None:
    m = TS_RE.match(line)
    return m.group(1) if m else None


def ts_epoch(ts: str | None) -> float:
    if not ts:
        return 0.0
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def local_day(ts: str | None) -> str | None:
    """'2026-12-11T04:24:49.199Z' -> local calendar day 'YYYY-MM-DD'."""
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d")
    except ValueError:
        return None


def strip_entity_id(name: str) -> str:
    return ID_SUFFIX_RE.sub("", name or "")


def pretty_ship(class_name: str | None) -> str:
    """'ANVL_Hornet_F7CM_Mk2' -> 'Anvil Hornet F7CM Mk2'."""
    if not class_name:
        return "Unknown"
    c = strip_entity_id(class_name)
    if c.startswith("@vehicle_Name"):
        c = c[len("@vehicle_Name"):]
    parts = c.split("_")
    if parts and parts[0].upper() in MANUFACTURERS:
        parts[0] = MANUFACTURERS[parts[0].upper()]
    return " ".join(p for p in parts if p)


def pretty_rock(class_name: str) -> str:
    """'MineableRock_GroundVehicle_Carinite_large' -> 'Carinite (ground vehicle, large)'."""
    c = strip_entity_id(class_name).replace("MineableRock_", "")
    parts = c.split("_")
    if len(parts) >= 2:
        kind, mineral, extra = parts[0], parts[1], parts[2:]
        kind_txt = {"FPS": "hand", "GroundVehicle": "ground vehicle", "Ship": "ship",
                    "Asteroid": "asteroid"}.get(kind, kind.lower())
        bits = [kind_txt] + [e.lower() for e in extra]
        return f"{mineral} ({', '.join(bits)})"
    return c
