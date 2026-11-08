"""Tests for bark routing: earshot, one-link delay, and dead links."""

import numpy as np

from src.domain.services.bark_channel import BarkChannel
from src.domain.value_objects.bark import Bark
from darkdelve import Game


class _Mob:
    """Minimal entity: position, id, health, no perception component."""

    blocks = True

    def __init__(self, entity_id, x, y, hp=10):
        self.id = entity_id
        self.x = x
        self.y = y
        self.hp = hp
        self.max_hp = 10

    @property
    def is_alive(self):
        return self.hp > 0

    def move_towards(self, x, y, dungeon_map, entities):
        """One Chebyshev step toward the target, as core Entity does."""
        dx, dy = x - self.x, y - self.y
        step = max(abs(dx), abs(dy))
        if step:
            self.x += int(round(dx / step))
            self.y += int(round(dy / step))


def _floor(width=30, height=20):
    """DarkDelve maps use True for walls."""
    return np.zeros((width, height), dtype=bool)


class _StubGame:
    """Just enough Game for the order executor: real methods, stub attack."""

    _entity_by_id = Game._entity_by_id
    _adjacent = Game._adjacent
    _flank_goal = Game._flank_goal
    _advance_toward = Game._advance_toward

    def __init__(self, player, entities):
        self.player = player
        self.entities = entities
        self.dungeon_map = _floor()
        self.attacks = []

    def attack(self, attacker, defender):
        self.attacks.append((attacker.id, defender.id))


def test_bark_requires_earshot():
    channel = BarkChannel()
    leader = _Mob("L", 5, 5)
    near = _Mob("near", 11, 5)
    far = _Mob("far", 17, 5)

    assert "near" in channel.route(Bark("L", "ka"), [leader, near], _floor())
    assert "far" not in channel.route(Bark("L", "ka"), [leader, far], _floor())


def test_walls_block_a_bark_inside_range():
    channel = BarkChannel()
    walled = _floor()
    walled[8, :] = True
    leader = _Mob("L", 5, 5)
    listener = _Mob("S", 11, 5)

    assert channel.route(Bark("L", "ka"), [leader, listener], walled) == []
    assert channel.route(Bark("L", "ka"), [leader, listener], _floor()) == ["S"]


def test_order_reaches_only_the_squad():
    channel = BarkChannel()
    channel.register_chain("L", ["S"])
    bark = Bark("L", "ka", target_position=(10, 10))

    applied = channel.issue_order(bark, ["S", "stranger"])

    assert applied == ["S"]
    assert channel.order_for("S") is not None
    assert channel.order_for("stranger") is None


def test_report_reaches_leader_next_turn():
    channel = BarkChannel()
    channel.register_chain("L", ["S"])
    contact = Bark("S", "tik", target_position=(4, 4))

    assert channel.report(contact, "L", speaker_can_see=True) is True
    assert channel.fact_for("L") is None, "a report must not arrive on the turn it is barked"

    channel.tick()
    assert channel.fact_for("L") == contact

    channel.tick()
    assert channel.fact_for("L") == contact, "a report stays useful for two turns"

    channel.tick()
    assert channel.fact_for("L") is None, "a report goes stale"


def test_bark_never_leaks_unseen_player():
    channel = BarkChannel()
    channel.register_chain("L", ["S"])
    contact = Bark("S", "tik", target_position=(4, 4))

    assert channel.report(contact, "L", speaker_can_see=False) is False

    channel.tick()
    assert channel.fact_for("L") is None


def test_squad_obeys_an_order_to_advance():
    """The live loop's order executor actually moves a subordinate."""
    player = _Mob("P", 10, 10)
    mob = _Mob("S", 4, 10)
    stub = _StubGame(player, [player, mob])

    handled = Game._obey_order(stub, mob, Bark("L", "ka", target_position=(10, 10)))

    assert handled is True
    assert (mob.x, mob.y) == (5, 10), "an advance order must close one tile"
    assert stub.attacks == [], "no attack at range"


def test_blocked_grunt_steps_around_its_leader():
    """A squad queued behind its leader must not freeze in a corridor."""
    player = _Mob("P", 10, 10)
    leader = _Mob("L", 6, 10)
    mob = _Mob("S", 7, 10)  # directly behind the leader, same row
    stub = _StubGame(player, [player, leader, mob])

    Game._obey_order(stub, mob, Bark("L", "ka", target_position=(10, 10)))

    assert (mob.x, mob.y) != (7, 10), "the grunt must find a way past its leader"
    assert stub.attacks == []


def test_killing_the_leader_silences_the_squad():
    channel = BarkChannel()
    channel.register_chain("L", ["S1", "S2"])
    channel.issue_order(Bark("L", "ka"), ["S1", "S2"])
    assert channel.order_for("S1") is not None

    channel.prune({"S1", "S2"})  # the leader is not in the alive set

    assert channel.order_for("S1") is None
    assert channel.order_for("S2") is None
    assert channel.leader_ids() == []
