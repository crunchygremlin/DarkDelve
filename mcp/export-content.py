#!/usr/bin/env python3
"""Export DarkDelve game content as JSON for the Mosan content catalog.

Reads the live game data (config YAML, default items, depth scaling, floor
plans, final challenge, guardian ledger, story module, mob types) and prints
one JSON object to stdout. mcp/ingest-content.js turns it into graph nodes.

Run from the repo root with the venv python:
    venv/bin/python mcp/export-content.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402


def _load_yaml(rel: str) -> dict:
    with open(ROOT / rel, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _cache_monster_ai_types() -> set:
    """Collect ai_type values from cached LLM rosters (cache/content.db)."""
    import sqlite3
    path = ROOT / "cache" / "content.db"
    if not path.exists():
        return set()
    out = set()
    try:
        conn = sqlite3.connect(str(path))
        try:
            rows = conn.execute(
                "SELECT response FROM generations WHERE key LIKE 'monsters_%'"
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        return out
    for (raw,) in rows:
        try:
            data = json.loads(raw)
        except Exception:
            continue
        for mob in (data.get("mobs") or []) if isinstance(data, dict) else []:
            if isinstance(mob, dict) and mob.get("ai_type"):
                out.add(str(mob["ai_type"]).strip().lower())
    return out


def main() -> int:
    game_cfg = _load_yaml("config/game.yaml")
    monster_cfg = _load_yaml("config/floor1_monsters.yaml").get("floor1_monsters", {})

    from src.application.services.content_generator import create_default_items
    from src.application.services.procedural_item_generator import (
        _ARMORS, _FOOD, _ITEM_WEIGHTS, _MISC, _POTIONS, _RARITY_FRACTION,
        _RARITY_PREFIX, _RARITY_VALUE, _RARITY_WEIGHTS, _SCROLLS, _WEAPONS,
    )
    from src.domain.entities.mob import Mob
    from src.domain.story.prison import PRISON
    from src.domain.value_objects.behavior_script import MOB_BEHAVIOR_CATALOG
    from src.domain.value_objects.core_types import MobTier
    from src.domain.value_objects.depth_scaling import (
        DEPTH_THEME_TABLE, VALID_MONSTER_THEMES, depth_defense_band,
        depth_power_band, monster_theme_for_depth, tier_counts_for_depth,
    )
    from src.domain.value_objects.final_challenge import FINAL_CHALLENGE
    from src.domain.value_objects.floor_plan import (
        GOAL_MAX_CHARS, ITEM_MAX, ITEM_MIN, SPAWN_MAX, SPAWN_MIN,
        STRATEGIES, TONE_MAX_CHARS,
    )
    from src.domain.value_objects.strategy_knobs import KNOBS, current_knob_values
    from src.domain.value_objects.theme_dials import (
        DIAL_MAX, DIAL_MIN, GENRE_MAX_CHARS, theme_dials,
    )
    from src.domain.value_objects.guardian_ledger import (
        BASE_CONTAINMENT, BASE_DENIAL, CONTAINMENT_CAP, CONTAINMENT_PER_STONE,
        DENIAL_FLOOR, STONE_DEPTHS, TOTAL, GuardianLedger,
    )
    from src.domain.value_objects.item_creation import (
        ItemCurse, ItemDefense, ItemModifier, ItemPower,
    )
    from src.domain.value_objects.item_points import (
        DAMAGE_COST, DEFENSE_COST, TO_HIT_COST, item_point_budget,
    )
    from src.domain.value_objects.position import Position

    dungeon = game_cfg.get("dungeon", {})
    max_depth = int(dungeon.get("max_depth", 26))
    branches = dungeon.get("branches", [])

    items = []
    for it in create_default_items("martial"):
        items.append({
            "id": it.id,
            "name": it.name,
            "item_type": it.item_type.value,
            "symbol": it.symbol,
            "weight": it.weight,
            "value": it.value,
            "damage_bonus": it.damage_bonus,
            "defense_bonus": it.defense_bonus,
            "to_hit_bonus": it.to_hit_bonus,
            "encumbrance": it.encumbrance,
            "special_effect": it.special_effect,
            "effect_strength": it.effect_strength,
            "description": it.description,
        })

    classes = []
    for cid, c in (game_cfg.get("classes") or {}).items():
        classes.append({
            "id": cid,
            "name": c.get("name", cid),
            "hp_per_level": c.get("hp_per_level"),
            "skills": c.get("skills", []),
            "start_gear": c.get("start_gear", []),
            "stats": c.get("stats", {}),
        })

    floor1_monsters = []
    for key, m in monster_cfg.items():
        floor1_monsters.append({
            "key": key,
            "name": m.get("name", key),
            "symbol": m.get("symbol", "?"),
            "hp": m.get("hp"),
            "power": m.get("power"),
            "defense": m.get("defense"),
            "speed": m.get("speed"),
            "ai_type": m.get("ai_type"),
            "role": m.get("role"),
            "loyalty": m.get("loyalty"),
            "group_size": m.get("group_size"),
            "commands": m.get("commands", []),
            "fears_guards": m.get("fears_guards"),
            "loot_behavior": m.get("loot_behavior"),
            "collects_items": m.get("collects_items"),
        })

    mob_types = []
    for mob_type in ("goblin", "orc", "dragon"):
        mob = Mob(position=Position(0, 0), mob_type=mob_type)
        mob_types.append({
            "mob_type": mob_type,
            "name": mob_type.capitalize(),
            "stats": mob.stats.to_dict(),
            "power": mob.power,
            "defense": mob.defense,
            "health": mob.health,
        })

    depths = []
    for depth in range(1, max_depth + 1):
        covering = [
            b.get("id") for b in branches
            if b.get("depth_range") and b["depth_range"][0] <= depth <= b["depth_range"][1]
        ]
        if depth <= 15:
            primary = "main"
        elif depth <= 20:
            primary = "catacombs"
        else:
            primary = "abyss"
        depths.append({
            "depth": depth,
            "branch": primary,
            "branches": covering,
            "monster_theme": monster_theme_for_depth(depth, max_depth),
            "power_band": list(depth_power_band(depth, max_depth, 1.0)),
            "defense_band": list(depth_defense_band(depth, max_depth, 1.0)),
            "tier_mix": tier_counts_for_depth(depth),
            "stone_depth": depth in STONE_DEPTHS,
        })

    floor_plans = []
    for name, st in STRATEGIES.items():
        floor_plans.append({
            "name": name,
            "spawn_delta": st.spawn_delta,
            "item_delta": st.item_delta,
            "item_power_scale": st.item_power_scale,
            "clue_count": st.clue_count,
            "description": st.description,
        })

    final = {
        "depth": FINAL_CHALLENGE.depth,
        "branch": FINAL_CHALLENGE.branch,
        "kind": FINAL_CHALLENGE.kind,
        "name": FINAL_CHALLENGE.name,
        "hp": FINAL_CHALLENGE.hp,
        "power": FINAL_CHALLENGE.power,
        "defense": FINAL_CHALLENGE.defense,
        "speed": FINAL_CHALLENGE.speed,
        "abilities": list(FINAL_CHALLENGE.abilities),
        "save_flag": FINAL_CHALLENGE.save_flag,
    }

    guardian = {
        "total": TOTAL,
        "base_containment": BASE_CONTAINMENT,
        "containment_per_stone": CONTAINMENT_PER_STONE,
        "containment_cap": CONTAINMENT_CAP,
        "base_denial": BASE_DENIAL,
        "denial_floor": DENIAL_FLOOR,
        "stone_depths": list(STONE_DEPTHS),
        "pressure_by_stones": {
            str(n): round(GuardianLedger(stones_taken=n).pressure, 3)
            for n in range(0, len(STONE_DEPTHS) + 1)
        },
    }

    story = {
        "id": PRISON.id,
        "title": PRISON.title,
        "guardian_name": PRISON.guardian_name,
        "stone_name": PRISON.stone.name,
        "objective_text": PRISON.objective_text,
    }

    item_rules = {
        "rarity_weights": _RARITY_WEIGHTS,
        "rarity_fraction": _RARITY_FRACTION,
        "rarity_prefix": _RARITY_PREFIX,
        "rarity_value": _RARITY_VALUE,
        "type_weights": {t.value: w for t, w in _ITEM_WEIGHTS},
        "pools": {
            "weapon": list(_WEAPONS),
            "armor": list(_ARMORS),
            "potion": list(_POTIONS),
            "scroll": list(_SCROLLS),
            "food": list(_FOOD),
            "misc": list(_MISC),
        },
        "costs": {"to_hit": TO_HIT_COST, "damage": DAMAGE_COST, "defense": DEFENSE_COST},
        "budget_samples": {
            str(d): list(item_point_budget(d, 1.0, 1.0))
            for d in (1, 2, 3, 5, 10, 15, 20, 26)
        },
        "powers": [p.value for p in ItemPower],
        "defenses": [d.value for d in ItemDefense],
        "modifiers": [m.value for m in ItemModifier],
        "curses": [c.value for c in ItemCurse],
    }

    f1 = game_cfg.get("floor1", {})
    areas = [
        {
            "key": "area:floor1_entrance",
            "name": "Floor 1 - Dungeon Entrance",
            "area_type": "level-layout",
            "depth": 1,
            "description": (
                "Special floor 1 layout: a cleared main path from the entrance to the stairs, "
                "guard patrols along it, monster dens in side rooms, roaming solitary creatures, "
                "and adventurer corpses with loot."
            ),
            "features": [
                f"main path width {f1.get('main_path_width', 3)}",
                f"{f1.get('den_count', 4)} side dens (spiders and goblins only)",
                f"{f1.get('guard_patrol_count', 3)} guard patrols (sergeant + dungeon guards)",
                f"{f1.get('roaming_creature_count', 5)} roaming spawns",
                f"corpse chance {f1.get('corpse_chance', 0.5)}",
                "allowed monsters: dungeon_guard, guard_sergeant, giant_spider, spider_queen",
            ],
            "source": "src/application/services/floor1_generator.py",
        },
        {
            "key": "area:goblin_home",
            "name": "Goblin Home",
            "area_type": "level-layout",
            "depth": 2,
            "description": (
                "Depth 2 goblin home: two checkpoint guards adjacent to each stair (up and down), "
                "and one supply/domestic mob at the center of every other room."
            ),
            "features": [
                "2 checkpoint guards per stair",
                "1 supply mob per non-stair room",
                "50% chance of goblin provisions (ration, nutrition+300) at supply rooms",
                "tier mix: 3 minion, 3 soldier, 1 elite, 1 boss",
            ],
            "source": "src/domain/services/level_layout_planner.py",
        },
        {
            "key": "area:catacombs",
            "name": "Catacombs",
            "area_type": "branch",
            "depths": [10, 20],
            "description": "Dungeon branch Catacombs, depths 10-20, crypt tile set, unlock flag found_catacombs.",
            "features": ["depth range 10-20", "tile set crypt", "unlock flag found_catacombs"],
            "source": "config/game.yaml",
        },
        {
            "key": "area:abyss",
            "name": "The Abyss",
            "area_type": "branch",
            "depths": [20, 26],
            "description": "Dungeon branch The Abyss, depths 20-26, abyssal tile set, unlock flag defeated_catacombs_boss.",
            "features": ["depth range 20-26", "tile set abyssal", "unlock flag defeated_catacombs_boss"],
            "source": "config/game.yaml",
        },
        {
            "key": "area:ward_stone_den",
            "name": "Ward-stone Den",
            "area_type": "special-encounter",
            "depths": list(STONE_DEPTHS),
            "description": (
                "One guarded ward-stone (siphon node) on each of depths 3, 6, 9, 12, 15, 18, 21, 24. "
                "It sits in the room farthest from the player (never a stair room) with two den guards. "
                "Claiming it adds one stone and moves 7 points from denial to containment; walking away seals the den."
            ),
            "features": [
                "one offer per descent",
                "two den guards",
                "claim: +1 stone, containment +7, denial -7",
                "8 stones reach the denial floor",
                f"guardian pool: total {TOTAL}, base containment {BASE_CONTAINMENT}, cap {CONTAINMENT_CAP}, base denial {BASE_DENIAL}, denial floor {DENIAL_FLOOR}",
            ],
            "source": "src/domain/value_objects/guardian_ledger.py",
        },
        {
            "key": "area:warden_cell",
            "name": "The Warden's Cell",
            "area_type": "final-challenge",
            "depth": 26,
            "description": (
                "Final challenge at depth 26: The Warden of the Abyss guards the way to the trapped entity. "
                "Killing the Warden opens the endgame choice: leave the entity bound or free it."
            ),
            "features": [
                f"Warden: {FINAL_CHALLENGE.hp} HP, power {FINAL_CHALLENGE.power}, defense {FINAL_CHALLENGE.defense}, speed {FINAL_CHALLENGE.speed}",
                "abilities: " + ", ".join(FINAL_CHALLENGE.abilities),
                "save flag defeated_abyss_final",
                "endgame choice: leave (entity remembers) or free (wipe run, keep memory)",
            ],
            "source": "src/domain/value_objects/final_challenge.py",
        },
        {
            "key": "area:repair_station_shrine",
            "name": "Shrine",
            "area_type": "repair-station",
            "description": "Repair station listed in durability config; repairs equipment.",
            "features": ["repair station"],
            "source": "config/game.yaml",
        },
        {
            "key": "area:repair_station_forge",
            "name": "Forge",
            "area_type": "repair-station",
            "description": "Repair station listed in durability config; repairs equipment.",
            "features": ["repair station"],
            "source": "config/game.yaml",
        },
    ]
    room_types = [
        ("vault", "Level-theme room type: vault."),
        ("shrine", "Level-theme room type: shrine."),
        ("shop", "Level-theme room type: shop."),
        ("puzzle", "Room type: puzzle."),
        ("boss", "Room type: boss."),
        ("treasure", "Room type: treasure."),
        ("trap", "Room type: trap."),
    ]
    for rt, desc in room_types:
        areas.append({
            "key": "area:room_" + rt,
            "name": "Room: " + rt.capitalize(),
            "area_type": "room-type",
            "description": desc,
            "features": ["room type " + rt],
            "source": "src/domain/value_objects/difficulty.py",
        })

    # ---- graph schema: knobs, monster concepts, validation and game rules ----

    knobs = []
    knob_values = current_knob_values(game_cfg)
    for name, spec in KNOBS.items():
        knobs.append({
            "key": "knob:" + name,
            "name": name,
            "knob_kind": "strategy",
            "section": spec.section,
            "config_key": spec.key,
            "value_kind": spec.kind,
            "minimum": spec.minimum,
            "maximum": spec.maximum,
            "default": spec.default,
            "current": knob_values[name],
            "description": spec.description,
            "exposed_to_llm": True,
            "reader": "src/domain/value_objects/strategy_knobs.py",
            "source": "src/domain/value_objects/strategy_knobs.py",
            "about": ["concept:system:dm", "concept:system:difficulty-balance"],
        })

    dm_cfg = game_cfg.get("dungeon_master", {}) or {}
    dm_knob_specs = [
        ("enabled", "bool", "Enable the Dungeon Master LLM."),
        ("enable_run_theme", "bool", "DM sets a story theme and mood for the run."),
        ("enable_floor_plan", "bool", "DM designs each floor: strategy, tone, goal, knob overrides."),
        ("enable_clue_generation", "bool", "DM writes clue directives for each floor."),
        ("enable_behavior_generation", "bool", "DM writes per-entity behavior scripts (off by default)."),
        ("enable_map_generation", "bool", "DM designs the floor map JSON (off by default; falls back to procedural)."),
        ("enable_content_generation", "bool", "DM generates extra floor items and monsters (off by default)."),
        ("enable_corpse_lines", "bool", "DM fills a per-floor corpse-line pool (off by default)."),
        ("corpse_lines_count", "int", "Corpse lines in the per-floor pool."),
        ("behavior_max_entities", "int", "Perf gate: max entities queued for behavior scripts per floor."),
        ("content_items_per_floor", "int", "Extra LLM items generated per floor."),
        ("content_monsters_per_floor", "int", "Extra LLM monsters generated per floor."),
        ("content_use_depth_tier", "bool", "Extra LLM content uses the depth tier."),
        ("max_calls_per_turn", "int", "Max DM LLM calls per turn."),
    ]
    for name, kind, description in dm_knob_specs:
        knobs.append({
            "key": "knob:dungeon_master." + name,
            "name": name,
            "knob_kind": "dm_control",
            "section": "dungeon_master",
            "config_key": name,
            "value_kind": kind,
            "minimum": None,
            "maximum": None,
            "default": None,
            "current": dm_cfg.get(name),
            "description": description,
            "exposed_to_llm": False,
            "reader": "config/game.yaml",
            "source": "config/game.yaml",
            "about": ["concept:system:dm", "concept:system:content-generation"],
        })

    dial_values = theme_dials(game_cfg)
    for name, kind, lo, hi, description in [
        ("alignment", "int", DIAL_MIN, DIAL_MAX, "Tone dial: -2 evil .. +2 good; 0 = current feel."),
        ("grit", "int", DIAL_MIN, DIAL_MAX, "Tone dial: -2 clean .. +2 gritty; 0 = current feel."),
        ("genre", "string", None, None, "Free-text genre hint, cut to 60 chars."),
    ]:
        knobs.append({
            "key": "knob:theme_dials." + name,
            "name": name,
            "knob_kind": "theme_dial",
            "section": "dungeon_master",
            "config_key": "theme_dials." + name,
            "value_kind": kind,
            "minimum": lo,
            "maximum": hi,
            "default": "" if kind == "string" else 0,
            "current": dial_values.get(name),
            "description": description,
            "exposed_to_llm": True,
            "reader": "src/domain/value_objects/theme_dials.py",
            "source": "src/domain/value_objects/theme_dials.py",
            "about": ["concept:system:dm", "concept:system:content-generation"],
        })

    config_knob_paths = [
        ("dungeon", "max_depth", "int", "Deepest floor of the dungeon."),
        ("dungeon", "width", "int", "Dungeon map width."),
        ("dungeon", "height", "int", "Dungeon map height."),
        ("dungeon", "max_rooms", "int", "Max rooms in a generated floor."),
        ("dungeon", "room_min_size", "int", "Min room side length."),
        ("dungeon", "room_max_size", "int", "Max room side length."),
        ("dungeon", "milestone_depths", "list", "Depths that trigger a milestone heal and meal."),
        ("dungeon", "milestone_heal", "int", "HP healed at a milestone depth."),
        ("dungeon", "milestone_nutrition", "int", "Nutrition added at a milestone depth."),
        ("dungeon", "early_depth_max", "int", "Last depth that uses early_depth_scatter_scale."),
        ("dungeon", "guarded_resource_room_min_depth", "int", "First depth that can roll a guarded cache room."),
        ("gameplay", "fov_radius", "int", "Field-of-view radius."),
        ("gameplay", "max_nutrition", "int", "Nutrition cap."),
        ("gameplay", "starving_threshold", "int", "Nutrition at or below which the starving effect applies."),
        ("gameplay", "base_nutrition_per_turn", "int", "Nutrition lost per tick."),
        ("gameplay", "hunger_enabled", "bool", "Enable hunger."),
        ("gameplay", "permadeath", "bool", "Delete the save on death."),
        ("gameplay", "identification_enabled", "bool", "Items must be identified."),
        ("encounters", "adventurer_min_depth", "int", "First depth that can roll an adventurer encounter."),
    ]
    for section, cfg_key, kind, description in config_knob_paths:
        value = (game_cfg.get(section, {}) or {}).get(cfg_key)
        knobs.append({
            "key": f"knob:{section}.{cfg_key}",
            "name": cfg_key,
            "knob_kind": "config",
            "section": section,
            "config_key": cfg_key,
            "value_kind": kind,
            "minimum": None,
            "maximum": None,
            "default": None,
            "current": value,
            "description": description,
            "exposed_to_llm": False,
            "reader": "config/game.yaml",
            "source": "config/game.yaml",
            "about": ["concept:system:difficulty-balance"],
        })

    monster_concepts = []
    tier_desc = {
        "minion": "Lowest tier; weakest monster in the depth tier mix.",
        "soldier": "Middle tier; standard monster.",
        "elite": "Strong tier; high power in the depth tier mix.",
        "boss": "Top tier; strongest monster in the roster (boss slot of the tier mix).",
    }
    tier_mix_text = "; ".join(
        f"depth {d}: " + "/".join(
            str(tier_counts_for_depth(d)[t]) for t in ("minion", "soldier", "elite", "boss")
        )
        for d in (1, 2, 3, 6, 11, 21)
    )
    for tier in MobTier:
        monster_concepts.append({
            "concept_type": "tier",
            "value": tier.value,
            "description": tier_desc.get(tier.value, "") +
                           (" Tier mix (minion/soldier/elite/boss) sums to 8 per floor: " + tier_mix_text + "."),
            "source": "src/domain/value_objects/core_types.py",
        })
    ai_types = {"aggressive", "commander"}
    for m in floor1_monsters:
        if m.get("ai_type"):
            ai_types.add(str(m["ai_type"]).strip().lower())
    ai_types |= _cache_monster_ai_types()
    for ai in sorted(ai_types):
        monster_concepts.append({
            "concept_type": "ai_type",
            "value": ai,
            "description": f"Monster AI type '{ai}' (stored on the template as ai_type; floor-1 templates and LLM roster monsters use it).",
            "source": "config/floor1_monsters.yaml",
        })
    roles = sorted({str(m.get("role")).strip().lower() for m in floor1_monsters if m.get("role")})
    for role in roles:
        monster_concepts.append({
            "concept_type": "role",
            "value": role,
            "description": f"Monster role '{role}' (floor-1 template role).",
            "source": "config/floor1_monsters.yaml",
        })
    for mob_type, catalog in MOB_BEHAVIOR_CATALOG.items():
        monster_concepts.append({
            "concept_type": "behavior",
            "value": mob_type,
            "description": f"Behavior catalog for mob type '{mob_type}'.",
            "actions": list(catalog.get("actions") or []),
            "conditions": list(catalog.get("conditions") or []),
            "source": "src/domain/value_objects/behavior_script.py",
        })

    def rule(key, name, text, scope, source, about, tags=None, meta=None):
        return {
            "key": "rule:" + key, "name": name, "text": text, "scope": scope,
            "source": source, "about": about, "tags": tags or [],
            "meta": meta or {},
        }

    validation_rules = [
        rule("validate_map_rooms", "Map validation: rooms required",
             "validate_map error: a map with no rooms is invalid ('Map has no rooms').",
             "map", "src/domain/services/map_builder.py",
             ["concept:system:map-dungeon", "concept:system:dm"]),
        rule("validate_map_stairs_on_floor", "Map validation: stairs on floor",
             "validate_map error: every stair must sit on a floor tile ('Stair at (x, y) is on a wall tile'); create_stair_down/create_stair_up raise ValueError when out of bounds or wall.",
             "map", "src/domain/services/map_builder.py",
             ["concept:system:map-dungeon"]),
        rule("validate_map_entities_on_floor", "Map validation: entities on floor",
             "validate_map error: every entity placement must be inside the map and on a floor tile ('Entity ... is on a wall or out of bounds').",
             "map", "src/domain/services/map_builder.py",
             ["concept:system:map-dungeon"]),
        rule("validate_map_reachability", "Map validation: room reachability",
             "validate_map error: 4-neighbour flood fill from rooms[0].center; every room centre must be reachable ('<n> room(s) are unreachable from entrance').",
             "map", "src/domain/services/map_builder.py",
             ["concept:system:map-dungeon"]),
        rule("validate_map_stair_warnings", "Map validation: stair warnings",
             "validate_map warnings (not errors): 'No downward stairs placed' when no stair down; 'No upward stairs placed' when no stair up.",
             "map", "src/domain/services/map_builder.py",
             ["concept:system:map-dungeon"]),
        rule("repair_map", "Map repair pass",
             "repair_map joins each unreachable room to the nearest reachable room with one L-shaped corridor (repeat up to rooms+1), snaps each off-floor entity to the nearest room floor tile, then validates again.",
             "map", "src/domain/services/map_builder.py",
             ["concept:system:map-dungeon", "concept:system:dm"]),
        rule("map_repair_acceptance", "Map acceptance after repair",
             "LLM map acceptance: validate_map must pass; if it fails, repair_map runs once and the map is accepted only when valid after repair; else reject and fall back to procedural generation (_last_map_gen = llm | procedural).",
             "map", "src/domain/services/llm_map_generator.py",
             ["concept:system:map-dungeon", "concept:system:dm", "concept:system:content-generation"]),
        # Room-id map prompt contract text (mosan: p_my4bnhg1_d05c4f)
        rule("map_prompt_constraints", "Map prompt constraints",
             "Map prompt rules: 4-8 rooms; width/height exact; rooms do not overlap (>=2 tile gap); rooms inside map bounds (x+width<=W, y+height<=H); corridors are [from_room_id, to_room_id] pairs; stairs and entities name a room_id; unknown room_id refs reject as invalid_refs; engine normalize_map_data computes corridor ends at room centres and places stairs/entities on room tiles; build_map_schema emits a room-ref example with 4 rooms.",
             "prompt", "src/domain/services/llm_map_generator.py",
             ["concept:system:map-dungeon", "concept:system:dm"]),
        rule("validate_floor_plan", "Floor plan validation",
             f"validate_floor_plan: non-dict returns standard; strategy must be in {', '.join(STRATEGIES)} else standard; tone/goal whitespace-collapsed and clipped on a word boundary to {TONE_MAX_CHARS}/{GOAL_MAX_CHARS} chars with an ellipsis; knobs pass validate_knob_overrides.",
             "floor-plan", "src/domain/value_objects/floor_plan.py",
             ["concept:system:dm", "concept:system:map-dungeon"]),
        rule("floor_plan_apply_limits", "Floor plan apply limits",
             f"Floor plan apply limits: scale_spawn_count clamps to {SPAWN_MIN}..{SPAWN_MAX} after pressure scaling plus the strategy spawn delta; item_count_for_floor clamps to {ITEM_MIN}..{ITEM_MAX}; the 5 floor-plan nodes hold the strategy table (spawn delta, item delta, item power scale, clue count).",
             "floor-plan", "src/domain/value_objects/floor_plan.py",
             ["concept:system:dm", "concept:system:difficulty-balance"]),
        rule("knob_overrides_clamp", "Knob override clamp",
             "validate_knob_overrides: only a mapping is read; unknown names dropped; bool and non-numeric values dropped; values clamped to knob [minimum, maximum]; int knobs rounded; float knobs rounded to 3 decimals.",
             "knob", "src/domain/value_objects/strategy_knobs.py",
             ["concept:system:dm"]),
        rule("theme_dials_clamp", "Theme dial clamp",
             f"theme_dials: alignment and grit clamped to {DIAL_MIN}..{DIAL_MAX} (invalid -> 0); genre trimmed and cut to {GENRE_MAX_CHARS} chars; defaults 0/0/empty; dials only reach prompts, never engine numbers.",
             "theme", "src/domain/value_objects/theme_dials.py",
             ["concept:system:dm", "concept:system:content-generation"]),
        rule("theme_prompt_constraints", "Level-theme prompt values",
             "Level-theme prompt: allowed values are listed once (not as pipe options inside the JSON example, which shows one value per field): tile_set one of cave, ruins, crypt, fungal, crystal, abyssal, temple, garden; room_types standard, vault, shrine, shop; monster_theme one of goblin, undead, demon, beast, elemental, abyssal; loot_theme one of martial, arcane, divine, primal; hazards zero or more of traps, lava, gas, darkness; clean+good dials ask for a bright area (temple or garden; clear fountain, gazebo, wandering trader, healing and blessing priest); first 3 tone_markers are appended to the description; name defaults 'Level <depth>'.",
             "prompt", "src/application/services/content_generator.py",
             ["concept:system:content-generation", "concept:system:dm"]),
        rule("theme_value_clamp", "Level-theme value clamp",
             "generate_level_theme: tile_set must be in ALLOWED_TILE_SETS else stone; loot_theme in ALLOWED_LOOT_THEMES else martial; monster_theme in VALID_MONSTER_THEMES else '' (then monster_theme_for_depth(depth)); hazards filtered to ALLOWED_HAZARDS, then clamped by dials (grit < 0 drops lava and darkness, alignment > 0 drops gas; an emptied list falls back to traps); pipe-joined option lists and unknown values are rejected; the raw reply validity is kept in last_theme_check for grounded design checks.",
             "theme", "src/application/services/content_generator.py",
             ["concept:system:content-generation", "concept:system:dm"]),
        rule("monster_theme_resolution", "Monster theme resolution",
             f"Monster theme resolution: keep the LLM monster_theme when it is in VALID_MONSTER_THEMES ({', '.join(sorted(VALID_MONSTER_THEMES))}), else use monster_theme_for_depth(depth); depth defaults: 1 spider_goblin, 2-3 goblin, 4-5 beast, 6-7 undead, 8-10 elemental, 11-15 undead, 16-20 elemental, 21-26 abyssal.",
             "roster", "src/domain/value_objects/depth_scaling.py",
             ["concept:system:content-generation", "concept:system:difficulty-balance"]),
        rule("roster_band_clamp", "Roster band and tier coercion",
             "generate_monster_roster: LLM roster (or depth default fallback) has each monster power clamped to depth_power_band and defense to depth_defense_band; tiers reassigned by power ranking to the depth tier mix counts (strongest = boss...); extra monsters become minion.",
             "roster", "src/application/services/content_generator.py",
             ["concept:system:content-generation", "concept:system:difficulty-balance", "concept:content:monster"],
             ["content:monster-rule"]),
    ]

    game_rules = [
        rule("combat_attack", "Combat attack roll",
             "CombatResolver.resolve_attack: melee range requires Manhattan distance <= 1; a d10 is rolled (1-10); natural 10 = CRITICAL hit, natural 1 = CRITICAL_FAIL; otherwise HIT when d10 + dex_reflex + power//2 + to_hit_bonus >= defender DV (defense_value); dex_reflex = (dex-10)//2 from attacker stats.",
             "game", "src/domain/services/combat_resolver.py", ["concept:system:combat"]),
        rule("combat_damage", "Combat damage and caps",
             "Combat damage on HIT/CRITICAL: weapon dice (default 1d6) + attacker power//2 + damage_bonus; CRITICAL doubles the total; subtract defender armor value (crit does not ignore AV); minimum damage 1; monster->player damage capped at max(1, player_max_hp//5); player->monster damage floored at max(1, (monster_max_hp+1)//2).",
             "game", "src/domain/services/combat_resolver.py", ["concept:system:combat"]),
        rule("energy_turn", "Energy and turn order",
             "EnergySystem: every tick each entity gains its speed energy; entities with energy >= 100 are eligible; next_actor picks the fastest eligible (ties random) and deducts 100; the player starts at 100 energy, monsters start at 0.",
             "game", "src/domain/services/energy_system.py", ["concept:system:energy-turn"]),
        rule("hunger", "Hunger and starvation",
             "SurvivalSystem: nutrition drops by base_nutrition_per_turn (1) per tick, clamped 0..max_nutrition (2000); at 0 nutrition the player loses 1 HP per tick; at <= starving_threshold (200) the starving effect (10) is applied.",
             "game", "src/application/game_session/systems.py", ["concept:system:energy-turn", "concept:system:game-session"]),
        rule("xp_level_up", "XP and level up",
             "XP and level up: a player kill gives victim.max_hp + victim.power*2 XP; Game.check_level_up loops while xp >= xp_to_next (starts 100, multiplied by 1.5 and truncated each level): level +1, skill_points +1, power +2, max_hp += class hp_per_level, hp restored.",
             "game", "src/application/game_session/game.py", ["concept:system:game-session", "concept:system:fuzion-stats"]),
        rule("fov", "Field of view",
             "FOVSystem: radius gameplay.fov_radius (8) using tcod FOV_BASIC on walkable tiles; explored tiles accumulate and stay remembered.",
             "game", "src/domain/services/fov_system.py", ["concept:system:fov-perception"]),
        rule("inventory_limits", "Inventory limits",
             "Inventory: capacity 26 items and max_weight 100; add_item fails when full or over weight.",
             "game", "src/domain/entities/core_entities.py", ["concept:system:inventory-items"]),
        rule("classes", "Player classes",
             "Player classes (config/game.yaml): warrior hp_per_level 10, skills power_attack/cleave/battle_shout/shield_block, str 14 con 13; cleric hp_per_level 8, skills heal/turn_undead/bless/divine_strike, wis 16; rogue hp_per_level 7, skills backstab/evasion/trap_disarm/poison_blade, dex 16; mage hp_per_level 5, skills fireball/magic_missile/shield/blink, int 16.",
             "game", "config/game.yaml", ["concept:system:fuzion-stats", "concept:system:game-session"]),
        rule("skills", "Class skills and skill points",
             "Class skills are listed in config/game.yaml classes (4 per class); level up grants 1 skill_point, and skills are stored on the player; no runtime skill activation action is wired in the game loop (skills are character data plus the fuzion attribute mapping).",
             "game", "config/game.yaml", ["concept:system:fuzion-stats"]),
        rule("status_effects", "Item effect strings and status effects",
             "Item effect strings: heal+N heals up to max_hp; nutrition+N adds up to max_nutrition; learn_spell+1 adds the spell name to known_skills; turn_undead+N sets effects['turn_undead'] = N*5 turns; magic_missile adds 'Magic Missile' to known_skills; spell_power+N sets effects['spell_power'] = N*10 turns; unknown well-formed effects consume the item with no effect; SurvivalSystem applies the 'starving' effect (10 turns) at nutrition <= starving_threshold.",
             "game", "src/domain/entities/core_entities.py", ["concept:system:combat", "concept:system:inventory-items"]),
        rule("death", "Death and endgame",
             "Death and endgame: permadeath is on (gameplay.permadeath true); a dead player sets death_cause to 'Killed by <attacker> at depth <depth>' or 'Starvation'/'Unknown', records a high score and deletes the save; killing the Warden of the Abyss at depth 26 sets death_cause 'Victory'.",
             "game", "src/application/game_session/game.py", ["concept:system:game-session", "concept:system:story-endgame"]),
        rule("dungeon_depths", "Dungeon depths and branches",
             "Dungeon structure: max_depth 26; branches main 1-15 (stone), catacombs 10-20 (crypt, unlock flag found_catacombs), abyss 20-26 (abyssal, unlock flag defeated_catacombs_boss); milestone depths [2, 3] give milestone_heal 60 and milestone_nutrition 200.",
             "game", "config/game.yaml", ["concept:system:map-dungeon", "concept:system:difficulty-balance"]),
    ]

    payload = {
        "game": {
            "name": game_cfg.get("game", {}).get("name", "DarkDelve"),
            "version": game_cfg.get("game", {}).get("version"),
            "max_depth": max_depth,
            "branches": branches,
            "floor1": f1,
            "durability": game_cfg.get("durability", {}),
            "difficulty": game_cfg.get("difficulty", {}),
        },
        "classes": classes,
        "items": items,
        "floor1_monsters": floor1_monsters,
        "mob_types": mob_types,
        "depths": depths,
        "floor_plans": floor_plans,
        "final_challenge": final,
        "guardian": guardian,
        "story": story,
        "item_rules": item_rules,
        "areas": areas,
        "knobs": knobs,
        "monster_concepts": monster_concepts,
        "validation_rules": validation_rules,
        "game_rules": game_rules,
    }
    json.dump(payload, sys.stdout, indent=1, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
