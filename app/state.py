"""Session state: who you are, where you are, which ship, the group's mining messages, and the dashboard snapshot.

`apply(event, replay)` returns a list of feed items (the dashboard's toasts / recent events). `snapshot()` returns
everything the dashboard shows. The mining readings themselves live in mining.py (MiningReader / MiningLedger) and
the balance in wallet.py; core.py hands their views in as callables.
"""
from __future__ import annotations

import threading
import time
from collections import Counter, deque

from .config import Settings
from .nostr import DEFAULT_RELAYS as DEFAULT_NOSTR_RELAYS
from .parsers.common import pretty_ship, ts_epoch


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())


class ShipTracker:
    """The ship you're in, from the live log. The game doesn't log sitting down - only quantum jumps (which name
    the ship) and leaving the pilot seat - so with nothing newer this is the last ship you piloted
    ('confirmed': False). The mining reader only reads the screen in a mining ship (mining.MINING_SHIP_RE)."""

    def __init__(self):
        self.vehicles: dict[str, str] = {}     # vehicle id -> class
        self.active: str | None = None
        self.last_release: str | None = None
        self.since: dict[str, str | None] = {}

    def feed(self, ev: dict, my_geid: str | None):
        t = ev["type"]
        if t == "qt":
            self.vehicles[ev["vehicle_id"]] = ev["vehicle_class"]
            self.since.setdefault(ev["vehicle_id"], ev.get("ts"))
            self.active = ev["vehicle_id"]
        elif t == "vehicle_release":
            if my_geid and ev["geid"] != my_geid:
                return
            self.vehicles[ev["vehicle_id"]] = ev["vehicle_class"]
            self.since[ev["vehicle_id"]] = ev.get("ts")
            self.last_release = ev["vehicle_id"]
            self.active = None     # you left a pilot seat: you're not flying what you flew before

    def current(self) -> dict | None:
        if self.active and self.vehicles.get(self.active):
            cls = self.vehicles[self.active]
            return {"ship": pretty_ship(cls), "class": cls, "since": self.since.get(self.active), "confirmed": True}
        if self.last_release and self.vehicles.get(self.last_release):
            cls = self.vehicles[self.last_release]
            return {"ship": pretty_ship(cls), "class": cls, "since": self.since.get(self.last_release),
                    "confirmed": False}
        return None


