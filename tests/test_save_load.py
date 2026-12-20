"""The save file keeps the run's bookkeeping, and loading restores it."""

import json

import numpy as np
import pytest

from darkdelve import Game
from src.application.game_session.game_state import GameState
from src.domain.entities.core_entities import Entity, Inventory, Item, LevelTheme
from src.domain.services.energy_system import EnergySystem
from src.domain.value_objects.core_types import EquipmentSlot, ItemType
from src.domain.value_objects.floor_record import FloorRecord
from src.domain.value_objects.fuzion_stats import (
    DerivedCharacteristics, PrimaryCharacteristics, SkillSet,
)
from src.infrastructure.persistence.game_save import SaveSystem


def _make_game(tmp_path):
    game = Game()
    game.save_system = SaveSystem(tmp_path)
    game.state = GameState(run_id="run1", seed=7, turn=42, depth=3,
                           stones_taken=2)
    game.state.kills = 4
    game.turn = 42

    player = Entity(
        x=2, y=2, char="@", name="Delver", hp=9, max_hp=20,
        power=6, defense=3, speed=100, level=2, xp=10, xp_to_next=200,
        nutrition=500, max_nutrition=2000, gold=11, kill_count=4,
        stats={"str": 12, "dex": 10, "con": 10,
               "int": 10, "wis": 10, "cha": 10},
        inventory=Inventory(max_weight=100),
    )
    player.characteristics = PrimaryCharacteristics(str=12)
    player.derived = DerivedCharacteristics.from_primary(player.characteristics)
    player.skill_set = SkillSet.everyman()
    sword = Item(id="sword", name="Sword", item_type=ItemType.WEAPON,
                 damage_bonus=3, dc=4)
    player.inventory.add_item(sword)
    player.inventory.equip("sword", EquipmentSlot.MAIN_HAND)
    game.player = player

    game.dungeon_map = np.zeros((8, 8), dtype=bool)
    mob = Entity(id="mob1", x=5, y=5, char="g", name="Goblin",
                 hp=4, max_hp=7, power=3, defense=1, speed=80)
    floor_item = Entity(x=6, y=6, char="/", name="Sword", blocks=False,
                        hp=1, max_hp=1, power=0, defense=0, speed=0)
    floor_item.item = Item(id="floor-sword", name="Sword",
                           item_type=ItemType.WEAPON, damage_bonus=1)
    game.entities = [player, mob, floor_item]

    game.energy_system = EnergySystem()
    game.energy_system.add_entity(player, initial_energy=100)
    game.energy_system.add_entity(mob, initial_energy=20)

    game.current_theme = LevelTheme(
        name="Goblin Warrens", difficulty=3, description="d",
        room_count=4, trap_density=0.1, treasure_density=0.2,
        ambient_description="a", monster_theme="goblin",
        loot_theme="martial",
    )
    game.explored = np.zeros((8, 8), dtype=bool)
    game.explored[1, 1] = True
    game.fov = np.zeros((8, 8), dtype=bool)

    game.dm_context = game._new_dm_context()
    game.dm_context["levels"] = [FloorRecord(
        depth=2, theme_name="Cistern", monster_theme="goblin",
        monsters_killed=3, total_monsters=5, turns_taken=30,
        damage_taken=8, max_hp=20, close_calls=1, stones_taken=2,
    ).to_dict()]
    game.dm_context["current_level_kills"] = 2
    game.dm_context["current_level_damage_taken"] = 5
    game.dm_context["current_level_start_turn"] = 30
    game.dm_context["current_level_max_hp"] = 20
    game.dm_context["total_level_monsters"] = 1
    return game


def _save(game):
    game.save_system.save(
        game.state, game.player, game.dungeon_map, game.entities,
        game.energy_system, dm_context=game.dm_context,
        explored=game.explored, theme=game.current_theme,
    )


def _load(tmp_path, run_id="run1"):
    game = Game()
    game.save_system = SaveSystem(tmp_path)
    assert game.load_game(run_id)
    return game


def test_save_payload_keeps_run_bookkeeping(tmp_path):
    _save(_make_game(tmp_path))

    data = json.loads((tmp_path / "save_run1.json").read_text())

    assert data["state"]["stones_taken"] == 2
    assert data["dm_context"]["levels"][0]["depth"] == 2
    assert data["theme"]["name"] == "Goblin Warrens"
    assert data["player"]["max_nutrition"] == 2000
    assert data["player"]["inventory"]["equipment"]["main_hand"]["dc"] == 4
    assert data["entities"][1]["item"]["id"] == "floor-sword"
    assert data["energy_system"][1]["id"] == "mob1"
    assert data["explored"][1][1] is True


def test_loading_restores_the_run_and_the_scorecard(tmp_path):
    _save(_make_game(tmp_path))

    game = _load(tmp_path)

    assert game.state.depth == 3
    assert game.turn == 42
    assert game.state.stones_taken == 2
    assert game.dm_context["levels"][0]["monsters_killed"] == 3
    assert game.dm_context["current_level_kills"] == 2
    assert game.dm_context["current_level_damage_taken"] == 5
    assert game.dm_context["total_level_monsters"] == 1
    assert game.current_theme.name == "Goblin Warrens"
    assert game.explored[1, 1]

    equipped = game.player.inventory.equipment[EquipmentSlot.MAIN_HAND]
    assert equipped is game.player.inventory.find_item("sword")
    assert equipped.damage_bonus == 3
    assert game.player.max_nutrition == 2000

    mob = next(entity for entity in game.entities if entity.id == "mob1")
    assert (mob.hp, mob.name) == (4, "Goblin")
    floor_item = next(
        entity for entity in game.entities if getattr(entity, "item", None))
    assert floor_item.item.id == "floor-sword"

    energy = {
        entry["entity"].id: entry["energy"]
        for entry in game.energy_system.entities
    }
    assert energy["mob1"] == 20


def test_older_saves_without_the_scorecard_still_load(tmp_path):
    _save(_make_game(tmp_path))
    save_file = tmp_path / "save_run1.json"
    raw = json.loads(save_file.read_text())
    raw.pop("dm_context")
    raw.pop("explored")
    raw.pop("theme")
    raw["state"].pop("stones_taken")
    (tmp_path / "save_old.json").write_text(json.dumps(raw))

    game = _load(tmp_path, "old")

    assert game.state.stones_taken == 0
    assert game.dm_context["levels"] == []
    assert game.dm_context["total_level_monsters"] == 1
    assert game.current_theme is None


def test_latest_run_id_points_at_a_written_save(tmp_path):
    game = _make_game(tmp_path)
    _save(game)

    assert game.save_system.latest_run_id() == "run1"
