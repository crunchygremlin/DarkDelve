"""Siphon nodes are placed on selected floors and claimed, never carried."""

from types import SimpleNamespace

import numpy as np

from darkdelve import Game
from src.application.game_session.game_state import GameState
from src.domain.entities.core_entities import Entity, Inventory, Item
from src.domain.services.energy_system import EnergySystem
from src.domain.value_objects.core_types import ItemType
from src.domain.value_objects.guardian_ledger import (
    STONE_DEPTHS, should_place_stone,
)
from src.infrastructure.persistence.game_save import SaveSystem


def _bare_game(depth: int = 3):
    game = Game()
    game.state = GameState(run_id="stone", seed=1, depth=depth)
    game.player = Entity(x=2, y=2, char="@", name="Delver",
                         inventory=Inventory(max_weight=100))
    game.entities = [game.player]
    game.energy_system = EnergySystem()
    game.energy_system.add_entity(game.player, initial_energy=100)
    return game


def _add_stone(game, depth: int = 3):
    entity = Entity(x=game.player.x, y=game.player.y, char="*",
                    name="ward-stone", blocks=False, hp=1, max_hp=1,
                    power=0, defense=0, speed=0)
    entity.item = Item(id=f"siphon_{depth}", name="ward-stone",
                       item_type=ItemType.MISC)
    entity.is_stone = True
    entity.stone_depth = depth
    game.entities.append(entity)
    game.energy_system.add_entity(entity)
    return entity


def test_the_run_has_eight_stones_and_not_on_every_floor():
    assert STONE_DEPTHS == (3, 6, 9, 12, 15, 18, 21, 24)
    assert len(STONE_DEPTHS) == 8
    assert not should_place_stone(1)
    assert not should_place_stone(2)
    assert should_place_stone(3)
    assert should_place_stone(24)
    assert not should_place_stone(25)
    assert not should_place_stone(26)


def test_a_guarded_stone_is_placed_on_a_selected_floor_only():
    game = _bare_game()
    game.dungeon_map = np.zeros((12, 12), dtype=bool)
    game.stair_up_pos = (1, 1)
    game.stair_down_pos = (10, 10)
    rooms = [(0, 0, 3, 3, 1, 1), (4, 4, 7, 7, 5, 5), (8, 8, 11, 11, 10, 10)]
    roster = SimpleNamespace(mobs={})

    game._place_stone_den(rooms, roster, 3)
    stones = [e for e in game.entities if getattr(e, "is_stone", False)]

    assert len(stones) == 1
    assert stones[0].stone_depth == 3
    assert stones[0].item is not None
    assert not game.dungeon_map[stones[0].x, stones[0].y]

    # A claimed depth does not grow a second node when the floor regenerates.
    game.state.flags.add("siphoned_depth_3")
    game.entities = [e for e in game.entities if not getattr(e, "is_stone", False)]
    game._place_stone_den(rooms, roster, 3)
    assert not any(getattr(e, "is_stone", False) for e in game.entities)

    # A non-scheduled floor never grows one.
    game._place_stone_den(rooms, roster, 4)
    assert not any(getattr(e, "is_stone", False) for e in game.entities)


def test_claiming_a_stone_moves_it_from_the_floor_to_the_ledger():
    game = _bare_game()
    stone = _add_stone(game)

    assert game.pickup_item() is True

    assert game.state.stones_taken == 1
    assert "siphoned_depth_3" in game.state.flags
    assert stone not in game.entities
    assert all(e["entity"] is not stone for e in game.energy_system.entities)
    assert game.player.inventory.items == []


def test_leaving_a_node_unclaimed_seals_the_den():
    game = _bare_game()
    _add_stone(game)

    game._close_stone_den(3)

    assert "siphon_forfeit_depth_3" in game.state.flags
    assert game.state.stones_taken == 0
    assert game._stone_closed(3)


def test_a_forfeited_depth_does_not_grow_a_second_node():
    game = _bare_game()
    game.dungeon_map = np.zeros((12, 12), dtype=bool)
    game.stair_up_pos = (1, 1)
    game.stair_down_pos = (10, 10)
    rooms = [(0, 0, 3, 3, 1, 1), (4, 4, 7, 7, 5, 5), (8, 8, 11, 11, 10, 10)]
    game.state.flags.add("siphon_forfeit_depth_3")

    game._place_stone_den(rooms, SimpleNamespace(mobs={}), 3)

    assert not any(getattr(e, "is_stone", False) for e in game.entities)


def test_a_claimed_node_is_not_forfeited_on_the_way_out():
    game = _bare_game()
    _add_stone(game)
    assert game.pickup_item() is True

    game._close_stone_den(3)

    assert "siphon_forfeit_depth_3" not in game.state.flags


def test_walking_out_of_the_floor_seals_the_node():
    game = _bare_game()
    _add_stone(game)
    game.dungeon_map = np.zeros((8, 8), dtype=bool)
    game._generate_standard_level = lambda depth, branch: None
    game._record_level_performance = lambda: None
    game._begin_floor_tracking = lambda: None

    game.generate_level(4, "main")

    assert "siphon_forfeit_depth_3" in game.state.flags


def test_regenerating_the_same_floor_leaves_the_node_open():
    game = _bare_game()
    _add_stone(game)
    game.dungeon_map = np.zeros((8, 8), dtype=bool)
    game._generate_standard_level = lambda depth, branch: None
    game._record_level_performance = lambda: None
    game._begin_floor_tracking = lambda: None

    game.generate_level(3, "main")

    assert "siphon_forfeit_depth_3" not in game.state.flags


def test_a_stone_cannot_be_claimed_twice():
    game = _bare_game()
    game.state.flags.add("siphoned_depth_3")
    _add_stone(game)

    game.pickup_item()

    assert game.state.stones_taken == 0


def test_stone_node_survives_save_and_load(tmp_path):
    game = _bare_game()
    _add_stone(game)
    game.dungeon_map = np.zeros((8, 8), dtype=bool)
    game.save_system = SaveSystem(tmp_path)

    game.save_system.save(
        game.state, game.player, game.dungeon_map, game.entities,
        game.energy_system,
    )
    loaded = Game()
    loaded.save_system = SaveSystem(tmp_path)
    assert loaded.load_game("stone")

    stones = [e for e in loaded.entities if getattr(e, "is_stone", False)]
    assert len(stones) == 1
    assert stones[0].stone_depth == 3
    assert stones[0].item.id == "siphon_3"
