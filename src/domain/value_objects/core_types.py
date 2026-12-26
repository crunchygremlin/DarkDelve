"""Value objects used by the monolithic game core.

These definitions are intentionally separate from
``src/domain/value_objects/combat_event.py``, which is a different event model
used by the modular services. Phase C must reconcile the two models rather
than treating them as interchangeable.

MobTier values are mirrored as monster-concept tier nodes in the graph
(mosan: p_my3klxq8_37e158).
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import List


class HitResult(Enum):
    MISS = 0
    HIT = 1
    CRITICAL = 2
    CRITICAL_FAIL = 3


class ItemType(Enum):
    WEAPON = "weapon"
    ARMOR = "armor"
    POTION = "potion"
    SCROLL = "scroll"
    CONSUMABLE = "potion"
    FOOD = "food"
    WAND = "wand"
    ACCESSORY = "accessory"
    MISC = "misc"


class EquipmentSlot(Enum):
    HEAD = "head"
    CHEST = "chest"
    BODY = "chest"
    HANDS = "hands"
    LEGS = "legs"
    FEET = "feet"
    MAIN_HAND = "main_hand"
    OFF_HAND = "off_hand"
    RING = "ring"
    NECK = "neck"


class MobTier(Enum):
    MINION = "minion"
    SOLDIER = "soldier"
    ELITE = "elite"
    BOSS = "boss"


class SkillType(Enum):
    PASSIVE = "passive"
    ACTIVE = "active"


@dataclass
class CombatEvent:
    # Combat log shows raw d10 and natural 1/10 (mosan: p_mxw9rk09_88eda6).
    turn: int = 0
    attacker_name: str = ""
    defender_name: str = ""
    to_hit_bonus: int = 0
    target_ac: int = 0
    d20_roll: int = 0
    d10_roll: int = 0
    target_dv: int = 0
    total_roll: int = 0
    result: HitResult = HitResult.MISS
    damage: int = 0
    flavor_text: str = ""
    out_of_range: bool = False

    def __str__(self, perspective: str = "neutral") -> str:
        """
        Generate a human-readable combat message.

        Args:
            perspective: One of "attacker_is_player", "defender_is_player", "neutral"
                - "attacker_is_player": Player is the attacker (first-person language)
                - "defender_is_player": Player is the defender (second-person language)
                - "neutral": Neither is player (third-person language)
        """
        if getattr(self, "out_of_range", False):
            if perspective == "attacker_is_player":
                return f"Player is out of range to attack {self.defender_name}!"
            elif perspective == "defender_is_player":
                return f"{self.attacker_name} is out of range to attack you!"
            else:
                return f"{self.attacker_name} is out of range to attack {self.defender_name}!"

        roll_text = f"[d10: {self.d10_roll} total: {self.total_roll} vs AC {self.target_ac}]"

        if self.result == HitResult.CRITICAL:
            if perspective == "attacker_is_player":
                return f"Player strikes {self.defender_name} critically! {roll_text} CRITICAL HIT (natural 10)! Damage: {self.damage}"
            elif perspective == "defender_is_player":
                return f"{self.attacker_name} lands a critical hit on you! {roll_text} CRITICAL HIT (natural 10)! Damage: {self.damage}"
            else:
                return f"{self.attacker_name} strikes {self.defender_name} critically! {roll_text} CRITICAL HIT (natural 10)! Damage: {self.damage}"

        elif self.result == HitResult.HIT:
            if perspective == "attacker_is_player":
                return f"Player attacks {self.defender_name}! {roll_text} HIT! Damage: {self.damage}"
            elif perspective == "defender_is_player":
                return f"{self.attacker_name} attacks player! {roll_text} HIT! Damage: {self.damage}"
            else:
                return f"{self.attacker_name} attacks {self.defender_name}! {roll_text} HIT! Damage: {self.damage}"

        elif self.result == HitResult.MISS:
            if perspective == "attacker_is_player":
                return f"Player attacks {self.defender_name}... {roll_text} MISS!"
            elif perspective == "defender_is_player":
                return f"{self.attacker_name} attacks player... {roll_text} MISS!"
            else:
                return f"{self.attacker_name} attacks {self.defender_name}... {roll_text} MISS!"

        elif self.result == HitResult.CRITICAL_FAIL:
            if perspective == "attacker_is_player":
                return f"Player attempts to strike {self.defender_name}... {roll_text} CRITICAL MISS (natural 1)!"
            elif perspective == "defender_is_player":
                return f"{self.attacker_name} attempts to strike player... {roll_text} CRITICAL MISS (natural 1)!"
            else:
                return f"{self.attacker_name} attempts to strike {self.defender_name}... {roll_text} CRITICAL MISS (natural 1)!"

        # Fallback
        return f"Combat: {self.attacker_name} vs {self.defender_name}"


@dataclass
class CombatLog:
    events: List[CombatEvent] = field(default_factory=list)
    max_history: int = 20
    turn_counter: int = 0

    def add_event(self, event: CombatEvent):
        if event.turn == 0:
            event.turn = self.turn_counter
        self.events.append(event)
        if len(self.events) > self.max_history:
            self.events.pop(0)

    def get_recent(self, count: int = 5) -> List[CombatEvent]:
        return self.events[-count:]

    def new_turn(self):
        self.turn_counter += 1
