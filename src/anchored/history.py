"""Session and alert history, streaks and progress stats."""

from __future__ import annotations

import datetime as dt
import statistics
from pathlib import Path
from typing import Any

from anchored import storage


class History:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.alerts_path = folder / "alerts.jsonl"
        self.sessions_path = folder / "sessions.jsonl"

    def log_alert(self, record: dict[str, Any]) -> None:
        storage.append_jsonl(self.alerts_path, record)

    def log_session(self, record: dict[str, Any]) -> None:
        storage.append_jsonl(self.sessions_path, record)

    def alerts(self) -> list[dict[str, Any]]:
        return list(storage.read_jsonl(self.alerts_path))

    def sessions(self) -> list[dict[str, Any]]:
        return list(storage.read_jsonl(self.sessions_path))


def _local_date(ts: float) -> dt.date:
    return dt.datetime.fromtimestamp(ts).date()


def streak_days(sessions: list[dict[str, Any]], today: dt.date | None = None) -> int:
    """Consecutive days (ending today, or yesterday if today has none yet) with a completed session."""
    today = today or dt.date.today()
    days = {_local_date(s["ended_at"]) for s in sessions if s.get("completed") and s.get("ended_at")}
    if not days:
        return 0
    cursor = today if today in days else today - dt.timedelta(days=1)
    count = 0
    while cursor in days:
        count += 1
        cursor -= dt.timedelta(days=1)
    return count


def latency_trend(alerts: list[dict[str, Any]], window: int = 10) -> tuple[float | None, float | None]:
    """Median return latency of your first `window` alerts vs your most recent `window`."""
    lat = [a["return_latency"] for a in alerts if a.get("return_latency") is not None]
    if len(lat) < 2:
        return None, None
    k = min(window, len(lat) // 2)
    return statistics.median(lat[:k]), statistics.median(lat[-k:])


def progress_summary(history: History, today: dt.date | None = None) -> dict[str, Any]:
    sessions = history.sessions()
    alerts = history.alerts()
    first, recent = latency_trend(alerts)
    return {
        "sessions": len(sessions),
        "completed": sum(1 for s in sessions if s.get("completed")),
        "focused_hours": sum(s.get("focused_minutes", 0) for s in sessions) / 60,
        "alerts": len(alerts),
        "streak_days": streak_days(sessions, today),
        "early_median_latency": first,
        "recent_median_latency": recent,
    }
