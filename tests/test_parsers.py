"""Parser, state, group, updater and wallet tests. The log lines are real ones copied from 4.x / 5.0 Game.logs
(names replaced), most of them from SC DataLink's test suite."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from app.config import Settings
from app.parsers import LineParser
from app.state import MineState


def parse(*lines):
    p = LineParser()
    out = []
    for l in lines:
        out.extend(p.feed(l))
    return out


LOGIN = ("<2026-06-04T00:59:00.000Z> [Notice] <AccountLoginCharacterStatus_Character> Character: createdAt 1 - updatedAt 2 "
         "- geid 100000000001 - accountId 1 - name Me_Pilot - state STATE_CURRENT [Team_GameServices][LOGIN_T]")
NICK = ('<2026-12-12T17:28:35.289Z> [Notice] <Expect Incoming Connection> session=00000000000000000000000000000000 '
        'node_id=00000000-0000-0000-0000-000000000000 nickname="Me_Pilot" playerGEID=100000000002 [Team_Network][Network][Gateway]')
QT_SEL = ("<{ts}> [Notice] <Player Selected Quantum Target - Local> [ItemNavigation][CL][1] | NOT AUTH | "
          "MISC_Prospector_978000000002[978000000002]|CSCItemNavigation::OnPlayerSelectedQuantumTarget|"
          "Player has selected point {dest} as their destination, routing locally [Team_CGP4][QuantumTravel]")
QT_ARR = ("<{ts}> [Notice] <Quantum Drive Arrived - Arrived at destination> [ItemNavigation][CL][1] | NOT AUTH | "
          "MISC_Prospector_978000000002[978000000002]|CSCItemNavigation::OnQuantumDriveArrived| [Team_CGP4][QuantumTravel]")
RELEASE = ("<{ts}> [Notice] <Vehicle Control Flow> CVehicleMovementBase::ClearDriver: Local client node [100000000001] "
           "releasing control token for 'DRAK_Pitbull_979679273027' [979679273027] [Team_CGP4][Vehicle]")


class ParserTests(unittest.TestCase):
    def test_login_and_nickname(self):
        (ev,) = parse(LOGIN)
        self.assertEqual((ev["type"], ev["name"], ev["geid"]), ("login", "Me_Pilot", "100000000001"))
        (ev,) = parse(NICK)
        self.assertEqual((ev["type"], ev["name"], ev["geid"]), ("nickname", "Me_Pilot", "100000000002"))
        # 5.0 writes STATE_UNSPECIFIED on the login line: not read (the nickname line names the character)
        self.assertEqual(parse(LOGIN.replace("STATE_CURRENT", "STATE_UNSPECIFIED")), [])

    def test_quantum_and_seat(self):
        sel, arr = parse(QT_SEL.format(ts="2026-12-12T22:10:44.472Z", dest="LOC_RR_S2_L1"),
                         QT_ARR.format(ts="2026-12-12T22:11:30.000Z"))
        self.assertEqual((sel["stage"], sel["dest"], sel["ship"]), ("select", "LOC_RR_S2_L1", "MISC Prospector"))
        self.assertEqual((arr["stage"], arr["vehicle_id"]), ("arrive", "978000000002"))
        (rel,) = parse(RELEASE.format(ts="2026-12-12T23:00:00.000Z"))
        self.assertEqual((rel["type"], rel["vehicle_class"], rel["geid"]), ("vehicle_release", "DRAK_Pitbull", "100000000001"))

    def test_unrelated_lines_are_ignored(self):
        # combat, shops, servers: SC DataLink reads these, SC MineLink doesn't
        self.assertEqual(parse(
            "<2026-12-05T02:02:16.475Z> [Notice] <Vehicle Destroyed> Vehicle 'ANVL_Hornet_F7CM_Mk2_968380642558' [968380642558] class 'ANVL_Hornet_F7CM_Mk2' (owner player [204821709558], driver [0]) destroyed: reason [Combat] level [0] -> [2] flags [4066] killer 'Raider_Kestrel' [204538687887] authority [0] [Team_CGP4][Vehicle]",
            '<2026-06-04T00:59:10.000Z> [Notice] <Join PU> address[34.181.214.30] port[64365] shard[pub_use1b_13165946_350] locationId[562954248454145] [Team_GameServices][GIM][Matchmaking]'), [])


class StateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = MineState(Settings(Path(self.tmp.name) / "settings.json"))
        self.parser = LineParser()

    def tearDown(self):
        self.tmp.cleanup()

    def feed(self, *lines, replay=False):
        items = []
        for l in lines:
            for ev in self.parser.feed(l):
                items.extend(self.state.apply(ev, replay))
        return items

    def test_place_and_ship(self):
        self.state.place_now = lambda: "CRU-L1" if self.state.location.get("arrived") == "LOC_RR_S2_L1" else None
        self.feed(LOGIN, QT_SEL.format(ts="2026-12-12T22:10:44.472Z", dest="LOC_RR_S2_L1"))
        self.assertIsNone(self.state.location["arrived"])                 # not there yet
        items = self.feed(QT_ARR.format(ts="2026-12-12T22:11:30.000Z"))
        self.assertEqual(self.state.location["arrived"], "LOC_RR_S2_L1")
        self.assertEqual([i["title"] for i in items], ["Arrived at CRU-L1"])
        self.assertEqual(self.state.current_ship(), {"ship": "MISC Prospector", "class": "MISC_Prospector",
                                                     "since": "2026-12-12T22:10:44.472Z", "confirmed": True})
        self.feed(RELEASE.format(ts="2026-12-12T23:00:00.000Z"))         # left a Pitbull's seat: that's the last ship
        self.assertEqual((self.state.current_ship()["class"], self.state.current_ship()["confirmed"]), ("DRAK_Pitbull", False))
        self.state.new_game_log()
        self.assertIsNone(self.state.current_ship())

    def test_new_game_log_clears_rock_dedup_state(self):
        line = ("<2026-12-12T22:00:00.000Z> [Notice] MineableRock entity 'MineableRock_FPS_Jaclium_small_123456789 ' "
                "Class(MineableRock_FPS_Jaclium_small) nearby")
        self.feed(line)
        self.feed(line)                                          # same entity: deduped by rock_ids
        self.assertEqual(len(self.state.rock_ids), 1)
        self.assertEqual(len(self.state.rock_seen), 1)
        self.assertEqual(next(iter(self.state.rock_seen.values()))["n"], 1)
        self.state.new_game_log()
        self.assertEqual(self.state.rock_ids, set())
        self.assertEqual(self.state.rock_seen, {})
        self.feed(line)                                          # after a reset the same rock counts again
        self.assertEqual(next(iter(self.state.rock_seen.values()))["n"], 1)

    def test_ptu_nickname_replaces_the_live_character(self):
        self.feed(LOGIN, NICK)
        self.assertEqual(self.state.me, {"name": "Me_Pilot", "geid": "100000000002"})

    def test_remote_quality_rock_is_announced_once_and_others_ignored(self):
        stored = []
        self.state.mining_remote = lambda peer, p: (stored.append(p) or dict(p, player=peer)) if p.get("id") not in [s["id"] for s in stored] else None
        now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        rec = {"k": "mine", "id": "x1", "e": "haul", "ts": now, "q": 812, "hq_ore": "Quantainium", "hq_scu": 3.1,
               "scu": 8.0, "place_name": "CRU-L1"}
        self.state.apply_remote("Wingman_A", rec)
        self.state.apply_remote("Wingman_A", rec)                         # a re-send: stored once, said once
        (item,) = self.state.take_pending_items()
        self.assertIn("Wingman_A mined a quality 812 Quantainium rock at CRU-L1", item["title"])
        # what else an SC DataLink member shares is ignored
        self.state.apply_remote("Wingman_A", {"k": "incident", "kind": "death", "how": "Died", "ts": now})
        self.state.apply_remote("Wingman_A", {"k": "intel", "e": "lost", "foe": "Pirate_X", "ts": now, "id": "i1"})
        self.assertEqual(self.state.take_pending_items(), [])
        self.assertEqual(len(stored), 1)

    def test_snapshot_is_small_and_has_no_combat(self):
        self.feed(LOGIN)
        snap = self.state.snapshot()
        for k in ("combat", "servers", "economy", "intel", "clips"):
            self.assertNotIn(k, snap)
        self.assertEqual(snap["me"]["name"], "Me_Pilot")


class GroupTests(unittest.TestCase):
    """Group codes, envelope v2 (what public relays can see), replays, presence - no network involved."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def net(self, me, code="VL-ABCD-EFGH-JKLM-NPQR-STUV", folder=None):
        from app.party import GroupNet
        d = self.root / (folder or me)
        d.mkdir(exist_ok=True)
        got, events = [], []
        n = GroupNet(code, me, d, threading.Event(), lambda s, i: got.append((s, i)),
                     lambda k, h, info: events.append((k, h)), "9.9.9", relay_url="http://127.0.0.1:1")
        n.got, n.events = got, events
        return n

    def test_codes(self):
        from app.party import new_code, normalize_code, valid_code
        c = new_code()
        self.assertTrue(valid_code(c))
        self.assertEqual(len(c), 3 + 5 * 4 + 4)
        self.assertNotEqual(c, new_code())
        self.assertEqual(normalize_code(" vl abcd-efgh jklm npqr stuv "), "VL-ABCD-EFGH-JKLM-NPQR-STUV")
        self.assertTrue(c.startswith("DL-"))                     # the same codes as SC DataLink (one group, both apps)
        self.assertEqual(normalize_code(" dl abcd-efgh jklm npqr stuv "), "DL-ABCD-EFGH-JKLM-NPQR-STUV")
        self.assertEqual(normalize_code("ABCDEFGHJKLMNPQRSTUV"), "DL-ABCD-EFGH-JKLM-NPQR-STUV")  # no prefix -> DL
        self.assertTrue(valid_code(normalize_code("VL-2345-6789-ABCD-EFGH")))   # 4-block codes of earlier versions
        self.assertNotEqual(normalize_code("VL-2345-6789-ABCD-EFGH"), normalize_code("DL-2345-6789-ABCD-EFGH"))
        self.assertFalse(valid_code(normalize_code("mygroup")))                 # weak codes are refused

    def test_invites(self):
        from app.party import make_invite, parse_invite
        code = "VL-ABCD-EFGH-JKLM-NPQR-STUV"
        self.assertEqual(parse_invite(code), (code, ""))                                   # public Nostr group
        self.assertEqual(parse_invite(" vl-abcd-efgh-jklm-npqr-stuv@wss://relay.example.com/ "),
                         (code, "wss://relay.example.com"))                                 # own relay
        self.assertEqual(parse_invite(code + "@203.0.113.7:8787"), (code, "ws://203.0.113.7:8787"))
        self.assertEqual(parse_invite(make_invite(code, "ws://10.0.0.2:8787")), (code, "ws://10.0.0.2:8787"))
        self.assertEqual(parse_invite(make_invite(code, "")), (code, ""))
        # two fields: code + relay address (empty = public relays); a separately typed address wins
        self.assertEqual(parse_invite("DL-2345-6789-ABCD-EFGH-JKLM", ""), ("DL-2345-6789-ABCD-EFGH-JKLM", ""))
        self.assertEqual(parse_invite("dl-2345-6789-abcd-efgh-jklm", " relay.example.com:8787 "),
                         ("DL-2345-6789-ABCD-EFGH-JKLM", "ws://relay.example.com:8787"))
        self.assertEqual(parse_invite(code + "@ws://old.example:1", "wss://new.example"), (code, "wss://new.example"))
        # a whole Discord message pasted into the code field - SC DataLink's invite works the same as ours
        msg = "yo join us tonight -> Join my SC DataLink group - code: DL-2345-6789-ABCD-EFGH-JKLM  relay address: wss://r.example.com"
        self.assertEqual(parse_invite(msg), ("DL-2345-6789-ABCD-EFGH-JKLM", "wss://r.example.com"))
        self.assertIn("SC MineLink", make_invite(code))

    def test_join_with_two_fields_and_leave_clears_the_relay(self):
        from app.core import Companion
        from app.config import Settings
        c = Companion.__new__(Companion)                  # just the group logic: no server, no threads
        c.settings = Settings(self.root / "s.json")
        c.state = type("S", (), {"dirty": False})()
        r = c.group_action("join", "DL-2345-6789-ABCD-EFGH-JKLM", "203.0.113.7:8787")
        self.assertEqual((r["ok"], c.settings.get("group_code"), c.settings.get("relay_url")),
                         (True, "DL-2345-6789-ABCD-EFGH-JKLM", "ws://203.0.113.7:8787"))
        self.assertFalse(c.group_action("join", "DL-2345-6789-ABCD-EFGH-JKLM", "ws://YOUR-PUBLIC-ADDRESS:8787")["ok"])
        self.assertFalse(c.group_action("join", "not a code")["ok"])
        c.group_action("leave")
        self.assertEqual((c.settings.get("group_code"), c.settings.get("relay_url")), ("", ""))
        c.group_action("create")
        self.assertTrue(c.settings.get("group_code").startswith("DL-"))
        self.assertEqual(c.settings.get("relay_url"), "")

    def test_keys_depend_only_on_the_code(self):
        from app.party import GroupKeys
        a, b = GroupKeys("vl-abcd-efgh-jklm-npqr-stuv"), GroupKeys("VL-ABCD-EFGH-JKLM-NPQR-STUV")
        self.assertEqual((a.tag, a.key), (b.tag, b.key))
        self.assertNotEqual(a.tag, GroupKeys("VL-ABCD-EFGH-JKLM-NPQR-STUW").tag)
        self.assertNotIn("ABCD", a.tag.upper())

    def test_envelope_hides_who_is_talking_and_round_trips(self):
        a, b = self.net("Alice_Pilot"), self.net("Bob_Gunner")
        text = a._envelope({"k": "batch", "items": [{"k": "sight", "name": "Pirate_X", "status": "hostile"}]})
        for secret in ("Alice_Pilot", "alice_pilot", a.identity.pub, "Pirate_X"):
            self.assertNotIn(secret, text)                    # relays see only ciphertext
        b._on_text(text)
        self.assertEqual(b.got, [("Alice_Pilot", {"k": "sight", "name": "Pirate_X", "status": "hostile"})])
        b._on_text(text)                                     # the same message again (replay) is ignored
        self.assertEqual(len(b.got), 1)
        c = self.net("Carol", code="VL-ZZZZ-YYYY-XXXX-WWWW-VVVV")
        c._on_text(text)                                     # another group can't read it
        self.assertEqual(c.got, [])

    def test_old_and_forged_messages_are_dropped(self):
        import time as _t
        a, b = self.net("Alice_Pilot"), self.net("Bob_Gunner")
        b._on_text(a._envelope({"k": "sight", "name": "Old"}, now=int(_t.time()) - 3600))
        self.assertEqual(b.got, [])
        # someone in the group posting as Alice with a different key: refused once Alice's key is pinned
        b._on_text(a._envelope({"k": "sight", "name": "Real"}))
        impostor = self.net("Alice_Pilot", folder="impostor")
        b._on_text(impostor._envelope({"k": "sight", "name": "Fake"}))
        self.assertEqual([i["name"] for _, i in b.got], ["Real"])
        self.assertIn(("key_changed", "Alice_Pilot"), b.events)

    def test_hello_marks_member_online(self):
        a, b = self.net("Alice_Pilot"), self.net("Bob_Gunner")
        b._last_hello = __import__("time").time()             # don't schedule the real reply timer in a test
        b._on_text(a._envelope({"k": "hello", "app": "9.9.9"}))              # SC DataLink's hello: no app name
        st = b.status()
        self.assertEqual([(m["handle"], m["online"], m["app"], m["an"]) for m in st["members"]],
                         [("Alice_Pilot", True, "9.9.9", "SC DataLink")])
        b._on_text(a._envelope({"k": "hello", "app": "0.1.0", "an": "SC MineLink"}))
        self.assertEqual(b.status()["members"][0]["an"], "SC MineLink")
        self.assertIn(("member_online", "Alice_Pilot"), b.events)

    def test_nostr_transport_dedupes_and_filters(self):
        import time as _t
        from app import nostr
        got = []
        t = nostr.NostrTransport(["wss://example.invalid"], "a" * 32, got.append, threading.Event())
        sk = bytes(range(1, 33))
        ev = nostr.make_event(sk, nostr.pubkey(sk).hex(), "hello", "a" * 32)
        self.assertTrue(nostr.schnorr_verify(bytes.fromhex(ev["id"]), bytes.fromhex(ev["pubkey"]), bytes.fromhex(ev["sig"])))
        t.incoming(ev)
        t.incoming(ev)                                       # same event from a second relay
        t.incoming(nostr.make_event(sk, nostr.pubkey(sk).hex(), "other tag", "b" * 32))
        t.incoming(nostr.make_event(sk, nostr.pubkey(sk).hex(), "stale", "a" * 32, created_at=int(_t.time()) - 3600))
        self.assertEqual(got, ["hello"])

    def test_relay_rejections_surface_immediately(self):
        import json as _json
        from app import nostr
        changes = []
        t = nostr.NostrTransport(["wss://example.invalid"], "a" * 32, lambda s: None, threading.Event(),
                                 on_change=lambda: changes.append(1))
        conn = t.conns[0]
        conn._handle(_json.dumps(["OK", "ev1", False, "rate-limited: slow down"]))
        self.assertTrue(conn.error.startswith("rejected: rate-limited"))
        self.assertEqual(len(changes), 1)
        conn._handle(_json.dumps(["NOTICE", "subscription ok"]))
        self.assertEqual(conn.error, "subscription ok")
        self.assertEqual(len(changes), 2)
        t.halt()

    def test_relay_transport_stop_path_notifies(self):
        from app.party import RelayTransport
        changes = []
        rt = RelayTransport("https://relay.example", "room", lambda s: None, threading.Event(), "9.9.9",
                            on_change=lambda: changes.append(1))
        rt._halt.set()                                       # already stopped: run() must exit via the silent path
        rt.run()
        self.assertEqual(rt.state, "stopped")
        self.assertEqual(changes, [1])

    def test_bip340_official_vector(self):
        from app import nostr
        sk = (3).to_bytes(32, "big")
        self.assertEqual(nostr.pubkey(sk).hex().upper(), "F9308A019258C31049344F85F89D5229B531C845836F99B08601F113BCE036F9")
        self.assertEqual(nostr.schnorr_sign(bytes(32), sk, bytes(32)).hex().upper(),
                         "E907831F80848D1069A5371B402410364BDF1C5F8307B0084C55F1CE2DCA821525F66A4A85EA8B71E482A74F382D2CE5EBEEE8FDB2172F477DF4900D310536C0")


    def test_compatible_with_datalink_keys(self):
        """The key derivation is SC DataLink's, unchanged: the same code gives the same tag, key and room."""
        from app.party import PROTO, PROTO2, GroupKeys
        self.assertEqual((PROTO, PROTO2), ("verseledger-group-v1", "verseledger-group-v2"))
        import hashlib
        k = GroupKeys("VL-ABCD-EFGH-JKLM-NPQR-STUV")
        self.assertEqual(k.room_v1, hashlib.sha256(b"verseledger-group-v1|room|VL-ABCD-EFGH-JKLM-NPQR-STUV").hexdigest())


