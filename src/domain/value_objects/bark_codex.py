"""The player's bark codex: learn the language by watching what happens.

A token renders untranslated — ``«ka»`` — until the player has earned it, either
by watching the same bark produce the same action three times, or by having
enough ``language`` to follow the tongue outright. Codex state belongs to the
run; nothing here touches disk.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from src.domain.value_objects.bark import Bark, BarkKind, TONGUE_DIFFICULTY

__all__ = ["BarkCodex", "OBSERVATIONS_TO_DECODE", "CATEGORY_LANGUAGE"]

# Corroborated observations before a token joins the codex.
OBSERVATIONS_TO_DECODE = 3
# Language needed to at least tell an order from a report.
CATEGORY_LANGUAGE = 2.0


@dataclass(frozen=True)
class _Observations:
    """How many times one token has been seen producing one action."""

    count: int = 0


class BarkCodex:
    """Per-run record of which barks the player has decoded."""

    def __init__(self, language: float = 0.0):
        # 0-10 rating: (INT + CHA) / 5, the same scale TONGUE_DIFFICULTY uses.
        self.language = float(language)
        self._observations: Dict[Tuple[str, str, str], int] = {}
        self.decoded: Dict[Tuple[str, str], str] = {}
        self._announcements: List[str] = []

    # -- comprehension ---------------------------------------------------
    def comprehension(self, tongue: str) -> str:
        """Return ``"words"``, ``"category"`` or ``"none"`` for a tongue."""
        difficulty = TONGUE_DIFFICULTY.get(tongue)
        if difficulty is None:
            return "none"
        if self.language >= difficulty:
            return "words"
        if self.language >= CATEGORY_LANGUAGE:
            return "category"
        return "none"

    def knows(self, bark: Bark) -> bool:
        """True once this token is decoded for this tongue."""
        return (bark.tongue, bark.token) in self.decoded

    # -- learning --------------------------------------------------------
    def hear(self, bark: Bark, observed_action: Optional[str] = None) -> Optional[str]:
        """Record a hearing; decode on the third corroborated observation.

        ``observed_action`` is what the player actually watched the listeners do.
        Pass ``None`` for a bark whose order was interrupted (listeners dead,
        path blocked): an unexplained bark must never teach anything.
        """
        if observed_action is None:
            return None
        key = (bark.tongue, bark.token, observed_action)
        self._observations[key] = self._observations.get(key, 0) + 1
        if self._observations[key] < OBSERVATIONS_TO_DECODE:
            return None
        return self._decode(bark)

    def _decode(self, bark: Bark) -> Optional[str]:
        key = (bark.tongue, bark.token)
        if key in self.decoded:
            return None
        self.decoded[key] = bark.word
        self._announcements.append(f"You think {bark.spoken()} means: {bark.word}.")
        return bark.word

    # -- rendering -------------------------------------------------------
    def render(self, bark: Bark) -> str:
        """Render a bark for the message log, translating only what is earned."""
        key = (bark.tongue, bark.token)
        if key in self.decoded:
            return self.decoded[key]
        mode = self.comprehension(bark.tongue)
        if mode == "words":
            self._decode(bark)
            return bark.word
        if mode == "category":
            return "an order" if bark.kind is BarkKind.ORDER else "a report"
        return bark.spoken()

    def pop_announcements(self) -> List[str]:
        """Return and clear the one-line 'you think ...' decode notices."""
        announcements, self._announcements = self._announcements, []
        return announcements
