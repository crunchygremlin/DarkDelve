"""The story module: everything narrative behind one frozen object.

Rule: stories own words, systems own numbers. A ``StoryModule`` carries no value
that combat or generation reads as a number, so swapping it changes only strings.
Bands let a module escalate without knowing ``max_depth``.
"""

from dataclasses import dataclass
from typing import Dict, List

__all__ = ["BANDS", "StoneSpec", "StoryModule"]


BANDS = ("early", "mid", "deep", "cell")


@dataclass(frozen=True)
class StoneSpec:
    """The name and pickup text for a piece of the Guardian's power."""

    name: str
    den_label: str
    claim_text: str
    forfeit_text: str = ""


@dataclass(frozen=True)
class StoryModule:
    """One story's text, names and banks. No numbers, no mechanics."""

    id: str
    title: str
    premise: str
    guardian_name: str
    guard_noun: str
    stone: StoneSpec
    themes: Dict[str, str]                 # mood -> one-line dungeon theme
    clue_bank: Dict[str, List[str]]        # depth band -> clues
    overheard: Dict[str, List[str]]        # depth band -> garrison lines
    objective_text: str
    death_text: str
    victory_text: str

    def band_for_depth(self, depth: int) -> str:
        """Pick a text band without the module knowing the dungeon's depth."""
        if depth <= 5:
            return "early"
        if depth <= 12:
            return "mid"
        if depth <= 24:
            return "deep"
        return "cell"

    def theme_for_mood(self, mood: str) -> str:
        """The one-line theme for a mood, falling back to the cynical line."""
        return self.themes.get(mood) or self.themes.get("cynical", "")

    def clues_for_depth(self, depth: int) -> List[str]:
        """Deterministic clue texts for this depth; usable with no model."""
        return list(self.clue_bank.get(self.band_for_depth(depth), []))

    def overheard_for_depth(self, depth: int) -> List[str]:
        """Payload-free garrison lines for this depth."""
        return list(self.overheard.get(self.band_for_depth(depth), []))
