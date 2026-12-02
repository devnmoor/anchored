"""User interfaces: a Tk desktop app and a terminal fallback."""

from __future__ import annotations

from dataclasses import dataclass

CONTEXTS = [
    "class assignment",
    "research",
    "independent project",
    "studying",
    "exam prep",
    "meeting prep",
    "work",
]
PRIORITIES = ["low", "medium", "high"]


@dataclass
class SetupResult:
    goal: str
    minutes: float
    main_app: str
    extra_apps: list[str]
    priority: str
    task_context: str
    focus_lock: bool = False
    gaze: bool = False
    room: str = ""
    display_name: str = ""
    api_key: str = ""

    @property
    def focus_apps(self) -> tuple[str, ...]:
        apps = [self.main_app] + [a for a in self.extra_apps if a.casefold() != self.main_app.casefold()]
        return tuple(dict.fromkeys(apps))


def match_app(entered: str, open_apps: list[str]) -> str | None:
    """Case-insensitive match against open apps, returning the exact process name."""
    entered = entered.strip().casefold()
    return next((a for a in open_apps if a.casefold() == entered), None)


def tk_available() -> bool:
    try:
        import tkinter

        root = tkinter.Tk()
        root.withdraw()
        root.destroy()
        return True
    except Exception:
        return False
