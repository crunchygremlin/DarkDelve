"""Tests for EntityStoryTelemetry."""

import src.domain.services.entity_story_telemetry as t


def test_clue_placed_writes_jsonl(tmp_path):
    """emit_clue_placed should write to JSONL file."""
    t.EntityStoryTelemetry.PATH = str(tmp_path / "es.jsonl")
    t.EntityStoryTelemetry.emit_clue_placed(5, "note", "hi")
    lines = open(tmp_path / "es.jsonl").read().strip().splitlines()
    assert len(lines) == 1
    assert '"event_type": "clue_placed"' in lines[0]