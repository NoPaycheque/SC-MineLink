"""Group transport over public Nostr relays - no server of our own, nothing to install, no port forwarding.

Nostr (https://github.com/nostr-protocol/nips) is an open network of public WebSocket relays that forward
signed JSON "events" to whoever subscribed to them. We use it as a dumb mailbox:

* every app connects OUT to a few public relays (works behind any router / carrier-grade NAT),
* publishes the group's messages as EPHEMERAL events (kind 20000-29999: relays forward them to current
  subscribers and do not store them), tagged ["t", <group tag>],
* subscribes to that tag, and de-duplicates what arrives from several relays.

The group tag is derived from the group code (party.GroupKeys) and the content is already encrypted and signed
by party.py, so relay operators and anyone else listening see only an opaque tag and ciphertext. The Nostr
key used to sign events is random per session (relays require *a* valid signature; we don't use it for trust).

BIP-340 Schnorr signing is implemented below in pure Python (one signature per message, at most one message
every ~5 s, ~15 ms each) so no extra native library has to be bundled. Incoming signatures are checked by the
relays; our own trust comes from the Ed25519 signature inside the encrypted envelope.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import threading
import time
from collections import OrderedDict

log = logging.getLogger("scminelink.nostr")

try:
    import websocket  # websocket-client
    AVAILABLE = True
except ImportError:  # pragma: no cover
    AVAILABLE = False

KIND = 25917                 # ephemeral range: forwarded, not stored
MAX_AGE = 10 * 60            # s - ignore events older than this (clock skew + relay delays)
PING_EVERY = 50              # s - WebSocket ping keeps idle connections open
MAX_FAILS = 8                # consecutive failed connects to one relay (~6 min with backoff) before giving up on it
DEFAULT_RELAYS = [           # probed 2026-12-17: forward ephemeral events, no login/proof-of-work needed
    "wss://nos.lol",         # (relay.damus.io, relay.nostr.band, nostr.mom and others were down or refusing -
    "wss://relay.primal.net",  # public relays come and go, which is why several are used at once and the
    "wss://nostr.bitcoiner.social",  # list can be edited on the Group tab)
    "wss://offchain.pub",
    "wss://relay.snort.social",
]

# ----------------------------------------------------------------------------- BIP-340 Schnorr (secp256k1)
_P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
      0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)


def _add(a, b):
    if a is None:
        return b
    if b is None:
        return a
    if a[0] == b[0] and (a[1] + b[1]) % _P == 0:
        return None
    if a == b:
        lam = 3 * a[0] * a[0] * pow(2 * a[1], -1, _P) % _P
    else:
        lam = (b[1] - a[1]) * pow(b[0] - a[0], -1, _P) % _P
    x = (lam * lam - a[0] - b[0]) % _P
    return x, (lam * (a[0] - x) - a[1]) % _P


def _mul(pt, k: int):
    out = None
    while k:
        if k & 1:
            out = _add(out, pt)
        pt = _add(pt, pt)
        k >>= 1
    return out


def _tagged(tag: str, msg: bytes) -> bytes:
    th = hashlib.sha256(tag.encode()).digest()
    return hashlib.sha256(th + th + msg).digest()


def _b(x: int) -> bytes:
    return x.to_bytes(32, "big")


def _lift_x(x: int):
    if x >= _P:
        return None
    y_sq = (pow(x, 3, _P) + 7) % _P
    y = pow(y_sq, (_P + 1) // 4, _P)
    if y * y % _P != y_sq:
        return None
    return x, (y if y % 2 == 0 else _P - y)


def pubkey(seckey: bytes) -> bytes:
    return _b(_mul(_G, int.from_bytes(seckey, "big"))[0])


def schnorr_sign(msg: bytes, seckey: bytes, aux: bytes | None = None) -> bytes:
    d0 = int.from_bytes(seckey, "big")
    if not 0 < d0 < _N:
        raise ValueError("bad secret key")
    P = _mul(_G, d0)
    d = d0 if P[1] % 2 == 0 else _N - d0
    aux = os.urandom(32) if aux is None else aux
    t = bytes(a ^ b for a, b in zip(_b(d), _tagged("BIP0340/aux", aux)))
    k0 = int.from_bytes(_tagged("BIP0340/nonce", t + _b(P[0]) + msg), "big") % _N
    if k0 == 0:
        raise ValueError("bad nonce")
    R = _mul(_G, k0)
    k = k0 if R[1] % 2 == 0 else _N - k0
    e = int.from_bytes(_tagged("BIP0340/challenge", _b(R[0]) + _b(P[0]) + msg), "big") % _N
    return _b(R[0]) + _b((k + e * d) % _N)


def schnorr_verify(msg: bytes, pub: bytes, sig: bytes) -> bool:
    P = _lift_x(int.from_bytes(pub, "big"))
    r, s = int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")
    if P is None or r >= _P or s >= _N:
        return False
    e = int.from_bytes(_tagged("BIP0340/challenge", sig[:32] + pub + msg), "big") % _N
    R = _add(_mul(_G, s), _mul(P, _N - e))
    return R is not None and R[1] % 2 == 0 and R[0] == r


def make_event(seckey: bytes, pub_hex: str, content: str, tag: str, kind: int = KIND,
               created_at: int | None = None) -> dict:
    """A signed Nostr event (NIP-01)."""
    created_at = int(time.time()) if created_at is None else created_at
    tags = [["t", tag]]
    ser = json.dumps([0, pub_hex, created_at, kind, tags, content], separators=(",", ":"), ensure_ascii=False)
    eid = hashlib.sha256(ser.encode("utf-8")).digest()
    return {"id": eid.hex(), "pubkey": pub_hex, "created_at": created_at, "kind": kind, "tags": tags,
            "content": content, "sig": schnorr_sign(eid, seckey).hex()}


# ----------------------------------------------------------------------------- transport
class _RelayConn(threading.Thread):
    """One relay: connect, subscribe to the group tag, forward events, reconnect with backoff."""

    def __init__(self, url: str, owner: "NostrTransport"):
        super().__init__(name=f"Nostr {url}", daemon=True)
        self.url = url
        self.owner = owner
        self.ws = None
        self.state = "connecting"
        self.error = ""
        self.lock = threading.Lock()
        self.sub = "vl" + os.urandom(6).hex()

    def send_raw(self, text: str) -> bool:
        if self.state != "connected" or not self.ws:
            return False
        try:
            with self.lock:
                self.ws.send(text)
            return True
        except Exception as e:
            self.error = str(e)
            return False

    def close(self):
        try:
            if self.ws:
                self.ws.close()
        except Exception:
            pass

    def run(self):
        backoff, fails = 3.0, 0
        o = self.owner
        while not o.halted():
            try:
                self.ws = websocket.create_connection(self.url, timeout=10)
                self.ws.settimeout(1.0)
                flt = {"kinds": [o.kind], "#t": [o.tag], "since": int(time.time()) - 60}
                self.ws.send(json.dumps(["REQ", self.sub, flt]))
                self.state, self.error, backoff, fails = "connected", "", 3.0, 0
                o.changed()
                last_ping = time.time()
                while not o.halted():
                    if time.time() - last_ping > PING_EVERY:
                        with self.lock:
                            self.ws.ping()
                        last_ping = time.time()
                    try:
                        text = self.ws.recv()
                    except websocket.WebSocketTimeoutException:
                        continue
                    if not text:
                        break
                    self._handle(text)
            except Exception as e:
                self.error = str(e)[:120]
                log.info("nostr %s: %s", self.url, e)
            finally:
                self.close()
            if o.halted():
                break
            fails += 1
            if fails >= MAX_FAILS:
                self.state = "stopped"          # this relay seems gone; the others carry on (Retry restarts it)
                o.changed()
                return
            self.state = "reconnecting"
            o.changed()
            o.wait(backoff + random.uniform(0, 2))
            backoff = min(backoff * 2, 120)
        self.state = "stopped"
        o.changed()

    def _handle(self, text: str):
        try:
            msg = json.loads(text)
        except ValueError:
            return
        if not isinstance(msg, list) or not msg:
            return
        kind = msg[0]
        if kind == "EVENT" and len(msg) >= 3 and msg[1] == self.sub and isinstance(msg[2], dict):
            self.owner.incoming(msg[2])
        elif kind == "OK" and len(msg) >= 4 and msg[2] is False:
            self.error = f"rejected: {msg[3]}"[:120]       # e.g. rate-limited, needs proof-of-work
            self.owner.changed()                           # surface the rejection in the relay status right away
        elif kind == "CLOSED" and len(msg) >= 3:
            self.error = f"subscription closed: {msg[2]}"[:120]
            self.state = "refused"
            self.owner.changed()
            raise ConnectionError(self.error)            # reconnect later (with backoff)
        elif kind == "NOTICE" and len(msg) >= 2:
            self.error = str(msg[1])[:120]
            self.owner.changed()


class NostrTransport:
    """Publishes text to the group tag on several relays at once and hands each new event's content to
    on_text(content) once, however many relays delivered it."""

    def __init__(self, relays: list[str], tag: str, on_text, stop: threading.Event, on_change=lambda: None,
                 kind: int = KIND):
        self.tag = tag
        self.kind = kind
        self.on_text = on_text
        self.on_change = on_change
        self.stop_event = stop
        self._halt = threading.Event()
        self.seckey = os.urandom(32)                      # random per session: unlinkable between sessions
        self.pub_hex = pubkey(self.seckey).hex()
        self.conns = [_RelayConn(u.strip(), self) for u in dict.fromkeys(relays) if u.strip().startswith("ws")]
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._seen_lock = threading.Lock()

    # -- lifecycle
    def start(self):
        for c in self.conns:
            c.start()

    def halt(self):
        self._halt.set()
        for c in self.conns:
            c.close()

    def halted(self) -> bool:
        return self._halt.is_set() or self.stop_event.is_set()

    def wait(self, s: float):
        self._halt.wait(s)

    def changed(self):
        try:
            self.on_change()
        except Exception:
            pass

    # -- traffic
    @property
    def connected(self) -> int:
        return sum(1 for c in self.conns if c.state == "connected")

    def send(self, content: str) -> int:
        """Publish to every connected relay. Returns how many relays it was handed to."""
        ev = make_event(self.seckey, self.pub_hex, content, self.tag, self.kind)
        self._remember(ev["id"])                          # our own echo is ignored
        text = json.dumps(["EVENT", ev], separators=(",", ":"))
        return sum(1 for c in self.conns if c.send_raw(text))

    def _remember(self, eid: str) -> bool:
        """True if this event id is new."""
        with self._seen_lock:
            if eid in self._seen:
                return False
            self._seen[eid] = None
            while len(self._seen) > 4000:
                self._seen.popitem(last=False)
            return True

    def incoming(self, ev: dict):
        try:
            if ev.get("kind") != self.kind or ["t", self.tag] not in ev.get("tags", []):
                return
            if abs(time.time() - int(ev.get("created_at", 0))) > MAX_AGE:
                return
            if not self._remember(str(ev.get("id"))):
                return                                    # already got it from another relay
            content = ev.get("content")
        except (TypeError, ValueError):
            return
        if isinstance(content, str):
            self.on_text(content)

    def status(self) -> list[dict]:
        return [{"url": c.url, "state": c.state, "error": c.error} for c in self.conns]
