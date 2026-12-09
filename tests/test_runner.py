"""End-to-end: a whole session driven through the runner with a fake OS and a fake clock."""

import random
from dataclasses import replace

from PIL import Image

from anchored.capture import ScreenCapturer
from anchored.history import History
from anchored.learning import StyleLearner
from anchored.messages import MessageGenerator
from anchored.platforms.fake import FakePlatform
from anchored.runner import Runner
from anchored.session import SessionPlan, State
from anchored.settings import Settings

SETTINGS = Settings(
    distraction_limit_seconds=30,
    sustain_seconds=5,
    return_timeout_seconds=60,
    alert_min_display_seconds=0,
    focus_capture_interval_seconds=10,
)


class FakeChat:
    def __init__(self):
        self.calls = []

    def create(self, model, messages):
        self.calls.append((model, messages))

        class R:
            class C:
                class M:
                    content = "  You were in section 2.  Go back.  Goal.  Chrome can wait.  "

                message = M()

            choices = [C()]

        return R()


class FakeClient:
    def __init__(self):
        self.chat = type("Chat", (), {})()
        self.chat.completions = FakeChat()


def make_runner(tmp_path, clock, settings=SETTINGS, client=None, **kw):
    platform = FakePlatform(apps=["Code", "Google Chrome", "Slack"], active="Code")
    history = History(tmp_path / "history")
    learner = StyleLearner(tmp_path / "learning.json", rng=random.Random(3))
    capturer = ScreenCapturer(
        tmp_path / "captures", max_width=200, grab=lambda: Image.new("RGB", (400, 300), "white")
    )
    gen = MessageGenerator("test-model", client=client) if client else MessageGenerator("test-model")
    plan = SessionPlan(goal="lit review", focus_apps=("Code",), total_seconds=600, priority="high")
    runner = Runner(
        settings,
        plan,
        platform,
        learner,
        gen,
        capturer,
        history,
        clock=clock,
        async_messages=False,
        **kw,
    )
    runner.start(background=False)
    return runner, platform, history, learner


def advance(runner, clock, seconds, step=0.5):
    for _ in range(int(seconds / step)):
        clock.advance(step)
        runner.step()


def drain(runner):
    out = []
    while not runner.ui.empty():
        item = runner.ui.get_nowait()
        if item[0] != "notice":
            out.append(item)
    return out


def test_full_alert_cycle_learns_from_return_latency(tmp_path, clock):
    client = FakeClient()
    runner, platform, history, learner = make_runner(tmp_path, clock, client=client)
    advance(runner, clock, 20)
    assert (tmp_path / "captures" / "last_focus.png").exists()
    platform.set_active("Google Chrome")
    advance(runner, clock, 31)
    msgs = drain(runner)
    kinds = [k for k, _ in msgs]
    assert kinds == ["alert_open", "alert_message"]
    alert = msgs[0][1]
    assert alert["backdrop"].endswith("distracted.png")
    assert msgs[1][1]["text"].startswith("You were in section 2.")
    # the vision model got context and both screenshots, downscaled
    _, sent = client.chat.completions.calls[0]
    parts = sent[1]["content"]
    assert sum(1 for p in parts if p["type"] == "image_url") == 2
    assert "Focus time remaining in this session: 10 minutes" in parts[0]["text"]
    assert "they switched to Google Chrome" in parts[0]["text"]
    assert Image.open(tmp_path / "captures" / "distracted.png").width == 200

    clock.advance(4)
    runner.dismiss_alert(alert["alert_id"], "continue")
    assert platform.activations == ["Code"]  # "Back to Code" brings it forward
    advance(runner, clock, 6)
    assert runner.engine.state == State.FOCUSED
    records = history.alerts()
    assert len(records) == 1
    rec = records[0]
    assert rec["outcome"] == "returned" and rec["learned"] is True
    assert rec["return_latency"] < 1.0
    assert rec["message_source"] == "llm"
    assert rec["read_seconds"] == 4.5  # shown at 30.5 s, dismissed at 35 s
    assert rec["reward"] > 0.98
    assert learner.stats[rec["style"]].returns == 1


