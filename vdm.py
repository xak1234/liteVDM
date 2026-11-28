"""
vdm.py - Floating Virtual Desktop Manager for Windows 10/11
Left-click pane: switch | Double-click: restore saved apps | Middle-click: close desktop
Right-click pane: move open windows here | "+": new desktop | Drag: move manager
Right-click → Settings: highlight active desktop, auto focus (saved to settings.json)
Sessions (open apps per desktop) auto-saved to sessions.json every few seconds.
Diagnostics are written to vdm.log beside this file (pythonw has no console).
Run via vdm.cmd or directly with Python 3.
"""

import ctypes
import json
import logging
import os
import subprocess
import time
import tkinter as tk
from ctypes import wintypes

import mss
from PIL import Image, ImageTk, ImageDraw, ImageFont
from pyvda import AppView, VirtualDesktop, get_virtual_desktops, get_apps_by_z_order
from desktop_scope import configure_desktop_scope

# ---------- config ----------
PANE_W, PANE_H = 160, 90
PAD            = 4
POLL_MS        = 1000
SNAPSHOT_EVERY = 5          # save sessions every N ticks
THUMB_EVERY    = 4          # full-screen grab only every N ticks (4K grab is the CPU hog)
THUMB_IDLE_SECONDS = 90     # no input for this long -> stop re-grabbing entirely
ALPHA          = 0.93
BORDER_ACTIVE  = "#00b7ff"  # electric blue border on the current desktop
BORDER_IDLE    = "#3a3a3a"
BG             = "#1e1e1e"
DRAG_THRESHOLD = 6
LAUNCH_WATCH_SECONDS = 12
# A Windows follow-switch happens within a frame or two of the move, never
# seconds later. Keep the correction window short so a deliberate user switch
# just after an auto-move is never mistaken for a follow and undone.
HOLD_DESKTOP_SECONDS = 0.6
HOLD_RECHECK_MS = (60, 150, 300)  # deferred checks; don't rely on poll alone
# Give up on a window that refuses to move instead of retrying every tick
# (endless retries mean endless desktop switching).
MAX_MOVE_ATTEMPTS = 3
# --- auto focus: follow activity on other desktops (opt-in) ---
AUTO_FOCUS_IDLE_SECONDS = 4.0    # only follow when the user is not busy
AUTO_FOCUS_COOLDOWN = 8.0        # min seconds between automatic switches
AUTO_FOCUS_SCORE = 12.0          # activity score needed to win
AUTO_FOCUS_SUSTAIN_TICKS = 2     # consecutive winning ticks before switching
AUTO_FOCUS_TITLE_WEIGHT = 8.0    # a title change is worth this much score
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SESSIONS_FILE = os.path.join(_BASE_DIR, "sessions.json")
SETTINGS_FILE = os.path.join(_BASE_DIR, "settings.json")
LOG_FILE = os.path.join(_BASE_DIR, "vdm.log")
LOG_MAX_BYTES = 512 * 1024
DEFAULT_SETTINGS = {
    "active_border": True,  # electric blue border around the active desktop pane
    "auto_focus": False,    # switch to a desktop that starts showing activity
    "local_task_switching": True,  # taskbar/Alt+Tab show current desktop only
    # Executables whose windows are pinned to ALL desktops (the real Windows
    # "show this window on all desktops" pin). Re-applied every tick so new
    # windows of these apps are caught too. Matched on basename, lowercase.
    "pinned_exes": ["aissh6-gui.exe"],
    # Jabra EVOLVE LINK volume buttons drive desktop switching (vol- = prev
    # desktop, vol+ = next); the volume keys are swallowed so they no longer
    # change system volume. Set false to disable.
    "jabra_buttons": True,
}
JABRA_DEBOUNCE = 0.35   # seconds; collapse the device's rapid double-emit
JABRA_CHORD    = 0.15   # both buttons within this window = Task View chord
JABRA_POLL_MS  = 40     # how often the main loop drains button presses
EXE_BLOCKLIST = {"applicationframehost.exe", "textinputhost.exe",
                 "systemsettings.exe", "searchhost.exe",
                 "shellexperiencehost.exe", "startmenuexperiencehost.exe",
                 "lockapp.exe"}
# ----------------------------

user32   = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

GW_OWNER = 4


def _setup_logging():
    """Log to vdm.log beside the script.

    VDM normally runs under pythonw, which has no stdout at all, so anything
    printed is lost -- including the reason an action silently did nothing.
    """
    logger = logging.getLogger("vdm")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    try:
        # Keep the log from growing without bound across long sessions.
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > LOG_MAX_BYTES:
            os.replace(LOG_FILE, LOG_FILE + ".1")
        handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
        handler.setFormatter(fmt)
        logger.addHandler(handler)
    except Exception:
        logger.addHandler(logging.NullHandler())
    return logger


log = _setup_logging()


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD),
                ("dwHighDateTime", wintypes.DWORD)]


# ctypes defaults pointer-sized Win32 return values to 32-bit integers unless
# told otherwise, which can truncate HWND/HANDLE values on 64-bit Windows.
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
user32.GetWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = (
    wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = (
    wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
user32.GetWindowTextW.restype = ctypes.c_int
kernel32.OpenProcess.argtypes = (
    wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = (
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD))
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel32.CloseHandle.restype = wintypes.BOOL
user32.GetLastInputInfo.argtypes = (ctypes.POINTER(LASTINPUTINFO),)
user32.GetLastInputInfo.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
user32.GetAncestor.restype = wintypes.HWND
kernel32.GetTickCount.restype = wintypes.DWORD
kernel32.GetProcessTimes.argtypes = (
    wintypes.HANDLE, ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME),
    ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME))
