"""Find Star Citizen installs and their Game.log files."""
from __future__ import annotations

import json
import os
import string
from pathlib import Path

KNOWN_VERSIONS = ["LIVE", "PTU", "EPTU", "TECHPREVIEW", "HOTFIX"]
RSI_FOLDER = "Roberts Space Industries"


def _drives() -> list[str]:
    if hasattr(os, "listdrives"):  # Python 3.12+ on Windows
        try:
            return list(os.listdrives())
        except OSError:
            pass
    return [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]


def _build_info(version_dir: Path) -> dict:
    try:
        data = json.loads((version_dir / "build_manifest.id").read_text(encoding="utf-8"))
        d = data.get("Data", {})
        return {"branch": d.get("Branch"), "build": d.get("RequestedP4ChangeNum"),
                "version": d.get("Version"), "build_date": d.get("BuildDateStamp")}
    except (OSError, ValueError, AttributeError):
        return {}


def _install_entry(version: str, vdir: Path) -> dict:
    log = vdir / "Game.log"
    exists = log.exists()
    backups = vdir / "LogBackups"
    return {
        "version": version,
        "path": str(vdir),
        "log": str(log),
        "log_exists": exists,
        "log_mtime": log.stat().st_mtime if exists else None,
        "backups": str(backups) if backups.is_dir() else None,
        "build": _build_info(vdir),
    }


def _linux_roots() -> list[Path]:
    """StarCitizen folders inside Wine prefixes: the LUG Helper's and Lutris's default (~/Games/star-citizen),
    any other prefix under ~/Games, $WINEPREFIX, ~/.wine and Steam/Proton prefixes. Anything else: add it under
    Settings -> custom paths (the prefix, its drive_c, or the StarCitizen folder itself)."""
    home = Path.home()
    prefixes = [Path(os.environ["WINEPREFIX"])] if os.environ.get("WINEPREFIX") else []
    prefixes += [home / "Games" / "star-citizen", home / ".wine"]
    for pattern in ("Games/*", ".local/share/lutris/prefixes/*", ".steam/steam/steamapps/compatdata/*/pfx",
                    ".local/share/Steam/steamapps/compatdata/*/pfx"):
        try:
            prefixes += sorted(home.glob(pattern))
        except OSError:
            continue
    roots, seen = [], set()
    for pre in prefixes:
        sc = pre / "drive_c" / "Program Files" / RSI_FOLDER / "StarCitizen"
        try:
            if sc.is_dir() and sc not in seen:
                seen.add(sc)
                roots.append(sc)
        except OSError:
            continue
    return roots


def find_installs(custom_paths: list[str] | None = None) -> list[dict]:
    roots: list[Path] = [] if os.name == "nt" else _linux_roots()
    for drive in (_drives() if os.name == "nt" else []):
        for base in (Path(drive) / RSI_FOLDER,
                     Path(drive) / "Program Files" / RSI_FOLDER,
                     Path(drive) / "Program Files (x86)" / RSI_FOLDER):
            try:
                if (base / "StarCitizen").is_dir():
                    roots.append(base / "StarCitizen")
            except OSError:
                continue

    found: dict[str, dict] = {}
    for root in roots:
        for v in KNOWN_VERSIONS:
            vdir = root / v
            if vdir.is_dir() and v not in found:
                found[v] = _install_entry(v, vdir)

    for i, cp in enumerate(custom_paths or []):
        p = Path(cp)
        if p.name.upper() in KNOWN_VERSIONS and p.is_dir():
            key = p.name.upper() if p.name.upper() not in found else f"CUSTOM{i + 1}"
            found[key] = _install_entry(key, p)
        elif p.is_dir():
            for v in KNOWN_VERSIONS:
                for cand in (p / v, p / "StarCitizen" / v,     # ...the StarCitizen folder or the RSI folder
                             p / "Program Files" / RSI_FOLDER / "StarCitizen" / v,                # a Wine drive_c
                             p / "drive_c" / "Program Files" / RSI_FOLDER / "StarCitizen" / v):   # a Wine prefix
                    if not cand.is_dir():
                        continue
                    if v not in found:
                        found[v] = _install_entry(v, cand)
                    elif os.path.normcase(str(found[v]["path"])) != os.path.normcase(str(cand)):
                        # the same version found elsewhere already (e.g. auto-detected): list this one too,
                        # instead of silently ignoring the folder the user added
                        key = f"{v}-CUSTOM{i + 1}"
                        found.setdefault(key, _install_entry(key, cand))
                    break
            if (p / "Game.log").exists() or (p / "Bin64").is_dir():
                found[f"CUSTOM{i + 1}"] = _install_entry(f"CUSTOM{i + 1}", p)

    order = {v: i for i, v in enumerate(KNOWN_VERSIONS)}
    return sorted(found.values(), key=lambda e: order.get(e["version"], 99))


def pick_install(installs: list[dict], preferred: str) -> dict | None:
    for e in installs:
        if e["version"] == preferred:
            return e
    with_log = [e for e in installs if e["log_exists"]]
    if with_log:
        return max(with_log, key=lambda e: e["log_mtime"] or 0)
    return installs[0] if installs else None
