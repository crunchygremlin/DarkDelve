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
    from src.domain.value_objects.depth_scaling import (
        depth_defense_band, depth_power_band, monster_theme_for_depth,
        tier_counts_for_depth,
    )
    from src.domain.value_objects.final_challenge import FINAL_CHALLENGE
    from src.domain.value_objects.floor_plan import STRATEGIES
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
    }
    json.dump(payload, sys.stdout, indent=1, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
