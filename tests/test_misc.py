import datetime as dt
import json

import pytest
from PIL import Image

from anchored import cli, simulate, storage
from anchored.capture import ScreenCapturer, downscale
from anchored.gaze import PresenceDetector
from anchored.history import History, latency_trend, progress_summary, streak_days
from anchored.report import fmt_clock, fmt_latency, session_summary
from anchored.settings import Settings, load_settings


def test_settings_precedence(tmp_path, monkeypatch):
    cfg = tmp_path / "settings.toml"
    cfg.write_text('policy = "ucb1"\ndistraction_limit_seconds = 120\n')
    monkeypatch.setenv("ANCHORED_DISTRACTION_LIMIT_SECONDS", "90")
    monkeypatch.setenv("ANCHORED_FOCUS_LOCK", "yes")
    s = load_settings(cfg)
    assert s.policy == "ucb1"
    assert s.distraction_limit_seconds == 90.0
    assert s.focus_lock is True
    assert s.with_overrides(policy=None, keep_captures=True).keep_captures is True


def test_settings_reject_unknown_and_bad_values(tmp_path):
    cfg = tmp_path / "settings.toml"
    cfg.write_text("typo_setting = 1\n")
    with pytest.raises(ValueError, match="typo_setting"):
        load_settings(cfg)
    cfg.write_text('policy = "greedy"\n')
    with pytest.raises(ValueError, match="policy"):
        load_settings(cfg)


def test_storage_roundtrip(tmp_path):
    p = tmp_path / "x" / "state.json"
    storage.write_json_atomic(p, {"a": 1})
    assert storage.read_json(p) == {"a": 1}
    log = tmp_path / "log.jsonl"
    storage.append_jsonl(log, {"n": 1})
    log.open("a").write('{"torn": \n')
    storage.append_jsonl(log, {"n": 2})
    assert [r["n"] for r in storage.read_jsonl(log) if "n" in r] == [1, 2]


def test_capture_downscales_and_cleans_up(tmp_path):
    assert downscale(Image.new("RGB", (3200, 1800)), 1600).size == (1600, 900)
    cap = ScreenCapturer(tmp_path, max_width=100, grab=lambda: Image.new("RGB", (400, 200)))
    path = cap.capture("last_focus")
    assert Image.open(path).size == (100, 50)
    assert cap.existing("last_focus") == path
    cap.clear()
    assert cap.existing("last_focus") is None
    failing = ScreenCapturer(tmp_path, grab=lambda: None)
    assert failing.capture("x") is None and failing.failures == 1


def test_streak_and_trend():
    def at(day):
        return dt.datetime(2026, 11, day, 15).timestamp()

    sessions = [
        {"completed": True, "ended_at": at(28)},
        {"completed": True, "ended_at": at(29)},
        {"completed": False, "ended_at": at(30)},
        {"completed": True, "ended_at": at(30)},
    ]
    assert streak_days(sessions, dt.date(2026, 11, 30)) == 3
    assert streak_days(sessions, dt.date(2026, 12, 1)) == 3  # today not done yet
    assert streak_days(sessions, dt.date(2026, 12, 2)) == 0
    alerts = [{"return_latency": v} for v in [60, 50, 40, 10, 8, 6]] + [{"return_latency": None}]
    assert latency_trend(alerts, window=3) == (50, 8)


def test_progress_summary_empty(tmp_path):
    p = progress_summary(History(tmp_path))
    assert p["sessions"] == 0 and p["streak_days"] == 0


def test_report_formatting():
    assert fmt_clock(3725) == "1:02:05"
    assert fmt_clock(65) == "1:05"
    assert fmt_latency(None) == "n/a"
    assert fmt_latency(30) == "30s"
    text = session_summary(
        {
            "completed": True,
            "focused_minutes": 25,
            "planned_minutes": 25,
            "goal": "lit review",
            "distractions": 2,
            "alerts": 1,
            "breaks": 0,
            "median_return_latency": 12.0,
            "favourite_style": "momentum",
            "progress": {"streak_days": 2},
        }
    )
    assert "Session complete" in text and "momentum" in text and "2 days" in text


