"""Tests for EndgameService."""

from src.application.services.endgame_service import EndgameService
from src.domain.value_objects.entity_memory import EntityMemory


def test_leave_sets_hostile():
    """Leave choice should set hostile flag."""
    m = EntityMemory()
    r = EndgameService.resolve_choice("leave", m)
    assert r.set_hostile is True
    assert m.hostile is True
    assert m.last_run_ending == "left"


def test_free_keeps_friendly():
    """Free choice should set freed flag and clear hostile."""
    m = EntityMemory()
    m.hostile = True
    r = EndgameService.resolve_choice("free", m)
    assert r.freed is True
    assert m.freed is True
    assert m.hostile is False