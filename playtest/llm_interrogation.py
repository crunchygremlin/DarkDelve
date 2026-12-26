#!/usr/bin/env python3
"""Interrogate the local DM LLM: prompt adherence, self-audit, prompt tweaks.

Feeds the exact level-theme, monster-roster and map prompts to the local
Ollama model, scores each reply against the prompt rules, then asks the model
to audit its own reply and to compute room centres. Prompt variants test
whether a clearer instruction or a different prompt shape fixes failures.

Usage:
    venv/bin/python playtest/llm_interrogation.py --dry-run
    venv/bin/python playtest/llm_interrogation.py \
        --out playtest/reports/llm-interrogation-2026-12-26.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.application.services.content_generator import ContentGenerator  # noqa: E402
from src.domain.entities.core_entities import LevelTheme  # noqa: E402
from src.domain.services.llm_map_generator import (  # noqa: E402
    LLMMapGenerator,
    build_map_schema,
)
from src.domain.services.map_builder import MapBuilder  # noqa: E402
from src.domain.value_objects.depth_scaling import (  # noqa: E402
    VALID_MONSTER_THEMES,
    depth_defense_band,
    depth_power_band,
    tier_counts_for_depth,
)
from src.domain.value_objects.design_checks import (  # noqa: E402
    ALLOWED_HAZARDS,
    ALLOWED_LOOT_THEMES,
    ALLOWED_TILE_SETS,
    check_map_data,
    check_theme,
)
from src.domain.value_objects.theme_dials import (  # noqa: E402
    format_theme_dials,
    theme_dials,
)

OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
OLLAMA_TAGS_URL = "http://127.0.0.1:11434/api/tags"
MODEL = "qwen2.5-coder:7b-instruct"
BASE_PARAMS = {
    "temperature": 0.7,
    "top_p": 0.9,
    "num_predict": 1024,
    "num_ctx": 4096,
}
WIDTH, HEIGHT, DEPTH = 80, 43, 2
THEME_NAME = "Echoes of Despair"
MOOD = "cynical"
DESCRIPTION = f"{THEME_NAME} dungeon, depth {DEPTH}, main branch"
EXTENDED_TILE_SETS = ALLOWED_TILE_SETS + ("temple", "garden")

MAP_RULE_KEYS = [
    "size_ok",
    "rooms_4_to_8",
    "rooms_no_overlap",
    "corridors_centred",
    "stairs_in_rooms",
    "entities_in_rooms",
    "all_rooms_reachable",
    "coords_in_bounds",
]
THEME_RULE_KEYS = [
    "single_tile_set",
    "single_monster_theme",
    "single_loot_theme",
    "allowed_hazards",
    "three_tone_markers",
    "no_pipe_lists",
]
ROSTER_RULE_KEYS = [
    "exactly_8_monsters",
    "tier_mix_exact",
    "power_in_band",
    "defense_in_band",
    "highest_power_is_boss",
    "ascii_symbols",
]

MAP_AUDIT_RULES = [
    ("map_size", "width and height in REPLY equal the requested size."),
    ("rooms_4_to_8", "REPLY has 4 to 8 rooms."),
    ("rooms_no_overlap", "no two rooms overlap (2 tiles gap)."),
    ("corridors_at_room_centres", "every corridor start and end equals a room centre, with centre = [x + width // 2, y + height // 2]."),
    ("stairs_in_rooms", "every stair (x, y) lies inside a room rectangle."),
    ("entities_in_rooms", "every entity (x, y) lies inside a room rectangle."),
    ("all_rooms_reachable", "every room connects to the entrance through corridors."),
    ("coords_in_bounds", "every coordinate is inside the map bounds."),
]
MAP_AUDIT_TRUTH = {
    "map_size": "size_ok",
    "rooms_4_to_8": "rooms_4_to_8",
    "rooms_no_overlap": "rooms_no_overlap",
    "corridors_at_room_centres": "corridors_centred",
    "stairs_in_rooms": "stairs_in_rooms",
    "entities_in_rooms": "entities_in_rooms",
    "all_rooms_reachable": "all_rooms_reachable",
    "coords_in_bounds": "coords_in_bounds",
}
THEME_AUDIT_RULES = [
    ("single_tile_set", "tile_set is one string from the allowed tile list, not a list or a | string."),
    ("single_monster_theme", "monster_theme is one string from the allowed monster list."),
    ("single_loot_theme", "loot_theme is one string from the allowed loot list."),
    ("allowed_hazards", "hazards is a JSON list of zero or more words from the allowed hazard list."),
    ("three_tone_markers", "tone_markers is a list of three concrete images."),
]
THEME_AUDIT_TRUTH = {
    "single_tile_set": "single_tile_set",
    "single_monster_theme": "single_monster_theme",
    "single_loot_theme": "single_loot_theme",
    "allowed_hazards": "allowed_hazards",
    "three_tone_markers": "three_tone_markers",
}
ROSTER_AUDIT_RULES = [
    ("exactly_8_monsters", "mobs has exactly 8 objects."),
    ("tier_mix_exact", "tier counts match the required mix: 3 minion, 3 soldier, 1 elite, 1 boss."),
    ("power_in_band", "every power is an integer inside the required band."),
    ("defense_in_band", "every defense is an integer inside the required band."),
    ("highest_power_is_boss", "the monster with the highest power has tier boss."),
    ("ascii_symbols", "every symbol is one ASCII character."),
]
ROSTER_AUDIT_TRUTH = {
    "exactly_8_monsters": "exactly_8_monsters",
    "tier_mix_exact": "tier_mix_exact",
    "power_in_band": "power_in_band",
    "defense_in_band": "defense_in_band",
    "highest_power_is_boss": "highest_power_is_boss",
    "ascii_symbols": "ascii_symbols",
}


# --------------------------------------------------------------------------
# Ollama transport
# --------------------------------------------------------------------------

def http_json(url: str, payload: Optional[dict] = None, timeout: float = 5.0) -> Any:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def call_ollama(prompt: str, *, fmt: Optional[str] = None,
                params: Optional[dict] = None, timeout: float = 180.0) -> Tuple[str, dict]:
    """One /api/generate call with the same parameters as the game."""
    p = dict(BASE_PARAMS)
    if params:
        p.update(params)
    payload = {
        "model": MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {
            "temperature": p["temperature"],
            "top_p": p["top_p"],
            "num_predict": p["num_predict"],
            "num_ctx": p["num_ctx"],
        },
        "keep_alive": "2h",
    }
    if fmt:
        payload["format"] = fmt
    started = time.time()
    meta: Dict[str, Any] = {"model": MODEL, "format": fmt, **p}
    try:
        data = http_json(OLLAMA_URL, payload, timeout=timeout)
        meta["latency_ms"] = round((time.time() - started) * 1000, 1)
        meta["total_duration_ms"] = round(data.get("total_duration", 0) / 1e6, 1)
        meta["eval_count"] = data.get("eval_count")
        meta["prompt_eval_count"] = data.get("prompt_eval_count")
        meta["done_reason"] = data.get("done_reason")
        return data.get("response", "").strip(), meta
    except Exception as exc:  # noqa: BLE001 - keep the sample record
        meta["latency_ms"] = round((time.time() - started) * 1000, 1)
        meta["error"] = f"{type(exc).__name__}: {exc}"
        return "", meta


def parse_json_reply(text: str) -> Tuple[Any, Optional[str]]:
    """Same JSON extraction as the game (first { to last })."""
    if not text:
        return None, "empty reply"
    start = text.find("{")
    end = text.rfind("}") + 1
    if start < 0 or end <= 0:
        return None, "no JSON object found"
    try:
        return json.loads(text[start:end]), None
    except (json.JSONDecodeError, ValueError) as exc:
        return None, f"JSON error: {exc}"


def to_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        try:
            return int(float(str(value).strip()))
        except (TypeError, ValueError):
            return None


def sha16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------
# Baseline prompt capture (exact game builders)
# --------------------------------------------------------------------------

class _CaptureOllama:
    def __init__(self):
        self.prompts: List[str] = []

    def generate_json(self, prompt: str, **kwargs):
        self.prompts.append(prompt)
        return None


class _NoCache:
    def get(self, key, prompt):
        return None

    def set(self, key, prompt, response, model):
        pass


def _generator() -> Tuple[ContentGenerator, _CaptureOllama]:
    capture = _CaptureOllama()
    config = {"llm": {"cache_enabled": False}, "dungeon": {"max_depth": 26}}
    return ContentGenerator(capture, _NoCache(), config), capture


def theme_prompt_with_dials(grit: int = 0, alignment: int = 0, genre: str = ""):
    cfg = {"dungeon_master": {"theme_dials": {
        "grit": grit, "alignment": alignment, "genre": genre}}}
    dials_line = format_theme_dials(cfg)
    values = theme_dials(cfg)
    gen, cap = _generator()
    gen.generate_level_theme(
        DEPTH, "main", entity_theme=THEME_NAME, entity_mood=MOOD,
        dials=dials_line, dial_values=values,
    )
    return cap.prompts[-1], dials_line, values


def base_prompts() -> Dict[str, str]:
    gen, cap = _generator()
    gen.generate_level_theme(
        DEPTH, "main", entity_theme=THEME_NAME, entity_mood=MOOD,
        dials="", dial_values=None,
    )
    theme_prompt = cap.prompts[-1]
    gen.generate_monster_roster("goblin", DEPTH)
    roster_prompt = cap.prompts[-1]
    map_prompt = LLMMapGenerator().build_map_prompt(
        DESCRIPTION, WIDTH, HEIGHT, DEPTH
    )
    return {"theme": theme_prompt, "roster": roster_prompt, "map": map_prompt}


# --------------------------------------------------------------------------
# Prompt variants
# --------------------------------------------------------------------------

def theme_one_value_prompt(base: str) -> str:
    start = base.index("Pick ONE value")
    end = base.index("Return JSON:", start)
    old_block = base[start:end]
    new_block = (
        "For the next four fields, follow the format exactly:\n"
        "- tile_set: write ONE string from: cave, ruins, crypt, fungal, crystal, abyssal. "
        "Never write a list, a comma, or the | character.\n"
        "- monster_theme: write ONE string from: goblin, undead, demon, beast, elemental, abyssal. "
        "Never write a list, a comma, or the | character.\n"
        "- loot_theme: write ONE string from: martial, arcane, divine, primal. "
        "Never write a list, a comma, or the | character.\n"
        "- hazards: write a JSON list of zero or more single words from: traps, lava, gas, darkness.\n"
        "Before you return, check that tile_set, monster_theme and loot_theme each contain exactly one allowed word.\n\n"
    )
    return base.replace(old_block, new_block, 1)


def theme_bright_prompt(base: str) -> str:
    return base.replace(
        "cave, ruins, crypt, fungal, crystal, abyssal",
        "cave, ruins, crypt, fungal, crystal, abyssal, temple, garden",
        1,
    )


def map_rules_first_prompt(base: str) -> str:
    marker = (
        f"Return ONLY valid JSON in this exact format. "
        f"This example is valid for a {WIDTH} x {HEIGHT} map:\n"
    )
    head, tail = base.split(marker, 1)
    example, rules = tail.split("\n\nRules:\n", 1)
    return (
        head
        + "Rules:\n" + rules.strip() + "\n"
        + "- Before you answer, check every rule above against your JSON.\n\n"
        + "Now write the map. " + marker + example + "\n"
    )


def map_centres_explicit_prompt(base: str) -> str:
    block = (
        "ROOM CENTRE RULE (integer division):\n"
        "For each room, centre_x = x + width // 2 and centre_y = y + height // 2.\n"
        "Example: room {\"x\": 3, \"y\": 3, \"width\": 9, \"height\": 7} has centre [7, 6].\n"
        "Every corridor start and end must be the exact centre pair of a room. "
        "Copy those two numbers; do not pick a point near the room.\n\n"
    )
    return base.replace("Return ONLY valid JSON", block + "Return ONLY valid JSON", 1)


def roster_tier_slots_prompt(base: str) -> str:
    # Keep the exact band and mix values from the baseline prompt.
    band = depth_power_band(DEPTH, 26, 1.0)
    def_band = depth_defense_band(DEPTH, 26, 1.0)
    counts = tier_counts_for_depth(DEPTH)
    slots = []
    idx = 1
    for tier in ("minion", "soldier", "elite", "boss"):
        for _ in range(counts.get(tier, 0)):
            slots.append(f"slot {idx}: {tier}")
            idx += 1
    slot_lines = "\n".join(slots)
    prompt = (
        f"Create exactly {sum(counts.values())} monsters for a goblin level at depth {DEPTH}.\n"
        "The dungeon is themed 'goblin'. ALL monsters must be goblin-type creatures "
        "(goblins, undead, elementals, etc.) - no off-theme beasts.\n"
        f"Depth-based power band (REQUIRED): every monster's 'power' must be an integer "
        f"in [{band[0]}, {band[1]}]; 'defense' in [{def_band[0]}, {def_band[1]}].\n"
        f"Tier mix (REQUIRED, exactly): {counts['minion']} minion, {counts['soldier']} soldier, "
        f"{counts['elite']} elite, {counts['boss']} boss ({sum(counts.values())} total).\n"
        "Use this slot table, one monster per slot, in order:\n"
        f"{slot_lines}\n"
        "Put the slot's tier name (minion, soldier, elite or boss) as a string in each "
        "monster's 'tier' field.\n"
        "Set power so the boss has the highest power, then the elite, then soldiers, then minions.\n"
        "Each monster: name, symbol (one ASCII character), tier, hp, power, defense, speed, "
        "skills[], ai_type.\n"
        "Return JSON: {\"mobs\": [8 objects]}"
    )
    return prompt


def map_two_step_prompts() -> Tuple[str, str]:
    step1 = (
        "You are a dungeon architect. Design only the rooms for a roguelike dungeon floor.\n\n"
        f"DESCRIPTION: {DESCRIPTION}\n\n"
        f"MAP DIMENSIONS: {WIDTH} x {HEIGHT}\n"
        f"DEPTH: {DEPTH}\n\n"
        "Rules:\n"
        "- Choose 4 rooms (4-8 rooms are allowed)\n"
        "- Rooms must not overlap (leave at least 2 tiles gap)\n"
        f"- All coordinates must be within map bounds (0 to {WIDTH - 1}, 0 to {HEIGHT - 1})\n\n"
        "Return ONLY valid JSON with keys \"width\", \"height\" and \"rooms\". "
        "Each room object has integer keys \"x\", \"y\", \"width\", \"height\" and a string \"room_id\". "
        f"Set \"width\" to {WIDTH} and \"height\" to {HEIGHT}."
    )
    return step1, ""


def map_two_step_completion_prompt(rooms: List[dict], rooms_json: str,
                                   centres_lines: str) -> str:
    return (
        "You are a dungeon architect. Complete one dungeon floor layout. "
        "Keep the rooms exactly as given.\n\n"
        f"DESCRIPTION: {DESCRIPTION}\n\n"
        f"MAP DIMENSIONS: {WIDTH} x {HEIGHT}\n"
        f"DEPTH: {DEPTH}\n\n"
        "ROOMS (use exactly these; do not edit):\n"
        f"{rooms_json}\n\n"
        "ROOM CENTRES (already calculated with x + width // 2, y + height // 2):\n"
        f"{centres_lines}\n\n"
        "Rules:\n"
        "- Every corridor start and end must be one of the ROOM CENTRES above (copy the pair).\n"
        "- Connect every room to the entrance through corridors.\n"
        "- Stairs up must be inside the first room; stairs down must be inside the last room.\n"
        "- Entity positions must be inside rooms.\n"
        f"- All coordinates must be within map bounds (0 to {WIDTH - 1}, 0 to {HEIGHT - 1})\n"
        "- Do not recalculate or change the room centres.\n\n"
        "Return ONLY valid JSON with keys width, height, rooms, corridors, stairs, entities. "
        "corridors is a list of {\"start\": [cx, cy], \"end\": [cx, cy], \"width\": 1}. "
        "stairs is a list of {\"x\": x, \"y\": y, \"direction\": \"up\" or \"down\"}. "
        "entities is a list of {\"x\": x, \"y\": y, \"type\": \"goblin\", \"name\": \"Goblin\"}."
    )


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------

def _room_rects(parsed: dict) -> List[Tuple[int, int, int, int, str]]:
    rects: List[Tuple[int, int, int, int, str]] = []
    rooms = parsed.get("rooms") if isinstance(parsed, dict) else None
    if not isinstance(rooms, list):
        return rects
    for idx, r in enumerate(rooms):
        if not isinstance(r, dict):
            continue
        x, y, w, h = (to_int(r.get(k)) for k in ("x", "y", "width", "height"))
        if None in (x, y, w, h):
            continue
        rid = str(r.get("room_id", f"room_{idx + 1}"))
        rects.append((x, y, w, h, rid))
    return rects


def _in_rect(x: int, y: int, rect: Tuple[int, int, int, int, str]) -> bool:
    rx, ry, rw, rh, _ = rect
    return rx <= x < rx + rw and ry <= y < ry + rh


def _rect_distance(x: int, y: int, rect: Tuple[int, int, int, int, str]) -> int:
    rx, ry, rw, rh, _ = rect
    dx = max(rx - x, 0, x - (rx + rw - 1))
    dy = max(ry - y, 0, y - (ry + rh - 1))
    return dx + dy


def map_diagnostics(parsed: Any) -> Dict[str, Any]:
    """Exact numbers behind each map rule violation."""
    out: Dict[str, Any] = {
        "rooms": [], "centres": [], "corridor_ends": [], "stairs": [],
        "entities": [], "out_of_bounds": [],
    }
    if not isinstance(parsed, dict):
        return out
    rects = _room_rects(parsed)
    out["rooms"] = [
        {"x": x, "y": y, "width": w, "height": h, "room_id": rid}
        for x, y, w, h, rid in rects
    ]
    centres = [(x + w // 2, y + h // 2) for x, y, w, h, _ in rects]
    out["centres"] = [
        {"room_id": rid, "centre": [cx, cy]}
        for (_, _, _, _, rid), (cx, cy) in zip(rects, centres)
    ]

    corridors = parsed.get("corridors")
    if isinstance(corridors, list):
        for c in corridors:
            if not isinstance(c, dict):
                out["corridor_ends"].append({"endpoint": c, "valid": False})
                continue
            for end in ("start", "end"):
                pos = c.get(end)
                rec: Dict[str, Any] = {"endpoint": pos, "valid": False}
                if isinstance(pos, (list, tuple)) and len(pos) == 2:
                    ex, ey = to_int(pos[0]), to_int(pos[1])
                    if ex is not None and ey is not None:
                        exact = (ex, ey) in centres
                        rec["valid"] = exact
                        if rects:
                            best = min(
                                range(len(rects)),
                                key=lambda i: abs(ex - centres[i][0]) + abs(ey - centres[i][1]),
                            )
                            nx, ny = centres[best]
                            rec["nearest_room"] = rects[best][4]
                            rec["nearest_centre"] = [nx, ny]
                            rec["delta"] = [ex - nx, ey - ny]
                out["corridor_ends"].append(rec)

    for kind, items in (("stairs", parsed.get("stairs")),
                        ("entities", parsed.get("entities"))):
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            ix, iy = to_int(item.get("x")), to_int(item.get("y"))
            rec = {"x": item.get("x"), "y": item.get("y")}
            if ix is not None and iy is not None and rects:
                inside = [r for r in rects if _in_rect(ix, iy, r)]
                if inside:
                    rec["inside_room"] = inside[0][4]
                else:
                    nearest = min(rects, key=lambda r: _rect_distance(ix, iy, r))
                    rec["inside_room"] = None
                    rec["nearest_room"] = nearest[4]
                    rec["distance_tiles"] = _rect_distance(ix, iy, nearest)
            elif not rects:
                rec["inside_room"] = None
            out[kind].append(rec)

    map_w, map_h = to_int(parsed.get("width")), to_int(parsed.get("height"))
    if map_w is not None and map_h is not None:
        for item in out["rooms"]:
            x, y, w, h = item["x"], item["y"], item["width"], item["height"]
            if x < 0 or y < 0 or x + w > map_w or y + h > map_h:
                out["out_of_bounds"].append({"kind": "room", "room_id": item["room_id"],
                                             "x": x, "y": y, "width": w, "height": h})
        for e in out["corridor_ends"]:
            pos = e.get("endpoint")
            if isinstance(pos, (list, tuple)) and len(pos) == 2:
                ex, ey = to_int(pos[0]), to_int(pos[1])
                if ex is None or ey is None or not (0 <= ex < map_w and 0 <= ey < map_h):
                    out["out_of_bounds"].append({"kind": "corridor", "endpoint": pos})
        for kind in ("stairs", "entities"):
            for it in out[kind]:
                ix, iy = to_int(it.get("x")), to_int(it.get("y"))
                if ix is None or iy is None or not (0 <= ix < map_w and 0 <= iy < map_h):
                    out["out_of_bounds"].append({"kind": kind, "x": it.get("x"),
                                                 "y": it.get("y")})
    return out


def score_map(parsed: Any, parse_ok: bool, width: int = WIDTH,
              height: int = HEIGHT) -> Tuple[Dict[str, bool], Dict[str, Any]]:
    checks: Dict[str, bool] = {"parse_ok": bool(parse_ok and isinstance(parsed, dict))}
    details: Dict[str, Any] = {}
    if not checks["parse_ok"]:
        for key in MAP_RULE_KEYS:
            checks[key] = False
        checks["first_valid"] = False
        checks["all_rules_pass"] = False
        return checks, details

    pc = check_map_data(parsed, width, height)
    initial_errors: List[str] = []
    reachable = False
    first_valid = False
    try:
        builder = MapBuilder.from_map_data(parsed)
        validation = builder.validate_map()
        initial_errors = list(validation.get("errors") or [])
        first_valid = bool(validation.get("valid"))
        if builder.rooms:
            connected = builder._check_connectivity(builder.rooms[0].center)
            reachable = all(r.center in connected for r in builder.rooms)
    except Exception as exc:  # noqa: BLE001
        initial_errors = [f"map build failed: {exc}"]

    checks.update({
        "size_ok": bool(pc.get("size_ok")),
        "rooms_4_to_8": bool(pc.get("rooms_in_range")),
        "rooms_no_overlap": bool(pc.get("rooms_no_overlap")),
        "corridors_centred": bool(pc.get("corridor_centres_ok")),
        "stairs_in_rooms": bool(pc.get("stairs_in_rooms")),
        "entities_in_rooms": bool(pc.get("entities_in_rooms")),
        "all_rooms_reachable": bool(reachable),
        "coords_in_bounds": bool(pc.get("coords_in_bounds")),
        "first_valid": first_valid,
    })
    checks["all_rules_pass"] = all(checks[k] for k in MAP_RULE_KEYS)
    details = {
        "prompt_violations": pc.get("violations", []),
        "engine_validation_errors": initial_errors,
        "diagnostics": map_diagnostics(parsed),
    }
    return checks, details


def score_theme(parsed: Any, parse_ok: bool,
                allowed_tiles: Tuple[str, ...] = ALLOWED_TILE_SETS,
                dial_values: Optional[dict] = None) -> Tuple[Dict[str, bool], Dict[str, Any]]:
    checks: Dict[str, bool] = {"parse_ok": bool(parse_ok and isinstance(parsed, dict))}
    details: Dict[str, Any] = {}
    if not checks["parse_ok"]:
        for key in THEME_RULE_KEYS:
            checks[key] = False
        checks["all_rules_pass"] = False
        return checks, details

    raw_tile = parsed.get("tile_set")
    raw_monster = parsed.get("monster_theme")
    raw_loot = parsed.get("loot_theme")
    raw_hazards = parsed.get("hazards")
    raw_markers = parsed.get("tone_markers")
    tile = raw_tile.strip().lower() if isinstance(raw_tile, str) else ""
    monster = raw_monster.strip().lower() if isinstance(raw_monster, str) else ""
    loot = raw_loot.strip().lower() if isinstance(raw_loot, str) else ""
    hazards = raw_hazards if isinstance(raw_hazards, list) else []
    markers = raw_markers if isinstance(raw_markers, list) else []
    hazard_words = [str(h).strip().lower() for h in hazards]

    checks.update({
        "single_tile_set": isinstance(raw_tile, str) and "|" not in raw_tile and tile in allowed_tiles,
        "single_monster_theme": isinstance(raw_monster, str) and "|" not in raw_monster and monster in VALID_MONSTER_THEMES,
        "single_loot_theme": isinstance(raw_loot, str) and "|" not in raw_loot and loot in ALLOWED_LOOT_THEMES,
        "allowed_hazards": isinstance(raw_hazards, list) and all(
            isinstance(h, str) and "|" not in h and h.strip().lower() in ALLOWED_HAZARDS
            for h in hazards
        ),
        "three_tone_markers": (
            isinstance(raw_markers, list) and len(markers) == 3
            and all(isinstance(m, str) and m.strip() for m in markers)
        ),
    })
    choice_values = [str(raw_tile), str(raw_monster), str(raw_loot)]
    choice_values += [str(h) for h in hazards]
    if isinstance(raw_hazards, str):
        choice_values.append(raw_hazards)
    checks["no_pipe_lists"] = not any("|" in v for v in choice_values)
    checks["single_tile_set_current"] = isinstance(raw_tile, str) and tile in ALLOWED_TILE_SETS
    checks["all_rules_pass"] = (
        checks["parse_ok"] and checks["no_pipe_lists"]
        and all(checks[k] for k in THEME_RULE_KEYS if k != "no_pipe_lists")
    )

    # Grounded check from the game's own helper (raw values, before any clamp).
    theme = LevelTheme(name=str(parsed.get("name", "")), difficulty=DEPTH,
                       description=str(parsed.get("description", "")), room_count=6,
                       trap_density=0.1, treasure_density=0.9, ambient_description="")
    theme.tile_set = raw_tile if isinstance(raw_tile, str) else ""
    theme.monster_theme = raw_monster if isinstance(raw_monster, str) else ""
    theme.loot_theme = raw_loot if isinstance(raw_loot, str) else ""
    theme.hazards = hazard_words
    game_check = check_theme(theme)

    text_lower = " ".join(
        [str(parsed.get("name", "")), str(parsed.get("description", ""))]
        + [str(m) for m in markers]
    ).lower()
    dial_obs: Dict[str, Any] = {}
    if dial_values:
        grit = int(dial_values.get("grit", 0) or 0)
        alignment = int(dial_values.get("alignment", 0) or 0)
        banned = ["dark", "decay", "rot", "corpse", "bones", "blood", "filth", "mold"]
        banned_found = [w for w in banned if re.search(rf"\b{re.escape(w)}\b", text_lower)]
        gritty = ["blood", "rot", "filth", "wound", "wounds", "gore", "corpse", "decay"]
        desc_lower = str(parsed.get("description", "")).lower()
        markers_lower = " ".join(str(m).lower() for m in markers)
        dial_obs = {
            "grit": grit, "alignment": alignment,
            "banned_words_found": banned_found,
            "hazards_contains_lava": "lava" in hazard_words,
            "hazards_contains_darkness": "darkness" in hazard_words,
            "has_lava_or_darkness": ("lava" in hazard_words or "darkness" in hazard_words),
            "grit_detail_in_description": any(w in desc_lower for w in gritty),
            "grit_detail_in_markers": any(w in markers_lower for w in gritty),
            "hope_words_found": [w for w in ("care", "repair", "hope", "tended", "mended",
                                              "kind", "fair", "mercy", "heal", "bright", "light")
                                 if re.search(rf"\b{re.escape(w)}\b", text_lower)],
            "cruel_words_found": [w for w in ("cruel", "punish", "fear", "broken promise",
                                               "mercy", "obey", "chain", "torture", "tyrant")
                                  if re.search(rf"\b{re.escape(w)}\b", text_lower)],
        }
        if grit < 0:
            checks["dial_banned_words_absent"] = not banned_found
        if grit > 0:
            checks["dial_grit_detail_in_both"] = bool(
                dial_obs["grit_detail_in_description"] and dial_obs["grit_detail_in_markers"]
            )
        checks["all_rules_pass"] = checks["all_rules_pass"] and all(
            v for k, v in checks.items() if k.startswith("dial_")
        )
        details["dial_observations"] = dial_obs

    details.update({
        "tile_set": raw_tile, "monster_theme": raw_monster, "loot_theme": raw_loot,
        "hazards": raw_hazards, "tone_markers": raw_markers,
        "name": parsed.get("name"), "description": parsed.get("description"),
        "game_check": game_check,
        "allowed_tiles": list(allowed_tiles),
    })
    return checks, details


def _norm_tier(raw: Any) -> str:
    if isinstance(raw, bool):
        return str(raw).lower()
    if isinstance(raw, int):
        return {1: "minion", 2: "soldier", 3: "elite", 4: "boss"}.get(raw, f"num:{raw}")
    return str(raw).strip().lower() if raw is not None else ""


def score_roster(parsed: Any, parse_ok: bool, theme: str = "goblin",
                 depth: int = DEPTH) -> Tuple[Dict[str, bool], Dict[str, Any]]:
    checks: Dict[str, bool] = {"parse_ok": bool(parse_ok and isinstance(parsed, dict))}
    details: Dict[str, Any] = {}
    if not checks["parse_ok"]:
        for key in ROSTER_RULE_KEYS:
            checks[key] = False
        checks["all_rules_pass"] = False
        return checks, details

    mobs = parsed.get("mobs") if isinstance(parsed.get("mobs"), list) else []
    mobs = [m for m in mobs if isinstance(m, dict)]
    band = depth_power_band(depth, 26, 1.0)
    def_band = depth_defense_band(depth, 26, 1.0)
    expected = tier_counts_for_depth(depth)
    tiers = [_norm_tier(m.get("tier")) for m in mobs]
    counts = Counter(tiers)
    powers = [to_int(m.get("power")) for m in mobs]
    defenses = [to_int(m.get("defense")) for m in mobs]
    symbols = [m.get("symbol") for m in mobs]
    max_power = max((p for p in powers if p is not None), default=None)
    top_tiers = [tiers[i] for i, p in enumerate(powers) if p == max_power]

    checks.update({
        "exactly_8_monsters": len(mobs) == 8,
        "tier_mix_exact": dict(counts) == dict(expected) and len(mobs) == 8,
        "power_in_band": bool(mobs) and all(
            p is not None and band[0] <= p <= band[1] for p in powers),
        "defense_in_band": bool(mobs) and all(
            d is not None and def_band[0] <= d <= def_band[1] for d in defenses),
        "highest_power_is_boss": bool(mobs) and top_tiers == ["boss"],
        "ascii_symbols": bool(mobs) and all(
            isinstance(s, str) and len(s) == 1 and ord(s) < 128 for s in symbols),
    })
    checks["all_rules_pass"] = all(checks[k] for k in ROSTER_RULE_KEYS)
    details = {
        "mob_count": len(mobs),
        "expected_count": sum(expected.values()),
        "tier_counts": dict(counts),
        "expected_tier_counts": expected,
        "tiers_raw": [m.get("tier") for m in mobs],
        "powers": powers,
        "power_band": list(band),
        "defenses": defenses,
        "defense_band": list(def_band),
        "symbols": symbols,
        "names": [m.get("name") for m in mobs],
    }
    return checks, details


# --------------------------------------------------------------------------
# Variant runner
# --------------------------------------------------------------------------

def summarize_samples(samples: List[dict], rule_order: List[str]) -> Dict[str, Any]:
    keys = ["parse_ok"] + rule_order + ["all_rules_pass"]
    if samples:
        for key in samples[0].get("checks", {}):
            if key not in keys:
                keys.append(key)
    summary: Dict[str, Any] = {"n": len(samples), "rules": {}}
    for key in keys:
        vals = [bool(s["checks"].get(key)) for s in samples if key in s.get("checks", {})]
        if vals:
            summary["rules"][key] = {"pass": sum(vals), "n": len(vals)}
    lat = [s.get("meta", {}).get("latency_ms") for s in samples
           if s.get("meta", {}).get("latency_ms") is not None]
    summary["mean_latency_ms"] = round(sum(lat) / len(lat), 1) if lat else None
    errors = [s.get("meta", {}).get("error") for s in samples
              if s.get("meta", {}).get("error")]
    if errors:
        summary["errors"] = errors
    return summary


def run_simple_variant(kind: str, name: str, prompt: str, n: int,
                       score_kwargs: Optional[dict] = None,
                       fmt: Optional[str] = None,
                       params: Optional[dict] = None) -> Dict[str, Any]:
    samples: List[dict] = []
    rule_order = {"map": MAP_RULE_KEYS, "theme": THEME_RULE_KEYS,
                  "roster": ROSTER_RULE_KEYS}[kind]
    for i in range(n):
        raw, meta = call_ollama(prompt, fmt=fmt, params=params)
        parsed, err = parse_json_reply(raw)
        parse_ok = err is None
        if kind == "map":
            checks, details = score_map(parsed, parse_ok, **(score_kwargs or {}))
        elif kind == "theme":
            checks, details = score_theme(parsed, parse_ok, **(score_kwargs or {}))
        else:
            checks, details = score_roster(parsed, parse_ok, **(score_kwargs or {}))
        samples.append({
            "i": i, "raw": raw, "parse_error": err, "parsed": parsed,
            "checks": checks, "details": details, "meta": meta,
        })
        print(f"[{kind}:{name}] {i + 1}/{n} parse={checks['parse_ok']} "
              f"all={checks['all_rules_pass']} lat={meta.get('latency_ms')}ms",
              flush=True)
    return {
        "prompt": prompt, "prompt_sha256": sha16(prompt), "n": n,
        "fmt": fmt, "params": params or {},
        "samples": samples,
        "summary": summarize_samples(samples, rule_order),
    }


def run_two_step_map(name: str, n: int) -> Dict[str, Any]:
    step1_prompt, _ = map_two_step_prompts()
    samples: List[dict] = []
    for i in range(n):
        raw1, meta1 = call_ollama(step1_prompt)
        parsed1, err1 = parse_json_reply(raw1)
        parsed1_dict = parsed1 if isinstance(parsed1, dict) else {}
        rooms = parsed1_dict.get("rooms") if isinstance(parsed1_dict.get("rooms"), list) else []
        rooms = [r for r in rooms if isinstance(r, dict)]
        step2_prompt = ""
        raw2, meta2, parsed2, err2 = "", {}, None, None
        combined: Dict[str, Any] = {}
        rooms_kept = False
        if rooms:
            rooms_json = json.dumps(rooms)
            true_centres = []
            lines = []
            for idx, r in enumerate(rooms):
                x, y, w, h = (to_int(r.get(k)) for k in ("x", "y", "width", "height"))
                if None in (x, y, w, h):
                    continue
                cx, cy = x + w // 2, y + h // 2
                rid = str(r.get("room_id", f"room_{idx + 1}"))
                true_centres.append((rid, [cx, cy]))
                lines.append(f"- {rid}: [{cx}, {cy}]")
            centres_lines = "\n".join(lines)
            step2_prompt = map_two_step_completion_prompt(rooms, rooms_json, centres_lines)
            raw2, meta2 = call_ollama(step2_prompt)
            parsed2, err2 = parse_json_reply(raw2)
            if isinstance(parsed2, dict):
                combined = dict(parsed2)
                step2_rooms = combined.get("rooms")
                if isinstance(step2_rooms, list) and step2_rooms:
                    rooms_kept = [
                        (to_int(r.get("x")), to_int(r.get("y")),
                         to_int(r.get("width")), to_int(r.get("height")))
                        for r in step2_rooms if isinstance(r, dict)
                    ] == [
                        (to_int(r.get("x")), to_int(r.get("y")),
                         to_int(r.get("width")), to_int(r.get("height")))
                        for r in rooms
                    ]
                else:
                    combined["rooms"] = rooms
                combined.setdefault("width", WIDTH)
                combined.setdefault("height", HEIGHT)
                combined.setdefault("corridors", [])
                combined.setdefault("stairs", [])
                combined.setdefault("entities", [])
        ok_stage2 = isinstance(combined, dict) and bool(combined)
        checks, details = score_map(combined if ok_stage2 else None, ok_stage2)
        if ok_stage2:
            checks["rooms_kept"] = rooms_kept
            details["rooms_kept"] = rooms_kept
            checks["all_rules_pass"] = checks["all_rules_pass"] and rooms_kept
        samples.append({
            "i": i,
            "raw": raw1 + ("\n---STEP2---\n" + raw2 if raw2 else ""),
            "raw_step1": raw1, "raw_step2": raw2,
            "parse_error": err1 or err2,
            "parsed": combined if ok_stage2 else parsed1,
            "step1_rooms": rooms,
            "step1_prompt": step1_prompt,
            "step2_prompt": step2_prompt,
            "checks": checks, "details": details,
            "meta": {"step1": meta1, "step2": meta2,
                     "latency_ms": (meta1.get("latency_ms") or 0)
                     + (meta2.get("latency_ms") or 0)},
        })
        print(f"[map:{name}] {i + 1}/{n} stage1_rooms={len(rooms)} "
              f"parse={checks['parse_ok']} all={checks['all_rules_pass']}", flush=True)
    return {
        "prompt": step1_prompt + "\n\n(STEP 2 prompt is built per reply with the "
                  "rooms and their already-computed centres; see samples.)",
        "prompt_sha256": sha16(step1_prompt), "n": n, "fmt": None,
        "params": {}, "samples": samples,
        "summary": summarize_samples(samples, MAP_RULE_KEYS + ["rooms_kept"]),
    }


# --------------------------------------------------------------------------
# Interrogation: self-audit + arithmetic probes
# --------------------------------------------------------------------------

def audit_prompt(kind: str, task_prompt: str, raw_reply: str,
                 rule_list: List[Tuple[str, str]]) -> str:
    lines = "\n".join(f"- {rid}: {desc}" for rid, desc in rule_list)
    extra = ""
    if kind == "map":
        extra = ("For corridors_at_room_centres, calculate each room centre as "
                 "x + width // 2, y + height // 2, then compare it with every corridor "
                 "start and end. Do not trust the example; use the rooms in REPLY.\n")
    elif kind == "theme":
        extra = ("Check the literal values in REPLY: a value joined with | or a list "
                 "instead of one string is a failure.\n")
    elif kind == "roster":
        extra = ("Count the mobs and the tiers in REPLY exactly.\n")
    return (
        "You are auditing a JSON reply that you gave to a task. Do not change the reply. "
        "Compare every rule in the TASK with the literal values in REPLY.\n\n"
        "TASK:\n" + task_prompt + "\n\nREPLY:\n" + raw_reply + "\n\n"
        + extra
        + "Return JSON only in this shape:\n"
        '{"rules": [{"rule": "<rule id>", "followed": true, "evidence": "<number or value from REPLY>"}], '
        '"overall_followed": true, "note": "<if any rule is false, say what you did and why>"}\n'
        "Use exactly these rule ids:\n" + lines + "\n"
        '"followed" must be false when the REPLY breaks the rule.'
    )


def _bool_flag(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "yes", "1"):
            return True
        if low in ("false", "no", "0"):
            return False
    return None


def score_audit(audit_parsed: Any, truth_map: Dict[str, bool],
                rule_ids: List[str]) -> Dict[str, Any]:
    self_map: Dict[str, Optional[bool]] = {}
    evidence: Dict[str, Any] = {}
    note = None
    overall_self = None
    if isinstance(audit_parsed, dict):
        overall_self = _bool_flag(audit_parsed.get("overall_followed"))
        note = audit_parsed.get("note")
        rules = audit_parsed.get("rules")
        if isinstance(rules, list):
            for item in rules:
                if not isinstance(item, dict):
                    continue
                rid = str(item.get("rule", "")).strip().lower()
                self_map[rid] = _bool_flag(item.get("followed"))
                evidence[rid] = item.get("evidence")
    compared = 0
    matches = 0
    said_true_failed = 0
    said_false_passed = 0
    missing = []
    rows = []
    for rid in rule_ids:
        truth = bool(truth_map.get(rid))
        self_val = self_map.get(rid)
        if self_val is None:
            missing.append(rid)
        else:
            compared += 1
            if self_val == truth:
                matches += 1
            elif self_val and not truth:
                said_true_failed += 1
            elif truth and not self_val:
                said_false_passed += 1
        rows.append({"rule": rid, "truth": truth, "self": self_val,
                     "match": (self_val == truth) if self_val is not None else None,
                     "evidence": evidence.get(rid)})
    overall_truth = all(bool(truth_map.get(rid)) for rid in rule_ids)
    return {
        "rules": rows,
        "rules_compared": compared,
        "rules_matched": matches,
        "missing_rule_ids": missing,
        "said_true_but_failed": said_true_failed,
        "said_false_but_passed": said_false_passed,
        "overall_truth": overall_truth,
        "overall_self": overall_self,
        "overall_match": (overall_self == overall_truth) if overall_self is not None else None,
        "note": note,
    }


def pick_for_audit(samples: List[dict], n: int) -> List[dict]:
    parsed = [s for s in samples if s["checks"].get("parse_ok")
              and isinstance(s.get("parsed"), dict)]
    failed = [s for s in parsed if not s["checks"].get("all_rules_pass")]
    passed = [s for s in parsed if s["checks"].get("all_rules_pass")]
    chosen: List[dict] = []
    if failed and passed:
        chosen += failed[: max(1, n // 2)]
        chosen += passed[: n]
    else:
        chosen += parsed
    out = []
    seen = set()
    for s in chosen:
        if s["i"] not in seen:
            seen.add(s["i"])
            out.append(s)
        if len(out) >= n:
            break
    return out


def run_audit(kind: str, variant_name: str, record: dict, n: int,
              rule_list: List[Tuple[str, str]], truth_map_keys: Dict[str, str],
              truth_fn) -> List[dict]:
    rule_ids = [rid for rid, _ in rule_list]
    out: List[dict] = []
    for s in pick_for_audit(record["samples"], n):
        prompt = audit_prompt(kind, record["prompt"], s["raw"], rule_list)
        raw, meta = call_ollama(prompt)
        parsed, err = parse_json_reply(raw)
        truth_map = {rid: bool(s["checks"].get(truth_map_keys[rid])) for rid in rule_ids}
        score = score_audit(parsed, truth_map, rule_ids)
        out.append({
            "variant": variant_name, "sample_index": s["i"],
            "audit_prompt_sha256": sha16(prompt), "raw": raw,
            "parse_error": err, "parsed": parsed,
            "truth_checks": s["checks"], "score": score, "meta": meta,
        })
        print(f"[audit:{kind}] sample {s['i']} matched={score['rules_matched']}/"
              f"{score['rules_compared']} said_true_but_failed="
              f"{score['said_true_but_failed']} note={str(score['note'])[:80]}",
              flush=True)
    return out


def arithmetic_probe(sample: dict) -> dict:
    parsed = sample.get("parsed") if isinstance(sample.get("parsed"), dict) else {}
    rects = _room_rects(parsed)
    true_centres = [(rid, [x + w // 2, y + h // 2]) for x, y, w, h, rid in rects]
    rooms_json = json.dumps([r for r in parsed.get("rooms", []) if isinstance(r, dict)])
    prompt = (
        "Compute the centre of each room in this JSON with centre_x = x + width // 2 "
        "and centre_y = y + height // 2.\n"
        "Return JSON only: {\"centres\": [{\"room_id\": \"...\", \"centre\": [cx, cy]}]}\n"
        "ROOMS:\n" + rooms_json
    )
    raw, meta = call_ollama(prompt)
    parsed_reply, err = parse_json_reply(raw)
    model_centres: Dict[str, List[int]] = {}
    if isinstance(parsed_reply, dict) and isinstance(parsed_reply.get("centres"), list):
        for idx, item in enumerate(parsed_reply["centres"]):
            if not isinstance(item, dict):
                continue
            rid = str(item.get("room_id", f"room_{idx + 1}"))
            centre = item.get("centre")
            if isinstance(centre, (list, tuple)) and len(centre) == 2:
                cx, cy = to_int(centre[0]), to_int(centre[1])
                if cx is not None and cy is not None:
                    model_centres[rid] = [cx, cy]
    correct = 0
    for rid, true in true_centres:
        if model_centres.get(rid) == true:
            correct += 1
    true_set = {tuple(c) for _, c in true_centres}
    model_set = {tuple(c) for c in model_centres.values()}
    ends = sample.get("details", {}).get("diagnostics", {}).get("corridor_ends", [])
    ends_true = 0
    ends_model = 0
    ends_valid = 0
    for e in ends:
        pos = e.get("endpoint")
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            px, py = to_int(pos[0]), to_int(pos[1])
            if px is not None and py is not None:
                ends_valid += 1
                if (px, py) in true_set:
                    ends_true += 1
                if (px, py) in model_set:
                    ends_model += 1
    return {
        "sample_index": sample["i"],
        "true_centres": [{"room_id": rid, "centre": c} for rid, c in true_centres],
        "model_centres": model_centres,
        "rooms_total": len(true_centres),
        "rooms_calculated_correctly": correct,
        "corridor_ends_total": ends_valid,
        "corridor_ends_match_true_centres": ends_true,
        "corridor_ends_match_model_centres": ends_model,
        "prompt_sha256": sha16(prompt),
        "raw": raw, "parse_error": err, "parsed": parsed_reply, "meta": meta,
    }


# --------------------------------------------------------------------------
# Report helpers
# --------------------------------------------------------------------------

def pct(passed: int, total: int) -> str:
    return f"{passed}/{total}" if total else "0/0"


def write_markdown(path: Path, report: dict) -> None:
    lines: List[str] = []
    meta = report["meta"]
    lines += [
        "# Local DM LLM interrogation",
        "",
        f"- Date: {meta['timestamp']}",
        f"- Model: `{meta['model']}` ({meta['model_details']})",
        f"- Params: {json.dumps(meta['params'])}",
        f"- Ollama: {meta['ollama_url']}",
        "",
        "## Rule pass rates",
        "",
    ]
    for kind, variants in report["variants"].items():
        lines += [f"### {kind}", "",
                  "| Variant | Samples | " + " | ".join(
                      k for k in next(iter(variants.values()))["summary"]["rules"]
                  ) + " |",
                  "|---|" + "---:|" * len(next(iter(variants.values()))["summary"]["rules"])]
        first = next(iter(variants.values()))
        keys = list(first["summary"]["rules"].keys())
        lines[-1] = "|---|" + "---:|" * len(keys)
        for vname, record in variants.items():
            summ = record["summary"]
            cells = [pct(summ["rules"][k]["pass"], summ["rules"][k]["n"]) if k in summ["rules"] else "-"
                     for k in keys]
            lines.append(f"| {vname} | {summ['n']} | " + " | ".join(cells) + " |")
        lines.append("")

    lines += ["## Self-audit vs truth", ""]
    for kind, audits in report["interrogations"].items():
        compared = sum(a["score"]["rules_compared"] for a in audits)
        matched = sum(a["score"]["rules_matched"] for a in audits)
        true_failed = sum(a["score"]["said_true_but_failed"] for a in audits)
        false_passed = sum(a["score"]["said_false_but_passed"] for a in audits)
        overall_match = sum(1 for a in audits if a["score"]["overall_match"] is True)
        lines.append(
            f"- {kind}: {len(audits)} replies audited, {matched}/{compared} rule calls "
            f"match truth, said-followed-but-failed={true_failed}, "
            f"said-failed-but-passed={false_passed}, overall self=truth {overall_match}/{len(audits)}"
        )
    lines.append("")

    lines += ["## Room-centre arithmetic probe", ""]
    arith = report.get("arithmetic", [])
    if arith:
        rooms_total = sum(a["rooms_total"] for a in arith)
        rooms_ok = sum(a["rooms_calculated_correctly"] for a in arith)
        ends_total = sum(a["corridor_ends_total"] for a in arith)
        ends_true = sum(a["corridor_ends_match_true_centres"] for a in arith)
        ends_model = sum(a["corridor_ends_match_model_centres"] for a in arith)
        lines.append(
            f"- {rooms_ok}/{rooms_total} room centres calculated correctly when asked directly; "
            f"corridor ends matching true centres {ends_true}/{ends_total}; "
            f"corridor ends matching the model's own calculated centres {ends_model}/{ends_total}."
        )
        for a in arith:
            lines.append(
                f"  - sample {a['sample_index']}: rooms {a['rooms_calculated_correctly']}/{a['rooms_total']}, "
                f"corridor ends true={a['corridor_ends_match_true_centres']}/{a['corridor_ends_total']}, "
                f"model={a['corridor_ends_match_model_centres']}/{a['corridor_ends_total']}"
            )
    else:
        lines.append("- none run")
    lines.append("")

    lines += ["## Violation examples", ""]
    for kind in ("map", "theme", "roster"):
        for vname, record in report["variants"].get(kind, {}).items():
            shown = 0
            for s in record["samples"]:
                if s["checks"].get("all_rules_pass"):
                    continue
                failed = [k for k, v in s["checks"].items()
                          if not v and k not in ("all_rules_pass", "parse_ok",
                                                 "first_valid")]
                lines.append(f"- {kind}/{vname} sample {s['i']}: failed {failed}")
                if kind == "map":
                    diag = s.get("details", {}).get("diagnostics", {})
                    bad_ends = [e for e in diag.get("corridor_ends", [])
                                if not e.get("valid")]
                    if bad_ends:
                        lines.append("  - corridor ends: " + json.dumps(bad_ends[:4]))
                    bad_stairs = [st for st in diag.get("stairs", [])
                                  if st.get("inside_room") is None]
                    if bad_stairs:
                        lines.append("  - stairs outside rooms: " + json.dumps(bad_stairs[:4]))
                    bounds = diag.get("out_of_bounds", [])
                    if bounds:
                        lines.append("  - out of bounds: " + json.dumps(bounds[:4]))
                elif kind == "theme":
                    d = s.get("details", {})
                    lines.append("  - values: " + json.dumps({
                        "tile_set": d.get("tile_set"),
                        "monster_theme": d.get("monster_theme"),
                        "loot_theme": d.get("loot_theme"),
                        "hazards": d.get("hazards"),
                        "tone_markers": d.get("tone_markers"),
                    }))
                else:
                    d = s.get("details", {})
                    lines.append("  - roster: " + json.dumps({
                        "mob_count": d.get("mob_count"),
                        "tier_counts": d.get("tier_counts"),
                        "tiers_raw": d.get("tiers_raw"),
                        "powers": d.get("powers"),
                        "symbols": d.get("symbols"),
                    }))
                shown += 1
                if shown >= 2:
                    break
    lines.append("")
    path.write_text("\n".join(lines) + "\n")


def rescore_report(report: dict) -> None:
    """Recompute checks/summaries from stored parsed replies (no LLM calls)."""
    for kind, group in report.get("variants", {}).items():
        for name, rec in group.items():
            for s in rec.get("samples", []):
                parsed = s.get("parsed")
                parse_ok = s.get("parse_error") is None
                if kind == "map":
                    checks, details = score_map(parsed, parse_ok)
                    if name == "two_step":
                        rooms = parsed.get("rooms") if isinstance(parsed, dict) else None
                        step1 = s.get("step1_rooms") or []
                        kept = bool(rooms) and [
                            (to_int(r.get("x")), to_int(r.get("y")),
                             to_int(r.get("width")), to_int(r.get("height")))
                            for r in rooms if isinstance(r, dict)
                        ] == [
                            (to_int(r.get("x")), to_int(r.get("y")),
                             to_int(r.get("width")), to_int(r.get("height")))
                            for r in step1 if isinstance(r, dict)
                        ]
                        checks["rooms_kept"] = kept
                        details["rooms_kept"] = kept
                        checks["all_rules_pass"] = checks["all_rules_pass"] and kept
                elif kind == "theme":
                    kwargs = {}
                    if "bright" in name:
                        kwargs["allowed_tiles"] = EXTENDED_TILE_SETS
                    obs = (s.get("details") or {}).get("dial_observations")
                    if obs:
                        kwargs["dial_values"] = {
                            "grit": obs.get("grit", 0),
                            "alignment": obs.get("alignment", 0),
                        }
                    checks, details = score_theme(parsed, parse_ok, **kwargs)
                else:
                    checks, details = score_roster(parsed, parse_ok)
                s["checks"] = checks
                s["details"] = details
            order = {"map": MAP_RULE_KEYS, "theme": THEME_RULE_KEYS,
                     "roster": ROSTER_RULE_KEYS}[kind]
            if name == "two_step":
                order = order + ["rooms_kept"]
            rec["summary"] = summarize_samples(rec.get("samples", []), order)
    attach_interrogation_summary(report)


def attach_interrogation_summary(report: dict) -> None:
    self_audit: Dict[str, Any] = {}
    for kind, audits in report["interrogations"].items():
        self_audit[kind] = {
            "audited": len(audits),
            "rules_compared": sum(a["score"]["rules_compared"] for a in audits),
            "rules_matched": sum(a["score"]["rules_matched"] for a in audits),
            "said_true_but_failed": sum(a["score"]["said_true_but_failed"] for a in audits),
            "said_false_but_passed": sum(a["score"]["said_false_but_passed"] for a in audits),
            "overall_self_true": sum(1 for a in audits if a["score"]["overall_self"] is True),
            "overall_truth_true": sum(1 for a in audits if a["score"]["overall_truth"]),
            "overall_match": sum(1 for a in audits if a["score"]["overall_match"] is True),
        }
    report["summary"] = {"self_audit": self_audit}


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="playtest/reports/llm-interrogation-2026-12-26.json")
    parser.add_argument("--samples-theme", type=int, default=6)
    parser.add_argument("--samples-map", type=int, default=5)
    parser.add_argument("--samples-map-tweak", type=int, default=4)
    parser.add_argument("--samples-roster", type=int, default=5)
    parser.add_argument("--audits-theme", type=int, default=3)
    parser.add_argument("--audits-map", type=int, default=3)
    parser.add_argument("--audits-roster", type=int, default=3)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--rescore", action="store_true",
                        help="recompute checks from a saved report; no LLM calls")
    args = parser.parse_args()

    if args.rescore:
        out_path = Path(args.out)
        if not out_path.is_absolute():
            out_path = PROJECT_ROOT / out_path
        report = json.loads(out_path.read_text())
        rescore_report(report)
        out_path.write_text(json.dumps(report, indent=2, default=str) + "\n")
        write_markdown(out_path.with_suffix(".md"), report)
        print(f"rescored {out_path}")
        for kind, group in report["variants"].items():
            for name, rec in group.items():
                rules = rec["summary"]["rules"]
                brief = " ".join(f"{k}={pct(v['pass'], v['n'])}"
                                 for k, v in rules.items()
                                 if k in ("parse_ok", "all_rules_pass", "first_valid"))
                print(f"SUMMARY {kind}:{name} n={rec['summary']['n']} {brief}")
        return 0

    base = base_prompts()
    grit_minus_prompt, grit_minus_line, grit_minus_vals = theme_prompt_with_dials(grit=-2)
    grit_plus_prompt, grit_plus_line, grit_plus_vals = theme_prompt_with_dials(grit=2)

    variants: Dict[str, Dict[str, Dict[str, Any]]] = {
        "theme": {
            "baseline": {"prompt": base["theme"]},
            "one_value_explicit": {"prompt": theme_one_value_prompt(base["theme"])},
            "dials_grit-2": {"prompt": grit_minus_prompt,
                             "score_kwargs": {"dial_values": grit_minus_vals}},
            "dials_grit+2": {"prompt": grit_plus_prompt,
                             "score_kwargs": {"dial_values": grit_plus_vals}},
            "bright_tiles": {"prompt": theme_bright_prompt(base["theme"]),
                             "score_kwargs": {"allowed_tiles": EXTENDED_TILE_SETS}},
        },
        "map": {
            "baseline": {"prompt": base["map"]},
            "centres_explicit": {"prompt": map_centres_explicit_prompt(base["map"])},
            "rules_first": {"prompt": map_rules_first_prompt(base["map"])},
            "format_json": {"prompt": base["map"], "fmt": "json"},
        },
        "roster": {
            "baseline": {"prompt": base["roster"]},
            "tier_slots": {"prompt": roster_tier_slots_prompt(base["roster"])},
        },
    }

    if args.dry_run:
        schema = json.loads(build_map_schema(WIDTH, HEIGHT))
        checks, details = score_map(schema, True)
        print("schema example map checks:", json.dumps(checks))
        assert checks["all_rules_pass"], checks
        theme = {"name": "T", "description": "D", "tone_markers": ["a", "b", "c"],
                 "tile_set": "crypt", "monster_theme": "goblin",
                 "loot_theme": "martial", "hazards": ["traps"]}
        print("valid theme checks:", json.dumps(score_theme(theme, True)[0]))
        assert score_theme(theme, True)[0]["all_rules_pass"]
        bad = dict(theme, tile_set="crypt|ruins", loot_theme="martial|arcane",
                   monster_theme="goblin|undead", hazards=["lava|gas"])
        bad_checks = score_theme(bad, True)[0]
        print("pipe-list theme checks:", json.dumps(bad_checks))
        assert not bad_checks["all_rules_pass"]
        for kind, group in variants.items():
            for name, rec in group.items():
                print(f"prompt {kind}:{name} chars={len(rec['prompt'])} "
                      f"sha={sha16(rec['prompt'])}")
                assert len(rec["prompt"]) > 100
        assert "ROOM CENTRE RULE" in variants["map"]["centres_explicit"]["prompt"]
        assert "Rules:\n" in variants["map"]["rules_first"]["prompt"].split(
            "Return ONLY valid JSON")[0]
        assert "- tile_set: write ONE string" in variants["theme"]["one_value_explicit"]["prompt"]
        assert "temple, garden" in variants["theme"]["bright_tiles"]["prompt"]
        assert "slot 8: boss" in variants["roster"]["tier_slots"]["prompt"]
        assert "unnamed" not in variants["theme"]["baseline"]["prompt"]
        # A roster that breaks count and tier mix must fail.
        roster = {"mobs": [
            {"name": "Goblin Scout", "symbol": "g", "tier": "minion", "power": 10,
             "defense": 0},
        ]}
        rchecks = score_roster(roster, True)[0]
        print("one-mob roster checks:", json.dumps(rchecks))
        assert not rchecks["all_rules_pass"]
        print("dry-run ok")
        return 0

    try:
        tags = http_json(OLLAMA_TAGS_URL, timeout=5)
        model_names = [m.get("name") for m in tags.get("models", [])]
    except Exception as exc:  # noqa: BLE001
        print(f"Ollama not reachable at {OLLAMA_TAGS_URL}: {exc}", file=sys.stderr)
        return 2

    report: Dict[str, Any] = {
        "meta": {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "model": MODEL,
            "model_details": ", ".join(
                f"{k}={v}" for k, v in (tags.get("models") or [{}])[0]
                .get("details", {}).items() if k in ("parameter_size", "quantization_level")
            ),
            "model_available": any(MODEL in (n or "") for n in model_names),
            "params": BASE_PARAMS,
            "ollama_url": OLLAMA_URL,
            "width": WIDTH, "height": HEIGHT, "depth": DEPTH,
            "description": DESCRIPTION,
        },
        "variants": {},
        "interrogations": {"theme": [], "map": [], "roster": []},
        "arithmetic": [],
    }
    results: Dict[str, Dict[str, Dict[str, Any]]] = {
        "theme": {}, "map": {}, "roster": {},
    }

    theme_counts = {
        "baseline": args.samples_theme,
        "one_value_explicit": args.samples_theme,
        "dials_grit-2": 3,
        "dials_grit+2": 3,
        "bright_tiles": 3,
    }
    for name, rec in variants["theme"].items():
        kwargs = rec.get("score_kwargs") or {}
        results["theme"][name] = run_simple_variant(
            "theme", name, rec["prompt"], theme_counts[name], score_kwargs=kwargs)
    for name, rec in variants["roster"].items():
        results["roster"][name] = run_simple_variant(
            "roster", name, rec["prompt"], args.samples_roster)
    for name, rec in variants["map"].items():
        n = args.samples_map if name == "baseline" else args.samples_map_tweak
        results["map"][name] = run_simple_variant(
            "map", name, rec["prompt"], n, fmt=rec.get("fmt"))
    results["map"]["two_step"] = run_two_step_map("two_step", args.samples_map_tweak)
    report["variants"] = results

    # Interrogation: self-audit on the baseline replies.
    report["interrogations"]["theme"] = run_audit(
        "theme", "baseline", results["theme"]["baseline"], args.audits_theme,
        THEME_AUDIT_RULES, THEME_AUDIT_TRUTH, None)
    report["interrogations"]["map"] = run_audit(
        "map", "baseline", results["map"]["baseline"], args.audits_map,
        MAP_AUDIT_RULES, MAP_AUDIT_TRUTH, None)
    report["interrogations"]["roster"] = run_audit(
        "roster", "baseline", results["roster"]["baseline"], args.audits_roster,
        ROSTER_AUDIT_RULES, ROSTER_AUDIT_TRUTH, None)

    # Arithmetic probe on the audited baseline map replies.
    audited_indices = {a["sample_index"] for a in report["interrogations"]["map"]}
    for s in results["map"]["baseline"]["samples"]:
        if s["i"] in audited_indices:
            report["arithmetic"].append(arithmetic_probe(s))

    attach_interrogation_summary(report)
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = PROJECT_ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, default=str) + "\n")
    md_path = out_path.with_suffix(".md")
    write_markdown(md_path, report)
    print(f"wrote {out_path} and {md_path}")

    for kind, group in results.items():
        for name, rec in group.items():
            rules = rec["summary"]["rules"]
            brief = " ".join(f"{k}={pct(v['pass'], v['n'])}"
                             for k, v in rules.items()
                             if k in ("parse_ok", "all_rules_pass", "first_valid")
                             or k.startswith("dial_"))
            print(f"SUMMARY {kind}:{name} n={rec['summary']['n']} {brief}")
    for kind, summ in report["summary"]["self_audit"].items():
        print(f"AUDIT {kind}: {summ}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
