"""Entry point. One process: control window + log reader + local dashboard server.
When the control window closes, everything stops (no background leftovers)."""
from __future__ import annotations

import logging
import os
import sys
import threading
import time

from .config import data_dir

REUSE_TAB_WAIT = 6.0  # s - how long to wait for an already-open dashboard tab to reconnect


def _setup_logging():
    log_path = data_dir() / "app.log"
    try:   # keep the previous run's log: after a problem the app is usually restarted, which would overwrite it
        if log_path.exists():
            log_path.replace(log_path.with_name("app.prev.log"))
    except OSError:
        # Another copy is running and holds app.log open (Windows won't move it): write our own log instead
        # of emptying that copy's.
        log_path = log_path.with_name("app.2.log")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_path, mode="w", encoding="utf-8")]
        + ([logging.StreamHandler()] if sys.stderr else []),
    )


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if "--wait-pid" in argv:  # started by the updater: let the old version finish closing first -
        from .update import wait_for_pid  # before anything opens (or moves) the data folder
        try:
            wait_for_pid(int(argv[argv.index("--wait-pid") + 1]))
        except (ValueError, IndexError):
            pass
    _setup_logging()
    from .control_window import ControlWindow
    from .core import Companion
    log_override = None
    if "--log" in argv:
        i = argv.index("--log")
        log_override = argv[i + 1] if i + 1 < len(argv) else None
    try:
        app = Companion(log_override)
    except OSError as e:
        import tkinter.messagebox as mb
        mb.showerror("SC MineLink", f"Could not start the dashboard server:\n{e}")
        return 1
    app.start()

    def shutdown():
        app.stop()
        # Hard guarantee: no lingering threads keep the process alive.
        threading.Timer(2.0, lambda: os._exit(0)).start()

    win = ControlWindow(app, shutdown)
    if "--no-browser" not in argv:
        from .control_window import open_url
        started = time.time()

        def open_unless_already_open():
            # A dashboard tab left open from last time reconnects by itself within a few seconds.
            # Only open a new tab if none has come back.
            if app.broadcaster.count:
                logging.getLogger("scminelink").info("dashboard tab already open - not opening another")
                return
            if time.time() - started < REUSE_TAB_WAIT:
                win.root.after(500, open_unless_already_open)
            else:
                logging.getLogger("scminelink").info("no dashboard tab reconnected - opening one")
                open_url(app.server.url, app.settings.get("browser") or "")
        win.root.after(500, open_unless_already_open)
    try:
        win.run()
    except KeyboardInterrupt:
        pass
    finally:
        app.stop()
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
