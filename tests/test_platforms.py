import os
import sys

import pytest

from anchored.platforms import ActiveApp, get_platform, unique_sorted
from anchored.platforms.linux import parse_pid, parse_window_ids, parse_wm_class
from anchored.ui import SetupResult, match_app


def test_parse_xprop_output():
    assert parse_window_ids("_NET_ACTIVE_WINDOW(WINDOW): window id # 0x3a00007") == ["0x3a00007"]
    assert parse_window_ids("_NET_ACTIVE_WINDOW(WINDOW): window id # 0x0") == []
    assert parse_window_ids("_NET_CLIENT_LIST(WINDOW): window id # 0x1, 0x2a") == ["0x1", "0x2a"]
    text = 'WM_CLASS(STRING) = "code", "Code"\n_NET_WM_PID(CARDINAL) = 4242\n'
    assert parse_wm_class(text) == "Code"
    assert parse_pid(text) == 4242
    assert parse_wm_class("WM_CLASS:  not found.") is None


def test_unique_sorted_is_case_insensitive():
    assert unique_sorted(["code", "Code", " Slack ", "", "arc"]) == ["arc", "code", "Slack"]


def test_active_app_is_self():
    assert ActiveApp("Python", pid=os.getpid()).is_self
    assert not ActiveApp("Code", pid=1).is_self
    assert not ActiveApp("Code").is_self


def test_match_app_and_focus_apps():
    assert match_app("google chrome", ["Code", "Google Chrome"]) == "Google Chrome"
    assert match_app("vim", ["Code"]) is None
    s = SetupResult("g", 25, "Code", ["code", "Terminal", "Terminal"], "high", "")
    assert s.focus_apps == ("Code", "Terminal")


def test_windows_exe_name():
    from anchored.platforms.windows import exe_to_name

    assert exe_to_name(r"C:\Program Files\Microsoft VS Code\Code.exe") == "Code"
    assert exe_to_name(r"C:\Windows\explorer.EXE") == "explorer"


def test_real_platform_does_not_crash():
    """Runs on every CI OS. On headless runners there may be no frontmost app at all."""
    p = get_platform()
    app = p.active_app()
    assert app is None or isinstance(app.name, str)
    assert isinstance(p.open_apps(), list)
    assert isinstance(p.problems(), list)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_mac_quoting():
    from anchored.platforms.macos import _quote

    assert _quote('Bob "The" App') == '"Bob \\"The\\" App"'
