"""Runs a session: polls the OS, drives the state machine, and talks to the UI.

The monitor loop runs on a background thread. The UI (Tk or terminal) receives commands
through ``ui_queue`` and calls the action methods (``dismiss_alert``, ``take_break``...),
which are safe to call from any thread.
"""

from __future__ import annotations

import logging
import queue
import statistics
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from anchored import session as s
from anchored.capture import ScreenCapturer
from anchored.gaze import PresenceDetector
from anchored.history import History, progress_summary
from anchored.learning import StyleLearner
from anchored.messages import AlertContext, MessageGenerator
from anchored.platforms import Platform
from anchored.settings import Settings
from anchored.social import SharedSession
from anchored.styles import available_styles

log = logging.getLogger(__name__)


@dataclass
class PendingAlert:
    record: dict[str, Any]
    style: str
    forced: bool = False


class Runner:
    def __init__(
        self,
        settings: Settings,
        plan: s.SessionPlan,
        platform: Platform,
        learner: StyleLearner,
        generator: MessageGenerator,
        capturer: ScreenCapturer,
        history: History,
        ui_queue: queue.Queue | None = None,
        clock: Callable[[], float] = time.time,
        social: SharedSession | None = None,
        presence: PresenceDetector | None = None,
        async_messages: bool = True,
    ) -> None:
        self.settings = settings
        self.plan = plan
        self.platform = platform
        self.learner = learner
        self.generator = generator
        self.capturer = capturer
        self.history = history
        self.ui: queue.Queue = ui_queue if ui_queue is not None else queue.Queue()
        self.clock = clock
        self.social = social
        self.presence = presence
        self.async_messages = async_messages

        self.session_id = uuid.uuid4().hex[:12]
        self.engine = s.SessionEngine(plan, s.Rules.from_settings(settings), clock())
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._alert: PendingAlert | None = None
        self._next_focus_capture = 0.0
        self._next_lock = 0.0
        self._last_obs = s.Observation(app=plan.main_app)
        self.finished_summary: dict[str, Any] | None = None

    # --- lifecycle --------------------------------------------------------------------------

    def start(self, background: bool = True) -> None:
        if self.social is not None:
            self.social.start(lambda: self.engine.state.value)
        if self.presence is not None and not self.presence.start():
            self._notice("Webcam presence is off: " + (self.presence.error or "camera unavailable"))
            self.presence = None
        if not self.generator.enabled:
            self._notice("No OPENAI_API_KEY found, so alerts will use built-in messages.")
        if background:
            self._thread = threading.Thread(target=self._loop, name="anchored-monitor", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:  # keep the session alive no matter what
                log.exception("monitor step failed")
            if self.engine.state == s.State.FINISHED:
                break
            self._stop.wait(self.settings.poll_interval_seconds)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)

    # --- one poll ---------------------------------------------------------------------------

    def _observe(self, now: float) -> s.Observation:
        try:
            app = self.platform.active_app()
        except Exception:
            log.exception("active_app failed")
            app = None
        present = self.presence.present(now, self.settings.away_grace_seconds) if self.presence else None
        if app is None:
            return s.Observation(app=None, present=present)
        return s.Observation(app=app.name, is_self=app.is_self, present=present)

    def step(self) -> None:
        now = self.clock()
        obs = self._observe(now)
        with self._lock:  # tick and handle together, so UI actions can't slip in between
            events = self.engine.tick(now, obs)
            self._last_obs = obs
            self._handle(events)
        self._maybe_capture_focus(now, obs)
        self._maybe_lock(now, obs)

    def _maybe_capture_focus(self, now: float, obs: s.Observation) -> None:
        if self.engine.state != s.State.FOCUSED or not self.engine.is_focus_app(obs.app):
            return
        if now >= self._next_focus_capture:
            self._next_focus_capture = now + self.settings.focus_capture_interval_seconds
            self.capturer.capture("last_focus")

    def _maybe_lock(self, now: float, obs: s.Observation) -> None:
        if not self.settings.focus_lock or obs.app is None or obs.is_self:
            return
        if self.engine.is_focus_app(obs.app):
            return
        e = self.engine
        if e.state == s.State.DISTRACTED and e.distraction_start is not None:
            since = e.distraction_start
        elif e.state == s.State.RECOVERING and e.recover_ref is not None:
            since = e.recover_ref
        else:
            return
        if now - since >= self.settings.lock_grace_seconds and now >= self._next_lock:
            self._next_lock = now + self.settings.lock_grace_seconds
            if self.platform.activate(self.plan.main_app):
                if e.state == s.State.RECOVERING and self._alert is not None:
                    self._alert.forced = True
            else:
                self._notice(f"Focus lock couldn't bring {self.plan.main_app} to the front.")

    # --- events -----------------------------------------------------------------------------

    def _handle(self, events: list[s.Event]) -> None:
        with self._lock:
            for ev in events:
                self._handle_one(ev)

    def _handle_one(self, ev: s.Event) -> None:
        if isinstance(ev, s.Refocused):
            self._next_focus_capture = self.clock() + 2.0
        elif isinstance(ev, s.AlertDue):
            self._open_alert(ev)
        elif isinstance(ev, s.Returned):
            self._on_returned(ev)
        elif isinstance(ev, s.ReturnTimedOut):
            self._on_timeout(ev)
        elif isinstance(ev, s.BreakStarted):
            # A break taken at an alert, or from the status card while still heading back,
            # says nothing about the message, so it's logged but not learned from.
            self._finalize_alert("break")
            self.ui.put(("break_start", {"seconds": ev.seconds}))
        elif isinstance(ev, s.BreakEnded):
            self.ui.put(("break_end", {"early": ev.early, "main_app": self.plan.main_app}))
        elif isinstance(ev, s.Finished):
            self._on_finished(ev)

    def _peers(self) -> tuple[int, int]:
        return self.social.peers() if self.social is not None else (0, 0)

    def _open_alert(self, ev: s.AlertDue) -> None:
        self._finalize_alert("superseded")  # defensive: never drop an unresolved alert
        peers_total, peers_focused = self._peers()
        style = self.learner.select(available_styles(peers_total))
        distracted = self.capturer.capture("distracted")
        last_focus = self.capturer.existing("last_focus")
        remaining = self.engine.remaining_seconds
        record = {
            "type": "alert",
            "alert_id": ev.alert_id,
            "session_id": self.session_id,
            "fired_at": ev.at,
            "style": style,
            "policy": self.learner.policy.name,
            "goal": self.plan.goal,
            "task_context": self.plan.task_context,
            "priority": self.plan.priority,
            "main_app": self.plan.main_app,
            "distraction_app": ev.app,
            "distraction_source": ev.source,
            "away_seconds": round(ev.away_seconds, 1),
            "focus_remaining_seconds": round(remaining, 1),
            "peers_total": peers_total,
            "peers_focused": peers_focused,
        }
        self._alert = PendingAlert(record=record, style=style)
        self.ui.put(
            (
                "alert_open",
                {
                    "alert_id": ev.alert_id,
                    "goal": self.plan.goal,
                    "main_app": self.plan.main_app,
                    "remaining_seconds": remaining,
                    "break_offer_seconds": self.engine.break_offer(from_alert=True),
                    "break_bank_seconds": self.engine.break_bank,
                    "backdrop": str(distracted) if distracted else None,
                    "min_display_seconds": self.settings.alert_min_display_seconds,
                },
            )
        )
        ctx = AlertContext(
            goal=self.plan.goal,
            main_app=self.plan.main_app,
            minutes_remaining=remaining / 60,
            priority=self.plan.priority,
            task_context=self.plan.task_context,
            distraction_app=ev.app,
            distraction_source=ev.source,
            away_seconds=ev.away_seconds,
            peers_total=peers_total,
            peers_focused=peers_focused,
        )

        def produce() -> None:
            msg = self.generator.generate(ctx, style, last_focus, distracted)
            now = self.clock()
            with self._lock:
                if self._alert is None or self._alert.record["alert_id"] != ev.alert_id:
                    return
                self._alert.record.update(
                    {"message": msg.text, "message_source": msg.source, "message_error": msg.error}
                )
                self._alert.record["shown_at"] = now
                self.engine.alert_shown(now, ev.alert_id)
            self.ui.put(("alert_message", {"alert_id": ev.alert_id, "text": msg.text, "source": msg.source}))

        if self.async_messages:
            threading.Thread(target=produce, name="anchored-message", daemon=True).start()
        else:
            produce()

    def _finalize_alert(self, outcome: str, latency: float | None = None, learn: bool = False) -> None:
        pending, self._alert = self._alert, None
        if pending is None:
            return
        rec = pending.record
        rec["outcome"] = outcome
        rec["return_latency"] = round(latency, 2) if latency is not None else None
        rec["forced_return"] = pending.forced
        rec["learned"] = bool(learn and not pending.forced)
        rec["reward"] = None
        if rec["learned"]:
            rec["reward"] = round(self.learner.record(pending.style, latency), 4)
        self.history.log_alert(rec)

    def _on_returned(self, ev: s.Returned) -> None:
        if ev.after == "alert" and self._alert is not None:
            self._finalize_alert("returned", ev.latency, learn=True)
            self.ui.put(("alert_close", {"alert_id": ev.alert_id}))
        self.ui.put(("returned", {"latency": ev.latency, "after": ev.after}))

    def _on_timeout(self, ev: s.ReturnTimedOut) -> None:
        if ev.after == "alert" and self._alert is not None:
            self._finalize_alert("timeout", None, learn=True)

    def _on_finished(self, ev: s.Finished) -> None:
        if self._alert is not None:
            self._finalize_alert("session_ended")
        e = self.engine
        lat = e.counters.return_latencies
        record = {
            "type": "session",
            "session_id": self.session_id,
            "started_at": e.started_at,
            "ended_at": ev.at,
            "goal": self.plan.goal,
            "task_context": self.plan.task_context,
            "priority": self.plan.priority,
            "focus_apps": list(self.plan.focus_apps),
            "planned_minutes": round(self.plan.total_seconds / 60, 1),
            "focused_minutes": round(e.focus_seconds / 60, 1),
            "completed": ev.completed,
            "distractions": e.counters.distractions,
            "alerts": e.counters.alerts,
            "breaks": e.counters.breaks,
            "returns": e.counters.returns,
            "timeouts": e.counters.timeouts,
            "median_return_latency": round(statistics.median(lat), 1) if lat else None,
            "policy": self.learner.policy.name,
            "features": {
                "focus_lock": self.settings.focus_lock,
                "gaze": self.presence is not None,
                "shared": self.social is not None,
            },
        }
        self.history.log_session(record)
        if self.social is not None:
            self.social.stop()
        if self.presence is not None:
            self.presence.stop()
        if not self.settings.keep_captures:
            self.capturer.clear()
        summary = dict(record)
        summary["styles"] = self.learner.summary()
        summary["favourite_style"] = self.learner.favourite()
        summary["progress"] = progress_summary(self.history)
        self.finished_summary = summary
        self._stop.set()
        self.ui.put(("finished", summary))

    def _notice(self, text: str) -> None:
        log.info(text)
        self.ui.put(("notice", {"text": text}))

    # --- actions (any thread) ---------------------------------------------------------------

    def dismiss_alert(self, alert_id: str, choice: str) -> None:
        now = self.clock()
        with self._lock:
            if self.engine.state != s.State.ALERT or self.engine.alert_id != alert_id:
                return
            if self._alert is not None:
                self._alert.record["dismissed_at"] = now
                self._alert.record["choice"] = choice
                shown = self._alert.record.get("shown_at")
                if shown is not None:
                    self._alert.record["read_seconds"] = round(now - shown, 1)
            events = self.engine.dismiss_alert(now, choice)
        self._handle(events)
        if choice == "continue":
            self.platform.activate(self.plan.main_app)

    def take_break(self) -> bool:
        with self._lock:
            events = self.engine.start_break(self.clock(), from_alert=False)
        self._handle(events)
        return bool(events)

    def end_break(self) -> None:
        with self._lock:
            events = self.engine.end_break(self.clock())
        self._handle(events)

    def back_to_work(self) -> None:
        self.platform.activate(self.plan.main_app)

    def end_session(self) -> None:
        with self._lock:
            events = self.engine.end_session(self.clock())
        self._handle(events)

    def snapshot(self) -> dict[str, Any]:
        now = self.clock()
        with self._lock:
            snap = self.engine.snapshot(now)
            snap["current_app"] = self._last_obs.app
            snap["present"] = self._last_obs.present
        total, focused = self._peers()
        snap["peers_total"] = total
        snap["peers_focused"] = focused
        snap["roster"] = self.social.roster() if self.social is not None else []
        snap["room"] = self.social.room if self.social is not None else None
        snap["ai_enabled"] = self.generator.enabled
        return snap
