"""Groups: everyone with the same group code shares their mining records (the group tally, docs/mining.md).

The protocol is SC DataLink's, unchanged on purpose: an SC MineLink player and an SC DataLink player with the same
code are in the same group, and their mining hauls end up in one tally. SC MineLink only sends and accepts `mine`
records (plus the `hello` presence message); everything else a DataLink member sends is ignored.

Getting messages across (no server of our own, no installs, no port forwarding):
* default: public Nostr relays (app/nostr.py) - every app connects out to a few of them at once;
* optional: a group's own relay (Settings 'relay_url'; SC-DataLink-RelayServer), for groups that
  want one they control.

The group code IS the secret. "Create group" makes one with 100 random bits (new_code); it's shared with friends
out of band (Discord etc.). From it (GroupKeys, scrypt - slow on purpose, so a code can't be guessed from the tag):
* tag  - what relays route on (a hash; reveals nothing about the code or the players),
* key  - ChaCha20-Poly1305 content key.

Envelope v2 (what relays see): {"v": 2, "n": nonce, "c": ciphertext}. Inside the ciphertext: the sender's handle,
their Ed25519 public key, a timestamp and the payload, signed with their own key (identity.json, created on first
run, never sent). So relay operators and anyone else listening see only ciphertext - not who is in the group.
Receivers pin each handle's key the first time (party_peers.json) and refuse a different key later, drop
messages older than MAX_AGE and ignore repeated nonces (replays).

Traffic: see ShareQueue - items the group already has are never re-sent, and what is left is bundled into
at most one message every ~5 s. Presence: a small 'hello' on connect, every HELLO_EVERY, and in reply to a member
who just came online (rate-limited, with jitter so 40 replies don't arrive at once).
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import random
import re
import secrets
import threading
import time
from collections import OrderedDict
from pathlib import Path

log = logging.getLogger("scminelink.party")

try:
    import websocket  # websocket-client
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    from . import nostr
    AVAILABLE = nostr.AVAILABLE
except ImportError:  # pragma: no cover
    AVAILABLE = False

# Protocol ids. They keep the app's original name on purpose: changing them would change every group's keys,
# tags and rooms, splitting existing groups. They're never shown to anyone.
PROTO = "verseledger-group-v1"     # room id on a group's own relay (the relay server computes the same)
PROTO2 = "verseledger-group-v2"    # key + tag derivation, envelope v2
PING_EVERY = 60          # s - own relay: answered by the relay without waking it (free)
FLUSH_EVERY = 5.0        # s - at most one message per ~5 s (plus 0-3 s jitter so senders don't collide)
PENDING_CAP = 300        # records wait for the link, up to this many (older ones are dropped)
HELLO_EVERY = 10 * 60    # s - presence; members count as online for 15 min after their last message
MAX_AGE = 10 * 60        # s - older messages are dropped (replays, badly wrong clocks)
MAX_FAILS = 8            # consecutive failed connects (~4 min with backoff) before giving up until Retry
CLOSE_GROUP_CLOSED = 4000  # close code a group's own relay sends when its host closed the group
CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"   # no 0/O/1/I: easy to read out and type
CODE_PREFIXES = ("DL", "VL")       # DL = SC DataLink's codes, also made by SC MineLink (same groups); VL = older codes
CODE_RE = re.compile(r"^(DL|VL)(-[0-9A-Z]{4}){4,6}$")
b64e = lambda b: base64.b64encode(b).decode()  # noqa: E731
b64d = lambda s: base64.b64decode(s.encode())   # noqa: E731


# ----------------------------------------------------------------------------- codes and keys
def new_code(groups: int = 5) -> str:
    """A fresh group code: DL- + 5 groups of 4 from a 32-symbol alphabet = 100 random bits."""
    return "DL-" + "-".join("".join(secrets.choice(CODE_ALPHABET) for _ in range(4)) for _ in range(groups))


CODE_FIND = re.compile(r"(?<![0-9A-Z])(DL|VL)[-\s]?[0-9A-Z]{4}(?:[-\s]?[0-9A-Z]{4}){3,5}(?![0-9A-Z])", re.I)


def normalize_relay(addr: str) -> str:
    """A relay address as people type it: 'ws://1.2.3.4:8787', 'wss://relay.example.com', 'relay.example.com',
    '203.0.113.7:8787' (no scheme = ws://). Empty = the public relays."""
    addr = (addr or "").strip().strip("<>'\"").rstrip("/.,;")
    if addr and not re.match(r"^(wss?|https?)://", addr, re.I):
        addr = "ws://" + addr
    return addr


def parse_invite(text: str, relay: str = "") -> tuple[str, str]:
    """Code + relay address out of whatever was pasted:
       'DL-XXXX-...'                                   -> (code, "")      a group on the public relays
       'DL-XXXX-...@ws://203.0.113.7:8787'             -> (code, address) the combined form of earlier versions
       'Join my SC DataLink group - code: DL-XXXX-... relay address: wss://...'  (SC DataLink's invite)
       'Join my SC MineLink group - code: DL-XXXX-... relay address: wss://...'   (what 'Copy invite' copies)
    An address given separately (the Relay address field) wins over one found in the text."""
    text = (text or "").strip()
    m = CODE_FIND.search(text)
    code = normalize_code(m.group(0)) if m else normalize_code(text.split("@", 1)[0])
    found = ""
    url = re.search(r"\b(?:wss?|https?)://[^\s'\"<>]+", text, re.I)
    if url:
        found = url.group(0)
    elif "@" in text:
        found = (text.split("@", 1)[1].split() or [""])[0]
    else:
        lab = re.search(r"address:\s*(\S+)", text, re.I)
        found = lab.group(1) if lab else ""
    return code, normalize_relay(relay) or normalize_relay(found)


def make_invite(code: str, relay_url: str = "") -> str:
    """What 'Copy invite' copies: a message to paste into Discord etc. Joining accepts it pasted as a whole."""
    msg = f"Join my SC MineLink group - code: {code}  (works in SC MineLink and SC DataLink)"
    return msg + (f"  relay address: {relay_url.rstrip('/')}" if relay_url else "")


def normalize_code(code: str) -> str:
    """Accepts what people paste: lower case, spaces, missing dashes ('dl abcd efgh ...'). The prefix (DL, or VL
    from earlier versions) is part of the code - it goes into the key derivation - so it's kept as given;
    a code pasted without one gets DL. (Keep in sync with the relay server's normalize_code.)"""
    s = re.sub(r"[^0-9A-Za-z]", "", (code or "").split("@", 1)[0]).upper()
    prefix = "DL"
    for p in CODE_PREFIXES:
        if s.startswith(p) and (len(s) - len(p)) % 4 == 0:
            prefix, s = p, s[len(p):]
            break
    if not s or len(s) % 4:
        return (code or "").strip().upper()
    return prefix + "-" + "-".join(s[i:i + 4] for i in range(0, len(s), 4))


def valid_code(code: str) -> bool:
    return bool(CODE_RE.match(code or ""))


def group_room(code: str) -> str:
    """Room id on a group's own relay (v1 formula - the relay checks it against its GROUP_CODE secret)."""
    return hashlib.sha256(f"{PROTO}|room|{code.strip()}".encode()).hexdigest()


class GroupKeys:
    """Everything derived from the group code. scrypt makes each guess at a code expensive, so the public tag
    can't be used to brute-force a code offline (generated codes have 100 random bits on top of that)."""

    def __init__(self, code: str):
        self.code = normalize_code(code)
        master = Scrypt(salt=PROTO2.encode(), length=32, n=2 ** 15, r=8, p=1).derive(self.code.encode())
        self.key = HKDF(algorithm=hashes.SHA256(), length=32, salt=PROTO2.encode(), info=b"content").derive(master)
        self.tag = HKDF(algorithm=hashes.SHA256(), length=16, salt=PROTO2.encode(), info=b"tag").derive(master).hex()
        self.room_v1 = group_room(self.code)


def _atomic_json(path: Path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)


# ----------------------------------------------------------------------------- outgoing traffic
class ShareQueue:
    """Keeps relay traffic minimal: bundles what's waiting into at most one message every ~5 s. (Mining records
    carry a stable id; receivers drop ones they already have, so re-sends cost the group nothing but bytes.)"""

    def __init__(self, jitter: float = 3.0):
        self.pending: list[dict] = []
        self.last_flush = 0.0
        self.jitter = jitter
        self._wait = FLUSH_EVERY

    def add(self, msg: dict, now: float | None = None) -> bool:
        if msg.get("k") == "mine" and msg.get("id") and any(p.get("id") == msg["id"] for p in self.pending):
            return False      # already waiting to go out
        self.pending.append(msg)
        return True

    def due(self, now: float | None = None) -> list[dict]:
        """Items to send now (empty list = send nothing)."""
        now = time.time() if now is None else now
        if not self.pending or now - self.last_flush < self._wait:
            return []
        items, self.pending, self.last_flush = self.pending, [], now
        self._wait = FLUSH_EVERY + random.uniform(0, self.jitter)
        return items

    def restore(self, items: list[dict]) -> None:
        """Put items back after a failed send so the next flush retries them instead of dropping records.
        Mining records dedupe by id (like add()); the queue is capped so a link that keeps refusing never
        lets the waiting list grow without bound."""
        have = {p.get("id") for p in self.pending if p.get("id")}
        back = []
        for msg in items:
            mid = msg.get("id")
            if msg.get("k") == "mine" and mid and mid in have:
                continue                          # a newer copy of the same record is already waiting
            back.append(msg)
            if mid:
                have.add(mid)
        self.pending = (back + self.pending)[-PENDING_CAP:]


# ----------------------------------------------------------------------------- identity and trust
class Identity:
    """This install's own signing key (Ed25519). Created on first run, never leaves the PC."""

    def __init__(self, path: Path):
        self.path = path
        raw = {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.key = Ed25519PrivateKey.from_private_bytes(b64d(raw["ed25519"]))
        except (OSError, ValueError, KeyError):
            self.key = Ed25519PrivateKey.generate()
            raw["ed25519"] = b64e(self.key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                                         serialization.NoEncryption()))
            raw.setdefault("created", time.strftime("%Y-%m-%dT%H:%M:%S"))
            _atomic_json(path, raw)
        self.pub = b64e(self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))

    def sign(self, data: bytes) -> str:
        return b64e(self.key.sign(data))


