"""Command-line entry point: ``anchored`` (run), ``anchored stats``, ``anchored simulate``,
``anchored doctor``, ``anchored reset-learning``."""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

from anchored import __version__, paths
from anchored.settings import Settings, load_settings

log = logging.getLogger("anchored")


def _setup_logging(verbose: bool) -> None:
    handler = logging.handlers.RotatingFileHandler(
        paths.data_dir() / "anchored.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    root.addHandler(handler)
    if verbose:
        console = logging.StreamHandler()
        console.setLevel(logging.DEBUG)
        root.addHandler(console)


def _load_env() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover
        return
    load_dotenv(Path.cwd() / ".env")
    load_dotenv(paths.data_dir() / ".env")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="anchored",
        description="A focus tool for ADHD that notices drift and hands your working memory back.",
    )
    p.add_argument("--version", action="version", version=f"anchored {__version__}")
    sub = p.add_subparsers(dest="command")

    run = sub.add_parser("run", help="start a session (the default)")
    _add_run_args(run)
    _add_run_args(p)  # so plain `anchored --cli` works too

    sim = sub.add_parser("simulate", help="compare learning policies on simulated users")
    sim.add_argument("--users", type=int, default=500)
    sim.add_argument("--alerts", type=int, default=60)
    sim.add_argument("--seed", type=int, default=7)
    sim.add_argument("--plot", metavar="PNG", help="save learning curves (needs matplotlib)")

    sub.add_parser("stats", help="show your progress and what Anchored has learned")
    sub.add_parser("doctor", help="check permissions, API key and optional features")
    reset = sub.add_parser("reset-learning", help="forget the learned style preferences")
    reset.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    return p