kernel32.GetProcessTimes.restype = wintypes.BOOL


def last_input_tick():
    """GetTickCount value of the user's most recent keyboard/mouse input."""
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return None
    return info.dwTime


def idle_seconds():
    """Seconds since the user last touched the keyboard or mouse."""
    last = last_input_tick()
    if last is None:
        return 0.0
    # GetTickCount wraps every ~49 days; mask keeps the delta sane.
    return ((kernel32.GetTickCount() - last) & 0xFFFFFFFF) / 1000.0


def process_cpu_100ns(pid):
    """Total kernel+user CPU time for a pid, in 100ns units, or None."""
    if not pid:
        return None
    h = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        creation, exit_, kernel, user = (FILETIME(), FILETIME(),
                                         FILETIME(), FILETIME())
        if not kernel32.GetProcessTimes(h, ctypes.byref(creation),
                                        ctypes.byref(exit_),
                                        ctypes.byref(kernel),
                                        ctypes.byref(user)):
            return None
        total = 0
        for ft in (kernel, user):
            total += (ft.dwHighDateTime << 32) | ft.dwLowDateTime
        return total
    finally:
        kernel32.CloseHandle(h)


def pid_exe_for_hwnd(hwnd):
    """Return (pid, full exe path) for a window handle, or (None, None)."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return None, None
    h = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFO
    if not h:
        return pid.value, None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return pid.value, buf.value
    finally:
        kernel32.CloseHandle(h)
    return pid.value, None


def title_for_hwnd(hwnd):
    """Return a useful, single-line label for a window."""
    length = user32.GetWindowTextLengthW(hwnd)
    if length:
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = " ".join(buf.value.split())
        if title:
            return title
    _pid, exe = pid_exe_for_hwnd(hwnd)
    return os.path.basename(exe) if exe else f"Window {hwnd}"


def movable_windows(switcher_windows=True):
    """Return user windows as (AppView, desktop number, exe, title)."""
    result = []
    me = os.getpid()
    try:
        apps = get_apps_by_z_order(switcher_windows=switcher_windows,
                                   current_desktop=False)
    except Exception:
        return result
    for app in apps:
        pid, exe = pid_exe_for_hwnd(app.hwnd)
        if not exe or pid == me:
            continue
        if os.path.basename(exe).lower() in EXE_BLOCKLIST:
            continue
        try:
            desktop = app.desktop.number
        except Exception:
            continue                    # pinned / all-desktops windows
        result.append((app, desktop, exe, title_for_hwnd(app.hwnd)))
    return result


def all_user_windows(switcher_windows=True):
    """Every user window as (AppView, exe, title, is_pinned) - unlike
    movable_windows() this INCLUDES windows already pinned to all desktops."""
    result = []
    me = os.getpid()
    try:
        apps = get_apps_by_z_order(switcher_windows=switcher_windows,
                                   current_desktop=False)
    except Exception:
        return result
    for app in apps:
        pid, exe = pid_exe_for_hwnd(app.hwnd)
        if not exe or pid == me:
            continue
        if os.path.basename(exe).lower() in EXE_BLOCKLIST:
            continue
        try:
            pinned = bool(app.is_pinned())
        except Exception:
            pinned = False
        result.append((app, exe, title_for_hwnd(app.hwnd), pinned))
    return result


def set_window_pinned(app, pinned):
    """Pin or unpin one window to all desktops. Returns True on success."""
    try:
        if pinned:
            if not app.is_pinned():
                app.pin()
        else:
            if app.is_pinned():
                app.unpin()
        return True
    except Exception:
        log.exception("pin/unpin failed for hwnd %s", getattr(app, "hwnd", "?"))
        return False


def apps_by_desktop():
    """Map desktop number -> ordered unique exe list, skipping self/junk."""
    out = {}
    for _app, n, exe, _title in movable_windows():
        lst = out.setdefault(n, [])
        if exe not in lst:
            lst.append(exe)
    return out


def norm_path(path):
    """Case-folded absolute path for reliable exe identity comparisons."""
    return os.path.normcase(os.path.abspath(path))


def load_settings():
    """Load settings.json, filling missing keys from defaults."""
    settings = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for key, default in DEFAULT_SETTINGS.items():
                if key not in data:
                    continue
                value = data[key]
                # Only accept the same type as the default (e.g. real bools).
                if isinstance(value, type(default)):
                    settings[key] = value
    except Exception:
        pass
    return settings


def save_settings(settings):
    """Persist settings.json (best-effort)."""
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=1)
    except Exception:
        log.exception("settings save failed")


def with_active_border(img, enabled):
    """Return a copy of img with a 1px electric blue border when enabled.

    Single visual layer (drawn on the thumbnail only — no extra label chrome).
    """
    if not enabled:
        return img
    out = img.copy()
    if out.mode not in ("RGB", "RGBA"):
        out = out.convert("RGB")
    d = ImageDraw.Draw(out)
    w, h = out.size
    d.rectangle([0, 0, w - 1, h - 1], outline=BORDER_ACTIVE)
    return out


class VDM:
    def __init__(self):
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", ALPHA)
        self.root.configure(bg=BG)
        self.root.geometry("+40+40")

        self.sct = mss.MSS()
        self.mon = self.sct.monitors[1]

        self.thumbs = {}
        self.photos = {}
        self.panes  = {}
        self.count  = 0
        self._ticks = 0
        self._last_cur = None
        self._last_external_hwnd = None
        self._launch_watches = []
        # After auto-moves, briefly reassert the user's desktop if Windows
        # follows a focused window to its new virtual desktop.
        # (stay_on, until_monotonic, moved_to, armed_input_tick) — only snap
        # back if still on moved_to (a follow), never if the user switched.
        self._hold_desktop = None
        # hwnd -> attempts, so a window that refuses to move is dropped
        # instead of being re-moved (and re-switching desktops) every tick.
        self._move_attempts = {}
        # auto focus state
        self._cpu_prev = {}          # pid -> (cpu_100ns, monotonic)
        self._titles = {}            # hwnd -> last seen title
        self._focus_candidate = None  # (desktop, consecutive_ticks)
        self._last_auto_focus = 0.0
        # Jabra EVOLVE LINK buttons -> desktop switch (folded in from the old
        # standalone jabra_buttons app so no second window is needed).
        self._jb_last = {}            # per-vk debounce timestamps
        self._jb_down = {}            # unconsumed presses: vk -> timestamp
        self._jb_cb = None            # keep the ctypes hook callback alive

        self.settings = load_settings()
        if self.settings.get("local_task_switching", True):
            configure_desktop_scope()
        self._active_border_var = tk.BooleanVar(
            master=self.root,
            value=bool(self.settings.get("active_border", True)))
        self._auto_focus_var = tk.BooleanVar(
            master=self.root,
            value=bool(self.settings.get("auto_focus", False)))

        self.sessions = {}
        try:
            with open(SESSIONS_FILE, "r", encoding="utf-8") as f:
                self.sessions = json.load(f)
        except Exception:
            pass

        self._press = None
        self._dragging = False

        self.frame = tk.Frame(self.root, bg=BG)
        self.frame.pack(padx=PAD, pady=PAD)

        self.root.bind("<Button-3>", self.on_context)
        self.tick()
        if self.settings.get("jabra_buttons", True):
            try:
                self._jb_install_hook()
                self._jb_pump()
            except Exception:
                log.exception("jabra buttons init failed")
        self.root.mainloop()

    def placeholder(self, n):
        img = Image.new("RGB", (PANE_W, PANE_H), "#2b2b2b")
        d = ImageDraw.Draw(img)
        try:
            f = ImageFont.truetype("segoeui.ttf", 36)
        except OSError:
            f = ImageFont.load_default()
        txt = str(n)
        bbox = d.textbbox((0, 0), txt, font=f)
        d.text(((PANE_W - bbox[2]) / 2, (PANE_H - bbox[3]) / 2),
               txt, fill="#777777", font=f)
        return img

    def rebuild(self, count):
        for w in self.frame.winfo_children():
            w.destroy()
        self.panes.clear()
        for i in range(1, count + 1):
            lbl = tk.Label(self.frame, bd=1, relief="solid", bg=BORDER_IDLE,
                           highlightthickness=0)
            lbl.grid(row=0, column=i - 1, padx=(0 if i == 1 else PAD, 0))
            setattr(lbl, "desktop_number", i)
            lbl.bind("<ButtonPress-1>",    self.on_press)
            lbl.bind("<B1-Motion>",        self.on_motion)
            lbl.bind("<ButtonRelease-1>",  self.on_release)
            lbl.bind("<Double-Button-1>",  self.on_double)
            lbl.bind("<Button-2>",         self.on_middle)
            lbl.bind("<Button-3>",         self.on_context)
            self.panes[i] = lbl
        add = tk.Label(self.frame, text="+", font=("Segoe UI", 22, "bold"),
                       fg="#888888", bg="#2b2b2b", width=2,
                       height=1, bd=1, relief="solid")
        add.grid(row=0, column=count, padx=(PAD, 0), sticky="ns")
        setattr(add, "is_add", True)
        add.bind("<ButtonPress-1>",   self.on_press)
        add.bind("<B1-Motion>",       self.on_motion)
        add.bind("<ButtonRelease-1>", self.on_release)
        add.bind("<Button-3>",        self.on_context)
        self.count = count

    def on_press(self, e):
        self._press = (e.x_root, e.y_root,
                       self.root.winfo_x(), self.root.winfo_y())
        self._dragging = False

    def on_motion(self, e):
        if not self._press:
            return
        px, py, wx, wy = self._press
        dx, dy = e.x_root - px, e.y_root - py
        if abs(dx) > DRAG_THRESHOLD or abs(dy) > DRAG_THRESHOLD:
            self._dragging = True
        if self._dragging:
            self.root.geometry(f"+{wx + dx}+{wy + dy}")

    def on_release(self, e):
        if not self._dragging and getattr(e.widget, "is_add", False):
            try:
                VirtualDesktop.create()
            except Exception:
                log.exception("create desktop failed")
            self._press = None
            return
        if not self._dragging and hasattr(e.widget, "desktop_number"):
            n = e.widget.desktop_number
            try:
                if VirtualDesktop.current().number != n:
                    VirtualDesktop(n).go()
                # User chose this desktop; cancel any auto-move hold.
                self._hold_desktop = None
                self._focus_candidate = None
            except Exception:
                log.exception("switch to desktop %s failed", n)
        self._press = None
        self._dragging = False

    def on_double(self, e):
        """Double-click a pane: restore that desktop's saved apps."""
        if hasattr(e.widget, "desktop_number"):
            self.restore(e.widget.desktop_number)

    def on_middle(self, e):
        """Middle-click a pane to close that desktop (never the last one)."""
        if not hasattr(e.widget, "desktop_number"):
            return
        self.remove_desktop(e.widget.desktop_number)

    def _ensure_desktop(self, n):
        """Switch back to desktop n if Windows dragged us away.

        Returns the desktop number that is current after the attempt, or None.
        """
        try:
            if VirtualDesktop.current().number != n:
                VirtualDesktop(n).go()
            return VirtualDesktop.current().number
        except Exception:
            return None

    # ---- Jabra EVOLVE LINK buttons -> desktop switch -------------------
    def _jabra_switch(self, delta):
        """Move one desktop left/right for a Jabra button press, wrapping
        around at both ends, via the same pyvda path a pane click uses."""
        try:
            ds = get_virtual_desktops()
            if not ds:
                return
            nums = sorted(d.number for d in ds)
            cur = VirtualDesktop.current().number
            i = nums.index(cur) if cur in nums else 0
            target = nums[(i + delta) % len(nums)]   # wrap around at both ends
            if VirtualDesktop.current().number != target:
                VirtualDesktop(target).go()
            # Deliberate user switch: drop any auto-move hold (as on_release).
            self._hold_desktop = None
            self._focus_candidate = None
        except Exception:
            log.exception("jabra switch failed")

    def _jabra_taskview(self):
        """Open Task View (Win+Tab) — both Jabra buttons pressed together."""
        try:
            KEYUP, EXT = 0x2, 0x1
            user32.keybd_event(0x5B, 0, EXT, 0)          # Win down
            user32.keybd_event(0x09, 0, 0, 0)            # Tab down
            user32.keybd_event(0x09, 0, KEYUP, 0)        # Tab up
            user32.keybd_event(0x5B, 0, EXT | KEYUP, 0)  # Win up
        except Exception:
            log.exception("jabra taskview failed")

    def _jb_pump(self):
        """Act on Jabra presses on the main thread. Both buttons together
        (within JABRA_CHORD) open Task View; a single button switches one
        desktop -- acted on only after the chord window so a near-simultaneous
        partner press is caught as a chord instead."""
        try:
            d = self._jb_down
            now = time.time()
            if 0xAE in d and 0xAF in d and abs(d[0xAE] - d[0xAF]) <= JABRA_CHORD:
                d.clear()
                self._jabra_taskview()
            else:
                for vk, delta in ((0xAE, -1), (0xAF, +1)):
                    if vk in d and (now - d[vk]) >= JABRA_CHORD:
                        del d[vk]
                        self._jabra_switch(delta)
        except Exception:
            log.exception("jabra pump failed")
        self.root.after(JABRA_POLL_MS, self._jb_pump)

    def _jb_install_hook(self):
        """Low-level keyboard hook: the Jabra volume buttons become prev/next
        desktop and the volume keys are swallowed so they stop changing volume.
        The hook runs on this (main) thread; tk's mainloop pumps it. 64-bit
        pointer-width ctypes types are required or Windows blocks every key."""
        VOL = (0xAE, 0xAF)                # the two volume-rocker buttons
        LRESULT = ctypes.c_ssize_t
        class _KBDLL(ctypes.Structure):
            _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                        ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t)]
        LPK = ctypes.POINTER(_KBDLL)
        HOOKPROC = ctypes.CFUNCTYPE(LRESULT, ctypes.c_int,
                                    wintypes.WPARAM, wintypes.LPARAM)
        user32.CallNextHookEx.restype = LRESULT
        user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int,
                                          wintypes.WPARAM, wintypes.LPARAM]
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC,
                                             wintypes.HINSTANCE, wintypes.DWORD]

        def proc(nCode, wParam, lParam):
            try:
                if nCode == 0 and wParam in (0x100, 0x104):
                    vk = ctypes.cast(lParam, LPK).contents.vkCode
                    if vk in VOL:
                        now = time.time()
                        if now - self._jb_last.get(vk, 0) >= JABRA_DEBOUNCE:
                            self._jb_last[vk] = now
                            self._jb_down[vk] = now
                        return LRESULT(1)   # swallow the volume key
            except Exception:
                pass
            return user32.CallNextHookEx(None, nCode, wParam, lParam)

        self._jb_cb = HOOKPROC(proc)      # keep ref alive or it is GC'd
        h = user32.SetWindowsHookExW(13, self._jb_cb, None, 0)
        log.info("jabra buttons hook installed: %s", h)

    def _arm_desktop_hold(self, stay, moved_to):
        """Remember stay/moved_to so a Windows follow-switch can be undone.

        The user's most recent input tick is recorded too: if they press a key
        or click after this point, any desktop change is theirs, not a follow,
        and the hold is abandoned rather than fought.
        """
        self._hold_desktop = (
            stay, time.monotonic() + HOLD_DESKTOP_SECONDS, moved_to,
            last_input_tick())
        # Deferred checks catch async follow without waiting for the next poll.
        root = getattr(self, "root", None)
        if root is not None:
            for delay in HOLD_RECHECK_MS:
                root.after(delay, self._reassert_desktop_hold)

    def _reassert_desktop_hold(self):
        """If Windows followed a moved window, snap back to the user's desktop.

        Only snaps when the current desktop is still the move *target* (true
        follow), the hold has not expired, and the user has not touched the
        machine since the move. Anything else is the user's own choice and is
        left alone. Returns the current desktop number, or None if unknown.
        """
        if self._hold_desktop is None:
            try:
                return VirtualDesktop.current().number
            except Exception:
                return None
        stay, until, moved_to, armed_input = self._hold_desktop
        if time.monotonic() > until:
            self._hold_desktop = None
            try:
                return VirtualDesktop.current().number
            except Exception:
                return None
        try:
            now = VirtualDesktop.current().number
        except Exception:
            return None
        if now == stay:
            # Nothing followed us; stop watching so a later user switch to
            # moved_to is never mistaken for a follow and undone.
            self._hold_desktop = None
            return now
        current_input = last_input_tick()
        if (armed_input is not None and current_input is not None
                and current_input != armed_input):
            # The user did something since the move. Their switch wins.
            self._hold_desktop = None
            return now
        if now == moved_to:
            corrected = self._ensure_desktop(stay)
            self._hold_desktop = None
            return corrected if corrected is not None else stay
        # User went somewhere else on purpose.
        self._hold_desktop = None
        return now

    def move_window(self, hwnd, target, *, stay_on_current=True):
        """Move one window to a desktop without taking the user with it.

        Windows often switches virtual desktops when a focused window is
        moved. By default we restore the desktop the user was on. Returns True
        if the move itself succeeded.
        """
        try:
            stay = (VirtualDesktop.current().number
                    if stay_on_current else None)
            AppView(hwnd=hwnd).move(VirtualDesktop(target))
        except Exception:
            log.warning("move of window %s to desktop %s failed",
                        hwnd, target, exc_info=True)
            return False
        if stay is None:
            return True
        try:
            followed = VirtualDesktop.current().number != stay
        except Exception:
            return True
        # Only fight Windows when it actually dragged us along. Arming a hold
        # after every move made ordinary user switches get snapped back.
        if followed:
            log.info("windows followed window %s to desktop %s; returning to %s",
                     hwnd, target, stay)
            self._ensure_desktop(stay)
            self._arm_desktop_hold(stay, target)
        return True

    def move_desktop_windows(self, source, target):
        try:
            stay = VirtualDesktop.current().number
        except Exception:
            stay = None
        for app, desktop, _exe, _title in movable_windows():
            if desktop == source:
                # Preserve once at the end for the whole batch.
                self.move_window(app.hwnd, target, stay_on_current=False)
        if stay is None:
            return
        try:
            followed = VirtualDesktop.current().number != stay
        except Exception:
            return
        if followed:
            self._ensure_desktop(stay)
            self._arm_desktop_hold(stay, target)

    def remove_desktop(self, n):
        """Close desktop n and re-index the state that is keyed by number."""
        try:
            if len(get_virtual_desktops()) <= 1:
                log.info("refusing to close desktop %s: it is the last one", n)
                return
            before = len(get_virtual_desktops())
            fallback = VirtualDesktop(1 if n != 1 else 2)
            try:
                VirtualDesktop(n).remove(fallback)
            except Exception:
                # pyvda raises E_INVALIDARG on some builds even though the
                # desktop was removed; trust the count, not the exception.
                if len(get_virtual_desktops()) >= before:
                    raise
                log.warning("pyvda remove(%s) raised but desktop count dropped", n)
            log.info("closed desktop %s", n)
        except Exception:
            log.exception("closing desktop %s failed", n)
            return
        self.thumbs.pop(n, None)
        self.thumbs = {(k - 1 if k > n else k): v
                       for k, v in self.thumbs.items()}
        # Desktops above n shift down by one, so their saved sessions must
        # shift too or a later restore replays the wrong desktop's apps.
        shifted = {}
        for key, exes in self.sessions.items():
            try:
                num = int(key)
            except (TypeError, ValueError):
                shifted[key] = exes
                continue
            if num == n:
                continue
            shifted[str(num - 1 if num > n else num)] = exes
        self.sessions = shifted
        self._focus_candidate = None

    def on_context(self, e):
        """Right-click a desktop to send any open window to it."""
        menu = tk.Menu(self.root, tearoff=False)
        target = getattr(e.widget, "desktop_number", None)
        if target is not None:
            menu.add_command(label=f"Desktop {target}", state="disabled")
            if self._last_external_hwnd:
                label = title_for_hwnd(self._last_external_hwnd)
                menu.add_command(
                    label=f"Move active here: {label[:45]}",
                    command=lambda h=self._last_external_hwnd, n=target:
                        self.move_window(h, n))

            window_menu = tk.Menu(menu, tearoff=False)
            try:
                candidates = [item for item in movable_windows()
                              if item[1] != target]
            except Exception:
                # Enumerating windows must never cost us the rest of the menu
                # (Close this desktop lives below these submenus).
                log.exception("listing movable windows failed")
                candidates = []
            if candidates:
                for app, desktop, _exe, title in candidates:
                    window_menu.add_command(
                        label=f"D{desktop}  {title[:60]}",
                        command=lambda h=app.hwnd, n=target:
                            self.move_window(h, n))
            else:
                window_menu.add_command(label="No windows on other desktops",
                                        state="disabled")
            menu.add_cascade(label="Move a window here", menu=window_menu)

            source_menu = tk.Menu(menu, tearoff=False)
            sources = sorted({desktop for _app, desktop, _exe, _title
                              in candidates})
            if sources:
                for source in sources:
                    source_menu.add_command(
                        label=f"Desktop {source}",
                        command=lambda s=source, n=target:
                            self.move_desktop_windows(s, n))
            else:
                source_menu.add_command(label="No other desktops with windows",
                                        state="disabled")
            menu.add_cascade(label="Move all windows here from",
                             menu=source_menu)
            menu.add_separator()
            menu.add_command(label="Close this desktop",
                             command=lambda n=target: self.remove_desktop(n))
        else:
            menu.add_command(label="New desktop", command=VirtualDesktop.create)
        menu.add_separator()
        pin_menu = tk.Menu(menu, tearoff=False)
        try:
            windows = all_user_windows()
        except Exception:
            log.exception("listing windows for pin menu failed")
            windows = []
        if windows:
            for app, exe, title, pinned in windows:
                var = tk.BooleanVar(value=pinned)
                pin_menu.add_checkbutton(
                    label=("\u2713 " if pinned else "") + title[:55],
                    variable=var,
                    command=lambda h=app.hwnd, x=exe, v=var: self.toggle_pin(h, x, v.get()))
        else:
            pin_menu.add_command(label="No windows", state="disabled")
        menu.add_cascade(label="Pinned to all desktops", menu=pin_menu)
        settings_menu = tk.Menu(menu, tearoff=False)
        settings_menu.add_checkbutton(
            label="Highlight active desktop",
            variable=self._active_border_var,
            command=self.toggle_active_border)
        settings_menu.add_checkbutton(
            label="Auto focus active desktop",
            variable=self._auto_focus_var,
            command=self.toggle_auto_focus)
        menu.add_cascade(label="Settings", menu=settings_menu)
        menu.add_separator()
        menu.add_command(label="Quit VDM", command=self.root.destroy)
        # Windows only routes popup-menu clicks properly when the menu's owner
        # window is in the foreground. VDM's strip is overrideredirect, so it
        # never takes focus on its own and menu clicks were being dropped.
        previous = self._focus_for_menu()
        try:
            menu.tk_popup(e.x_root, e.y_root)
        finally:
            menu.grab_release()
            self._restore_foreground(previous)
        return "break"

    def _focus_for_menu(self):
        """Put the strip in the foreground so popup menu clicks register.

        Returns the window that had focus, so it can be handed back.
        """
        previous = user32.GetForegroundWindow()
        try:
            self.root.focus_force()
        except tk.TclError:
            pass
        try:
            hwnd = self.root.winfo_id()
            parent = user32.GetAncestor(hwnd, 2)  # GA_ROOT
            user32.SetForegroundWindow(parent or hwnd)
        except Exception:
            log.exception("could not foreground the strip for the menu")
        return previous

    def _restore_foreground(self, hwnd):
        """Restore focus only if the window is still on the current desktop."""
        if not hwnd:
            return
        try:
            if hwnd != user32.GetForegroundWindow():
                # A menu action may have moved this window elsewhere. Focusing
                # it now would make Windows follow it to that other desktop.
                if not AppView(hwnd=hwnd).is_on_current_desktop():
                    return
                user32.SetForegroundWindow(hwnd)
        except Exception:
            log.exception("could not restore foreground window %s", hwnd)

    def toggle_active_border(self):
        """Apply and persist the active-desktop border setting, refresh UI now."""
        self.settings["active_border"] = bool(self._active_border_var.get())
        save_settings(self.settings)
        try:
            cur = VirtualDesktop.current().number
        except Exception:
            cur = None
        if cur is not None and self.panes:
            self.refresh_panes(cur)

    def toggle_auto_focus(self):
        """Apply and persist the auto-focus setting."""
        enabled = bool(self._auto_focus_var.get())
        self.settings["auto_focus"] = enabled
        save_settings(self.settings)
        # Start from a clean slate so a stale candidate can't fire instantly.
        self._focus_candidate = None
        self._last_auto_focus = time.monotonic()
        log.info("auto focus %s", "enabled" if enabled else "disabled")

    def desktop_activity(self, windows, cur):
        """Score visible activity per desktop, ignoring the current one.

        A window busy producing output burns CPU and usually churns its title,
        and both are readable without switching desktops (a desktop you are
        not on cannot be screenshotted).
        """
        now = time.monotonic()
        scores = {}
        cpu_seen = {}
        for app, desktop, _exe, title in windows:
            hwnd = app.hwnd
            previous_title = self._titles.get(hwnd)
            self._titles[hwnd] = title
            if desktop == cur:
                continue
            score = 0.0
            if previous_title is not None and previous_title != title:
                score += AUTO_FOCUS_TITLE_WEIGHT
            pid, _exe_path = pid_exe_for_hwnd(hwnd)
            # One process can own several windows; only charge its CPU once.
            if pid and pid not in cpu_seen:
                cpu_seen[pid] = True
                total = process_cpu_100ns(pid)
                if total is not None:
                    before = self._cpu_prev.get(pid)
                    self._cpu_prev[pid] = (total, now)
                    if before is not None:
                        prev_total, prev_time = before
                        elapsed = now - prev_time
                        if elapsed > 0 and total >= prev_total:
                            busy = (total - prev_total) / 1e7  # CPU seconds
                            score += (busy / elapsed) * 100.0
            if score:
                scores[desktop] = scores.get(desktop, 0.0) + score
        # Drop bookkeeping for windows and processes that have gone away.
        live = {app.hwnd for app, _d, _e, _t in windows}
        self._titles = {h: t for h, t in self._titles.items() if h in live}
        self._cpu_prev = {p: v for p, v in self._cpu_prev.items()
                          if p in cpu_seen}
        return scores

    def maybe_auto_focus(self, windows, cur):
        """Switch to a desktop that has activity, when the user is idle.

        Returns the desktop number switched to, or None.
        """
        if not self.settings.get("auto_focus", False):
            self._focus_candidate = None
            return None
        if idle_seconds() < AUTO_FOCUS_IDLE_SECONDS:
            # The user is working; never yank the desktop out from under them.
            self._focus_candidate = None
            return None
        if time.monotonic() - self._last_auto_focus < AUTO_FOCUS_COOLDOWN:
            return None
        scores = self.desktop_activity(windows, cur)
        if not scores:
            self._focus_candidate = None
            return None
        best = max(scores, key=scores.get)
        if scores[best] < AUTO_FOCUS_SCORE:
            self._focus_candidate = None
            return None
        candidate, streak = self._focus_candidate or (None, 0)
        streak = streak + 1 if candidate == best else 1
        self._focus_candidate = (best, streak)
        if streak < AUTO_FOCUS_SUSTAIN_TICKS:
            return None
        try:
            VirtualDesktop(best).go()
        except Exception:
            log.exception("auto focus switch to desktop %s failed", best)
            return None
        log.info("auto focus: switched to desktop %s (score %.1f)",
                 best, scores[best])
        self._focus_candidate = None
        self._last_auto_focus = time.monotonic()
        self._hold_desktop = None
        return best

    def keep_owned_windows_together(self):
        """Move dialogs/response windows back beside their owner window.

        Never auto-move the foreground window: the user is interacting with
        it, and moving it would yank them to the owner's desktop.
        """
        foreground = user32.GetForegroundWindow()
        live = set()
        for app, desktop, _exe, _title in movable_windows(
                switcher_windows=False):
            live.add(app.hwnd)
            owner = user32.GetWindow(app.hwnd, GW_OWNER)
            if not owner:
                continue
            if app.hwnd == foreground:
                continue
            try:
                owner_desktop = AppView(hwnd=owner).desktop.number
            except Exception:
                continue
            if desktop == owner_desktop:
                self._move_attempts.pop(app.hwnd, None)
                continue
            if not self._may_move(app.hwnd):
                continue
            if self.move_window(app.hwnd, owner_desktop):
                self._move_attempts.pop(app.hwnd, None)
        # Forget windows that no longer exist.
        self._move_attempts = {h: c for h, c in self._move_attempts.items()
                               if h in live}

    def enforce_pins(self):
        """Pin every window whose exe is in settings["pinned_exes"]. Cheap:
        only touches windows that are not already pinned."""
        wanted = {str(x).lower() for x in self.settings.get("pinned_exes", [])}
        if not wanted:
            return
        for app, exe, _title, pinned in all_user_windows(switcher_windows=False):
            if pinned:
                continue
            if os.path.basename(exe).lower() in wanted:
                if set_window_pinned(app, True):
                    log.info("pinned %s to all desktops", os.path.basename(exe))

    def toggle_pin(self, hwnd, exe, pin):
        """Menu action: pin/unpin a window. Pinning also remembers the exe so
        future windows of that app are pinned; unpinning forgets it."""
        try:
            app = AppView(hwnd=hwnd)
        except Exception:
            log.exception("AppView for hwnd %s failed", hwnd)
            return
        if not set_window_pinned(app, pin):
            return
        name = os.path.basename(exe).lower()
        pinned = [str(x).lower() for x in self.settings.get("pinned_exes", [])]
        if pin and name not in pinned:
            pinned.append(name)
        elif not pin and name in pinned:
            pinned.remove(name)
        self.settings["pinned_exes"] = pinned
        save_settings(self.settings)
        log.info("%s %s (%s)", "pinned" if pin else "unpinned", title_for_hwnd(hwnd)[:50], name)

    def _may_move(self, hwnd):
        """Rate-limit repeat moves of a window that will not stay put.

        Without this a window that cannot be moved is retried every tick, and
        each retry can bounce the user's desktop.
        """
        attempts = self._move_attempts.get(hwnd, 0)
        if attempts >= MAX_MOVE_ATTEMPTS:
            if attempts == MAX_MOVE_ATTEMPTS:
                log.info("giving up on moving window %s after %d attempts",
                         hwnd, attempts)
                self._move_attempts[hwnd] = attempts + 1
            return False
        self._move_attempts[hwnd] = attempts + 1
        return True

    def watch_launch(self, exe, target):
        """Track new windows from a restore launch and force their desktop."""
        norm = norm_path(exe)
        existing = {app.hwnd for app, _desktop, path, _title
                    in movable_windows(switcher_windows=False)
                    if norm_path(path) == norm}
        self._launch_watches.append({
            "exe": norm,
            "target": target,
            "known": existing,
            "until": time.monotonic() + LAUNCH_WATCH_SECONDS,
        })

    def enforce_launch_desktops(self):
        now = time.monotonic()
        windows = movable_windows(switcher_windows=False)
        foreground = user32.GetForegroundWindow()
        active = []
        for watch in self._launch_watches:
            if watch["until"] < now:
                continue
            for app, desktop, exe, _title in windows:
                if norm_path(exe) != watch["exe"]:
                    continue
                if app.hwnd in watch["known"]:
                    continue
                watch["known"].add(app.hwnd)
                if desktop == watch["target"]:
                    continue
                if app.hwnd == foreground:
                    # The app just put this window in front of the user;
                    # moving it now is what makes launches steal focus and
                    # bounce desktops. It is already where they can see it.
                    log.info("not moving foreground launch window %s",
                             app.hwnd)
                    continue
                self.move_window(app.hwnd, watch["target"])
            active.append(watch)
        self._launch_watches = active

    def restore(self, n):
        saved = self.sessions.get(str(n), [])
        if not saved:
            return
        try:
            if VirtualDesktop.current().number != n:
                VirtualDesktop(n).go()
            # Restore intentionally switches; don't fight that choice.
            self._hold_desktop = None
        except Exception:
            return
        open_windows = movable_windows()
        already = {norm_path(exe) for _app, desktop, exe, _title
                   in open_windows if desktop == n}
        for exe in saved:
            if not os.path.exists(exe):
                continue
            norm = norm_path(exe)
            if norm in already:
                continue
            # Singleton apps often reactivate a window on another desktop.
            # Reuse that window directly instead of asking the app to launch it.
            elsewhere = next((app for app, _desktop, path, _title
                              in open_windows
                              if norm_path(path) == norm), None)
            if elsewhere:
                self.move_window(elsewhere.hwnd, n)
                already.add(norm)
                continue
            try:
                self.watch_launch(exe, n)
                subprocess.Popen([exe], cwd=os.path.dirname(exe))
            except Exception:
                log.exception("launching %s failed", exe)

    def snapshot(self):
        """Merge live app map into sessions; never wipe a desktop's saved
        list just because it's momentarily empty. Persist if changed."""
        live = apps_by_desktop()
        changed = False
        for n, exes in live.items():
            if exes and self.sessions.get(str(n)) != exes:
                self.sessions[str(n)] = exes
                changed = True
        if changed:
            try:
                with open(SESSIONS_FILE, "w", encoding="utf-8") as f:
                    json.dump(self.sessions, f, indent=1)
            except Exception:
                log.exception("session save failed")

    def refresh_panes(self, cur):
        """Redraw pane thumbnails; active desktop gets the optional border."""
        show_border = bool(self.settings.get("active_border", True))
        for n, lbl in self.panes.items():
            img = self.thumbs.get(n) or self.placeholder(n)
            pane = with_active_border(img, show_border and n == cur)
            self.photos[n] = ImageTk.PhotoImage(pane)
            # Single border layer is drawn on the image; label stays idle chrome.
            lbl.configure(image=self.photos[n], bg=BORDER_IDLE,
                          bd=1, relief="solid", highlightthickness=0)

    def tick(self):
        try:
            desktops = get_virtual_desktops()
            cur = VirtualDesktop.current().number
        except Exception:
            log.exception("pyvda call failed; backing off")
            self.root.after(POLL_MS * 3, self.tick)
            return

        if len(desktops) != self.count:
            self.rebuild(len(desktops))

        foreground = user32.GetForegroundWindow()
        pid, _exe = (pid_exe_for_hwnd(foreground)
                     if foreground else (None, None))
        if foreground and pid and pid != os.getpid():
            self._last_external_hwnd = foreground

        # Reassert user desktop if Windows followed a moved window. Always use
        # the returned number so thumbs/border track the real current desktop
        # (never leave a stale `cur` after snap-back, never set cur=None).
        held = self._reassert_desktop_hold()
        if held is not None:
            cur = held

        self.enforce_pins()
        self.keep_owned_windows_together()
        if self._launch_watches:
            self.enforce_launch_desktops()

        # Moves above can re-arm a hold / follow-switch — re-sync once more.
        held = self._reassert_desktop_hold()
        if held is not None:
            cur = held

        # Opt-in: follow activity on another desktop while the user is idle.
        switched = None
        if self.settings.get("auto_focus", False):
            try:
                switched = self.maybe_auto_focus(movable_windows(), cur)
            except Exception:
                log.exception("auto focus check failed")
        if switched is not None:
            cur = switched

        # Grab on desktop switch, on a missing thumb, or every THUMB_EVERY ticks;
        # never while the user has been idle a long time (nothing changes).
        need_grab = (cur != self._last_cur or cur not in self.thumbs
                     or (self._ticks % THUMB_EVERY == 0
                         and idle_seconds() < THUMB_IDLE_SECONDS))
        self._last_cur = cur
        if need_grab:
            try:
                shot = self.sct.grab(self.mon)
                img = Image.frombuffer("RGB", shot.size, shot.bgra, "raw", "BGRX", 0, 1)
                # Integer box-downsample is far cheaper than thumbnail() on 4K.
                f = max(1, min(shot.width // PANE_W, shot.height // PANE_H))
                if f > 1:
                    img = img.reduce(f)
                img.thumbnail((PANE_W, PANE_H))
                self.thumbs[cur] = img
            except Exception:
                log.exception("screen grab failed")

        self._ticks += 1
        if self._ticks % SNAPSHOT_EVERY == 0:
            self.snapshot()

        self.refresh_panes(cur)
        self.root.after(POLL_MS, self.tick)


if __name__ == "__main__":
    VDM()
