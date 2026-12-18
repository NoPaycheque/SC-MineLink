# Copyright 2026 PartialLaugh - https://github.com/NoPaycheque/SC-MineLink
# SPDX-License-Identifier: Apache-2.0   (see LICENSE and NOTICE)
"""Wallet: your aUEC balance, and the costs Game.log never records, read off the screen.

Game.log has no balance and no claim / repair / restock / refuel / fine costs (docs/game-log.md). The screen does:
  * the mobiGlas bottom bar shows the balance on every mobiGlas page (Home, Landing, Wallet, ...);
  * the Fleet Manager (ASOP) terminal's "CLAIM VEHICLE INSURANCE" page shows the replacement fee, rounded ("4.8K");
  * mobiGlas -> Landing shows the Repair / Restock / Refuel prices.
WalletReader OCRs those with Windows OCR and WalletLedger keeps what it saw in wallet.json. economy.wallet_costs()
then works out the money the log can't explain - balance change minus (logged sales + money received - logged
purchases) between two readings - and labels it by what was on screen in between (a claim, landing services, or
"other"). Exact amounts always come from the balance; the on-screen prices only decide the label.

Cost: one small OCR of the bottom strip (~10-60 ms) every 1.5 s, only while Star Citizen is the foreground window.
The bigger read of the middle of the screen (~100-150 ms) runs only while the mobiGlas is open (every 3rd tick), or
for 2 minutes after the log says a Fleet Manager terminal opened (<OnRequestFetchVehicles> Fetching player vehicle
list). The game's fonts are stylised, so numbers are re-read from a tight crop with a few contrast settings, and a
balance only counts once two separate reads agree.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path

from .config import JsonFile
from .parsers.common import ts_epoch
from .screen import OcrReader, available, find_game_window, game_is_foreground, mss

log = logging.getLogger("scminelink.wallet")

# Screen regions, as fractions of the game window (left, top, right, bottom).
BAR = (0.05, 0.80, 0.95, 0.99)       # the mobiGlas bottom bar: balance, handle, app buttons
CENTER = (0.03, 0.03, 0.97, 0.92)    # Fleet Manager terminal / mobiGlas app page

NAV = {"HOME", "HEALTH", "COMMS", "CONTRACTS", "MAPS", "JOURNAL", "ASSETS", "REP", "WALLET", "LANDING", "VEHICLES"}

Line = tuple  # (text, x, y, width, height) - from OcrReader.lines_bgra


def now_iso() -> str:
    t = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z"


# ------------------------------------------------------------------ image helpers (BGRA bytes, no Pillow)
def region_of(frac: tuple, w: int, h: int) -> tuple[int, int, int, int]:
    x0, y0, x1, y1 = frac
    return int(w * x0), int(h * y0), int(w * (x1 - x0)), int(h * (y1 - y0))


def crop(raw: bytes, w: int, h: int, x: float, y: float, cw: float, ch: float) -> tuple[bytes, int, int]:
    x, y = max(0, min(w - 1, int(x))), max(0, min(h - 1, int(y)))
    cw, ch = max(1, min(w - x, int(cw))), max(1, min(h - y, int(ch)))
    stride, row = w * 4, cw * 4
    out = bytearray(row * ch)
    for r in range(ch):
        s = (y + r) * stride + x * 4
        out[r * row:(r + 1) * row] = raw[s:s + row]
    return bytes(out), cw, ch


def prep(raw: bytes, w: int, h: int, light_text: bool, thr: int = 0, scale: int = 1, pad: int = 40):
    """Grayscale -> stretch contrast (2% cut) -> dark text on white -> optional threshold -> scale -> white border.
    The game's thin, glowing fonts are often missed by the OCR as they are; one of these versions usually reads."""
    gray = bytes((r * 77 + g * 150 + b * 29) >> 8 for b, g, r in zip(raw[0::4], raw[1::4], raw[2::4]))
    n = len(gray)
    hist = [gray.count(v) for v in range(256)]
    cut, acc, lo = n * 0.02, 0, 0
    for v in range(256):
        acc += hist[v]
        if acc > cut:
            lo = v
            break
    acc, hi = 0, 255
    for v in range(255, -1, -1):
        acc += hist[v]
        if acc > cut:
            hi = v
            break
    span = max(1, hi - lo)
    lut = bytearray(256)
    for v in range(256):
        x = max(0, min(255, (v - lo) * 255 // span))
        if light_text:
            x = 255 - x
        if thr:
            x = 0 if x < thr else 255
        lut[v] = x
    gray = gray.translate(bytes(lut))
    if scale > 1:
        rows = []
        for r in range(h):
            src = gray[r * w:(r + 1) * w]
            big = bytearray(w * scale)
            for k in range(scale):
                big[k::scale] = src
            rows.extend([bytes(big)] * scale)
        gray, w, h = b"".join(rows), w * scale, h * scale
    if pad:
        white = b"\xff" * pad
        body = b"".join(white + gray[r * w:(r + 1) * w] + white for r in range(h))
        w += 2 * pad
        edge = b"\xff" * (w * pad)
        gray, h = edge + body + edge, h + 2 * pad
    out = bytearray(len(gray) * 4)
    out[0::4] = gray
    out[1::4] = gray
    out[2::4] = gray
    out[3::4] = b"\xff" * len(gray)
    return bytes(out), w, h


def read_variants(ocr, raw: bytes, w: int, h: int, light_text: bool, parse, variants):
    """OCR the crop as-is, then the prep() variants, until parse(text) gives something."""
    v = parse(ocr.read_bgra(raw, w, h))
    if v is not None:
        return v
    for thr, scale in variants:
        img, pw, ph = prep(raw, w, h, light_text, thr, scale)
        v = parse(ocr.read_bgra(img, pw, ph))
        if v is not None:
            return v
    return None


# ------------------------------------------------------------------ text parsers
GROUPED = re.compile(r"(?<![\d.,])(\d{1,3}(?:[,.]\d{3})+)(?![\d]|[.,]\d)")
# Some OCR reads group with spaces instead: "1 234,567" (an ordinary space or a non-breaking one). Only a
# full 3-digit group counts, and a trailing decimal part is kept so it isn't dropped (review finding N3).
SPACED = re.compile(r"(?<![\d.,])(\d{1,3}(?:[ \u00A0]\d{3})+(?:[.,]\d+)?)(?![\d.,])")
LONE = re.compile(r"^\W{0,3}\s*\w?\s*(\d{1,3})\s*$")


def parse_balance(text: str) -> int | None:
    """'Ä 1,234,567' -> 1234567 (the OCR reads the aUEC sign as Ä, ¤, n, a, ...). Commas may be read as dots,
    or groups may be separated by spaces. A balance under 1,000 has no separator; it's only accepted when
    the line holds nothing else."""
    # SPACED first: on "1 234,567" the GROUPED pattern would match only the "234,567" tail and lose the 1
    for line in (text or "").splitlines():
        m = SPACED.search(line)
        if m:
            return int(re.sub(r"[ \u00A0,.]", "", m.group(1)))
    for line in (text or "").splitlines():
        m = GROUPED.search(line)
        if m:
            return int(re.sub(r"[,.]", "", m.group(1)))
    for line in (text or "").splitlines():
        m = LONE.match(line.strip())
        if m:
            return int(m.group(1))
    return None


def parse_fee(text: str) -> int | None:
    """'REPLACEMENT FEE: ¤ 4.8K' -> 4800. The OCR often reads 8 as B and K as H ('4.BH')."""
    s = (text or "").upper()
    if "FEE" in s:
        s = s.split("FEE", 1)[1]
    s = re.sub(r"(?<=[\d.\-])B", "8", s)
    s = re.sub(r"(?<=\d)-(?=\d)", ".", s)
    m = re.search(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+(?:[.,]\d+)?)\s*([KHM])?(?![A-Z])", s)
    if not m:
        return None
    num, unit = m.group(1), m.group(2)
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+", num):
        value = float(num.replace(",", ""))
    else:
        value = float(num.replace(",", "."))
    return int(round(value * {"K": 1000, "H": 1000, "M": 1_000_000}.get(unit, 1)))


def parse_price(text: str) -> int | None:
    """'AUTO 400' -> 400, 'AUTO O' -> 0 (the OCR reads the 0 as O)."""
    m = re.search(r"AUTO\W*(?:[¤Ä]\s*)?([\dOo][\d,.Oo]*)", text or "", re.I)
    if not m:
        return None
    digits = re.sub(r"[,.]", "", m.group(1).replace("O", "0").replace("o", "0"))
    return int(digits) if digits.isdigit() else None


def _up(t: str) -> str:
    return re.sub(r"\s+", " ", t.strip().upper())


def find_bar(lines: list[Line]) -> dict | None:
    """The mobiGlas bottom bar: at least four of its app buttons. Returns the balance line's text (if the OCR
    read it there) and the box of the handle under the balance (to re-read the balance from a tight crop)."""
    labels = [ln for ln in lines if _up(ln[0]) in NAV]
    if len({_up(ln[0]) for ln in labels}) < 4:
        return None
    first = min(ln[1] for ln in labels)
    left = [ln for ln in lines if ln[1] + ln[3] <= first + 5 and _up(ln[0]) not in NAV]
    bal = next((ln for ln in left if GROUPED.search(ln[0]) or SPACED.search(ln[0])), None)
    names = [ln for ln in left if ln is not bal and sum(c.isalpha() for c in ln[0]) >= 3]
    handle = max(names, key=lambda ln: sum(c.isalpha() for c in ln[0])) if names else None
    return {"balance_text": bal[0] if bal else None, "handle": handle}


HANDLE_RE = re.compile(r"^[A-Za-z0-9_-]{3,60}$")   # what a Star Citizen handle may look like


def read_bar(ocr, raw: bytes, w: int, h: int, seen: dict | None = None) -> tuple[bool, int | None]:
    """(mobiGlas open?, balance) from an image of the BAR region. `seen["handle"]` gets the handle under the
    balance when it reads like one (used when Game.log isn't read)."""
    bar = find_bar(ocr.lines_bgra(raw, w, h))
    if not bar:
        return False, None
    if seen is not None and bar["handle"] and HANDLE_RE.match(bar["handle"][0].strip()):
        seen["handle"] = bar["handle"][0].strip()
    if bar["balance_text"]:
        v = parse_balance(bar["balance_text"])
        if v is not None:
            return True, v
    hd = bar["handle"]
    if not hd:
        return True, None
    _, hx, hy, hw, hh = hd
    # The balance sits right above the handle, about as wide, about twice as tall.
    img, cw, ch = crop(raw, w, h, hx - 0.25 * hw, hy - 3.2 * hh, 1.6 * hw, 3.0 * hh)
    return True, read_variants(ocr, img, cw, ch, True, parse_balance, [(180, 1), (140, 1), (0, 2), (180, 2)])


def _name(text: str) -> str | None:
    """First line that looks like a ship name ('Crusader Intrepid')."""
    for line in (text or "").splitlines():
        line = line.strip()
        if sum(c.isalpha() for c in line) >= 4 and not re.fullmatch(r"[UV]EHICLE|LOCATION", line.upper()):
            return line
    return None


def _vehicle(ocr, raw: bytes, w: int, h: int, lines: list[Line]) -> str | None:
    """The ship named in the row under the VEHICLE column header. The OCR doesn't return lines in reading order,
    and often skips that row (white on a dark bar) in a big read - then a band under the header is re-read."""
    head = next((ln for ln in lines if re.fullmatch(r"[UV]EHICLE", _up(ln[0]))), None)
    if not head:
        return None
    _, hx, hy, hw, hh = head
    under = [ln for ln in lines if ln is not head and hy + 0.5 * hh < ln[2] < hy + 12 * hh
             and ln[1] < hx + hw + 4 * hh and ln[1] + ln[3] > hx - 4 * hh]
    if under:
        return min(under, key=lambda ln: ln[2])[0].strip()
    img, cw, ch = crop(raw, w, h, hx - 1.5 * hw, hy + 2 * hh, 6 * hw, 10 * hh)
    return read_variants(ocr, img, cw, ch, True, _name, [(0, 1), (140, 1), (0, 2)])


LANDING_ROWS = [("repair", r"REPAIR"), ("restock", r"RESTOCK"), ("refuel_quantum", r"REFUEL QUANTUM"),
                ("refuel_hydrogen", r"REFUEL HYDROGEN")]


def read_center(ocr, raw: bytes, w: int, h: int) -> list[dict]:
    """What's on a Fleet Manager terminal or a mobiGlas Landing page, from an image of the CENTER region."""
    lines = ocr.lines_bgra(raw, w, h)
    text = _up("\n".join(ln[0] for ln in lines))
    out = []
    if re.search(r"CLAIM [UV]EHICLE INSURANCE", text):
        fee = None
        lab = next((ln for ln in lines if "REPLACEMENT FEE" in _up(ln[0])), None)
        if lab:
            fee = parse_fee(lab[0])
            if fee is None:
                _, lx, ly, lw, lh = lab
                img, cw, ch = crop(raw, w, h, lx, ly - 0.5 * lh, 1.6 * lw, 2.0 * lh)
                fee = read_variants(ocr, img, cw, ch, False, parse_fee, [(140, 1), (140, 2), (180, 2), (100, 1)])
        out.append({"kind": "claim_screen", "vehicle": _vehicle(ocr, raw, w, h, lines), "fee": fee,
                    "free_option": "DEFAULT LOADOUT" in text})
    if re.search(r"[UV]EHICLE DELI[UV]ERY REQUEST", text):
        out.append({"kind": "claim_done", "vehicle": _vehicle(ocr, raw, w, h, lines)})
    if "EXPEDITE" in text:
        out.append({"kind": "expedite"})
    if "CHOOSE A SERVICE" in text or all(k in text for k in ("REPAIR", "RESTOCK", "REFUEL")):
        rows = {key: ln for key, rx in LANDING_ROWS for ln in lines if re.fullmatch(rx, _up(ln[0]))}
        prices = {}
        for ln in lines:
            p = parse_price(ln[0]) if _up(ln[0]).startswith("AUTO") else None
            if p is None or not rows:
                continue
            cy = ln[2] + ln[4] / 2
            key, row = min(rows.items(), key=lambda kv: abs(kv[1][2] + kv[1][4] / 2 - cy))
            if abs(row[2] + row[4] / 2 - cy) < 3 * max(row[4], ln[4]):
                prices[key] = p
        m = re.search(r"WELCOME TO (.+?)\.", text)
        out.append({"kind": "landing", "location": m.group(1).title() if m else None, "prices": prices})
    return out


# ------------------------------------------------------------------ storage
class WalletLedger:
    """wallet.json: balance readings [{ts, value}] and what was seen on screen [{ts, last, kind, ...}]."""

    MAX = 20000
    SAME_BALANCE_GAP = 900.0   # s - an unchanged balance is stored again after this long (marks "still the same")
    MERGE = 120.0              # s - the same screen seen again within this counts as the same sighting

    def __init__(self, path: Path):
        self.file = JsonFile(path)
        self.lock = threading.Lock()
        d = self.file.data
        d.setdefault("readings", [])
        d.setdefault("sightings", [])

    @property
    def readings(self) -> list[dict]:
        return self.file.data["readings"]

    @property
    def sightings(self) -> list[dict]:
        return self.file.data["sightings"]

    def add_balance(self, value: int, ts: str | None = None, opened: str | None = None, first: bool = False) -> bool:
        """opened = when this mobiGlas session began; first = the first reading of that session (so any change
        it shows happened while the mobiGlas was closed - economy.wallet_costs uses that)."""
        ts = ts or now_iso()
        with self.lock:
            last = self.readings[-1] if self.readings else None
            if last and last["value"] == value and ts_epoch(ts) - ts_epoch(last["ts"]) < self.SAME_BALANCE_GAP:
                return False
            rec = {"ts": ts, "value": int(value)}
            if opened:
                rec.update(opened=opened, first=bool(first))
            self.readings.append(rec)
            del self.readings[:-self.MAX]
        self.file.save()
        return True

    def add_sighting(self, info: dict, ts: str | None = None) -> bool:
        ts = ts or now_iso()
        with self.lock:
            for s in reversed(self.sightings[-20:]):
                if (s["kind"] == info["kind"] and s.get("vehicle") == info.get("vehicle")
                        and ts_epoch(ts) - ts_epoch(s.get("last") or s["ts"]) < self.MERGE):
                    s["last"] = ts
                    new = {k: v for k, v in info.items() if v not in (None, {}, "") and s.get(k) != v}
                    if not new:
                        return False      # only "last" moved: kept in memory, saved with the next real change
                    s.update(new)
                    break
            else:
                self.sightings.append({"ts": ts, "last": ts, **{k: v for k, v in info.items() if v is not None}})
                del self.sightings[:-self.MAX]
        self.file.save()
        return True

    def between(self, lo: float, hi: float) -> dict:
        with self.lock:
            return {"readings": [r for r in self.readings if lo <= ts_epoch(r["ts"]) < hi],
                    "sightings": [dict(s) for s in self.sightings if lo <= ts_epoch(s["ts"]) < hi]}

    def latest(self) -> dict | None:
        with self.lock:
            return dict(self.readings[-1]) if self.readings else None


# ------------------------------------------------------------------ reader thread
class WalletReader(threading.Thread):
    INTERVAL = 1.5        # s between reads of the bottom bar (only while the game is in front)
    ASOP_WINDOW = 120.0   # s to keep reading the middle of the screen after a Fleet Manager terminal opened
    CONFIRM = 15.0        # s - two equal balance reads within this make a reading

    def __init__(self, stop: threading.Event, enabled, ledger: WalletLedger, on_change, on_handle=None):
        super().__init__(name="WalletReader", daemon=True)
        self.on_handle = on_handle   # called with your handle once the same one was read twice in a row
        self.stop_event = stop
        self.enabled = enabled
        self.ledger = ledger
        self.on_change = on_change
        self.asop_until = 0.0
        self.reads = 0
        ok, why = available()
        self._ok = ok
        self.status = why if not ok else "idle"

    def asop_opened(self):
        """A Fleet Manager terminal just loaded your ships (live log line, not a replay)."""
        self.asop_until = time.time() + self.ASOP_WINDOW

    def run(self):
        if not self._ok:
            return
        try:
            ocr = OcrReader()
        except Exception as e:  # pragma: no cover
            self.status = f"OCR unavailable: {e}"
            return
        if not ocr.engine:
            self.status = "no OCR language installed in Windows"
            return
        sct, tick, cand, last_handle = None, 0, None, None
        opened, confirmed = None, False      # this mobiGlas session: when it opened, balance confirmed yet?
        while not self.stop_event.wait(self.INTERVAL):
            if not self.enabled() or not game_is_foreground():
                self.status, cand, opened = "idle", None, None
                continue
            win = find_game_window()
            if not win:
                continue
            try:
                if sct is None:
                    sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
                tick += 1
                seen = {}
                is_open, bal = read_bar(ocr, *self._grab(sct, win, BAR), seen=seen)
                self.reads += 1
                hd = seen.get("handle")
                if hd and hd == last_handle and self.on_handle:
                    self.on_handle(hd)
                last_handle = hd
                if not is_open:
                    opened, cand = None, None
                elif opened is None:
                    opened, confirmed = now_iso(), False
                if is_open and bal is not None:
                    now = time.time()
                    if cand and cand[0] == bal and now - cand[1] < self.CONFIRM:
                        if self.ledger.add_balance(bal, opened=opened, first=not confirmed):
                            log.info("balance read: %s", bal)
                            self.on_change()
                        confirmed = True
                    cand = (bal, now)
                asop = time.time() < self.asop_until
                self.status = "reading the Fleet Manager" if asop else "mobiGlas open" if is_open else "watching"
                if asop or (is_open and tick % 3 == 0):
                    changed = False
                    for s in read_center(ocr, *self._grab(sct, win, CENTER)):
                        if s["kind"] == "landing" and not is_open:
                            continue
                        changed |= self.ledger.add_sighting(s)
                    if changed:
                        self.on_change()
            except Exception:
                log.exception("wallet read failed")
                sct = None

    @staticmethod
    def _grab(sct, win: dict, frac: tuple) -> tuple[bytes, int, int]:
        x, y, cw, ch = region_of(frac, win["width"], win["height"])
        img = sct.grab({"left": win["left"] + x, "top": win["top"] + y, "width": cw, "height": ch})
        return bytes(img.bgra), img.width, img.height
