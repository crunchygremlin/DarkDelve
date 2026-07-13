"""Tests for ClueDirective value object."""

from src.domain.value_objects.clue_directive import ClueDirective


def test_clue_truncates_over_80():
    """ClueDirective text should be truncated to 80 chars."""
    c = ClueDirective(kind="note", text="x" * 200)
    assert len(c.text) <= 80


def test_clue_invalid_kind_normalized():
    """Invalid kind should be normalized to 'note'."""
    assert ClueDirective(kind="speech", text="hi").kind == "note"