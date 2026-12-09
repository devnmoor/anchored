from PIL import Image

from anchored.messages import (
    AlertContext,
    MessageGenerator,
    build_messages,
    build_user_text,
    fallback_message,
)
from anchored.styles import STYLE_NAMES

CTX = AlertContext(
    goal="finish the lit review section",
    main_app="Code",
    minutes_remaining=22.4,
    priority="high",
    task_context="research",
    distraction_app="Google Chrome",
    distraction_source="app",
    away_seconds=310,
)


def test_user_text_uses_minutes_not_seconds():
    text = build_user_text(CTX)
    assert "22 minutes" in text
    assert "1344" not in text
    assert "Time away so far: 5 minutes" in text
    assert "switched to Google Chrome" in text
    assert "Shared focus session" not in text


def test_user_text_social_numbers():
    ctx = AlertContext(**{**CTX.__dict__, "peers_total": 3, "peers_focused": 2})
    assert "2 of the 3 other people in their session are focused" in build_user_text(ctx)


def test_away_source_is_explained():
    ctx = AlertContext(**{**CTX.__dict__, "distraction_source": "away"})
    assert "stepped away from the screen" in build_user_text(ctx)
    assert "pulled you away from the screen" in fallback_message(ctx, "urgency")


def test_messages_include_images_in_order(tmp_path):
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    Image.new("RGB", (4, 4)).save(a)
    Image.new("RGB", (4, 4)).save(b)
    msgs = build_messages(CTX, "momentum", a, b)
    assert msgs[0]["role"] == "system"
    parts = msgs[1]["content"]
    kinds = [p["type"] for p in parts]
    assert kinds == ["text", "text", "image_url", "text", "image_url", "text"]
    assert parts[2]["image_url"]["url"].startswith("data:image/png;base64,")
    assert "close to finishing" in parts[-1]["text"]


def test_messages_without_screenshots():
    parts = build_messages(CTX, "urgency", None, None)[1]["content"]
    assert not any(p["type"] == "image_url" for p in parts)


def test_fallback_messages_are_four_sentences_and_guilt_free():
    for style in STYLE_NAMES:
        text = fallback_message(CTX, style)
        assert text.count(". ") + text.count("; ") >= 3
        for bad in ("should have", "lazy", "failed", "again?"):
            assert bad not in text.lower()
        assert "22 minutes" in text


def test_fallback_social_without_peers_never_invents_people():
    text = fallback_message(CTX, "social")
    assert "people" not in text


def test_generator_without_key_falls_back():
    gen = MessageGenerator("m", api_key="")
    out = gen.generate(CTX, "urgency")
    assert out.source == "fallback" and out.error


def test_generator_errors_fall_back():
    class Boom:
        class chat:  # noqa: N801
            class completions:  # noqa: N801
                @staticmethod
                def create(**_kw):
                    raise TimeoutError("network down")

    gen = MessageGenerator("m", client=Boom())
    out = gen.generate(CTX, "specificity")
    assert out.source == "fallback"
    assert "network down" in out.error
    assert gen.last_error
