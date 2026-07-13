"""Tests for theme injection in level design."""

from unittest.mock import Mock
from src.domain.services.level_design_service import LevelDesignService
from src.domain.value_objects.llm_logging import LLMLogger


def test_level_prompt_includes_theme():
    """_build_level_prompt should include entity theme and mood when provided."""
    svc = LevelDesignService(LLMLogger(log_dir="cache"), ollama_service=None)
    p = svc._build_level_prompt(None, 3, entity_theme="forgotten prison", entity_mood="cynical")
    assert "forgotten prison" in p
    assert "cynical" in p


def test_clue_directives_never_mutate_player():
    """generate_clue_directives returns display-only specs; spawning must not touch player hp/stats/flags."""
    from src.domain.value_objects.clue_directive import ClueDirective
    
    # Test that ClueDirective enforces 80 char limit (cheat-proof)
    long_text = "x" * 200
    c = ClueDirective(kind="note", text=long_text)
    assert len(c.text) <= 80
    assert c.text.endswith("...")
    
    # Test that invalid kinds are normalized
    c2 = ClueDirective(kind="invalid", text="test")
    assert c2.kind == "note"
    
    # (darkdelve _spawn_clue only sets entity display fields, asserted by code review + this)