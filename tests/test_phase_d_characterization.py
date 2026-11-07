"""Contract tests for the Phase D system extraction.

These tests guard the public re-exports and the runtime behaviour of the
systems moved from ``darkdelve.py`` to ``src/domain/services/``.
"""

from unittest.mock import patch

import numpy as np

import darkdelve
from src.domain.services.combat_resolver import CombatResolver
from src.domain.services.energy_system import EnergySystem
from src.domain.services.fov_system import FOVSystem
from src.domain.services.navigation import find_path, heuristic, tunnel_between


def test_phase_d_systems_are_reexported_by_identity():
    assert darkdelve.CombatResolver is CombatResolver
    assert darkdelve.EnergySystem is EnergySystem
    assert darkdelve.FOVSystem is FOVSystem
    assert darkdelve.find_path is find_path
    assert darkdelve.tunnel_between is tunnel_between
    assert darkdelve.heuristic is heuristic


def test_combat_resolver_keeps_the_monolith_half_power_formula():
    attacker = darkdelve.Entity(
        name="Attacker", x=5, y=5, hp=20, max_hp=20, power=10, defense=1
    )
    defender = darkdelve.Entity(
        name="Defender", x=6, y=5, hp=20, max_hp=20, power=5, defense=2
    )

    with patch(
        "src.domain.services.combat_resolver.random.randint", side_effect=[8, 3]
    ):
        event = CombatResolver.resolve_attack(attacker, defender, weapon_dice="1d6")

    assert event.d10_roll == 8
    assert event.total_roll == 13  # 8 + power(10) // 2
    assert event.result is darkdelve.HitResult.HIT
    assert event.damage == 8  # 3 rolled + power(10) // 2


def test_energy_system_preserves_speed_priority_and_tie_breaking():
    player = darkdelve.Entity(name="Player", speed=100, hp=10, max_hp=10)
    scout = darkdelve.Entity(name="Scout", speed=120, hp=10, max_hp=10)

    energy = EnergySystem()
    energy.add_entity(player, initial_energy=100)
    energy.add_entity(scout, initial_energy=0)
    energy.tick_energy()

    assert energy.next_actor() is scout
    assert energy.next_actor(skip_entity=scout) is player
    assert energy.get_player_turn_fraction(player) == 1.0


def test_fov_system_keeps_explored_tiles_between_computations():
    dungeon_map = np.zeros((12, 8), dtype=bool)
    fov_system = FOVSystem(radius=3)

    first = fov_system.compute(dungeon_map, 2, 2)
    assert first[2, 2]
    assert fov_system.explored[2, 2]

    second = fov_system.compute(dungeon_map, 10, 6)
    assert second[10, 6]
    assert not second[2, 2]
    assert fov_system.explored[2, 2]
    assert fov_system.explored[10, 6]


def test_tunnel_between_preserves_both_carving_orders():
    # Each branch repeats the corner yielded by both loops; this is the
    # original carving behaviour and is safe because writes are idempotent.
    with patch("src.domain.services.navigation.random.random", return_value=0.1):
        assert list(tunnel_between((1, 1), (3, 3))) == [
            (1, 1),
            (2, 1),
            (3, 1),
            (3, 1),
            (3, 2),
            (3, 3),
        ]

    with patch("src.domain.services.navigation.random.random", return_value=0.9):
        assert list(tunnel_between((1, 1), (3, 3))) == [
            (1, 1),
            (1, 2),
            (1, 3),
            (1, 3),
            (2, 3),
            (3, 3),
        ]


def test_find_path_avoids_blocking_entities_and_walls():
    dungeon_map = np.zeros((8, 8), dtype=bool)
    blocker = darkdelve.Entity(
        name="Blocker", x=2, y=1, hp=1, max_hp=1, blocks=True
    )

    path = find_path((1, 1), (3, 1), dungeon_map, [blocker])

    assert path[0] == (1, 1)
    assert path[-1] == (3, 1)
    assert (2, 1) not in path
    assert all(not dungeon_map[x, y] for x, y in path)


def test_find_path_returns_start_when_goal_is_unreachable():
    dungeon_map = np.ones((5, 5), dtype=bool)
    dungeon_map[1, 1] = False
    dungeon_map[3, 3] = False

    assert find_path((1, 1), (3, 3), dungeon_map, []) == [(1, 1)]
