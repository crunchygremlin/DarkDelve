from __future__ import annotations
from typing import Dict, Tuple
from src.domain.value_objects.combat_config import COMBAT_CONFIG
from src.domain.value_objects.guardian_ledger import (
    defense_shift_for_pressure, power_shift_for_pressure,
)

# Canonical caps — MUST stay equal to CB-001's combat_config values (single source of truth).
POWER_CAP: int = COMBAT_CONFIG.POWER_CAP        # 40
DEFENSE_CAP: int = COMBAT_CONFIG.DEFENSE_CAP    # 30

# Player baseline: Adventurer starts at power ~10 (see CB-001 test_player).
# Expected character power at depth d, capped at POWER_CAP.
PLAYER_BASE_POWER: int = 10
PLAYER_POWER_PER_DEPTH: int = 3


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def depth_power_band(depth: int, max_depth: int = 26, pressure: float = 1.0) -> Tuple[int, int]:
    # Expected character power at this depth, capped at POWER_CAP.
    char_power = min(POWER_CAP, PLAYER_BASE_POWER + (depth - 1) * PLAYER_POWER_PER_DEPTH)
    # Pressure shifts the band centre additively (before the clamp), so a quieter
    # dungeon is legible at depths where char_power is still below POWER_CAP.
    centre = char_power + power_shift_for_pressure(pressure)
    band_min = max(1, int(centre - 4))
    band_max = min(POWER_CAP, int(centre + 4))
    return (band_min, band_max)


def depth_defense_band(depth: int, max_depth: int = 26, pressure: float = 1.0) -> Tuple[int, int]:
    char_def = min(DEFENSE_CAP, 1 + (depth - 1) * 2)
    centre = char_def + defense_shift_for_pressure(pressure)
    def_min = max(0, int(centre - 3))
    def_max = min(DEFENSE_CAP, int(centre + 3))
    return (def_min, def_max)


# Tier mix per depth. Always sums to 8 (matches the roster size the LLM is asked for).
def tier_counts_for_depth(depth: int) -> Dict[str, int]:
    if depth <= 1:
        return {"minion": 4, "soldier": 3, "elite": 1, "boss": 0}
    if depth == 2:   # goblin home: a warlord boss presides
        return {"minion": 3, "soldier": 3, "elite": 1, "boss": 1}
    if depth <= 4:
        return {"minion": 2, "soldier": 3, "elite": 2, "boss": 1}
    if depth <= 5:
        return {"minion": 2, "soldier": 3, "elite": 2, "boss": 1}
    if depth <= 10:
        return {"minion": 2, "soldier": 2, "elite": 3, "boss": 1}
    if depth <= 20:
        return {"minion": 1, "soldier": 2, "elite": 3, "boss": 2}
    return {"minion": 1, "soldier": 1, "elite": 4, "boss": 2}


# (b) Depth -> monster-type THEME MAP.
# Depth 1 is special (floor1_spawner handles spiders+goblins; roster not used).
DEPTH_THEME_TABLE: Dict[int, str] = {
    1: "spider_goblin",
    2: "goblin", 3: "goblin",
    4: "beast", 5: "beast",
    6: "undead", 7: "undead",
    8: "elemental", 9: "elemental", 10: "elemental",
}

VALID_MONSTER_THEMES = {"spider_goblin", "goblin", "undead", "demon", "beast", "elemental", "abyssal"}


def monster_theme_for_depth(depth: int, max_depth: int = 26) -> str:
    if depth in DEPTH_THEME_TABLE:
        return DEPTH_THEME_TABLE[depth]
    # Deeper than the table: food is gone, so undead/elemental/abyssal dominate.
    if depth <= 15:
        return "undead"
    if depth <= 20:
        return "elemental"
    return "abyssal"


# (d) Deeper-level elemental/undead bias (0.0 at surface -> 1.0 at bottom).
# Realized concretely by monster_theme_for_depth above; exposed for tests/telemetry.
def elemental_undead_bias(depth: int, max_depth: int = 26) -> float:
    if depth <= 4:
        return 0.0
    if max_depth <= 4:
        return 1.0
    return clamp((depth - 4) / (max_depth - 4), 0.0, 1.0)
