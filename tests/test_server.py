import json
import threading
import urllib.error
import urllib.request

import pytest

from anchored.server import RoomStore, clean_name, make_server
from anchored.social import SharedSession, new_room_code


@pytest.fixture
def server():
    srv = make_server("127.0.0.1", 0, token="")
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def token_server():
    srv = make_server("127.0.0.1", 0, token="s3cret")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def test_room_store_expires_members():
    now = [0.0]
    store = RoomStore(ttl=10, clock=lambda: now[0])
    store.heartbeat("ROOM-1", "a" * 16, "Nora", "focused")
    members = store.heartbeat("ROOM-1", "b" * 16, "Sam", "distracted")
    assert [m["name"] for m in members] == ["Nora", "Sam"]
    assert [m["you"] for m in members] == [False, True]
    now[0] = 11
    members = store.heartbeat("ROOM-1", "b" * 16, "Sam", "focused")
    assert [m["name"] for m in members] == ["Sam"]
    store.leave("ROOM-1", "b" * 16)
    assert store.room_count() == 0


def test_room_limits():
    store = RoomStore(max_members=1)
    store.heartbeat("ROOM", "a" * 16, "A", "focused")
    with pytest.raises(OverflowError):
        store.heartbeat("ROOM", "b" * 16, "B", "focused")


def test_clean_name():
    assert clean_name("  Nora\x00  ") == "Nora"
    assert clean_name("") == "Someone"
    assert len(clean_name("x" * 100)) == 40


def test_two_clients_see_each_other(server):
    room = new_room_code()
    a = SharedSession(server, room, "Nora")
    b = SharedSession(server, room, "Sam")
    a.heartbeat("focused")
    b.heartbeat("distracted")
    a.heartbeat("focused")
    assert a.peers() == (1, 0)
    assert b.peers() == (1, 1)
    assert {m["name"] for m in a.roster()} == {"Nora", "Sam"}
    b.stop()
    a.heartbeat("focused")
    assert a.peers() == (0, 0)


def test_unreachable_server_means_no_peers():
    s = SharedSession("http://127.0.0.1:9", "ROOM-XXXX", "Nora")
    s.heartbeat("focused")
    assert s.peers() == (0, 0)
    assert s.last_error


def _post(url, body, headers=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers or {}, method="POST")
    return urllib.request.urlopen(req, timeout=5)


def test_validation_errors(server):
    with pytest.raises(urllib.error.HTTPError) as e:
        _post(f"{server}/v1/rooms/!!/heartbeat", {"member_id": "a" * 16, "state": "focused"})
    assert e.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as e:
        _post(f"{server}/v1/rooms/ROOM/heartbeat", {"member_id": "a" * 16, "state": "napping"})
    assert e.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as e:
        _post(f"{server}/v1/rooms/ROOM/heartbeat", {"member_id": "short", "state": "focused"})
    assert e.value.code == 400
    with urllib.request.urlopen(f"{server}/healthz", timeout=5) as r:
        assert json.loads(r.read())["ok"] is True


def test_token_is_required(token_server):
    with pytest.raises(urllib.error.HTTPError) as e:
        _post(f"{token_server}/v1/rooms/ROOM/heartbeat", {"member_id": "a" * 16, "state": "focused"})
    assert e.value.code == 401
    good = SharedSession(token_server, "ROOM", "Nora", token="s3cret")
    good.heartbeat("focused")
    assert good.connected


def test_room_codes_are_readable():
    code = new_room_code()
    assert len(code) == 9 and code[4] == "-"
    assert not set(code) & set("01OIL")
