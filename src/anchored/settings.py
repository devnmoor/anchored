"""User-tunable settings.

Precedence (lowest to highest): built-in defaults, ``settings.toml`` in the data folder,
``ANCHORED_*`` environment variables, then command-line flags.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any

from anchored import paths

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - exercised only on 3.10
    import tomli as tomllib

DEFAULT_MODEL = "gpt-5.6-luna"


@dataclass(frozen=True)
class Settings:
    # Session rules
    distraction_limit_seconds: float = 300.0  # time away before an alert fires
    min_session_minutes: float = 25.0
    poll_interval_seconds: float = 0.5

    # Learning (multi-armed bandit over prompt styles)
    policy: str = "thompson"  # thompson | ucb1 | fixed
    default_style: str = "urgency"
    discount: float = 1.0  # < 1 fades old evidence (for preferences that drift)
    reward_tau_seconds: float = 60.0  # reward = exp(-return_latency / tau)
    sustain_seconds: float = 45.0  # you must stay back this long for a return to count
    return_timeout_seconds: float = 300.0  # no return by then = reward 0

    # Alerts
    alert_min_display_seconds: float = 5.0

    # Earned breaks
    break_ratio: float = 0.2  # 1 minute of break earned per 5 focused minutes
    break_minutes: float = 5.0
    reset_break_minutes: float = 2.0  # short reset offered at an alert when nothing is banked

    # Vision model
    model: str = DEFAULT_MODEL
    llm_timeout_seconds: float = 30.0
    capture_max_width: int = 1600
    focus_capture_interval_seconds: float = 20.0
    keep_captures: bool = False

    # Opt-in features
    focus_lock: bool = False
    lock_grace_seconds: float = 10.0
    gaze: bool = False
    camera_index: int = 0
    away_grace_seconds: float = 10.0
    server_url: str = ""
    server_token: str = ""
    display_name: str = ""

    def with_overrides(self, **overrides: Any) -> Settings:
        clean = {k: v for k, v in overrides.items() if v is not None}
        return replace(self, **clean)


def _coerce(value: str, annotation: Any) -> Any:
    kind = annotation if isinstance(annotation, str) else getattr(annotation, "__name__", "str")
    if kind == "bool":
        return value.strip().lower() in {"1", "true", "yes", "on"}
    if kind == "int":
        return int(value)
    if kind == "float":
        return float(value)
    return value


def load_settings(config_path: Path | None = None) -> Settings:
    settings = Settings()
    known = {f.name: f for f in fields(Settings)}

    path = config_path or paths.data_dir() / "settings.toml"
    if path.exists():
        with open(path, "rb") as f:
            data = tomllib.load(f)
        unknown = set(data) - set(known)
        if unknown:
            raise ValueError(f"Unknown setting(s) in {path}: {', '.join(sorted(unknown))}")
        settings = replace(settings, **data)

    env_overrides: dict[str, Any] = {}
    for name, field in known.items():
        raw = os.environ.get(f"ANCHORED_{name.upper()}")
        if raw is not None:
            env_overrides[name] = _coerce(raw, field.type)
    if env_overrides:
        settings = replace(settings, **env_overrides)

    validate(settings)
    return settings


def validate(settings: Settings) -> None:
    from anchored.styles import STYLE_NAMES

    if settings.policy not in {"thompson", "ucb1", "fixed"}:
        raise ValueError(f"policy must be thompson, ucb1 or fixed (got {settings.policy!r})")
    if settings.default_style not in STYLE_NAMES:
        raise ValueError(f"default_style must be one of {', '.join(STYLE_NAMES)}")
    if not 0.0 < settings.discount <= 1.0:
        raise ValueError("discount must be in (0, 1]")
    for name in (
        "distraction_limit_seconds",
        "reward_tau_seconds",
        "sustain_seconds",
        "return_timeout_seconds",
        "poll_interval_seconds",
    ):
        if getattr(settings, name) <= 0:
            raise ValueError(f"{name} must be positive")
