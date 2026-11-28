"""Keep ordinary Windows task switching within the current virtual desktop."""

import ctypes
import logging
import winreg
from ctypes import wintypes

EXPLORER_ADVANCED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
DESKTOP_FILTERS = ("VirtualDesktopTaskbarFilter", "VirtualDesktopAltTabFilter")
log = logging.getLogger("vdm")


def configure_desktop_scope() -> bool:
    """Persist current-desktop taskbar/Alt+Tab filters for the logged-in user.

    Run once at startup, not on a timer: a later explicit Windows Settings
    change remains the user's choice. Never restart Explorer or move windows.
    """
    changed = False
    try:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, EXPLORER_ADVANCED,
            access=winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE,
        ) as key:
            for name in DESKTOP_FILTERS:
                try:
                    value, kind = winreg.QueryValueEx(key, name)
                except FileNotFoundError:
                    value, kind = None, None
                if value != 1 or kind != winreg.REG_DWORD:
                    winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, 1)
                    changed = True
                    log.info("set %s=1 (current desktop only)", name)
    except OSError:
        log.exception("could not configure current-desktop task switching")
        return False

    if changed:
        send = ctypes.windll.user32.SendMessageTimeoutW
        send.argtypes = (
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
            wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
        )
        send.restype = ctypes.c_ssize_t
        area = ctypes.create_unicode_buffer("VirtualDesktop")
        result = ctypes.c_size_t()
        # HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG.
        if not send(0xFFFF, 0x001A, 0, ctypes.addressof(area), 0x0002,
                    100, ctypes.byref(result)):
            log.warning("desktop filters saved; settings notification timed out")
    return True
