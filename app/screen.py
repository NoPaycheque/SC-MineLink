"""Screen capture + Windows OCR, shared by the mining reader (mining.py) and the wallet reader (wallet.py).

* capture: `mss` grabs one monitor as raw BGRA (no Pillow needed)
* OCR:     Windows' built-in engine (Windows.Media.Ocr via the `winrt` packages)
Both are optional: if they are missing the readers report themselves as unavailable.
"""
from __future__ import annotations

import asyncio
import logging
import threading

import time

from .osinfo import IS_WINDOWS

log = logging.getLogger("scminelink.screen")

try:
    import mss
except ImportError:  # pragma: no cover
    mss = None

try:
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter
except ImportError:  # pragma: no cover
    OcrEngine = None

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

import ctypes
try:
    import ctypes.wintypes as wt
except (ImportError, ValueError):  # not Windows
    wt = None

GAME_EXE = "starcitizen.exe"   # also the process name under Wine / Proton on Linux


def _make_dpi_aware():
    """Window coordinates must be real pixels, not scaled ones (125%/150% Windows scaling)."""
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
    except (AttributeError, OSError):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            pass


_make_dpi_aware()


_pid_cache: tuple[float, set] = (0.0, set())


def game_pids() -> set[int]:
    """PIDs of StarCitizen.exe, cached for 0.5 s (the overlay asks several times a second). The cache is
    short on purpose: a quick alt-tab away-and-back used to be missed for up to 2 s (review finding R4)."""
    global _pid_cache
    if psutil is None:
        return set()
    if time.time() - _pid_cache[0] > 0.5:
        _pid_cache = (time.time(), {p.pid for p in psutil.process_iter(["name"])
                                    if (p.info.get("name") or "").lower() == GAME_EXE})
    return _pid_cache[1]


def game_is_foreground() -> bool:
    if not IS_WINDOWS:
        return False   # (Linux: screen reading isn't supported yet - see docs/linux.md)
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    if not hwnd:
        return False
    pid = wt.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value in game_pids()


def find_game_window() -> dict | None:
    """Screen rectangle of the visible Star Citizen window, on whatever monitor it is.
    Returns {'left','top','width','height'} or None (game not running / minimized)."""
    pids = game_pids()
    if not pids or not IS_WINDOWS:
        return None
    user32, best = ctypes.windll.user32, []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(hwnd, _):
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
            r = wt.RECT()
            # DWM bounds exclude the invisible resize border; fall back to the plain window rect.
            if ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
                user32.GetWindowRect(hwnd, ctypes.byref(r))
            w, h = r.right - r.left, r.bottom - r.top
            if w >= 320 and h >= 240:
                best.append({"left": r.left, "top": r.top, "width": w, "height": h})
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    # The largest game window wins. A bigger *non-game* window overlapping it would win too - an accepted
    # trade-off for a game companion; the readers only run while the game is the foreground window (R5).
    return max(best, key=lambda b: b["width"] * b["height"]) if best else None




def available() -> tuple[bool, str]:
    if not IS_WINDOWS:
        return False, "screen reading isn't available on Linux yet"
    if mss is None:
        return False, "screen capture library (mss) missing"
    if OcrEngine is None:
        return False, "Windows OCR (winrt) missing"
    return True, "ready"


def _downscale_half(raw: bytes, w: int, h: int) -> tuple[bytes, int, int]:
    """Halve a BGRA image (nearest neighbour) with pure slicing - fast enough for a 4K frame."""
    nw, nh = w // 2, h // 2
    out = bytearray(nw * nh * 4)
    stride = w * 4
    for y in range(nh):
        row = raw[(2 * y) * stride:(2 * y) * stride + nw * 8]
        o = y * nw * 4
        seg = memoryview(out)[o:o + nw * 4]
        seg[0::4] = row[0::8]
        seg[1::4] = row[1::8]
        seg[2::4] = row[2::8]
        seg[3::4] = row[3::8]
    return bytes(out), nw, nh


class OcrReader:
    def __init__(self):
        self.engine = OcrEngine.try_create_from_user_profile_languages() if OcrEngine else None
        self.max_dim = OcrEngine.max_image_dimension if OcrEngine else 0

    def read_bgra(self, raw: bytes, w: int, h: int) -> str:
        return "\n".join(t for t, *_ in self.lines_bgra(raw, w, h))

    def lines_bgra(self, raw: bytes, w: int, h: int) -> list[tuple[str, int, int, int, int]]:
        """OCR lines with their boxes in the given image's pixels: [(text, x, y, width, height)]."""
        if not self.engine:
            return []
        scale = 1
        while max(w, h) > self.max_dim:
            raw, w, h = _downscale_half(raw, w, h)
            scale *= 2
        writer = DataWriter()
        writer.write_bytes(raw)
        bmp = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, w, h)

        async def go():
            return await self.engine.recognize_async(bmp)

        out = []
        for line in asyncio.run(go()).lines:
            rects = [wd.bounding_rect for wd in line.words]
            if not rects:
                continue
            x0, y0 = min(r.x for r in rects), min(r.y for r in rects)
            x1, y1 = max(r.x + r.width for r in rects), max(r.y + r.height for r in rects)
            out.append((line.text, int(x0 * scale), int(y0 * scale), int((x1 - x0) * scale), int((y1 - y0) * scale)))
        return out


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


class ScreenReader(threading.Thread):
    """The scaffolding shared by the screen-reading threads (mining.MiningReader, wallet.WalletReader): the
    availability check and status, the OCR engine, the mss capture session (recreated after a failure),
    grabbing a region of the game window, and the same-reading-twice confirmation. Each reader keeps its
    own pacing and what it does with a reading."""

    def __init__(self, name: str, stop: threading.Event):
        super().__init__(name=name, daemon=True)
        self.stop_event = stop
        ok, why = available()
        self._ok = ok
        self.status = why if not ok else "idle"
        self.sct = None
        self._cand: dict = {}

    def make_ocr(self):
        """An OCR engine, or None with self.status set to why, when screen reading isn't available."""
        try:
            ocr = OcrReader()
        except Exception as e:  # pragma: no cover
            self.status = f"OCR unavailable: {e}"
            return None
        if not ocr.engine:
            self.status = "no OCR language installed in Windows"
            return None
        return ocr

    def screen(self):
        if self.sct is None:
            self.sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
        return self.sct

    def drop_screen(self):
        self.sct = None     # a grab failed: the next one starts a fresh mss session

    @staticmethod
    def grab(sct, win: dict, frac: tuple) -> tuple[bytes, int, int]:
        x, y, cw, ch = region_of(frac, win["width"], win["height"])
        img = sct.grab({"left": win["left"] + x, "top": win["top"] + y, "width": cw, "height": ch})
        return bytes(img.bgra), img.width, img.height

    def confirmed(self, kind: str, value) -> bool:
        """The same reading twice in a row (a misread rarely repeats exactly)."""
        prev = self._cand.get(kind)
        self._cand[kind] = value
        return prev == value
