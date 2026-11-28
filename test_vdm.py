import json
import os
import tempfile
import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import ANY, Mock, patch

from PIL import Image

import vdm


class RestorePlacementTests(unittest.TestCase):
    def test_restore_moves_existing_singleton_window_to_target(self):
        manager = vdm.VDM.__new__(vdm.VDM)
        manager.sessions = {"2": [r"C:\Apps\Example\example.exe"]}
        manager._launch_watches = []
        manager._hold_desktop = None
        manager.move_window = Mock()

        existing = SimpleNamespace(hwnd=101)
        windows = [(existing, 1, r"C:\Apps\Example\example.exe", "Example")]
        current = SimpleNamespace(number=2)

        with patch.object(vdm, "movable_windows", return_value=windows), \
                patch.object(vdm.VirtualDesktop, "current",
                             return_value=current), \
                patch.object(vdm.os.path, "exists", return_value=True), \
                patch.object(vdm.subprocess, "Popen") as popen:
            manager.restore(2)

        manager.move_window.assert_called_once_with(101, 2)
        popen.assert_not_called()

    def test_new_window_from_restore_is_forced_to_launch_desktop(self):
        manager = vdm.VDM.__new__(vdm.VDM)
        manager._launch_watches = [{
            "exe": vdm.norm_path(r"C:\Apps\Example\example.exe"),
            "target": 2,
            "known": {100},
            "until": time.monotonic() + 5,
        }]
        manager.move_window = Mock()

        new_window = SimpleNamespace(hwnd=101)
        windows = [(new_window, 1, r"C:\Apps\Example\example.exe",
                    "Example response")]

        with patch.object(vdm, "movable_windows", return_value=windows), \
                patch.object(vdm.user32, "GetForegroundWindow",
                             return_value=0):
            manager.enforce_launch_desktops()

        manager.move_window.assert_called_once_with(101, 2)
        self.assertEqual(manager._launch_watches[0]["known"], {100, 101})


class SettingsAndBorderTests(unittest.TestCase):
    def test_load_settings_uses_defaults_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with patch.object(vdm, "SETTINGS_FILE", path):
                settings = vdm.load_settings()
        self.assertEqual(settings, vdm.DEFAULT_SETTINGS)
        self.assertTrue(settings["active_border"])

    def test_load_settings_merges_saved_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"active_border": False, "unknown": 1}, f)
            with patch.object(vdm, "SETTINGS_FILE", path):
                settings = vdm.load_settings()
        self.assertFalse(settings["active_border"])
        self.assertNotIn("unknown", settings)

    def test_load_settings_rejects_non_bool_active_border(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"active_border": "false"}, f)
            with patch.object(vdm, "SETTINGS_FILE", path):
                settings = vdm.load_settings()
        # Invalid type falls back to default True.
        self.assertIs(settings["active_border"], True)

    def test_with_active_border_draws_electric_blue_edge(self):
        img = Image.new("RGB", (20, 10), "#112233")
        bordered = vdm.with_active_border(img, True)
        # #00b7ff
        self.assertEqual(bordered.getpixel((0, 0)), (0x00, 0xb7, 0xff))
        self.assertEqual(bordered.getpixel((10, 5)), (0x11, 0x22, 0x33))
        plain = vdm.with_active_border(img, False)
        self.assertIs(plain, img)

    def test_toggle_active_border_persists_and_refreshes(self):
        manager = vdm.VDM.__new__(vdm.VDM)
        manager.settings = {"active_border": True}
        manager._active_border_var = Mock()
        manager._active_border_var.get.return_value = False
        manager.panes = {1: Mock()}
        manager.refresh_panes = Mock()
        current = SimpleNamespace(number=1)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with patch.object(vdm, "SETTINGS_FILE", path), \
                    patch.object(vdm.VirtualDesktop, "current",
                                 return_value=current):
                manager.toggle_active_border()
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
        self.assertFalse(manager.settings["active_border"])
        self.assertFalse(saved["active_border"])
        manager.refresh_panes.assert_called_once_with(1)


