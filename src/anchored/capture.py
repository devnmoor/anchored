"""Screen capture. Screenshots stay on this computer except for the two sent with an alert."""

from __future__ import annotations

import logging
from pathlib import Path

from PIL import Image

log = logging.getLogger(__name__)


def grab_screen() -> Image.Image | None:
    """Capture the primary monitor, or None if capture is unavailable."""
    try:
        import mss
    except ImportError:  # pragma: no cover
        log.warning("mss is not installed; screenshots are disabled")
        return None
    factory = getattr(mss, "MSS", None) or mss.mss
    try:
        with factory() as sct:
            monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            shot = sct.grab(monitor)
            return Image.frombytes("RGB", shot.size, shot.rgb)
    except Exception as exc:  # mss raises several types depending on OS
        log.warning("screen capture failed: %s", exc)
        return None


def downscale(img: Image.Image, max_width: int) -> Image.Image:
    if img.width <= max_width:
        return img
    height = round(img.height * max_width / img.width)
    return img.resize((max_width, height), Image.Resampling.LANCZOS)


class ScreenCapturer:
    """Saves downscaled screenshots to a folder, keyed by role ("last_focus", "distracted")."""

    def __init__(self, folder: Path, max_width: int = 1600, grab=grab_screen) -> None:
        self.folder = folder
        self.max_width = max_width
        self._grab = grab
        self.failures = 0

    def path(self, role: str) -> Path:
        return self.folder / f"{role}.png"

    def capture(self, role: str) -> Path | None:
        img = self._grab()
        if img is None:
            self.failures += 1
            return None
        img = downscale(img, self.max_width)
        path = self.path(role)
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp.png")
        img.save(tmp, format="PNG", optimize=True)
        tmp.replace(path)
        return path

    def existing(self, role: str) -> Path | None:
        p = self.path(role)
        return p if p.exists() else None

    def clear(self) -> None:
        for p in self.folder.glob("*.png"):
            try:
                p.unlink()
            except OSError:
                pass
