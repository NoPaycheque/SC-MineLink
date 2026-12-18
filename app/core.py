"""Companion: wires the tailer, parser, state, mining and wallet readers, group link, updater and dashboard server."""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from collections import deque

from . import APP_NAME, __version__, browsers
from .config import Settings, data_dir
from .game_paths import find_installs, pick_install
from .mining import MiningData, MiningLedger, MiningReader, clean_record
from .parsers import LineParser
from .parsers.common import ts_epoch
from .places import pretty_dest
from .party import (AVAILABLE as PARTY_AVAILABLE, PENDING_CAP, GroupNet, ShareQueue, make_invite, new_code,
                    normalize_code, parse_invite, valid_code)
from .procmon import ProcessMonitor
from .server import Broadcaster, DashboardServer, static_fingerprint
from .state import MineState
from .tailer import LogTailer
from .update import Updater, restart_into
from .wallet import HANDLE_RE, WalletLedger, WalletReader

MINING_RESEND_S = 1800      # re-send our own mining records every 30 min (and when a member comes online)
log = logging.getLogger("scminelink")


class Companion:
    """The whole app minus the Tk window: builds every component, owns the threads, and backs the HTTP API.

    Flow: LogTailer -> _on_lines -> LineParser.feed -> MineState.apply -> (dirty) -> _push_loop -> Broadcaster
    -> dashboard tabs. MiningReader and WalletReader read the screen on their own threads and mark the state dirty.
    The ControlWindow (main thread) reads health() every second and picks up quit_requested."""

    def __init__(self, log_override: str | None = None):
        self.log_override = log_override
        self.started = time.time()
        self.stop_event = threading.Event()
        self.settings = Settings()
        self.root = data_dir()
        self.state = MineState(self.settings)
        self.wallet_ledger = WalletLedger(self.root / "wallet.json")
        self.wallet = WalletReader(self.stop_event, lambda: bool(self.settings.get("wallet_ocr")),
                                   self.wallet_ledger, self._mark_dirty, on_handle=self._handle_seen)
        self.state.wallet = self.wallet
        self.state.wallet_view = self.wallet_info
        self.mining_data = MiningData(self.root / "mining_data.json")
        self.mining_ledger = MiningLedger(self.root / "mining.json")
        self.mining = MiningReader(self.stop_event, lambda: bool(self.settings.get("mining_ocr")), self.mining_data,
                                   self.mining_ledger, self.mining_place, self._mark_dirty,
                                   player=lambda: self.state.me.get("name"), share=self.state.share_mining,
                                   ship=self._current_ship_class)
        self.state.mining_view = self.mining_info
        self.state.mining_remote = self.mining_remote
        self.state.place_now = self._place_now
        self.party: GroupNet | None = None
        self._party_url = None
        self._party_retry = False
        self.state.party_status = self._party_status
        self._party_thread = threading.Thread(target=self._party_loop, name="PartyLoop", daemon=True)
        self.updater = Updater(self.root, self.stop_event, self._mark_dirty, auto_install=self._required_update)
        self._update_waiting = False   # a required update waits for Star Citizen to close (see _required_update)
        self.quit_requested = False    # set after an update is installed (or auto-close); the control window closes
        self._game_seen = time.time()  # the game was last running (or the app started): see auto_close_in()
        self.state.update_info = self.updater.info
        self.parser = LineParser()
        self.broadcaster = Broadcaster()
        self.raw: deque = deque(maxlen=500)
        self.events_read = 0
        self._build_id = static_fingerprint()   # open dashboard tabs reload when the page itself changed
        self.replaying = True
        self.tailer: LogTailer | None = None
        self.log_status = "starting"
        self.install = None
        self.installs = []
        self._lock = threading.RLock()
        self._gen = 0
        self.server = DashboardServer(self, int(self.settings.get("port")))
        self.procmon = ProcessMonitor(self._game_status, lambda sample: None, self.stop_event)
        self._followed_pid = None
        self._pusher = threading.Thread(target=self._push_loop, name="StatePusher", daemon=True)

    # -------------------------------------------------------------- lifecycle
    def start(self):
        """Start every background thread. The log is replayed from the start, then followed live."""
        self.server.start()
        self.procmon.start()
        self.wallet.start()
        self.mining.start()
        self._party_thread.start()
        self._pusher.start()
        self._start_tailer()
        log.info("dashboard at %s", self.server.url)

    def stop(self):
        """Stop everything (idempotent). Called when the control window closes; nothing may keep running."""
        if self.stop_event.is_set():
            return
        self.stop_event.set()
        if self.party:
            self.party.halt()
        if self.tailer:
            self.tailer.halt()
        self.broadcaster.close_all()
        try:
            self.server.stop()
        except Exception:
            log.exception("server stop")

    def _start_tailer(self):
        """(Re)start following the selected install's Game.log: resets parser + state and replays the file."""
        with self._lock:
            self.installs = find_installs(self.settings.get("custom_paths"))
            self.install = pick_install(self.installs, self.settings.get("version"))
            if self.log_override:  # dev/testing: follow an arbitrary file
                self.install = {"version": "FILE", "path": os.path.dirname(self.log_override),
                                "log": self.log_override, "log_exists": os.path.exists(self.log_override),
                                "log_mtime": None, "backups": None, "build": {}}
                self.installs = [self.install] + self.installs
            if self.tailer:
                self.tailer.halt()
                self.tailer = None
            if not self.log_override and not self.settings.get("read_game_log"):
                # Screen only: Game.log is never opened. Who you are comes from the handle setting (or the
                # mobiGlas); where you mine from the place picked on the Mining tab.
                self._gen += 1
                self.parser.reset()
                self.state.reset()
                self.raw.clear()
                self.events_read = 0
                self.replaying = False
                self._apply_handle()
                self.log_status = "off - screen reading only (setting)"
                return
            if not self.install:
                self.log_status = "Star Citizen install not found"
                self.replaying = False
                return
            self.parser.reset()
            self.state.reset()
            self.raw.clear()
            self.events_read = 0
            self.replaying = True
            self._gen += 1
            gen = self._gen
            # Callbacks from a superseded tailer (after a version switch) are ignored.
            self.tailer = LogTailer(
                self.install["log"],
                lambda lines, replay: gen == self._gen and self._on_lines(lines, replay),
                lambda kind, info: gen == self._gen and self._on_tail_event(kind, info),
                self.stop_event)
            self.tailer.start()

    def _log_off(self) -> bool:
        return not self.log_override and not self.settings.get("read_game_log")

    def _apply_handle(self):
        """Screen-only mode: you are the handle from the settings (the log normally says who you are)."""
        if self._log_off():
            h = (self.settings.get("handle") or "").strip() or None
            if self.state.me.get("name") != h:
                self.state.me = {"name": h, "geid": None}
                self.state.dirty = True

    def _handle_seen(self, handle: str):
        """WalletReader read your handle off the mobiGlas: use it if the log isn't read and none was typed in."""
        if self._log_off() and not (self.settings.get("handle") or "").strip():
            log.info("handle read off the mobiGlas")
            self.settings.update({"handle": handle})
            self._apply_handle()

    def _mark_dirty(self):
        self.state.dirty = True

    # ------------------------------------------------------------ group
    def _group_code(self) -> str:
        return normalize_code(self.settings.get("group_code") or "")

    def _nostr_relays(self) -> tuple:
        return tuple(self.settings.get("nostr_relays") or ())

    def group_action(self, action: str, code: str = "", relay: str = "") -> dict:
        """POST /api/group and the control window.
        create - a new group on the public Nostr relays (a new code)
        join   - group code + relay address (empty = public relays; only groups on their own relay server have one).
                 The code field also accepts a pasted invite message (from SC MineLink or SC DataLink).
        leave  - stop sharing
        retry  - reconnect after the link gave up (relay unreachable / group closed)"""
        if action == "retry":
            self._party_retry = True
            return {"ok": True}
        if action == "create":
            code, relay = new_code(), ""
        elif action == "join":
            code, relay = parse_invite(code, relay)
            if "YOUR-PUBLIC-ADDRESS" in relay.upper():
                return {"ok": False, "error": "The relay address still says YOUR-PUBLIC-ADDRESS - ask the relay's host to "
                                              "run 'datalink_relay.py set-url <their address>' and send it again."}
            if not valid_code(code):
                return {"ok": False, "error": "That isn't a group code - it looks like DL-XXXX-XXXX-XXXX-XXXX-XXXX."}
        elif action == "leave":
            code, relay = "", ""
        else:
            return {"ok": False, "error": "unknown action"}
        self.settings.update({"group_code": code, "relay_url": relay, "party_share": True})
        self.state.dirty = True
        return {"ok": True, "code": code, "relay": relay, "invite": make_invite(code, relay) if code else ""}

    def group_invite(self) -> str:
        code = self._group_code()
        return make_invite(code, (self.settings.get("relay_url") or "").strip()) if code else ""

    def _party_loop(self):
        """The group link. Traffic is kept minimal (public relays are shared): one connection per relay, mining
        records bundled into at most one message every ~5 s, and our own records of the last 12 h re-sent every
        30 min / when someone comes online so everyone's tally converges (receivers drop duplicates by id)."""
        queue = ShareQueue()
        mining_sent = 0.0

        def on_message(sender, item):
            self.state.apply_remote(sender, item)

        while not self.stop_event.wait(1.0):
            try:
                outbox = self.state.take_outbox()  # always drained, so it never piles up
                code, me = self._group_code(), self.state.me.get("name")
                own_relay = (self.settings.get("relay_url") or "").strip()
                want = (own_relay, self._nostr_relays(), code, me) \
                    if (PARTY_AVAILABLE and valid_code(code) and me and self.settings.get("party_share")) else None
                if self._party_retry:          # Retry after the link gave up: build it again
                    self._party_retry = False
                    self._party_url = None
                if want != self._party_url:   # first start, settings or login changed
                    if self.party:
                        self.party.halt()
                    self.party = None
                    if want:
                        self.party = GroupNet(code, me, self.root, self.stop_event, on_message,
                                              self.state.party_event, __version__, relay_url=own_relay,
                                              nostr_relays=list(want[1]) or None, on_change=self._mark_dirty)
                        self.party.start()
                    self._party_url = want
                if not self.party:
                    continue
                for msg in outbox:
                    queue.add(msg)
                if self.party.state != "connected":
                    queue.pending = queue.pending[-PENDING_CAP:]    # records wait for the link, up to 300
                    continue
                if self.state.mining_resend or time.time() - mining_sent > MINING_RESEND_S:
                    self.state.mining_resend = False
                    mining_sent = time.time()
                    me_name = self.state.me.get("name") or "you"
                    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 12 * 3600))
                    for r in self.mining_ledger.own_group(me_name, since):
                        queue.add({"k": "mine", **{k: v for k, v in r.items() if k != "player"}})
                items = queue.due()
                for i in range(0, len(items), 40):        # keep each message well under relay size limits
                    if not self.party.broadcast({"k": "batch", "items": items[i:i + 40]}):
                        queue.restore(items[i:i + 40])    # relay refused it - retry on the next flush instead of dropping
            except Exception:
                log.exception("party loop")

    def _party_status_core(self) -> dict:
        if not PARTY_AVAILABLE:
            return {"state": "unavailable (libraries missing)", "members": []}
        code = self._group_code()
        if not code:
            return {"state": "no group - create one or join with a friend's code (Group tab)", "members": []}
        if not valid_code(code):
            return {"state": "the group code isn't valid - join again with the full code", "members": []}
        if not self.settings.get("party_share"):
            return {"state": "sharing off", "members": []}
        if not self.state.me.get("name"):
            return {"state": "set your handle in Settings (or open your mobiGlas once)" if self._log_off()
                    else "waiting for your login in Game.log", "members": []}
        if not self.party:
            return {"state": "starting", "members": []}
        s = self.party.status()
        return {"state": "on", "connection": s["connection"], "members": s["members"], "sent": s["sent"],
                "mode": s["mode"], "relays": s["relays"]}

    def _party_status(self) -> dict:
        s = self._party_status_core()
        s["invite"] = self.group_invite()
        return s

    def _party_brief(self) -> dict:
        s = self._party_status()
        return {"state": s["state"], "connection": s.get("connection"),
                "online": sum(1 for m in s["members"] if m["online"]), "sent": s.get("sent", 0)}

    def party_forget(self, handle: str) -> dict:
        """Trust a player's new key (they reinstalled / changed PC)."""
        if self.party:
            self.party.forget(handle)
        return {"ok": True}

    # -------------------------------------------------------------- updates
    def update_check(self) -> dict:
        return self.updater.check()

    def update_install(self) -> dict:
        def restart(exe):
            restart_into(exe)
            self.quit_requested = True   # control window notices and shuts everything down
        return self.updater.install(restart)

    def _required_update(self):
        """A required update (the publisher's min_version) installs by itself - but never mid-game: it waits
        until Star Citizen isn't running (checked by the push loop). The button still installs it any time."""
        if self._game_live():
            if not self._update_waiting:
                log.info("required update waits until Star Citizen closes")
            self._update_waiting = True
            self.updater.status = (f"v{(self.updater.available or {}).get('version', '?')} required - "
                                   "installs when you close Star Citizen")
            self._mark_dirty()
            return
        self._update_waiting = False
        self.update_install()

    def _game_live(self) -> bool:
        """Is Star Citizen running right now? The process monitor's view, checked again directly."""
        if self.state.game_running:
            return True
        try:
            import psutil
            return any((p.info.get("name") or "").lower() == "starcitizen.exe" for p in psutil.process_iter(["name"]))
        except Exception:  # noqa: BLE001 - no psutil / access: trust the monitor
            return False

    # ---------------------------------------------------------------- tailing
    def _on_lines(self, lines: list[str], replay: bool):
        items = []
        for line in lines:
            for ev in self.parser.feed(line):
                self.events_read += 1
                items.extend(self.state.apply(ev, replay))
        self.raw.extend(lines)
        if not replay:
            for it in items:
                self.broadcaster.send("event", it)

    def _on_tail_event(self, kind: str, info: dict):
        if kind == "replay_done":
            self.replaying = False
            self.broadcaster.send("bootstrap", self.bootstrap())
        elif kind == "log_reset":
            self.parser.reset()
            self.state.new_game_log()
            self.broadcaster.send("event", {"ts": None, "cat": "session", "kind": "log_reset", "sev": "muted",
                                            "title": "Game restarted - following the new Game.log", "alert": False})
        elif kind == "missing":
            self.log_status = "waiting for Game.log (start the game)"
        elif kind == "found":
            self.log_status = "following Game.log"

    def _push_loop(self):
        """Every 0.5 s: send a full state snapshot to open dashboards, but only if something changed (dirty)
        and not during replay. Also the home of periodic chores (update check, auto-close)."""
        while not self.stop_event.wait(0.5):
            for it in self.state.take_pending_items():  # e.g. a group member's quality rock
                self.broadcaster.send("event", it)
            self.updater.maybe_check()
            if self.state.dirty and not self.replaying and self.broadcaster.count:
                self.state.dirty = False
                self.broadcaster.send("state", self.state.snapshot())
            if self._update_waiting and not self.state.game_running and not self.updater.busy:
                threading.Thread(target=self._required_update, name="RequiredUpdate", daemon=True).start()
                self._update_waiting = False
            left = self.auto_close_in()
            if left is not None and left <= 0 and not self.quit_requested:
                log.info("Star Citizen hasn't run for %s min: closing (setting auto_close_minutes)",
                         self.settings.get("auto_close_minutes"))
                self.quit_requested = True   # the control window closes everything, like after an update

    # -------------------------------------------------------------------- api
    def bootstrap(self) -> dict:
        """Everything a freshly opened dashboard tab needs (sent on connect and after replay / version switch)."""
        return {"app": {"name": APP_NAME, "version": __version__, "build": self._build_id},
                "state": self.state.snapshot(), "feed": self.state.feed_list(), "health": self.health(),
                "installs": self.installs_info()}

    def auto_close_in(self) -> float | None:
        """Seconds until SC MineLink closes itself because Star Citizen hasn't run for auto_close_minutes (so a
        forgotten copy doesn't keep showing its player as online to the group). None = it won't."""
        try:
            mins = float(self.settings.get("auto_close_minutes") or 0)
        except (TypeError, ValueError):
            mins = 0
        if mins <= 0 or self.state.game_running:
            return None
        return self._game_seen + mins * 60 - time.time()

    def health(self) -> dict:
        """Cheap status summary for the control window (every second) and /api/health."""
        t = self.tailer
        status = "replaying existing log" if self.replaying and t else self.log_status
        ship = self.state.current_ship()
        return {"ok": not self.stop_event.is_set(), "uptime": round(time.time() - self.started),
                "url": self.server.url, "clients": self.broadcaster.count,
                "log_path": self.install["log"] if self.install else None, "log_status": status,
                "lines": t.lines_read if t else 0, "events": self.events_read, "log_read": not self._log_off(),
                "game_running": self.state.game_running, "game": self.state.game_proc,
                "auto_close_in": self.auto_close_in(),
                "player": self.state.me.get("name"),
                "place": self._place_now(), "ship": ship["ship"] if ship else None,
                "mining": self.mining.status if self.settings.get("mining_ocr") else "off",
                "wallet": self.wallet.status if self.settings.get("wallet_ocr") else "off",
                "balance": (self.wallet_ledger.latest() or {}).get("value"),
                "update": self.updater.info(),
                "party": self._party_brief()}

    def installs_info(self) -> dict:
        return {"active": self.install["version"] if self.install else None,
                "installs": [dict(i) for i in self.installs]}

    def update_settings(self, changes: dict) -> dict:
        """POST /api/settings. Unknown keys are ignored (see config.DEFAULT_SETTINGS)."""
        changes = dict(changes)
        if "group_code" in changes:
            changes["group_code"] = normalize_code(changes["group_code"] or "")
        if "nostr_relays" in changes:   # from a textarea: one wss:// address per line; empty = built-in list
            v = changes["nostr_relays"]
            lines = v.split() if isinstance(v, str) else (v or [])
            urls = [u.strip() for u in lines if str(u).strip().startswith(("wss://", "ws://"))]
            changes["nostr_relays"] = urls or None
        if "browser" in changes:
            b = str(changes["browser"] or "")
            if b and b.lower() not in {x["path"].lower() for x in browsers.installed()}:
                changes.pop("browser")          # only a browser Windows lists as installed (or "" = default)
            else:
                changes["browser"] = b
        for k, lo, hi in (("auto_close_minutes", 0, 1440), ("mining_hq_quality", 0, 1000), ("port", 1024, 65535)):
            if k in changes:
                try:
                    changes[k] = max(lo, min(hi, int(changes[k])))
                except (TypeError, ValueError):
                    changes.pop(k)
        if "mining_place" in changes:
            mp = str(changes["mining_place"] or "auto")
            changes["mining_place"] = mp if mp == "auto" or mp in self.mining_data.locations else "auto"
        if "relay_url" in changes:
            changes["relay_url"] = (changes["relay_url"] or "").strip()
        if "handle" in changes:
            h = str(changes["handle"] or "").strip()
            if h and not HANDLE_RE.match(h):
                changes.pop("handle")
            else:
                changes["handle"] = h
        if "read_game_log" in changes:
            changes["read_game_log"] = bool(changes["read_game_log"])
        log_was = bool(self.settings.get("read_game_log"))
        vals = self.settings.update(changes)
        if "read_game_log" in changes and changes["read_game_log"] != log_was:
            # Start or stop following the log (replays it when switched back on).
            threading.Thread(target=self._restart_log, name="LogToggle", daemon=True).start()
        elif "handle" in changes:
            self._apply_handle()
        self.state.dirty = True
        return {"ok": True, "settings": vals}

    def _game_status(self, running: bool, info: dict):
        """ProcessMonitor callback. Also follows the install that's actually being played: start the PTU and the
        app switches to the PTU's Game.log by itself (and back to LIVE next time you play LIVE)."""
        info = dict(info)
        exe = info.pop("exe", "")
        self.state.set_game(running, info)
        if running:
            self._game_seen = time.time()
        if not running or not exe or info.get("pid") == self._followed_pid:
            return
        self._followed_pid = info.get("pid")
        if self.log_override:
            return
        game_dir = os.path.normcase(os.path.dirname(os.path.dirname(exe)))     # ...\StarCitizen\PTU
        if self.install and os.path.normcase(self.install["path"]) == game_dir:
            return
        match = next((i for i in find_installs(self.settings.get("custom_paths"))
                      if os.path.normcase(i["path"]) == game_dir), None)
        if match:
            log.info("game started from %s: following %s", exe, match["version"])
            self.installs = find_installs(self.settings.get("custom_paths"))
            threading.Thread(target=self.switch_version, args=(match["version"],), name="FollowInstall",
                             daemon=True).start()

    def _restart_log(self):
        self._start_tailer()
        self.broadcaster.send("bootstrap", self.bootstrap())

    def switch_version(self, version: str) -> dict:
        if not any(i["version"] == version for i in self.installs):
            return {"ok": False, "error": f"unknown version {version}"}
        if version != "FILE":
            self.log_override = None
            self.settings.update({"version": version})
        self._start_tailer()
        self.broadcaster.send("bootstrap", self.bootstrap())
        return {"ok": True}

    # ---------------------------------------------------------------- mining
    def _current_ship_class(self) -> str | None:
        """The ship you're in (or last flew) from the live log, e.g. MISC_Prospector - for the mining reader."""
        cur = self.state.current_ship()
        return (cur or {}).get("class")

    def mining_place(self) -> str | None:
        """Where you're mining: the location picked on the Mining tab, or where your last quantum jump went."""
        picked = str(self.settings.get("mining_place") or "")
        if picked and picked != "auto" and picked in self.mining_data.locations:
            return picked
        return self.mining_data.place_for(self.state.location.get("arrived"))

    def mining_info(self) -> dict:
        """The Mining tab (kept small: the location's chart and the last readings, not the whole data file)."""
        d, r = self.mining_data, self.mining
        place = self.mining_place()
        info = d.place_info(place)
        sig = dict(r.signature) if r.signature else None
        if sig:
            sig.pop("t", None)
            sig["decoded"] = d.decode(sig["value"], sig.get("place") or place)[:8]
            sig["place_name"] = (d.place_info(sig.get("place")) or {}).get("name")
        return {"status": r.status if self.settings.get("mining_ocr") else "off",
                "data_version": d.version, "data": d.data_info(), "place": place, "place_name": info and info["name"],
                "place_system": info and info["system"],
                "auto_place": d.place_for(self.state.location.get("arrived")),
                "picked": self.settings.get("mining_place") or "auto",
                "chart": d.chart(place), "signature": sig, "results": r.results, "cargo": r.cargo,
                "scans": self.mining_ledger.recent(15), "tally": self.mining_ledger.tally(place),
                "group": self.mining_ledger.group_tally(self.mining_since(), self.mining_min_q()),
                "sharing": bool(self.party and self.settings.get("party_share"))}

    def mining_min_q(self) -> int:
        """The quality cutoff for a "quality rock" (the Mining tab's slider, setting mining_hq_quality)."""
        try:
            return max(0, min(1000, int(self.settings.get("mining_hq_quality"))))
        except (TypeError, ValueError):
            return 700

    def mining_since(self) -> str:
        """Start of the group mining tally: when someone pressed "Start a new tally", or the last 12 hours."""
        picked = str(self.settings.get("mining_tally_since") or "")
        if picked:
            return picked
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 12 * 3600)) + ".000Z"

    def _place_now(self) -> str | None:
        """Where you are, as well as the log tells: your last quantum arrival, e.g. "CRU-L1" or "Yela"."""
        dest = self.state.location.get("arrived")
        if not dest:
            return None
        slug = self.mining_data.place_for(dest)
        if slug:
            return self.mining_data.locations[slug].get("name") or slug
        return pretty_dest(dest)

    def mining_remote(self, peer: str, payload: dict) -> dict | None:
        """A group member's mining record (decrypted, signature checked): stored if new."""
        rec = clean_record(payload, peer)
        if rec and self.mining_ledger.add_group(rec):
            self._mark_dirty()
            return rec
        return None

    def mining_tally(self, action: str) -> dict:
        """POST /api/mining_tally {action: "reset" | "12h"}: start a new running tally now, or go back to 12 h."""
        if action == "reset":
            self.settings.update({"mining_tally_since": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + ".000Z"})
        elif action == "12h":
            self.settings.update({"mining_tally_since": ""})
        self.state.dirty = True
        return {"ok": True, "since": self.mining_since()}

    def mining_csv(self) -> str:
        """GET /api/mining_csv: the group mining log of the current tally, for your records."""
        return self.mining_ledger.group_csv(self.mining_since(), self.mining_min_q())

    def mining_places(self) -> dict:
        """GET /api/mining_places: every location with mining data (the Mining tab's location picker)."""
        return {"places": self.mining_data.place_list(), "data_version": self.mining_data.version}

    def mining_find(self, ore: str = "", group: str = "") -> dict:
        """GET /api/mining_find?ore=Quantainium%20(Raw)[&group=Ship%20Mining]: the ore finder."""
        d = self.mining_data
        group = group if group in ("Ship Mining", "Vehicle Mining", "FPS Mining") else None
        return {"ores": d.ores(), "by_group": d.ores_by_group(), "ore": ore, "group": group,
                "rows": d.find_ore(ore, group) if ore else []}

    def mining_decode(self, value: str, place: str = "") -> dict:
        """GET /api/mining_decode?sig=8000[&place=cru-l1]: decode a signature typed in by hand."""
        try:
            v = int(re.sub(r"[^\d]", "", value or ""))
        except ValueError:
            return {"ok": False, "error": "type a signature number, e.g. 8000"}
        place = place if place in self.mining_data.locations else self.mining_place()
        return {"ok": True, "value": v, "place": place, "decoded": self.mining_data.decode(v, place)[:12]}

    # ---------------------------------------------------------------- wallet
    def wallet_info(self) -> dict:
        """The Wallet card: the balance now, how it changed since SC MineLink started, the latest readings with the
        change between each, and the claim / landing screens seen. Balances only come off the screen (wallet.py):
        open your mobiGlas now and then and they stay current."""
        led = self.wallet_ledger
        with led.lock:
            readings = list(led.readings[-400:])
            sightings = [dict(s) for s in led.sightings[-8:]]
        latest = readings[-1] if readings else None
        before = [r for r in readings if ts_epoch(r["ts"]) < self.started]
        since = [r for r in readings if ts_epoch(r["ts"]) >= self.started]
        start = before[-1] if before else (since[0] if since else None)
        recent = []
        for prev, cur in zip(readings[-13:-1], readings[-12:]):
            recent.append({"ts": cur["ts"], "value": cur["value"], "change": cur["value"] - prev["value"]})
        if readings and len(readings) == 1:
            recent.append({"ts": latest["ts"], "value": latest["value"], "change": None})
        return {"status": self.wallet.status if self.settings.get("wallet_ocr") else "off",
                "balance": latest and latest["value"], "at": latest and latest["ts"],
                "session_start": start and start["value"],
                "session_change": (latest["value"] - start["value"]) if latest and start else None,
                "recent": recent[::-1], "screens": sightings[::-1]}

    # ---------------------------------------------------------------- misc
    def browsers_info(self) -> dict:
        """GET /api/browsers: the installed browsers for Settings, and the one chosen."""
        return {"browsers": browsers.installed(), "chosen": self.settings.get("browser") or ""}

    def open_dashboard(self) -> dict:
        """POST /api/open_dashboard: open another tab with the chosen browser (to try the setting)."""
        browsers.open_url(self.server.url, self.settings.get("browser") or "")
        return {"ok": True}

    def open_folder(self, which: str = "data") -> dict:
        try:
            os.startfile(str(self.root))  # type: ignore[attr-defined]
            return {"ok": True}
        except (OSError, AttributeError) as e:
            return {"ok": False, "error": str(e)}