def _add_run_args(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("session")
    g.add_argument("--cli", action="store_true", help="use the terminal instead of the desktop window")
    g.add_argument("--demo", action="store_true", help="try it with pretend apps and short timers")
    g.add_argument("--goal", help="what you're working on")
    g.add_argument("--minutes", type=float, help="minutes of focus")
    g.add_argument("--app", action="append", dest="apps", metavar="NAME", help="focus app (repeatable)")
    g.add_argument("--priority", choices=["low", "medium", "high"])
    g.add_argument("--context", help="what it's for (class assignment, research, ...)")
    g.add_argument("--lock", action="store_true", default=None, help="focus lock")
    g.add_argument("--gaze", action="store_true", default=None, help="webcam presence detection")
    g.add_argument("--room", help="shared session room code")
    g.add_argument("--name", help="your display name in a shared session")
    g.add_argument("--policy", choices=["thompson", "ucb1", "fixed"])
    g.add_argument("--distraction-limit", type=float, metavar="SECONDS")
    g.add_argument("--keep-captures", action="store_true", default=None)
    g.add_argument("-v", "--verbose", action="store_true")


def _settings_from_args(args: argparse.Namespace) -> Settings:
    settings = load_settings()
    settings = settings.with_overrides(
        policy=args.policy,
        distraction_limit_seconds=args.distraction_limit,
        keep_captures=args.keep_captures,
    )
    if args.demo:
        settings = replace(
            settings,
            distraction_limit_seconds=args.distraction_limit or 8,
            sustain_seconds=4,
            return_timeout_seconds=60,
            min_session_minutes=1,
            alert_min_display_seconds=2,
            break_minutes=1,
            reset_break_minutes=0.5,
            break_ratio=0.5,
            lock_grace_seconds=4,
        )
    return settings


def _ai_status(settings: Settings, enabled: bool) -> str:
    if enabled:
        return f"AI messages on ({settings.model})."
    return "AI messages off: set OPENAI_API_KEY in a .env file. Built-in messages will be used."


def cmd_run(args: argparse.Namespace) -> int:
    from anchored.capture import ScreenCapturer
    from anchored.gaze import PresenceDetector, opencv_available
    from anchored.history import History
    from anchored.learning import StyleLearner
    from anchored.messages import MessageGenerator
    from anchored.platforms import get_platform
    from anchored.platforms.fake import FakePlatform
    from anchored.runner import Runner
    from anchored.session import SessionPlan
    from anchored.social import SharedSession
    from anchored.ui import tk_available

    settings = _settings_from_args(args)
    platform = FakePlatform() if args.demo else get_platform()
    generator = MessageGenerator(settings.model, settings.llm_timeout_seconds)
    problems = [] if args.demo else platform.problems()
    prefill: dict[str, Any] = {
        "goal": args.goal,
        "minutes": args.minutes,
        "apps": args.apps,
        "priority": args.priority,
        "context": args.context,
        "focus_lock": args.lock if args.lock is not None else settings.focus_lock,
        "gaze": args.gaze if args.gaze is not None else settings.gaze,
        "room": args.room,
        "name": args.name or settings.display_name,
    }

    use_tk = not args.cli and tk_available()
    if not args.cli and not use_tk:
        print("No desktop window available (Tk missing or no display); using the terminal.\n")

    tk_ui = None
    if use_tk:
        from anchored.ui.tk_app import AnchoredTk

        tk_ui = AnchoredTk(
            settings,
            platform,
            demo=args.demo,
            gaze_available=opencv_available(),
            ai_status=_ai_status(settings, generator.enabled),
            ask_api_key=not generator.enabled and not args.demo,
            problems=problems,
        )
        setup = tk_ui.setup(prefill)
        if setup is None:
            tk_ui.destroy()
            return 0
    else:
        from anchored.ui.cli_app import prompt_setup

        for problem in problems:
            print(f"(!) {problem}")
        print(_ai_status(settings, generator.enabled) + "\n")
        try:
            setup = prompt_setup(settings, platform, prefill)
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

    if setup.api_key:
        paths.save_env_value("OPENAI_API_KEY", setup.api_key)
        generator = MessageGenerator(settings.model, settings.llm_timeout_seconds)
    settings = replace(settings, focus_lock=setup.focus_lock, gaze=setup.gaze)
    plan = SessionPlan(
        goal=setup.goal,
        focus_apps=setup.focus_apps,
        total_seconds=setup.minutes * 60,
        priority=setup.priority,
        task_context=setup.task_context,
    )
    social = None
    if setup.room and settings.server_url:
        social = SharedSession(
            settings.server_url,
            setup.room,
            setup.display_name or "Someone",
            token=settings.server_token,
        )
    elif setup.room:
        print("(!) A room code was given but ANCHORED_SERVER_URL isn't set; shared session is off.")
    presence = PresenceDetector(settings.camera_index) if setup.gaze and opencv_available() else None
    data = paths.data_dir()
    runner = Runner(
        settings=settings,
        plan=plan,
        platform=platform,
        learner=StyleLearner(
            data / ("learning-demo.json" if args.demo else "learning.json"),
            policy_name=settings.policy,
            default_style=settings.default_style,
            discount=settings.discount,
            tau_seconds=settings.reward_tau_seconds,
        ),
        generator=generator,
        capturer=ScreenCapturer(paths.captures_dir(), settings.capture_max_width),
        history=History(paths.history_dir() / "demo" if args.demo else paths.history_dir()),
        social=social,
        presence=presence,
    )
    log.info("session %s starting: %s", runner.session_id, plan)
    if tk_ui is not None:
        try:
            tk_ui.run_session(runner)
        finally:
            runner.stop()
            tk_ui.destroy()
        if runner.finished_summary:
            from anchored.report import session_summary

            print(session_summary(runner.finished_summary))
    else:
        from anchored.ui.cli_app import TerminalSession

        TerminalSession(runner).run()
        runner.stop()
    return 0


def cmd_stats() -> int:
    from anchored.history import History, progress_summary
    from anchored.learning import StyleLearner
    from anchored.report import stats_report

    settings = load_settings()
    learner = StyleLearner(
        paths.data_dir() / "learning.json",
        policy_name=settings.policy,
        default_style=settings.default_style,
        discount=settings.discount,
    )
    progress = progress_summary(History(paths.history_dir()))
    print(stats_report(progress, learner.summary(), learner.policy.name))
    print(f"\nData folder: {paths.data_dir()}")
    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    from anchored.learning import StyleLearner

    if not args.yes:
        answer = input("Forget everything Anchored has learned about which styles work for you? [y/N] ")
        if answer.strip().lower() not in {"y", "yes"}:
            print("Nothing changed.")
            return 0
    settings = load_settings()
    StyleLearner(paths.data_dir() / "learning.json", policy_name=settings.policy).reset()
    print("Learning reset. Session history is kept.")
    return 0


def cmd_doctor() -> int:
    from anchored.capture import grab_screen
    from anchored.gaze import opencv_available
    from anchored.messages import MessageGenerator
    from anchored.platforms import get_platform
    from anchored.ui import tk_available

    ok = True

    def line(good: bool, text: str, optional: bool = False) -> None:
        nonlocal ok
        mark = "ok " if good else ("-- " if optional else "!! ")
        if not good and not optional:
            ok = False
        print(f"  {mark} {text}")

    print(f"Anchored {__version__} on {sys.platform}, Python {sys.version.split()[0]}")
    try:
        settings = load_settings()
        line(True, "settings load")
    except ValueError as exc:
        line(False, f"settings: {exc}")
        settings = Settings()
    platform = get_platform()
    problems = platform.problems()
    active = platform.active_app()
    line(not problems, f"active app detection ({active.name if active else 'none'})")
    for p in problems:
        print(f"       {p}")
    img = grab_screen()
    line(img is not None, "screen capture" + (f" ({img.width}x{img.height})" if img else ""))
    if sys.platform == "darwin":
        print("       If alerts describe your wallpaper instead of your work, allow Screen Recording.")
    gen = MessageGenerator(settings.model)
    line(gen.enabled, f"OPENAI_API_KEY (model {settings.model})", optional=True)
    line(tk_available(), "desktop window (Tk)", optional=True)
    line(opencv_available(), "webcam presence (OpenCV)", optional=True)
    if settings.server_url:
        import json
        import urllib.request

        try:
            with urllib.request.urlopen(settings.server_url.rstrip("/") + "/healthz", timeout=5) as r:
                line(json.loads(r.read()).get("ok", False), f"shared-session server {settings.server_url}")
        except Exception as exc:
            line(False, f"shared-session server {settings.server_url}: {exc}")
    else:
        line(False, "shared-session server (ANCHORED_SERVER_URL not set)", optional=True)
    print(f"\nData folder: {paths.data_dir()}")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    _load_env()
    _setup_logging(getattr(args, "verbose", False))
    try:
        if args.command == "simulate":
            from anchored import simulate

            return simulate.main(args.users, args.alerts, args.seed, args.plot)
        if args.command == "stats":
            return cmd_stats()
        if args.command == "doctor":
            return cmd_doctor()
        if args.command == "reset-learning":
            return cmd_reset(args)
        return cmd_run(args)
    except ValueError as exc:
        print(f"anchored: {exc}", file=sys.stderr)
        return 2
