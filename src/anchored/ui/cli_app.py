"""Terminal interface: works anywhere Python runs, no window system needed."""

from __future__ import annotations

import queue
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

from anchored.platforms import Platform
from anchored.report import fmt_clock, fmt_span, session_summary
from anchored.runner import Runner
from anchored.settings import Settings
from anchored.ui import CONTEXTS, PRIORITIES, SetupResult, match_app

STATUS_EVERY = 60.0


def _ask(prompt: str, valid: Callable[[str], str | None], input_fn=input) -> str:
    while True:
        raw = input_fn(prompt).strip()
        err = valid(raw)
        if err is None:
            return raw
        print(err)


def prompt_setup(
    settings: Settings, platform: Platform, prefill: dict[str, Any], input_fn=input
) -> SetupResult:
    print("Hello! Welcome to Anchored.\n")
    goal = prefill.get("goal") or _ask(
        "What are you working on? (e.g. finishing the lit review section)\n> ",
        lambda s: None if s else "Tell me what you're working on.",
        input_fn,
    )

    def check_minutes(s: str) -> str | None:
        try:
            m = float(s)
        except ValueError:
            return "Enter a number of minutes."
        if m < settings.min_session_minutes:
            return f"You need to anchor in for at least {settings.min_session_minutes:g} minutes."
        return None

    minutes = prefill.get("minutes")
    if minutes is None or check_minutes(str(minutes)):
        if minutes is not None:
            print(check_minutes(str(minutes)))
        minutes = float(_ask("How many minutes of focus?\n> ", check_minutes, input_fn))

    open_apps = platform.open_apps()
    apps = prefill.get("apps") or []
    main = match_app(apps[0], open_apps) if apps else None
    if main is None:
        if apps:
            print(f"'{apps[0]}' isn't open right now.")
        main_raw = _ask(
            "Which app should you be focused on?\n> ",
            lambda s: (
                None
                if match_app(s, open_apps)
                else f"'{s}' isn't open. Open apps: {', '.join(open_apps) or '(none detected)'}"
            ),
            input_fn,
        )
        main = match_app(main_raw, open_apps) or main_raw
        extras_raw = input_fn("Any other apps that count as focus? (comma-separated, Enter to skip)\n> ")
        extras = [a.strip() for a in extras_raw.split(",") if a.strip()]
    else:
        extras = list(apps[1:])
    extras = [match_app(a, open_apps) or a for a in extras]

    priority = (
        prefill.get("priority")
        or _ask(
            "How urgent is this? (low/medium/high)\n> ",
            lambda s: None if s.lower() in PRIORITIES else "Type low, medium or high.",
            input_fn,
        ).lower()
    )
    context = prefill.get("context")
    if context is None:
        context = input_fn(f"What's this for? (e.g. {', '.join(CONTEXTS[:4])})\n> ").strip()
    return SetupResult(
        goal=goal,
        minutes=float(minutes),
        main_app=main,
        extra_apps=extras,
        priority=priority,
        task_context=context,
        focus_lock=bool(prefill.get("focus_lock")),
        gaze=bool(prefill.get("gaze")),
        room=prefill.get("room") or "",
        display_name=prefill.get("name") or "",
    )


class TerminalSession:
    """Main-thread loop: prints what the runner says, reads commands from stdin."""

    def __init__(self, runner: Runner) -> None:
        self.runner = runner
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.alert: dict[str, Any] | None = None
        self.in_break = False
        self.break_over = False

    def _reader(self) -> None:
        for line in sys.stdin:
            self.lines.put(line.strip().lower())
        self.lines.put(None)

    def _print_status(self) -> None:
        snap = self.runner.snapshot()
        state = snap["state"]
        extra = ""
        if state == "distracted":
            extra = f", away {fmt_clock(snap['distracted_seconds'])}"
        if snap["peers_total"]:
            extra += f", {snap['peers_focused']}/{snap['peers_total']} friends focused"
        print(
            f"[{state}] {fmt_clock(snap['remaining_seconds'])} of focus left{extra} "
            f"(distractions: {snap['distractions']}, break bank: {snap['break_bank_seconds'] / 60:.0f} min)"
        )

    def _help(self) -> None:
        print("Commands: [s]tatus, [b]reak, [e]nd session, Enter to answer a prompt.")

    def run(self) -> dict[str, Any] | None:
        self.runner.start()
        threading.Thread(target=self._reader, daemon=True).start()
        snap = self.runner.snapshot()
        print(f"\nAnchored in on “{snap['goal']}” in {snap['main_app']}. Go!")
        self._help()
        next_status = time.monotonic() + STATUS_EVERY
        try:
            while True:
                try:
                    kind, data = self.runner.ui.get(timeout=0.25)
                    if self._on_command(kind, data):
                        return data
                except queue.Empty:
                    pass
                try:
                    self._on_line(self.lines.get_nowait())
                except queue.Empty:
                    pass
                if time.monotonic() >= next_status:
                    next_status = time.monotonic() + STATUS_EVERY
                    self._print_status()
        except KeyboardInterrupt:
            print("\nEnding session...")
            self.runner.end_session()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                try:
                    kind, data = self.runner.ui.get(timeout=0.5)
                except queue.Empty:
                    continue
                if kind == "finished":
                    self._on_command(kind, data)
                    return data
            return self.runner.finished_summary

    def _on_command(self, kind: str, data: dict[str, Any]) -> bool:
        if kind == "notice":
            print(f"(note) {data['text']}")
        elif kind == "alert_open":
            self.alert = data
            print("\n" + "=" * 70 + "\nAnchored: picking up where you left off...")
        elif kind == "alert_message" and self.alert and data["alert_id"] == self.alert["alert_id"]:
            print("\n" + data["text"] + "\n")
            offer = self.alert.get("break_offer_seconds")
            options = f"[Enter] back to {self.alert['main_app']}"
            if offer:
                options += f"   [b] take a {fmt_span(offer)} break"
            print(options + "\n" + "=" * 70)
        elif kind == "alert_close":
            if self.alert:
                print("Welcome back.")
            self.alert = None
        elif kind == "break_start":
            self.in_break = True
            print(f"Break: {fmt_span(data['seconds'])}. Press Enter to come back early.")
        elif kind == "break_end":
            self.in_break = False
            self.break_over = True
            print(f"Break's over. Press Enter to jump back to {data['main_app']}.")
        elif kind == "returned" and data["after"] == "alert":
            print(f"Back in {data['latency']:.0f}s. Nice.")
        elif kind == "finished":
            print(session_summary(data))
            return True
        return False

    def _on_line(self, line: str | None) -> None:
        r = self.runner
        if line is None:  # stdin closed
            return
        if self.alert is not None:
            choice = "break" if line == "b" and self.alert.get("break_offer_seconds") else "continue"
            r.dismiss_alert(self.alert["alert_id"], choice)
            self.alert = None
        elif self.in_break:
            r.end_break()
        elif self.break_over:
            self.break_over = False
            r.back_to_work()
        elif line == "s":
            self._print_status()
        elif line == "b":
            if not r.take_break():
                print("No break banked yet: you earn 1 minute for every 5 focused minutes.")
        elif line == "e":
            r.end_session()
        else:
            self._help()
