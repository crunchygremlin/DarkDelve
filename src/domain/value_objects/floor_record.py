"""One floor's scorecard, written for the DM and read as context only.

The old feedback loop turned a floor into a 0.8-1.3 difficulty multiplier. That
made the DM a third player with a dial. This record keeps the measurements and
drops the dial: it tells the next floor's designer what the last floor cost each
side, and the engine still owns every number.
"""

from dataclasses import asdict, dataclass, fields
from typing import Any, Dict

__all__ = ["FloorRecord"]


@dataclass(frozen=True)
class FloorRecord:
    """What one floor cost the delver and what it cost the garrison."""

    depth: int
    theme_name: str = "Unknown"
    monster_theme: str = "unknown"
    monsters_killed: int = 0
    total_monsters: int = 0
    turns_taken: int = 0
    damage_taken: int = 0
    max_hp: int = 0
    close_calls: int = 0
    stones_taken: int = 0

    @property
    def hp_fraction_lost(self) -> float:
        if self.max_hp <= 0:
            return 0.0
        return min(1.0, max(0.0, self.damage_taken / self.max_hp))

    @property
    def kill_fraction(self) -> float:
        if self.total_monsters <= 0:
            return 0.0
        return min(1.0, max(0.0, self.monsters_killed / self.total_monsters))

    def to_prompt_line(self) -> str:
        """A compact, deterministic line the floor-plan prompt can carry."""
        hp = f"{round(self.hp_fraction_lost * 100)}% max HP"
        kills = (
            f"{self.monsters_killed}/{self.total_monsters} creatures"
            if self.total_monsters
            else "no garrison recorded"
        )
        close = "1 close call" if self.close_calls else "no close calls"
        return (
            f"Depth {self.depth} ({self.monster_theme}, {self.theme_name}): "
            f"{self.turns_taken} turns, {self.damage_taken} damage ({hp}), "
            f"{close}, {kills}, {self.stones_taken} stones taken."
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "FloorRecord":
        if not isinstance(raw, dict):
            raise TypeError("FloorRecord needs a mapping")
        known = {field.name for field in fields(cls)}
        return cls(**{key: raw[key] for key in raw if key in known})
