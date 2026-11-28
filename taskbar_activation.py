"""Keep a taskbar app activation on the desktop where the button was clicked."""

import ctypes
import logging
import os
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from comtypes.client import CreateObject, GetModule
from pyvda import AppView, VirtualDesktop, get_apps_by_z_order

log = logging.getLogger("vdm")
user32 = ctypes.windll.user32
CAPTURE_START, CAPTURE_END = 8, 9
NATIVE_TASKBARS = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
LAUNCH_GRACE_SECONDS = 1.5
ACTIVATION_CHECK_MS = 65
CALLBACK = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                              wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
user32.SetWinEventHook.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE,
                                  CALLBACK, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
user32.SetWinEventHook.restype = wintypes.HANDLE
user32.UnhookWinEvent.argtypes = (wintypes.HANDLE,)
user32.GetForegroundWindow.argtypes = ()
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
user32.GetAncestor.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.GetPhysicalCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
user32.GetAsyncKeyState.restype = ctypes.c_short
_free = ctypes.windll.ole32.CoTaskMemFree
_free.argtypes = (ctypes.c_void_p,)
_free.restype = None


def _cursor():
    pos = wintypes.POINT()
    if user32.GetPhysicalCursorPos(ctypes.byref(pos)):
        return pos.x, pos.y
    return None


def _app_id(view):
    value = view.app_id
    if not value or isinstance(value, str):
        return value or ""
    # pyvda 0.6 exposes the allocated COM PWSTR out parameter to the caller.
    try:
        return ctypes.wstring_at(value)
    finally:
        _free(value)


@dataclass(frozen=True)
class AppIdentity:
    app_id: str = ""
    executable: str = ""
    stem: str = ""

    def matches(self, view, exe_for_window):
        app_id = _app_id(view) if self.app_id else ""
        if app_id:
            return self.app_id.casefold() == app_id.casefold()
        if not self.executable and not self.stem:
            return False
        _, exe = exe_for_window(view.hwnd)
        return self.matches_executable(exe)

    def matches_executable(self, exe):
        if not exe:
            return False
        if self.executable:
            return os.path.normcase(exe) == os.path.normcase(self.executable)
        return bool(self.stem) and Path(exe).stem.casefold() == self.stem.casefold()


def _dock_identity(label):
    # OpenTaskbar imports the Windows taskbar shortcuts. Read the same pin's
    # identity, including packaged apps or separate browser profiles.
    pins = Path(os.environ["APPDATA"]) / "Microsoft/Internet Explorer/Quick Launch/User Pinned/TaskBar"
    if pins.is_dir():
        for path in pins.glob("*.lnk"):
            if path.stem.casefold() != label.casefold():
                continue
            shell = CreateObject("Shell.Application", dynamic=True)
            item = shell.NameSpace(str(pins)).ParseName(path.name)
            if not item:
                return None
            app_id = item.ExtendedProperty("System.AppUserModel.ID") or ""
            link = item.GetLink
            exe = link.Path or ""
            if link.Arguments or Path(exe).suffix.casefold() != ".exe":
                exe = ""
            if app_id or exe:
                return AppIdentity(app_id, exe)
            return None
    # Unpinned running apps can have an executable name as their button label.
    return AppIdentity(stem=label.removesuffix(".exe"))


