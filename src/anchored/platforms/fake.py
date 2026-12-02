"""A scriptable platform for tests and demos (``anchored --demo``)."""

from __future__ import annotations

import threading

from anchored.platforms import ActiveApp


class FakePlatform:
    name = "Demo"

    def __init__(self, apps: list[str] | None = None, active: str | None = None) -> None:
        self.apps = apps or ["Code", "Google Chrome", "Slack", "Spotify"]
        self.active = active if active is not None else self.apps[0]
        self.activations: list[str] = []
        self._lock = threading.Lock()

    def set_active(self, name: str | None) -> None:
        with self._lock:
            self.active = name

    def active_app(self) -> ActiveApp | None:
        with self._lock:
            return ActiveApp(name=self.active) if self.active else None

    def open_apps(self) -> list[str]:
        return sorted(self.apps, key=str.casefold)

    def activate(self, app_name: str) -> bool:
        with self._lock:
            self.activations.append(app_name)
            self.active = app_name
        return True

    def problems(self) -> list[str]:
        return []