class DesktopStayTests(unittest.TestCase):
    def test_menu_does_not_focus_a_window_on_another_desktop(self):
        manager = vdm.VDM.__new__(vdm.VDM)
        with patch.object(vdm, "AppView") as app_view, \
                patch.object(vdm.user32, "GetForegroundWindow", return_value=10), \
                patch.object(vdm.user32, "SetForegroundWindow") as focus:
            app_view.return_value.is_on_current_desktop.return_value = False
            manager._restore_foreground(42)
        focus.assert_not_called()

    def test_menu_restores_a_window_on_the_current_desktop(self):
        manager = vdm.VDM.__new__(vdm.VDM)
        with patch.object(vdm, "AppView") as app_view, \
                patch.object(vdm.user32, "GetForegroundWindow", return_value=10), \
                patch.object(vdm.user32, "SetForegroundWindow") as focus:
            app_view.return_value.is_on_current_desktop.return_value = True
            manager._restore_foreground(42)
        focus.assert_called_once_with(42)

    def test_menu_does_not_focus_a_closed_or_unknown_window(self):
        manager = vdm.VDM.__new__(vdm.VDM)
        with patch.object(vdm, "AppView", side_effect=RuntimeError("gone")), \
                patch.object(vdm.user32, "GetForegroundWindow", return_value=10), \
                patch.object(vdm.user32, "SetForegroundWindow") as focus:
            manager._restore_foreground(42)
        focus.assert_not_called()

    def test_move_window_restores_desktop_when_windows_follows_focus(self):
        """Moving a focused window often switches desktops; stay put."""
        manager = vdm.VDM.__new__(vdm.VDM)
        manager._hold_desktop = None
        manager.root = None  # no deferred after in unit tests

        desktop_state = {"n": 1}
        go_calls = []

        class FakeVD:
            def __init__(self, number: int):
                self.number = number

            @staticmethod
            def current():
                return FakeVD(desktop_state["n"])

            def go(self):
                go_calls.append(self.number)
                desktop_state["n"] = self.number

        def fake_appview(hwnd=None):
            view = Mock()

            def do_move(desktop):
                # Simulate Windows following the focused window.
                desktop_state["n"] = desktop.number

            view.move.side_effect = do_move
            return view

        with patch.object(vdm, "AppView", side_effect=fake_appview), \
                patch.object(vdm, "VirtualDesktop", FakeVD):
            manager.move_window(42, 3)

        self.assertEqual(desktop_state["n"], 1)
        self.assertEqual(go_calls, [1])
        self.assertEqual(manager._hold_desktop, (1, ANY, 3, ANY))

    def test_move_window_arms_no_hold_when_windows_did_not_follow(self):
        """Regression: a hold after every move snapped back user switches.

        If Windows stayed put there is nothing to correct, so nothing may be
        armed -- otherwise a deliberate switch to the move target within the
        hold window gets undone.
        """
        manager = vdm.VDM.__new__(vdm.VDM)
        manager._hold_desktop = None
        manager.root = None

        desktop_state = {"n": 1}

        class FakeVD:
            def __init__(self, number: int):
                self.number = number

            @staticmethod
            def current():
                return FakeVD(desktop_state["n"])

            def go(self):
                desktop_state["n"] = self.number

        def fake_appview(hwnd=None):
            view = Mock()
            view.move.side_effect = lambda desktop: None  # no follow
            return view

        with patch.object(vdm, "AppView", side_effect=fake_appview), \
                patch.object(vdm, "VirtualDesktop", FakeVD):
            moved = manager.move_window(42, 3)

        self.assertTrue(moved)
        self.assertEqual(desktop_state["n"], 1)
        self.assertIsNone(manager._hold_desktop)

    def test_move_window_reports_failure(self):
        manager = vdm.VDM.__new__(vdm.VDM)
        manager._hold_desktop = None
        manager.root = None
        current = SimpleNamespace(number=1)

        with patch.object(vdm, "AppView", side_effect=RuntimeError("nope")), \
                patch.object(vdm.VirtualDesktop, "current",
                             return_value=current):
            self.assertFalse(manager.move_window(42, 3))

    def test_reassert_hold_snaps_back_and_returns_stay_desktop(self):
        """Hold correction must return stay so tick never keeps stale cur."""
        manager = vdm.VDM.__new__(vdm.VDM)
        manager._hold_desktop = (1, time.monotonic() + 5, 3, 1000)
        desktop_state = {"n": 3}

        class FakeVD:
            def __init__(self, number: int):
                self.number = number

            @staticmethod
            def current():
                return FakeVD(desktop_state["n"])

            def go(self):
                desktop_state["n"] = self.number

        with patch.object(vdm, "VirtualDesktop", FakeVD), \
                patch.object(vdm, "last_input_tick", return_value=1000):
            result = manager._reassert_desktop_hold()

        self.assertEqual(result, 1)
        self.assertEqual(desktop_state["n"], 1)

    def test_reassert_hold_yields_to_a_user_switch_after_the_move(self):
        """The reported 'swaps desktops without asking' bug.

        The user pressing Win+Ctrl+Arrow to the move target used to be read as
        a Windows follow and undone. Fresh input since the move means the
        switch is theirs.
        """
        manager = vdm.VDM.__new__(vdm.VDM)
        manager._hold_desktop = (1, time.monotonic() + 5, 3, 1000)
        desktop_state = {"n": 3}

        class FakeVD:
            def __init__(self, number: int):
                self.number = number

            @staticmethod
            def current():
                return FakeVD(desktop_state["n"])

            def go(self):
                desktop_state["n"] = self.number

        with patch.object(vdm, "VirtualDesktop", FakeVD), \
                patch.object(vdm, "last_input_tick", return_value=4321):
            result = manager._reassert_desktop_hold()

        self.assertEqual(result, 3)          # left where the user put us
        self.assertEqual(desktop_state["n"], 3)
        self.assertIsNone(manager._hold_desktop)

    def test_reassert_hold_stops_watching_once_back_on_stay(self):
        """A satisfied hold must not linger and grab a later user switch."""
        manager = vdm.VDM.__new__(vdm.VDM)
        manager._hold_desktop = (1, time.monotonic() + 5, 3, 1000)
        current = SimpleNamespace(number=1)

        with patch.object(vdm.VirtualDesktop, "current", return_value=current):
            result = manager._reassert_desktop_hold()

        self.assertEqual(result, 1)
        self.assertIsNone(manager._hold_desktop)

    def test_reassert_hold_clears_on_user_switch_elsewhere(self):
        manager = vdm.VDM.__new__(vdm.VDM)
        manager._hold_desktop = (1, time.monotonic() + 5, 3, 1000)
        current = SimpleNamespace(number=2)  # neither stay nor moved_to

        with patch.object(vdm.VirtualDesktop, "current", return_value=current), \
                patch.object(vdm, "last_input_tick", return_value=1000):
            result = manager._reassert_desktop_hold()

        self.assertEqual(result, 2)
        self.assertIsNone(manager._hold_desktop)

    def test_reassert_hold_does_not_null_cur_on_error(self):
        manager = vdm.VDM.__new__(vdm.VDM)
        manager._hold_desktop = (1, time.monotonic() + 5, 3, 1000)

        with patch.object(vdm.VirtualDesktop, "current",
                          side_effect=RuntimeError("vd gone")):
            result = manager._reassert_desktop_hold()

        self.assertIsNone(result)  # signal unknown; caller keeps prior cur

    def test_keep_owned_skips_foreground_window(self):
        manager = vdm.VDM.__new__(vdm.VDM)
        manager._move_attempts = {}
        manager.move_window = Mock()

        dialog = SimpleNamespace(hwnd=200)
        windows = [(dialog, 1, r"C:\Apps\App\app.exe", "Save As")]

        owner_view = Mock()
        owner_view.desktop = SimpleNamespace(number=2)

        with patch.object(vdm, "movable_windows", return_value=windows), \
                patch.object(vdm.user32, "GetForegroundWindow",
                             return_value=200), \
                patch.object(vdm.user32, "GetWindow", return_value=99), \
                patch.object(vdm, "AppView", return_value=owner_view):
            manager.keep_owned_windows_together()

        manager.move_window.assert_not_called()

    def test_keep_owned_moves_background_dialog_to_owner_desktop(self):
        manager = vdm.VDM.__new__(vdm.VDM)
        manager._move_attempts = {}
        manager.move_window = Mock()

        dialog = SimpleNamespace(hwnd=200)
        windows = [(dialog, 1, r"C:\Apps\App\app.exe", "Save As")]

        owner_view = Mock()
        owner_view.desktop = SimpleNamespace(number=2)

        with patch.object(vdm, "movable_windows", return_value=windows), \
                patch.object(vdm.user32, "GetForegroundWindow",
                             return_value=1), \
                patch.object(vdm.user32, "GetWindow", return_value=99), \
                patch.object(vdm, "AppView", return_value=owner_view):
            manager.keep_owned_windows_together()

        manager.move_window.assert_called_once_with(200, 2)

    def test_keep_owned_gives_up_on_a_window_that_will_not_move(self):
        """Regression: an unmovable window was retried every single tick.

        Each retry could bounce the user's desktop, which is the 'swapping
        between panels' symptom in its most persistent form.
        """
        manager = vdm.VDM.__new__(vdm.VDM)
        manager._move_attempts = {}
        manager.move_window = Mock(return_value=False)  # never succeeds

        dialog = SimpleNamespace(hwnd=200)
        windows = [(dialog, 1, r"C:\Apps\App\app.exe", "Save As")]
        owner_view = Mock()
        owner_view.desktop = SimpleNamespace(number=2)

        with patch.object(vdm, "movable_windows", return_value=windows), \
                patch.object(vdm.user32, "GetForegroundWindow",
                             return_value=1), \
                patch.object(vdm.user32, "GetWindow", return_value=99), \
                patch.object(vdm, "AppView", return_value=owner_view):
            for _ in range(10):
                manager.keep_owned_windows_together()

        self.assertEqual(manager.move_window.call_count,
                         vdm.MAX_MOVE_ATTEMPTS)

    def test_keep_owned_forgets_attempts_once_a_move_succeeds(self):
        manager = vdm.VDM.__new__(vdm.VDM)
        manager._move_attempts = {}
        manager.move_window = Mock(return_value=True)

        dialog = SimpleNamespace(hwnd=200)
        windows = [(dialog, 1, r"C:\Apps\App\app.exe", "Save As")]
        owner_view = Mock()
        owner_view.desktop = SimpleNamespace(number=2)

        with patch.object(vdm, "movable_windows", return_value=windows), \
                patch.object(vdm.user32, "GetForegroundWindow",
                             return_value=1), \
                patch.object(vdm.user32, "GetWindow", return_value=99), \
                patch.object(vdm, "AppView", return_value=owner_view):
            for _ in range(10):
                manager.keep_owned_windows_together()

        # Still retried each tick, because each attempt reported success.
        self.assertEqual(manager.move_window.call_count, 10)
        self.assertEqual(manager._move_attempts, {})

    def test_launch_enforcement_leaves_the_foreground_window_alone(self):
        """Regression: moving the window an app just focused caused the
        'odd focus activity when some processes are launched' symptom."""
        manager = vdm.VDM.__new__(vdm.VDM)
        manager._launch_watches = [{
            "exe": vdm.norm_path(r"C:\Apps\Example\example.exe"),
            "target": 2,
            "known": set(),
            "until": time.monotonic() + 5,
        }]
        manager.move_window = Mock()

        new_window = SimpleNamespace(hwnd=101)
        windows = [(new_window, 1, r"C:\Apps\Example\example.exe", "Example")]

        with patch.object(vdm, "movable_windows", return_value=windows), \
                patch.object(vdm.user32, "GetForegroundWindow",
                             return_value=101):
            manager.enforce_launch_desktops()

        manager.move_window.assert_not_called()
        self.assertEqual(manager._launch_watches[0]["known"], {101})


