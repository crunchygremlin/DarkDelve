"""Characterisation checks for the Phase C runtime entity extraction.

The monolith's Entity/Inventory are the canonical gameplay model. These tests
describe their current public behaviour before the classes move to
src/domain/entities/core_entities.py.
"""

from dataclasses import fields

import numpy as np

import darkdelve
from src.domain.entities.core_entities import (
    Entity as ExtractedEntity,
    Inventory as ExtractedInventory,
)


def test_phase_c_entities_are_reexported():
    assert darkdelve.Entity is ExtractedEntity
    assert darkdelve.Inventory is ExtractedInventory


def test_inventory_field_order_and_defaults_are_stable():
    assert [f.name for f in fields(darkdelve.Inventory)] == [
        "items",
        "max_weight",
        "equipment",
        "capacity",
    ]
    inventory = darkdelve.Inventory()
    assert inventory.items == []
    assert inventory.max_weight == 100
    assert inventory.capacity == 26
    assert set(inventory.equipment) == set(darkdelve.EquipmentSlot)
    assert all(value is None for value in inventory.equipment.values())


def test_inventory_weight_capacity_and_removal_are_stable():
    inventory = darkdelve.Inventory(max_weight=10, capacity=2)
    sword = darkdelve.Item("sword", "Sword", darkdelve.ItemType.WEAPON, weight=4)
    potion = darkdelve.Item("potion", "Potion", darkdelve.ItemType.POTION, weight=5)
    heavy = darkdelve.Item("heavy", "Heavy", darkdelve.ItemType.MISC, weight=7)

    assert inventory.add_item(sword) is True
    assert inventory.add_item(potion) is True
    assert inventory.add_item(heavy) is False  # over weight limit
    assert inventory.add_item(sword) is False  # over item capacity

    potion.effects["weight"] = "6"
    assert inventory.get_total_weight() == 10  # string weight is coerced
    assert inventory.remove_item("missing") is False
    assert inventory.remove_item(sword) is True
    assert inventory.find_item("sword") is None
    assert inventory.remove_item(None) is False


def test_inventory_equipment_rules_and_bonuses_are_stable():
    inventory = darkdelve.Inventory()
    sword = darkdelve.Item(
        "sword", "Sword", darkdelve.ItemType.WEAPON,
        damage_bonus=2, to_hit_bonus=1,
    )
    sword2 = darkdelve.Item("sword2", "Sword 2", darkdelve.ItemType.WEAPON)
    chest = darkdelve.Item(
        "chest", "Iron Chestplate", darkdelve.ItemType.ARMOR, defense_bonus=3,
    )
    ring = darkdelve.Item("ring", "Ring of Protection", darkdelve.ItemType.ACCESSORY)
    for item in (sword, sword2, chest, ring):
        assert inventory.add_item(item)

    assert inventory.equip("missing", darkdelve.EquipmentSlot.MAIN_HAND) is False
    assert inventory.equip("sword", darkdelve.EquipmentSlot.CHEST) is False
    assert inventory.equip("sword", darkdelve.EquipmentSlot.MAIN_HAND) is True
    assert inventory.equip("chest", darkdelve.EquipmentSlot.CHEST) is True
    assert inventory.equip("ring", darkdelve.EquipmentSlot.RING) is True
    assert inventory.equip("sword2", darkdelve.EquipmentSlot.MAIN_HAND) is True
    assert sword.equipped is False
    assert inventory.equipment[darkdelve.EquipmentSlot.MAIN_HAND] is sword2

    assert inventory.get_damage_bonus() == 0
    assert inventory.get_to_hit_bonus() == 0
    assert inventory.get_defense_bonus() == 3
    assert inventory.unequip("missing") is False
    assert inventory.unequip("chest") is True
    assert chest.equipped is False
    assert inventory.get_defense_bonus() == 0
    assert inventory.remove_item(sword2) is True
    assert sword2.equipped is False


def test_entity_field_order_is_stable():
    assert [f.name for f in fields(darkdelve.Entity)] == [
        "id",
        "x",
        "y",
        "char",
        "color",
        "name",
        "blocks",
        "hp",
        "max_hp",
        "power",
        "defense",
        "speed",
        "intel_tier",
        "is_commander",
        "home_position",
        "current_command",
        "pending_command",
        "item",
        "inventory",
        "stats",
        "level",
        "xp",
        "xp_to_next",
        "skill_points",
        "known_skills",
        "armor_value_override",
        "skills",
        "combat_dv_modifier",
        "combat_av_modifier",
        "combat_attack_modifier",
        "nutrition",
        "max_nutrition",
        "gold",
        "kill_count",
        "identified_types",
        "flags",
        "effects",
        "components",
    ]


def test_entity_defaults_and_derived_stats_are_stable():
    first = darkdelve.Entity()
    second = darkdelve.Entity()
    assert first.id != second.id
    assert first.stats == {"str": 10, "dex": 10, "con": 10, "int": 10, "wis": 10, "cha": 10}
    assert first.stats is not second.stats
    assert first.known_skills is not second.known_skills
    assert first.effects is not second.effects
    assert first.components is not second.components
    assert first.is_alive is True
    first.hp = 0
    assert first.is_alive is False

    first.stats["dex"] = 14
    first.defense = 5
    first.dodge_bonus = 1
    assert first.defense_value == 10  # 6 base + 2 dex + 1 compressed defense + 1 dodge
    assert first.armor_class == first.defense_value


