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
from src.domain.value_objects.design_checks import check_map_data, map_validation_record
from src.domain.value_objects.llm_logging import LLMCallLog
from src.domain.value_objects.theme_dials import theme_tone_block


def _schema_layout(width: int, height: int) -> Tuple[int, int, int, int]:
    """Pick a grid of four rooms that fits the map with 2-tile gaps."""
    margin, gap = 3, 2
    room_w = max(6, width // 8)
    room_h = max(5, height // 6)
    for cols, rows in ((4, 1), (2, 2), (1, 4)):
        max_w = (width - 2 * margin - (cols - 1) * gap) // cols
        max_h = (height - 2 * margin - (rows - 1) * gap) // rows
        if max_w >= 3 and max_h >= 3:
            return cols, rows, min(room_w, max_w), min(room_h, max_h)
    rw = max(1, min(room_w, width - 2 * margin))
    rh = max(1, min(room_h, height - 2 * margin))
    return 1, 1, rw, rh


def build_map_schema(width: int, height: int) -> str:
    """
    Build a room-reference JSON example that obeys its own rules.

    The model places four rooms with coordinates and room_id names. It gives
    corridors, stairs and entities as room_id references; the engine converts
    those references to room-centre coordinates (see normalize_map_data). A
    local 7B model failed room-centre arithmetic 0/12 in interrogation, so the
    prompt no longer asks it to calculate centres. The example must be valid
    for the requested size (mosan: p_my11r0n2_a8f630). The example carries four
    rooms to match the prompt's 4-8 room rule (mosan: p_my3lxzpl_b45845).

    Args:
        width: Map width
        height: Map height

    Returns:
        JSON string example
    """
    margin, gap = 3, 2
    cols, rows, room_w, room_h = _schema_layout(width, height)

    rooms = []
    ids = []
    for r in range(rows):
        for c in range(cols):
            x = margin + c * (room_w + gap)
            y = margin + r * (room_h + gap)
            idx = len(rooms)
            if idx == 0:
                room_id = "entrance"
            elif idx == cols * rows - 1:
                room_id = "exit"
            else:
                room_id = f"room_{idx + 1}"
            rooms.append({"x": x, "y": y, "width": room_w,
                          "height": room_h, "room_id": room_id})
            ids.append(room_id)

    corridors = [[ids[i], ids[i + 1]] for i in range(len(ids) - 1)]
    stairs = [
        {"room_id": ids[0], "direction": "up"},
        {"room_id": ids[-1], "direction": "down"},
    ]
    entity_room = ids[1] if len(ids) > 1 else ids[0]
    entities = [{
        "room_id": entity_room,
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


class MapReferenceError(ValueError):
    """A room-id reply refers to a room that does not exist."""

    def __init__(self, unknown_ids: List[str]):
        self.unknown_ids = list(dict.fromkeys(str(u) for u in unknown_ids))
        super().__init__("unknown room_id reference(s): " + ", ".join(self.unknown_ids))


def _as_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None


def _first_free_cell(room: Tuple[int, int, int, int], used: set) -> Tuple[int, int]:
    x, y, w, h = room
    xs = range(x + 1, x + w - 1) if w > 2 else range(x, x + w)
    ys = range(y + 1, y + h - 1) if h > 2 else range(y, y + h)
    for yy in ys:
        for xx in xs:
            if (xx, yy) not in used:
                return xx, yy
    return x + w // 2, y + h // 2


def normalize_map_data(data: Any, clamp_rooms: bool = True) -> Any:
    """Convert room-id references into the coordinate map format.

    Corridor endpoints become [x + width // 2, y + height // 2] of the named
    rooms. Stairs and entities are placed on free interior tiles of the named
    room. Coordinate-style replies pass through unchanged, so older callers and
    cached maps still work. Unknown ids raise MapReferenceError, except that
    "exit"/"entrance" fall back to the last/first room when no room has that id.
    """
    if not isinstance(data, dict):
        return data
    rooms_src = data.get("rooms")
    if not isinstance(rooms_src, list) or not rooms_src:
        return dict(data)

    rooms: List[Dict[str, Any]] = []
    coords: Dict[str, Tuple[int, int, int, int]] = {}
    canon: Dict[str, str] = {}
    order: List[str] = []
    map_w = _as_int(data.get("width"))
    map_h = _as_int(data.get("height"))
    for idx, room in enumerate(rooms_src):
        if not isinstance(room, dict):
            return dict(data)
        x = _as_int(room.get("x"))
        y = _as_int(room.get("y"))
        w = _as_int(room.get("width"))
        h = _as_int(room.get("height"))
        if None in (x, y, w, h):
            return dict(data)
        # Clamp the room exactly as MapBuilder.create_room does, so a room
        # that crosses the map edge still gets its stairs/entities inside the
        # map (a 7B reply once put a room's stair at y=46 on a 43-row map).
        # clamp_rooms=False keeps the raw room extents for prompt checks.
        if clamp_rooms and map_w and map_h and map_w > 0 and map_h > 0:
            x = max(0, min(x, map_w - 1))
            y = max(0, min(y, map_h - 1))
            w = max(1, min(w, map_w - x))
            h = max(1, min(h, map_h - y))
        raw_id = room.get("room_id")
        rid = str(raw_id).strip() if raw_id not in (None, "") else f"room_{idx + 1}"
        base = rid
        n = 2
        while rid.lower() in coords:
            rid = f"{base}_{n}"
            n += 1
        key = rid.lower()
        room_out = dict(room)
        room_out["room_id"] = rid
        room_out["x"], room_out["y"] = x, y
        room_out["width"], room_out["height"] = w, h
        rooms.append(room_out)
        coords[key] = (x, y, w, h)
        canon[key] = rid
        order.append(key)

    def resolve(ref: Any) -> Optional[str]:
        if ref is None:
            return None
        key = str(ref).strip().lower()
        if key in coords:
            return key
        if key == "exit" and "exit" not in coords:
            return order[-1]
        if key in ("entrance", "start") and "entrance" not in coords:
            return order[0]
        return None

    unknown: List[str] = []
    ref_used = False
    used_tiles: set = set()

    corridors_out: List[Any] = []
    for item in data.get("corridors") or []:
        if isinstance(item, dict):
            start = item.get("start")
            end = item.get("end")
            if isinstance(start, str) or isinstance(end, str):
                ref_used = True
                ka, kb = resolve(start), resolve(end)
                if ka is None:
                    unknown.append(str(start))
                if kb is None:
                    unknown.append(str(end))
                if ka is None or kb is None:
                    continue
                ax, ay, aw, ah = coords[ka]
                bx, by, bw, bh = coords[kb]
                corridors_out.append({
                    "start": [ax + aw // 2, ay + ah // 2],
                    "end": [bx + bw // 2, by + bh // 2],
                    "width": _as_int(item.get("width")) or 1,
                    "from_room_id": canon[ka],
                    "to_room_id": canon[kb],
                })
            else:
                corridors_out.append(dict(item))
        elif (isinstance(item, (list, tuple)) and len(item) == 2
              and any(isinstance(v, str) for v in item)):
            ref_used = True
            ka, kb = resolve(item[0]), resolve(item[1])
            if ka is None:
                unknown.append(str(item[0]))
            if kb is None:
                unknown.append(str(item[1]))
            if ka is None or kb is None:
                continue
            ax, ay, aw, ah = coords[ka]
            bx, by, bw, bh = coords[kb]
            corridors_out.append({
                "start": [ax + aw // 2, ay + ah // 2],
                "end": [bx + bw // 2, by + bh // 2],
                "width": 1,
                "from_room_id": canon[ka],
                "to_room_id": canon[kb],
            })
        else:
            corridors_out.append(item)

    stairs_out: List[Any] = []
    for stair in data.get("stairs") or []:
        if (isinstance(stair, dict) and stair.get("room_id") not in (None, "")
                and ("x" not in stair or "y" not in stair)):
            ref_used = True
            key = resolve(stair.get("room_id"))
            if key is None:
                unknown.append(str(stair.get("room_id")))
                continue
            cell = _first_free_cell(coords[key], used_tiles)
            used_tiles.add(cell)
            stair_out = {k: v for k, v in stair.items() if k != "room_id"}
            stair_out["x"], stair_out["y"] = cell
            stair_out["direction"] = str(stair.get("direction", "down")).lower()
            stairs_out.append(stair_out)
        else:
            stairs_out.append(dict(stair) if isinstance(stair, dict) else stair)

    entities_out: List[Any] = []
    for entity in data.get("entities") or []:
        if (isinstance(entity, dict) and entity.get("room_id") not in (None, "")
                and ("x" not in entity or "y" not in entity)):
            ref_used = True
            key = resolve(entity.get("room_id"))
            if key is None:
                unknown.append(str(entity.get("room_id")))
                continue
            cell = _first_free_cell(coords[key], used_tiles)
            used_tiles.add(cell)
            entity_out = {k: v for k, v in entity.items() if k != "room_id"}
            entity_out["x"], entity_out["y"] = cell
            entities_out.append(entity_out)
        else:
            entities_out.append(dict(entity) if isinstance(entity, dict) else entity)

    if unknown:
        raise MapReferenceError(unknown)
    if not ref_used:
        return dict(data)

    out = dict(data)
    out["rooms"] = rooms
    out["corridors"] = corridors_out
    out["stairs"] = stairs_out
    out["entities"] = entities_out
    return out


class LLMMapGenerator:
    """
    Generate dungeon maps from LLM text descriptions.

    Uses the existing llm_worker_func for non-blocking operation.
    Falls back to procedural generation if LLM is unavailable.
    """

    def __init__(self, ollama_service: Any = None, llm_logger: Any = None):
        self.ollama = ollama_service
        self.logger = llm_logger
        # Grounded design check from the last map attempt (playtest data).
        self.last_validation: Optional[Dict[str, Any]] = None

    def build_map_prompt(
        self,
        description: str,
        width: int = 60,
        height: int = 40,
        depth: int = 1,
        theme: str = "",
        mood: str = "",
        dials: str = "",
    ) -> str:
        """
        Build the LLM prompt for map generation.

        Args:
            description: Natural language description of the desired map
            width: Map width
            height: Map height
            depth: Dungeon depth (for difficulty scaling)
            theme: Entity theme (shared tone line)
            mood: Entity mood (shared tone line)
            dials: Formatted tone dials (shared tone line)

        Returns:
            Prompt string
        """
        tone_line = theme_tone_block(theme, mood, dials)
        return f"""You are a dungeon architect. Design a roguelike dungeon floor layout.

DESCRIPTION: {description}
{tone_line}

MAP DIMENSIONS: {width} x {height}
DEPTH: {depth}

Design a dungeon with:
1. 4-8 rooms connected by corridors
2. Stairs up (near entrance) and stairs down (far from entrance)
3. Entity placements appropriate to depth {depth}

Do NOT write corridor, stair or entity coordinates. Give room_id names only; the engine fills the exact coordinates (corridor ends are the room centres).
Return ONLY valid JSON in this exact format. This example is valid for a {width} x {height} map:
{build_map_schema(width, height)}

Rules:
- "width" must be exactly {width} and "height" must be exactly {height}
- 4-8 rooms; rooms must not overlap (leave at least 2 tiles gap)
- Rooms must be inside the map: x + width <= {width} and y + height <= {height}
- "corridors" is a list of [from_room_id, to_room_id] pairs; connect every room to the entrance
- Stairs must name a room_id; entities must name a room_id
- Use only room_id names that appear in "rooms"
- All coordinates must be within map bounds (0 to {width-1}, 0 to {height-1})

BOUNDS CHECK (do this before you answer):
- For every room compute x + width and y + height. x + width must be {width} or less and y + height must be {height} or less.
- A room with width 14 must start at x <= {width - 14}. A room with height 10 must start at y <= {height - 10}.
- If a room breaks a limit, move it left or up until it fits. Never place a room past x={width - 1} or y={height - 1}.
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
                self.last_validation = self._record_validation(
                    None, width, height, depth, outcome="parse_error",
                    errors=["reply did not parse as map JSON"],
                )
                self._log_rejection(
                    "reply did not parse as map JSON", width, height, depth
                )
                return None, False

            # Convert room_id references to corridor/stair/entity coordinates.
            # The prompt no longer asks the model to compute room centres.
            raw_map_data = map_data
            try:
                prompt_map_data = normalize_map_data(raw_map_data, clamp_rooms=False)
            except Exception:
                prompt_map_data = raw_map_data
            try:
                map_data = normalize_map_data(map_data)
            except MapReferenceError as exc:
                self.last_validation = self._record_validation(
                    None, width, height, depth, outcome="invalid_refs",
                    errors=[str(exc)],
                )
                self._log_rejection(str(exc), width, height, depth)
                return None, False

            # Create MapBuilder from parsed data
            builder = MapBuilder.from_map_data(map_data)

            # Validate the generated map, then repair small model mistakes
            # (entity off the floor, an unconnected room) before rejecting.
            # Repair call site (mosan: p_my132dca_137915).
            validation = builder.validate_map()
            first_valid = bool(validation["valid"])
            initial_errors = list(validation["errors"])
            repaired = False
            if not first_valid:
                validation = builder.repair_map()
                repaired = True
            self.last_validation = map_validation_record(
                map_data, width, height, depth, initial_errors,
                validation["errors"], first_valid, repaired,
                prompt_data=prompt_map_data,
            )
            builder._design_validation = self.last_validation
            if not validation["valid"]:
                self._log_rejection(
                    "; ".join(validation["errors"]), width, height, depth,
                    validation=validation,
                )
                return None, False

            return builder, True

        except Exception as exc:
            self.last_validation = self._record_validation(
                None, width, height, depth, outcome="error",
                errors=[f"map build failed: {exc}"],
            )
            self._log_rejection(
                f"map build failed: {exc}", width, height, depth
            )
            return None, False

    @staticmethod
    def _record_validation(map_data: Any, width: int, height: int, depth: int,
                           outcome: str, errors: List[str]) -> Dict[str, Any]:
        """Small non-validatable record (parse error or exception)."""
        return {
            "checked": True,
            "outcome": outcome,
            "first_valid": False,
            "repaired": False,
            "final_valid": False,
            "errors": list(errors)[:10],
            "error_kinds": [outcome],
            "after_repair_errors": [],
            "prompt_checks": check_map_data(map_data, width, height),
            "width": width,
            "height": height,
            "depth": depth,
            "rooms": 0,
            "corridors": 0,
            "stairs": 0,
            "entities": 0,
        }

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
            try:
                map_data = normalize_map_data(map_data)
            except MapReferenceError as exc:
                self.last_validation = self._record_validation(
                    map_data, response.get("width", 0), response.get("height", 0),
                    response.get("depth", 0), outcome="invalid_refs",
                    errors=[str(exc)],
                )
                self._log_rejection(
                    str(exc), response.get("width", 0),
                    response.get("height", 0), response.get("depth", 0),
                )
                return None
            builder = MapBuilder.from_map_data(map_data)
            width = response.get("width", getattr(builder, "width", None))
            height = response.get("height", getattr(builder, "height", None))
            depth = response.get("depth", 0)
            validation = builder.validate_map()
            first_valid = bool(validation["valid"])
            initial_errors = list(validation["errors"])
            repaired = False
            if not first_valid:
                validation = builder.repair_map()
                repaired = True
            self.last_validation = map_validation_record(
                map_data, width, height, depth, initial_errors,
                validation["errors"], first_valid, repaired,
            )
            raw_validation = response.get("design_validation")
            if (isinstance(raw_validation, dict)
                    and isinstance(raw_validation.get("prompt_checks"), dict)):
                # Keep the raw model prompt check from generate_map (the
                # normalized map has rooms clamped inside the map).
                self.last_validation["prompt_checks"] = raw_validation["prompt_checks"]
            builder._design_validation = self.last_validation
            if not validation["valid"]:
                self._log_rejection(
                    "; ".join(validation["errors"]),
                    builder.width, builder.height, depth,
                    validation=validation,
                )
                return None
            return builder
        except Exception as exc:
            self.last_validation = self._record_validation(
                None, 0, 0, 0, outcome="error", errors=[f"map build failed: {exc}"],
            )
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