class ShareQueueTests(unittest.TestCase):
    def test_bundles_and_rate_limits(self):
        from app.party import FLUSH_EVERY, ShareQueue
        q = ShareQueue(jitter=0)
        t = 1000.0
        rec = lambda i: {"k": "mine", "id": f"r{i}", "e": "haul"}
        self.assertTrue(q.add(rec(1), t))
        self.assertFalse(q.add(rec(1), t))                 # the same record already waiting
        self.assertTrue(q.add(rec(2), t))
        self.assertEqual(len(q.due(t)), 2)                 # bundled into one message
        self.assertEqual(q.due(t + 1), [])                 # nothing waiting -> no message at all
        q.add(rec(3), t + 1)
        self.assertEqual(q.due(t + 1), [])                 # max one message per ~5 s
        self.assertEqual(len(q.due(t + FLUSH_EVERY + 0.1)), 1)

    def test_failed_send_is_requeued_not_dropped(self):
        # P0#2: due() takes the batch out of the queue, so a refused send has to go back in
        # or the records would vanish silently.
        from app.party import FLUSH_EVERY, ShareQueue
        q = ShareQueue(jitter=0)
        t = 1000.0
        rec = lambda i: {"k": "mine", "id": f"r{i}", "e": "haul"}
        q.add(rec(1), t)
        q.add(rec(2), t)
        batch = q.due(t)                                   # the flush took them out
        self.assertEqual(len(batch), 2)
        self.assertEqual(q.pending, [])
        q.restore(batch)                                   # ...the relay said no, put them back
        self.assertEqual(len(q.pending), 2)
        retry = q.due(t + FLUSH_EVERY + 0.1)               # next flush retries them
        self.assertEqual(len(retry), 2)
        self.assertEqual({m["id"] for m in retry}, {"r1", "r2"})

    def test_restore_dedupes_and_caps(self):
        from app.party import PENDING_CAP, ShareQueue
        q = ShareQueue(jitter=0)
        rec = lambda i: {"k": "mine", "id": f"r{i}", "e": "haul"}
        q.add(rec(0), 1000.0)                              # a newer copy already waiting
        q.restore([rec(1), rec(0), rec(2)])
        self.assertEqual([m["id"] for m in q.pending], ["r1", "r2", "r0"])   # r0 not doubled
        q.restore([rec(i) for i in range(10, 10 + PENDING_CAP + 50)])
        self.assertEqual(len(q.pending), PENDING_CAP)     # the queue never grows past the cap

    def test_party_loop_survives_a_disconnected_link(self):
        # 0.1.0 shipped with core.py using PENDING_CAP without importing it: every second the group link wasn't
        # connected, the loop raised NameError (log spam, and the waiting records were never capped).
        import threading
        import time as _time
        from types import SimpleNamespace
        from unittest import mock
        from app import core
        from app.core import Companion
        code = "DL-AAAA-BBBB-CCCC-DDDD-EEEE"
        stop = threading.Event()
        state = SimpleNamespace(me={"name": "Tester"}, mining_resend=False,
                                take_outbox=lambda: [{"k": "mine", "id": f"r{_time.time()}", "e": "haul"}])
        fake = SimpleNamespace(stop_event=stop, state=state, _party_retry=False, party=SimpleNamespace(state="reconnecting"),
                               settings=SimpleNamespace(get=lambda k: {"relay_url": "", "party_share": True}.get(k)),
                               _group_code=lambda: code, _nostr_relays=lambda: ())
        fake._party_url = ("", (), code, "Tester")       # what the loop wants: it keeps the (disconnected) link
        threading.Timer(2.5, stop.set).start()
        with mock.patch.object(core, "PARTY_AVAILABLE", True), mock.patch.object(core.log, "exception") as logged:
            Companion._party_loop(fake)
        logged.assert_not_called()


