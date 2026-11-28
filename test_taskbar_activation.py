import os
import time
import tkinter as tk
import unittest
from pathlib import Path

from pyvda import VirtualDesktop, get_apps_by_z_order

from taskbar_activation import AppIdentity, TaskbarActivation, _app_id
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

    def test_non_taskbar_capture_does_not_arm_the_watcher(self):
        root = tk.Tk()
        root.withdraw()
        guard = TaskbarActivation(root, pid_exe_for_hwnd, last_input_tick)
        try:
            self.assertTrue(guard.hook)
            hwnd = root.winfo_id()
            pid, exe = pid_exe_for_hwnd(hwnd)
            self.assertEqual(pid, os.getpid())
            self.assertTrue(exe and Path(exe).is_file())
            self.assertIsNone(guard._taskbar(hwnd))
            self.assertIsNone(guard.timer)
        finally:
            guard.close()
            root.destroy()
        self.assertIsNone(guard.hook)

    def test_intervening_input_cancels_scheduled_check(self):
        root = tk.Tk()
        root.withdraw()
        guard = TaskbarActivation(root, pid_exe_for_hwnd, last_input_tick)
        try:
            origin = VirtualDesktop.current()
            tick = last_input_tick()
            self.assertIsNotNone(tick)
            guard._check(AppIdentity(stem="explorer"), origin, tick - 1, time.monotonic() + 1)
            self.assertIsNone(guard.timer)
            self.assertEqual(VirtualDesktop.current().id, origin.id)
        finally:
            guard.close()
            root.destroy()


if __name__ == "__main__":
    unittest.main()
