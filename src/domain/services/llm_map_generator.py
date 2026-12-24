"""
LLM Map Generator - Generate dungeon maps from LLM descriptions.

Uses the existing async queue pattern (llm_worker_func) to generate
structured map data from natural language descriptions.
"""

import json
import re
import time
from typing import Dict, List, Optional, Any, Tuple
from dataclasses import dataclass, field

from src.domain.services.map_builder import MapBuilder
from src.domain.value_objects.llm_logging import LLMCallLog


def build_map_schema(width: int, height: int) -> str:
    """
    Build a JSON example that obeys its own rules for the requested size.

    The example uses real coordinates for this map: every corridor starts and
    ends at a room centre, both stairs sit inside rooms, the entity sits inside
    a room, and the size matches the request. A small model copies the example,
    so the example must be valid (mosan: p_my11r0n2_a8f630).

    Args:
        width: Map width
        height: Map height

    Returns:
        JSON string example
    """
    room_w = max(6, width // 8)
    room_h = max(5, height // 6)
    left = 3
    top = 3
    right = width - 3 - room_w
    bottom = height - 3 - room_h

    # (x, y, room_id) in entrance -> exit order
    anchors = [(left, top, "entrance")]
    mid_x = (width - room_w) // 2
    mid_y = (height - room_h) // 2
    # Keep the middle room only when it does not overlap its neighbours.
    if mid_x > left + room_w + 1 and right > mid_x + room_w + 1:
        anchors.append((mid_x, mid_y, "hall"))
    anchors.append((right, bottom, "exit"))

    rooms = []
    centers = []
    for x, y, room_id in anchors:
        rooms.append({"x": x, "y": y, "width": room_w,
                      "height": room_h, "room_id": room_id})
        centers.append([x + room_w // 2, y + room_h // 2])

    corridors = [
        {"start": centers[i], "end": centers[i + 1], "width": 1}
        for i in range(len(centers) - 1)
    ]

    first_x, first_y = anchors[0][0], anchors[0][1]
    last_x, last_y = anchors[-1][0], anchors[-1][1]
    stairs = [
        {"x": first_x + 2, "y": first_y + 2, "direction": "up"},
        {"x": last_x + 2, "y": last_y + 2, "direction": "down"},
    ]
    entities = [{
        "x": first_x + room_w - 2,
        "y": first_y + 2,
        "type": "goblin",
        "name": "Goblin Scout",
    }]

    return json.dumps({
        "width": width,
        "height": height,
        "rooms": rooms,
        "corridors": corridors,
        "stairs": stairs,
        "entities": entities,
    }, indent=2)


# Default example (60x40) for callers that import the constant directly.
MAP_JSON_SCHEMA = build_map_schema(60, 40)


class LLMMapGenerator:
    """
    Generate dungeon maps from LLM text descriptions.

    Uses the existing llm_worker_func for non-blocking operation.
    Falls back to procedural generation if LLM is unavailable.
    """

    def __init__(self, ollama_service: Any = None, llm_logger: Any = None):
        self.ollama = ollama_service
        self.logger = llm_logger

    def build_map_prompt(
        self,
        description: str,
        width: int = 60,
        height: int = 40,
        depth: int = 1,
    ) -> str:
        """
        Build the LLM prompt for map generation.

        Args:
            description: Natural language description of the desired map
            width: Map width
            height: Map height
            depth: Dungeon depth (for difficulty scaling)

        Returns:
            Prompt string
        """
        return f"""You are a dungeon architect. Design a roguelike dungeon floor layout.

DESCRIPTION: {description}

MAP DIMENSIONS: {width} x {height}
DEPTH: {depth}

Design a dungeon with:
1. 4-8 rooms connected by corridors
2. Stairs up (near entrance) and stairs down (far from entrance)
3. Entity placements appropriate to depth {depth}

Return ONLY valid JSON in this exact format. This example is valid for a {width} x {height} map:
{build_map_schema(width, height)}

Rules:
- "width" must be exactly {width} and "height" must be exactly {height}
- Rooms must not overlap (leave at least 2 tiles gap)
- Every corridor must start at one room centre and end at another room centre
- Stairs must be inside rooms
- Entity positions must be on floor tiles (inside rooms)
- Every room must be reachable from the entrance through corridors
- All coordinates must be within map bounds (0 to {width-1}, 0 to {height-1})
"""

    def parse_map_response(self, response: str) -> Optional[Dict[str, Any]]:
        """
        Parse LLM response into structured map data.

        Args:
            response: Raw LLM response string

        Returns:
            Parsed map data dict, or None if parsing fails
        """
        if not response:
            return None

        try:
            # Try to extract JSON from response
            start = response.find('{')
            end = response.rfind('}') + 1
            if start < 0 or end <= 0:
                return None

            json_str = response[start:end]
            data = json.loads(json_str)

            # Validate required fields
            required_fields = ["width", "height", "rooms", "corridors", "stairs"]
            for field_name in required_fields:
                if field_name not in data:
                    return None

            return data
        except (json.JSONDecodeError, ValueError):
            return None

    def generate_map(
        self,
        description: str,
        width: int = 60,
        height: int = 40,
        depth: int = 1,
        timeout: int = 30,
    ) -> Tuple[Optional[MapBuilder], bool]:
        """
        Generate a map from an LLM description.

        Args:
            description: Natural language description
            width: Map width
            height: Map height
            depth: Dungeon depth
            timeout: LLM call timeout in seconds

        Returns:
            Tuple of (MapBuilder or None, used_llm: bool)
        """
        if self.ollama is None:
            return None, False

        prompt = self.build_map_prompt(description, width, height, depth)

        try:
            response = self.ollama.generate(prompt, timeout=timeout)
            map_data = self.parse_map_response(response)

            if map_data is None:
                self._log_rejection(
                    "reply did not parse as map JSON", width, height, depth
                )
                return None, False

            # Create MapBuilder from parsed data
            builder = MapBuilder.from_map_data(map_data)

            # Validate the generated map, then repair small model mistakes
            # (entity off the floor, an unconnected room) before rejecting.
            # Repair call site (mosan: p_my132dca_137915).
            validation = builder.validate_map()
            if not validation["valid"]:
                validation = builder.repair_map()
            if not validation["valid"]:
                self._log_rejection(
                    "; ".join(validation["errors"]), width, height, depth,
                    validation=validation,
                )
                return None, False

            return builder, True

        except Exception as exc:
            self._log_rejection(
                f"map build failed: {exc}", width, height, depth
            )
            return None, False

    def generate_map_async(
        self,
        description: str,
        request_queue: Any,
        width: int = 60,
        height: int = 40,
        depth: int = 1,
        turn_number: int = 0,
    ) -> None:
        """
        Enqueue a map generation request to the LLM worker queue.

        Uses the existing async queue pattern (non-blocking).

        Args:
            description: Natural language description
            request_queue: The llm_request_queue (Queue)
            width: Map width
            height: Map height
            depth: Dungeon depth
            turn_number: Current game turn
        """
        try:
            request_queue.put_nowait({
                "type": "map_generation",
                "description": description,
                "width": width,
                "height": height,
                "depth": depth,
                "turn_number": turn_number,
                "prompt_summary": f"Map: {description[:50]}...",
            })
        except Exception:
            pass  # Queue full — skip

    def process_map_response(self, response: Dict[str, Any]) -> Optional[MapBuilder]:
        """
        Process an LLM response from the response queue into a MapBuilder.

        Args:
            response: Dict from llm_response_queue

        Returns:
            MapBuilder if successful, None otherwise
        """
        if not response.get("success"):
            return None

        map_data = response.get("map_data")
        if map_data is None:
            return None

        try:
            builder = MapBuilder.from_map_data(map_data)
            validation = builder.validate_map()
            if not validation["valid"]:
                validation = builder.repair_map()
            if not validation["valid"]:
                self._log_rejection(
                    "; ".join(validation["errors"]),
                    builder.width, builder.height, 0,
                    validation=validation,
                )
                return None
            return builder
        except Exception as exc:
            self._log_rejection(f"map build failed: {exc}", 0, 0, 0)
            return None

    def _log_rejection(
        self,
        reason: str,
        width: int,
        height: int,
        depth: int,
        validation: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Record why a generated map was rejected (mosan: p_my11r0mt_7379a5)."""
        if self.logger is None:
            return
        counts = ""
        if validation is not None:
            counts = (
                f" rooms={validation.get('room_count', 0)}"
                f" corridors={validation.get('corridor_count', 0)}"
                f" stairs={validation.get('stair_count', 0)}"
                f" entities={validation.get('entity_count', 0)}"
            )
        error = f"{width}x{height} depth {depth}{counts}: {reason}"
        try:
            self.logger.log_call(LLMCallLog(
                call_id=f"map_rejected_{time.time()}",
                timestamp=time.time(),
                context="map_generation",
                entity_id=None,
                prompt_summary=f"Map {width}x{height} depth {depth}",
                response_summary=error[:200],
                latency_ms=0.0,
                tokens_used=0,
                success=False,
                error=error,
                call_type="map_generation_rejected",
            ))
        except Exception:
            pass

    def generate_fallback(
        self,
        width: int = 60,
        height: int = 40,
        room_count: int = 6,
        seed: Optional[int] = None,
    ) -> MapBuilder:
        """
        Generate a procedural fallback map when LLM is unavailable.

        Args:
            width: Map width
            height: Map height
            room_count: Number of rooms
            seed: Random seed

        Returns:
            Validated MapBuilder instance
        """
        builder = MapBuilder(width=width, height=height)
        builder.generate_procedural(room_count=room_count, seed=seed)
        return builder
