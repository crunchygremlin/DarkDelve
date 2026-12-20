"""Tests for rendering placed clues: notes, murals, and clue barks."""

from types import SimpleNamespace

import numpy as np

from darkdelve import Game
from src.domain.story.prison import PRISON


def _fov(visible):
    fov = np.zeros((10, 10), dtype=bool)
    for x, y in visible:
        fov[x, y] = True
    return fov


class FakeGame:
    """The small slice of Game that clue rendering touches."""

    def __init__(self, fov, murals=None, entities=None):
        self.fov = fov
        self.clue_murals = murals or {}
        self._shown_murals = set()
        self.entities = entities or []
        self.messages = []

    def add_message(self, msg):
        self.messages.append(msg)


def test_mural_renders_once_when_visible():
    g = FakeGame(_fov([(2, 4)]), {(2, 4): "a figure holding a door shut"})
    Game._reveal_clues(g)
    Game._reveal_clues(g)
    assert g.messages == ["Carving: a figure holding a door shut"]


def test_mural_waits_until_visible():
    g = FakeGame(_fov([(1, 1)]), {(2, 4): "a list of posts"})
    Game._reveal_clues(g)
    assert g.messages == []
    g.fov[2, 4] = True
    Game._reveal_clues(g)
    assert g.messages == ["Carving: a list of posts"]


def test_clue_bark_renders_once_on_sight():
    mob = SimpleNamespace(
        x=3, y=3, name="goblin",
        bark_text="It's still down there.", bark_shown=False,
    )
    g = FakeGame(_fov([(3, 3)]), entities=[mob])
    Game._reveal_clues(g)
    Game._reveal_clues(g)
    assert g.messages == ["goblin: It's still down there."]
    assert mob.bark_shown is True


def test_clue_bark_does_not_leak_through_walls():
    mob = SimpleNamespace(
        x=3, y=3, name="goblin",
        bark_text="hidden", bark_shown=False,
    )
    g = FakeGame(_fov([(0, 0)]), entities=[mob])
    Game._reveal_clues(g)
    assert g.messages == []


def test_reading_a_note_shows_text_and_removes_it():
    player = SimpleNamespace(x=4, y=4)
    note = SimpleNamespace(x=4, y=4, is_clue=True, note_text="Scratches: nine names.")
    g = SimpleNamespace(
        player=player,
        entities=[player, note],
        energy_system=SimpleNamespace(remove_entity=lambda entity: None),
        messages=[],
    )
    g.add_message = g.messages.append

    assert Game.pickup_item(g) is True
    assert note not in g.entities
    assert g.messages == ["You read: Scratches: nine names."]


def test_story_bank_fills_clues_when_model_is_silent():
    g = SimpleNamespace(story=PRISON)
    directives = Game._story_clue_directives(g, depth=1, max_clues=3)
    assert len(directives) == 3
    assert {d.kind for d in directives} == {"note", "mural", "bark"}
    assert all(d.text in PRISON.clues_for_depth(1) for d in directives)
