import pytest

from anchored.session import (
    AlertDue,
    BreakEnded,
    BreakStarted,
    Distracted,
    Finished,
    Observation,
    Refocused,
    Returned,
    ReturnTimedOut,
    Rules,
    SessionEngine,
    SessionPlan,
    State,
)

PLAN = SessionPlan(goal="lit review", focus_apps=("Code", "Terminal"), total_seconds=1500)
RULES = Rules(distraction_limit=60, sustain=10, return_timeout=120, break_ratio=0.2)
WORK = Observation("Code")
OTHER = Observation("Google Chrome")


def run(engine, start, end, obs, step=0.5):
    events = []
    t = start
    while t < end - 1e-9:
        t = round(t + step, 6)
        events += engine.tick(t, obs)
    return events, t


def kinds(events):
    return [type(e).__name__ for e in events]


def test_focus_time_accumulates_only_in_focus_apps():
    e = SessionEngine(PLAN, RULES, now=0)
    run(e, 0, 100, WORK)
    assert e.focus_seconds == pytest.approx(100)
    run(e, 100, 130, OTHER)
    assert e.focus_seconds == pytest.approx(100)  # paused while away
    run(e, 130, 140, Observation("terminal"))  # second focus app, case-insensitive
    assert e.focus_seconds == pytest.approx(110 - 0.5, abs=0.6)


def test_short_detour_is_not_an_alert():
    e = SessionEngine(PLAN, RULES, now=0)
    events, t = run(e, 0, 10, WORK)
    events, t = run(e, t, t + 30, OTHER)
    assert kinds(events) == ["Distracted"]
    assert events[0].app == "Google Chrome"
    events, t = run(e, t, t + 1, WORK)
    assert isinstance(events[0], Refocused)
    assert events[0].away_seconds == pytest.approx(30, abs=0.6)
    assert e.state == State.FOCUSED


def test_alert_fires_after_limit_and_reports_latest_app():
    e = SessionEngine(PLAN, RULES, now=0)
    run(e, 0, 10, WORK)
    _, t = run(e, 10, 30, OTHER)
    events, t = run(e, t, t + 45, Observation("Slack"))
    alert = [ev for ev in events if isinstance(ev, AlertDue)]
    assert len(alert) == 1
    assert alert[0].app == "Slack"
    assert alert[0].source == "app"
    assert e.state == State.ALERT


def _to_alert(e):
    run(e, 0, 10, WORK)
    _, t = run(e, 10, 80, OTHER)
    assert e.state == State.ALERT
    return t


def test_continue_then_sustained_return_measures_latency():
    e = SessionEngine(PLAN, RULES, now=0)
    t = _to_alert(e)
    e.alert_shown(t + 3, e.alert_id)
    e.dismiss_alert(t + 8, "continue")
    assert e.state == State.RECOVERING
    _, t2 = run(e, t + 8, t + 20, OTHER)  # still on the distraction for 12 s
    events, _ = run(e, t2, t2 + 11, WORK)  # back, and stays for the sustain window
    returned = [ev for ev in events if isinstance(ev, Returned)]
    assert len(returned) == 1
    assert returned[0].after == "alert"
    assert returned[0].latency == pytest.approx(12.5, abs=0.6)
    assert e.state == State.FOCUSED
    assert e.counters.return_latencies == [returned[0].latency]


def test_bouncing_back_out_does_not_count_as_a_return():
    e = SessionEngine(PLAN, RULES, now=0)
    t = _to_alert(e)
    e.dismiss_alert(t, "continue")
    _, t = run(e, t, t + 5, WORK)  # back for 5 s (< sustain)
    _, t = run(e, t, t + 20, OTHER)  # bounced out
    events, t = run(e, t, t + 12, WORK)
    returned = [ev for ev in events if isinstance(ev, Returned)]
    assert returned and returned[0].latency == pytest.approx(25.5, abs=0.6)


def test_no_return_times_out_and_goes_back_to_distracted():
    e = SessionEngine(PLAN, RULES, now=0)
    t = _to_alert(e)
    e.dismiss_alert(t, "continue")
    events, t = run(e, t, t + 121, OTHER)
    assert any(isinstance(ev, ReturnTimedOut) for ev in events)
    assert e.state == State.DISTRACTED
    events, _ = run(e, t, t + 61, OTHER)  # and alerts again later
    assert any(isinstance(ev, AlertDue) for ev in events)


