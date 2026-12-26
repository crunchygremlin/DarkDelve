"""Tests for LLM Map Generator.

Covers the size-aware prompt example (mosan: p_my11r0n2_a8f630) and rejection
logging (mosan: p_my11r0mt_7379a5).
"""

import pytest
import json
from unittest.mock import MagicMock, patch
from src.domain.services.llm_map_generator import (
    LLMMapGenerator,
    MapReferenceError,
    build_map_schema,
    normalize_map_data,
)
from src.domain.services.map_builder import MapBuilder


class TestLLMMapGenerator:
    """Test suite for LLMMapGenerator."""

    def test_build_map_prompt(self):
        """Test prompt generation."""
        gen = LLMMapGenerator()
        prompt = gen.build_map_prompt("A dark cave with many rooms", 60, 40, 3)

        assert "dark cave" in prompt.lower()
        assert "60" in prompt
        assert "40" in prompt
        assert "depth 3" in prompt.lower() or "3" in prompt

    def test_parse_valid_map_response(self):
        """Test parsing a valid LLM response."""
        gen = LLMMapGenerator()

        valid_json = json.dumps({
            "width": 60,
            "height": 40,
            "rooms": [{"x": 5, "y": 5, "width": 10, "height": 8, "room_id": "r1"}],
            "corridors": [{"start": [15, 9], "end": [25, 9], "width": 1}],
            "stairs": [
                {"x": 7, "y": 7, "direction": "up"},
                {"x": 30, "y": 15, "direction": "down"}
            ],
            "entities": [{"x": 10, "y": 10, "type": "goblin", "name": "Goblin"}]
        })

        response = f"Here is the map:\n{valid_json}\nEnjoy!"
        result = gen.parse_map_response(response)

        assert result is not None
        assert result["width"] == 60
        assert len(result["rooms"]) == 1

    def test_parse_invalid_response_returns_none(self):
        """Test that invalid response returns None."""
        gen = LLMMapGenerator()

        assert gen.parse_map_response("") is None
        assert gen.parse_map_response("No JSON here") is None
        assert gen.parse_map_response("{invalid") is None

    def test_generate_map_no_ollama_returns_none(self):
        """Test that without ollama, generate_map returns None."""
        gen = LLMMapGenerator(ollama_service=None)
        result, used_llm = gen.generate_map("test")

        assert result is None
        assert not used_llm

    def test_generate_map_with_mock_ollama(self):
        """Test map generation with a mock Ollama service."""
        mock_ollama = MagicMock()
        mock_ollama.generate.return_value = json.dumps({
            "width": 60,
            "height": 40,
            "rooms": [
                {"x": 5, "y": 5, "width": 8, "height": 6, "room_id": "r1"},
                {"x": 40, "y": 30, "width": 8, "height": 6, "room_id": "r2"}
            ],
            "corridors": [{"start": [9, 8], "end": [40, 33], "width": 1}],
            "stairs": [
                {"x": 7, "y": 7, "direction": "up"},
                {"x": 42, "y": 32, "direction": "down"}
            ],
            "entities": []
        })

        gen = LLMMapGenerator(ollama_service=mock_ollama)
        result, used_llm = gen.generate_map("A simple dungeon")

        assert result is not None
        assert used_llm
        assert len(result.rooms) == 2

    def test_schema_example_is_valid_for_requested_size(self):
        """The room-ref example must obey its own rules at the real map size."""
        for width, height in [(80, 43), (60, 40), (50, 30)]:
            raw = json.loads(build_map_schema(width, height))
            assert raw["width"] == width
            assert raw["height"] == height
            # The prompt example uses room_id references, not coordinates.
            assert raw["corridors"][0] == ["entrance", "room_2"]
            assert all("room_id" in s for s in raw["stairs"])
            data = normalize_map_data(raw)
            builder = MapBuilder.from_map_data(data)
            validation = builder.validate_map()
            assert validation["valid"], validation["errors"]

    def test_prompt_uses_room_refs_not_corridor_coordinates(self):
        gen = LLMMapGenerator()
        prompt = gen.build_map_prompt("a cave", 80, 43, 2)
        assert "Do NOT write corridor, stair or entity coordinates" in prompt
        assert '"corridors": [\n    [\n      "entrance",' in prompt

    def test_prompt_has_bounds_check(self):
        gen = LLMMapGenerator()
        prompt = gen.build_map_prompt("a cave", 80, 43, 2)
        assert "BOUNDS CHECK" in prompt
        assert "x <= 66" in prompt
        assert "y <= 33" in prompt

    def test_out_of_bounds_room_is_clamped_with_refs(self):
        """A room past the edge is clamped and its room_ref stair stays in bounds."""
        mock_ollama = MagicMock()
        mock_ollama.generate.return_value = json.dumps({
            "width": 80, "height": 43,
            "rooms": [
                {"x": 3, "y": 3, "width": 14, "height": 10, "room_id": "entrance"},
                {"x": 60, "y": 36, "width": 14, "height": 10, "room_id": "room_2"},
            ],
            "corridors": [["entrance", "room_2"]],
            "stairs": [{"room_id": "entrance", "direction": "up"},
                       {"room_id": "room_2", "direction": "down"}],
            "entities": [{"room_id": "room_2", "type": "goblin"}],
        })
        gen = LLMMapGenerator(ollama_service=mock_ollama)
        result, used_llm = gen.generate_map("test", 80, 43, 2)

        assert result is not None and used_llm
        room2 = result.rooms[1]
        assert room2.x + room2.width <= 80
        assert room2.y + room2.height <= 43
        for stair in result.stairs:
            assert 0 <= stair.x < 80 and 0 <= stair.y < 43
            assert not result.dungeon_map[stair.x, stair.y]
        # The raw prompt violation is still recorded, and no false violations
        # from unresolved room references.
        prompt_checks = gen.last_validation["prompt_checks"]
        assert prompt_checks["coords_in_bounds"] is False
        assert prompt_checks["violations"] == [
            "rooms_out_of_range", "coords_out_of_bounds"]

    def test_generate_map_accepts_room_refs(self):
        """A room-id reply is converted to centre corridors and floor tiles."""
        mock_ollama = MagicMock()
        mock_ollama.generate.return_value = build_map_schema(80, 43)
        gen = LLMMapGenerator(ollama_service=mock_ollama)

        result, used_llm = gen.generate_map("test", 80, 43, 2)

        assert result is not None and used_llm
        assert len(result.rooms) == 4
        assert result.corridors[0].start == result.rooms[0].center
        assert result.corridors[0].end == result.rooms[1].center
        for room in result.rooms:
            assert room.center == (room.x + room.width // 2,
                                   room.y + room.height // 2)
        stairs = {s.direction: s for s in result.stairs}
        assert set(stairs) == {"up", "down"}
        assert not result.dungeon_map[stairs["up"].x, stairs["up"].y]
        assert result.validate_map()["valid"]
        assert gen.last_validation["outcome"] == "accepted"
        assert gen.last_validation["prompt_checks"]["violations"] == []
        assert gen.last_validation["prompt_checks"]["coords_in_bounds"] is True

    def test_room_ref_exit_alias_resolves_to_last_room(self):
        data = {
            "width": 80, "height": 43,
            "rooms": [
                {"x": 3, "y": 3, "width": 10, "height": 7, "room_id": "entrance"},
                {"x": 25, "y": 3, "width": 10, "height": 7, "room_id": "room_2"},
                {"x": 25, "y": 23, "width": 10, "height": 7, "room_id": "room_3"},
            ],
            "corridors": [["entrance", "room_2"], ["room_2", "room_3"],
                          ["room_3", "exit"]],
            "stairs": [{"room_id": "entrance", "direction": "up"},
                       {"room_id": "exit", "direction": "down"}],
            "entities": [{"room_id": "room_2", "type": "goblin"}],
        }
        out = normalize_map_data(data)
        assert out["corridors"][-1]["end"] == [30, 26]
        assert out["stairs"][1]["x"] == 26 and out["stairs"][1]["y"] == 24

    def test_unknown_room_ref_is_rejected(self):
        mock_ollama = MagicMock()
        mock_ollama.generate.return_value = json.dumps({
            "width": 80, "height": 43,
            "rooms": [
                {"x": 3, "y": 3, "width": 10, "height": 7, "room_id": "entrance"},
                {"x": 25, "y": 3, "width": 10, "height": 7, "room_id": "room_2"},
            ],
            "corridors": [["entrance", "nowhere"]],
            "stairs": [{"room_id": "entrance", "direction": "up"},
                       {"room_id": "room_2", "direction": "down"}],
            "entities": [],
        })
        logger = MagicMock()
        gen = LLMMapGenerator(ollama_service=mock_ollama, llm_logger=logger)

        result, used_llm = gen.generate_map("test", 80, 43, 2)

        assert result is None and not used_llm
        assert gen.last_validation["outcome"] == "invalid_refs"
        assert "nowhere" in gen.last_validation["errors"][0]
        logger.log_call.assert_called_once()

    def test_normalize_passes_coordinate_replies_unchanged(self):
        data = {
            "width": 60, "height": 40,
            "rooms": [{"x": 5, "y": 5, "width": 10, "height": 8, "room_id": "r1"}],
            "corridors": [{"start": [10, 9], "end": [20, 9], "width": 1}],
            "stairs": [{"x": 7, "y": 7, "direction": "up"}],
            "entities": [{"x": 10, "y": 10, "type": "goblin"}],
        }
        out = normalize_map_data(data)
        assert out["corridors"] == data["corridors"]
        assert out["stairs"] == data["stairs"]
        assert out["entities"] == data["entities"]

    def test_rejection_is_logged(self):
        """A rejected map writes one failure entry with the validation errors."""
        mock_ollama = MagicMock()
        mock_ollama.generate.return_value = json.dumps({
            "width": 60,
            "height": 40,
            "rooms": [],
            "corridors": [],
            "stairs": [],
            "entities": [],
        })
        logger = MagicMock()
        gen = LLMMapGenerator(ollama_service=mock_ollama, llm_logger=logger)

        result, used_llm = gen.generate_map("test", 60, 40, 3)

        assert result is None
        assert not used_llm
        logger.log_call.assert_called_once()
        entry = logger.log_call.call_args[0][0]
        assert entry.success is False
        assert entry.call_type == "map_generation_rejected"
        assert "Map has no rooms" in entry.error
        assert "60x40 depth 3" in entry.error

    def test_generate_fallback(self):
        """Test procedural fallback generation."""
        gen = LLMMapGenerator(ollama_service=None)
        builder = gen.generate_fallback(50, 40, room_count=5, seed=42)

        assert builder is not None
        validation = builder.validate_map()
        assert validation["valid"]

    def test_generate_map_async(self):
        """Test async map generation request."""
        from queue import Queue

        mock_ollama = MagicMock()
        gen = LLMMapGenerator(ollama_service=mock_ollama)

        request_queue = Queue()
        gen.generate_map_async(
            description="A test dungeon",
            request_queue=request_queue,
            width=60,
            height=40,
            depth=2,
            turn_number=5,
        )

        # Check that request was enqueued
        assert not request_queue.empty()
        request = request_queue.get()
        assert request["type"] == "map_generation"
        assert request["description"] == "A test dungeon"
        assert request["turn_number"] == 5


class TestLLMMapGeneratorValidation:
    """Test map validation in generator."""

    def test_invalid_map_returns_none(self):
        """Test that invalid map returns None even with valid JSON."""
        mock_ollama = MagicMock()
        mock_ollama.generate.return_value = json.dumps({
            "width": 60,
            "height": 40,
            "rooms": [],  # No rooms = invalid
            "corridors": [],
            "stairs": [],
            "entities": []
        })

        logger = MagicMock()
        gen = LLMMapGenerator(ollama_service=mock_ollama, llm_logger=logger)
        result, used_llm = gen.generate_map("test")

        assert result is None
        assert not used_llm
        logger.log_call.assert_called_once()

    def test_repairable_map_is_kept(self):
        """Unconnected rooms and an off-floor entity are repaired, not rejected."""
        mock_ollama = MagicMock()
        mock_ollama.generate.return_value = json.dumps({
            "width": 80,
            "height": 43,
            "rooms": [
                {"x": 5, "y": 10, "width": 10, "height": 7, "room_id": "r1"},
                {"x": 65, "y": 25, "width": 10, "height": 7, "room_id": "r2"},
            ],
            "corridors": [],
            "stairs": [
                {"x": 7, "y": 12, "direction": "up"},
                {"x": 67, "y": 27, "direction": "down"},
            ],
            "entities": [{"x": 20, "y": 15, "type": "goblin", "name": "Goblin"}],
        })
        logger = MagicMock()
        gen = LLMMapGenerator(ollama_service=mock_ollama, llm_logger=logger)

        result, used_llm = gen.generate_map("test", 80, 43, 2)

        assert result is not None
        assert used_llm
        assert result.validate_map()["valid"]
        entity = result.entity_placements[0]
        assert not result.dungeon_map[entity.x, entity.y]
        logger.log_call.assert_not_called()
