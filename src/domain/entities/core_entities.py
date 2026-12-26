"""Canonical runtime entities used by the game loop.

``Entity`` and ``Inventory`` here are the runtime model used by ``darkdelve``,
the save system, combat, and commands. The component-based classes in
``entity.py``, ``item.py``, ``mob.py``, and ``player.py`` are a separate legacy
model used by modular services; their inventory and equipment representation is
different, so they are neither aliases nor drop-in replacements. Keeping this
module free of any ``darkdelve`` import also avoids a new import cycle.
"""

import random
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np

from ..value_objects.combat_config import COMBAT_CONFIG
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


def safe_ascii_symbol(raw: Any, default: str = "?") -> str:
    """Return one printable ASCII character for an LLM sprite symbol."""
    text = str(raw) if raw is not None else ""
    if text and ord(text[0]) < 128 and text[0].isprintable() and not text[0].isspace():
        return text[0]
    return default


def coerce_mob_tier(raw: Any) -> MobTier:
    """Map an LLM tier value (a name or a number 1-5) to a MobTier."""
    if isinstance(raw, bool):
        return MobTier.MINION
    key = None
    if isinstance(raw, (int, float)):
        key = int(raw)
    elif isinstance(raw, str) and raw.strip().isdigit():
        key = int(raw.strip())
    if key is not None:
        return {1: MobTier.MINION, 2: MobTier.SOLDIER, 3: MobTier.ELITE,
                4: MobTier.BOSS, 5: MobTier.BOSS}.get(key, MobTier.MINION)
    try:
        return MobTier(str(raw).strip().lower())
    except (ValueError, TypeError):
        return MobTier.MINION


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
        color_map = {
            "minion": (100, 200, 100),
            "soldier": (100, 150, 200),
            "elite": (200, 100, 100),
            "boss": (255, 0, 0),
        }

        for i, mob_data in enumerate(mobs_list):
            # Safely handle tier names and numbers coming from the AI model.
            tier = coerce_mob_tier(mob_data.get("tier", "minion"))
            tier_str = tier.value

            # Safely convert symbol to one printable ASCII character.
            symbol = safe_ascii_symbol(mob_data.get("symbol", "?"))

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
            key = template.name.lower().replace(" ", "_")
            suffix = 2
            while key in self.mobs:
                key = f"{template.name.lower().replace(' ', '_')}_{suffix}"
                suffix += 1
            self.add_mob(key, template)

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


