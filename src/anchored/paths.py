"""Where Anchored keeps its files on each operating system."""

from __future__ import annotations

import os
import platform
from pathlib import Path


def data_dir() -> Path:
    """Per-user data folder. ANCHORED_HOME overrides it (handy for tests and portable installs)."""
    override = os.environ.get("ANCHORED_HOME")
    if override:
        path = Path(override).expanduser()
    else:
        system = platform.system()
        home = Path.home()
        if system == "Darwin":
            path = home / "Library" / "Application Support" / "Anchored"
        elif system == "Windows":
            path = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming")) / "Anchored"
        else:
            path = Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share")) / "anchored"
    path.mkdir(parents=True, exist_ok=True)
    return path


def captures_dir() -> Path:
    path = data_dir() / "captures"
    path.mkdir(parents=True, exist_ok=True)
    return path


def history_dir() -> Path:
    path = data_dir() / "history"
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_env_value(key: str, value: str) -> Path:
    """Store a secret in the data folder's .env file (readable only by you)."""
    path = data_dir() / ".env"
    lines = []
    if path.exists():
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.startswith(f"{key}=")]
    lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    os.environ[key] = value
    return path
