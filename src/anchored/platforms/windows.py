"""Windows: Win32 calls through ctypes (no extra packages needed)."""

from __future__ import annotations

import ctypes
import logging
import ntpath
from ctypes import wintypes

from anchored.platforms import ActiveApp, unique_sorted

log = logging.getLogger(__name__)

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SW_RESTORE = 9
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
VK_MENU = 0x12
KEYEVENTF_KEYUP = 0x0002

# UWP apps (Settings, Calculator, ...) are hosted by this process; use the window title.
_HOSTS = {"applicationframehost"}


def exe_to_name(path: str) -> str:
    base = ntpath.basename(path)
    stem, ext = ntpath.splitext(base)
    return stem if ext.lower() == ".exe" else base


class WindowsPlatform:
    name = "Windows"

    def __init__(self) -> None:
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u, k = self.user32, self.kernel32
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.IsIconic.argtypes = [wintypes.HWND]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.BringWindowToTop.argtypes = [wintypes.HWND]
        u.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetWindow.restype = wintypes.HWND
        u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.GetWindowLongW.restype = wintypes.LONG
        u.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
        self._enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u.EnumWindows.argtypes = [self._enum_proc, wintypes.LPARAM]
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        k.CloseHandle.argtypes = [wintypes.HANDLE]

    # --- low-level helpers -------------------------------------------------------------

    def _pid(self, hwnd: int) -> int:
        pid = wintypes.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def _title(self, hwnd: int) -> str:
        n = self.user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        self.user32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def _exe(self, pid: int) -> str | None:
        handle = self.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            size = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(size.value)
            if self.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return buf.value
            return None
        finally:
            self.kernel32.CloseHandle(handle)

    def _app_for(self, hwnd: int) -> ActiveApp | None:
        if not hwnd:
            return None
        pid = self._pid(hwnd)
        title = self._title(hwnd)
        exe = self._exe(pid)
        if not exe:
            return ActiveApp(name=title, pid=pid, title=title) if title else None
        name = exe_to_name(exe)
        if name.lower() in _HOSTS and title:
            name = title
        return ActiveApp(name=name, pid=pid, title=title)

    def _top_level_windows(self) -> list[int]:
        found: list[int] = []

        def callback(hwnd: int, _lparam: int) -> bool:
            u = self.user32
            if (
                u.IsWindowVisible(hwnd)
                and not u.GetWindow(hwnd, GW_OWNER)
                and not (u.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW)
                and u.GetWindowTextLengthW(hwnd) > 0
            ):
                found.append(hwnd)
            return True

        self.user32.EnumWindows(self._enum_proc(callback), 0)
        return found

    # --- Platform API ---------------------------------------------------------------------

    def active_app(self) -> ActiveApp | None:
        try:
            return self._app_for(self.user32.GetForegroundWindow())
        except OSError as exc:  # pragma: no cover - defensive
            log.debug("active_app failed: %s", exc)
            return None

    def open_apps(self) -> list[str]:
        names = []
        for hwnd in self._top_level_windows():
            app = self._app_for(hwnd)
            if app and app.name:
                names.append(app.name)
        return unique_sorted(names)

    def activate(self, app_name: str) -> bool:
        target = app_name.casefold()
        for hwnd in self._top_level_windows():
            app = self._app_for(hwnd)
            if app and app.name.casefold() == target:
                u = self.user32
                if u.IsIconic(hwnd):
                    u.ShowWindow(hwnd, SW_RESTORE)
                # Windows only lets the foreground process change focus; a synthetic Alt
                # press is the documented-in-practice way to be allowed to do it.
                u.keybd_event(VK_MENU, 0, 0, 0)
                u.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
                u.BringWindowToTop(hwnd)
                return bool(u.SetForegroundWindow(hwnd))
        return False

    def problems(self) -> list[str]:
        return []