class Pins:
    """Trust on first use: remember each player's public key, refuse a different one later."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    def check(self, handle: str, pub: str) -> str:
        """'new' (pinned now), 'ok' (matches) or 'changed' (refused)."""
        k = handle.lower()
        with self.lock:
            cur = self.data.get(k)
            if cur is None or "ed25519" not in cur:
                self.data[k] = {"handle": handle, "ed25519": pub, "since": time.strftime("%Y-%m-%dT%H:%M:%S")}
                _atomic_json(self.path, self.data)
                return "new"
            return "ok" if cur["ed25519"] == pub else "changed"

    def forget(self, handle: str):
        with self.lock:
            if self.data.pop(handle.lower(), None) is not None:
                _atomic_json(self.path, self.data)


# ----------------------------------------------------------------------------- own-relay transport
class RelayTransport(threading.Thread):
    """A group's own relay (SC-DataLink-RelayServer, or its Cloudflare Worker): one WebSocket into the group's room. Same interface
    as nostr.NostrTransport: start / halt / send(text) -> int / connected / status()."""

    def __init__(self, relay_url: str, room: str, on_text, stop: threading.Event, app_version: str,
                 on_change=lambda: None):
        super().__init__(name="GroupRelay", daemon=True)
        self.url = relay_url.rstrip("/").replace("https://", "wss://").replace("http://", "ws://") + "/ws/" + room
        self.on_text = on_text
        self.on_change = on_change
        self.stop_event = stop
        self.app_version = app_version
        self.state = "connecting"
        self.error = ""
        self._ws = None
        self._lock = threading.Lock()
        self._halt = threading.Event()

    @property
    def connected(self) -> int:
        return 1 if self.state == "connected" else 0

    def send(self, text: str) -> int:
        if self.state != "connected":
            return 0
        try:
            with self._lock:
                self._ws.send(text)
            return 1
        except Exception:
            return 0

    def halt(self):
        self._halt.set()
        try:
            if self._ws:
                self._ws.close()
        except Exception:
            pass

    def status(self) -> list[dict]:
        return [{"url": self.url.rsplit("/ws/", 1)[0], "state": self.state, "error": self.error}]

    def _give_up(self, why: str):
        """Stop for good (until the user clicks Retry or joins another group)."""
        self.state = "stopped: " + why
        self.on_change()
        log.info("group relay: %s", why)

    def run(self):
        backoff, fails = 2.0, 0
        while not (self._halt.is_set() or self.stop_event.is_set()):
            try:
                # identify the app so the relay can tell it apart from bots. (A relay with min_app_version set only
                # recognises SCDataLink/<version>, so such a relay refuses SC MineLink - see docs/sharing-and-relay.md.)
                self._ws = websocket.create_connection(self.url, timeout=10,
                                                       header=[f"User-Agent: SCMineLink/{self.app_version}"])
                self._ws.settimeout(1.0)
                self.state, self.error, backoff, fails = "connected", "", 2.0, 0
                self.on_change()
                last_ping = time.time()
                while not (self._halt.is_set() or self.stop_event.is_set()):
                    if time.time() - last_ping > PING_EVERY:
                        with self._lock:
                            self._ws.send("ping")
                        last_ping = time.time()
                    try:
                        opcode, data = self._ws.recv_data()
                    except websocket.WebSocketTimeoutException:
                        continue
                    if opcode == websocket.ABNF.OPCODE_CLOSE:
                        code = int.from_bytes(data[:2], "big") if len(data) >= 2 else 1000
                        if code == CLOSE_GROUP_CLOSED:
                            return self._give_up("the host closed this group - join another group to share again")
                        break
                    if opcode != websocket.ABNF.OPCODE_TEXT:
                        continue
                    text = data.decode("utf-8", "replace")
                    if text != "pong":
                        self.on_text(text)
                else:
                    continue
            except websocket.WebSocketBadStatusException as e:
                status = getattr(e, "status_code", None)
                if status == 426:
                    # The relay only lets up-to-date apps in. Wait for the update instead of retrying.
                    self.state = "refused by the relay (it only lets in recent SC DataLink apps - ask its host to allow SC MineLink)"
                    self.on_change()
                    self._halt.wait(30 * 60)
                    continue
                if status == 403:
                    return self._give_up("this relay doesn't host your group (the host closed it or the code "
                                         "changed) - ask for a new invite")
                self.error = str(e)[:120]
            except Exception as e:
                self.error = str(e)[:120]
                log.info("group relay: %s", e)
            finally:
                try:
                    if self._ws:
                        self._ws.close()
                except Exception:
                    pass
            if self._halt.is_set() or self.stop_event.is_set():
                break
            fails += 1
            if fails >= MAX_FAILS:
                return self._give_up(f"couldn't reach the group's relay ({self.error or 'no answer'}) - "
                                     "is it online? Click Retry")
            self.state = "reconnecting"
            self.on_change()
            self._halt.wait(backoff)
            backoff = min(backoff * 2, 60)
        if not self.state.startswith("stopped"):
            self.state = "stopped"
            self.on_change()


# ----------------------------------------------------------------------------- the group link
class GroupNet(threading.Thread):
    """The group link: sends signed + encrypted messages through the transport, checks and decodes everyone
    else's, tracks members and their presence."""

    def __init__(self, code: str, me: str, data_dir: Path, stop: threading.Event, on_message, on_event,
                 app_version: str = "?", relay_url: str = "", nostr_relays: list[str] | None = None,
                 on_change=lambda: None):
        super().__init__(name="GroupNet", daemon=True)
        self.keys = GroupKeys(code)
        self.aead = ChaCha20Poly1305(self.keys.key)
        self._ad = ("vl2|" + self.keys.tag).encode()
        self.me = me
        self.stop_event = stop
        self.on_message = on_message      # (sender_handle, item)
        self.on_event = on_event          # (kind, handle, info)
        self.app_version = app_version
        self.identity = Identity(data_dir / "identity.json")
        self.pins = Pins(data_dir / "party_peers.json")
        self.members: dict[str, dict] = {}   # handle(lower) -> {handle, last, app, refused}
        self.sent = 0
        self._halt = threading.Event()
        self._warned: set[str] = set()
        self._nonces: OrderedDict[str, None] = OrderedDict()
        self._nonce_lock = threading.Lock()
        self._last_hello = 0.0
        if relay_url:
            self.mode = "relay"
            self.transport = RelayTransport(relay_url, self.keys.room_v1, self._on_text, stop, app_version, on_change)
        else:
            self.mode = "nostr"
            self.transport = nostr.NostrTransport(nostr_relays or nostr.DEFAULT_RELAYS, self.keys.tag,
                                                  self._on_text, stop, on_change)

    @property
    def state(self) -> str:
        if self.transport.connected:
            return "connected"
        st = [s["state"] for s in self.transport.status()]
        if any(s.startswith("update required") for s in st):
            return next(s for s in st if s.startswith("update required"))
        if not st:
            return "no relays configured"
        if all(s.startswith("stopped") for s in st):
            if self.mode == "relay":
                return st[0]
            return "stopped: couldn't reach any of the relays - check your internet connection, then click Retry"
        return "connecting" if any(s == "connecting" for s in st) else "reconnecting"

    @property
    def stopped(self) -> bool:
        return self.state.startswith("stopped")

    # ------------------------------------------------------------- sending
    def _envelope(self, payload: dict, now: int | None = None) -> str:
        now = int(time.time()) if now is None else now
        body = json.dumps(payload, separators=(",", ":"))
        sig = self.identity.sign(self._signed_bytes(now, self.me, body))
        inner = json.dumps({"f": self.me, "p": self.identity.pub, "t": now, "b": body, "s": sig},
                           separators=(",", ":")).encode()
        nonce = os.urandom(12)
        return json.dumps({"v": 2, "n": b64e(nonce), "c": b64e(self.aead.encrypt(nonce, inner, self._ad))},
                          separators=(",", ":"))

    def _signed_bytes(self, ts: int, handle: str, body: str) -> bytes:
        return b"|".join([self._ad, str(ts).encode(), handle.lower().encode(), body.encode()])

    def send(self, payload: dict) -> bool:
        if not self.transport.connected:
            return False
        if payload.get("k") == "hello":
            self._last_hello = time.time()
        try:
            ok = self.transport.send(self._envelope(payload)) > 0
        except Exception:
            log.exception("group send")
            return False
        self.sent += ok
        return ok

    def broadcast(self, payload: dict) -> int:
        return 1 if self.send(payload) else 0

    def _hello(self):
        self.send({"k": "hello", "app": self.app_version, "an": "SC MineLink"})   # "an": which app (DataLink ignores it)

    def halt(self):
        self._halt.set()
        self.transport.halt()

    # ------------------------------------------------------------- presence loop
    def run(self):
        self.transport.start()
        was_connected = False
        while not (self._halt.is_set() or self.stop_event.is_set()):
            up = bool(self.transport.connected)
            if up and (not was_connected or time.time() - self._last_hello > HELLO_EVERY):
                if not was_connected:
                    self._halt.wait(3.0)     # let the other relays finish connecting too, so the hello reaches all
                self._hello()
            was_connected = up
            self._halt.wait(1.0)

    # ------------------------------------------------------------- receiving
    def _on_text(self, text: str):
        try:
            outer = json.loads(text)
            if not isinstance(outer, dict) or outer.get("v") != 2:
                return                       # relay chatter (peer_joined/left) or an old app's v1 message
            nonce = b64d(outer["n"])
            inner = json.loads(self.aead.decrypt(nonce, b64d(outer["c"]), self._ad))
            sender, pub, ts, body = str(inner["f"]), str(inner["p"]), int(inner["t"]), str(inner["b"])
            if not sender or sender.lower() == self.me.lower():
                return
            if abs(time.time() - ts) > MAX_AGE:
                return                       # stale or replayed
            Ed25519PublicKey.from_public_bytes(b64d(pub)).verify(b64d(inner["s"]),
                                                                 self._signed_bytes(ts, sender, body))
            payload = json.loads(body)
        except (InvalidSignature, ValueError, KeyError, TypeError, Exception):
            return                           # not for this group, tampered or forged
        with self._nonce_lock:
            key = outer["n"]
            if key in self._nonces:
                return                       # the same message again (replay, or a relay hiccup)
            self._nonces[key] = None
            while len(self._nonces) > 5000:
                self._nonces.popitem(last=False)
        self._accept(sender, pub, payload)

    def _accept(self, sender: str, pub: str, payload: dict):
        verdict = self.pins.check(sender, pub)
        m = self.members.setdefault(sender.lower(), {"handle": sender, "last": 0.0, "app": None, "an": None,
                                                     "refused": False})
        if verdict == "changed":
            m["refused"] = True
            if sender.lower() not in self._warned:
                self._warned.add(sender.lower())
                self.on_event("key_changed", sender, {})
            return
        now = time.time()
        came_online = now - m["last"] > 15 * 60
        m.update(last=now, refused=False)
        if payload.get("k") == "hello":
            m["app"] = payload.get("app")
            m["an"] = str(payload.get("an") or "SC DataLink")[:40]   # SC DataLink's hello doesn't say
            if came_online:
                self.on_event("member_online", sender, {"new_key": verdict == "new"})
                # they just came online and don't know we're here: answer once (random delay, rate-limited)
                if now - self._last_hello > 60:
                    self._last_hello = now
                    threading.Timer(random.uniform(0.5, 4.0), self._hello).start()
            return
        if not isinstance(payload, dict):
            return
        for item in (payload.get("items") or []) if payload.get("k") == "batch" else [payload]:
            if isinstance(item, dict):
                self.on_message(sender, item)

    def forget(self, handle: str):
        self.pins.forget(handle)
        self._warned.discard(handle.lower())
        m = self.members.get(handle.lower())
        if m:
            m["refused"] = False

    def status(self) -> dict:
        now = time.time()
        members = sorted(({"handle": m["handle"], "online": now - m["last"] < 15 * 60 and not m["refused"],
                           "refused": m["refused"], "last": m["last"], "app": m["app"], "an": m.get("an")}
                          for m in self.members.values()), key=lambda m: (not m["online"], m["handle"].lower()))
        return {"connection": self.state, "members": members, "sent": self.sent, "mode": self.mode,
                "relays": self.transport.status()}