def test_timeout_teaches_reward_zero(tmp_path, clock):
    runner, platform, history, learner = make_runner(tmp_path, clock)
    platform.set_active("Slack")
    advance(runner, clock, 31)
    alert = drain(runner)[0][1]
    runner.dismiss_alert(alert["alert_id"], "continue")
    platform.set_active("Slack")  # ignores the alert
    advance(runner, clock, 61)
    rec = history.alerts()[0]
    assert rec["outcome"] == "timeout" and rec["reward"] == 0.0
    assert rec["message_source"] == "fallback"  # no API key in tests
    assert learner.stats[rec["style"]].timeouts == 1
    assert runner.engine.state == State.DISTRACTED


def test_break_from_alert_is_logged_but_not_learned(tmp_path, clock):
    runner, platform, history, learner = make_runner(tmp_path, clock)
    platform.set_active("Slack")
    advance(runner, clock, 31)
    alert = drain(runner)[0][1]
    runner.dismiss_alert(alert["alert_id"], "break")
    assert [k for k, _ in drain(runner)] == ["break_start"]
    rec = history.alerts()[0]
    assert rec["outcome"] == "break" and rec["learned"] is False
    assert sum(st.alerts for st in learner.stats.values()) == 0
    runner.end_break()
    assert [k for k, _ in drain(runner)] == ["break_end"]
    runner.back_to_work()
    advance(runner, clock, 6)
    assert runner.engine.state == State.FOCUSED


def test_focus_lock_pulls_you_back(tmp_path, clock):
    settings = replace(SETTINGS, focus_lock=True, lock_grace_seconds=5)
    runner, platform, history, _ = make_runner(tmp_path, clock, settings=settings)
    platform.set_active("Slack")
    advance(runner, clock, 6)
    assert platform.activations == ["Code"]
    assert platform.active == "Code"
    advance(runner, clock, 1)
    assert runner.engine.state == State.FOCUSED


def test_session_end_writes_history_and_summary(tmp_path, clock):
    runner, platform, history, _ = make_runner(tmp_path, clock)
    advance(runner, clock, 601)
    msgs = drain(runner)
    assert msgs[-1][0] == "finished"
    summary = msgs[-1][1]
    assert summary["completed"] is True
    assert summary["focused_minutes"] == 10.0
    assert {r["style"] for r in summary["styles"]} >= {"urgency", "momentum"}
    assert history.sessions()[0]["completed"] is True
    assert not list((tmp_path / "captures").glob("*.png"))  # screenshots cleaned up


def test_ending_mid_alert_logs_alert_without_learning(tmp_path, clock):
    runner, platform, history, learner = make_runner(tmp_path, clock)
    platform.set_active("Slack")
    advance(runner, clock, 31)
    runner.end_session()
    rec = history.alerts()[0]
    assert rec["outcome"] == "session_ended" and rec["learned"] is False
    assert history.sessions()[0]["completed"] is False


def test_snapshot_shape(tmp_path, clock):
    runner, *_ = make_runner(tmp_path, clock)
    advance(runner, clock, 2)
    snap = runner.snapshot()
    for key in (
        "state",
        "remaining_seconds",
        "current_app",
        "peers_total",
        "ai_enabled",
        "break_offer_seconds",
    ):
        assert key in snap
    assert snap["current_app"] == "Code"


def test_background_thread_runs_and_stops(tmp_path):
    import time

    platform = FakePlatform(apps=["Code"], active="Code")
    plan = SessionPlan(goal="g", focus_apps=("Code",), total_seconds=600)
    runner = Runner(
        replace(SETTINGS, poll_interval_seconds=0.01),
        plan,
        platform,
        StyleLearner(tmp_path / "l.json"),
        MessageGenerator("m"),
        ScreenCapturer(tmp_path / "c", grab=lambda: None),
        History(tmp_path / "h"),
    )
    runner.start()
    time.sleep(0.2)
    runner.end_session()
    runner.stop()
    assert runner.engine.state == State.FINISHED


def test_break_from_status_card_while_recovering_closes_the_alert(tmp_path, clock):
    settings = replace(SETTINGS, break_ratio=1.0)  # bank breaks fast
    runner, platform, history, learner = make_runner(tmp_path, clock, settings=settings)
    advance(runner, clock, 90)  # 90 s focus -> 90 s banked
    platform.set_active("Slack")
    advance(runner, clock, 31)
    alert = drain(runner)[0][1]
    runner.dismiss_alert(alert["alert_id"], "continue")
    platform.set_active("Slack")  # wanders off again instead of returning
    assert runner.take_break()
    rec = history.alerts()[0]
    assert rec["outcome"] == "break" and rec["learned"] is False
    assert sum(st.alerts for st in learner.stats.values()) == 0
