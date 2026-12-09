"""Linux (X11): xprop for detection, wmctrl or xdotool for activation.

Wayland compositors do not expose the focused window to other programs, so on Wayland
Anchored falls back to XWayland information where available.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess

from anchored.platforms import ActiveApp, unique_sorted

_WINDOW_ID = re.compile(r"0x[0-9a-fA-F]+")
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')


def _run(args: list[str]) -> str | None:
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def parse_wm_class(text: str) -> str | None:
    """`WM_CLASS(STRING) = "code", "Code"` -> "Code" (the class, which names the app)."""
    for line in text.splitlines():
        if line.startswith("WM_CLASS"):
            parts = _QUOTED.findall(line)
            if parts:
                return parts[-1]
    return None


def parse_pid(text: str) -> int | None:
    for line in text.splitlines():
        if line.startswith("_NET_WM_PID"):
            m = re.search(r"=\s*(\d+)", line)
            if m:
                return int(m.group(1))
    return None


def parse_window_ids(text: str) -> list[str]:
    _, _, rhs = text.partition("#")
    return [w for w in _WINDOW_ID.findall(rhs) if int(w, 16) != 0]


class LinuxPlatform:
    name = "Linux"

    def active_app(self) -> ActiveApp | None:
        out = _run(["xprop", "-root", "_NET_ACTIVE_WINDOW"])
        if not out:
            return None
        ids = parse_window_ids(out)
        if not ids:
            return None
        return self._describe(ids[0])

    def _describe(self, window_id: str) -> ActiveApp | None:
        out = _run(["xprop", "-id", window_id, "WM_CLASS", "_NET_WM_PID"])
        if not out:
            return None
        name = parse_wm_class(out)
        if not name:
            return None
        return ActiveApp(name=name, pid=parse_pid(out))

    def open_apps(self) -> list[str]:
        out = _run(["xprop", "-root", "_NET_CLIENT_LIST"])
        if not out:
            return []
        names = []
        for wid in parse_window_ids(out):
            app = self._describe(wid)
            if app:
                names.append(app.name)
        return unique_sorted(names)

    def activate(self, app_name: str) -> bool:
        if shutil.which("wmctrl") and _run(["wmctrl", "-x", "-a", app_name]) is not None:
            return True
        if shutil.which("xdotool"):
            return (
                _run(["xdotool", "search", "--onlyvisible", "--class", app_name, "windowactivate"])
                is not None
            )
        return False

    def problems(self) -> list[str]:
        issues = []
        if not shutil.which("xprop"):
            issues.append("Install xprop (package x11-utils) so Anchored can see the active window.")
        if not (shutil.which("wmctrl") or shutil.which("xdotool")):
            issues.append("Install wmctrl or xdotool to use focus lock.")
        if os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("DISPLAY"):
            issues.append("Wayland without XWayland: the active window can't be detected.")
        elif not issues and self.active_app() is None:
            issues.append("Couldn't read the active window (is an X11 window manager running?).")
        return issues