class UpdaterTests(unittest.TestCase):
    """A local stand-in for GitHub's releases API (and its asset downloads) serves a signed release."""

    def setUp(self):
        import base64, hashlib, http.server, json as _json
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from app import update
        self.update = update
        self.tmp = tempfile.TemporaryDirectory()
        key = Ed25519PrivateKey.generate()
        self.pub = base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw,
                                                                 serialization.PublicFormat.Raw)).decode()
        self.new_exe = b"NEW VERSION EXE BYTES " * 100
        self.manifest = {"app": "SCMineLink", "version": "99.0.0", "sha256": hashlib.sha256(self.new_exe).hexdigest(),
                         "size": len(self.new_exe), "notes": "test", "date": "2026-12-11"}
        self.doc = {"manifest": self.manifest, "sig": base64.b64encode(key.sign(update.canonical(self.manifest))).decode()}
        self.key = key
        self.serve_exe = self.new_exe
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(self):
                if self.path == f"/repos/{update.PUBLIC_REPO}/releases/latest":
                    if outer.no_release:
                        self.send_response(404); self.end_headers(); return
                    body = _json.dumps({"assets": [
                        {"name": "manifest.json", "browser_download_url": outer.url + "/dl/manifest.json"},
                        {"name": outer.exe_name, "browser_download_url": outer.url + "/dl/exe"}]}).encode()
                elif self.path == "/dl/manifest.json":
                    body = _json.dumps(outer.doc).encode()
                elif self.path == "/dl/exe":
                    body = outer.serve_exe
                else:
                    self.send_response(404); self.end_headers(); return
                self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
                self.wfile.write(body)

        self.no_release, self.exe_name = False, "SCMineLink.exe"
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self._api = update.GITHUB_API
        update.GITHUB_API = self.url

    def tearDown(self):
        self.update.GITHUB_API = self._api
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def mk(self):
        return self.update.Updater(Path(self.tmp.name), threading.Event(), public_key=self.pub)

    def test_check_finds_signed_update(self):
        info = self.mk().check()
        self.assertEqual(info["available"]["version"], "99.0.0")
        self.assertEqual(info["status"], "v99.0.0 available")

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_required_update_installs_itself(self):
        import base64, sys as _sys
        m = {**self.manifest, "min_version": "99.0.0"}
        self.doc = {"manifest": m, "sig": base64.b64encode(self.key.sign(self.update.canonical(m))).decode()}
        called = threading.Event()
        old_frozen = getattr(_sys, "frozen", None)
        _sys.frozen = True
        try:
            u = self.update.Updater(Path(self.tmp.name), threading.Event(), public_key=self.pub,
                                    auto_install=called.set)
            info = u.check()
            self.assertTrue(info["required"])
            self.assertTrue(called.wait(2), "required update was not installed automatically")
        finally:
            if old_frozen is None:
                del _sys.frozen
            else:
                _sys.frozen = old_frozen
        # A normal (not required) release only offers itself
        self.doc["manifest"] = self.manifest
        self.doc["sig"] = base64.b64encode(self.key.sign(self.update.canonical(self.manifest))).decode()
        self.assertFalse(self.mk().check()["required"])

    def test_no_release_yet(self):
        self.no_release = True
        self.assertEqual(self.mk().check()["status"], "no public release yet")

    def test_a_datalink_release_is_never_installed(self):
        """Signed by the same key or not, a manifest for another app (SC DataLink, its old name) is refused."""
        import base64
        for app_id, exe in (("SCDataLink", "SCDataLink.exe"), ("VerseLedger", "VerseLedger.exe"), ("SomethingElse", "x.exe")):
            m = {**self.manifest, "app": app_id}
            self.doc = {"manifest": m, "sig": base64.b64encode(self.key.sign(self.update.canonical(m))).decode()}
            self.exe_name = exe
            self.assertIsNone(self.mk().check()["available"], app_id)

    def test_own_key_and_repo(self):
        self.assertEqual(self.update.PUBLIC_REPO, "NoPaycheque/SC-MineLink")
        self.assertNotEqual(self.update.RELEASE_PUBLIC_KEY, "VQI5NqCpFBZdUEtFS7oWLNZ+U0Pnb5rjOwf6/jm2qtc=")   # not DataLink's

    def test_tampered_manifest_refused(self):
        self.doc["manifest"] = {**self.manifest, "sha256": "0" * 64}  # signature no longer matches
        info = self.mk().check()
        self.assertIsNone(info["available"])
        self.assertIn("signature INVALID", info["status"])

    @unittest.skipUnless(os.name == "nt", "Windows only")  # the Linux AppImage doesn't install updates itself
    def test_install_swaps_exe_and_rejects_bad_download(self):
        import sys as _sys
        exe = Path(self.tmp.name) / "SCMineLink.exe"
        exe.write_bytes(b"OLD EXE")
        old_exec, old_frozen = _sys.executable, getattr(_sys, "frozen", None)
        _sys.executable, _sys.frozen = str(exe), True
        try:
            # a download that doesn't match the signed sha256 is refused and the old exe stays
            self.serve_exe = b"EVIL" * 10
            u = self.mk()
            u.check()
            r = u.install(lambda p: None)
            self.assertFalse(r["ok"])
            self.assertEqual(exe.read_bytes(), b"OLD EXE")
            # the real one is installed, the old exe kept as .old.exe, restart callback called
            self.serve_exe = self.new_exe
            restarted = []
            u = self.mk()
            u.check()
            self.assertTrue(u.install(restarted.append)["ok"])
            self.assertEqual(exe.read_bytes(), self.new_exe)
            self.assertEqual(exe.with_suffix(".old.exe").read_bytes(), b"OLD EXE")
            self.assertEqual(restarted, [exe])
        finally:
            _sys.executable = old_exec
            if old_frozen is None:
                del _sys.frozen
            else:
                _sys.frozen = old_frozen

    def test_version_compare(self):
        pv = self.update.parse_version
        self.assertTrue(pv("0.10.0") > pv("0.9.1"))
        self.assertTrue(pv("1.0.0") > pv("0.99.9"))