def _auto_focus_manager(enabled=True):
    manager = vdm.VDM.__new__(vdm.VDM)
    manager.settings = {"auto_focus": enabled}
    manager._cpu_prev = {}
    manager._titles = {}
    manager._focus_candidate = None
    manager._last_auto_focus = 0.0
    manager._hold_desktop = None
    return manager


class AutoFocusTests(unittest.TestCase):
    """Auto focus: follow a desktop that starts showing activity."""

    def _windows(self, title="running: 40%"):
        app = SimpleNamespace(hwnd=300)
        return [(app, 2, r"C:\Apps\App\app.exe", title)]

    def test_disabled_by_default(self):
        self.assertFalse(vdm.DEFAULT_SETTINGS["auto_focus"])

    def test_does_nothing_when_disabled(self):
        manager = _auto_focus_manager(enabled=False)
        with patch.object(vdm.VirtualDesktop, "go") as go:
            result = manager.maybe_auto_focus(self._windows(), 1)
        self.assertIsNone(result)
        go.assert_not_called()

    def test_never_switches_while_the_user_is_working(self):
        manager = _auto_focus_manager()
        manager._titles = {300: "idle"}
        with patch.object(vdm, "idle_seconds", return_value=0.5), \
                patch.object(vdm.VirtualDesktop, "go") as go:
            result = manager.maybe_auto_focus(self._windows(), 1)
        self.assertIsNone(result)
        go.assert_not_called()

    def test_switches_after_sustained_activity_when_idle(self):
        manager = _auto_focus_manager()
        # Two busy windows on desktop 2, both churning their titles.
        first = SimpleNamespace(hwnd=300)
        second = SimpleNamespace(hwnd=301)
        manager._titles = {300: "old-a", 301: "old-b"}
        switched = []

        class FakeVD:
            def __init__(self, number=None):
                self.number = number

            def go(self):
                switched.append(self.number)

        def windows(tag):
            return [(first, 2, r"C:\a.exe", "a " + tag),
                    (second, 2, r"C:\b.exe", "b " + tag)]

        with patch.object(vdm, "idle_seconds", return_value=30.0), \
                patch.object(vdm, "VirtualDesktop", FakeVD), \
                patch.object(vdm, "pid_exe_for_hwnd",
                             return_value=(None, None)):
            first_tick = manager.maybe_auto_focus(windows("1"), 1)
            second_tick = manager.maybe_auto_focus(windows("2"), 1)

        # One winning tick is not enough; the second one fires.
        self.assertIsNone(first_tick)
        self.assertEqual(second_tick, 2)
        self.assertEqual(switched, [2])

    def test_cooldown_blocks_a_second_switch(self):
        manager = _auto_focus_manager()
        manager._last_auto_focus = time.monotonic()
        manager._titles = {300: "old"}
        with patch.object(vdm, "idle_seconds", return_value=30.0), \
                patch.object(vdm.VirtualDesktop, "go") as go:
            result = manager.maybe_auto_focus(self._windows("new"), 1)
        self.assertIsNone(result)
        go.assert_not_called()

    def test_quiet_desktops_do_not_trigger_a_switch(self):
        manager = _auto_focus_manager()
        manager._titles = {300: "steady"}
        with patch.object(vdm, "idle_seconds", return_value=30.0), \
                patch.object(vdm, "pid_exe_for_hwnd",
                             return_value=(None, None)), \
                patch.object(vdm.VirtualDesktop, "go") as go:
            for _ in range(5):
                result = manager.maybe_auto_focus(self._windows("steady"), 1)
        self.assertIsNone(result)
        go.assert_not_called()

    def test_activity_on_the_current_desktop_is_ignored(self):
        manager = _auto_focus_manager()
        manager._titles = {300: "old"}
        with patch.object(vdm, "pid_exe_for_hwnd", return_value=(None, None)):
            # windows live on desktop 2, and we are already on desktop 2
            scores = manager.desktop_activity(self._windows("new"), 2)
        self.assertEqual(scores, {})

    def test_cpu_burn_counts_as_activity(self):
        manager = _auto_focus_manager()
        pid = 4242
        # Pretend the process used a full CPU second over the last second.
        manager._cpu_prev = {pid: (0, time.monotonic() - 1.0)}
        manager._titles = {300: "steady"}
        with patch.object(vdm, "pid_exe_for_hwnd",
                          return_value=(pid, r"C:\a.exe")), \
                patch.object(vdm, "process_cpu_100ns", return_value=10_000_000):
            scores = manager.desktop_activity(self._windows("steady"), 1)
        self.assertIn(2, scores)
        self.assertGreater(scores[2], 50.0)

    def test_cpu_is_charged_once_per_process(self):
        manager = _auto_focus_manager()
        pid = 4242
        manager._cpu_prev = {pid: (0, time.monotonic() - 1.0)}
        two_windows = [(SimpleNamespace(hwnd=300), 2, r"C:\a.exe", "x"),
                       (SimpleNamespace(hwnd=301), 2, r"C:\a.exe", "y")]
        with patch.object(vdm, "pid_exe_for_hwnd",
                          return_value=(pid, r"C:\a.exe")), \
                patch.object(vdm, "process_cpu_100ns", return_value=10_000_000):
            scores = manager.desktop_activity(two_windows, 1)
        # ~100% once, not ~200%
        self.assertLess(scores[2], 150.0)

    def test_forgets_windows_that_have_closed(self):
        manager = _auto_focus_manager()
        manager._titles = {999: "gone", 300: "here"}
        with patch.object(vdm, "pid_exe_for_hwnd", return_value=(None, None)):
            manager.desktop_activity(self._windows(), 1)
        self.assertNotIn(999, manager._titles)