@dataclass
class Inventory:
    items: List[Item] = field(default_factory=list)
    max_weight: int = 100
    equipment: Dict[EquipmentSlot, Optional[Item]] = field(default_factory=dict)
    capacity: int = 26

    def __post_init__(self):
        if not self.equipment:
            self.equipment = {slot: None for slot in EquipmentSlot}

    def _weight_value(self, value) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0

    def add_item(self, item: Item) -> bool:
        if item is None:
            return False
        if len(self.items) >= self.capacity:
            return False
        if self.get_total_weight() + self._weight_value(item.weight) > self.max_weight:
            return False
        self.items.append(item)
        return True

    def remove_item(self, item_id: str) -> bool:
        for i, item in enumerate(self.items):
            if isinstance(item_id, Item) and item is item_id or not isinstance(item_id, Item) and item.id == item_id:
                if item.equipped:
                    self.unequip(item.id)
                self.items.pop(i)
                return True
        return False

    def find_item(self, item_id: str) -> Optional[Item]:
        for item in self.items:
            if item.id == item_id:
                return item
        return None

    def get_item(self, index: int) -> Optional[Item]:
        if 0 <= index < len(self.items):
            return self.items[index]
        return None

    def equip(self, item_id: str, slot: EquipmentSlot) -> bool:
        item = self.find_item(item_id)
        if not item:
            return False

        valid_slots = self._get_valid_slots_for_item(item)
        if slot not in valid_slots:
            return False

        if self.equipment[slot] is not None:
            old_item = self.equipment[slot]
            old_item.equipped = False
            old_item.equipped_slot = None

        item.equipped = True
        item.equipped_slot = slot
        self.equipment[slot] = item
        return True

    def unequip(self, item_id: str) -> bool:
        item = self.find_item(item_id)
        if not item or not item.equipped:
            return False
        if item.equipped_slot:
            self.equipment[item.equipped_slot] = None
        item.equipped = False
        item.equipped_slot = None
        return True

    def _get_valid_slots_for_item(self, item: Item) -> List[EquipmentSlot]:
        if item.item_type == ItemType.WEAPON:
            return [EquipmentSlot.MAIN_HAND, EquipmentSlot.OFF_HAND]
        elif item.item_type == ItemType.ARMOR:
            name_lower = item.name.lower()
            if "helm" in name_lower or "hat" in name_lower or "cap" in name_lower:
                return [EquipmentSlot.HEAD]
            elif "chest" in name_lower or "mail" in name_lower or "armor" in name_lower or "plate" in name_lower or "robe" in name_lower or "shirt" in name_lower:
                return [EquipmentSlot.CHEST]
            elif "glove" in name_lower or "gauntlet" in name_lower or "hand" in name_lower:
                return [EquipmentSlot.HANDS]
            elif "leg" in name_lower or "pant" in name_lower or "greave" in name_lower:
                return [EquipmentSlot.LEGS]
            elif "boot" in name_lower or "shoe" in name_lower or "sandal" in name_lower:
                return [EquipmentSlot.FEET]
            elif "shield" in name_lower:
                return [EquipmentSlot.OFF_HAND]
        elif item.item_type == ItemType.ACCESSORY:
            name_lower = item.name.lower()
            if "ring" in name_lower:
                return [EquipmentSlot.RING]
            elif "amulet" in name_lower or "necklace" in name_lower or "pendant" in name_lower:
                return [EquipmentSlot.NECK]
        return []

    def get_total_weight(self) -> int:
        return sum(self._weight_value(item.effects.get("weight", item.weight)) for item in self.items)

    def get_defense_bonus(self) -> int:
        return sum(item.defense_bonus for item in self.equipment.values() if item and item.equipped)

    def get_damage_bonus(self) -> int:
        weapon = self.equipment[EquipmentSlot.MAIN_HAND]
        return weapon.damage_bonus if weapon and weapon.equipped else 0

    def get_to_hit_bonus(self) -> int:
        weapon = self.equipment[EquipmentSlot.MAIN_HAND]
        return weapon.to_hit_bonus if weapon and weapon.equipped else 0