def test_self_window_is_neutral():
    e = SessionEngine(PLAN, RULES, now=0)
    run(e, 0, 10, WORK)
    events, _ = run(e, 10, 20, Observation("Python", is_self=True))
    assert events == []
    assert e.state == State.FOCUSED
    assert e.focus_seconds == pytest.approx(20)


def test_unknown_window_holds_state():
    e = SessionEngine(PLAN, RULES, now=0)
    events, _ = run(e, 0, 10, Observation(None))
    assert events == [] and e.state == State.FOCUSED


def test_webcam_away_counts_as_distraction_even_in_focus_app():
    e = SessionEngine(PLAN, RULES, now=0)
    run(e, 0, 10, WORK)
    events, t = run(e, 10, 11, Observation("Code", present=False))
    assert isinstance(events[0], Distracted) and events[0].source == "away"
    events, _ = run(e, t, t + 61, Observation("Code", present=False))
    alert = [ev for ev in events if isinstance(ev, AlertDue)][0]
    assert alert.source == "away"


def test_session_finishes_after_total_focus_time():
    e = SessionEngine(PLAN, RULES, now=0)
    events, _ = run(e, 0, 1501, WORK)
    assert isinstance(events[-1], Finished) and events[-1].completed
    assert e.state == State.FINISHED
    assert e.tick(1600, WORK) == []


def test_sleep_gap_does_not_count_as_focus():
    e = SessionEngine(PLAN, RULES, now=0)
    e.tick(1, WORK)
    e.tick(3600, WORK)  # laptop slept for an hour
    assert e.focus_seconds == pytest.approx(1)


def test_breaks_are_earned_and_refunded_if_ended_early():
    e = SessionEngine(PLAN, RULES, now=0)
    assert e.start_break(0) == []  # nothing banked yet
    _, t = run(e, 0, 600, WORK)  # 10 min focus -> 2 min banked
    assert e.break_bank == pytest.approx(120, abs=1)
    events = e.start_break(t)
    assert isinstance(events[0], BreakStarted) and events[0].seconds == pytest.approx(120, abs=1)
    assert e.state == State.BREAK
    assert e.tick(t + 30, OTHER) == []  # nothing is tracked during a break
    events = e.end_break(t + 30)
    assert isinstance(events[0], BreakEnded) and events[0].early
    assert e.break_bank == pytest.approx(90, abs=1)
    assert e.state == State.RECOVERING


def test_break_from_alert_offers_a_reset_when_nothing_is_banked():
    e = SessionEngine(PLAN, RULES, now=0)
    t = _to_alert(e)
    assert e.break_offer(from_alert=True) == RULES.reset_break_seconds
    events = e.dismiss_alert(t, "break")
    assert isinstance(events[0], BreakStarted) and events[0].from_alert
    events = e.tick(t + RULES.reset_break_seconds + 1, OTHER)
    assert isinstance(events[0], BreakEnded) and not events[0].early
    events, _ = run(e, t + RULES.reset_break_seconds + 1, t + RULES.reset_break_seconds + 13, WORK)
    returned = [ev for ev in events if isinstance(ev, Returned)]
    assert returned and returned[0].after == "break"
    assert e.counters.return_latencies == []  # break returns don't count toward alert stats


def test_return_on_own_while_alert_is_showing():
    e = SessionEngine(PLAN, RULES, now=0)
    t = _to_alert(e)
    e.alert_shown(t, e.alert_id)
    events, _ = run(e, t, t + 11, WORK)
    returned = [ev for ev in events if isinstance(ev, Returned)]
    assert returned and returned[0].latency == pytest.approx(0.5, abs=0.6)


def test_end_session_early():
    e = SessionEngine(PLAN, RULES, now=0)
    run(e, 0, 30, WORK)
    events = e.end_session(30)
    assert isinstance(events[0], Finished) and not events[0].completed


def test_plan_validation():
    with pytest.raises(ValueError):
        SessionPlan(goal="x", focus_apps=(), total_seconds=10)
