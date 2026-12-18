"""Local dashboard server (stdlib only): static files, JSON API and an SSE stream."""
from __future__ import annotations

import json
import mimetypes
import queue
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlparse

from .config import resource_path

if TYPE_CHECKING:
    from .core import Companion

STATIC_DIR = resource_path("app", "static")

MAX_BODY = 64 * 1024   # the dashboard only posts small JSON; an unbounded read is a memory hazard
DISCARD_MAX = 1 << 20  # a refused body up to this size is read off (and dropped) so the client gets the answer
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def static_fingerprint() -> str:
    """A short hash of the dashboard's files. An open tab reloads itself when this changes - not only when the
    version number does (two builds can share a version while testing, and a tab would keep the old page)."""
    import hashlib
    h = hashlib.sha256()
    for name in ("index.html", "app.js", "style.css"):
        try:
            h.update((STATIC_DIR / name).read_bytes())
        except OSError:
            pass
    return h.hexdigest()[:12]


class Broadcaster:
    """Fans SSE messages out to every open dashboard tab (one bounded queue per tab; a tab that falls
    4000 messages behind is dropped and reconnects with a fresh bootstrap)."""

    def __init__(self):
        self._clients: set[queue.Queue] = set()
        self._lock = threading.Lock()

    def add(self) -> queue.Queue:
        q = queue.Queue(maxsize=4000)
        with self._lock:
            self._clients.add(q)
        return q

    def remove(self, q):
        with self._lock:
            self._clients.discard(q)

    @property
    def count(self) -> int:
        return len(self._clients)

    def send(self, kind: str, data) -> None:
        payload = f"event: {kind}\ndata: {json.dumps(data, default=str)}\n\n".encode("utf-8")
        with self._lock:
            dead = []
            for q in self._clients:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self._clients.discard(q)
                try:
                    q.put_nowait(None)
                except queue.Full:
                    pass

    def close_all(self):
        with self._lock:
            for q in self._clients:
                try:
                    q.put_nowait(None)
                except queue.Full:
                    pass
            self._clients.clear()