class WalletTests(unittest.TestCase):
    """Balance / claim fee / landing prices read off the screen (app/wallet.py).
    The OCR texts are what Windows OCR really returned for 4K screenshots of each screen."""

    def test_asop_open_line(self):
        (ev,) = parse("<2026-12-12T16:48:22.935Z> [Notice] <OnRequestFetchVehicles> Fetching player vehicle list [Team_GameServices][ASOP][Entitlement][Insurance]")
        self.assertEqual((ev["type"], ev["ts"]), ("asop_open", "2026-12-12T16:48:22.935Z"))
        self.assertEqual(parse("<2026-12-12T16:48:23.001Z> [Notice] <OnRequestFetchVehicles> Querying location inventory for player [100000000001] at location [1105811199] [Team_GameServices][ASOP][Entitlement][Insurance]"), [])

    def test_parse_balance(self):
        from app.wallet import parse_balance
        self.assertEqual(parse_balance("Ä 1,234,567\nSOMEPLAYER"), 1234567)
        self.assertEqual(parse_balance("Ä 1.229.720"), 1229720)
        self.assertEqual(parse_balance("Ä 400"), 400)
        self.assertIsNone(parse_balance("SOMEPLAYER\nv.2.4.95"))
        self.assertIsNone(parse_balance("— 1 A1 IGU"))

    def test_parse_balance_space_grouped(self):
        # N3: some OCR reads group amounts with spaces (ordinary or non-breaking)
        from app.wallet import parse_balance
        self.assertEqual(parse_balance("Ä 1 234,567"), 1234567)
        self.assertEqual(parse_balance("Ä 1\u00a0234\u00a0567"), 1234567)
        self.assertEqual(parse_balance("Ä 1 234"), 1234)
        self.assertIsNone(parse_balance("Ä 1 23"))     # two digits is not a group: still fails safe

    def test_parse_fee_and_price(self):
        from app.wallet import parse_fee, parse_price
        self.assertEqual(parse_fee("REPLACEMENT FEE: n\n4.8K"), 4800)
        self.assertEqual(parse_fee(". Ä 4.BH"), 4800)
        self.assertEqual(parse_fee("4-BH"), 4800)
        self.assertEqual(parse_fee("REPLACEMENT FEE: ¤ 12,500"), 12500)
        self.assertIsNone(parse_fee("REPLACEMENT FEE:\nAVAILABLE"))
        self.assertEqual((parse_price("AUTO O"), parse_price("AUTO 400"), parse_price("MANUAL")), (0, 400, None))

    def test_find_bar(self):
        from app.wallet import find_bar
        nav = [(t, 900 + 190 * i, 160, 120, 20) for i, t in enumerate(
            ["HOME", "HEALTH", "COMMS", "CONTRACTS", "MAPS", "JOURNAL", "ASSETS", "REP", "WALLET", "LANDING", "VEHICLES"])]
        bar = find_bar([("Ä 1,234,567", 600, 110, 200, 36), ("SOMEPLAYER", 610, 150, 180, 20)] + nav)
        self.assertEqual(bar["balance_text"], "Ä 1,234,567")
        self.assertEqual(bar["handle"][0], "SOMEPLAYER")
        self.assertIsNone(find_bar([("PIT MENU L", 100, 100, 200, 20)]))
        bar = find_bar([("SOMEPLAYER", 610, 150, 180, 20)] + nav)    # balance missed: re-read above the handle
        self.assertIsNone(bar["balance_text"])
        self.assertEqual(bar["handle"][1:3], (610, 150))

    def test_summary_and_ledger(self):
        from app.wallet import WalletLedger
        with tempfile.TemporaryDirectory() as d:
            led = WalletLedger(Path(d) / "wallet.json")
            self.assertTrue(led.add_balance(1234567, "2026-12-12T16:47:30.000Z", "2026-12-12T16:46:50.000Z", True))
            self.assertFalse(led.add_balance(1234567, "2026-12-12T16:47:45.000Z"))   # same value, soon after
            self.assertTrue(led.add_sighting({"kind": "claim_screen", "vehicle": "Crusader Intrepid", "fee": None},
                                             "2026-12-12T16:48:54.000Z"))
            self.assertTrue(led.add_sighting({"kind": "claim_screen", "vehicle": "Crusader Intrepid", "fee": 4800},
                                             "2026-12-12T16:48:56.000Z"))           # same screen, fee read now
            self.assertFalse(led.add_sighting({"kind": "claim_screen", "vehicle": "Crusader Intrepid", "fee": 4800},
                                              "2026-12-12T16:48:58.000Z"))
            self.assertEqual(len(led.sightings), 1)
            led.add_balance(1229720, "2026-12-12T16:52:25.000Z", "2026-12-12T16:52:22.000Z", True)
            again = WalletLedger(Path(d) / "wallet.json")                           # saved to disk
            self.assertEqual([r["value"] for r in again.readings], [1234567, 1229720])
        self.assertEqual(again.latest()["value"], 1229720)


if __name__ == "__main__":
    unittest.main()
