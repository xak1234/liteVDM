import ctypes
import os
import threading
import time
import tkinter as tk
import unittest
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from pathlib import Path

from comtypes import COINIT_MULTITHREADED, CoInitializeEx, CoUninitialize
from pyvda import VirtualDesktop, get_apps_by_z_order

from taskbar_activation import (CAPTURE_END, CAPTURE_START, AppIdentity, TaskbarActivation,
                                _TaskbarWorker, _app_id)
from vdm import last_input_tick, pid_exe_for_hwnd


class TaskbarTests(unittest.TestCase):
    def test_pinned_executable_matches_exact_path_case_insensitively(self):
        pin = AppIdentity(executable=r"C:\Apps\Editor.exe")
        self.assertTrue(pin.matches_executable(r"c:\APPS\EDITOR.EXE"))
        self.assertFalse(pin.matches_executable(r"D:\Apps\Editor.exe"))
        self.assertFalse(pin.matches_executable(None))

    def test_unpinned_button_requires_exact_executable_name(self):
        pin = AppIdentity(stem="Editor")
        self.assertTrue(pin.matches_executable(r"C:\Apps\editor.exe"))
        self.assertFalse(pin.matches_executable(r"C:\Apps\Editor Helper.exe"))
        self.assertFalse(AppIdentity().matches_executable(r"C:\Apps\editor.exe"))

    def test_native_app_id_overrides_executable_for_shared_hosts(self):
        for view in get_apps_by_z_order(current_desktop=False):
            _, exe = pid_exe_for_hwnd(view.hwnd)
            app_id = _app_id(view)
            if exe and app_id:
                correct = AppIdentity(app_id=app_id.upper(), executable=exe)
                self.assertTrue(correct.matches(view, pid_exe_for_hwnd))
                wrong = AppIdentity(app_id=app_id + ".another-profile", executable=exe)
                self.assertFalse(wrong.matches(view, pid_exe_for_hwnd))
                return
        self.skipTest("No interactive app with a readable Windows application ID")

    def test_watcher_starts_and_stops_separately_from_tk(self):
        root = tk.Tk()
        root.withdraw()
        guard = TaskbarActivation(pid_exe_for_hwnd, last_input_tick)
        try:
            self.assertTrue(guard.wait_ready())
            self.assertNotEqual(guard._thread.native_id, threading.get_native_id())
            heartbeat = threading.Event()
            root.after(1, heartbeat.set)
            root.after(30, root.quit)
            root.mainloop()
            self.assertTrue(heartbeat.is_set())
        finally:
            guard.close()
            root.destroy()
        self.assertFalse(guard._thread.is_alive())
        guard.close()

    def test_native_capture_only_records_input_until_pumped(self):
        root = tk.Tk()
        root.withdraw()
        worker = _TaskbarWorker(pid_exe_for_hwnd, last_input_tick)
        try:
            hwnd = root.winfo_id()
            pid, exe = pid_exe_for_hwnd(hwnd)
            self.assertEqual(pid, os.getpid())
            self.assertTrue(exe and Path(exe).is_file())
            self.assertIsNone(worker._taskbar(hwnd))
            worker._capture(None, CAPTURE_START, hwnd, 0, 0, 0, 0)
            worker._capture(None, CAPTURE_END, hwnd, 0, 0, 0, 0)
            self.assertEqual([event[0] for event in worker.events], [CAPTURE_START, CAPTURE_END])
            self.assertIsNone(worker.automation)
            self.assertIsNone(worker.pending)
            while worker.events:
                worker._handle(*worker.events.popleft())
            self.assertIsNone(worker.press)
        finally:
            worker.close()
            root.destroy()

    def test_intervening_input_cancels_scheduled_check(self):
        worker = _TaskbarWorker(pid_exe_for_hwnd, last_input_tick)
        origin = VirtualDesktop.current()
        tick = last_input_tick()
        self.assertIsNotNone(tick)
        worker._check(AppIdentity(stem="explorer"), origin, tick - 1, time.monotonic() + 1)
        self.assertIsNone(worker.pending)
        self.assertEqual(VirtualDesktop.current().id, origin.id)

    def test_first_native_chrome_pin_while_tk_is_dispatching(self):
        # Read the real button. Only the press/release records are replayed.
        def resolve_first_click():
            CoInitializeEx(COINIT_MULTITHREADED)
            worker = _TaskbarWorker(pid_exe_for_hwnd, last_input_tick)
            try:
                worker.open()
                user32 = ctypes.windll.user32
                user32.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
                user32.FindWindowW.restype = wintypes.HWND
                user32.IsWindowVisible.argtypes = (wintypes.HWND,)
                user32.IsWindowVisible.restype = wintypes.BOOL
                hwnd = user32.FindWindowW("Shell_TrayWnd", None)
                if not hwnd or not user32.IsWindowVisible(hwnd):
                    raise unittest.SkipTest("Native taskbar is hidden")
                ui = worker.automation
                dock = ui.ElementFromHandle(hwnd)
                button = dock.FindFirst(4, ui.CreatePropertyCondition(30011, "Appid: Chrome"))
                if not button or button.CurrentIsOffscreen:
                    raise unittest.SkipTest("Chrome is not visible on the native taskbar")
                rect = button.CurrentBoundingRectangle
                pos = ((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
                pid = dock.CurrentProcessId
                if ui.ElementFromPoint(worker.api.tagPOINT(*pos)).CurrentProcessId != pid:
                    raise unittest.SkipTest("Chrome's button is covered")
                origin = VirtualDesktop.current()
                now = time.monotonic()
                worker._handle(CAPTURE_START, hwnd, pos, (True, pid), origin.id, last_input_tick(), now)
                press = worker.press
                assert press is not None, "Chrome taskbar press was not recognised"
                self.assertEqual(press[2].app_id, "Chrome")
                worker._handle(CAPTURE_END, hwnd, pos, None, None, last_input_tick(), now)
                self.assertIsNotNone(worker.pending)
            finally:
                worker.close()
                CoUninitialize()

        root = tk.Tk()
        root.withdraw()
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(resolve_first_click)

                def poll():
                    if future.done():
                        root.quit()
                    else:
                        root.after(10, poll)

                root.after(1, poll)
                root.mainloop()
                future.result()
        finally:
            root.destroy()

    def test_new_capture_cancels_an_earlier_activation(self):
        worker = _TaskbarWorker(pid_exe_for_hwnd, last_input_tick)
        origin = VirtualDesktop.current()
        tick = last_input_tick()
        worker._schedule(AppIdentity(app_id="Chrome"), origin, tick, time.monotonic() + 1)
        self.assertIsNotNone(worker.pending)
        worker._handle(CAPTURE_START, 0, None, None, None, tick, time.monotonic())
        self.assertIsNone(worker.pending)


if __name__ == "__main__":
    unittest.main()
