"""The session state machine.

This module is deliberately pure: no threads, no clocks, no OS calls. The runner feeds it
observations ("which app is in front, is the person at the screen") with a timestamp, and it
returns events. That keeps every rule testable with a fake clock.

States::

    FOCUSED ──leave focus app──▶ DISTRACTED ──away too long──▶ ALERT
       ▲                            │                            │
       └────────come back───────────┘          continue ┌────────┴────────┐ break
       ▲                                                ▼                 ▼
       └──────────stay back `sustain` seconds─────── RECOVERING ◀──────── BREAK
                                                        │ no return by timeout
                                                        ▼
                                                    DISTRACTED

Focus time only accumulates while you are in a focus app, so a 25-minute session means 25
minutes of actual focus. Breaks are earned from focus time.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class State(str, Enum):
    FOCUSED = "focused"
    DISTRACTED = "distracted"
    ALERT = "alert"
    RECOVERING = "recovering"
    BREAK = "break"
    FINISHED = "finished"


@dataclass(frozen=True)
class Observation:
    app: str | None  # frontmost app; None when it could not be read
    is_self: bool = False  # Anchored's own window is in front
    present: bool | None = None  # webcam presence; None when not tracked


@dataclass(frozen=True)
class SessionPlan:
    goal: str
    focus_apps: tuple[str, ...]  # the first one is the main app
    total_seconds: float
    priority: str = "medium"
    task_context: str = ""

    def __post_init__(self) -> None:
        if not self.focus_apps:
            raise ValueError("at least one focus app is required")
        if self.total_seconds <= 0:
            raise ValueError("session length must be positive")

    @property
    def main_app(self) -> str:
        return self.focus_apps[0]


@dataclass(frozen=True)
class Rules:
    distraction_limit: float = 300.0
    sustain: float = 45.0
    return_timeout: float = 300.0
    break_ratio: float = 0.2
    break_seconds: float = 300.0
    reset_break_seconds: float = 120.0
    max_tick_gap: float = 5.0  # larger gaps (laptop asleep) never count as focus

    @classmethod
    def from_settings(cls, s: Any) -> Rules:
        return cls(
            distraction_limit=s.distraction_limit_seconds,
            sustain=s.sustain_seconds,
            return_timeout=s.return_timeout_seconds,
            break_ratio=s.break_ratio,
            break_seconds=s.break_minutes * 60,
            reset_break_seconds=s.reset_break_minutes * 60,
        )


# --- Events -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Distracted:
    at: float
    app: str | None
    source: str  # "app" (switched away) or "away" (left the screen)


@dataclass(frozen=True)
class Refocused:
    at: float
    away_seconds: float


@dataclass(frozen=True)
class AlertDue:
    at: float
    alert_id: str
    app: str | None
    source: str
    away_seconds: float


@dataclass(frozen=True)
class Returned:
    at: float
    latency: float
    after: str  # "alert" or "break"
    alert_id: str | None


@dataclass(frozen=True)
class ReturnTimedOut:
    at: float
    after: str
    alert_id: str | None


@dataclass(frozen=True)
class BreakStarted:
    at: float
    seconds: float
    from_alert: bool


@dataclass(frozen=True)
class BreakEnded:
    at: float
    early: bool


@dataclass(frozen=True)
class Finished:
    at: float
    completed: bool


Event = Distracted | Refocused | AlertDue | Returned | ReturnTimedOut | BreakStarted | BreakEnded | Finished


@dataclass
class Counters:
    distractions: int = 0
    alerts: int = 0
    breaks: int = 0
    returns: int = 0
    timeouts: int = 0
    return_latencies: list[float] = field(default_factory=list)


class SessionEngine:
    def __init__(self, plan: SessionPlan, rules: Rules, now: float) -> None:
        self.plan = plan
        self.rules = rules
        self._focus_set = {a.casefold() for a in plan.focus_apps}
        self.state = State.FOCUSED
        self.started_at = now
        self.last_tick = now
        self.focus_seconds = 0.0
        self.break_bank = 0.0
        self.counters = Counters()
        self.finished_at: float | None = None
        self.completed = False
        # distraction
        self.distraction_start: float | None = None
        self.distraction_app: str | None = None
        self.distraction_source = "app"
        # alert / recovery
        self.alert_id: str | None = None
        self.alert_shown_at: float | None = None
        self.recover_ref: float | None = None
        self.recover_after: str | None = None
        self.stint_start: float | None = None
        # break
        self.break_end: float | None = None
        self.break_deducted = 0.0
        self.break_from_alert = False

    # --- helpers -------------------------------------------------------------------------

    def is_focus_app(self, app: str | None) -> bool:
        return app is not None and app.casefold() in self._focus_set

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.plan.total_seconds - self.focus_seconds)

    def _add_focus(self, dt: float, now: float, events: list[Event]) -> None:
        if dt <= 0:
            return
        self.focus_seconds += dt
        self.break_bank += dt * self.rules.break_ratio
        if self.focus_seconds >= self.plan.total_seconds:
            if self.state in (State.ALERT, State.RECOVERING) and self.stint_start is not None:
                self._complete_return(now, events)
            self._finish(now, completed=True, events=events)

    def _finish(self, now: float, completed: bool, events: list[Event]) -> None:
        self.state = State.FINISHED
        self.finished_at = now
        self.completed = completed
        events.append(Finished(now, completed))

    def _start_distraction(self, now: float, app: str | None, source: str) -> None:
        self.state = State.DISTRACTED
        self.distraction_start = now
        self.distraction_app = app
        self.distraction_source = source

    def _complete_return(self, now: float, events: list[Event]) -> None:
        assert self.stint_start is not None and self.recover_ref is not None
        latency = max(0.0, self.stint_start - self.recover_ref)
        events.append(Returned(now, latency, self.recover_after or "alert", self.alert_id))
        self.counters.returns += 1
        if self.recover_after == "alert":
            self.counters.return_latencies.append(latency)
        self.state = State.FOCUSED
        self.alert_id = None
        self.alert_shown_at = None
        self.recover_ref = None
        self.recover_after = None
        self.stint_start = None

    # --- main entry point ----------------------------------------------------------------

    def tick(self, now: float, obs: Observation) -> list[Event]:
        events: list[Event] = []
        if self.state == State.FINISHED:
            return events
        dt = now - self.last_tick
        self.last_tick = now
        if dt < 0 or dt > self.rules.max_tick_gap:
            dt = 0.0

        if self.state == State.BREAK:
            assert self.break_end is not None
            if now >= self.break_end:
                events.extend(self._end_break(now, early=False))
            return events

        in_app = self.is_focus_app(obs.app)
        focused = in_app and obs.present is not False
        unknown = obs.app is None or obs.is_self

        if self.state == State.FOCUSED:
            if focused or unknown:
                self._add_focus(dt, now, events)
            else:
                source = "away" if in_app else "app"
                self._start_distraction(now, obs.app, source)
                self.counters.distractions += 1
                events.append(Distracted(now, obs.app, source))

        elif self.state == State.DISTRACTED:
            assert self.distraction_start is not None
            away = now - self.distraction_start
            if focused:
                self.state = State.FOCUSED
                self.distraction_start = None
                events.append(Refocused(now, away))
            else:
                if not unknown:
                    if not in_app:
                        self.distraction_app = obs.app
                    self.distraction_source = "away" if in_app else "app"
                if away >= self.rules.distraction_limit:
                    self.state = State.ALERT
                    self.alert_id = uuid.uuid4().hex[:12]
                    self.alert_shown_at = None
                    self.counters.alerts += 1
                    events.append(
                        AlertDue(now, self.alert_id, self.distraction_app, self.distraction_source, away)
                    )

        elif self.state == State.ALERT:
            # Only once the message is on screen. If the person goes back on their own
            # (e.g. in terminal mode, without answering) that still counts as a return.
            if self.alert_shown_at is not None and not unknown:
                self.recover_ref = self.alert_shown_at
                self.recover_after = "alert"
                self._track_return(now, dt, focused, obs, events, timeout=None)

        elif self.state == State.RECOVERING:
            if unknown:
                self._check_timeout(now, obs, events)
            else:
                self._track_return(now, dt, focused, obs, events, timeout=self.rules.return_timeout)

        return events

    def _track_return(
        self,
        now: float,
        dt: float,
        focused: bool,
        obs: Observation,
        events: list[Event],
        timeout: float | None,
    ) -> None:
        if focused:
            if self.stint_start is None:
                self.stint_start = now
            sustained = now - self.stint_start >= self.rules.sustain
            if sustained:
                self._complete_return(now, events)
            self._add_focus(dt, now, events)
        else:
            self.stint_start = None
            if timeout is not None:
                self._check_timeout(now, obs, events)

    def _check_timeout(self, now: float, obs: Observation, events: list[Event]) -> None:
        if self.recover_ref is None or now - self.recover_ref < self.rules.return_timeout:
            return
        events.append(ReturnTimedOut(now, self.recover_after or "alert", self.alert_id))
        self.counters.timeouts += 1
        in_app = self.is_focus_app(obs.app)
        app = None if in_app or obs.is_self else obs.app
        self._start_distraction(now, app or self.distraction_app, "away" if in_app else "app")
        self.alert_id = None
        self.alert_shown_at = None
        self.recover_ref = None
        self.recover_after = None
        self.stint_start = None

    # --- actions from the UI ------------------------------------------------------------

    def alert_shown(self, now: float, alert_id: str) -> None:
        if self.state == State.ALERT and alert_id == self.alert_id and self.alert_shown_at is None:
            self.alert_shown_at = now

    def dismiss_alert(self, now: float, choice: str) -> list[Event]:
        if self.state != State.ALERT:
            return []
        if choice == "break":
            return self.start_break(now, from_alert=True)
        self.state = State.RECOVERING
        self.recover_ref = now
        self.recover_after = "alert"
        self.stint_start = None
        return []

    def break_offer(self, from_alert: bool) -> float | None:
        """Length of break on offer right now, in seconds, or None if none is available."""
        if self.break_bank >= 60:
            return min(self.break_bank, self.rules.break_seconds)
        if from_alert:
            return self.rules.reset_break_seconds
        return None

    def start_break(self, now: float, from_alert: bool = False) -> list[Event]:
        if self.state in (State.FINISHED, State.BREAK):
            return []
        if self.state == State.ALERT and not from_alert:
            return []
        length = self.break_offer(from_alert)
        if length is None:
            return []
        self.break_deducted = min(self.break_bank, length)
        self.break_bank -= self.break_deducted
        self.break_from_alert = from_alert
        self.state = State.BREAK
        self.break_end = now + length
        self.counters.breaks += 1
        self.distraction_start = None
        self.stint_start = None
        if not from_alert:
            self.alert_id = None
        return [BreakStarted(now, length, from_alert)]

    def end_break(self, now: float) -> list[Event]:
        if self.state != State.BREAK:
            return []
        return self._end_break(now, early=True)

    def _end_break(self, now: float, early: bool) -> list[Event]:
        assert self.break_end is not None
        if early:
            self.break_bank += min(self.break_deducted, max(0.0, self.break_end - now))
        self.break_end = None
        self.break_deducted = 0.0
        self.state = State.RECOVERING
        self.recover_ref = now
        self.recover_after = "break"
        self.alert_id = None
        self.alert_shown_at = None
        self.stint_start = None
        self.last_tick = now
        return [BreakEnded(now, early)]

    def end_session(self, now: float) -> list[Event]:
        if self.state == State.FINISHED:
            return []
        events: list[Event] = []
        self._finish(now, completed=self.focus_seconds >= self.plan.total_seconds, events=events)
        return events

    # --- for the UI -----------------------------------------------------------------------

    def snapshot(self, now: float) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "goal": self.plan.goal,
            "main_app": self.plan.main_app,
            "focus_seconds": self.focus_seconds,
            "remaining_seconds": self.remaining_seconds,
            "total_seconds": self.plan.total_seconds,
            "break_bank_seconds": self.break_bank,
            "break_offer_seconds": self.break_offer(from_alert=False),
            "break_remaining_seconds": (
                max(0.0, self.break_end - now) if self.break_end is not None else None
            ),
            "distracted_seconds": (
                now - self.distraction_start
                if self.state == State.DISTRACTED and self.distraction_start is not None
                else 0.0
            ),
            "distractions": self.counters.distractions,
            "alerts": self.counters.alerts,
            "breaks": self.counters.breaks,
        }