@dataclass
class Entity:
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    x: int = 0
    y: int = 0
    char: str = "@"
    color: Tuple[int, int, int] = (255, 255, 255)
    name: str = "Unknown"
    blocks: bool = True
    hp: int = 10
    max_hp: int = 10
    power: int = 3
    defense: int = 1
    speed: int = 100
    intel_tier: int = 1
    is_commander: bool = False
    home_position: Tuple[int, int] = (0, 0)
    current_command: Optional[Dict] = None
    pending_command: bool = False
    item: Optional["Item"] = None

    # Player-specific
    inventory: Optional[Inventory] = None
    stats: Dict[str, int] = field(default_factory=lambda: {
        'str': 10, 'dex': 10, 'con': 10, 'int': 10, 'wis': 10, 'cha': 10
    })
    level: int = 1
    xp: int = 0
    xp_to_next: int = 100
    skill_points: int = 0
    known_skills: List[str] = field(default_factory=list)
    armor_value_override: int = 0
    skills: List[str] = field(default_factory=list)
    combat_dv_modifier: float = 1.0
    combat_av_modifier: float = 1.0
    combat_attack_modifier: float = 1.0
    nutrition: int = 1000
    max_nutrition: int = 2000
    gold: int = 0
    kill_count: int = 0
    identified_types: Set[str] = field(default_factory=set)
    flags: Set[str] = field(default_factory=set)

    # Status effects
    effects: Dict[str, int] = field(default_factory=dict)  # effect -> duration
    components: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_alive(self) -> bool:
        return self.hp > 0

    @property
    def to_hit_bonus(self) -> int:
        if self.inventory:
            return self.inventory.get_to_hit_bonus()
        return 0

    @property
    def damage_bonus(self) -> int:
        if self.inventory:
            return self.inventory.get_damage_bonus()
        return 0

    @property
    def defense_value(self) -> int:
        stats = getattr(self, 'stats', None)
        if stats is None:
            reflex = 0
        elif hasattr(stats, 'get_modifier'):
            reflex = stats.get_modifier('dexterity')
        else:
            reflex = (stats.get('dex', 10) - 10) // 2
        comp_def = int(self.defense * COMBAT_CONFIG.DEFENSE_COMPRESSION)
        dodge = getattr(self, 'dodge_bonus', 0)
        return COMBAT_CONFIG.BASE_DV + reflex + comp_def + dodge

    @property
    def armor_class(self) -> int:
        # DEPRECATED alias – remove after one release
        return self.defense_value

    @property
    def armor_value(self) -> int:
        base = 0
        if self.inventory:
            base += self.inventory.get_defense_bonus()
        base += self.armor_value_override
        return base

    def move_to(self, x: int, y: int, dungeon_map: np.ndarray, entities: List['Entity']) -> bool:
        if 0 <= x < dungeon_map.shape[0] and 0 <= y < dungeon_map.shape[1]:
            # FIX: Check if it's a floor (False), not a wall (True)
            if not dungeon_map[x, y]:
                if not any(e.blocks for e in entities if e.x == x and e.y == y and e is not self):
                    self.x = x
                    self.y = y
                    return True
        return False

    def move(self, dx: int, dy: int, dungeon_map: np.ndarray, entities: List['Entity'] = None) -> bool:
        """Legacy delta-movement helper used by older tests and callers."""
        target_x = min(max(self.x + dx, 0), dungeon_map.shape[0] - 1)
        target_y = min(max(self.y + dy, 0), dungeon_map.shape[1] - 1)
        return self.move_to(target_x, target_y, dungeon_map, entities or [])

    def distance_to(self, other: 'Entity') -> int:
        return abs(self.x - other.x) + abs(self.y - other.y)

    def add_component(self, component: Any, name: str) -> None:
        self.components[name] = component

    def get_component(self, name: str) -> Optional[Any]:
        return self.components.get(name)

    def remove_component(self, name: str) -> bool:
        return self.components.pop(name, None) is not None

    def move_towards(self, target_x: int, target_y: int, dungeon_map: np.ndarray, entities: List['Entity']):
        dx = target_x - self.x
        dy = target_y - self.y
        distance = max(abs(dx), abs(dy))
        if distance > 0:
            step_x = int(round(dx / distance))
            step_y = int(round(dy / distance))
            self.move_to(self.x + step_x, self.y + step_y, dungeon_map, entities)

    def apply_effect(self, effect: str, duration: int):
        self.effects[effect] = duration

    def tick_effects(self):
        to_remove = []
        for effect, duration in self.effects.items():
            self.effects[effect] = duration - 1
            if self.effects[effect] <= 0:
                to_remove.append(effect)
        for effect in to_remove:
            del self.effects[effect]

    # -- T-2026-0630-001: inventory methods used by DropCommand / UseCommand --

    def get_item_count(self, item) -> int:
        """Return the number of items in inventory matching the given item or item id."""
        if not hasattr(self, 'inventory') or self.inventory is None:
            return 0
        item_id = item.id if hasattr(item, 'id') else str(item)
        return sum(1 for i in self.inventory.items if i.id == item_id)

    def add_item(self, item) -> bool:
        """Add an item to this entity's inventory. Returns True on success."""
        if not hasattr(self, 'inventory') or self.inventory is None:
            return False
        return self.inventory.add_item(item)

    def drop_item(self, item) -> bool:
        """Remove an item from inventory (drop it). Returns True if the item was present."""
        if not hasattr(self, 'inventory') or self.inventory is None:
            return False
        item_id = item.id if hasattr(item, 'id') else str(item)
        if self.get_item_count(item_id) <= 0:
            return False
        return self.inventory.remove_item(item_id)

    def use_item(self, item) -> bool:
        """Use an item: apply all effect types, remove consumables. Returns True on success."""
        if not hasattr(self, 'inventory') or self.inventory is None:
            return False
        item_id = item.id if hasattr(item, 'id') else str(item)
        if self.get_item_count(item_id) <= 0:
            return False

        # Apply effects from item
        effect_str = item.effect if hasattr(item, 'effect') and item.effect else ""
        applied = False
        if effect_str:
            applied = self._apply_effect_from_string(effect_str, item)

        # Remove consumable items from inventory
        if hasattr(item, 'consumable') and item.consumable:
            # Defensive guard: if the effect string was non-empty but no
            # recognized effect was applied (unparseable), do NOT silently
            # consume the item. Keep it so the player loses nothing for zero
            # benefit. Items with no effect string at all are still consumed
            # (e.g. plain food that already applied nutrition via normalization).
            if effect_str and not applied:
                return False
            self.inventory.remove_item(item_id)

        return True

    def _apply_effect_from_string(self, effect_str: str, item: Any = None) -> bool:
        """Apply an effect from a string format like 'heal+20' or 'nutrition+300'.

        Args:
            effect_str: Effect string in format 'type+value'
            item: The item being used (optional, for extracting spell names)

        Returns:
            True if the effect string was a valid 'keyword+value' format
            (whether or not the keyword is a recognized effect type), or
            False if the string could not be parsed at all (e.g. free text
            with no '+' separator). Unrecognized but well-formed effect types
            are tolerated (item is consumed without an effect), matching the
            prior behavior; only genuinely unparseable strings return False so
            the caller's defensive guard can avoid consuming the item.
        """
        # Genuinely unparseable: no '+' separator or non-integer value.
        if "+" not in effect_str:
            return False
        parts = effect_str.split("+")
        effect_type = parts[0]
        try:
            value = int(parts[1])
        except (ValueError, IndexError):
            return False

        if effect_type == "heal":
            self.hp = min(self.hp + value, self.max_hp)
            return True
        elif effect_type == "nutrition":
            self.nutrition = min(self.nutrition + value, self.max_nutrition)
            return True
        elif effect_type == "learn_spell":
            # Add spell to known skills (value indicates spell level or just a flag)
            spell_name = "Unknown Spell"
            if item and hasattr(item, 'name'):
                # Extract spell name from item name if it follows "Spellbook: X" pattern
                if item.name.startswith("Spellbook: "):
                    spell_name = item.name.replace("Spellbook: ", "")
                elif item.name.startswith("Scroll: "):
                    spell_name = item.name.replace("Scroll: ", "")
                else:
                    spell_name = item.name
            if spell_name not in self.known_skills:
                self.known_skills.append(spell_name)
            return True
        elif effect_type == "turn_undead":
            # Apply turn undead effect as a status effect with duration based on value
            self.effects["turn_undead"] = value * 5  # Duration in turns
            return True
        elif effect_type == "magic_missile":
            # Magic missile effect - could be used to cast the spell
            # For now, add as a known skill/spell
            if "Magic Missile" not in self.known_skills:
                self.known_skills.append("Magic Missile")
            return True
        elif effect_type == "spell_power":
            # Increase spell power (could be temporary or permanent)
            # For now, apply as a temporary effect
            self.effects["spell_power"] = value * 10  # Duration in turns
            return True

        # Valid 'keyword+value' format but unrecognized effect type:
        # tolerate it (item is consumed without an effect), as before.
        return True

    def remove_effect(self, effect: str) -> bool:
        """Remove an effect from this entity's active effects dict."""
        if hasattr(self, 'effects') and isinstance(self.effects, dict):
            if effect in self.effects:
                del self.effects[effect]
                return True
        return False
