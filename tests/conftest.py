import pytest


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Every test gets its own data folder and no real API key."""
    monkeypatch.setenv("ANCHORED_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    for key in list(__import__("os").environ):
        if key.startswith("ANCHORED_") and key != "ANCHORED_HOME":
            monkeypatch.delenv(key, raising=False)
    return tmp_path / "home"


class FakeClock:
    def __init__(self, t: float = 1_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


@pytest.fixture
def clock():
    return FakeClock()
