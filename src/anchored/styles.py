"""The four prompt styles: the arms the learning engine chooses between."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Style:
    name: str
    summary: str
    llm_instruction: str
    needs_peers: bool = False


STYLES: dict[str, Style] = {
    "urgency": Style(
        "urgency",
        "Makes the time remaining feel immediate",
        "In the fourth sentence, after naming what specifically pulled them away, close with "
        "urgency: make the time remaining feel visceral and immediate.",
    ),
    "specificity": Style(
        "specificity",
        "Names exactly where you left off",
        "In the fourth sentence, after naming what specifically pulled them away, close by "
        "naming exactly where they left off in their work.",
    ),
    "momentum": Style(
        "momentum",
        "Frames going back as finishing something you'd nearly done",
        "In the fourth sentence, after naming what specifically pulled them away, close by "
        "pointing to something they were close to finishing, so returning feels like the "
        "natural next move.",
    ),
    "social": Style(
        "social",
        "Points out that others in your session are still focused",
        "In the fourth sentence, after naming what specifically pulled them away, close by "
        "referencing the people in their shared focus session, using only the real numbers "
        "given in the session context.",
        needs_peers=True,
    ),
}

STYLE_NAMES: tuple[str, ...] = tuple(STYLES)


def available_styles(peers_online: int) -> list[str]:
    """The social style only makes sense (and is only truthful) when real peers are present."""
    return [s.name for s in STYLES.values() if not s.needs_peers or peers_online > 0]
