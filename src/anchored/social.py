"""Client side of shared lock-in sessions."""

from __future__ import annotations

import json
import logging
import secrets
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L


def new_room_code() -> str:
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


class SharedSession:
    def __init__(
        self,
        server_url: str,
        room: str,
        name: str,
        token: str = "",
        interval_seconds: float = 5.0,
        stale_seconds: float = 30.0,
    ) -> None:
        self.base = server_url.rstrip("/")
        self.room = room.strip().upper()
        self.name = name.strip() or "Someone"
        self.token = token
        self.interval = interval_seconds
        self.stale_seconds = stale_seconds
        self.member_id = uuid.uuid4().hex
        self.members: list[dict[str, Any]] = []
        self.last_ok: float | None = None
        self.last_error: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()

    def _post(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            f"{self.base}/v1/rooms/{self.room}/{action}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read() or b"{}")

    def heartbeat(self, state: str) -> None:
        try:
            data = self._post("heartbeat", {"member_id": self.member_id, "name": self.name, "state": state})
            with self._lock:
                self.members = list(data.get("members", []))
                self.last_ok = time.time()
                self.last_error = None
        except (urllib.error.URLError, OSError, ValueError) as exc:
            with self._lock:
                self.last_error = str(exc)
            log.debug("heartbeat failed: %s", exc)

    def start(self, state_fn: Callable[[], str]) -> None:
        def loop() -> None:
            while not self._stop.is_set():
                self.heartbeat(state_fn())
                self._stop.wait(self.interval)

        self._thread = threading.Thread(target=loop, name="anchored-social", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        try:
            self._post("leave", {"member_id": self.member_id})
        except (urllib.error.URLError, OSError, ValueError):
            pass

    @property
    def connected(self) -> bool:
        with self._lock:
            return self.last_ok is not None and time.time() - self.last_ok < self.stale_seconds

    def peers(self) -> tuple[int, int]:
        """(others in the room, others currently focused). Zero when the server is unreachable."""
        if not self.connected:
            return 0, 0
        with self._lock:
            others = [m for m in self.members if not m.get("you")]
        focused = sum(1 for m in others if m.get("state") in ("focused", "recovering"))
        return len(others), focused

    def roster(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.members) if self.connected else []