class RemoveDesktopTests(unittest.TestCase):
    def test_closing_a_desktop_reindexes_saved_sessions(self):
        """Desktops above the closed one shift down, so sessions must too."""
        manager = vdm.VDM.__new__(vdm.VDM)
        manager.thumbs = {1: "t1", 2: "t2", 3: "t3"}
        manager.sessions = {"1": ["a.exe"], "2": ["b.exe"], "3": ["c.exe"]}
        manager._focus_candidate = None
        removed = []

        class FakeVD:
            def __init__(self, number=None):
                self.number = number

            def remove(self, fallback=None):
                removed.append(self.number)

        with patch.object(vdm, "VirtualDesktop", FakeVD), \
                patch.object(vdm, "get_virtual_desktops",
                             return_value=[1, 2, 3]):
            manager.remove_desktop(2)

        self.assertEqual(removed, [2])
        self.assertEqual(manager.sessions, {"1": ["a.exe"], "2": ["c.exe"]})
        self.assertEqual(manager.thumbs, {1: "t1", 2: "t3"})

    def test_refuses_to_close_the_last_desktop(self):
        manager = vdm.VDM.__new__(vdm.VDM)
        manager.thumbs = {1: "t1"}
        manager.sessions = {"1": ["a.exe"]}
        manager._focus_candidate = None

        with patch.object(vdm, "get_virtual_desktops", return_value=[1]), \
                patch.object(vdm.VirtualDesktop, "remove") as remove:
            manager.remove_desktop(1)

        remove.assert_not_called()
        self.assertEqual(manager.sessions, {"1": ["a.exe"]})

    def test_sessions_are_untouched_when_removal_fails(self):
        manager = vdm.VDM.__new__(vdm.VDM)
        manager.thumbs = {1: "t1", 2: "t2"}
        manager.sessions = {"1": ["a.exe"], "2": ["b.exe"]}
        manager._focus_candidate = None

        class FakeVD:
            def __init__(self, number=None):
                self.number = number

            def remove(self, fallback=None):
                raise RuntimeError("com said no")

        with patch.object(vdm, "VirtualDesktop", FakeVD), \
                patch.object(vdm, "get_virtual_desktops", return_value=[1, 2]):
            manager.remove_desktop(2)

        self.assertEqual(manager.sessions, {"1": ["a.exe"], "2": ["b.exe"]})


class ContextMenuTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def test_repeated_dismissal_releases_menu_and_submenus(self):
        for _ in range(20):
            menu = tk.Menu(self.root, tearoff=False)
            submenu = tk.Menu(menu, tearoff=False)
            menu.add_cascade(label="Settings", menu=submenu)
            vdm._release_context_menu(menu)
            self.root.update_idletasks()
            self.assertFalse(menu.winfo_exists())
            self.assertFalse(submenu.winfo_exists())
        self.assertEqual(self.root.winfo_children(), [])

    def test_pending_selection_runs_before_menu_is_destroyed(self):
        selected = tk.BooleanVar(self.root)
        menu = tk.Menu(self.root, tearoff=False)
        menu.add_checkbutton(label="Highlight", variable=selected)
        self.root.after(0, menu.invoke, 0)
        vdm._release_context_menu(menu)
        self.root.update()
        self.assertTrue(selected.get())
        self.assertFalse(menu.winfo_exists())


class PathNormTests(unittest.TestCase):
    def test_norm_path_is_absolute_and_casefolded(self):
        a = vdm.norm_path(r"C:\Apps\Example\example.exe")
        b = vdm.norm_path(r"c:\apps\example\example.exe")
        self.assertEqual(a, b)
        self.assertTrue(os.path.isabs(a))


if __name__ == "__main__":
    unittest.main()
