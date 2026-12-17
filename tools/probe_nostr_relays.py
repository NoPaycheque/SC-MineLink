"""Which public Nostr relays forward SC MineLink's ephemeral group events? Run before a release (relays come and go)
and update app/nostr.py DEFAULT_RELAYS with ones that PASS.

  .venv\\Scripts\\python.exe tools\\probe_nostr_relays.py                 # the built-in list + a few candidates
  .venv\\Scripts\\python.exe tools\\probe_nostr_relays.py wss://a wss://b # specific relays

For each relay: two connections, subscribe on one, publish from the other. Sends only a random key, a random tag
and random bytes - nothing about you or your group.
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import websocket  # noqa: E402
from app import nostr  # noqa: E402

CANDIDATES = ["wss://relay.damus.io", "wss://nostr.bitcoiner.social", "wss://relay.nostr.band", "wss://nostr.oxtr.dev"]


def probe(url: str, out: dict):
    tag = os.urandom(16).hex()
    res = {"ok": None, "got": False, "ms": None, "err": ""}
    try:
        a = websocket.create_connection(url, timeout=8)
        b = websocket.create_connection(url, timeout=8)
        a.send(json.dumps(["REQ", "s1", {"kinds": [nostr.KIND], "#t": [tag], "since": int(time.time()) - 60}]))
        time.sleep(1.0)
        sk = os.urandom(32)
        ev = nostr.make_event(sk, nostr.pubkey(sk).hex(), os.urandom(48).hex(), tag)
        t0 = time.time()
        b.send(json.dumps(["EVENT", ev]))
        a.settimeout(0.5)
        b.settimeout(0.5)
        end = time.time() + 8
        while time.time() < end and (res["ok"] is None or not res["got"]):
            for ws, who in ((a, "a"), (b, "b")):
                try:
                    m = json.loads(ws.recv())
                except websocket.WebSocketTimeoutException:
                    continue
                if m[0] == "OK" and m[1] == ev["id"]:
                    res["ok"] = m[2]
                    if not m[2]:
                        res["err"] = m[3]
                elif m[0] == "EVENT" and who == "a" and m[2].get("id") == ev["id"]:
                    res["got"], res["ms"] = True, int((time.time() - t0) * 1000)
                elif m[0] in ("NOTICE", "CLOSED", "AUTH"):
                    res["err"] = (res["err"] + f" {m[0]}:{m[-1]}")[:100]
        a.close()
        b.close()
    except Exception as e:
        res["err"] = f"{e.__class__.__name__}: {e}"[:100]
    out[url] = res


def main():
    relays = sys.argv[1:] or list(dict.fromkeys(nostr.DEFAULT_RELAYS + CANDIDATES))
    out: dict = {}
    threads = [threading.Thread(target=probe, args=(u, out)) for u in relays]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    for u in relays:
        r = out.get(u, {"err": "timeout"})
        builtin = "*" if u in nostr.DEFAULT_RELAYS else " "
        print(f"{'PASS' if r.get('got') else 'fail'} {builtin} {u:38} delivered_ms={r.get('ms')} {r.get('err', '')}")
    print("\n* = in DEFAULT_RELAYS")


if __name__ == "__main__":
    main()
