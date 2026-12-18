"""DashboardServer routes and the loopback hardening: the Host must be a loopback name (DNS-rebinding
guard), POST bodies are capped, static files can't escape app/static, and /events is a real SSE stream."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.config import Settings
from app.core import Companion
from app.server import Broadcaster, DashboardServer, MAX_BODY


class FakeApp:
    """The bits of Companion the HTTP handler touches: records what was asked, answers with canned data."""

    def __init__(self):
        self.broadcaster = Broadcaster()
        self.stop_event = threading.Event()
        self.calls: list[tuple] = []

    def _record(self, name, *args):
        self.calls.append((name,) + args)
        return {"ok": True}

    def health(self):
        return {"ok": True}

    def bootstrap(self):
        return {"state": {"me": {"name": "Tester"}}, "build": "test"}

    def installs_info(self):
        return {"active": None, "installs": []}

    def browsers_info(self):
        return {"browsers": []}

    def mining_csv(self):
        return "ore,rocks\n"

    def mining_places(self):
        return {"places": []}

    def mining_find(self, ore, group):
        return self._record("mining_find", ore, group) | {"rows": []}

    def mining_decode(self, sig, place):
        return self._record("mining_decode", sig, place) | {"rows": []}

    def update_settings(self, body):
        return self._record("update_settings", body)

    def mining_tally(self, action):
        return self._record("mining_tally", action)

    def open_dashboard(self):
        return self._record("open_dashboard")

    def switch_version(self, version):
        return self._record("switch_version", version)

    def update_check(self):
        return self._record("update_check")

    def update_install(self):
        return self._record("update_install")

    def group_action(self, action, code, relay):
        return self._record("group", action, code, relay)

    def party_forget(self, handle):
        return self._record("party_forget", handle)

    def open_folder(self, which):
        return self._record("open_folder", which)


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = FakeApp()
        cls.server = DashboardServer(cls.app, 45987)     # a port nothing else uses; the server takes the first free one
        cls.server.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def request(self, method, path, body=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        try:
            headers = {} if host is None else {"Host": host}
            data = None
            if body is not None:
                data = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=data, headers=headers)
            r = conn.getresponse()
            return r.status, r.read(), dict(r.getheaders())
        finally:
            conn.close()

    # ------------------------------------------------------------ loopback guard
    def test_loopback_host_is_served(self):
        self.assertEqual(self.request("GET", "/api/health")[0], 200)

    def test_foreign_host_is_refused(self):
        # DNS rebinding: a page on evil.example could otherwise reach the loopback port through the browser
        for host in ("evil.example", "evil.example:45987", "127.0.0.2:45987"):
            self.assertEqual(self.request("GET", "/api/health", host=host)[0], 403, host)
            self.assertEqual(self.request("POST", "/api/settings", body={}, host=host)[0], 403, host)

    def test_localhost_and_ipv6_hosts_are_served(self):
        self.assertEqual(self.request("GET", "/api/health", host="localhost:1234")[0], 200)
        self.assertEqual(self.request("GET", "/api/health", host="[::1]:1234")[0], 200)

    # ------------------------------------------------------------ port
    def test_a_second_copy_takes_the_next_port(self):
        # Windows' SO_REUSEADDR used to let a second server bind the same port as the first
        other = DashboardServer(FakeApp(), self.server.port)
        try:
            self.assertNotEqual(other.port, self.server.port)
        finally:
            other.httpd.server_close()

    # ------------------------------------------------------------ CSRF guard
    def raw_post(self, path, data: bytes, headers: dict):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        try:
            conn.request("POST", path, body=data, headers=headers)
            r = conn.getresponse()
            r.read()
            return r.status
        finally:
            conn.close()

    def test_cross_site_simple_post_is_refused(self):
        # what a foreign page can send without a CORS preflight: a form or text/plain body
        before = len(self.app.calls)
        body = json.dumps({"action": "join", "code": "DL-AAAA-BBBB-CCCC-DDDD-EEEE"}).encode()
        for ctype in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x"):
            self.assertEqual(self.raw_post("/api/group", body, {"Content-Type": ctype}), 403, ctype)
        self.assertEqual(self.raw_post("/api/group", body, {}), 403)
        # JSON with a foreign Origin (only possible after a preflight we never grant, but refuse it anyway)
        self.assertEqual(self.raw_post("/api/group", body, {"Content-Type": "application/json",
                                                            "Origin": "https://evil.example"}), 403)
        self.assertEqual(len(self.app.calls), before)       # nothing reached the app

    def test_dashboard_post_is_accepted(self):
        status = self.raw_post("/api/mining_tally", b'{"action": "reset"}',
                               {"Content-Type": "application/json; charset=utf-8",
                                "Origin": f"http://127.0.0.1:{self.server.port}"})
        self.assertEqual(status, 200)

    # ------------------------------------------------------------ POST body cap
    def test_oversized_body_is_refused(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        try:
            conn.putrequest("POST", "/api/settings")
            conn.putheader("Content-Length", str(MAX_BODY + 1))
            conn.putheader("Content-Type", "application/json")
            conn.endheaders()
            conn.send(b"x" * (MAX_BODY + 1))          # the server drops it (never keeps it) and answers 413
            r = conn.getresponse()
            self.assertEqual(r.status, 413)
            r.read()
        finally:
            conn.close()
        # the server survived and still serves
        self.assertEqual(self.request("GET", "/api/health")[0], 200)

    # ------------------------------------------------------------ routing
    def test_routes_reach_the_app(self):
        status, body, _ = self.request("POST", "/api/group", body={"action": "join", "code": "DL-XXXX", "relay": ""})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"ok": True})
        self.assertIn(("group", "join", "DL-XXXX", ""), self.app.calls)
        self.assertEqual(self.request("POST", "/api/unknown_route", body={})[0], 404)
        self.assertEqual(self.request("GET", "/api/unknown")[0], 404)

    def test_static_files_and_traversal(self):
        self.assertEqual(self.request("GET", "/")[0], 200)
        self.assertEqual(self.request("GET", "/static/style.css")[0], 200)
        for path in ("/static/../core.py", "/static/..%2Fcore.py", "/static/....//....//core.py"):
            self.assertEqual(self.request("GET", path)[0], 404, path)   # no escaping app/static

    def test_sse_stream_starts_with_bootstrap(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        try:
            conn.request("GET", "/events")
            r = conn.getresponse()
            self.assertEqual(r.status, 200)
            self.assertTrue(r.getheader("Content-Type").startswith("text/event-stream"))
            head = r.read1(512).decode("utf-8", "replace")   # read1: whatever has arrived, don't block for 512 bytes
            self.assertIn("event: bootstrap", head)
            self.assertIn("retry: 2000", head)
        finally:
            conn.close()


class SettingsWhitelistTests(unittest.TestCase):
    """POST /api/settings only ever keeps keys in DEFAULT_SETTINGS, clamps numbers, and validates shapes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        c = SimpleNamespace(settings=Settings(Path(self.tmp.name) / "settings.json"),
                            state=SimpleNamespace(dirty=False), mining_data=None, log_override=None)
        c.update_settings = lambda changes: Companion.update_settings(c, changes)
        self.c = c

    def test_unknown_keys_are_dropped_and_numbers_clamped(self):
        self.c.update_settings({"bogus_key": 1, "alert_sound": True, "auto_close_minutes": 99999,
                                "mining_hq_quality": -5, "port": "not a number"})
        v = self.c.settings.values
        self.assertNotIn("bogus_key", v)
        self.assertTrue(v["alert_sound"])
        self.assertEqual(v["auto_close_minutes"], 1440)      # clamped to its maximum
        self.assertEqual(v["mining_hq_quality"], 0)          # clamped to its minimum
        # "port": not an int -> dropped, the default stays
        self.assertEqual(v["port"], Settings(Path(self.tmp.name) / "settings.json").values["port"])


if __name__ == "__main__":
    unittest.main()