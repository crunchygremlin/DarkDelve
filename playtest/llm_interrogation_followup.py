#!/usr/bin/env python3
"""Follow-up LLM interrogation: exact game prompt, room-id topology, tier bands.

Merges the new variants into playtest/reports/llm-interrogation-2026-12-26.json
and rewrites the markdown summary. Use --dry-run to check the room-ref converter
without calling Ollama.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import llm_interrogation as I  # noqa: E402

REPORT_PATH = ROOT / "playtest/reports/llm-interrogation-2026-12-26.json"


def room_refs_prompt() -> str:
    return """You are a dungeon architect. Design a roguelike dungeon floor layout.

DESCRIPTION: dungeon, depth 2, main branch.

MAP DIMENSIONS: 80 x 43
DEPTH: 2

Design a dungeon with:
1. 4-8 rooms connected by corridors
2. Stairs up (near entrance) and stairs down (far from entrance)
3. Entity placements appropriate to depth 2

Do NOT calculate corridor, stair or entity coordinates. Give room_id names only; the engine fills the exact coordinates.
Return ONLY valid JSON in this exact format:
{
  "width": 80,
  "height": 43,
  "rooms": [
    {"x": 3, "y": 3, "width": 14, "height": 10, "room_id": "entrance"},
    {"x": 25, "y": 3, "width": 14, "height": 10, "room_id": "room_2"},
    {"x": 25, "y": 23, "width": 14, "height": 10, "room_id": "room_3"},
    {"x": 47, "y": 23, "width": 14, "height": 10, "room_id": "exit"}
  ],
  "corridors": [["entrance", "room_2"], ["room_2", "room_3"], ["room_3", "exit"]],
  "stairs": [{"room_id": "entrance", "direction": "up"}, {"room_id": "exit", "direction": "down"}],
  "entities": [{"room_id": "room_2", "type": "goblin", "name": "Goblin Scout"}]
}

