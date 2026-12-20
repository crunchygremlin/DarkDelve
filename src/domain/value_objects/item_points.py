"""Fuzion-style points for loot.

The dungeon already budgets monsters with a power band and the Guardian's
denial pressure. Items use the same idea: a depth/pressure budget of creation
points, spent on damage, accuracy, defense, or an effect. The point values are
small integers so an item can be scored and compared without touching combat.
"""

from typing import Any, Tuple

from src.domain.value_objects.depth_scaling import POWER_CAP

__all__ = [
    "DAMAGE_COST",
    "DEFENSE_COST",
    "TO_HIT_COST",
    "effect_points",
    "item_point_budget",
    "item_power_points",
    "rarity_for_points",
]

TO_HIT_COST = 4
DAMAGE_COST = 3
DEFENSE_COST = 3

_RARITY_THRESHOLDS = (
    ("common", 0.50),
    ("uncommon", 0.70),
    ("rare", 0.88),
    ("epic", 0.97),
    ("legendary", 1.01),
)


def item_point_budget(depth: int, pressure: float = 1.0,
                      scale: float = 1.0) -> Tuple[int, int]:
    """Return the (low, high) creation-point budget for one item.

    The centre follows the same character-power curve as the monster bands,
    capped at ``POWER_CAP`` so loot does not outgrow the combat model. Pressure
    trims the budget by at most a quarter; a floor the Guardian has stopped
    defending is also a floor it has stopped stocking.
    """
    depth = max(1, int(depth))
    pressure = max(0.0, min(1.0, float(pressure)))
    scale = max(0.5, min(1.5, float(scale)))

    centre = min(POWER_CAP, 10 + (depth - 1) * 3)
    factor = (0.75 + 0.25 * pressure) * scale
    low = max(4, int(round((5 + centre / 4) * factor)))
    high = max(low + 1, int(round((8 + centre / 3) * factor)))
    return low, high


def effect_points(keyword: str, strength: int) -> int:
    """Point cost of a special effect, in the same units as item stats."""
    if not keyword:
        return 0
    strength = max(0, int(strength or 0))
    if keyword == "heal":
        return max(1, strength // 2)
    if keyword == "nutrition":
        return max(1, strength // 50)
    if keyword == "learn_spell":
        return 4
    return max(1, strength * 3)


def item_power_points(item: Any) -> int:
    """Score an item with the same point costs used to build it."""
    points = (
        max(0, int(getattr(item, "damage_bonus", 0) or 0)) * DAMAGE_COST
        + max(0, int(getattr(item, "defense_bonus", 0) or 0)) * DEFENSE_COST
        + max(0, int(getattr(item, "to_hit_bonus", 0) or 0)) * TO_HIT_COST
    )
    keyword = getattr(item, "special_effect", None) or ""
    strength = getattr(item, "effect_strength", 0) or 0
    return points + effect_points(keyword, strength)


def rarity_for_points(points: int, ceiling: int) -> str:
    """Map a spend against the floor's ceiling to a rarity label."""
    ratio = max(0, int(points)) / max(1, int(ceiling))
    for name, threshold in _RARITY_THRESHOLDS:
        if ratio < threshold:
            return name
    return "legendary"
