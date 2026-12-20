"""Tests for the per-floor scorecard and the descent hook that writes it."""

from types import SimpleNamespace

from darkdelve import Game
from src.domain.value_objects.floor_record import FloorRecord


class TestFloorRecord:
    def test_prompt_line_carries_the_contest(self):
        record = FloorRecord(
            depth=3, theme_name="Goblin Warrens", monster_theme="goblin",
            monsters_killed=2, total_monsters=9, turns_taken=40,
            damage_taken=12, max_hp=30, close_calls=1, stones_taken=2,
        )
        line = record.to_prompt_line()
        assert "Depth 3" in line
        assert "40 turns" in line
        assert "12 damage" in line
        assert "40% max HP" in line
        assert "1 close call" in line
        assert "2/9 creatures" in line
        assert "2 stones" in line

    def test_fractions_are_bounded(self):
        record = FloorRecord(depth=1, damage_taken=99, max_hp=10,
                             monsters_killed=99, total_monsters=10)
        assert record.hp_fraction_lost == 1.0
        assert record.kill_fraction == 1.0

    def test_from_dict_ignores_unknown_keys(self):
        record = FloorRecord.from_dict({
            "depth": 4, "damage_taken": 7, "old_multiplier": 1.3,
        })
        assert record.depth == 4
        assert record.damage_taken == 7


class TestDescentRecording:
    def _bare_game(self):
        game = object.__new__(Game)
        game.state = SimpleNamespace(depth=1, branch="main", stones_taken=2)
        game.turn = 50
        game.player = SimpleNamespace(hp=20, max_hp=30)
        game.current_theme = SimpleNamespace(
            name="Entrance", monster_theme="goblin")
        game.entities = [
            game.player,
            SimpleNamespace(max_hp=10, speed=100, item=None, is_clue=False),
        ]
        game.dungeon_map = object()
        game.dm_context = game._new_dm_context()
        game._generate_floor1 = lambda: None
        game._generate_standard_level = lambda depth, branch: None
        return game

    def test_descending_records_the_floor_just_finished(self):
        game = self._bare_game()
        game.dm_context["current_level_kills"] = 3
        game.dm_context["current_level_damage_taken"] = 12
        game.dm_context["current_level_close_calls"] = 1
        game.dm_context["total_level_monsters"] = 9
        game.dm_context["current_level_start_turn"] = 10

        Game.generate_level(game, 2, "main")

        assert len(game.dm_context["levels"]) == 1
        record = game.dm_context["levels"][0]
        assert record["depth"] == 1
        assert record["monsters_killed"] == 3
        assert record["turns_taken"] == 40
        assert record["stones_taken"] == 2

    def test_the_first_floor_does_not_record(self):
        game = self._bare_game()
        game.state.depth = 0
        Game.generate_level(game, 1, "main")
        assert game.dm_context["levels"] == []
