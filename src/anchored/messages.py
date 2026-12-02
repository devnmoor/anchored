"""Re-orientation messages: a vision model when available, a written fallback when not."""

from __future__ import annotations

import base64
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from anchored.styles import STYLES

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class AlertContext:
    goal: str
    main_app: str
    minutes_remaining: float
    priority: str
    task_context: str
    distraction_app: str | None
    distraction_source: str  # "app" or "away"
    away_seconds: float
    peers_total: int = 0
    peers_focused: int = 0


@dataclass(frozen=True)
class GeneratedMessage:
    text: str
    source: str  # "llm" or "fallback"
    error: str | None = None


SYSTEM_MESSAGE = """You are a focus recovery assistant built for people with ADHD. Your job is to write a short, sharp re-orientation message the moment a user has drifted away from their work. It is shown in a full-screen alert after they have been away from their focus app for a while. It should re-orient them to where they left off and motivate them to return.

You understand two core things about the ADHD brain:

1. Time blindness: the brain has no reliable internal clock. Once a distraction becomes "now," the original task stops existing. Your message must make the task feel immediate and real again, not abstract or future.
2. Switching costs: re-engaging after a distraction takes real cognitive effort. Lower that friction by doing the memory work for them: tell them exactly where they were so they don't have to reconstruct it.

You will receive session context and up to two screenshots. The first image shows what the user was doing right before they got distracted. The second shows what is on screen now. If the context says they stepped away from the screen (for example to a phone), the second image may look like their work; the distraction was off-screen.

Write exactly 4 sentences.
1. Restore their working memory: be specific about visible content (file, section, line, heading), not just app names.
2. Give one concrete next action.
3. Remind them of their goal and how urgent it is.
4. Name what pulled them away, then close in the requested style.

Rules:
- Never use guilt, shame, or negative framing. Distraction is a neurological event, not a moral failure.
- Be direct and energizing, not preachy.
- Do not use filler like "It looks like..." or "It seems you were...".
- Do not describe both images; write as if you already know what happened.
- Do not mention that you are an AI or that you looked at their screen.
- Do not tell them to "try harder" or "stay focused"; give a concrete next action instead.
- Only state numbers (time, people) that appear in the session context."""


def _fmt_minutes(minutes: float) -> str:
    m = max(1, round(minutes))
    return f"{m} minute" + ("" if m == 1 else "s")


def build_user_text(ctx: AlertContext) -> str:
    lines = [
        f"The user is working on: {ctx.goal}",
        f"Focus application: {ctx.main_app}",
        f"Focus time remaining in this session: {_fmt_minutes(ctx.minutes_remaining)}",
        f"Priority: {ctx.priority}",
        f"Task context: {ctx.task_context or 'not given'}",
        f"Time away so far: {_fmt_minutes(ctx.away_seconds / 60)}",
    ]
    if ctx.distraction_source == "away":
        lines.append("What happened: they stepped away from the screen (no face at the webcam).")
    elif ctx.distraction_app:
        lines.append(f"What happened: they switched to {ctx.distraction_app}.")
    if ctx.peers_total:
        lines.append(
            f"Shared focus session: {ctx.peers_focused} of the {ctx.peers_total} other "
            f"{'person' if ctx.peers_total == 1 else 'people'} in their session "
            f"{'is' if ctx.peers_focused == 1 else 'are'} focused right now."
        )
    return "\n".join(lines)


def _image_part(path: Path) -> dict[str, Any]:
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}", "detail": "high"}}


def build_messages(
    ctx: AlertContext, style: str, last_focus: Path | None, distracted: Path | None
) -> list[dict[str, Any]]:
    content: list[dict[str, Any]] = [{"type": "text", "text": build_user_text(ctx)}]
    if last_focus is not None:
        content.append({"type": "text", "text": "Image 1: right before they got distracted."})
        content.append(_image_part(last_focus))
    if distracted is not None:
        content.append({"type": "text", "text": "Image 2: what is on screen now."})
        content.append(_image_part(distracted))
    if last_focus is None and distracted is None:
        content.append({"type": "text", "text": "No screenshots are available; use the context only."})
    content.append(
        {
            "type": "text",
            "text": "Write the 4-sentence re-orientation message now, following the rules above. "
            + STYLES[style].llm_instruction,
        }
    )
    return [{"role": "system", "content": SYSTEM_MESSAGE}, {"role": "user", "content": content}]


def fallback_message(ctx: AlertContext, style: str) -> str:
    """A context-aware message for when the vision model is unavailable (offline, no key)."""
    left = _fmt_minutes(ctx.minutes_remaining)
    goal = ctx.goal.strip().rstrip(".") or "your task"
    context = f" for your {ctx.task_context.strip()}" if ctx.task_context.strip() else ""
    if ctx.distraction_source == "away":
        pulled = "Whatever pulled you away from the screen can wait"
    elif ctx.distraction_app:
        pulled = f"{ctx.distraction_app} can wait"
    else:
        pulled = "The detour can wait"
    first = f"Your work is waiting in {ctx.main_app}: {goal}."
    second = f"Switch back to {ctx.main_app} and pick up the very next small step."
    third = f"This is {ctx.priority} priority{context}, with {left} of focus left."
    closers = {
        "urgency": f"{pulled}; those {left} start counting the moment you're back.",
        "specificity": f"{pulled}; open the exact spot you were last editing and start there.",
        "momentum": f"{pulled}; you'd already built momentum, so the next step is the easy one.",
        "social": (
            f"{pulled}; {ctx.peers_focused} of the {ctx.peers_total} people in your session "
            "are heads-down right now, so join them."
            if ctx.peers_total
            else f"{pulled}; get back to it."
        ),
    }
    return " ".join([first, second, third, closers[style]])


class MessageGenerator:
    def __init__(
        self,
        model: str,
        timeout_seconds: float = 30.0,
        api_key: str | None = None,
        client: Any = None,
    ) -> None:
        self.model = model
        self.timeout_seconds = timeout_seconds
        self._api_key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")
        self._client = client
        self.last_error: str | None = None

    @property
    def enabled(self) -> bool:
        return self._client is not None or bool(self._api_key)

    def _get_client(self) -> Any:
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(api_key=self._api_key, timeout=self.timeout_seconds, max_retries=1)
        return self._client

    def generate(
        self,
        ctx: AlertContext,
        style: str,
        last_focus: Path | None = None,
        distracted: Path | None = None,
    ) -> GeneratedMessage:
        if not self.enabled:
            return GeneratedMessage(fallback_message(ctx, style), "fallback", "no OPENAI_API_KEY")
        try:
            response = self._get_client().chat.completions.create(
                model=self.model, messages=build_messages(ctx, style, last_focus, distracted)
            )
            text = (response.choices[0].message.content or "").strip()
            if not text:
                raise ValueError("empty response")
            self.last_error = None
            return GeneratedMessage(text, "llm")
        except Exception as exc:  # network, auth, rate limit, bad model name...
            self.last_error = f"{type(exc).__name__}: {exc}"
            log.warning("vision model call failed, using fallback message: %s", self.last_error)
            return GeneratedMessage(fallback_message(ctx, style), "fallback", self.last_error)
