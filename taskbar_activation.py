"""Keep a taskbar app activation on the desktop where the button was clicked."""

import ctypes
import logging
import math
import os
import threading
import time
import winreg
from collections import deque
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from comtypes import COINIT_MULTITHREADED, GUID, CoInitializeEx, CoUninitialize
from comtypes.client import CreateObject, GetModule
from pyvda import AppView, VirtualDesktop, get_apps_by_z_order

log = logging.getLogger("vdm")
user32 = ctypes.windll.user32
CAPTURE_START, CAPTURE_END = 8, 9
NATIVE_TASKBARS = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
LAUNCH_GRACE_SECONDS = 1.5
ACTIVATION_CHECK_SECONDS = 0.065
DESKTOP_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops"
CALLBACK = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                              wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
user32.PeekMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                                wintypes.UINT, wintypes.UINT)
user32.TranslateMessage.argtypes = (ctypes.POINTER(wintypes.MSG),)
user32.DispatchMessageW.argtypes = (ctypes.POINTER(wintypes.MSG),)
user32.DispatchMessageW.restype = ctypes.c_ssize_t
user32.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.MsgWaitForMultipleObjectsEx.argtypes = (wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE),
                                               wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
user32.MsgWaitForMultipleObjectsEx.restype = wintypes.DWORD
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
    """Own the windowless taskbar observer for the lifetime of the desktop strip."""

    def __init__(self, exe_for_window, input_tick):
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._installed = False
        self._thread = threading.Thread(target=self._run, args=(exe_for_window, input_tick),
                                        daemon=True, name="liteVDM taskbar")
        self._thread.start()

    def wait_ready(self, timeout=5.0):
        return self._ready.wait(timeout) and self._installed

    def close(self):
        self._stop.set()
        if self._thread.native_id is not None and self._thread.is_alive():
            # Wake a blocked message pump. The worker owns and unhooks its own hook.
            user32.PostThreadMessageW(self._thread.native_id, 0, 0, 0)
            self._thread.join(timeout=2.0)

    def _run(self, exe_for_window, input_tick):
        try:
            CoInitializeEx(COINIT_MULTITHREADED)
            try:
                worker = _TaskbarWorker(exe_for_window, input_tick)
                try:
                    worker.open()
                    log.debug("taskbar observer ready")
                    self._installed = True
                    self._ready.set()
                    worker.pump(self._stop)
                finally:
                    worker.close()
            finally:
                CoUninitialize()
        except Exception:
            log.exception("taskbar observer stopped")
        finally:
            self._installed = False
            self._ready.set()


class _TaskbarWorker:
    """WinEvents, UI Automation, shell objects and click timers share one worker."""

    def __init__(self, exe_for_window, input_tick):
        self.exe_for_window = exe_for_window
        self.input_tick = input_tick
        self.events = deque(maxlen=32)
        self.press = None
        self.pending = None
        self.due = 0.0
        self.api: Any = None
        self.automation: Any = None
        self.hook = None
        self.callback = None

    def open(self):
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # create the thread queue
        self.api = GetModule("UIAutomationCore.dll")
        self.automation = CreateObject(self.api.CUIAutomation, interface=self.api.IUIAutomation)
        if not self.automation.GetRootElement():
            raise RuntimeError("Windows UI Automation unavailable")
        self.callback = CALLBACK(self._capture)
        self.hook = user32.SetWinEventHook(CAPTURE_START, CAPTURE_END, None,
                                          self.callback, 0, 0, 2)  # skip own process
        if not self.hook:
            raise ctypes.WinError()

    def close(self):
        if self.hook:
            user32.UnhookWinEvent(self.hook)
            self.hook = None
        self.callback = None
        self.events.clear()
        self.press = self.pending = self.automation = None

    def pump(self, stop):
        msg = wintypes.MSG()
        while not stop.is_set():
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                if msg.message == 0x12 or stop.is_set():  # WM_QUIT
                    return
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            while self.events and not stop.is_set():
                try:
                    self._handle(*self.events.popleft())
                except Exception:
                    self.press = self.pending = None
                    log.debug("taskbar click unavailable", exc_info=True)
            if self.pending and self.due <= time.monotonic() and not stop.is_set():
                request, self.pending = self.pending, None
                self._check(*request)
            if self.events or stop.is_set():
                continue
            # Sleep indefinitely while idle. A click check or a Windows message wakes us.
            timeout = max(0, math.ceil(1000 * (self.due - time.monotonic()))) if self.pending else 0xFFFFFFFF
            if user32.MsgWaitForMultipleObjectsEx(0, None, timeout, 0x04FF, 0x0004) == 0xFFFFFFFF:
                raise ctypes.WinError()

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
        # Windows can re-enter this callback while COM is resolving a previous
        # click. Record input here and dispatch it only from the outer pump.
        try:
            taskbar = origin = None
            if event == CAPTURE_START:
                self.events.clear()  # a newer press supersedes an unfinished click
                if hwnd and user32.GetAsyncKeyState(1) & 0x8000 and not any(
                    user32.GetAsyncKeyState(key) & 0x8000 for key in (0x10, 0x11, 0x12, 0x5B, 0x5C)
                ):
                    taskbar = self._taskbar(hwnd)
                if taskbar:
                    # Snapshot the desktop before a launcher can activate a remote window.
                    try:
                        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, DESKTOP_KEY) as key:
                            value, kind = winreg.QueryValueEx(key, "CurrentVirtualDesktop")
                        if kind == winreg.REG_BINARY and len(value) == 16:
                            origin = GUID.from_buffer_copy(value)
                    except OSError:
                        pass  # older Explorer builds use the desktop API in the pump
            self.events.append((event, hwnd, _cursor(), taskbar, origin, self.input_tick(), time.monotonic()))
        except Exception:
            self.events.clear()
            self.press = self.pending = None
            log.debug("taskbar notification unavailable", exc_info=True)

    def _handle(self, event, hwnd, pos, taskbar, desktop_id, tick, event_time):
        if event == CAPTURE_START:
            self.press = self.pending = None
            if not taskbar or not pos:
                return
            origin = VirtualDesktop(desktop_id=desktop_id) if desktop_id is not None else VirtualDesktop.current()
            native, pid = taskbar
            target = self._button(native, pid, pos)
            if target:
                log.debug("matched taskbar app button")
                self.press = (hwnd, pos, target, origin)
        elif self.press:
            source, start, target, origin = self.press
            self.press = None
            if hwnd != source or not pos or max(abs(a - b) for a, b in zip(pos, start)) > 5:
                return
            if tick is not None and self.input_tick() == tick:
                self._schedule(target, origin, tick, event_time + LAUNCH_GRACE_SECONDS)

    def _schedule(self, target, origin, tick, deadline):
        self.pending = (target, origin, tick, deadline)
        self.due = time.monotonic() + ACTIVATION_CHECK_SECONDS

    def _bring(self, view, origin, tick, *, foreground):
        previous = view.desktop_id
        if previous == origin.id:
            log.debug("activated window already on the clicked desktop")
            return
        active = VirtualDesktop.current().id
        if active != origin.id and (not foreground or active != previous):
            return
        if self.input_tick() != tick or (foreground and user32.GetForegroundWindow() != view.hwnd):
            return
        if view.is_pinned() or view.is_app_pinned():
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
