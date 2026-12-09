"""Webcam presence detection: a second distraction signal for the phone-in-hand moments.

If your focus app is in front but no face has been facing the screen for a little while,
Anchored treats that as being away. Frames are analysed in memory and never saved or sent.
This is a coarse "facing the screen" check using OpenCV's bundled face detector, not
eye tracking.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)


def opencv_available() -> bool:
    try:
        import cv2  # noqa: F401
    except ImportError:
        return False
    return True


class FaceDetector:
    def __init__(self) -> None:
        import cv2

        self.cv2 = cv2
        if not hasattr(cv2, "CascadeClassifier"):
            raise RuntimeError(
                "this OpenCV build has no bundled face model (OpenCV 5 removed it); "
                "install opencv-python-headless<5"
            )
        path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        self.cascade = cv2.CascadeClassifier(path)
        if self.cascade.empty():
            raise RuntimeError(f"could not load face model from {path}")

    def has_face(self, frame: Any) -> bool:
        cv2 = self.cv2
        h, w = frame.shape[:2]
        if w > 320:
            frame = cv2.resize(frame, (320, round(h * 320 / w)))
            h, w = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        gray = cv2.equalizeHist(gray)
        side = max(24, h // 6)
        faces = self.cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(side, side))
        return len(faces) > 0


class PresenceDetector:
    def __init__(
        self,
        camera_index: int = 0,
        interval_seconds: float = 1.0,
        read_frame: Callable[[], Any] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.camera_index = camera_index
        self.interval = interval_seconds
        self.clock = clock
        self._read_frame = read_frame
        self._capture: Any = None
        self._detector: FaceDetector | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.started_at: float | None = None
        self.last_seen: float | None = None
        self.error: str | None = None

    def start(self) -> bool:
        try:
            self._detector = FaceDetector()
            if self._read_frame is None:
                import cv2

                self._capture = cv2.VideoCapture(self.camera_index)
                if not self._capture.isOpened():
                    raise RuntimeError(f"camera {self.camera_index} could not be opened")

                def read() -> Any:
                    ok, frame = self._capture.read()
                    return frame if ok else None

                self._read_frame = read
        except Exception as exc:
            self.error = str(exc)
            log.warning("webcam presence disabled: %s", exc)
            return False
        self.started_at = self.clock()
        self._thread = threading.Thread(target=self._loop, name="anchored-gaze", daemon=True)
        self._thread.start()
        return True

    def _loop(self) -> None:
        assert self._detector is not None and self._read_frame is not None
        while not self._stop.is_set():
            self.step()
            self._stop.wait(self.interval)

    def step(self) -> None:
        assert self._detector is not None and self._read_frame is not None
        try:
            frame = self._read_frame()
            if frame is not None and self._detector.has_face(frame):
                self.last_seen = self.clock()
        except Exception as exc:  # pragma: no cover - camera hiccups
            log.debug("presence frame failed: %s", exc)

    def present(self, now: float, grace_seconds: float) -> bool | None:
        """True/False while running; None when presence isn't being tracked."""
        if self.started_at is None:
            return None
        reference = self.last_seen if self.last_seen is not None else self.started_at
        return now - reference < grace_seconds

    def stop(self) -> None:
        self._stop.set()
        if self._capture is not None:
            try:
                self._capture.release()
            except Exception:  # pragma: no cover
                pass
