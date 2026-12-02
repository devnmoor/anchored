"""OS integration: which app is in front, which apps are open, and bringing an app forward.

Apps are identified by *process / application name* (e.g. "Code", "Google Chrome",
"WINWORD"), not window titles, so switching files inside your editor never looks like a
distraction.
"""

from __future__ import annotations

import os
import platform as _platform
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ActiveApp:
    name: str
    pid: int | None = None
    title: str = ""

    @property
    def is_self(self) -> bool:
        return self.pid is not None and self.pid == os.getpid()


class Platform(Protocol):
    name: str

    def active_app(self) -> ActiveApp | None:
        """The frontmost application, or None if it cannot be determined."""

    def open_apps(self) -> list[str]:
        """Names of applications with visible windows, sorted, without duplicates."""

    def activate(self, app_name: str) -> bool:
        """Bring an application to the front. Returns True on success."""

    def problems(self) -> list[str]:
        """Human-readable setup problems (missing permissions or tools)."""


def get_platform() -> Platform:
    system = _platform.system()
    if system == "Darwin":
        from anchored.platforms.macos import MacPlatform

        return MacPlatform()
    if system == "Windows":
        from anchored.platforms.windows import WindowsPlatform

        return WindowsPlatform()
    from anchored.platforms.linux import LinuxPlatform

    return LinuxPlatform()


def unique_sorted(names: list[str]) -> list[str]:
    seen: dict[str, str] = {}
    for n in names:
        n = n.strip()
        if n and n.casefold() not in seen:
            seen[n.casefold()] = n
    return sorted(seen.values(), key=str.casefold)
