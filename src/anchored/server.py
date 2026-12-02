"""Relay server for shared lock-in sessions (digital body doubling).

Stateless apart from memory, standard library only. Each client sends a heartbeat every few
seconds with a display name and its session state; the reply lists everyone in the room.
Only names and states are shared, never goals, apps or screenshots.

Run it with ``anchored-server`` (or the Docker image) and point clients at it with
``ANCHORED_SERVER_URL``. Set ``ANCHORED_SERVER_TOKEN`` on both sides to keep strangers out.
"""

from __future__ import annotations

import argparse
import hmac
import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

log = logging.getLogger("anchored.server")

ROOM_RE = re.compile(r"^[A-Za-z0-9-]{4,32}$")
MEMBER_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
STATES = {"focused", "distracted", "alert", "recovering", "break", "finished"}
MAX_BODY = 4096


@dataclass
class Member:
    name: str
    state: str
    seen: float


class RoomStore:
    def __init__(
        self,
        ttl: float = 45.0,
        max_rooms: int = 10_000,
        max_members: int = 50,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.ttl = ttl
        self.max_rooms = max_rooms
        self.max_members = max_members
        self.clock = clock
        self._rooms: dict[str, dict[str, Member]] = {}
        self._lock = threading.Lock()

    def _gc(self, now: float) -> None:
        for code in list(self._rooms):
            members = self._rooms[code]
            for mid in [m for m, v in members.items() if now - v.seen > self.ttl]:
                del members[mid]
            if not members:
                del self._rooms[code]

    def heartbeat(self, room: str, member_id: str, name: str, state: str) -> list[dict[str, Any]]:
        now = self.clock()
        with self._lock:
            self._gc(now)
            members = self._rooms.get(room)
            if members is None:
                if len(self._rooms) >= self.max_rooms:
                    raise OverflowError("server is full")
                members = self._rooms[room] = {}
            if member_id not in members and len(members) >= self.max_members:
                raise OverflowError("room is full")
            members[member_id] = Member(name=name, state=state, seen=now)
            return [
                {"name": m.name, "state": m.state, "you": mid == member_id}
                for mid, m in sorted(members.items(), key=lambda kv: kv[1].name.casefold())
            ]

    def leave(self, room: str, member_id: str) -> None:
        with self._lock:
            members = self._rooms.get(room)
            if members and member_id in members:
                del members[member_id]
                if not members:
                    del self._rooms[room]

    def room_count(self) -> int:
        with self._lock:
            self._gc(self.clock())
            return len(self._rooms)


def clean_name(raw: Any) -> str:
    name = "".join(ch for ch in str(raw or "") if ch.isprintable()).strip()
    return name[:40] or "Someone"


def make_handler(store: RoomStore, token: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "AnchoredRelay/1.0"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            log.info("%s %s", self.address_string(), fmt % args)

        def _send(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self) -> bool:
            if not token:
                return True
            got = self.headers.get("Authorization", "")
            return hmac.compare_digest(got, f"Bearer {token}")

        def do_GET(self) -> None:  # noqa: N802 (http.server naming)
            if self.path == "/healthz":
                self._send(200, {"ok": True, "rooms": store.room_count()})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._authorized():
                self._send(401, {"error": "unauthorized"})
                return
            parts = self.path.strip("/").split("/")
            if len(parts) != 4 or parts[0] != "v1" or parts[1] != "rooms":
                self._send(404, {"error": "not found"})
                return
            room, action = parts[2], parts[3]
            if not ROOM_RE.match(room):
                self._send(400, {"error": "bad room code"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY:
                self._send(413, {"error": "body too large"})
                return
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(data, dict):
                    raise ValueError
            except ValueError:
                self._send(400, {"error": "invalid json"})
                return
            member_id = str(data.get("member_id", ""))
            if not MEMBER_RE.match(member_id):
                self._send(400, {"error": "bad member_id"})
                return
            if action == "heartbeat":
                state = str(data.get("state", ""))
                if state not in STATES:
                    self._send(400, {"error": "bad state"})
                    return
                try:
                    members = store.heartbeat(room, member_id, clean_name(data.get("name")), state)
                except OverflowError as exc:
                    self._send(429, {"error": str(exc)})
                    return
                self._send(200, {"members": members})
            elif action == "leave":
                store.leave(room, member_id)
                self._send(200, {"ok": True})
            else:
                self._send(404, {"error": "not found"})

    return Handler


def make_server(
    host: str = "127.0.0.1", port: int = 8765, token: str = "", store: RoomStore | None = None
) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(store or RoomStore(), token))
    server.daemon_threads = True
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Anchored shared-session relay server")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    parser.add_argument(
        "--token",
        default=os.environ.get("ANCHORED_SERVER_TOKEN", ""),
        help="shared secret clients must send (recommended when exposed to the internet)",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    server = make_server(args.host, args.port, args.token)
    log.info(
        "Anchored relay listening on http://%s:%d%s",
        args.host,
        args.port,
        " (token required)" if args.token else "",
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
