"""Characterisation checks for the Phase B entity extraction.

These assertions describe the monolith's public dataclass contracts. They are
intentionally written before the classes move so any change in field order or
constructor behaviour is caught by the extraction.
"""

from dataclasses import fields

import darkdelve
from src.domain.entities.core_entities import (
    Item as ExtractedItem,
    LevelTheme as ExtractedLevelTheme,
    MobRoster as ExtractedMobRoster,
    MobTemplate as ExtractedMobTemplate,
)


def test_phase_b_entities_are_reexported():
    assert darkdelve.Item is ExtractedItem
    assert darkdelve.MobTemplate is ExtractedMobTemplate
    assert darkdelve.MobRoster is ExtractedMobRoster
    assert darkdelve.LevelTheme is ExtractedLevelTheme


def test_item_field_order_is_stable():
    assert [f.name for f in fields(darkdelve.Item)] == [
        "id",
        "name",
        "item_type",
        "symbol",
        "weight",
        "value",
        "damage_bonus",
        "defense_bonus",
        "to_hit_bonus",
        "encumbrance",
        "special_effect",
        "effect_strength",
        "description",
        "equipped",
        "equipped_slot",
        "identified",
        "appearance",
        "effects",
        "glyph",
        "color",
        "equipment_slot",
        "dc",
        "kd",
        "sd",
        "ed",
        "required_skill",
    ]


def test_item_post_init_and_properties_are_stable():
    weapon = darkdelve.Item(
        id="sword",
        name="Iron Sword",
        item_type=darkdelve.ItemType.WEAPON,
        special_effect="burn",
        effect_strength=3,
        equipment_slot=darkdelve.EquipmentSlot.MAIN_HAND,
    )
    assert weapon.symbol == "/"
    assert weapon.equipped_slot == darkdelve.EquipmentSlot.MAIN_HAND
    assert weapon.consumable is False
    assert weapon.is_usable is True
    assert weapon.effect == "burn+3"
    assert weapon.is_droppable is True

    glyph_item = darkdelve.Item(
        id="glyph",
        name="Odd Blade",
        item_type=darkdelve.ItemType.WEAPON,
        glyph=")",
    )
    assert glyph_item.symbol == ")"


def test_item_display_name_contract_is_stable():
    potion = darkdelve.Item(
        id="healing",
        name="Healing Potion",
        item_type=darkdelve.ItemType.POTION,
        appearance="murky flask",
        special_effect="heal",
        effect_strength=20,
    )
    assert potion.display_name(set()) == "murky flask"
    assert potion.display_name({"healing"}) == "Healing Potion [heal]"

    identified = darkdelve.Item(
        id="sword",
        name="Iron Sword",
        item_type=darkdelve.ItemType.WEAPON,
        damage_bonus=2,
        identified=True,
    )
    assert identified.display_name(set()) == "Iron Sword [+2 DMG]"


def test_mob_contract_field_order_and_coercion_are_stable():
    assert [f.name for f in fields(darkdelve.MobTemplate)] == [
        "name",
        "symbol",
        "color",
        "tier",
        "hp",
        "power",
        "defense",
        "speed",
        "skills",
        "loot_table",
        "description",
        "ai_type",
        "armor_value",
    ]

    roster = darkdelve.MobRoster()
    roster.add_mobs_from_dict(
        [
            {
                "name": "Test Boss",
                "symbol": "",
                "tier": 4,
                "hp": "17",
                "power": "6",
                "defense": "3",
                "speed": "90",
            },
            {
                "name": "Odd Mob",
                "symbol": "!extra",
                "tier": "not-a-tier",
                "hp": 2,
                "power": 1,
                "defense": 0,
            },
        ]
    )

    boss = roster.mobs["test_boss"]
    assert boss.tier is darkdelve.MobTier.BOSS
    assert boss.symbol == "?"
    assert (boss.hp, boss.power, boss.defense, boss.speed) == (17, 6, 3, 90)
    assert boss.color == (255, 0, 0)

    odd = roster.mobs["odd_mob"]
    assert odd.tier is darkdelve.MobTier.MINION
    assert odd.symbol == "!"
    assert odd.color == (150, 150, 150)


def test_level_theme_field_order_and_defaults_are_stable():
    assert [f.name for f in fields(darkdelve.LevelTheme)] == [
        "name",
        "difficulty",
        "description",
        "room_count",
        "trap_density",
        "treasure_density",
        "ambient_description",
        "tile_set",
        "monster_theme",
        "loot_theme",
        "hazards",
        "boss",
    ]

    first = darkdelve.LevelTheme("First", 1, "", 5, 0.0, 0.0, "")
    second = darkdelve.LevelTheme("Second", 2, "", 5, 0.0, 0.0, "")
    first.hazards.append("spikes")
    first.boss["name"] = "King"
    assert second.hazards == []
    assert second.boss == {}
    assert second.tile_set == "stone"
    assert second.monster_theme == "goblin"
    assert second.loot_theme == "martial"