def test_face_detector_on_blank_frame():
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    from anchored.gaze import FaceDetector

    det = FaceDetector()
    assert det.has_face(np.zeros((480, 640, 3), dtype=np.uint8)) is False


def test_presence_logic():
    pytest.importorskip("cv2")
    now = [100.0]
    frames = [None]
    p = PresenceDetector(read_frame=lambda: frames[0], clock=lambda: now[0])
    assert p.present(now[0], 10) is None  # not started
    assert p.start()
    p.stop()
    assert p.present(105, 10) is True  # grace period after start
    assert p.present(111, 10) is False
    p.last_seen = 109
    assert p.present(111, 10) is True


def test_simulator_thompson_beats_fixed():
    res = simulate.run(users=40, alerts=40, seed=1, policies=("fixed", "thompson"))
    assert res["thompson"]["mean_latency"] < res["fixed"]["mean_latency"]
    assert res["thompson"]["regret_per_user"] < res["fixed"]["regret_per_user"]
    assert "thompson" in simulate.format_table(res)


def test_cli_stats_and_simulate(capsys, tmp_path):
    assert cli.main(["stats"]) == 0
    assert "Anchored progress" in capsys.readouterr().out
    assert cli.main(["simulate", "--users", "5", "--alerts", "10", "--plot", str(tmp_path / "c.png")]) == 0
    out = capsys.readouterr().out
    assert "Scenario: stationary" in out
    assert (tmp_path / "c.png").exists()


def test_cli_reset_learning(isolated_home):
    learning = isolated_home / "learning.json"
    from anchored.learning import StyleLearner

    StyleLearner(learning).record("urgency", 3.0)
    assert cli.main(["reset-learning", "--yes"]) == 0
    assert json.loads(learning.read_text())["stats"]["urgency"]["alerts"] == 0


def test_cli_terminal_demo_session(monkeypatch, capsys):
    """Drive a real (demo) terminal session through stdin until the user ends it."""
    import io
    import threading

    from anchored.ui import cli_app

    monkeypatch.setattr(cli_app, "STATUS_EVERY", 0.2)
    monkeypatch.setattr("sys.stdin", io.StringIO("s\ne\n"))
    result = {}

    def run():
        result["code"] = cli.main(
            [
                "--demo",
                "--cli",
                "--goal",
                "demo goal",
                "--minutes",
                "5",
                "--app",
                "Code",
                "--priority",
                "low",
                "--context",
                "studying",
            ]
        )

    t = threading.Thread(target=run)
    t.start()
    t.join(timeout=20)
    assert not t.is_alive()
    assert result["code"] == 0
    out = capsys.readouterr().out
    assert "Anchored in on" in out
    assert "Session ended." in out


def test_settings_defaults_are_valid():
    from anchored.settings import validate

    validate(Settings())


def test_save_env_value(isolated_home, monkeypatch):
    import os
    import stat

    from anchored import paths

    # register both variables with monkeypatch so they are removed again afterwards
    monkeypatch.setenv("OPENAI_API_KEY", "placeholder")
    monkeypatch.setenv("OTHER", "placeholder")
    path = paths.save_env_value("OPENAI_API_KEY", "sk-one")
    paths.save_env_value("OTHER", "x")
    paths.save_env_value("OPENAI_API_KEY", "sk-two")
    lines = path.read_text().splitlines()
    assert lines.count("OPENAI_API_KEY=sk-two") == 1 and "OPENAI_API_KEY=sk-one" not in lines
    assert os.environ["OPENAI_API_KEY"] == "sk-two"
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_settings_example_matches_defaults():
    from pathlib import Path

    example = Path(__file__).resolve().parent.parent / "settings.example.toml"
    assert load_settings(example) == Settings()
