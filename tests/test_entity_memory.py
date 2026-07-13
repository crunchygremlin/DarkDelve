"""Tests for EntityMemory value object."""

import pytest
from src.domain.value_objects.entity_memory import EntityMemory
from src.domain.value_objects.dm_memory import DMGlobalMemory


def test_entity_memory_subclasses_dmglobalmemory():
    """EntityMemory should subclass DMGlobalMemory."""
    m = EntityMemory()
    assert isinstance(m, DMGlobalMemory)


def test_mood_hopeful_near_bottom():
    """Mood should be hopeful near bottom depth."""
    m = EntityMemory()
    m.update_mood(25, 26)
    assert m.mood == "hopeful"


def test_mood_insane_when_hostile():
    """Mood should be insane_hostile when hostile flag is set."""
    m = EntityMemory()
    m.hostile = True
    m.update_mood(1, 26)
    assert m.mood == "insane_hostile"


def test_persist_and_load_roundtrip(tmp_path):
    """EntityMemory should persist and load correctly."""
    p = str(tmp_path / "entity_memory.json")
    m = EntityMemory()
    m.set_theme("test theme", "cynical")
    m.record_adventurer("warrior", "died")
    m.persist(p)
    m2 = EntityMemory.load(p)
    assert m2.theme == "test theme"
    assert m2.runs_completed == 1
    assert m2.adventurers_seen[0]["archetype"] == "warrior"


def test_load_missing_returns_fresh():
    """Loading missing file should return fresh EntityMemory."""
    assert EntityMemory.load("/no/such/file.json").runs_completed == 0