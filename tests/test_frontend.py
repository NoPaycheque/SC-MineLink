"""Structural guard for app/static/app.js (no JS test harness in this repo).

P0#4: the SSE connect() must never run two streams side by side - a stale reconnect timer used to
spawn a second EventSource while the first was still alive - and the build-mismatch auto-reload used
to be able to reload in a loop. These tests pin the invariants that fix in the source text, so a
refactor that drops one of them fails here instead of in a browser.
"""
import unittest
from pathlib import Path

APP_JS = Path(__file__).resolve().parent.parent / "app" / "static" / "app.js"


def _sse_section() -> str:
    """Return the module-level SSE state, connect() and pollHealth() source.

    Extraction starts at the 'let es = null;' declaration (index() raises if it goes missing,
    which is itself the pinned invariant) and ends at applyBootstrap(), the next section.
    """
    src = APP_JS.read_text(encoding="utf-8")
    start = src.index("let es = null;")
    end = src.index("function applyBootstrap")
    return src[start:end]


class ConnectHardeningTests(unittest.TestCase):
    def test_app_js_exists(self):
        self.assertTrue(APP_JS.is_file(), f"missing {APP_JS}")

    def test_stale_spawn_data_is_surfaced(self):
        # R1: a failed mining-data refresh is the only sign a new patch's signatures may be missing
        src = APP_JS.read_text(encoding="utf-8")
        self.assertIn("M.data.stale", src)
        self.assertIn("refresh failed", src)

    def test_stale_stream_closed_before_new_one(self):
        body = _sse_section()
        # connect() must close the previous EventSource before creating a new one.
        self.assertRegex(body, r"if \(es\) \{ es\.close\(\); es = null; \}")
        self.assertRegex(body, r"const stream = new EventSource\(")
        # ...and the module keeps a single reference to the live stream.
        self.assertIn("es = stream;", body)

    def test_generation_token_guards_every_handler(self):
        body = _sse_section()
        self.assertIn("const myGen = ++connGen;", body)
        # Every event callback and the timer chain check the token before acting.
        for event in ("bootstrap", "state", "event"):
            handler = body.split(f'stream.addEventListener("{event}"')[1]
            handler = handler.split("});", 1)[0]
            self.assertIn("myGen !== connGen", handler,
                          f"the '{event}' handler is not generation-guarded")
        self.assertIn("myGen !== connGen", body.split("stream.onerror")[1])

    def test_reconnect_goes_through_health_poll(self):
        body = _sse_section()
        # The dead-stream path no longer calls connect() blind; it polls /api/health first.
        self.assertRegex(body, r"retryTimer = setTimeout\(\(\) => pollHealth\(myGen\), 3000\)")
        self.assertIn('fetch("/api/health"', body)
        # and pollHealth() only reconnects (or re-asks) for its own generation.
        health = body.split("function pollHealth")[1]
        self.assertIn("myGen !== connGen", health)
        self.assertRegex(health, r"if \(ok\) connect\(\);")

    def test_build_mismatch_reload_is_debounced(self):
        body = _sse_section()
        # Reload at most once per page load - a server that keeps reporting another build
        # must not put the tab in a reload loop.
        self.assertIn("let buildReloaded = false;", body)
        self.assertRegex(body, r"if \(!buildReloaded\) \{ buildReloaded = true; location\.reload\(\); \}")

    def test_pending_retry_timer_is_cleared_on_reconnect(self):
        body = _sse_section()
        self.assertIn("clearTimeout(retryTimer);", body)

    def test_static_snapshot_branch_preserved(self):
        body = _sse_section()
        self.assertRegex(body, r'\.has\("static"\)')
        self.assertIn('fetch("/api/bootstrap")', body)


if __name__ == "__main__":
    unittest.main()