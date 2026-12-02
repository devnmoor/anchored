"""Plain-text summaries for the terminal (session wrap-up and ``anchored stats``)."""

from __future__ import annotations

from typing import Any

from anchored.styles import STYLES


def fmt_clock(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_span(seconds: float) -> str:
    """Short duration for buttons: '30-sec', '5-min'."""
    if seconds < 60:
        return f"{max(1, round(seconds))}-sec"
    return f"{round(seconds / 60)}-min"


def fmt_latency(seconds: float | None) -> str:
    if seconds is None:
        return "n/a"
    return f"{seconds:.0f}s" if seconds < 90 else f"{seconds / 60:.1f} min"


def style_table(rows: list[dict[str, Any]]) -> str:
    lines = [f"  {'style':<12}{'score':>7}{'alerts':>8}{'avg return':>12}"]
    for r in rows:
        est = r["estimate"]
        score = f"{est:.2f}" if est == est else "  -"
        lines.append(f"  {r['style']:<12}{score:>7}{r['alerts']:>8}{fmt_latency(r['mean_latency']):>12}")
    return "\n".join(lines)


def session_summary(summary: dict[str, Any]) -> str:
    done = "Session complete." if summary["completed"] else "Session ended."
    lines = [
        "",
        f"{done} {summary['focused_minutes']:.0f} of {summary['planned_minutes']:.0f} focus minutes on "
        f"“{summary['goal']}”.",
        f"Distractions: {summary['distractions']}   Alerts: {summary['alerts']}   "
        f"Breaks: {summary['breaks']}   Median return: {fmt_latency(summary['median_return_latency'])}",
    ]
    progress = summary.get("progress") or {}
    if progress.get("streak_days"):
        days = progress["streak_days"]
        lines.append(f"Streak: {days} day{'s' if days != 1 else ''} in a row with a completed session.")
    fav = summary.get("favourite_style")
    if fav:
        lines.append(f"The style that brings you back fastest so far: {fav} ({STYLES[fav].summary.lower()}).")
    return "\n".join(lines)


def stats_report(progress: dict[str, Any], style_rows: list[dict[str, Any]], policy: str) -> str:
    lines = [
        "Anchored progress",
        f"  Sessions: {progress['sessions']} ({progress['completed']} completed)   "
        f"Focused: {progress['focused_hours']:.1f} h   Streak: {progress['streak_days']} days",
        f"  Alerts: {progress['alerts']}",
    ]
    early, recent = progress["early_median_latency"], progress["recent_median_latency"]
    if early is not None and recent is not None:
        lines.append(
            f"  Median return latency: {fmt_latency(early)} (first alerts) -> {fmt_latency(recent)} (recent)"
        )
    lines += ["", f"What it has learned (policy: {policy}; score = expected reward, higher is better)"]
    lines.append(style_table(style_rows))
    return "\n".join(lines)