def make_handler(app: "Companion"):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "SCMineLink"

        def log_message(self, fmt, *args):  # keep the console quiet
            pass

        # ---------------------------------------------------------- helpers
        def _json(self, data, status=200):
            body = json.dumps(data, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _local_host(self) -> bool:
            """DNS-rebinding guard: the server binds 127.0.0.1 only, but a page on an attacker's domain could
            still reach it through the browser if that domain resolved to loopback. Answer only requests
            addressed to a loopback name."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].lower().strip("[]")
            return host in LOOPBACK_HOSTS

        def _same_origin_post(self) -> bool:
            """CSRF guard: any web page can send the browser a "simple" cross-origin POST (a form, or fetch with a
            text/plain body) to 127.0.0.1, and the Host check alone lets it in. The dashboard always posts JSON, and
            a cross-origin JSON POST needs a CORS preflight this server never grants - so only JSON is accepted,
            and a request that says it comes from another origin is refused outright."""
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                return False
            origin = self.headers.get("Origin")
            if origin is None:
                return True                       # not a browser page (tests, curl); browsers send Origin on POST
            host = (urlparse(origin).hostname or "").lower()
            return host in LOOPBACK_HOSTS

        def _body(self) -> dict | None:
            """The JSON body, or None when a 4xx was already sent: Content-Length missing its number, or
            larger than MAX_BODY (the connection is then closed, so no unread body is left on it)."""
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self.close_connection = True
                self.send_error(400, "bad Content-Length")
                return None
            if n > MAX_BODY:
                self._refuse_post(413, "request body too large")
                return None
            if not n:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode("utf-8"))
            except ValueError:
                return {}

        def _static(self, rel: str):
            path = (STATIC_DIR / rel).resolve()
            if STATIC_DIR.resolve() not in path.parents and path != STATIC_DIR.resolve():
                return self.send_error(404)
            if not path.is_file():
                return self.send_error(404)
            body = path.read_bytes()
            ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)

        # ------------------------------------------------------------ routes
        def do_GET(self):
            if not self._local_host():
                return self.send_error(403)
            path = urlparse(self.path).path
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            if path == "/favicon.ico":                      # browsers ask here on their own
                return self._static("favicon.ico")
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path == "/events":
                return self._sse()
            if path == "/api/health":
                return self._json(app.health())
            if path == "/api/bootstrap":
                return self._json(app.bootstrap())
            if path == "/api/installs":
                return self._json(app.installs_info())
            if path == "/api/browsers":
                return self._json(app.browsers_info())
            if path == "/api/mining_csv":
                data = app.mining_csv().encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="mining-tally.csv"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return None
            if path == "/api/mining_places":
                return self._json(app.mining_places())
            if path == "/api/mining_find":                 # ?ore=Quantainium (Raw)&group=Ship Mining
                return self._json(app.mining_find(q.get("ore", ""), q.get("group", "")))
            if path == "/api/mining_decode":               # ?sig=8000&place=cru-l1
                return self._json(app.mining_decode(q.get("sig", ""), q.get("place", "")))
            self.send_error(404)

        def _refuse_post(self, code: int, message: str | None = None):
            """Refuse a POST. The body (up to DISCARD_MAX) is read off and thrown away first, in chunks: closing
            a socket with unread data makes Windows reset the connection, and the client may then never see
            the answer."""
            try:
                left = int(self.headers.get("Content-Length") or 0)
                if 0 < left <= DISCARD_MAX:
                    while left > 0:
                        chunk = self.rfile.read(min(left, 1 << 16))
                        if not chunk:
                            break
                        left -= len(chunk)
            except (ValueError, OSError):
                pass
            self.close_connection = True
            return self.send_error(code, message)

        def do_POST(self):
            if not self._local_host() or not self._same_origin_post():
                return self._refuse_post(403)
            path = urlparse(self.path).path
            body = self._body()
            if body is None:
                return None
            if path == "/api/settings":
                return self._json(app.update_settings(body))
            if path == "/api/mining_tally":
                return self._json(app.mining_tally(str(body.get("action", ""))))
            if path == "/api/open_dashboard":
                return self._json(app.open_dashboard())
            if path == "/api/version":
                return self._json(app.switch_version(str(body.get("version", ""))))
            if path == "/api/update_check":
                return self._json(app.update_check())
            if path == "/api/update_install":
                return self._json(app.update_install())
            if path == "/api/group":
                return self._json(app.group_action(str(body.get("action", "")), str(body.get("code") or ""),
                                                   str(body.get("relay") or "")))
            if path == "/api/party_forget":
                return self._json(app.party_forget(str(body.get("handle", ""))))
            if path == "/api/open_folder":
                return self._json(app.open_folder(str(body.get("which", "data"))))
            self.send_error(404)

        def _sse(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            q = app.broadcaster.add()
            try:
                # retry: tells the browser to reconnect every 2 s if SC MineLink goes away - so a tab left open
                # comes back quickly when the app starts again (and the app then doesn't open a second tab)
                first = f"retry: 2000\nevent: bootstrap\ndata: {json.dumps(app.bootstrap(), default=str)}\n\n"
                self.wfile.write(first.encode("utf-8"))
                self.wfile.flush()
                while not app.stop_event.is_set():
                    try:
                        msg = q.get(timeout=15)
                    except queue.Empty:
                        msg = b": ping\n\n"
                    if msg is None:
                        break
                    self.wfile.write(msg)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                app.broadcaster.remove(q)
                self.close_connection = True

    return Handler


class _ExclusiveHTTPServer(ThreadingHTTPServer):
    """http.server sets SO_REUSEADDR, and on Windows that lets a second process bind a port that is already in
    use - two copies of the app would then share 3980 and the browser would reach either one. Bind exclusively,
    so a port in use fails and the next one is tried."""
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):   # Windows
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class DashboardServer:
    """Local-only HTTP server (127.0.0.1). Takes the first free port from `port` to port+9, so a second
    copy of the app silently lands on the next port. Routes: make_handler / docs/dashboard.md."""

    def __init__(self, app: "Companion", port: int):
        self.app = app
        self.httpd = None
        self.port = None
        last_err = None
        for p in range(port, port + 10):
            try:
                self.httpd = _ExclusiveHTTPServer(("127.0.0.1", p), make_handler(app))
                self.httpd.daemon_threads = True
                self.port = p
                break
            except OSError as e:
                last_err = e
        if self.httpd is None:
            raise OSError(f"No free port in {port}-{port + 9}: {last_err}")
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.3},
                                       name="DashboardServer", daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def start(self):
        self.thread.start()

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
