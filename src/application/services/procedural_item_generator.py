"""Random loot built from the Fuzion-style item point budget.

No model call: the depth and the Guardian's pressure set a point budget, a
rarity roll picks where in that budget to spend, and the item's stats are the
spend made visible. Seeded runs stay reproducible because all randomness goes
through the injected ``rng``.
"""

import random
import uuid
from typing import List, Optional

from src.domain.entities.core_entities import Item
from src.domain.value_objects.core_types import ItemType
from src.domain.value_objects.item_points import (
    DAMAGE_COST, DEFENSE_COST, TO_HIT_COST, item_point_budget,
)

__all__ = ["ProceduralItemGenerator"]

_RARITY_WEIGHTS = {
    "common": 0.50,
    "uncommon": 0.28,
    "rare": 0.15,
    "epic": 0.06,
    "legendary": 0.01,
}
_RARITY_FRACTION = {
    "common": 0.05,
    "uncommon": 0.30,
    "rare": 0.55,
    "epic": 0.80,
    "legendary": 1.00,
}
_RARITY_PREFIX = {
    "common": "Worn",
    "uncommon": "Keen",
    "rare": "Runed",
    "epic": "Masterwork",
    "legendary": "Ancient",
}
_RARITY_VALUE = {
    "common": 1.0,
    "uncommon": 1.6,
    "rare": 2.6,
    "epic": 4.0,
    "legendary": 6.0,
}

_WEAPONS = ("Longsword", "Dagger", "Mace", "Spear", "Axe", "Staff", "Warhammer")
_ARMORS = ("Chain Mail", "Leather Armor", "Scale Mail", "Shield", "Robe", "Plate")
_POTIONS = ("Healing Draught", "Elixir of Vigor", "Bitter Tonic", "Field Salve")
_SCROLLS = ("Scroll of Embers", "Scroll of Unbinding", "Scroll of the Deep", "Torn Tome")
_FOOD = ("Travel Ration", "Dried Meat", "Mushroom Cake", "Waterskin")
_MISC = ("Bone Charm", "Tarnished Idol", "Lockpicks", "Iron Key", "Warding Stone")

_ITEM_WEIGHTS = (
    (ItemType.WEAPON, 0.28),
    (ItemType.ARMOR, 0.22),
    (ItemType.POTION, 0.18),
    (ItemType.SCROLL, 0.08),
    (ItemType.FOOD, 0.12),
    (ItemType.MISC, 0.12),
)
_SYMBOLS = {
    ItemType.WEAPON: "/",
    ItemType.ARMOR: "[",
    ItemType.POTION: "!",
    ItemType.SCROLL: "?",
    ItemType.FOOD: ",",
    ItemType.MISC: "*",
}


class ProceduralItemGenerator:
    """Build random items whose stats fit a per-floor point budget."""

    def __init__(self, rng: Optional[random.Random] = None):
        self.rng = rng or random

    def generate(self, theme: str, count: int, depth: int,
                 pressure: float = 1.0,
                 power_scale: float = 1.0) -> List[Item]:
        low, high = item_point_budget(depth, pressure, power_scale)
        items: List[Item] = []
        for index in range(max(0, int(count))):
            item_type = self._roll_type()
            rarity = self._roll_rarity()
            target = low + round((high - low) * _RARITY_FRACTION[rarity])
            target = max(low, min(high, target))
            items.append(self._build(theme, depth, index, item_type, rarity, target))
        return items

    def _roll_type(self) -> ItemType:
        types = [t for t, _ in _ITEM_WEIGHTS]
        weights = [w for _, w in _ITEM_WEIGHTS]
        return self.rng.choices(types, weights=weights, k=1)[0]

    def _roll_rarity(self) -> str:
        rarities = list(_RARITY_WEIGHTS)
        weights = [_RARITY_WEIGHTS[r] for r in rarities]
        return self.rng.choices(rarities, weights=weights, k=1)[0]

    def _build(self, theme: str, depth: int, index: int, item_type: ItemType,
               rarity: str, points: int) -> Item:
        base = self._base_name(item_type)
        name = f"{_RARITY_PREFIX[rarity]} {base}"
        symbol = _SYMBOLS[item_type]

        damage = defense = to_hit = encumbrance = 0
        special: Optional[str] = None
        strength = 0
        weight = 1
        value = max(5, round(points * 5 * _RARITY_VALUE[rarity]))

        if item_type == ItemType.WEAPON:
            to_hit, damage = self._spend_weapon(points)
            weight = self.rng.randint(2, 6)
        elif item_type == ItemType.ARMOR:
            defense = max(1, min(8, points // DEFENSE_COST))
            encumbrance = min(4, 1 + defense // 3)
            weight = 3 + defense * 2
            if base == "Shield":
                encumbrance = min(3, encumbrance)
        elif item_type == ItemType.POTION:
            special, strength = "heal", max(10, min(120, points * 2))
            weight = 1
        elif item_type == ItemType.SCROLL:
            special, strength = "learn_spell", 1
            weight = 1
            value = max(value, points * 8)
        elif item_type == ItemType.FOOD:
            special, strength = "nutrition", max(100, min(900, points * 50))
            weight = 1
        else:
            if self.rng.random() < 0.35:
                special, strength = "turn_undead", max(1, points // 3)
            weight = self.rng.randint(1, 3)

        return Item(
            id=f"loot_{depth}_{index}_{uuid.uuid4().hex[:6]}",
            name=name,
            item_type=item_type,
            symbol=symbol,
            weight=weight,
            value=value,
            damage_bonus=damage,
            defense_bonus=defense,
            to_hit_bonus=to_hit,
            encumbrance=encumbrance,
            special_effect=special,
            effect_strength=strength,
            description=(f"A {rarity} {theme} {base.lower()} recovered from "
                         f"depth {depth}."),
        )

    def _spend_weapon(self, points: int):
        """Spend accuracy first only when the budget can afford it, then damage."""
        to_hit = 0
        if points >= TO_HIT_COST * 3 and self.rng.random() < 0.5:
            to_hit = 1
        if points >= TO_HIT_COST * 5 and self.rng.random() < 0.3:
            to_hit = 2
        damage = max(1, (points - to_hit * TO_HIT_COST) // DAMAGE_COST)
        return to_hit, damage

    def _base_name(self, item_type: ItemType) -> str:
        pools = {
            ItemType.WEAPON: _WEAPONS,
            ItemType.ARMOR: _ARMORS,
            ItemType.POTION: _POTIONS,
            ItemType.SCROLL: _SCROLLS,
            ItemType.FOOD: _FOOD,
            ItemType.MISC: _MISC,
        }
        return self.rng.choice(pools[item_type])
