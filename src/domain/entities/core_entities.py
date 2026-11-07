"""Core game entities used by the monolithic game loop.

These classes are intentionally separate from ``src/domain/entities/item.py``,
``mob.py``, and ``player.py``. The latter are the modular component-based
model; Phase C must reconcile the two models instead of treating them as
interchangeable. Keeping this module dependency-free of ``darkdelve`` also
avoids a new import cycle.
"""

import random
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from ..value_objects.core_types import EquipmentSlot, ItemType, MobTier


@dataclass
class Item:
    id: str
    name: str
    item_type: ItemType
    symbol: str = "?"
    weight: int = 1
    value: int = 0
    damage_bonus: int = 0
    defense_bonus: int = 0
    to_hit_bonus: int = 0
    encumbrance: int = 0
    special_effect: Optional[str] = None
    effect_strength: int = 0
    description: str = ""
    equipped: bool = False
    equipped_slot: Optional[EquipmentSlot] = None
    identified: bool = False
    appearance: str = ""  # Unidentified appearance
    effects: Dict[str, int] = field(default_factory=dict)
    glyph: Optional[str] = None
    color: Tuple[int, int, int] = (255, 255, 255)
    equipment_slot: Optional[EquipmentSlot] = None
    # Fuzion fields
    dc: int = 0                             # Damage Class
    kd: int = 0                             # Killing Defense
    sd: int = 0                             # Stun Defense
    ed: int = 0                             # Energy Defense
    required_skill: Optional[str] = None      # Required skill category to equip/use

    def __post_init__(self):
        if self.glyph is not None:
            self.symbol = self.glyph
        else:
            # Set symbol based on item_type if not overridden by glyph
            if self.item_type == ItemType.POTION:
                self.symbol = "!"
            elif self.item_type == ItemType.WEAPON:
                self.symbol = "/"
            elif self.item_type == ItemType.ARMOR:
                self.symbol = "["
            elif self.item_type == ItemType.FOOD:
                self.symbol = ","
            elif self.item_type == ItemType.MISC:
                self.symbol = "*"
            elif self.item_type == ItemType.SCROLL:
                self.symbol = "?"
        if self.equipment_slot is not None:
            self.equipped_slot = self.equipment_slot

    def get_stat_string(self) -> str:
        stats = []
        if (self.damage_bonus or 0) > 0:
            stats.append(f"+{self.damage_bonus} DMG")
        if (self.to_hit_bonus or 0) > 0:
            stats.append(f"+{self.to_hit_bonus} HIT")
        if (self.defense_bonus or 0) > 0:
            stats.append(f"+{self.defense_bonus} DEF")
        if self.special_effect:
            stats.append(f"{self.special_effect}")
        return " [" + ", ".join(stats) + "]" if stats else ""

    def display_name(self, identified_types: Set[str]) -> str:
        if self.identified or self.item_type in (ItemType.POTION, ItemType.SCROLL) and self.id in identified_types:
            return f"{self.name}{self.get_stat_string()}"
        return self.appearance or f"unidentified {self.item_type.value}"

    # -- T-2026-0630-001: properties used by DropCommand / UseCommand --
    @property
    def is_droppable(self) -> bool:
        """Items are droppable unless they are equipped."""
        return not self.equipped

    @property
    def is_usable(self) -> bool:
        """Items are usable if they have a special_effect defined."""
        return self.special_effect is not None

    @property
    def consumable(self) -> bool:
        """A consumable item disappears when used (potions, scrolls, food, wands)."""
        return self.item_type in (ItemType.POTION, ItemType.SCROLL, ItemType.FOOD, ItemType.WAND)

    @property
    def effect(self) -> str:
        """Return the effect string in 'heal+XX' format for UseCommand."""
        if self.special_effect and self.effect_strength:
            return f"{self.special_effect}+{self.effect_strength}"
        return self.special_effect or ""


@dataclass
class MobTemplate:
    name: str
    symbol: str
    color: Tuple[int, int, int]
    tier: MobTier
    hp: int
    power: int
    defense: int
    speed: int = 100
    skills: List[str] = field(default_factory=list)
    loot_table: List[Dict] = field(default_factory=list)
    description: str = ""
    ai_type: str = "aggressive"
    armor_value: int = 0


@dataclass
class MobRoster:
    mobs: Dict[str, MobTemplate] = field(default_factory=dict)
    tier_distribution: Dict[MobTier, float] = field(default_factory=lambda: {
        MobTier.MINION: 0.4,
        MobTier.SOLDIER: 0.35,
        MobTier.ELITE: 0.2,
        MobTier.BOSS: 0.05,
    })

    def add_mob(self, mob_id: str, template: MobTemplate):
        self.mobs[mob_id] = template

    def add_mobs_from_dict(self, mobs_list: List[Dict]):
        # Mapping numeric indices to string names as a safety fallback
        numeric_tier_map = {1: "minion", 2: "soldier", 3: "elite", 4: "boss"}

        color_map = {
            "minion": (100, 200, 100),
            "soldier": (100, 150, 200),
            "elite": (200, 100, 100),
            "boss": (255, 0, 0),
        }

        for i, mob_data in enumerate(mobs_list):
            # FIX 1: Safely handle raw integers or strings coming from the AI model
            raw_tier = mob_data.get("tier", "minion")
            if isinstance(raw_tier, int):
                tier_str = numeric_tier_map.get(raw_tier, "minion")
            else:
                tier_str = str(raw_tier).lower()

            try:
                tier = MobTier(tier_str)
            except ValueError:
                tier = MobTier.MINION

            # FIX 2: Safely convert symbol to string and handle empty structures
            raw_symbol = str(mob_data.get("symbol", "?"))
            symbol = raw_symbol[0] if raw_symbol else "?"

            template = MobTemplate(
                name=mob_data.get("name", f"Enemy {i}"),
                symbol=symbol,
                color=color_map.get(tier_str, (150, 150, 150)),
                tier=tier,
                hp=int(mob_data.get("hp", 5)),
                power=int(mob_data.get("power", 2)),
                defense=int(mob_data.get("defense", 0)),
                speed=int(mob_data.get("speed", 100)),
                skills=mob_data.get("skills", []),
                description=mob_data.get("description", ""),
                ai_type=mob_data.get("ai_type", "aggressive"),
            )
            self.add_mob(template.name.lower().replace(" ", "_"), template)

    def spawn_random(self, count: int = 1) -> List[MobTemplate]:
        if not self.mobs:
            return []
        mobs = []
        for _ in range(count):
            tier = random.choices(
                list(self.tier_distribution.keys()),
                weights=list(self.tier_distribution.values())
            )[0]
            candidates = [m for m in self.mobs.values() if m.tier == tier]
            if candidates:
                mobs.append(random.choice(candidates))
        return mobs


@dataclass
class LevelTheme:
    name: str
    difficulty: int
    description: str
    room_count: int
    trap_density: float
    treasure_density: float
    ambient_description: str
    tile_set: str = "stone"
    monster_theme: str = "goblin"
    loot_theme: str = "martial"
    hazards: List[str] = field(default_factory=list)
    boss: Dict = field(default_factory=dict)
