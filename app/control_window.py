"""Small Tk control window. Closing it shuts the whole program down."""
from __future__ import annotations

import json
import threading
import tkinter as tk
import urllib.request
from tkinter import messagebox, ttk

from . import APP_NAME, __version__, browsers
from .config import resource_path


def open_url(url: str, browser: str = ""):
    """Open the dashboard in the browser picked in Settings (or the default one). See browsers.py."""
    browsers.open_url(url, browser)


# The SC DataLink family palette (branding/ and the dashboard's style.css)
BG, PANEL, FG, MUTED = "#0A0F14", "#111C26", "#E8F3FA", "#8FAEC4"
GOOD, WARN, BAD, ACCENT = "#2BD67B", "#FFC23D", "#FF4D5E", "#26C6FF"
ORANGE, ON_ACCENT, BTN, BTN_HOVER, FIELD = "#FF9E1B", "#06121A", "#1D3344", "#29465C", "#152230"

# Text wraps at these widths so the window stays narrow: long statuses grow downwards, not sideways. In points
# ("p"), not pixels, so they scale with the fonts on high-DPI screens (the app is DPI-aware).
PANEL_WRAP = "210p"       # text across a whole panel
VAL_WRAP = 140            # points: a status value next to its label


class ControlWindow:
    """The Tk window (main thread). Shows health, the group link and updates, and remembers its position.
    refresh() runs every second: it renders Companion.health() and closes the app when quit_requested is set
    (after an update or auto-close). Closing it (quit) calls on_quit, which stops the whole app."""

    def __init__(self, app, on_quit):
        self.app = app
        self.on_quit = on_quit
        self.server_ok = None
        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} {__version__}")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        try:   # window + taskbar icon (the exe itself carries the same icon)
            self.root.iconbitmap(default=str(resource_path("app", "static", "favicon.ico")))
        except tk.TclError:
            pass

        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("A.TButton", background=ACCENT, foreground=ON_ACCENT, borderwidth=0,
                        font=("Segoe UI Semibold", 11), padding=(14, 8))
        style.map("A.TButton", background=[("active", "#7CE2FF")])
        style.configure("B.TButton", background=BTN, foreground=FG, borderwidth=0,
                        font=("Segoe UI", 10), padding=(10, 6))
        style.map("B.TButton", background=[("active", BTN_HOVER)], foreground=[("disabled", MUTED)])

        wrap = tk.Frame(self.root, bg=BG, padx=16, pady=14)
        wrap.pack(fill="both", expand=True)
        head = tk.Frame(wrap, bg=BG)
        head.pack(anchor="w")
        try:
            self._logo = tk.PhotoImage(file=str(resource_path("app", "static", "icon-32.png")))
            tk.Label(head, image=self._logo, bg=BG).pack(side="left", padx=(0, 8))
        except tk.TclError:
            pass
        tk.Label(head, text="SC", bg=BG, fg=ACCENT, font=("Segoe UI Black", 15)).pack(side="left")
        tk.Label(head, text="MINELINK", bg=BG, fg=FG, font=("Segoe UI Black", 15)).pack(side="left", padx=(4, 0))
        tk.Frame(wrap, bg=ORANGE, height=2, width=60).pack(anchor="w", pady=(2, 0))   # the banner's accent line
        tk.Label(wrap, text="Closing this window stops everything.", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 10))

        # --- where you mine, big and first
        top = tk.Frame(wrap, bg=PANEL, padx=12, pady=10)
        top.pack(fill="x", pady=(0, 10))
        tk.Label(top, text="MINING AT", bg=PANEL, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.place = tk.Label(top, text="unknown", bg=PANEL, fg=FG, font=("Segoe UI Semibold", 18),
                              wraplength=PANEL_WRAP, justify="left")
        self.place.pack(anchor="w")
        self.place_sub = tk.Label(top, text="", bg=PANEL, fg=MUTED, font=("Segoe UI", 10), justify="left",
                                  wraplength=PANEL_WRAP)
        self.place_sub.pack(anchor="w")

        panel = tk.Frame(wrap, bg=PANEL, padx=12, pady=10)
        panel.pack(fill="x")
        self.rows = {}
        self._shown = {}
        for key, label in [("server", "Dashboard"), ("game", "Star Citizen"), ("player", "Player"),
                           ("mining", "Screen reading"), ("balance", "Balance"), ("stats", "Game.log read"),
                           ("clients", "Browser tabs")]:
            r = tk.Frame(panel, bg=PANEL)
            r.pack(fill="x", pady=2)
            dot = tk.Label(r, text="●", bg=PANEL, fg=MUTED, font=("Segoe UI", 10))
            dot.pack(side="left")
            tk.Label(r, text=label, bg=PANEL, fg=MUTED, width=13, anchor="w",
                     font=("Segoe UI", 9)).pack(side="left", padx=(4, 0))
            val = tk.Label(r, text="-", bg=PANEL, fg=FG, anchor="w", font=("Segoe UI", 9),
                           wraplength=f"{VAL_WRAP - (45 if key == 'server' else 0)}p",
                           justify="left")
            if key == "server":   # open the dashboard right from its address
                ttk.Button(r, text="Open", style="B.TButton", width=6,
                           command=self.open_dashboard).pack(side="right")
            val.pack(side="left", fill="x")
            self.rows[key] = (dot, val)

        # --- group: create / join / copy the code
        grp = tk.Frame(wrap, bg=PANEL, padx=12, pady=8)
        grp.pack(fill="x", pady=(10, 0))
        # Title, then the status (wrapped), then the buttons: stacked, so the window stays narrow.
        tk.Label(grp, text="Group", bg=PANEL, fg=FG, font=("Segoe UI Semibold", 10)).pack(anchor="w")
        self.grp_status = tk.Label(grp, text="", bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=PANEL_WRAP,
                                   justify="left", anchor="w")
        self.grp_status.pack(anchor="w", fill="x")
        self.grp_btns = tk.Frame(grp, bg=PANEL)
        self.grp_btns.pack(anchor="w", pady=(6, 0))
        self._grp_mode = None

        # --- updates
        up = tk.Frame(wrap, bg=PANEL, padx=12, pady=8)
        up.pack(fill="x", pady=(10, 0))
        tk.Label(up, text="Updates", bg=PANEL, fg=FG, font=("Segoe UI Semibold", 10)).pack(anchor="w")
        self.up_status = tk.Label(up, text="", bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=PANEL_WRAP,
                                  justify="left", anchor="w")
        self.up_status.pack(anchor="w", fill="x")
        self.up_btn = ttk.Button(up, text="Update now", style="A.TButton", command=self.install_update)

        btns = tk.Frame(wrap, bg=BG, pady=12)
        btns.pack(fill="x")
        ttk.Button(btns, text="Data folder", style="B.TButton",
                   command=lambda: self.app.open_folder("data")).pack(side="left", expand=True, fill="x")
        ttk.Button(btns, text="Quit", style="B.TButton", command=self.quit).pack(side="left", expand=True,
                                                                                fill="x", padx=(6, 0))
        self.root.after(300, self.refresh)
        self.root.after(500, self._health_loop)

    def _set(self, key, text, color=MUTED):
        if self._shown.get(key) == (text, color):
            return   # unchanged: don't make Tk redraw the label every second
        self._shown[key] = (text, color)
        dot, val = self.rows[key]
        dot.configure(fg=color)
        val.configure(text=text)

    def open_dashboard(self):
        n = self.app.broadcaster.count
        if n and not messagebox.askyesno(
                APP_NAME, f"The dashboard is already open in {n} browser tab{'s' if n > 1 else ''}.\n\n"
                          "Open another tab anyway?", parent=self.root):
            return
        open_url(self.app.server.url, self.app.settings.get("browser") or "")

    # ------------------------------------------------------------------ group
    def _render_group(self, p: dict):
        code = self.app.settings.get("group_code") or ""
        stopped = str(p.get("connection") or "").startswith("stopped")
        mode = "stopped" if code and stopped else "in" if code else "out"
        if mode != self._grp_mode:          # rebuild the buttons only when the situation changes
            self._grp_mode = mode
            for w in self.grp_btns.winfo_children():
                w.destroy()
            buttons = ([("Retry", self.retry_group), ("Join…", self.join_group)] if mode == "stopped"
                       else [("Copy invite", self.copy_group_code), ("Manage…", self.open_group_tab)] if code
                       else [("Create group", self.create_group), ("Join…", self.join_group)])
            for i, (text, cmd) in enumerate(buttons):
                ttk.Button(self.grp_btns, text=text, style="B.TButton", command=cmd).pack(side="left",
                                                                                          padx=(6 if i else 0, 0))
        if not code:
            text, color = "not in a group - only your own mining counts", MUTED
        elif p.get("state") == "on":
            ok = p.get("connection") == "connected"
            text = f"{p.get('connection')} · {p.get('online', 0)} online" if ok else p.get("connection", "")
            color = GOOD if ok else BAD if stopped else WARN
        else:
            text, color = p.get("state", ""), WARN
        if self.grp_status.cget("text") != text:
            self.grp_status.configure(text=text, fg=color)

    def create_group(self):
        r = self.app.group_action("create")
        if r.get("ok"):
            self._copy(r["invite"])
            messagebox.showinfo(APP_NAME, f"Your group code:\n\n{r['code']}\n\nAn invite with it is copied - paste it "
                                "to your crew (Discord etc.). They click 'Join…' and enter the code; the relay address "
                                "stays empty. It works in SC DataLink too.", parent=self.root)

    def join_group(self):
        """Small dialog: Group code + Relay address (empty unless the group runs its own relay server)."""
        d = tk.Toplevel(self.root, bg=BG, padx=16, pady=14)
        d.title("Join a group")
        d.resizable(False, False)
        d.transient(self.root)
        fields = {}
        for i, (key, label, hint) in enumerate([("code", "Group code", "DL-XXXX-XXXX-XXXX-XXXX-XXXX (SC DataLink codes work)"),
                                                ("relay", "Relay address", "leave empty - only for a self-hosted relay")]):
            tk.Label(d, text=label, bg=BG, fg=FG, font=("Segoe UI", 9)).grid(row=i * 2, column=0, sticky="w")
            e = tk.Entry(d, bg=FIELD, fg=FG, insertbackground=FG, relief="flat", font=("Segoe UI", 10), width=36)
            e.grid(row=i * 2, column=1, sticky="we", padx=(8, 0), pady=(0, 2), ipady=4)
            tk.Label(d, text=hint, bg=BG, fg=MUTED, font=("Segoe UI", 8)).grid(row=i * 2 + 1, column=1, sticky="w",
                                                                              padx=(8, 0), pady=(0, 6))
            fields[key] = e
        err = tk.Label(d, text="", bg=BG, fg=BAD, font=("Segoe UI", 9), wraplength=360, justify="left")
        err.grid(row=4, column=0, columnspan=2, sticky="w")

        def join(_=None):
            r = self.app.group_action("join", fields["code"].get(), fields["relay"].get())
            if r.get("ok"):
                d.destroy()
            else:
                err.configure(text=r.get("error", "Couldn't join."))

        row = tk.Frame(d, bg=BG)
        row.grid(row=5, column=0, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(row, text="Cancel", style="B.TButton", command=d.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(row, text="Join", style="A.TButton", command=join).pack(side="right")
        d.bind("<Return>", join)
        d.bind("<Escape>", lambda e: d.destroy())
        fields["code"].focus_set()
        d.grab_set()

    def retry_group(self):
        self.app.group_action("retry")
        self.grp_status.configure(text="reconnecting…", fg=WARN)

    def copy_group_code(self):
        self._copy(self.app.group_invite())
        self.grp_status.configure(text="invite copied - send it to your crew", fg=GOOD)

    def _copy(self, text: str):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def open_group_tab(self):
        open_url(self.app.server.url + "#group", self.app.settings.get("browser") or "")

    # ---------------------------------------------------------------- updates
    def install_update(self):
        self.up_btn.state(["disabled"])
        threading.Thread(target=self.app.update_install, name="UpdateInstall", daemon=True).start()

    def _render_update(self, u: dict):
        av = u.get("available")
        if av and u.get("can_install") and not u.get("busy"):
            self.up_status.configure(text=f"v{av['version']} available", fg=GOOD)
            if not self.up_btn.winfo_ismapped():
                self.up_btn.pack(anchor="w", pady=(6, 0))
                self.up_btn.state(["!disabled"])
        else:
            self.up_status.configure(text=u.get("status", ""), fg=WARN if u.get("busy") else MUTED)
            if self.up_btn.winfo_ismapped() and not u.get("busy"):
                self.up_btn.pack_forget()
        if self.app.quit_requested and not getattr(self, "_quitting", False):  # new version started - close this one
            self._quitting = True
            self.root.after(200, self.quit)

    # ---------------------------------------------------------------- refresh
    def _health_loop(self):
        """Real health check: ask the server over HTTP from a worker thread."""
        def probe():
            try:
                with urllib.request.urlopen(self.app.server.url + "api/health", timeout=2) as r:
                    self.server_ok = json.loads(r.read()).get("ok", False)
            except Exception:
                self.server_ok = False
        threading.Thread(target=probe, daemon=True).start()
        self.root.after(3000, self._health_loop)

    def refresh(self):
        try:
            h = self.app.health()
            if self.server_ok is None:
                self._set("server", f"starting... {h['url']}", WARN)
            elif self.server_ok:
                self._set("server", f"OK  {h['url']}", GOOD)
            else:
                self._set("server", f"NOT RESPONDING  {h['url']}", BAD)
            g = h["game"] or {}
            if h["game_running"]:
                extra = f"  CPU {g.get('cpu', '?')}%  RAM {g.get('ram_mb', 0) / 1024:.1f} GB" if g.get("ram_mb") else ""
                self._set("game", "running" + extra, GOOD)
            else:
                left = h.get("auto_close_in")
                self._set("game", "not running" + (f"  ·  {APP_NAME} closes in {max(0, int(left // 60))} min"
                                                   if left is not None else ""), MUTED)
            log_on = h.get("log_read", True)
            self._set("player", h["player"] or ("-" if log_on else "set your handle in Settings"),
                      ACCENT if h["player"] else MUTED)
            st = h.get("mining") or "-"
            self._set("mining", st, GOOD if st.startswith(("reading", "watching", "saw", "read")) else
                      MUTED if st in ("off", "idle") else WARN)
            bal = h.get("balance")
            self._set("balance", f"{bal:,} aUEC" if bal is not None else "not read yet (open your mobiGlas)",
                      ACCENT if bal is not None else MUTED)
            if log_on:
                self._set("stats", f"{h['lines']:,} lines  ·  {h['events']:,} useful", ACCENT)
            else:
                self._set("stats", "off - screen reading only", MUTED)
            self._set("clients", str(h["clients"]), GOOD if h["clients"] else MUTED)
            place = h.get("place")
            if self.place.cget("text") != (place or "unknown"):
                self.place.configure(text=place or "unknown", fg=FG if place else MUTED)
            if log_on:
                sub = f"ship: {h['ship']}" if h.get("ship") else "ship: not known yet"
                sub += "" if place else "\nquantum somewhere, or pick the place on the Mining tab"
            else:
                sub = "Game.log off: pick the place on the Mining tab"
            if self.place_sub.cget("text") != sub:
                self.place_sub.configure(text=sub)
            self._render_update(h.get("update") or {})
            self._render_group(h.get("party") or {})
        except Exception as e:  # keep the window alive no matter what
            self._set("server", f"error: {e}", BAD)
        self.root.after(1000, self.refresh)

    def quit(self):
        try:
            self._save_position()
            self.root.destroy()
        finally:
            self.on_quit()

    # --------------------------------------------------- remember where the window was
    def _save_position(self):
        """Remember the window's spot so it reopens there (after an update, too - the new version only starts
        once this one has closed)."""
        try:
            if self.root.state() == "normal":
                self.app.settings.update({"window_pos": [self.root.winfo_x(), self.root.winfo_y()]})
        except Exception:
            pass

    def _restore_position(self):
        pos = self.app.settings.get("window_pos")
        if not (isinstance(pos, list) and len(pos) == 2 and all(isinstance(v, int) for v in pos)):
            return
        x, y = pos
        try:  # only if that spot is still on a connected monitor (e.g. not after unplugging one)
            import ctypes
            from ctypes import wintypes
            pt = wintypes.POINT(x + 40, y + 20)
            if not ctypes.windll.user32.MonitorFromPoint(pt, 0):   # MONITOR_DEFAULTTONULL
                return
        except Exception:
            pass
        self.root.geometry(f"+{x}+{y}")

    def run(self):
        self._restore_position()
        self.root.mainloop()