class TaskbarActivation:
    def __init__(self, root, exe_for_window, input_tick):
        self.root = root
        self.exe_for_window = exe_for_window
        self.input_tick = input_tick
        self.press = None
        self.timer = None
        self.api: Any = None
        self.automation: Any = None
        self.callback = CALLBACK(self._capture)
        # Out-of-context accessibility events, delivered on Tk's message loop.
        self.hook = user32.SetWinEventHook(CAPTURE_START, CAPTURE_END, None,
                                          self.callback, 0, 0, 2)  # skip own process
        if not self.hook:
            log.warning("Windows taskbar click notifications unavailable")

    def _cancel(self):
        self.press = None
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None

    def close(self):
        if self.hook:
            user32.UnhookWinEvent(self.hook)
            self.hook = None
        self._cancel()

    def _taskbar(self, hwnd):
        top = user32.GetAncestor(hwnd, 2) or hwnd
        name = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(top, name, len(name))
        native = name.value in NATIVE_TASKBARS
        if not native and not name.value.startswith("HwndWrapper[OpenTaskbar;"):
            return None
        pid, exe = self.exe_for_window(top)
        stem = Path(exe or "").stem.casefold()
        if native and stem != "explorer":
            return None
        if not native and stem != "opentaskbar" and not stem.startswith("opentaskbar-v"):
            return None
        return native, pid

    def _button(self, native, pid, pos):
        if self.automation is None:
            self.api = GetModule("UIAutomationCore.dll")
            self.automation = CreateObject(self.api.CUIAutomation, interface=self.api.IUIAutomation)
        ui = self.automation
        el = ui.ElementFromPoint(self.api.tagPOINT(*pos))
        button = None
        for _ in range(10):
            if not el or el.CurrentProcessId != pid:
                break
            aid = el.CurrentAutomationId or ""
            if native and aid.casefold().startswith("appid:"):
                value = aid.partition(":")[2].strip()
                return AppIdentity(app_id=value) if value else None
            if not native:
                if el.CurrentControlType == 50000 and not aid:  # UIA_ButtonControlTypeId
                    button = el.CurrentName
                if button and aid == "DockScrollViewer":
                    return _dock_identity(button)
            el = ui.ControlViewWalker.GetParentElement(el)
        return None

    def _capture(self, hook, event, hwnd, obj, child, thread, stamp):
        try:
            if event == CAPTURE_START:
                self._cancel()
                if not hwnd or not user32.GetAsyncKeyState(1) & 0x8000:
                    return
                taskbar = self._taskbar(hwnd)
                if taskbar is None or any(user32.GetAsyncKeyState(key) & 0x8000
                                          for key in (0x10, 0x11, 0x12, 0x5B, 0x5C)):
                    return  # respect modified clicks and explicit shell commands
                origin = VirtualDesktop.current()
                pos = _cursor()
                if pos:
                    native, pid = taskbar
                    target = self._button(native, pid, pos)
                    if target:
                        self.press = (hwnd, pos, target, origin)
            elif self.press:
                source, start, target, origin = self.press
                self.press = None
                pos = _cursor()
                if hwnd != source or not pos or max(abs(a - b) for a, b in zip(pos, start)) > 5:
                    return
                tick = self.input_tick()
                if tick is not None:
                    self._schedule(target, origin, tick, time.monotonic() + LAUNCH_GRACE_SECONDS)
        except Exception:
            # The shell, an accessibility provider or a window can disappear mid-click.
            log.debug("taskbar click unavailable", exc_info=True)

    def _schedule(self, target, origin, tick, deadline):
        self.timer = self.root.after(ACTIVATION_CHECK_MS, self._check, target, origin, tick, deadline)

    def _bring(self, view, origin, tick, *, foreground):
        previous = view.desktop_id
        active = VirtualDesktop.current().id
        if active != origin.id and (not foreground or active != previous):
            return
        if self.input_tick() != tick or (foreground and user32.GetForegroundWindow() != view.hwnd):
            return
        if previous == origin.id or view.is_pinned() or view.is_app_pinned():
            return
        view.move(origin)
        if view.desktop_id != origin.id or self.input_tick() != tick:
            return
        active = VirtualDesktop.current().id
        if active == previous:
            origin.go()
        if VirtualDesktop.current().id == origin.id and self.input_tick() == tick:
            user32.SetForegroundWindow(view.hwnd)

    def _check(self, target, origin, tick, deadline):
        self.timer = None
        if self.input_tick() != tick:
            return
        hwnd = user32.GetForegroundWindow()
        if hwnd:
            try:
                view = AppView(hwnd)
                if target.matches(view, self.exe_for_window):
                    try:
                        self._bring(view, origin, tick, foreground=True)
                    except Exception:
                        log.debug("could not bring taskbar window", exc_info=True)
                    return
            except Exception:
                log.debug("foreground taskbar target unavailable", exc_info=True)
        if time.monotonic() < deadline:
            self._schedule(target, origin, tick, deadline)
            return
        # Some single-instance apps only flash their existing taskbar button.
        # Give a fresh window time to open, then use the topmost matching window.
        try:
            if VirtualDesktop.current().id != origin.id:
                return
            matches = [v for v in get_apps_by_z_order(current_desktop=False)
                       if target.matches(v, self.exe_for_window)]
            if matches and not any(v.is_on_desktop(origin) or v.is_app_pinned() for v in matches):
                self._bring(matches[0], origin, tick, foreground=False)
        except Exception:
            log.debug("taskbar target unavailable", exc_info=True)
