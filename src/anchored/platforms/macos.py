"""macOS: AppleScript through System Events (needs Automation permission for your terminal or app)."""

from __future__ import annotations

import logging
import os
import subprocess

from anchored.platforms import ActiveApp, unique_sorted

log = logging.getLogger(__name__)

_ACTIVE = """
tell application "System Events"
    set p to first application process whose frontmost is true
    return (name of p) & "\\n" & (unix id of p)
end tell
"""

_OPEN = """
tell application "System Events"
    set names to name of every application process whose background only is false
end tell
set AppleScript's text item delimiters to linefeed
return names as text
"""


def _quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


class MacPlatform:
    name = "macOS"

    def __init__(self) -> None:
        self._last_error = ""

    def _osascript(self, script: str) -> str | None:
        try:
            result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=3)
        except (OSError, subprocess.TimeoutExpired) as exc:
            self._last_error = str(exc)
            return None
        if result.returncode != 0:
            self._last_error = result.stderr.strip()
            log.debug("osascript failed: %s", self._last_error)
            return None
        return result.stdout.strip()

    def active_app(self) -> ActiveApp | None:
        out = self._osascript(_ACTIVE)
        if not out:
            return None
        name, _, pid = out.partition("\n")
        try:
            return ActiveApp(name=name.strip(), pid=int(pid.strip()))
        except ValueError:
            return ActiveApp(name=name.strip())

    def open_apps(self) -> list[str]:
        out = self._osascript(_OPEN)
        return unique_sorted(out.splitlines()) if out else []

    def activate(self, app_name: str) -> bool:
        script = (
            'tell application "System Events" to set frontmost of '
            f"(first application process whose name is {_quote(app_name)}) to true"
        )
        return self._osascript(script) is not None

    def activate_self(self) -> bool:
        """Bring Anchored's own window forward (used when the alert opens)."""
        script = (
            'tell application "System Events" to set frontmost of '
            f"(first application process whose unix id is {os.getpid()}) to true"
        )
        return self._osascript(script) is not None

    def problems(self) -> list[str]:
        if self.active_app() is None:
            return [
                "Anchored can't read the frontmost app. In System Settings > Privacy & Security > "
                "Automation, allow your terminal (or Anchored) to control System Events."
                + (f" ({self._last_error})" if self._last_error else "")
            ]
        return []