class MineState:
    """Everything known about this game session that the mining dashboard needs.

    * apply(ev, replay) - one parsed event in, feed items out; dispatches to _on_<ev['type']>(ev, replay).
      replay=True while the existing log is read at start: no sounds or sharing then.
    * snapshot()        - the dashboard's full view; re-sent on every change, so keep it bounded.
    * self.lock         - RLock; hold it when touching state from other threads (OCR, party, process monitor).
    * self.dirty        - set when something visible changed; Companion._push_loop then sends a snapshot."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.wallet = None          # WalletReader, set by core
        self.mining_view = None     # callable -> the Mining tab's data (core.mining_info), set by core
        self.wallet_view = None     # callable -> the Wallet card's data (core.wallet_info), set by core
        self.mining_remote = None   # callable (peer, payload) -> the stored record if new (core.mining_remote)
        self.mining_resend = False  # a member came online: re-send our mining records (core's party loop)
        self.place_now = lambda: None   # set by core: a readable name for where you are (last quantum arrival)
        self.party_status = lambda: {}  # set by core: group link status for the snapshot
        self.update_info = lambda: {}   # set by core: updater status
        self._outbox: list[dict] = []   # mining records to share with the group
        self._pending_items: list[dict] = []
        self.lock = threading.RLock()
        self.dirty = True
        self.reset()

    # ------------------------------------------------------------------ setup
    def reset(self):
        with self.lock:
            self.me = {"name": None, "geid": None}
            self.location = {"qt_dest": None, "arrived": None}
            self.feed: deque = deque(maxlen=200)
            self.ships = ShipTracker()
            self.rock_ids: set = set()
            self.rock_seen: dict[str, dict] = {}   # rock type -> {rock, kind, n, first, last, places: Counter}
            self.game_running = False
            self.game_proc = {}
            self.dirty = True

    def new_game_log(self):
        """The game restarted and wrote a new Game.log: where you were and what you flew are gone."""
        with self.lock:
            self.location = {"qt_dest": None, "arrived": None}
            self.ships = ShipTracker()
            self.rock_ids = set()
            self.rock_seen = {}
            self.dirty = True

    def _feed(self, ev: dict, title: str, sev: str = "info", alert: bool = False, **extra) -> dict:
        item = {"ts": ev.get("ts") or _now_iso(), "cat": ev.get("cat", "info"), "kind": ev.get("type"),
                "title": title, "sev": sev, "alert": alert, **extra}
        self.feed.append(item)
        return item

    # --------------------------------------------------------------- apply
    def apply(self, ev: dict, replay: bool = False) -> list[dict]:
        """Apply one parsed event. Returns the feed items it produced."""
        with self.lock:
            self.dirty = True
            if ev["type"] in ("qt", "vehicle_release"):
                self.ships.feed(ev, self.me["geid"])
            handler = getattr(self, "_on_" + ev["type"], None)
            items = handler(ev, replay) if handler else None
            return [i for i in (items or []) if i]

    def _on_login(self, ev, replay):
        self.me = {"name": ev["name"], "geid": ev["geid"]}
        return [self._feed(ev, f"Logged in as {ev['name']}", "muted")]

    def _on_nickname(self, ev, replay):
        # The connection line names the character actually playing. It wins over an older one: after the game
        # restarts on another install (LIVE -> PTU) the character id differs, and since 5.0 the login line says
        # STATE_UNSPECIFIED instead of STATE_CURRENT, so it isn't read at all.
        if self.me.get("geid") != ev["geid"]:
            self.me = {"name": ev["name"], "geid": ev["geid"]}

    def _on_qt(self, ev, replay):
        """Your own quantum jumps: where you arrived is where you mine (mining.MiningData.place_for)."""
        if ev["stage"] == "select" and ev.get("dest"):
            self.location["qt_dest"] = ev["dest"]
        elif ev["stage"] == "arrive" and self.location.get("qt_dest"):
            self.location["arrived"] = self.location["qt_dest"]
            where = self.place_now() if self.place_now else None
            if where:
                return [self._feed(ev, f"Arrived at {where}", "muted")]
        return None

    def _on_asop_open(self, ev, replay):
        """A Fleet Manager terminal opened: the wallet reader watches the screen for a claim and its fee."""
        if not replay and self.wallet is not None:
            self.wallet.asop_opened()

    def _on_rock_nearby(self, ev, replay):
        key = ev.get("entity_id") or (ev["rock_class"], ev["ts"])
        if key in self.rock_ids:
            return None
        self.rock_ids.add(key)
        # the log names the type ("MineableRock_FPS_Jaclium_small") but only now and then (when its effect streams
        # in) and not where - so we note where you were: your mining place / last quantum target
        mineral = ev["rock"].split(" (")[0]
        kind = ev["rock_class"].replace("MineableRock_", "").split("_")[0]
        kind = "hand" if kind == "FPS" else "ROC" if kind == "GroundVehicle" else "ship"
        r = self.rock_seen.setdefault(f"{mineral}|{kind}", {"rock": mineral, "kind": kind, "n": 0, "first": ev["ts"],
                                                            "last": ev["ts"], "places": Counter()})
        r["n"] += 1
        r["last"] = max(r["last"] or "", ev["ts"] or "")
        where = self.place_now() if self.place_now else None
        if where:
            r["places"][where] += 1
        return None

    # --------------------------------------------------------------- group
    def apply_remote(self, peer: str, p: dict) -> None:
        """A group member sent us something (already decrypted and verified). Only mining records are used;
        whatever else an SC DataLink member shares (incidents, intel) is ignored."""
        with self.lock:
            if p.get("k") != "mine" or not self.mining_remote:
                return
            rec = self.mining_remote(peer, p)
            # only a high-quality rock is announced, and not when it's a re-send of an old record
            min_q = self.settings.get("mining_hq_quality")
            min_q = 700 if min_q is None else int(min_q)
            if rec and rec.get("q") is not None and rec["q"] >= min_q and rec.get("hq_ore") \
                    and (time.time() - (ts_epoch(rec["ts"]) or 0)) < 900:
                where = f" at {rec['place_name']}" if rec.get("place_name") else ""
                text = (f"{peer} mined a quality {rec['q']} {rec['hq_ore']} rock{where}: "
                        f"{rec.get('hq_scu')} SCU of it ({rec.get('scu')} SCU in all)")
                self._pending_items.append(self._feed({"ts": rec["ts"], "cat": "mining", "type": "party_mining"},
                                                      text, "good", alert=True))
            self.dirty = True

    def party_event(self, kind: str, peer: str, info: dict):
        with self.lock:
            if kind == "member_online":
                self.mining_resend = True
                self._pending_items.append(self._feed({"ts": _now_iso(), "cat": "group", "type": "party_member"},
                                                      f"{peer} is online", "muted"))
            elif kind == "key_changed":
                self._pending_items.append(self._feed(
                    {"ts": _now_iso(), "cat": "group", "type": "party_key"},
                    f"{peer}'s key changed - their messages are refused", "bad", alert=True,
                    detail="If they reinstalled or changed PC, press 'Trust new key' on the Group tab. "
                           "Otherwise someone in the group may be pretending to be them."))
            self.dirty = True

    def share_mining(self, rec: dict):
        """A mining record of yours for the group (MiningReader, another thread)."""
        with self.lock:
            self._outbox.append(rec)

    def take_outbox(self) -> list[dict]:
        with self.lock:
            out, self._outbox = self._outbox, []
            return out

    def take_pending_items(self) -> list[dict]:
        with self.lock:
            out, self._pending_items = self._pending_items, []
            return out

    # ---------------------------------------------------------- external input
    def set_game(self, running: bool, proc: dict):
        with self.lock:
            if running != self.game_running:
                self.dirty = True
            self.game_running, self.game_proc = running, proc

    def current_ship(self) -> dict | None:
        with self.lock:
            return self.ships.current()

    # ------------------------------------------------------------- snapshot
    def snapshot(self) -> dict:
        """The dashboard's complete view. Sent up to twice a second while things change: every list here must be
        bounded."""
        with self.lock:
            return {
                "me": self.me, "location": {**self.location, "place": self.place_now() if self.place_now else None},
                "ship": self.ships.current(),
                "game": {"running": self.game_running, **self.game_proc},
                "rocks_seen": sorted(({"rock": r["rock"], "kind": r["kind"], "n": r["n"], "first": r["first"],
                                       "last": r["last"], "places": [[p, c] for p, c in r["places"].most_common(3)]}
                                      for r in self.rock_seen.values()), key=lambda r: r["last"] or "", reverse=True)[:40],
                "mining": self.mining_view() if self.mining_view else None,
                "wallet": self.wallet_view() if self.wallet_view else None,
                "party": self.party_status(),
                "update": self.update_info(),
                "settings": self.settings.values,
                "default_nostr_relays": DEFAULT_NOSTR_RELAYS,
            }

    def feed_list(self, n: int = 200) -> list[dict]:
        with self.lock:
            return list(self.feed)[-n:]
