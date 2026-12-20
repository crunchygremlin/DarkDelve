"""Playtest: the per-floor scorecard across real level transitions.

Exercises Game._record_level_performance, the combat counters, and the descent
hook. It used to assert a 0.8-1.3 difficulty multiplier; that multiplier was
removed because it made the DM a third player with a dial. The record now feeds
the next floor's intent as context only.
"""

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from darkdelve import Game


def make_game():
    """A bare Game with just the scorecard and floor-transition surfaces."""
    game = object.__new__(Game)
    game.state = SimpleNamespace(
        depth=1, branch="main", stones_taken=0, kills=0)
    game.turn = 0
    game.player = SimpleNamespace(hp=30, max_hp=30, xp=0)
    game.message_log = []
    game.current_theme = SimpleNamespace(
        name="Goblin Warrens", monster_theme="goblin")
    game.entities = [game.player]
    game.dungeon_map = object()
    game.dm_context = game._new_dm_context()
    game._generate_floor1 = lambda: None
    game._generate_standard_level = lambda depth, branch: None
    return game


def test_full_level_transition():
    """Combat counters survive a descent and become one scorecard line."""
    game = make_game()
    game.dm_context["current_level_start_turn"] = 0
    game.dm_context["total_level_monsters"] = 8
    game.turn = 45
    game.dm_context["current_level_kills"] = 6
    game.dm_context["current_level_damage_taken"] = 15
    game.dm_context["current_level_close_calls"] = 1
    game.player.hp = 15
    game.state.stones_taken = 2

    Game.generate_level(game, 2, "main")

    assert len(game.dm_context["levels"]) == 1
    record = game.dm_context["levels"][0]
    assert record["depth"] == 1
    assert record["monsters_killed"] == 6
    assert record["total_monsters"] == 8
    assert record["damage_taken"] == 15
    assert record["close_calls"] == 1
    assert record["turns_taken"] == 45
    assert record["stones_taken"] == 2
    assert record["theme_name"] == "Goblin Warrens"
    assert record["monster_theme"] == "goblin"

    line = game._last_floor_context()
    assert "Depth 1" in line
    assert "6/8 creatures" in line
    assert "2 stones" in line
    print(f"  [OK] Floor recorded and rendered as context: {line}")
    return True


def test_close_call_is_once_per_floor():
    """Damage is cumulative; a close call is a boolean per floor."""
    game = make_game()
    game.player.hp = 10
    game._note_player_damage(12)
    assert game.dm_context["current_level_damage_taken"] == 12
    assert game.dm_context["current_level_close_calls"] == 0

    game.player.hp = 5
    game._note_player_damage(1)
    assert game.dm_context["current_level_damage_taken"] == 13
    assert game.dm_context["current_level_close_calls"] == 1
    print("  [OK] Damage accumulates; close call is once per floor")
    return True


def test_kill_counter():
    """A player kill increments the floor's kill count."""
    game = make_game()
    victim = SimpleNamespace(name="goblin", blocks=True, max_hp=5, power=1,
                             x=1, y=1)
    game.on_kill(game.player, victim)
    assert game.dm_context["current_level_kills"] == 1
    print("  [OK] Kill counter increments on player kills")
    return True


def test_history_is_bounded():
    """Only the last 10 floors are kept."""
    game = make_game()
    for depth in range(1, 13):
        game.state.depth = depth
        game._record_level_performance()
    assert len(game.dm_context["levels"]) == 10
    assert game.dm_context["levels"][-1]["depth"] == 12
    print("  [OK] History bounded to the last 10 floors")
    return True


def test_first_floor_does_not_record():
    """Entering floor 1 is not a descent from anything."""
    game = make_game()
    game.state.depth = 0
    Game.generate_level(game, 1, "main")
    assert game.dm_context["levels"] == []
    print("  [OK] First floor does not create a previous-floor record")
    return True


def test_no_multiplier_remains():
    """The old 0.8-1.3 adjustment must not come back by accident."""
    assert not hasattr(Game, "_compute_difficulty_adjustment")
    assert not hasattr(Game, "_build_dm_evolution_context")
    print("  [OK] The difficulty multiplier and evolution context are gone")
    return True


if __name__ == "__main__":
    tests = [
        ("Full level transition", test_full_level_transition),
        ("Close call once per floor", test_close_call_is_once_per_floor),
        ("Kill counter", test_kill_counter),
        ("History bounded to 10", test_history_is_bounded),
        ("First floor does not record", test_first_floor_does_not_record),
        ("No multiplier", test_no_multiplier_remains),
    ]

    passed = 0
    failed = 0
    for name, fn in tests:
        try:
            print(f"\n> {name}")
            fn()
            passed += 1
            print("  PASS")
        except Exception as exc:
            failed += 1
            print(f"  FAIL: {exc}")

    print(f"\n{'=' * 60}")
    print(f"Results: {passed} passed, {failed} failed out of {len(tests)}")
    if failed:
        sys.exit(1)