Rules:
- "width" must be 80 and "height" must be 43
- 4-8 rooms; rooms must not overlap (leave at least 2 tiles gap)
- Rooms must be inside the map: x + width <= 80 and y + height <= 43
- "corridors" is a list of [from_room_id, to_room_id] pairs; connect every room to the entrance
- Stairs must name a room_id; entities must name a room_id
- Use only room_id names that appear in "rooms"
"""


def room_refs_to_map(parsed, width: int = I.WIDTH, height: int = I.HEIGHT):
    """Turn room-id references into concrete map coordinates with no model arithmetic."""
    info = {"valid_room_refs": False, "rooms": 0, "corridors": 0,
            "stairs": 0, "entities": 0}
    if not isinstance(parsed, dict):
        return None, info
    rooms = []
    by_id = {}
    for idx, r in enumerate(parsed.get("rooms") or []):
        if not isinstance(r, dict):
            continue
        x, y, w, h = (I.to_int(r.get(k)) for k in ("x", "y", "width", "height"))
        if None in (x, y, w, h):
            continue
        rid = str(r.get("room_id") or f"room_{idx + 1}")
        rooms.append({"x": x, "y": y, "width": w, "height": h, "room_id": rid})
        by_id[rid] = (x, y, w, h)
    refs_ok = bool(rooms)
    corridors = []
    for item in parsed.get("corridors") or []:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            a, b = str(item[0]), str(item[1])
        elif isinstance(item, dict):
            a, b = str(item.get("start")), str(item.get("end"))
        else:
            refs_ok = False
            continue
        if a not in by_id or b not in by_id:
            refs_ok = False
            continue
        ax, ay, aw, ah = by_id[a]
        bx, by, bw, bh = by_id[b]
        corridors.append({"start": [ax + aw // 2, ay + ah // 2],
                          "end": [bx + bw // 2, by + bh // 2], "width": 1})
    stairs = []
    for st in parsed.get("stairs") or []:
        if not isinstance(st, dict):
            refs_ok = False
            continue
        rid = str(st.get("room_id", ""))
        if rid not in by_id:
            refs_ok = False
            continue
        x, y, w, h = by_id[rid]
        stairs.append({"x": x + (1 if w > 2 else 0), "y": y + (1 if h > 2 else 0),
                       "direction": str(st.get("direction", "down")).lower()})
    entities = []
    for en in parsed.get("entities") or []:
        if not isinstance(en, dict):
            refs_ok = False
            continue
        rid = str(en.get("room_id", ""))
        if rid not in by_id:
            refs_ok = False
            continue
        x, y, w, h = by_id[rid]
        entities.append({"x": x + w // 2, "y": y + h // 2,
                         "type": en.get("type", "goblin"),
                         "name": en.get("name", "Goblin")})
    data = {"width": width, "height": height, "rooms": rooms,
            "corridors": corridors, "stairs": stairs, "entities": entities}
    info.update({"valid_room_refs": refs_ok, "rooms": len(rooms),
                 "corridors": len(corridors), "stairs": len(stairs),
                 "entities": len(entities)})
    return data, info


def tier_slots_bands_prompt() -> str:
    band = I.depth_power_band(I.DEPTH, 26, 1.0)
    def_band = I.depth_defense_band(I.DEPTH, 26, 1.0)
    counts = I.tier_counts_for_depth(I.DEPTH)
    ranges = {"minion": "9-11", "soldier": "12-13", "elite": "14-15", "boss": "16-17"}
    slots = []
    idx = 1
    for tier in ("minion", "soldier", "elite", "boss"):
        for _ in range(counts.get(tier, 0)):
            slots.append(f"slot {idx}: {tier}, power {ranges[tier]}")
            idx += 1
    return (
        f"Create exactly {sum(counts.values())} monsters for a goblin level at depth {I.DEPTH}.\n"
        "The dungeon is themed 'goblin'. ALL monsters must be goblin-type creatures "
        "- no off-theme creatures.\n"
        f"HARD POWER LIMIT: every 'power' integer MUST be inside [{band[0]}, {band[1]}]. "
        f"Never write a power above {band[1]} or below {band[0]}. Every 'defense' integer "
        f"MUST be inside [{def_band[0]}, {def_band[1]}].\n"
        f"Tier mix (REQUIRED, exactly): {counts['minion']} minion, {counts['soldier']} soldier, "
        f"{counts['elite']} elite, {counts['boss']} boss ({sum(counts.values())} total).\n"
        "Use this slot table, one monster per slot, in order (tier, allowed power):\n"
        + "\n".join(slots) + "\n"
        "Put the slot's tier name (minion, soldier, elite or boss) as a string in each "
        "monster's 'tier' field.\n"
        "Keep every power inside the slot range above; the boss has the highest power.\n"
        "Each monster: name, symbol (ONE ASCII character, e.g. g, s, e, B; never the "
        "monster name), tier, hp, power, defense, speed, skills[], ai_type.\n"
        "Return JSON: {\"mobs\": [8 objects]}"
    )


def run_room_refs(n: int) -> dict:
    prompt = room_refs_prompt()
    samples = []
    for i in range(n):
        raw, meta = I.call_ollama(prompt)
        parsed, err = I.parse_json_reply(raw)
        data, info = room_refs_to_map(parsed)
        checks, details = I.score_map(data, err is None and isinstance(parsed, dict))
        dirs = set()
        if isinstance(parsed, dict):
            for st in parsed.get("stairs") or []:
                if isinstance(st, dict):
                    dirs.add(str(st.get("direction", "")).lower())
        checks["room_refs_valid"] = bool(info["valid_room_refs"])
        checks["stairs_up_and_down"] = {"up", "down"} <= dirs
        checks["all_rules_pass"] = (
            checks["all_rules_pass"] and checks["room_refs_valid"]
            and checks["stairs_up_and_down"]
        )
        samples.append({
            "i": i, "raw": raw, "parse_error": err,
            "parsed": data if data else parsed,
            "model_reply": parsed,
            "checks": checks,
            "details": {**details, "ref_info": info,
                        "model_reply": parsed},
            "meta": meta,
        })
        print(f"[map:room_refs] {i + 1}/{n} parse={checks['parse_ok']} "
              f"refs={info['valid_room_refs']} all={checks['all_rules_pass']}",
              flush=True)
    return {
        "prompt": prompt, "prompt_sha256": I.sha16(prompt), "n": n,
        "fmt": None, "params": {}, "samples": samples,
        "summary": I.summarize_samples(
            samples, I.MAP_RULE_KEYS + ["room_refs_valid", "stairs_up_and_down"]),
    }


def main() -> int:
    if "--dry-run" in sys.argv:
        example = {
            "width": 80, "height": 43,
            "rooms": [
                {"x": 3, "y": 3, "width": 14, "height": 10, "room_id": "entrance"},
                {"x": 25, "y": 3, "width": 14, "height": 10, "room_id": "room_2"},
                {"x": 25, "y": 23, "width": 14, "height": 10, "room_id": "room_3"},
                {"x": 47, "y": 23, "width": 14, "height": 10, "room_id": "exit"},
            ],
            "corridors": [["entrance", "room_2"], ["room_2", "room_3"],
                          ["room_3", "exit"]],
            "stairs": [{"room_id": "entrance", "direction": "up"},
                       {"room_id": "exit", "direction": "down"}],
            "entities": [{"room_id": "room_2", "type": "goblin", "name": "Goblin"}],
        }
        data, info = room_refs_to_map(example)
        checks, details = I.score_map(data, True)
        print("room_refs converter checks:", json.dumps(checks))
        print("info:", json.dumps(info))
        assert checks["all_rules_pass"] and info["valid_room_refs"], checks
        assert not I.score_map(example, True)[0]["all_rules_pass"]  # raw refs are not a map
        print("tier prompt chars:", len(tier_slots_bands_prompt()))
        print("dry-run ok")
        return 0

    report = json.loads(REPORT_PATH.read_text())
    I.rescore_report(report)
    print("rescored existing report", flush=True)
    new_variants = report["variants"]

    # 1. The exact depth-2 prompt the game built for seed 20260605.
    map_gen = I.LLMMapGenerator()
    game_prompt = map_gen.build_map_prompt(
        "dungeon, depth 2, main branch.", I.WIDTH, I.HEIGHT, I.DEPTH)
    new_variants["map"]["game_exact"] = I.run_simple_variant(
        "map", "game_exact", game_prompt, 4)
    # 2. Room-id topology: the engine converts ids to centre coordinates.
    new_variants["map"]["room_refs"] = run_room_refs(4)
    # 3. Roster slot table with explicit per-tier power ranges inside the band.
    new_variants["roster"]["tier_slots_bands"] = I.run_simple_variant(
        "roster", "tier_slots_bands", tier_slots_bands_prompt(), 4)
    # 4. Bright tile options under clean + good dials.
    bright_base, _line, bright_vals = I.theme_prompt_with_dials(grit=-2, alignment=2)
    new_variants["theme"]["bright_clean_good"] = I.run_simple_variant(
        "theme", "bright_clean_good", I.theme_bright_prompt(bright_base), 3,
        score_kwargs={"allowed_tiles": I.EXTENDED_TILE_SETS,
                      "dial_values": bright_vals},
    )

    I.attach_interrogation_summary(report)
    REPORT_PATH.write_text(json.dumps(report, indent=2, default=str) + "\n")
    I.write_markdown(REPORT_PATH.with_suffix(".md"), report)
    print(f"wrote {REPORT_PATH}", flush=True)
    for kind in ("map", "roster", "theme"):
        for name in ("game_exact", "room_refs", "tier_slots_bands", "bright_clean_good"):
            rec = report["variants"][kind].get(name)
            if not rec:
                continue
            rules = rec["summary"]["rules"]
            brief = " ".join(f"{k}={I.pct(v['pass'], v['n'])}"
                             for k, v in rules.items() if k in (
                                 "parse_ok", "all_rules_pass", "room_refs_valid",
                                 "power_in_band", "tier_mix_exact", "single_tile_set"))
            print(f"SUMMARY {kind}:{name} n={rec['summary']['n']} {brief}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
