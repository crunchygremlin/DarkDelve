"""Bark vocabulary — the closed command channel mobs coordinate through.

A bark is not story text with a mob attached. It is the audible surface of the
order/report channel: leaders bark orders down the chain of command, scouts bark
reports back up it, and the player hears the exchange before knowing what it means.

Stories own words; systems own numbers. The tokens, the meanings and the action
keys live here because combat reads them. A bark carries its tongue as data, so
the same vocabulary can be spoken by any garrison.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Dict, Optional, Tuple

__all__ = [
    "Bark",
    "BarkKind",
    "ORDER_TOKENS",
    "REPORT_TOKENS",
    "VOCABULARY",
    "TONGUE_DIFFICULTY",
    "TONGUE_BY_THEME",
    "tongue_for_theme",
]


class BarkKind(Enum):
    """Which way down the chain a bark travels."""

    ORDER = "order"    # leader -> squad
    REPORT = "report"  # subordinate -> leader


# token -> (action key, plain-English meaning)
ORDER_TOKENS: Dict[str, Tuple[str, str]] = {
    "ka": ("advance", "advance"),
    "tu": ("take", "take that one"),
    "sho": ("hold", "hold"),
    "ri": ("flank_left", "flank left"),
    "ra": ("flank_right", "flank right"),
    "nem": ("regroup", "regroup"),
    "ul": ("withdraw", "withdraw"),
}

REPORT_TOKENS: Dict[str, Tuple[str, str]] = {
    "tik": ("contact", "contact, that way"),
    "hok": ("wounded", "wounded"),
    "dan": ("target_down", "target down"),
    "sos": ("need_help", "need help"),
    "kem": ("way_clear", "way is clear"),
    "nul": ("nothing_here", "nothing here"),
}

VOCABULARY: Dict[str, Tuple[str, str, BarkKind]] = {}
for _token, (_action, _word) in ORDER_TOKENS.items():
    VOCABULARY[_token] = (_action, _word, BarkKind.ORDER)
for _token, (_action, _word) in REPORT_TOKENS.items():
    VOCABULARY[_token] = (_action, _word, BarkKind.REPORT)


# How much language it takes to follow a tongue outright. Comprehension is per
# tongue: a delver who can follow goblin still hears only noise from the
# Warden's servants.
TONGUE_DIFFICULTY: Dict[str, float] = {
    "goblin": 4.0,
    "beast": 4.0,
    "demon": 5.0,
    "undead": 5.0,
    "elemental": 6.0,
    "abyssal": 7.0,
}

TONGUE_BY_THEME: Dict[str, str] = {
    "spider_goblin": "goblin",
    "goblin": "goblin",
    "beast": "beast",
    "demon": "demon",
    "undead": "undead",
    "elemental": "elemental",
    "abyssal": "abyssal",
}


def tongue_for_theme(theme: str) -> str:
    """Map a level's monster theme to the tongue its garrison barks in."""
    return TONGUE_BY_THEME.get(theme or "", "goblin")


@dataclass(frozen=True)
class Bark:
    """One bark: a speaker, a token, and the payload the token carries."""

    speaker_id: str
    token: str
    tongue: str = "goblin"
    target_id: Optional[str] = None
    target_position: Optional[Tuple[int, int]] = None
    heard_turn: int = 0

    def __post_init__(self):
        if self.token not in VOCABULARY:
            raise ValueError(f"unknown bark token: {self.token!r}")

    @property
    def kind(self) -> BarkKind:
        """Whether this bark is an order or a report."""
        return VOCABULARY[self.token][2]

    @property
    def action(self) -> str:
        """The mechanical action the token maps to."""
        return VOCABULARY[self.token][0]

    @property
    def word(self) -> str:
        """The plain-English meaning, once the player has earned it."""
        return VOCABULARY[self.token][1]

    def spoken(self) -> str:
        """The untranslated form the player reads before decoding it."""
        return f"«{self.token}»"
