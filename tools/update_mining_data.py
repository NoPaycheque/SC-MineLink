# Copyright 2026 PartialLaugh - https://github.com/NoPaycheque/SC-MineLink
# SPDX-License-Identifier: Apache-2.0   (see LICENSE and NOTICE)
"""Rebuild app/data/mining.json from the Star Citizen Wiki's game data (api.star-citizen.wiki). Run once per patch:

    .venv\\Scripts\\python.exe tools\\update_mining_data.py

For every location with resources it reads which deposits spawn there: ship / ROC / FPS / salvage groups and their
odds, each deposit's radar signature, cluster size, share, and its composition (ore % range, quality, instability,
resistance). The app ships this file, and also refreshes it from this repo on GitHub (mining.py), so players get a
new patch's data without a new release: run this, check the diff, commit, push.

It reads ~240 pages one at a time with a pause between them, so it's gentle on the wiki. Nothing is sent but the
plain page requests.
"""
from __future__ import annotations

import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

API = "https://api.star-citizen.wiki/api/v2/locations"
PAGE = "https://api.star-citizen.wiki/locations/{slug}"
OUT = Path(__file__).resolve().parent.parent / "app" / "data" / "mining.json"
UA = "SC-MineLink mining data builder (https://github.com/NoPaycheque/SC-MineLink)"
PAUSE = 0.6


def get(url: str, accept: str = "text/html") -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001 - retry anything network-ish
            if attempt == 3:
                raise
            print(f"  retry {url}: {e}", file=sys.stderr)
            time.sleep(3 * (attempt + 1))
    return ""


def text(s: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


def num(s: str) -> float | None:
    m = re.search(r"-?\d+(?:\.\d+)?", s or "")
    return float(m.group()) if m else None


def short(v: float | None):
    return None if v is None else int(v) if float(v).is_integer() else round(v, 3)


def parse_card(card: str) -> dict | None:
    name = re.search(r"<(?:a|h4)[ >][^>]*>?(.*?)</(?:a|h4)>", card, re.S)
    sig = re.search(r"Signature:\s*(\d+)", card)
    if not name or not sig:
        return None
    cls = re.search(r'title="((?:MineableRock|Mineable|Salvage|Harvestable)[^"]*)"', card)
    rarity = re.search(r"</(?:a|h4)>\s*<span[^>]*>([^<]+)</span>", card)
    clu = re.search(r"Cluster:\s*(\d+)\s*-\s*(\d+)\s*(?:\((\d+(?:\.\d+)?)%\))?", text(card))
    share = re.search(r'title="Relative probability within group"[^>]*>\s*([\d.]+)%', card)
    comp = []
    body = re.search(r"<tbody>(.*?)</tbody>", card, re.S)
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", body.group(1) if body else "", re.S):
        cells = [text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        if len(cells) < 4:
            continue
        rng = re.findall(r"[\d.]+", cells[1])
        q = re.findall(r"\d+", cells[2]) if len(cells) >= 8 else []
        inst, res = (cells[-2], cells[-1])
        comp.append({"ore": cells[0],
                     "pct": [short(float(rng[0])), short(float(rng[-1]))] if rng else None,
                     "q": [int(q[0]), int(q[1])] if len(q) >= 2 else None,
                     "inst": short(num(inst)), "res": short(num(res))})
    out = {"name": text(name.group(1)), "sig": int(sig.group(1))}
    if rarity:
        out["rarity"] = text(rarity.group(1))
    if cls:
        out["cls"] = cls.group(1)
    if clu:
        out["cluster"] = [int(clu.group(1)), int(clu.group(2))]
        if clu.group(3):
            out["cluster_p"] = short(float(clu.group(3)))
    if share:
        out["p"] = short(float(share.group(1)))
    if comp:
        out["comp"] = comp
    return out


def parse_page(page: str) -> list[dict]:
    sec = page.split('data-testid="starmap-location-resources-section"', 1)
    if len(sec) < 2:
        return []
    groups = []
    for g in sec[1].split('data-testid="starmap-location-resource-group"')[1:]:
        summ = re.search(r"<summary[^>]*>(.*?)</summary>", g, re.S)
        if not summ:
            continue
        # "30%", or a range like "0.03-25%" (salvage): keep the highest
        gp = re.search(r'title="Group spawn probability"[^>]*>\s*(?:[\d.]+\s*-\s*)?([\d.]+)%', summ.group(1))
        gname = text(re.sub(r"<span.*?</span>", "", summ.group(1), flags=re.S))
        deps = [d for d in (parse_card(c) for c in g.split('data-testid="starmap-location-resource-card"')[1:]) if d]
        if deps:
            groups.append({"group": gname, "p": short(float(gp.group(1))) if gp else None, "deposits": deps})
    return groups


def main() -> int:
    locs, page_no = [], 1
    while True:
        d = json.loads(get(f"{API}?filter%5Bhas_resources%5D=1&page%5Bsize%5D=200&page%5Bnumber%5D={page_no}",
                           "application/json"))
        locs += d["data"]
        if page_no >= d["meta"]["last_page"]:
            break
        page_no += 1
    version = next((r.get("version") for r in locs if r.get("version")), None)
    print(f"{len(locs)} locations, game data {version}")
    out = {}
    for i, r in enumerate(sorted(locs, key=lambda r: r["slug"])):
        typ = (r.get("type") or {}).get("classification")   # outposts too: that's where most hand mining is
        groups = parse_page(get(PAGE.format(slug=r["slug"])))
        time.sleep(PAUSE)
        if not groups:
            print(f"  {r['slug']}: no resources found on the page")
            continue
        parent = r.get("parent") if isinstance(r.get("parent"), dict) else {}
        system = r.get("system") if isinstance(r.get("system"), dict) else {}
        out[r["slug"]] = {"name": r["name"], "type": typ, "parent": parent.get("name"),
                          "system": (system.get("name") or "").replace(" System", "") or None, "groups": groups}
        print(f"  [{i + 1}/{len(locs)}] {r['slug']}: " + ", ".join(f"{g['group']} {len(g['deposits'])}" for g in groups))
    data = {"game_version": version, "built": time.strftime("%Y-%m-%d"), "source": "api.star-citizen.wiki",
            "locations": out}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB, {len(out)} locations)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
