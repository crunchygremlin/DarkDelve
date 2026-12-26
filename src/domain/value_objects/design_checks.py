"""Design validation checks for DM LLM output.

Pure helpers that compare a DM design (floor plan, level theme, map, roster)
with the engine rules. A check records what the model produced and never
changes game behavior. Playtest runs collect these checks as grounded data:
the graph links each playtest-run node to the rule nodes it verifies.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping

from src.domain.value_objects.depth_scaling import VALID_MONSTER_THEMES

# Bright tile options (temple, garden) and hazard checks follow the m14 dial fix (mosan: p_my15c36j_b8dd5c).
ALLOWED_TILE_SETS = ("cave", "ruins", "crypt", "fungal", "crystal", "abyssal", "temple", "garden", "stone")
ALLOWED_HAZARDS = ("traps", "lava", "gas", "darkness")
ALLOWED_LOOT_THEMES = ("martial", "arcane", "divine", "primal")
ALLOWED_ROOM_TYPES = ("standard", "vault", "shrine", "shop")
ROOM_COUNT_MIN, ROOM_COUNT_MAX = 4, 8


def check_floor_plan(raw: Any) -> Dict[str, Any]:
    """Compare a raw floor-plan reply with validate_floor_plan's rules."""
    from src.domain.value_objects.floor_plan import (
        GOAL_MAX_CHARS, STRATEGIES, TONE_MAX_CHARS,
    )
    from src.domain.value_objects.strategy_knobs import KNOBS, validate_knob_overrides

    out: Dict[str, Any] = {
        "checked": True,
        "raw_is_dict": isinstance(raw, dict),
        "strategy": None,
        "strategy_valid": False,
        "tone_chars": 0,
        "tone_trimmed": False,
        "goal_chars": 0,
        "goal_trimmed": False,
        "knobs_proposed": 0,
        "knobs_accepted": 0,
        "knobs_clamped": 0,
        "knobs_dropped": 0,
        "knob_issues": [],
    }
    if not isinstance(raw, dict):
        return out

    strategy = raw.get("strategy")
    if isinstance(strategy, str):
        strategy = strategy.strip().lower()
        out["strategy"] = strategy
        out["strategy_valid"] = strategy in STRATEGIES

    tone = raw.get("tone")
    tone_text = " ".join(tone.split()) if isinstance(tone, str) else ""
    goal = raw.get("goal")
    goal_text = " ".join(goal.split()) if isinstance(goal, str) else ""
    out["tone_chars"] = len(tone_text)
    out["tone_trimmed"] = len(tone_text) > TONE_MAX_CHARS
    out["goal_chars"] = len(goal_text)
    out["goal_trimmed"] = len(goal_text) > GOAL_MAX_CHARS

    knobs = raw.get("knobs")
    accepted = validate_knob_overrides(knobs)
    out["knobs_accepted"] = len(accepted)
    if isinstance(knobs, Mapping):
        out["knobs_proposed"] = len(knobs)
        for name, value in knobs.items():
            spec = KNOBS.get(name)
            if spec is None:
                out["knobs_dropped"] += 1
                out["knob_issues"].append(f"{name}:unknown")
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                out["knobs_dropped"] += 1
                out["knob_issues"].append(f"{name}:type")
                continue
            number = float(value)
            if number < spec.minimum or number > spec.maximum:
                out["knobs_clamped"] += 1
                out["knob_issues"].append(f"{name}:{value}->{accepted.get(name)}")
    return out


def check_theme(theme: Any) -> Dict[str, Any]:
    """Compare the parsed level theme with the prompt's allowed values."""
    monster_theme = str(getattr(theme, "monster_theme", "") or "")
    tile_set = str(getattr(theme, "tile_set", "") or "")
    loot_theme = str(getattr(theme, "loot_theme", "") or "")
    hazards = [str(h) for h in (getattr(theme, "hazards", None) or [])]
    invalid = [h for h in hazards if h not in ALLOWED_HAZARDS]
    return {
        "checked": True,
        "monster_theme": monster_theme,
        "monster_theme_valid": monster_theme in VALID_MONSTER_THEMES,
        "tile_set": tile_set,
        "tile_set_valid": tile_set in ALLOWED_TILE_SETS,
        "loot_theme": loot_theme,
        "loot_theme_valid": loot_theme in ALLOWED_LOOT_THEMES,
        "hazards": hazards,
        "invalid_hazards": invalid,
    }


def classify_map_error(error_text: Any) -> str:
    """Fold one validate_map error string into a stable kind."""
    text = str(error_text or "").lower()
    if "no rooms" in text:
        return "no_rooms"
    if text.startswith("stair") and "wall" in text:
        return "stair_on_wall"
    if text.startswith("entity"):
        return "entity_off_floor"
    if "unreachable" in text:
        return "unreachable_rooms"
    return "other"