def test_entity_inventory_bonuses_and_armor_value_are_stable():
    entity = darkdelve.Entity(inventory=darkdelve.Inventory(), armor_value_override=2)
    sword = darkdelve.Item(
        "sword", "Sword", darkdelve.ItemType.WEAPON,
        damage_bonus=3, to_hit_bonus=2,
    )
    chest = darkdelve.Item("chest", "Chest", darkdelve.ItemType.ARMOR, defense_bonus=4)
    entity.add_item(sword)
    entity.add_item(chest)
    entity.inventory.equip("sword", darkdelve.EquipmentSlot.MAIN_HAND)
    entity.inventory.equip("chest", darkdelve.EquipmentSlot.CHEST)
    assert entity.to_hit_bonus == 2
    assert entity.damage_bonus == 3
    assert entity.armor_value == 6  # 4 equipment + 2 override

    bare = darkdelve.Entity()
    assert bare.to_hit_bonus == 0
    assert bare.damage_bonus == 0
    assert bare.armor_value == 0


def test_entity_movement_and_components_are_stable():
    dungeon_map = np.zeros((3, 3), dtype=bool)
    dungeon_map[1, 1] = True
    player = darkdelve.Entity(x=0, y=0, name="Player")
    blocker = darkdelve.Entity(x=1, y=0, name="Blocker")

    assert player.move_to(1, 1, dungeon_map, [player, blocker]) is False
    assert player.move_to(1, 0, dungeon_map, [player, blocker]) is False
    assert player.move_to(2, 2, dungeon_map, [player, blocker]) is True
    assert (player.x, player.y) == (2, 2)
    assert player.move_to(3, 2, dungeon_map, [player, blocker]) is False
    assert player.distance_to(blocker) == 3

    player.move(0, 0, dungeon_map, [player, blocker])
    assert (player.x, player.y) == (2, 2)
    player.move_towards(0, 0, dungeon_map, [player, blocker])
    assert (player.x, player.y) == (2, 2)  # wall at (1, 1) blocks the step

    component = object()
    player.add_component(component, "test")
    assert player.get_component("test") is component
    assert player.remove_component("test") is True
    assert player.remove_component("test") is False


def test_entity_effects_and_item_use_are_stable():
    entity = darkdelve.Entity(hp=5, max_hp=20, inventory=darkdelve.Inventory())
    potion = darkdelve.Item(
        "potion", "Potion", darkdelve.ItemType.POTION,
        special_effect="heal", effect_strength=5,
    )
    entity.add_item(potion)
    assert entity.get_item_count("potion") == 1
    assert entity.use_item(potion) is True
    assert entity.hp == 10
    assert entity.get_item_count("potion") == 0

    food = darkdelve.Item("food", "Food", darkdelve.ItemType.FOOD)
    entity.add_item(food)
    assert entity.use_item(food) is True  # no effect string, still consumed

    broken = darkdelve.Item(
        "broken", "Broken", darkdelve.ItemType.POTION, special_effect="free text",
    )
    entity.add_item(broken)
    assert entity.use_item(broken) is False
    assert entity.get_item_count("broken") == 1

    entity.apply_effect("poison", 2)
    entity.tick_effects()
    assert entity.effects == {"poison": 1}
    entity.tick_effects()
    assert entity.effects == {}
    assert entity.remove_effect("poison") is False


def test_entity_effect_string_parser_is_stable():
    entity = darkdelve.Entity(hp=5, max_hp=20, nutrition=10, max_nutrition=100)
    assert entity._apply_effect_from_string("heal+7") is True
    assert entity.hp == 12
    assert entity._apply_effect_from_string("nutrition+30") is True
    assert entity.nutrition == 40
    assert entity._apply_effect_from_string("learn_spell+1") is True
    assert entity.known_skills == ["Unknown Spell"]
    assert entity._apply_effect_from_string("turn_undead+2") is True
    assert entity.effects["turn_undead"] == 10
    assert entity._apply_effect_from_string("magic_missile+1") is True
    assert "Magic Missile" in entity.known_skills
    assert entity._apply_effect_from_string("spell_power+2") is True
    assert entity.effects["spell_power"] == 20
    assert entity._apply_effect_from_string("unrecognised+2") is True
    assert entity._apply_effect_from_string("no separator") is False
    assert entity._apply_effect_from_string("heal+nope") is False
    assert entity._apply_effect_from_string("heal") is False


def test_entity_without_inventory_is_safe():
    entity = darkdelve.Entity()
    item = darkdelve.Item("x", "X", darkdelve.ItemType.MISC)
    assert entity.get_item_count(item) == 0
    assert entity.add_item(item) is False
    assert entity.drop_item(item) is False
    assert entity.use_item(item) is False
