"""Seeded snapshots used to guard the Phase A value-object extraction.

These snapshots describe behaviour at commit ``abfb048``: one generated level
and one combat exchange. They must not change when the value objects move.
"""

import copy
import hashlib
import random

import darkdelve
from src.domain.value_objects.core_types import (
    CombatEvent,
    CombatLog,
    EquipmentSlot,
    HitResult,
    ItemType,
    MobTier,
    SkillType,
)


def test_seeded_dungeon_generation_snapshot():
    config = copy.deepcopy(darkdelve.CONFIG)
    config["dungeon"]["width"] = 40
    config["dungeon"]["height"] = 30

    state = random.getstate()
    try:
        random.seed(20260605)
        generator = darkdelve.DungeonGenerator(config)
        dungeon_map, entities, player_start, stair_down, stair_up, rooms = (
            generator.generate_level(1, "main")
        )
    finally:
        random.setstate(state)

    assert dungeon_map.shape == (40, 30)
    assert hashlib.sha256(dungeon_map.tobytes()).hexdigest() == (
        "b5caace6b3c2bc8ab3608c46d8eb37ea4af60ac6081c996b8deaa5bbb847c9d7"
    )
    assert entities == []
    assert player_start == (15, 7)
    assert stair_down == (30, 7)
    assert stair_up == (15, 7)
    assert rooms == [
        (8, 3, 22, 11, 15, 7),
        (24, 1, 36, 14, 30, 7),
    ]


def test_seeded_combat_exchange_snapshot():
    attacker = darkdelve.Entity(
        name="Attacker", x=5, y=5, hp=20, max_hp=20, power=10, defense=1
    )
    defender = darkdelve.Entity(
        name="Defender", x=6, y=5, hp=20, max_hp=20, power=5, defense=2
    )

    state = random.getstate()
    try:
        random.seed(1234)
        event = darkdelve.CombatResolver.resolve_attack(
            attacker, defender, weapon_dice="1d6"
        )
    finally:
        random.setstate(state)

    assert event.d10_roll == 8
    assert event.total_roll == 13
    assert event.target_dv == 6
    assert event.result == darkdelve.HitResult.HIT
    assert event.damage == 6
    assert event.out_of_range is False


def test_phase_a_value_objects_are_reexported():
    assert darkdelve.HitResult is HitResult
    assert darkdelve.ItemType is ItemType
    assert darkdelve.EquipmentSlot is EquipmentSlot
    assert darkdelve.MobTier is MobTier
    assert darkdelve.SkillType is SkillType
    assert darkdelve.CombatEvent is CombatEvent
    assert darkdelve.CombatLog is CombatLog