def _as_int(value: Any) -> Any:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def check_map_data(map_data: Any, width: Any = None, height: Any = None) -> Dict[str, Any]:
    """Check a raw LLM map against the map prompt constraints."""
    violations: List[str] = []
    out: Dict[str, Any] = {
        "size_ok": False,
        "rooms_in_range": False,
        "rooms_no_overlap": False,
        "corridor_centres_ok": False,
        "stairs_in_rooms": False,
        "entities_in_rooms": False,
        "coords_in_bounds": False,
        "violations": violations,
    }
    if not isinstance(map_data, Mapping):
        violations.append("not_a_dict")
        return out

    map_w = _as_int(map_data.get("width"))
    map_h = _as_int(map_data.get("height"))
    want_w = _as_int(width) if width is not None else map_w
    want_h = _as_int(height) if height is not None else map_h
    out["width"] = map_w
    out["height"] = map_h
    out["size_ok"] = (
        map_w is not None and map_h is not None
        and want_w is not None and want_h is not None
        and map_w == want_w and map_h == want_h
    )
    if not out["size_ok"]:
        violations.append("size_mismatch")

    rooms = []
    for r in map_data.get("rooms") or []:
        if not isinstance(r, Mapping):
            continue
        x, y, rw, rh = (_as_int(r.get(k)) for k in ("x", "y", "width", "height"))
        if None in (x, y, rw, rh):
            continue
        rooms.append((x, y, rw, rh, str(r.get("room_id", ""))))

    out["rooms_in_range"] = ROOM_COUNT_MIN <= len(rooms) <= ROOM_COUNT_MAX
    if not out["rooms_in_range"]:
        violations.append("rooms_out_of_range")

    overlap = False
    for i, a in enumerate(rooms):
        for b in rooms[i + 1:]:
            ax, ay, aw, ah, _ = a
            bx, by, bw, bh, _ = b
            if not (ax + aw + 2 <= bx or bx + bw + 2 <= ax
                    or ay + ah + 2 <= by or by + bh + 2 <= ay):
                overlap = True
    out["rooms_no_overlap"] = not overlap
    if overlap:
        violations.append("rooms_overlap")

    centres = {(x + w // 2, y + h // 2) for x, y, w, h, _ in rooms}
    corridors = map_data.get("corridors") or []
    centres_ok = True
    for c in corridors:
        if not isinstance(c, Mapping):
            centres_ok = False
            continue
        for end in ("start", "end"):
            pos = c.get(end)
            if not (isinstance(pos, (list, tuple)) and len(pos) == 2):
                centres_ok = False
                continue
            if (_as_int(pos[0]), _as_int(pos[1])) not in centres:
                centres_ok = False
    out["corridor_centres_ok"] = centres_ok
    if not centres_ok:
        violations.append("corridors_not_centred")

    def in_room(x: Any, y: Any) -> bool:
        ix, iy = _as_int(x), _as_int(y)
        if ix is None or iy is None:
            return False
        return any(rx <= ix < rx + rw and ry <= iy < ry + rh
                   for rx, ry, rw, rh, _ in rooms)

    stairs = map_data.get("stairs") or []
    stairs_ok = all(
        isinstance(s, Mapping) and in_room(s.get("x"), s.get("y")) for s in stairs
    )
    out["stairs_in_rooms"] = stairs_ok
    if not stairs_ok:
        violations.append("stairs_outside_rooms")

    entities = map_data.get("entities") or []
    entities_ok = all(
        isinstance(e, Mapping) and in_room(e.get("x"), e.get("y")) for e in entities
    )
    out["entities_in_rooms"] = entities_ok
    if not entities_ok:
        violations.append("entities_outside_rooms")

    bounds_ok = True
    if map_w is not None and map_h is not None:
        for x, y, rw, rh, _ in rooms:
            if x < 0 or y < 0 or x + rw > map_w or y + rh > map_h:
                bounds_ok = False
        for c in corridors:
            if not isinstance(c, Mapping):
                continue
            for end in ("start", "end"):
                pos = c.get(end)
                if isinstance(pos, (list, tuple)) and len(pos) == 2:
                    cx, cy = _as_int(pos[0]), _as_int(pos[1])
                    if cx is None or cy is None or not (0 <= cx < map_w and 0 <= cy < map_h):
                        bounds_ok = False
        for item in list(stairs) + list(entities):
            if not isinstance(item, Mapping):
                continue
            ix, iy = _as_int(item.get("x")), _as_int(item.get("y"))
            if ix is None or iy is None or not (0 <= ix < map_w and 0 <= iy < map_h):
                bounds_ok = False
    else:
        bounds_ok = False
    out["coords_in_bounds"] = bounds_ok
    if not bounds_ok:
        violations.append("coords_out_of_bounds")
    return out


def map_validation_record(map_data: Any, width: Any, height: Any, depth: Any,
                          initial_errors: Any, final_errors: Any,
                          first_valid: bool, repaired: bool,
                          prompt_data: Any = None) -> Dict[str, Any]:
    """Build the grounded map check record for one LLM map attempt.

    prompt_data keeps the raw model reply for the prompt-rule check when the
    normalized map_data has rooms clamped inside the map.
    """
    initial = [str(e) for e in (initial_errors or [])]
    final = [str(e) for e in (final_errors or [])]
    if first_valid:
        outcome = "accepted"
    elif not final:
        outcome = "repaired"
    else:
        outcome = "rejected"
    rooms = map_data.get("rooms") if isinstance(map_data, Mapping) else None
    corridors = map_data.get("corridors") if isinstance(map_data, Mapping) else None
    stairs = map_data.get("stairs") if isinstance(map_data, Mapping) else None
    entities = map_data.get("entities") if isinstance(map_data, Mapping) else None
    return {
        "checked": True,
        "outcome": outcome,
        "first_valid": bool(first_valid),
        "repaired": bool(repaired),
        "final_valid": outcome in ("accepted", "repaired"),
        "errors": initial[:10],
        "error_kinds": [classify_map_error(e) for e in initial],
        "after_repair_errors": final[:10],
        "prompt_checks": check_map_data(
            prompt_data if prompt_data is not None else map_data, width, height),
        "width": _as_int(width),
        "height": _as_int(height),
        "depth": depth,
        "rooms": len(rooms) if isinstance(rooms, list) else 0,
        "corridors": len(corridors) if isinstance(corridors, list) else 0,
        "stairs": len(stairs) if isinstance(stairs, list) else 0,
        "entities": len(entities) if isinstance(entities, list) else 0,
    }


def _bump(mapping: Dict[str, int], key: Any, amount: int = 1) -> None:
    if not key:
        return
    mapping[str(key)] = mapping.get(str(key), 0) + amount


def summarize_design_checks(checks: Any) -> Dict[str, Any]:
    """Aggregate per-floor design checks into one grounded summary."""
    summary: Dict[str, Any] = {
        "floors_checked": 0,
        "floor_plan": {
            "checked": 0, "missing": 0, "strategy_valid": 0,
            "strategy_fallback": 0, "tone_trimmed": 0, "goal_trimmed": 0,
            "knobs_proposed": 0, "knobs_accepted": 0,
            "knobs_clamped": 0, "knobs_dropped": 0,
        },
        "theme": {
            "checked": 0, "monster_theme_valid": 0, "monster_theme_fallback": 0,
            "tile_set_invalid": 0, "invalid_hazards": 0, "loot_theme_invalid": 0,
        },
        "map": {
            "checked": 0, "first_valid": 0, "repaired": 0, "rejected": 0,
            "outcomes": {}, "error_kinds": {}, "prompt_violations": {},
        },
        "roster": {
            "checked": 0, "llm": 0, "fallback": 0,
            "power_clamped": 0, "defense_clamped": 0, "tiers_changed": 0,
        },
    }
    depths = set()
    for check in checks or []:
        if not isinstance(check, Mapping):
            continue
        kind = check.get("kind")
        if check.get("depth") is not None:
            depths.add(check.get("depth"))
        if kind == "floor_plan":
            sec = summary["floor_plan"]
            if check.get("missing"):
                # Floor plans were enabled but no plan was ready at build time.
                sec["missing"] += 1
                continue
            sec["checked"] += 1
            if check.get("strategy_valid"):
                sec["strategy_valid"] += 1
            else:
                sec["strategy_fallback"] += 1
            sec["tone_trimmed"] += 1 if check.get("tone_trimmed") else 0
            sec["goal_trimmed"] += 1 if check.get("goal_trimmed") else 0
            for key in ("knobs_proposed", "knobs_accepted", "knobs_clamped", "knobs_dropped"):
                sec[key] += int(check.get(key) or 0)
        elif kind == "theme":
            sec = summary["theme"]
            sec["checked"] += 1
            if check.get("monster_theme_valid"):
                sec["monster_theme_valid"] += 1
            else:
                sec["monster_theme_fallback"] += 1
            if not check.get("tile_set_valid"):
                sec["tile_set_invalid"] += 1
            if not check.get("loot_theme_valid"):
                sec["loot_theme_invalid"] += 1
            sec["invalid_hazards"] += len(check.get("invalid_hazards") or [])
        elif kind == "map":
            sec = summary["map"]
            sec["checked"] += 1
            outcome = str(check.get("outcome") or "unknown")
            _bump(sec["outcomes"], outcome)
            if outcome == "accepted":
                sec["first_valid"] += 1
            elif outcome == "repaired":
                sec["repaired"] += 1
            else:
                sec["rejected"] += 1
            for kind_name in check.get("error_kinds") or []:
                _bump(sec["error_kinds"], kind_name)
            prompt = check.get("prompt_checks") or {}
            for violation in prompt.get("violations") or []:
                _bump(sec["prompt_violations"], violation)
        elif kind == "roster":
            sec = summary["roster"]
            sec["checked"] += 1
            if check.get("source") == "llm":
                sec["llm"] += 1
            else:
                sec["fallback"] += 1
            for key in ("power_clamped", "defense_clamped", "tiers_changed"):
                sec[key] += int(check.get(key) or 0)
    summary["floors_checked"] = len(depths)
    return summary
