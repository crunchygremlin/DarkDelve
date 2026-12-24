"""Melee range must agree between the monster AI and CombatResolver.

Regression: the AI treated a diagonal neighbour as adjacent (Chebyshev <= 1)
while CombatResolver needs an orthogonal neighbour (Manhattan <= 1). A monster
that stopped on a diagonal tile kept trying to attack and never landed a hit.
(mosan: p_my1... see the proposal for this file)
"""
from types import SimpleNamespace

import numpy as np
import pytest

from src.application.game_session.game import Game
from src.domain.entities.core_entities import Entity
from src.domain.services.combat_resolver import CombatResolver


class _FakeGame:
    """Minimal host for the melee helpers under test."""

    _adjacent = Game._adjacent
    _step_into_melee = Game._step_into_melee
    _fallback_monster_ai = Game._fallback_monster_ai

    def __init__(self, width=20, height=20):
        self.dungeon_map = np.zeros((width, height), dtype=bool)
        self.entities = []
        self.attacks = []

    def attack(self, attacker, defender):
        self.attacks.append((attacker.x, attacker.y, defender.x, defender.y))


def _player(x=5, y=5):
    p = Entity(x=x, y=y, name="Adventurer", hp=20, power=10)
    return p


def _monster(x, y):
    return Entity(x=x, y=y, name="Goblin", hp=5, power=4)


def test_orthogonal_neighbour_is_adjacent():
    game = _FakeGame()
    assert game._adjacent(_monster(5, 6), _monster(5, 5)) is True


def test_diagonal_neighbour_is_not_adjacent():
    game = _FakeGame()
    assert game._adjacent(_monster(6, 6), _monster(5, 5)) is False


def test_adjacency_matches_combat_resolver():
    """Any tile the AI calls adjacent must be a legal melee tile."""
    game = _FakeGame()
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            attacker = _monster(10 + dx, 10 + dy)
            target = _monster(10, 10)
            event = CombatResolver.resolve_attack(attacker, target)
            if game._adjacent(attacker, target):
                assert event.out_of_range is False, (dx, dy)
            else:
                assert event.out_of_range is True, (dx, dy)


def test_diagonal_monster_steps_into_melee():
    game = _FakeGame()
    game.player = _player(5, 5)
    mob = _monster(6, 6)
    game.entities = [game.player, mob]
    assert game._step_into_melee(mob) is True
    assert game._adjacent(mob, game.player) is True


def test_fallback_ai_diagonal_monster_lands_an_attack():
    game = _FakeGame()
    game.player = _player(5, 5)
    mob = _monster(6, 6)
    game.entities = [game.player, mob]
    game._fallback_monster_ai(mob)
    assert game.attacks, "diagonal monster never reached melee range"


def test_fallback_ai_distant_monster_does_not_attack():
    game = _FakeGame()
    game.player = _player(5, 5)
    mob = _monster(12, 12)
    game.entities = [game.player, mob]
    game._fallback_monster_ai(mob)
    assert not game.attacks
