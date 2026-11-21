#!/usr/bin/env python3
"""TVTune - a desktop control panel for Philips Android TV 11 (4K, A1 SoC).

Connects to the TV over network ADB and lets you tune it live: animation speed,
tracker-blocking DNS, bloatware removal / restore, home-screen launcher, plus a
live screen preview and an on-screen remote. No root, nothing flashed; every
change can be undone from inside the app.

Only the Python standard library is used (tkinter), so it runs anywhere Python 3.8+
runs and packages cleanly with PyInstaller.
"""
from __future__ import annotations

import base64
import os
import platform
import queue
import re
import shutil
import stat
import subprocess
import sys
import threading
import traceback
import urllib.request
import zipfile
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

APP_NAME = "TVTune"
APP_VERSION = "1.0.0"
HOME_DIR = Path.home() / ".tvtune"
STOCK_HOME = "com.google.android.tvlauncher"


def resource(rel: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / rel


# --------------------------------------------------------------------------- data

def read_list(name: str) -> list[str]:
    path = resource(f"lists/{name}.txt")
    out = []
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                out.append(line)
    return out


LISTS = {name: read_list(name) for name in ("bloat", "trackers", "optional")}

# Never removable from the app: removing these can stop the TV from booting.
HARD_PROTECTED = {
    "android", "com.android.systemui", "com.android.shell", "com.android.settings",
    "com.android.tv.settings", "com.android.providers.settings", "com.android.providers.media",
    "com.android.providers.downloads", "com.android.providers.tv", "com.android.packageinstaller",
    "com.google.android.packageinstaller", "com.android.permissioncontroller",
    "com.google.android.permissioncontroller", "com.google.android.gsf", "com.android.vending",
    "com.google.android.tungsten.setupwraith", "com.android.externalstorage",
    "com.android.bluetooth", "com.google.android.leanback.ime", "com.android.inputmethod.latin",
    "com.android.webview", "com.google.android.webview", "com.android.phone",
}
HARD_PROTECTED_PREFIX = ("com.google.android.gms", "com.android.networkstack",
                         "com.google.android.networkstack", "com.android.wifi",
                         "com.google.android.ext.services", "com.android.server")
# Removable only after an explicit warning: TV hardware features live here.
VENDOR_PREFIX = ("org.droidtv", "com.tpvision", "com.philips")

DNS_PRESETS = [
    ("Off", "off", ""),
    ("Automatic (router / ISP)", "opportunistic", ""),
    ("AdGuard: blocks ads + trackers", "hostname", "dns.adguard-dns.com"),
    ("Mullvad: blocks ads + trackers", "hostname", "adblock.dns.mullvad.net"),
    ("Cloudflare: malware only", "hostname", "security.cloudflare-dns.com"),
    ("Custom…", "hostname", None),
]

KEYS = {  # label -> Android keycode
    "▲": 19, "▼": 20, "◀": 21, "▶": 22, "OK": 23, "Back": 4, "Home": 3,
    "Menu": 82, "Settings": 176, "⏯": 85, "Vol +": 24, "Vol −": 25, "Mute": 164,
    "Power": 26, "Input": 178,
}

HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
PKG_RE = re.compile(r"^[A-Za-z0-9_.]+$")
COMP_RE = re.compile(r"^[A-Za-z0-9_.]+/[A-Za-z0-9_.$]+$")


def category_of(pkg: str) -> str:
    if pkg in LISTS["trackers"]:
        return "Tracker"
    if pkg in LISTS["bloat"]:
        return "Bloat"
    if pkg in LISTS["optional"]:
        return "Optional"
    if is_hard_protected(pkg) or pkg == STOCK_HOME:
        return "System (protected)"
    if pkg.startswith(VENDOR_PREFIX):
        return "Philips"
    if pkg.startswith("com.google"):
        return "Google"
    if pkg.startswith("com.android"):
        return "Android"
    return "App"


def is_hard_protected(pkg: str) -> bool:
    return pkg in HARD_PROTECTED or pkg.startswith(HARD_PROTECTED_PREFIX)


# --------------------------------------------------------------------------- adb

def find_adb() -> str | None:
    exe = "adb.exe" if os.name == "nt" else "adb"
    local = HOME_DIR / "platform-tools" / exe
    if local.exists():
        return str(local)
    found = shutil.which("adb")
    if found:
        return found
    candidates = [
        Path.home() / "Library/Android/sdk/platform-tools" / exe,
        Path.home() / "Android/Sdk/platform-tools" / exe,
        Path(os.environ.get("LOCALAPPDATA", "")) / "Android/Sdk/platform-tools" / exe,
        Path("/opt/homebrew/bin/adb"), Path("/usr/local/bin/adb"),
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def download_adb(progress=lambda msg: None) -> str:
    osname = {"Windows": "windows", "Darwin": "darwin"}.get(platform.system(), "linux")
    url = f"https://dl.google.com/android/repository/platform-tools-latest-{osname}.zip"
    HOME_DIR.mkdir(parents=True, exist_ok=True)
    zpath = HOME_DIR / "platform-tools.zip"
    progress(f"Downloading Google platform-tools from {url}")
    with urllib.request.urlopen(url, timeout=120) as r, open(zpath, "wb") as f:
        shutil.copyfileobj(r, f)
    target = HOME_DIR / "platform-tools"
    if target.exists():
        shutil.rmtree(target)
    with zipfile.ZipFile(zpath) as z:
        for member in z.namelist():  # refuse path traversal
            if member.startswith("/") or ".." in Path(member).parts:
                raise RuntimeError(f"Unsafe path in archive: {member}")
        z.extractall(HOME_DIR)
    zpath.unlink(missing_ok=True)
    exe = target / ("adb.exe" if os.name == "nt" else "adb")
    if os.name != "nt":
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(exe)


class AdbError(RuntimeError):
    pass


REMOVED_LOG = HOME_DIR / "removed.txt"


def removed_log() -> list[str]:
    try:
        return [ln.strip() for ln in REMOVED_LOG.read_text().splitlines() if ln.strip()]
    except OSError:
        return []


def record_removed(pkg: str) -> None:
    HOME_DIR.mkdir(parents=True, exist_ok=True)
    if pkg not in removed_log():
        with open(REMOVED_LOG, "a") as f:
            f.write(pkg + "\n")


class Adb:
    def __init__(self):
        self.path = find_adb()
        self.serial: str | None = None
        self.lock = threading.Lock()  # one adb command at a time per device

    def _cmd(self, *args: str) -> list[str]:
        if not self.path:
            raise AdbError("adb is not installed. Use 'Get ADB' on the Connect page.")
        base = [self.path]
        if self.serial:
            base += ["-s", self.serial]
        return base + list(args)

    def run(self, *args: str, timeout: float = 60, binary: bool = False, check: bool = False):
        kw = {}
        if os.name == "nt":
            kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        with self.lock:
            p = subprocess.run(self._cmd(*args), capture_output=True, timeout=timeout, **kw)
        if binary:
            return p.stdout
        out = (p.stdout + p.stderr).decode(errors="replace").replace("\r", "").strip()
        if check and p.returncode != 0:
            raise AdbError(out or f"adb {' '.join(args)} failed")
        return out

    def sh(self, command: str, timeout: float = 60) -> str:
        return self.run("shell", command, timeout=timeout)

    # -- convenience
    def connect(self, target: str) -> str:
        if target:
            if ":" not in target:
                target += ":5555"
            out = self.run("connect", target, timeout=20)
            if "connected" not in out or "cannot" in out or "failed" in out:
                raise AdbError(out or "Could not connect")
            self.serial = target
        else:
            devs = [ln.split()[0] for ln in self.run("devices").splitlines()[1:]
                    if ln.strip().endswith("device")]
            if not devs:
                raise AdbError("No TV found over USB. Enter the TV's IP address instead.")
            self.serial = devs[0]
        state = self.run("get-state", timeout=10)
        if state.strip() != "device":
            raise AdbError("TV is not authorized yet: accept 'Allow debugging' on the TV "
                           "(tick 'Always allow'), then press Connect again.\n" + state)
        return self.serial

    def getprop(self, key: str) -> str:
        return self.sh(f"getprop {key}")

    def setting(self, ns: str, key: str) -> str:
        v = self.sh(f"settings get {ns} {key}")
        return "" if v == "null" else v

    def put(self, ns: str, key: str, value) -> None:
        self.sh(f"settings put {ns} {key} {value}")

    def packages(self) -> dict[str, str]:
        """Return {package: 'active' | 'disabled' | 'removed'} for user 0."""
        def names(flags: str) -> set[str]:
            return {ln[8:] for ln in self.sh(f"pm list packages {flags}").splitlines()
                    if ln.startswith("package:")}
        every, installed, disabled = names("-u"), names(""), names("-d")
        status = {}
        for p in every:
            if p not in installed:
                status[p] = "removed"
            elif p in disabled:
                status[p] = "disabled"
            else:
                status[p] = "active"
        return status

    def remove(self, pkg: str) -> str:
        if not PKG_RE.match(pkg) or is_hard_protected(pkg):
            raise AdbError(f"{pkg} is protected")
        out = self.sh(f"pm uninstall -k --user 0 {pkg}")
        if "Success" in out:
            record_removed(pkg)
            return "removed"
        out = self.sh(f"pm disable-user --user 0 {pkg}")
        if "disabled" in out:
            record_removed(pkg)
            return "disabled"
        raise AdbError(out)

    def restore(self, pkg: str) -> None:
        if not PKG_RE.match(pkg):
            raise AdbError(f"bad package name {pkg}")
        self.sh(f"cmd package install-existing --user 0 {pkg}")
        self.sh(f"pm enable --user 0 {pkg}")

    def home_activities(self) -> list[str]:
        out = self.sh("cmd package query-activities --brief -a android.intent.action.MAIN "
                      "-c android.intent.category.HOME")
        comps = []
        for ln in out.splitlines():
            ln = ln.strip()
            if COMP_RE.match(ln) and ln not in comps:
                comps.append(ln)
        return comps

    def current_home(self) -> str:
        out = self.sh("cmd package resolve-activity --brief -a android.intent.action.MAIN "
                      "-c android.intent.category.HOME")
        lines = [ln.strip() for ln in out.splitlines() if COMP_RE.match(ln.strip())]
        return lines[-1] if lines else ""

    def screenshot(self) -> bytes:
        return self.run("exec-out", "screencap", "-p", timeout=15, binary=True)

    def key(self, code: int) -> None:
        self.sh(f"input keyevent {int(code)}", timeout=10)

    def text(self, s: str) -> None:
        safe = "".join(ch for ch in s if ch.isalnum() or ch in " .,@-_:/")
        safe = safe.replace(" ", "%s")
        if safe:
            self.sh(f"input text '{safe}'", timeout=10)


# --------------------------------------------------------------------------- UI

C = {  # palette
    "bg": "#0f1115", "panel": "#171a21", "card": "#1e222b", "line": "#2a2f3a",
    "fg": "#e8eaf0", "muted": "#9097a6", "accent": "#5b8cff", "accent2": "#7aa2ff",
    "ok": "#3ecf8e", "warn": "#f5a524", "err": "#ff5d6c",
}
FONT = ("Segoe UI", 10) if os.name == "nt" else ("Helvetica", 11)
FONT_B = (FONT[0], FONT[1], "bold")
FONT_H = (FONT[0], FONT[1] + 9, "bold")
FONT_S = (FONT[0], FONT[1] - 1)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME}: Philips TV tuner")
        self.geometry("1120x820")
        self.minsize(960, 640)
        self.configure(bg=C["bg"])
        self.adb = Adb()
        self.q: queue.Queue = queue.Queue()
        self.connected = False
        self.live = tk.BooleanVar(value=False)
        self._live_busy = False
        self._preview_img = None
        self.pkg_status: dict[str, str] = {}
        self._style()
        self._layout()
        self.after(40, self._pump)
        self.log(f"{APP_NAME} {APP_VERSION}. "
                 + (f"Using adb at {self.adb.path}" if self.adb.path
                    else "adb not found: click 'Get ADB' to download it from Google."))

    # ---------------------------------------------------------------- plumbing
    def bg(self, fn, done=None, err=None):
        """Run fn() in a worker thread; call done(result) back on the UI thread."""
        def work():
            try:
                res = fn()
                self.q.put((done, res, None))
            except Exception as e:  # noqa: BLE001 - surface every failure in the log
                self.q.put((err, None, e))
        threading.Thread(target=work, daemon=True).start()

    def _pump(self):
        try:
            while True:
                cb, res, exc = self.q.get_nowait()
                if exc is not None:
                    if cb:
                        cb(exc)
                    else:
                        self.log(f"Error: {exc}", "err")
                elif cb:
                    try:
                        cb(res)
                    except Exception:  # noqa: BLE001
                        self.log(traceback.format_exc(), "err")
        except queue.Empty:
            pass
        self.after(40, self._pump)

    def log(self, msg: str, tag: str = "info"):
        if threading.current_thread() is not threading.main_thread():
            self.q.put((lambda _: self.log(msg, tag), None, None))
            return
        self.logbox.configure(state="normal")
        self.logbox.insert("end", msg.rstrip() + "\n", tag)
        self.logbox.see("end")
        self.logbox.configure(state="disabled")

    def need(self) -> bool:
        if not self.connected:
            messagebox.showinfo(APP_NAME, "Connect to your TV first (Connect page).")
            self.show("connect")
            return False
        return True

    def task(self, label: str, fn, done=None):
        """Run an adb action with logging; requires a connection."""
        if not self.need():
            return
        self.log(f"→ {label}…")

        def ok(res):
            self.log(f"✓ {label}", "ok")
            if done:
                done(res)
        self.bg(fn, ok, lambda e: self.log(f"✗ {label}: {e}", "err"))

    # ---------------------------------------------------------------- styling
    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=C["bg"], foreground=C["fg"], font=FONT,
                    fieldbackground=C["card"], bordercolor=C["line"], lightcolor=C["line"],
                    darkcolor=C["line"], troughcolor=C["card"], focuscolor=C["accent"])
        s.configure("Panel.TFrame", background=C["panel"])
        s.configure("Card.TFrame", background=C["card"])
        s.configure("TLabel", background=C["bg"])
        s.configure("Card.TLabel", background=C["card"])
        s.configure("Muted.TLabel", foreground=C["muted"], font=FONT_S)
        s.configure("CardMuted.TLabel", background=C["card"], foreground=C["muted"], font=FONT_S)
        s.configure("H.TLabel", font=FONT_H)
        s.configure("CardH.TLabel", background=C["card"], font=FONT_B)
        s.configure("TButton", background="#2b3142", foreground=C["fg"], padding=(14, 7),
                    borderwidth=0, focusthickness=0)
        s.map("TButton", background=[("active", "#363e53"), ("disabled", C["panel"])],
              foreground=[("disabled", C["muted"])])
        s.configure("Accent.TButton", background=C["accent"], foreground="#ffffff")
        s.map("Accent.TButton", background=[("active", C["accent2"])])
        s.configure("Danger.TButton", background="#3a1f25", foreground=C["err"])
        s.map("Danger.TButton", background=[("active", "#4a2630")])
        s.configure("Nav.TButton", background=C["panel"], foreground=C["muted"],
                    anchor="w", padding=(18, 10), font=FONT)
        s.map("Nav.TButton", background=[("active", C["card"])], foreground=[("active", C["fg"])])
        s.configure("NavOn.TButton", background=C["card"], foreground=C["fg"],
                    anchor="w", padding=(18, 10), font=FONT_B)
        s.configure("Key.TButton", padding=(6, 8), width=6)
        s.configure("TCheckbutton", background=C["card"], foreground=C["fg"])
        s.map("TCheckbutton", background=[("active", C["card"])],
              indicatorcolor=[("selected", C["accent"]), ("!selected", C["line"])])
        s.configure("TRadiobutton", background=C["card"], foreground=C["fg"])
        s.map("TRadiobutton", background=[("active", C["card"])],
              indicatorcolor=[("selected", C["accent"]), ("!selected", C["line"])])
        s.configure("TEntry", fieldbackground=C["bg"], foreground=C["fg"], insertcolor=C["fg"],
                    padding=6)
        s.configure("Horizontal.TScale", background=C["accent"], troughcolor=C["line"])
        s.configure("Treeview", background=C["card"], fieldbackground=C["card"],
                    foreground=C["fg"], rowheight=26, borderwidth=0)
        s.map("Treeview", background=[("selected", C["accent"])])
        s.configure("Treeview.Heading", background=C["panel"], foreground=C["muted"],
                    relief="flat", padding=6)
        s.configure("TCombobox", fieldbackground=C["bg"], background=C["card"],
                    foreground=C["fg"], arrowcolor=C["fg"], padding=5)
        s.map("TCombobox", fieldbackground=[("readonly", C["bg"])],
              foreground=[("readonly", C["fg"])], selectbackground=[("readonly", C["bg"])],
              selectforeground=[("readonly", C["fg"])], background=[("readonly", C["card"])])
        self.option_add("*TCombobox*Listbox.background", C["card"])
        self.option_add("*TCombobox*Listbox.foreground", C["fg"])

    def card(self, parent, title: str, subtitle: str = "") -> ttk.Frame:
        outer = ttk.Frame(parent, style="Card.TFrame", padding=18)
        outer.pack(fill="x", pady=(0, 14))
        ttk.Label(outer, text=title, style="CardH.TLabel").pack(anchor="w")
        if subtitle:
            ttk.Label(outer, text=subtitle, style="CardMuted.TLabel",
                      wraplength=640, justify="left").pack(anchor="w", pady=(2, 10))
        body = ttk.Frame(outer, style="Card.TFrame")
        body.pack(fill="x")
        return body

    # ---------------------------------------------------------------- layout
    def _layout(self):
        side = ttk.Frame(self, style="Panel.TFrame", width=210)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Label(side, text="TVTune", bg=C["panel"], fg=C["fg"],
                 font=(FONT[0], 18, "bold")).pack(anchor="w", padx=18, pady=(20, 0))
        self.status_lbl = tk.Label(side, text="● Not connected", bg=C["panel"], fg=C["err"],
                                   font=FONT_S)
        self.status_lbl.pack(anchor="w", padx=18, pady=(2, 18))

        main = ttk.Frame(self)
        main.pack(side="left", fill="both", expand=True)
        self.pages_host = ttk.Frame(main, padding=(26, 22, 26, 8))
        self.pages_host.pack(fill="both", expand=True)

        logwrap = ttk.Frame(main, style="Panel.TFrame", padding=(14, 8))
        logwrap.pack(fill="x")
        self.logbox = tk.Text(logwrap, height=6, bg=C["panel"], fg=C["muted"], bd=0,
                              font=("Menlo", 10) if sys.platform == "darwin" else ("Consolas", 9),
                              state="disabled", wrap="word", highlightthickness=0)
        self.logbox.pack(fill="x")
        self.logbox.tag_configure("ok", foreground=C["ok"])
        self.logbox.tag_configure("err", foreground=C["err"])
        self.logbox.tag_configure("warn", foreground=C["warn"])

        self.pages: dict[str, ttk.Frame] = {}
        self.nav: dict[str, ttk.Button] = {}
        for key, label, builder in [
            ("connect", "  Connect", self._page_connect),
            ("perf", "  Performance", self._page_perf),
            ("privacy", "  Privacy", self._page_privacy),
            ("apps", "  Apps & bloat", self._page_apps),
            ("home", "  Home screen", self._page_home),
            ("remote", "  Live view & remote", self._page_remote),
        ]:
            page = ttk.Frame(self.pages_host)
            builder(page)
            self.pages[key] = page
            b = ttk.Button(side, text=label, style="Nav.TButton",
                           command=lambda k=key: self.show(k))
            b.pack(fill="x")
            self.nav[key] = b
        ttk.Label(side, text=f"v{APP_VERSION} · fully reversible",
                  style="Muted.TLabel", background=C["panel"]).pack(side="bottom", anchor="w",
                                                                      padx=18, pady=14)
        self.show("connect")

    def show(self, key: str):
        for k, p in self.pages.items():
            p.pack_forget()
            self.nav[k].configure(style="NavOn.TButton" if k == key else "Nav.TButton")
        self.pages[key].pack(fill="both", expand=True)
        if key == "apps" and self.connected and not self.pkg_status:
            self.refresh_apps()
        if key == "home" and self.connected:
            self.refresh_home()

    def header(self, page, title, sub):
        ttk.Label(page, text=title, style="H.TLabel").pack(anchor="w")
        ttk.Label(page, text=sub, style="Muted.TLabel", wraplength=820,
                  justify="left").pack(anchor="w", pady=(2, 16))

    # ---------------------------------------------------------------- connect
    def _page_connect(self, page):
        self.header(page, "Connect to your TV",
                    "The TV and this computer must be on the same network.")
        b = self.card(page, "1 · Enable debugging on the TV",
                      "Settings › System › About › click 'Android TV OS build' 7 times.  "
                      "Then Settings › System › Developer options › turn on USB debugging. "
                      "Find the IP under Settings › Network & Internet.")
        b = self.card(page, "2 · Connect")
        row = ttk.Frame(b, style="Card.TFrame")
        row.pack(fill="x")
        ttk.Label(row, text="TV IP address", style="Card.TLabel").pack(side="left")
        self.ip = tk.StringVar(value=self._load_ip())
        e = ttk.Entry(row, textvariable=self.ip, width=22)
        e.pack(side="left", padx=10)
        e.bind("<Return>", lambda _e: self.do_connect())
        ttk.Button(row, text="Connect", style="Accent.TButton",
                   command=self.do_connect).pack(side="left")
        ttk.Button(row, text="Get ADB", command=self.do_get_adb).pack(side="left", padx=8)
        ttk.Label(b, text="Leave the IP empty to use a USB cable instead. The first time, "
                          "accept the 'Allow debugging' prompt on the TV and tick 'Always allow'.",
                  style="CardMuted.TLabel", wraplength=760, justify="left").pack(anchor="w", pady=(10, 0))

        b = self.card(page, "TV info")
        self.info = tk.StringVar(value="—")
        ttk.Label(b, textvariable=self.info, style="Card.TLabel", justify="left").pack(anchor="w")

        b = self.card(page, "One-click optimise",
                      "Apply the recommended set: faster animations, AdGuard tracker-blocking "
                      "DNS, telemetry off, and remove bloat + tracker apps. Streaming apps stay.")
        row = ttk.Frame(b, style="Card.TFrame")
        row.pack(fill="x")
        ttk.Button(row, text="Optimise my TV", style="Accent.TButton",
                   command=self.do_optimise).pack(side="left")
        ttk.Button(row, text="Undo everything", style="Danger.TButton",
                   command=self.do_restore_all).pack(side="left", padx=8)
        ttk.Button(row, text="Reboot TV", command=lambda: self.task(
            "Reboot", lambda: self.adb.run("reboot"))).pack(side="left")

    def _load_ip(self) -> str:
        try:
            return (HOME_DIR / "last_ip").read_text().strip()
        except OSError:
            return ""

    def do_get_adb(self):
        self.log("Downloading platform-tools from Google…")

        def done(path):
            self.adb.path = path
            self.log(f"✓ adb ready at {path}", "ok")
        self.bg(lambda: download_adb(self.log), done,
                lambda e: self.log(f"✗ Download failed: {e}", "err"))

    def do_connect(self):
        ip = self.ip.get().strip()
        if ip and not re.match(r"^[A-Za-z0-9.:-]+$", ip):
            messagebox.showerror(APP_NAME, "That doesn't look like an IP address.")
            return
        if not self.adb.path:
            self.adb.path = find_adb()
            if not self.adb.path:
                if messagebox.askyesno(APP_NAME, "adb is required. Download it from Google now?"):
                    self.do_get_adb()
                return
        self.log(f"→ Connecting to {ip or 'USB'}…")
        self.status_lbl.configure(text="● Connecting…", fg=C["warn"])

        def work():
            serial = self.adb.connect(ip)
            props = {k: self.adb.getprop(k) for k in (
                "ro.product.manufacturer", "ro.product.model", "ro.build.version.release",
                "ro.build.display.id")}
            kernel = self.adb.sh("uname -r")
            mem = self.adb.sh("grep -E 'MemTotal|MemAvailable' /proc/meminfo")
            return serial, props, kernel, mem

        def ok(res):
            serial, props, kernel, mem = res
            self.connected = True
            if ip:
                HOME_DIR.mkdir(parents=True, exist_ok=True)
                (HOME_DIR / "last_ip").write_text(ip)
            m = dict(re.findall(r"(\w+):\s+(\d+)", mem))
            ram = ""
            if m:
                ram = (f"{int(m.get('MemAvailable', 0)) // 1024} MB free of "
                       f"{int(m.get('MemTotal', 0)) // 1024} MB")
            self.info.set(f"{props['ro.product.manufacturer']} {props['ro.product.model']}\n"
                          f"Android {props['ro.build.version.release']} · "
                          f"build {props['ro.build.display.id']}\n"
                          f"Kernel {kernel}\nRAM {ram}")
            self.status_lbl.configure(text=f"● {props['ro.product.model'] or serial}",
                                      fg=C["ok"])
            self.log(f"✓ Connected to {serial}", "ok")
            if not props["ro.build.version.release"].startswith("11"):
                self.log("Note: this app targets Android TV 11; most features still work.",
                         "warn")
            self.load_settings()
            self.pkg_status = {}

        def fail(e):
            self.status_lbl.configure(text="● Not connected", fg=C["err"])
            self.log(f"✗ {e}", "err")
        self.bg(work, ok, fail)

    # ---------------------------------------------------------------- performance
    def _page_perf(self, page):
        self.header(page, "Performance", "Changes apply to the TV instantly.")
        b = self.card(page, "Animation speed",
                      "Lower is snappier. 0 turns animations off completely. Android's default is 1.0.")
        row = ttk.Frame(b, style="Card.TFrame")
        row.pack(fill="x")
        self.anim = tk.DoubleVar(value=1.0)
        self.anim_lbl = ttk.Label(row, text="1.00×", style="Card.TLabel", width=6)
        sc = ttk.Scale(row, from_=0, to=1.5, variable=self.anim, length=380,
                       command=lambda v: self.anim_lbl.configure(text=f"{float(v):.2f}×"))
        sc.pack(side="left")
        sc.bind("<ButtonRelease-1>", lambda _e: self.apply_anim())
        self.anim_lbl.pack(side="left", padx=10)
        for v in (0, 0.5, 1.0):
            ttk.Button(row, text=f"{v:g}×", command=lambda v=v: (self.anim.set(v),
                       self.anim_lbl.configure(text=f"{v:.2f}×"), self.apply_anim())
                       ).pack(side="left", padx=3)

        b = self.card(page, "Background activity")
        self.wifi_scan = tk.BooleanVar(value=False)
        self.ble_scan = tk.BooleanVar(value=False)
        ttk.Checkbutton(b, text="Always-on Wi-Fi scanning (off saves CPU)",
                        variable=self.wifi_scan,
                        command=lambda: self.set_bool("global", "wifi_scan_always_enabled",
                                                      self.wifi_scan)).pack(anchor="w", pady=3)
        ttk.Checkbutton(b, text="Always-on Bluetooth scanning (needed for some remotes to wake the TV)",
                        variable=self.ble_scan,
                        command=lambda: self.set_bool("global", "ble_scan_always_enabled",
                                                      self.ble_scan)).pack(anchor="w", pady=3)

        b = self.card(page, "Maintenance")
        row = ttk.Frame(b, style="Card.TFrame")
        row.pack(fill="x")
        ttk.Button(row, text="Pre-compile all apps", command=lambda: self.task(
            "Compiling apps (a few minutes)",
            lambda: self.adb.sh("cmd package bg-dexopt-job", timeout=1800))).pack(side="left")
        ttk.Button(row, text="Clear app caches", command=lambda: self.task(
            "Trimming caches", lambda: self.adb.sh("pm trim-caches 999G", timeout=300))
                   ).pack(side="left", padx=8)
        ttk.Button(row, text="Free RAM now", command=lambda: self.task(
            "Killing background apps", lambda: self.adb.sh("am kill-all"))).pack(side="left")

    def apply_anim(self):
        v = round(self.anim.get(), 2)
        self.task(f"Animation scale → {v}", lambda: [
            self.adb.put("global", k, v) for k in
            ("window_animation_scale", "transition_animation_scale", "animator_duration_scale")])

    def set_bool(self, ns, key, var: tk.BooleanVar, invert=False):
        val = int(var.get() != invert)
        self.task(f"{key} = {val}", lambda: self.adb.put(ns, key, val))

    def load_settings(self):
        def work():
            a = self.adb
            return {
                "anim": a.setting("global", "window_animation_scale") or "1",
                "wifi": a.setting("global", "wifi_scan_always_enabled"),
                "ble": a.setting("global", "ble_scan_always_enabled"),
                "dns_mode": a.setting("global", "private_dns_mode") or "opportunistic",
                "dns_host": a.setting("global", "private_dns_specifier"),
                "upload": a.setting("global", "upload_apk_enable"),
                "verifier": a.setting("global", "package_verifier_user_consent"),
            }

        def done(s):
            try:
                self.anim.set(float(s["anim"]))
            except ValueError:
                self.anim.set(1.0)
            self.anim_lbl.configure(text=f"{self.anim.get():.2f}×")
            self.wifi_scan.set(s["wifi"] == "1")
            self.ble_scan.set(s["ble"] == "1")
            self.no_upload.set(s["upload"] == "0")
            self.no_verify_upload.set(s["verifier"] == "-1")
            self._set_dns_ui(s["dns_mode"], s["dns_host"])
            self.log("✓ Read current TV settings", "ok")
        self.bg(work, done)

    # ---------------------------------------------------------------- privacy
    def _page_privacy(self, page):
        self.header(page, "Privacy", "Block trackers and ads for every app on the TV.")
        b = self.card(page, "Private DNS",
                      "Encrypted DNS that drops requests to ad and tracker domains. "
                      "It covers every app, including ones you can't uninstall.")
        self.dns_choice = tk.IntVar(value=1)
        for i, (label, _m, _h) in enumerate(DNS_PRESETS):
            ttk.Radiobutton(b, text=label, value=i, variable=self.dns_choice,
                            command=self.apply_dns).pack(anchor="w", pady=2)
        row = ttk.Frame(b, style="Card.TFrame")
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="Custom host", style="Card.TLabel").pack(side="left")
        self.dns_custom = tk.StringVar()
        ttk.Entry(row, textvariable=self.dns_custom, width=34).pack(side="left", padx=10)
        ttk.Button(row, text="Use custom", command=lambda: (
            self.dns_choice.set(len(DNS_PRESETS) - 1), self.apply_dns())).pack(side="left")
        ttk.Label(b, text="Tip: a NextDNS host such as abc123.dns.nextdns.io lets you see and edit "
                          "exactly what gets blocked.", style="CardMuted.TLabel").pack(anchor="w",
                                                                                     pady=(8, 0))

        b = self.card(page, "Google diagnostics")
        self.no_upload = tk.BooleanVar(value=False)
        self.no_verify_upload = tk.BooleanVar(value=False)
        ttk.Checkbutton(b, text="Don't upload unknown apps to Google for scanning",
                        variable=self.no_upload,
                        command=lambda: self.set_bool("global", "upload_apk_enable",
                                                      self.no_upload, invert=True)
                        ).pack(anchor="w", pady=3)
        ttk.Checkbutton(b, text="Decline Play Protect 'improve harmful app detection'",
                        variable=self.no_verify_upload,
                        command=lambda: self.task(
                            "Play Protect consent",
                            lambda: self.adb.put("global", "package_verifier_user_consent",
                                                 -1 if self.no_verify_upload.get() else 1))
                        ).pack(anchor="w", pady=3)

        b = self.card(page, "Do these on the TV (they can't be changed over ADB)")
        for t in ("Settings › Privacy › Ads › turn on 'Opt out of personalisation', then reset your advertising ID",
                  "Settings › Privacy › Usage & diagnostics › Off",
                  "Settings › Privacy › Location › Off",
                  "Philips privacy settings › turn off viewing history and data sharing"):
            ttk.Label(b, text="•  " + t, style="Card.TLabel").pack(anchor="w", pady=1)

    def _set_dns_ui(self, mode, host):
        idx = 1
        if mode == "off":
            idx = 0
        elif mode == "hostname":
            idx = next((i for i, p in enumerate(DNS_PRESETS) if p[2] == host),
                       len(DNS_PRESETS) - 1)
            if idx == len(DNS_PRESETS) - 1:
                self.dns_custom.set(host)
        self.dns_choice.set(idx)

    def apply_dns(self):
        label, mode, host = DNS_PRESETS[self.dns_choice.get()]
        if host is None:
            host = self.dns_custom.get().strip()
            if not HOST_RE.match(host) or "." not in host:
                messagebox.showerror(APP_NAME, "Enter a valid DNS hostname, e.g. dns.adguard-dns.com")
                return

        def work():
            self.adb.put("global", "private_dns_mode", mode)
            if host:
                self.adb.put("global", "private_dns_specifier", host)
        self.task(f"Private DNS → {host or label}", work)

    # ---------------------------------------------------------------- apps
    def _page_apps(self, page):
        self.header(page, "Apps & bloat",
                    "Removing an app only removes it for you. The TV keeps a copy, so 'Restore' "
                    "always works, and a factory reset brings everything back.")
        bar = ttk.Frame(page)
        bar.pack(fill="x", pady=(0, 10))
        self.app_filter = tk.StringVar()
        self.app_filter.trace_add("write", lambda *_: self.fill_apps())
        ttk.Entry(bar, textvariable=self.app_filter, width=28).pack(side="left")
        self.app_cat = tk.StringVar(value="All")
        cb = ttk.Combobox(bar, textvariable=self.app_cat, state="readonly", width=18, values=[
            "All", "Recommended", "Tracker", "Bloat", "Optional", "Philips", "Google",
            "Android", "App", "Removed"])
        cb.pack(side="left", padx=8)
        cb.bind("<<ComboboxSelected>>", lambda _e: self.fill_apps())
        ttk.Button(bar, text="Refresh", command=self.refresh_apps).pack(side="left")
        bar2 = ttk.Frame(page)
        bar2.pack(fill="x", pady=(0, 10))
        ttk.Button(bar2, text="Remove recommended", style="Accent.TButton",
                   command=self.remove_recommended).pack(side="left")
        ttk.Button(bar2, text="Remove selected", style="Danger.TButton",
                   command=lambda: self.act_apps("remove")).pack(side="left", padx=8)
        ttk.Button(bar2, text="Restore selected", command=lambda: self.act_apps("restore")
                   ).pack(side="left")
        ttk.Label(bar2, text="Tip: Ctrl/Shift-click to select several", style="Muted.TLabel"
                  ).pack(side="right")

        wrap = ttk.Frame(page)
        wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(wrap, columns=("pkg", "cat", "status"), show="headings",
                                 selectmode="extended")
        for col, w, t in (("pkg", 520, "Package"), ("cat", 160, "Category"),
                          ("status", 110, "Status")):
            self.tree.heading(col, text=t)
            self.tree.column(col, width=w, anchor="w")
        self.tree.tag_configure("removed", foreground=C["muted"])
        self.tree.tag_configure("disabled", foreground=C["warn"])
        self.tree.tag_configure("flag", foreground=C["err"])
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vs.pack(side="left", fill="y")
        self.apps_count = ttk.Label(page, text="", style="Muted.TLabel")
        self.apps_count.pack(anchor="w", pady=(6, 0))

    def refresh_apps(self):
        def done(status):
            self.pkg_status = status
            self.fill_apps()
        self.task("Reading installed packages", self.adb.packages, done)

    def fill_apps(self):
        if not hasattr(self, "tree"):
            return
        self.tree.delete(*self.tree.get_children())
        q = self.app_filter.get().lower().strip()
        cat = self.app_cat.get()
        shown = 0
        rec = set(LISTS["bloat"]) | set(LISTS["trackers"])
        for pkg in sorted(self.pkg_status):
            st = self.pkg_status[pkg]
            c = category_of(pkg)
            if q and q not in pkg.lower():
                continue
            if cat == "Recommended" and pkg not in rec:
                continue
            if cat == "Removed" and st == "active":
                continue
            if cat not in ("All", "Recommended", "Removed") and c != cat:
                continue
            tags = []
            if st != "active":
                tags.append(st)
            elif c in ("Tracker", "Bloat"):
                tags.append("flag")
            self.tree.insert("", "end", iid=pkg, values=(pkg, c, st), tags=tags)
            shown += 1
        active_flagged = sum(1 for p in rec if self.pkg_status.get(p) == "active")
        self.apps_count.configure(
            text=f"{shown} shown · {len(self.pkg_status)} total · "
                 f"{active_flagged} recommended removals still installed")

    def act_apps(self, action: str, pkgs: list[str] | None = None):
        if not self.need():
            return
        pkgs = pkgs if pkgs is not None else list(self.tree.selection())
        if not pkgs:
            messagebox.showinfo(APP_NAME, "Select one or more apps first.")
            return
        if action == "remove":
            blocked = [p for p in pkgs if is_hard_protected(p) or p == STOCK_HOME]
            if blocked:
                messagebox.showwarning(APP_NAME, "These are core system parts and can't be removed "
                                       "here:\n\n" + "\n".join(blocked)
                                       + ("\n\nUse the Home screen page to turn off the stock home."
                                          if STOCK_HOME in blocked else ""))
                pkgs = [p for p in pkgs if p not in blocked]
            vendor = [p for p in pkgs if p.startswith(VENDOR_PREFIX)]
            if vendor and not messagebox.askyesno(
                    APP_NAME, "These are Philips system apps. Removing them can break inputs, the "
                    "TV tuner, Ambilight or settings. You can restore them here later.\n\n"
                    + "\n".join(vendor) + "\n\nRemove anyway?", icon="warning"):
                pkgs = [p for p in pkgs if p not in vendor]
            if not pkgs:
                return

        def work():
            results = {}
            for p in pkgs:
                try:
                    if action == "remove":
                        results[p] = self.adb.remove(p)
                    else:
                        self.adb.restore(p)
                        results[p] = "active"
                    self.log(f"  {action} {p}: {results[p]}")
                except Exception as e:  # noqa: BLE001
                    self.log(f"  {action} {p} failed: {e}", "err")
            return results

        def done(results):
            self.pkg_status.update(results)
            self.fill_apps()
        self.task(f"{action.title()} {len(pkgs)} app(s)", work, done)

    def remove_recommended(self, confirm=True):
        if not self.need():
            return

        def go():
            status = self.adb.packages()
            return [p for p in LISTS["bloat"] + LISTS["trackers"] if status.get(p) == "active"]

        def done(pkgs):
            if not pkgs:
                self.log("✓ Nothing left to remove: already clean.", "ok")
                return
            if confirm and not messagebox.askyesno(
                    APP_NAME, f"Remove {len(pkgs)} bloat/tracker apps?\n\n" + "\n".join(pkgs)):
                return
            self.act_apps("remove", pkgs)
        self.bg(go, done)

    # ---------------------------------------------------------------- home screen
    def _page_home(self, page):
        self.header(page, "Home screen",
                    "Swap Google TV's ad-filled home for a clean, modern launcher.")
        b = self.card(page, "1 · Install a launcher",
                      "Recommended: FLauncher (open source, no ads, no trackers) or Projectivy "
                      "Launcher (more polished). Download its .apk file to this computer, then "
                      "install it here.")
        ttk.Button(b, text="Install APK…", style="Accent.TButton",
                   command=self.install_apk).pack(anchor="w")

        b = self.card(page, "2 · Choose the home screen")
        self.home_list = tk.Listbox(b, height=5, bg=C["bg"], fg=C["fg"], bd=0,
                                    selectbackground=C["accent"], highlightthickness=0,
                                    font=FONT, activestyle="none")
        self.home_list.pack(fill="x")
        self.home_now = ttk.Label(b, text="Current: —", style="CardMuted.TLabel")
        self.home_now.pack(anchor="w", pady=6)
        row = ttk.Frame(b, style="Card.TFrame")
        row.pack(fill="x")
        ttk.Button(row, text="Set as home", style="Accent.TButton",
                   command=self.set_home).pack(side="left")
        ttk.Button(row, text="Refresh", command=self.refresh_home).pack(side="left", padx=8)

        b = self.card(page, "3 · Stock Google TV home",
                      "Turning it off removes the sponsored rows for good and frees some RAM. "
                      "Only do this once your new launcher works.")
        row = ttk.Frame(b, style="Card.TFrame")
        row.pack(fill="x")
        ttk.Button(row, text="Turn off stock home", style="Danger.TButton",
                   command=self.disable_stock).pack(side="left")
        ttk.Button(row, text="Turn it back on", command=lambda: self.task(
            "Enable stock home", lambda: self.adb.restore(STOCK_HOME), lambda _r: self.refresh_home())
                   ).pack(side="left", padx=8)

        b = self.card(page, "Make it look sleek (in FLauncher)")
        for t in ("Long-press Settings › Wallpaper › pick a dark gradient or your own image",
                  "Create categories: Watch, Music, Tools. Hide everything else",
                  "Use Grid for the main row and Row for the others; turn on clock and date"):
            ttk.Label(b, text="•  " + t, style="Card.TLabel").pack(anchor="w", pady=1)

    def install_apk(self):
        if not self.need():
            return
        path = filedialog.askopenfilename(title="Choose launcher APK",
                                          filetypes=[("Android app", "*.apk")])
        if not path:
            return
        self.task(f"Installing {Path(path).name}",
                  lambda: self.adb.run("install", "-r", path, timeout=600, check=True),
                  lambda _r: self.refresh_home())

    def refresh_home(self):
        def work():
            return self.adb.home_activities(), self.adb.current_home()

        def done(res):
            acts, cur = res
            self.home_list.delete(0, "end")
            for a in acts:
                self.home_list.insert("end", a)
            self.home_now.configure(text=f"Current: {cur or 'ask every time'}")
        self.bg(work, done)

    def set_home(self):
        sel = self.home_list.curselection()
        if not sel:
            messagebox.showinfo(APP_NAME, "Pick a launcher from the list first.")
            return
        comp = self.home_list.get(sel[0])
        if not COMP_RE.match(comp):
            return

        def work():
            self.adb.sh(f"cmd package set-home-activity {comp}")
            self.adb.key(3)  # press HOME so the change is visible immediately
        self.task(f"Home → {comp}", work, lambda _r: self.refresh_home())

    def disable_stock(self):
        cur = self.home_now.cget("text")
        if STOCK_HOME in cur or "ask" in cur:
            messagebox.showwarning(APP_NAME, "Set a different launcher as home first.")
            return
        if messagebox.askyesno(APP_NAME, "Turn off the stock Google TV home screen?"):
            self.task("Disable stock home",
                      lambda: (self.adb.sh(f"pm disable-user --user 0 {STOCK_HOME}"),
                               record_removed(STOCK_HOME)),
                      lambda _r: self.refresh_home())

    # ---------------------------------------------------------------- live view + remote
    def _page_remote(self, page):
        self.header(page, "Live view & remote",
                    "See the TV screen here and control it while you tweak. Arrow keys, Enter "
                    "and Backspace work too.")
        body = ttk.Frame(page)
        body.pack(fill="both", expand=True)
        right = ttk.Frame(body, style="Card.TFrame", padding=14)
        right.pack(side="right", fill="y", padx=(14, 0))
        left = ttk.Frame(body, style="Card.TFrame", padding=12)
        left.pack(side="left", fill="both", expand=True)
        screen = tk.Frame(left, bg="#000000")
        screen.pack(fill="both", expand=True)
        screen.pack_propagate(False)
        self.preview = tk.Label(screen, bg="#000000", fg=C["muted"], takefocus=1,
                                text="Turn on live view to see the TV screen")
        self.preview.pack(fill="both", expand=True)
        row = ttk.Frame(left, style="Card.TFrame")
        row.pack(fill="x", pady=(10, 0))
        ttk.Checkbutton(row, text="Live view", variable=self.live,
                        command=self.toggle_live).pack(side="left")
        ttk.Button(row, text="Save screenshot…", command=self.save_shot).pack(side="right")
        ttk.Label(left, text="Netflix and other protected video show as black. That's DRM, "
                             "not a bug.", style="CardMuted.TLabel").pack(anchor="w", pady=(6, 0))

        grid = ttk.Frame(right, style="Card.TFrame")
        grid.pack()
        layout = [(None, "▲", None), ("◀", "OK", "▶"), (None, "▼", None),
                  ("Back", "Home", "Menu"), ("Vol −", "Mute", "Vol +"),
                  ("⏯", "Settings", "Input"), (None, "Power", None)]
        for r, cols in enumerate(layout):
            for c, lbl in enumerate(cols):
                if lbl:
                    st = "Accent.TButton" if lbl == "OK" else "TButton"
                    ttk.Button(grid, text=lbl, style=st, width=7,
                               command=lambda k=KEYS[lbl]: self.press(k)
                               ).grid(row=r, column=c, padx=3, pady=3, sticky="ew")
        ttk.Label(right, text="Type on TV", style="CardH.TLabel").pack(anchor="w", pady=(18, 4))
        self.typed = tk.StringVar()
        e = ttk.Entry(right, textvariable=self.typed, width=22)
        e.pack(fill="x")
        e.bind("<Return>", lambda _e: self.send_text())
        ttk.Button(right, text="Send text", command=self.send_text).pack(fill="x", pady=6)

        for seq, code in (("<Up>", 19), ("<Down>", 20), ("<Left>", 21), ("<Right>", 22),
                          ("<Return>", 23), ("<BackSpace>", 4), ("<Escape>", 3)):
            self.preview.bind(seq, lambda _e, k=code: self.press(k))
        self.preview.bind("<Button-1>", lambda _e: self.preview.focus_set())

    def press(self, code: int):
        if not self.connected:
            return
        self.bg(lambda: self.adb.key(code), None,
                lambda e: self.log(f"✗ key {code}: {e}", "err"))
        if self.live.get():
            self.after(350, self._live_tick)

    def send_text(self):
        t = self.typed.get()
        if t and self.need():
            self.bg(lambda: self.adb.text(t), lambda _r: self.typed.set(""))

    def toggle_live(self):
        if self.live.get():
            if not self.need():
                self.live.set(False)
                return
            self.preview.focus_set()
            self._live_tick()

    def _live_tick(self):
        if not self.live.get() or self._live_busy:
            return
        self._live_busy = True

        def done(png: bytes):
            self._live_busy = False
            if png.startswith(b"\x89PNG"):
                self._show_png(png)
            if self.live.get():
                self.after(250, self._live_tick)

        def fail(e):
            self._live_busy = False
            self.log(f"✗ live view: {e}", "err")
            self.live.set(False)
        self.bg(self.adb.screenshot, done, fail)

    def _show_png(self, png: bytes):
        img = tk.PhotoImage(data=base64.b64encode(png))
        avail_w = max(self.preview.winfo_width(), 320)
        avail_h = max(self.preview.winfo_height(), 180)
        factor = max(1, -(-img.width() // avail_w), -(-img.height() // avail_h))
        if factor > 1:
            img = img.subsample(factor, factor)
        self._preview_img = img
        self.preview.configure(image=img, text="")

    def save_shot(self):
        if not self.need():
            return
        path = filedialog.asksaveasfilename(defaultextension=".png",
                                            filetypes=[("PNG image", "*.png")])
        if path:
            self.task("Screenshot", lambda: Path(path).write_bytes(self.adb.screenshot()))

    # ---------------------------------------------------------------- bundles
    def do_optimise(self):
        if not self.need():
            return
        if not messagebox.askyesno(APP_NAME, "Apply the recommended optimisations now?\n\n"
                                   "• Animations 0.5×\n• Background scanning off\n"
                                   "• AdGuard tracker-blocking DNS\n• Diagnostic uploads off\n"
                                   "• Remove bloat + tracker apps\n\nEverything can be undone."):
            return

        def work():
            a = self.adb
            for k in ("window_animation_scale", "transition_animation_scale",
                      "animator_duration_scale"):
                a.put("global", k, 0.5)
            a.put("global", "wifi_scan_always_enabled", 0)
            a.put("global", "private_dns_mode", "hostname")
            a.put("global", "private_dns_specifier", "dns.adguard-dns.com")
            a.put("global", "upload_apk_enable", 0)
            a.put("global", "package_verifier_user_consent", -1)
            status = a.packages()
            for p in LISTS["bloat"] + LISTS["trackers"]:
                if status.get(p) == "active":
                    try:
                        self.log(f"  remove {p}: {a.remove(p)}")
                    except Exception as e:  # noqa: BLE001
                        self.log(f"  remove {p} failed: {e}", "err")
            a.sh("pm trim-caches 999G", timeout=300)

        def done(_r):
            self.load_settings()
            self.pkg_status = {}
            self.log("Tip: reboot the TV to free memory, then pre-compile apps from Performance.",
                     "warn")
        self.task("One-click optimise", work, done)

    def do_restore_all(self):
        if not self.need():
            return
        if not messagebox.askyesno(APP_NAME, "Undo everything: restore every removed app, the stock "
                                   "home screen, and default settings?"):
            return

        def work():
            a = self.adb
            for k in ("window_animation_scale", "transition_animation_scale",
                      "animator_duration_scale"):
                a.put("global", k, 1)
            a.put("global", "wifi_scan_always_enabled", 1)
            a.put("global", "ble_scan_always_enabled", 1)
            a.put("global", "private_dns_mode", "opportunistic")
            a.sh("settings delete global private_dns_specifier")
            a.put("global", "upload_apk_enable", 1)
            a.put("global", "package_verifier_user_consent", 1)
            # Only bring back what this app (or our lists) removed. Never re-enable
            # packages Philips ships disabled from the factory.
            status = a.packages()
            ours = set(removed_log()) | {STOCK_HOME}
            for name in LISTS.values():
                ours |= set(name)
            for p in sorted(ours):
                if status.get(p) in ("removed", "disabled"):
                    a.restore(p)
                    self.log(f"  restored {p}")
            REMOVED_LOG.unlink(missing_ok=True)

        def done(_r):
            self.load_settings()
            self.pkg_status = {}
        self.task("Undo everything", work, done)


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
