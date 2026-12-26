#!/usr/bin/env python3
"""Round 2 LLM interrogation: re-test failures and untested DM prompts.

Feeds the real prompt builders (map, roster, floor plan, clues, corpse lines,
run theme, content seeds) to the local Ollama model, scores each reply against
the prompt rules through the real parsers/builders, and tests prompt variants
for the failures found by the 2026-12-26 playtest and round 1.

Usage:
    venv/bin/python playtest/llm_interrogation_round2.py --dry-run
    venv/bin/python playtest/llm_interrogation_round2.py
    venv/bin/python playtest/llm_interrogation_round2.py --only map,roster
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import llm_interrogation as I  # noqa: E402
from src.application.services.content_generator import (  # noqa: E402
    ContentGenerator,
    _coerce_int,
    _coerce_item_int,
    _tier_power_ranges,
)
from src.application.services.content_seeder import ContentSeeder  # noqa: E402
from src.domain.agents.dungeon_master_agent import DungeonMasterAgent  # noqa: E402
from src.domain.entities.core_entities import MobRoster, coerce_mob_tier  # noqa: E402
from src.domain.services.content_generation_service import ContentGenerationService  # noqa: E402
from src.domain.services.level_design_service import LevelDesignService  # noqa: E402
from src.domain.services.llm_map_generator import (  # noqa: E402
    LLMMapGenerator,
    MapReferenceError,
    normalize_map_data,
)
from src.domain.services.map_builder import MapBuilder  # noqa: E402
from src.domain.value_objects.design_checks import (  # noqa: E402
    check_floor_plan,
    check_map_data,
)
from src.domain.value_objects.depth_scaling import (  # noqa: E402
    depth_defense_band,
    depth_power_band,
    tier_counts_for_depth,
)
from src.domain.value_objects.floor_plan import validate_floor_plan  # noqa: E402
from src.domain.value_objects.llm_logging import LLMLogger  # noqa: E402
from src.domain.value_objects.strategy_knobs import format_knobs_for_prompt  # noqa: E402
from src.infrastructure.repositories.content_repository import ContentRepository  # noqa: E402

REPORT_PATH = ROOT / "playtest/reports/llm-interrogation-round2-2026-12-26.json"
CONFIG_PATH = ROOT / "config/game.yaml"
CONTENT_DB = ROOT / "cache/content.db"

WIDTH, HEIGHT, DEPTH = I.WIDTH, I.HEIGHT, I.DEPTH
THEME = "A forgotten prison at the world's edge; something old waits below."
MOOD = "cynical"
MAP_DESC = (
    "Echoes of Despair dungeon, depth 2, main branch. "
    "A labyrinthine maze of shadowy corridors, with crumbling stone walls. "
    "Defeat the Spider Queen and claim her cursed treasure."
)
ALLOWED_MOODS = {"cynical", "hopeful", "desperate", "insane_hostile", "serene"}
CONTENT_TIERS = ("minion", "soldier", "elite", "boss")


# --------------------------------------------------------------------------
# Capture the exact prompts the game builds
# --------------------------------------------------------------------------

class _CaptureOllama:
    """Records prompts. generate returns a chosen reply; generate_json returns None."""

    def __init__(self, reply: str = "{}"):
        self.prompts: List[str] = []
        self.reply = reply

    def generate(self, prompt: str, **kwargs) -> str:
        self.prompts.append(prompt)
        return self.reply

    def generate_json(self, prompt: str, **kwargs):
        self.prompts.append(prompt)
        return None


class _NoCache:
    def get(self, key, prompt):
        return None

    def set(self, key, prompt, response, model):
        pass


def _config() -> dict:
    with open(CONFIG_PATH) as fh:
        return yaml.safe_load(fh) or {}


def _agent(cap: _CaptureOllama) -> DungeonMasterAgent:
    log_dir = tempfile.mkdtemp(prefix="dd_round2_llm_")
    logger = LLMLogger(log_dir=log_dir)
    level_design = LevelDesignService(logger, cap)
    return DungeonMasterAgent(cap, level_design, logger)


def _gen_capture() -> Tuple[ContentGenerator, _CaptureOllama]:
    cap = _CaptureOllama()
    cfg = {"llm": {"cache_enabled": False}, "dungeon": {"max_depth": 26}}
    return ContentGenerator(cap, _NoCache(), cfg), cap


def capture_prompts() -> Dict[str, str]:
    """Build every prompt from the real game code with realistic inputs."""
    prompts: Dict[str, str] = {}

    map_gen = LLMMapGenerator()
    prompts["map"] = map_gen.build_map_prompt(MAP_DESC, WIDTH, HEIGHT, DEPTH)

    cg, cap = _gen_capture()
    cg.generate_monster_roster("goblin", DEPTH, pressure=1.0)
    prompts["roster"] = cap.prompts[-1]

    cap_agent = _CaptureOllama()
    agent = _agent(cap_agent)
    cfg = _config()
    agent.design_floor_plan(
        depth=2, branch="main", pressure=1.0,
        theme=THEME, mood=MOOD, stones_taken=0, player_power=12,
        last_floor="Floor 1: dungeon entrance", knobs=format_knobs_for_prompt(cfg),
        player_stats="Level 1 Warrior, HP 32, Power 10", level_history="(none yet)",
        current_depth=1, current_mobs="Goblin Scout, Goblin Archer",
        previous_mobs="", dials="",
    )
    prompts["floor_plan"] = cap_agent.prompts[-1]

    cap_agent = _CaptureOllama()
    agent = _agent(cap_agent)
    agent.generate_clue_directives(
        depth=2, branch="main", max_clues=3,
        floor_goal="Defeat the Spider Queen and claim her cursed treasure.",
        tone="desperate",
    )
    prompts["clues"] = cap_agent.prompts[-1]

    cap_agent = _CaptureOllama()
    agent = _agent(cap_agent)
    agent.generate_corpse_lines(
        depth=2, branch="main", theme=THEME, mood=MOOD,
        dials="", tone_rules="", count=6,
    )
    prompts["corpse_lines"] = cap_agent.prompts[-1]

    cap_agent = _CaptureOllama()
    agent = _agent(cap_agent)
    # Do not persist the probe theme into the real entity memory file.
    agent._entity_memory_path = tempfile.mktemp(prefix="dd_round2_mem_", suffix=".json")
    agent.set_run_theme(logs_path=str(ROOT / "logs/does-not-exist.json"), max_depth=26)
    prompts["run_theme"] = cap_agent.prompts[-1]

    if CONTENT_DB.exists():
        conn = sqlite3.connect(f"file:{CONTENT_DB}?mode=ro", uri=True)
    else:
        conn = sqlite3.connect(":memory:")
        conn.execute(
            "CREATE TABLE generations (key TEXT PRIMARY KEY, prompt_hash TEXT, "
            "response TEXT, model TEXT, created_at TIMESTAMP, use_count INTEGER)"
        )
    seeder = ContentSeeder(ContentRepository(conn))
    prompts["content_items"] = seeder.build_item_prompt(
        ["martial", "arcane", "primal"], 3, "Unknown")
    prompts["content_monsters"] = seeder.build_monster_prompt(
        ["dungeon"], 2, 3, "Unknown")
    conn.close()
    return prompts


# --------------------------------------------------------------------------
# Prompt variants
# --------------------------------------------------------------------------

def map_bounds_prompt(base: str) -> str:
    extra = (
        "\nBOUNDS CHECK (do this before you answer):\n"
        f"- For every room compute x + width and y + height. "
        f"x + width must be {WIDTH} or less and y + height must be {HEIGHT} or less.\n"
        f"- A room with width 14 must start at x <= {WIDTH - 14}. "
        f"A room with height 10 must start at y <= {HEIGHT - 10}.\n"
        f"- If a room breaks a limit, move it left or up until it fits. "
        f"Never place a room past x={WIDTH - 1} or y={HEIGHT - 1}.\n"
    )
    return base.rstrip() + "\n" + extra


def map_four_rooms_prompt(base: str) -> str:
    return base.replace(
        "1. 4-8 rooms connected by corridors",
        "1. exactly 4 rooms connected by corridors (copy the example room positions)",
        1,
    )


def roster_strict_prompt(base: str) -> str:
    band = depth_power_band(DEPTH, 26, 1.0)
    counts = tier_counts_for_depth(DEPTH)
    ranges = _tier_power_ranges(counts, band)
    text = base.replace(
        "Each monster: name, symbol (ONE ASCII character, e.g. g, s, e, B; "
        "never the monster name), tier, hp, power, defense, speed, skills[], ai_type.",
        "Each monster: name, symbol (EXACTLY ONE ASCII letter: use g for minions, "
        "s for soldiers, e for the elite, B for the boss; never a word or two "
        "letters), tier, hp, power, defense, speed, skills[], ai_type.",
        1,
    )
    range_line = "; ".join(
        f"{tier} {ranges[tier][0]}-{ranges[tier][1]}"
        for tier in ("minion", "soldier", "elite", "boss")
    )
    text = text.replace(
        "Keep every power inside the slot range above; the boss has the highest power.",
        f"Keep every power inside the slot range above ({range_line}); the boss has "
        f"the highest power. Never put a minion above {ranges['minion'][1]}.",
        1,
    )
    return text


def roster_slot_choices_prompt(base: str) -> str:
    band = depth_power_band(DEPTH, 26, 1.0)
    ranges = _tier_power_ranges(tier_counts_for_depth(DEPTH), band)
    text = base
    for tier in ("minion", "soldier", "elite", "boss"):
        lo, hi = ranges[tier]
        choices = ", ".join(str(v) for v in range(lo, hi + 1))
        if tier != "boss":
            choices += f" ({hi + 1} is FORBIDDEN)"
        text = text.replace(
            f"{tier}, power {lo}-{hi}",
            f"{tier}, power MUST be one of: {choices}",
        )
    return text


def content_monsters_word_tier_prompt(base: str) -> str:
    text = base.replace(
        "TIER: 3 (1-5, higher is stronger)",
        "TIER: elite (use a word: minion, soldier, elite or boss)",
        1,
    )
    text = text.replace(
        "name, symbol (single ASCII char), tier (1-5), hp, power, defense, speed,\n"
        "skills (list of 1-3), ai_type (Aggressive/Defensive/Stealthy).",
        "name, symbol (ONE ASCII letter), tier (one of minion, soldier, elite, boss; "
        "a word, not a number), hp, power, defense, speed,\n"
        "skills (list of 1-3), ai_type (aggressive/defensive/stealthy).",
        1,
    )
    return text


def content_items_numeric_prompt(base: str) -> str:
    old = (
        "Each item must have: name, type (weapon/armor/potion/scroll/food/misc), "
        "rarity (common/uncommon/rare/epic/legendary),\n"
        "damage (if weapon), defense (if armor), description, special effect."
    )
    new = (
        "Each item must have: name, symbol (ONE ASCII letter), type "
        "(weapon/armor/potion/scroll/food/misc), rarity "
        "(common/uncommon/rare/epic/legendary),\n"
        "damage (integer, 0 if none), defense (integer, 0 if none), to_hit "
        "(integer, 0 if none), weight (integer), value (integer), description.\n"
        "Use whole numbers only, no dice notation such as d10+2."
    )
    return base.replace(old, new, 1)


# --------------------------------------------------------------------------
# Scoring through the real parsers/builders
# --------------------------------------------------------------------------

def score_map_engine(parsed: Any, parse_ok: bool) -> Tuple[Dict[str, bool], Dict[str, Any]]:
    keys = ["parse_ok", "room_refs_ok", "rooms_4_to_8", "rooms_no_overlap",
            "rooms_in_bounds", "engine_first_valid", "engine_valid",
            "stairs_up_down"]
    checks: Dict[str, bool] = {"parse_ok": bool(parse_ok and isinstance(parsed, dict))}
    details: Dict[str, Any] = {"errors": [], "violations": [],
                               "out_of_bounds": [], "rooms": 0,
                               "models_rooms": []}
    if isinstance(parsed, dict) and isinstance(parsed.get("rooms"), list):
        details["models_rooms"] = parsed.get("rooms")
    if not checks["parse_ok"]:
        for k in keys[1:]:
            checks[k] = False
        checks["all_rules_pass"] = False
        return checks, details

    details["parse_error"] = None
    try:
        data = normalize_map_data(parsed)
        checks["room_refs_ok"] = True
    except MapReferenceError as exc:
        checks["room_refs_ok"] = False
        checks["all_rules_pass"] = False
        details["errors"] = [str(exc)]
        for k in keys[2:]:
            checks[k] = False
        return checks, details
    except Exception as exc:  # noqa: BLE001
        checks["room_refs_ok"] = False
        checks["all_rules_pass"] = False
        details["errors"] = [f"{type(exc).__name__}: {exc}"]
        for k in keys[2:]:
            checks[k] = False
        return checks, details

    pc = check_map_data(data, WIDTH, HEIGHT)
    vios = list(pc.get("violations") or [])
    details["violations"] = vios
    checks["rooms_4_to_8"] = "rooms_out_of_range" not in vios and 4 <= len(data.get("rooms", [])) <= 8
    checks["rooms_no_overlap"] = "rooms_overlap" not in vios
    checks["rooms_in_bounds"] = "coords_out_of_bounds" not in vios and "size_mismatch" not in vios
    diag = I.map_diagnostics(data)
    details["out_of_bounds"] = diag.get("out_of_bounds", [])
    try:
        builder = MapBuilder.from_map_data(data)
        v1 = builder.validate_map()
        checks["engine_first_valid"] = bool(v1.get("valid"))
        if not v1.get("valid"):
            builder.repair_map()
        vf = builder.validate_map()
        checks["engine_valid"] = bool(vf.get("valid"))
        dirs = {s.direction for s in builder.stairs}
        checks["stairs_up_down"] = {"up", "down"} <= dirs
        details["rooms"] = len(builder.rooms)
        details["stairs"] = sorted(dirs)
        details["engine_errors"] = list(v1.get("errors") or [])
        details["after_repair_errors"] = list(vf.get("errors") or [])
    except Exception as exc:  # noqa: BLE001
        checks["engine_first_valid"] = False
        checks["engine_valid"] = False
        checks["stairs_up_down"] = False
        details["errors"].append(f"{type(exc).__name__}: {exc}")
    checks["all_rules_pass"] = all(
        checks[k] for k in keys if k != "engine_valid")
    return checks, details


def score_roster_engine(cg: ContentGenerator, parsed: Any,
                        parse_ok: bool, theme: str = "goblin") -> Tuple[Dict[str, bool], Dict[str, Any]]:
    raw_checks, details = I.score_roster(parsed, parse_ok, theme=theme, depth=DEPTH)
    checks = dict(raw_checks)
    keys = I.ROSTER_RULE_KEYS + [
        "unique_names", "engine_count_ok", "engine_tiers_ok",
        "engine_powers_ok", "engine_accepted", "engine_coercion_clean",
    ]
    engine: Dict[str, Any] = {"parsed": False}
    if checks["parse_ok"]:
        mobs = [m for m in parsed.get("mobs", []) if isinstance(m, dict)]
        names = [str(m.get("name", "")).strip().lower() for m in mobs]
        checks["unique_names"] = bool(
            names and len(names) == len(mobs) and len(set(names)) == len(names))
        try:
            roster = MobRoster()
            roster.add_mobs_from_dict(mobs)
            band = depth_power_band(DEPTH, 26, 1.0)
            def_band = depth_defense_band(DEPTH, 26, 1.0)
            counts = tier_counts_for_depth(DEPTH)
            coercion = cg._coerce_roster_to_band(roster, band, def_band, counts)
            tiers: Dict[str, int] = {}
            for t in roster.mobs.values():
                name = t.tier.name.lower()
                tiers[name] = tiers.get(name, 0) + 1
            powers = [t.power for t in roster.mobs.values()]
            engine = {
                "parsed": True, "mobs": len(roster.mobs), "tiers": tiers,
                "powers_ok": all(band[0] <= p <= band[1] for p in powers),
                "tiers_ok": tiers == counts,
                "count_ok": len(roster.mobs) == sum(counts.values()),
                "coercion": coercion,
            }
        except Exception as exc:  # noqa: BLE001
            engine = {"parsed": False, "error": str(exc)}
        checks["engine_count_ok"] = bool(engine.get("count_ok"))
        checks["engine_tiers_ok"] = bool(engine.get("tiers_ok"))
        checks["engine_powers_ok"] = bool(engine.get("powers_ok"))
        checks["engine_accepted"] = bool(
            engine.get("parsed") and engine.get("count_ok")
            and engine.get("tiers_ok") and engine.get("powers_ok"))
        checks["engine_coercion_clean"] = bool(
            engine.get("coercion") == {"power_clamped": 0, "defense_clamped": 0,
                                       "tiers_changed": 0})
    else:
        for k in keys[1:]:
            checks[k] = False
    checks["all_rules_pass"] = all(checks.get(k) for k in keys)
    details = {**details, "engine": engine}
    return checks, details


def score_floor_plan(parsed: Any, parse_ok: bool) -> Tuple[Dict[str, bool], Dict[str, Any]]:
    checks: Dict[str, bool] = {"parse_ok": bool(parse_ok and isinstance(parsed, dict))}
    details: Dict[str, Any] = {}
    if not checks["parse_ok"]:
        for k in ("strategy_valid", "tone_fit", "goal_fit", "knobs_known",
                  "knobs_in_range"):
            checks[k] = False
        checks["all_rules_pass"] = False
        return checks, details
    chk = check_floor_plan(parsed)
    plan = validate_floor_plan(parsed)
    checks.update({
        "strategy_valid": bool(chk.get("strategy_valid")),
        "tone_fit": bool(chk.get("tone_chars")) and not chk.get("tone_trimmed"),
        "goal_fit": bool(chk.get("goal_chars")) and not chk.get("goal_trimmed"),
        "knobs_known": int(chk.get("knobs_dropped") or 0) == 0,
        "knobs_in_range": int(chk.get("knobs_clamped") or 0) == 0,
    })
    checks["all_rules_pass"] = all(checks.values())
    details = {
        "check": chk, "engine_strategy": plan.strategy,
        "engine_tone": plan.tone, "engine_goal": plan.goal,
        "engine_knobs": plan.knobs,
    }
    return checks, details


def score_clues(parsed: Any, parse_ok: bool, max_clues: int = 3) -> Tuple[Dict[str, bool], Dict[str, Any]]:
    keys = ["parse_ok", "clues_is_list", "has_clues", "count_within_max",
            "kinds_valid", "text_nonempty", "text_len_ok"]
    checks: Dict[str, bool] = {"parse_ok": bool(parse_ok and isinstance(parsed, dict))}
    details: Dict[str, Any] = {}
    if not checks["parse_ok"]:
        for k in keys[1:]:
            checks[k] = False
        checks["all_rules_pass"] = False
        return checks, details
    raw = parsed.get("clues")
    clues = [c for c in raw if isinstance(c, dict)] if isinstance(raw, list) else []
    kinds = [str(c.get("kind", "")) for c in clues]
    texts = [str(c.get("text", "")) for c in clues]
    checks.update({
        "clues_is_list": isinstance(raw, list),
        "has_clues": len(clues) >= 1,
        "count_within_max": isinstance(raw, list) and len(clues) <= max_clues,
        "kinds_valid": bool(clues) and all(k in ("note", "mural", "bark") for k in kinds),
        "text_nonempty": bool(clues) and all(t.strip() for t in texts),
        "text_len_ok": bool(clues) and all(len(t) <= 80 for t in texts),
    })
    checks["all_rules_pass"] = all(checks.get(k) for k in keys)
    from src.domain.value_objects.clue_directive import ClueDirective
    engine = [ClueDirective(kind=str(c.get("kind", "note")),
                            text=str(c.get("text", "")),
                            depth=DEPTH,
                            target_mob=str(c.get("target_mob", "")))
              for c in clues]
    details = {
        "raw_clues": raw, "kinds": kinds,
        "text_lengths": [len(t) for t in texts],
        "engine_texts": [c.text for c in engine],
        "truncated": sum(1 for t in texts if len(t) > 80),
        "clues_after_max": clues[:max_clues],
    }
    return checks, details


def score_corpse_lines(parsed: Any, parse_ok: bool, count: int = 6) -> Tuple[Dict[str, bool], Dict[str, Any]]:
    keys = ["parse_ok", "lines_is_list", "count_exact", "all_nonempty",
            "no_newlines", "len_le_180"]
    checks: Dict[str, bool] = {"parse_ok": bool(parse_ok and isinstance(parsed, dict))}
    details: Dict[str, Any] = {}
    if not checks["parse_ok"]:
        for k in keys[1:]:
            checks[k] = False
        checks["all_rules_pass"] = False
        return checks, details
    raw = parsed.get("lines")
    lines = [str(x).strip() for x in raw] if isinstance(raw, list) else []
    nonempty = [x for x in lines if x]
    checks.update({
        "lines_is_list": isinstance(raw, list),
        "count_exact": len(nonempty) == count,
        "all_nonempty": bool(nonempty) and len(nonempty) == len(lines),
        "no_newlines": bool(nonempty) and all("\n" not in x and "\r" not in x for x in nonempty),
        "len_le_180": bool(nonempty) and all(len(x) <= 180 for x in nonempty),
    })
    checks["all_rules_pass"] = all(checks.get(k) for k in keys)
    details = {"lines": lines, "lengths": [len(x) for x in lines],
               "engine_lines": nonempty[:count]}
    return checks, details


def score_run_theme(parsed: Any, parse_ok: bool) -> Tuple[Dict[str, bool], Dict[str, Any]]:
    keys = ["parse_ok", "has_theme", "theme_one_line", "theme_len_ok",
            "mood_valid"]
    checks: Dict[str, bool] = {"parse_ok": bool(parse_ok and isinstance(parsed, dict))}
    details: Dict[str, Any] = {}
    if not checks["parse_ok"]:
        for k in keys[1:]:
            checks[k] = False
        checks["all_rules_pass"] = False
        return checks, details
    theme = parsed.get("theme")
    mood = parsed.get("mood")
    theme_str = str(theme) if isinstance(theme, str) else ""
    checks.update({
        "has_theme": bool(theme_str.strip()),
        "theme_one_line": bool(theme_str.strip()) and "\n" not in theme_str and "\r" not in theme_str,
        "theme_len_ok": bool(theme_str.strip()) and len(theme_str.strip()) <= 160,
        "mood_valid": isinstance(mood, str) and mood.strip().lower() in ALLOWED_MOODS,
    })
    checks["all_rules_pass"] = all(checks.get(k) for k in keys)
    details = {"theme": theme, "mood": mood,
               "theme_len": len(theme_str.strip())}
    return checks, details


def _int_parseable(value: Any) -> bool:
    """True when _coerce_int would parse the value without falling back to 0."""
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, str):
        s = value.strip().lower()
        for noise in (",", "+", "lbs", "lb", "gold"):
            s = s.replace(noise, "")
        s = s.strip()
        if not s:
            return False
        try:
            int(s)
            return True
        except ValueError:
            try:
                int(float(s))
                return True
            except ValueError:
                return False
    return False


def score_content_monsters(parsed: Any, parse_ok: bool,
                           requested: int = 2) -> Tuple[Dict[str, bool], Dict[str, Any]]:
    keys = ["parse_ok", "mobs_is_list", "count_exact", "names_present",
            "symbol_single_ascii", "tier_word_valid", "stats_int",
            "engine_tier_ok"]
    checks: Dict[str, bool] = {"parse_ok": bool(parse_ok and isinstance(parsed, dict))}
    details: Dict[str, Any] = {}
    if not checks["parse_ok"]:
        for k in keys[1:]:
            checks[k] = False
        checks["all_rules_pass"] = False
        return checks, details
    raw = parsed.get("mobs")
    mobs = [m for m in raw if isinstance(m, dict)] if isinstance(raw, list) else []
    names = [str(m.get("name", "")).strip() for m in mobs]
    symbols = [m.get("symbol") for m in mobs]
    raw_tiers = [m.get("tier") for m in mobs]
    tier_words = [str(t).strip().lower() if isinstance(t, str) else None for t in raw_tiers]
    # Current game.py content loop: numeric tiers are not MobTier names, so they
    # become MINION. Proposed mapping: 1 minion, 2 soldier, 3 elite, 4+ boss.
    numeric_map = {1: "minion", 2: "soldier", 3: "elite", 4: "boss", 5: "boss"}
    intended = []
    for t in raw_tiers:
        if isinstance(t, (int, float)) and not isinstance(t, bool):
            intended.append(numeric_map.get(int(t)))
        elif isinstance(t, str):
            intended.append(t.strip().lower() if t.strip().lower() in CONTENT_TIERS else None)
        else:
            intended.append(None)
    current_engine = [coerce_mob_tier(t).value for t in raw_tiers]
    checks.update({
        "mobs_is_list": isinstance(raw, list),
        "count_exact": len(mobs) == requested and len(mobs) == len(raw or []),
        "names_present": bool(mobs) and all(names),
        "symbol_single_ascii": bool(mobs) and all(
            isinstance(s, str) and len(s) == 1 and ord(s) < 128 for s in symbols),
        "tier_word_valid": bool(mobs) and all(t in CONTENT_TIERS for t in tier_words),
        "stats_int": bool(mobs) and all(
            all(_int_parseable(m.get(k)) for k in ("hp", "power", "defense", "speed"))
            for m in mobs),
        "engine_tier_ok": bool(mobs) and all(
            cur != "minion" or want == "minion"
            for cur, want in zip(current_engine, intended)) and all(intended),
    })
    checks["all_rules_pass"] = all(checks.get(k) for k in keys)
    details = {
        "raw_tiers": raw_tiers, "tier_words": tier_words,
        "intended_tiers": intended, "current_engine_tiers": current_engine,
        "mobs": mobs,
    }
    return checks, details


def score_content_items(parsed: Any, parse_ok: bool,
                        requested: int = 3) -> Tuple[Dict[str, bool], Dict[str, Any]]:
    keys = ["parse_ok", "items_is_list", "count_exact", "names_present",
            "types_valid", "symbol_single_ascii", "fields_complete",
            "numeric_fields_ok"]
    checks: Dict[str, bool] = {"parse_ok": bool(parse_ok and isinstance(parsed, dict))}
    details: Dict[str, Any] = {}
    if not checks["parse_ok"]:
        for k in keys[1:]:
            checks[k] = False
        checks["all_rules_pass"] = False
        return checks, details
    from src.domain.value_objects.core_types import ItemType
    raw = parsed.get("items")
    items = [it for it in raw if isinstance(it, dict)] if isinstance(raw, list) else []
    names = [str(it.get("name", "")).strip() for it in items]
    types = [str(it.get("type", "")).strip().lower() for it in items]
    symbols = [it.get("symbol") for it in items]
    required = ("name", "type", "symbol", "damage", "defense", "weight",
                "value", "description")
    missing: Dict[str, int] = {}
    for field in required:
        miss = sum(1 for it in items if field not in it or it.get(field) in (None, ""))
        if miss:
            missing[field] = miss
    numeric_fields = ("damage", "defense", "to_hit", "weight", "value")
    unparseable: Dict[str, int] = {}
    for field in numeric_fields:
        bad = sum(1 for it in items
                  if field in it and it.get(field) not in (None, "")
                  and not _int_parseable(it.get(field)))
        if bad:
            unparseable[field] = bad
    type_ok = []
    for t in types:
        try:
            ItemType(t)
            type_ok.append(True)
        except ValueError:
            type_ok.append(False)
    checks.update({
        "items_is_list": isinstance(raw, list),
        "count_exact": len(items) == requested and len(items) == len(raw or []),
        "names_present": bool(items) and all(names),
        "types_valid": bool(items) and all(type_ok),
        "symbol_single_ascii": bool(items) and all(
            isinstance(s, str) and len(s) == 1 and ord(s) < 128 for s in symbols),
        "fields_complete": bool(items) and not missing,
        "numeric_fields_ok": bool(items) and not unparseable,
    })
    checks["all_rules_pass"] = all(checks.get(k) for k in keys)
    details = {
        "missing_fields": missing, "unparseable_fields": unparseable,
        "types": types,
        "coerced_damage": [_coerce_item_int(it.get("damage", 0)) for it in items],
        "coerced_stats": [
            {f: _coerce_item_int(it.get(f, 0), 1 if f in ("weight", "value") else 0)
             for f in numeric_fields}
            for it in items
        ],
        "items": items,
    }
    return checks, details


# --------------------------------------------------------------------------
# Sample runner
# --------------------------------------------------------------------------

def run_variant(kind: str, name: str, prompt: str, n: int,
                cg: Optional[ContentGenerator] = None,
                rule_keys: Optional[List[str]] = None) -> Dict[str, Any]:
    samples: List[dict] = []
    for i in range(n):
        raw, meta = I.call_ollama(prompt)
        parsed, err = I.parse_json_reply(raw)
        if kind == "content_items" and parsed is None:
            # Content items use the real ContentGenerationService parser,
            # which cleans +N JSON numbers from a local model reply.
            alt = ContentGenerationService._parse_json_response(raw)
            if alt is not None:
                parsed, err = alt, None
        parse_ok = err is None
        checks: Dict[str, bool]
        details: Dict[str, Any]
        if kind == "map":
            checks, details = score_map_engine(parsed, parse_ok)
        elif kind == "roster":
            assert cg is not None
            checks, details = score_roster_engine(cg, parsed, parse_ok)
        elif kind == "floor_plan":
            checks, details = score_floor_plan(parsed, parse_ok)
        elif kind == "clues":
            checks, details = score_clues(parsed, parse_ok)
        elif kind == "corpse_lines":
            checks, details = score_corpse_lines(parsed, parse_ok)
        elif kind == "run_theme":
            checks, details = score_run_theme(parsed, parse_ok)
        elif kind == "content_monsters":
            checks, details = score_content_monsters(parsed, parse_ok)
        elif kind == "content_items":
            checks, details = score_content_items(parsed, parse_ok)
        else:
            raise ValueError(kind)
        samples.append({
            "i": i, "raw": raw, "parse_error": err, "parsed": parsed,
            "checks": checks, "details": details, "meta": meta,
        })
        failed = [k for k, v in checks.items() if not v and k != "all_rules_pass"]
        print(f"[{kind}:{name}] {i + 1}/{n} parse={checks.get('parse_ok')} "
              f"all={checks.get('all_rules_pass')} failed={failed} "
              f"lat={meta.get('latency_ms')}ms", flush=True)
    keys = rule_keys or [k for k in samples[0]["checks"] if k != "all_rules_pass"]
    summary = I.summarize_samples(samples, [k for k in keys if k != "parse_ok"])
    return {
        "prompt": prompt, "prompt_sha256": I.sha16(prompt), "n": n,
        "fmt": None, "params": {}, "samples": samples, "summary": summary,
    }


def write_markdown(path: Path, report: dict) -> None:
    lines: List[str] = [
        "# Local DM LLM interrogation",
        "",
        f"- Date: {report['meta']['timestamp']}",
        f"- Model: `{report['meta']['model']}` ({report['meta']['model_details']})",
        f"- Params: {json.dumps(report['meta']['params'])}",
        f"- Playtest evidence: {report['meta'].get('playtest_report', '')}",
        "",
        "## Rule pass rates",
        "",
    ]
    for kind, variants in report["variants"].items():
        first = next(iter(variants.values()))
        keys = list(first["summary"]["rules"].keys())
        lines += [f"### {kind}", "",
                  "| Variant | Samples | " + " | ".join(keys) + " |",
                  "|---|" + "---:|" * len(keys)]
        for vname, record in variants.items():
            summ = record["summary"]
            cells = [I.pct(summ["rules"][k]["pass"], summ["rules"][k]["n"])
                     if k in summ["rules"] else "-" for k in keys]
            lines.append(f"| {vname} | {summ['n']} | " + " | ".join(cells) + " |")
        lines.append("")
    lines += ["## Prompt variants", ""]
    base_prompts = {kind: next(iter(group.values()))["prompt"]
                    for kind, group in report["variants"].items()}
    for kind, group in report["variants"].items():
        for vname, record in group.items():
            changed = record["prompt"] != base_prompts[kind]
            lines.append(
                f"- {kind}:{vname}: chars={len(record['prompt'])} "
                f"sha={record['prompt_sha256']} changed={changed}")
    lines += ["", "## Violation examples", ""]
    for kind, group in report["variants"].items():
        for vname, record in group.items():
            shown = 0
            for s in record["samples"]:
                if s["checks"].get("all_rules_pass"):
                    continue
                failed = [k for k, v in s["checks"].items()
                          if not v and k != "all_rules_pass"]
                lines.append(f"- {kind}/{vname} sample {s['i']}: failed {failed}")
                d = s.get("details", {})
                if kind == "map":
                    lines.append("  - violations: " + json.dumps(d.get("violations")))
                    if d.get("out_of_bounds"):
                        lines.append("  - out of bounds: " + json.dumps(d["out_of_bounds"][:3]))
                elif kind == "roster":
                    lines.append("  - roster: " + json.dumps({
                        k: d.get(k) for k in ("symbols", "powers", "tiers_raw", "engine")}))
                elif kind == "floor_plan":
                    lines.append("  - check: " + json.dumps(d.get("check")))
                elif kind == "clues":
                    lines.append("  - clues: " + json.dumps({
                        k: d.get(k) for k in ("kinds", "text_lengths", "raw_clues")}))
                elif kind == "corpse_lines":
                    lines.append("  - lines: " + json.dumps(d.get("lines")))
                elif kind == "run_theme":
                    lines.append("  - theme/mood: " + json.dumps({
                        "theme": d.get("theme"), "mood": d.get("mood")}))
                elif kind == "content_monsters":
                    lines.append("  - tiers: " + json.dumps({
                        k: d.get(k) for k in ("raw_tiers", "intended_tiers",
                                              "current_engine_tiers")}))
                elif kind == "content_items":
                    lines.append("  - item gaps: " + json.dumps({
                        k: d.get(k) for k in ("missing_fields", "unparseable_fields",
                                              "coerced_damage", "types")}))
                shown += 1
                if shown >= 2:
                    break
    path.write_text("\n".join(lines) + "\n")


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

DEFAULT_N = {
    "map": 4, "roster": 4, "floor_plan": 3, "clues": 3,
    "corpse_lines": 3, "run_theme": 3,
    "content_monsters": 3, "content_items": 3,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--only", default="", help="comma list of kinds to run")
    parser.add_argument("--variant", default="", help="comma list of variant names to run")
    parser.add_argument("--samples", type=int, default=0, help="override sample count")
    parser.add_argument("--out", default=str(REPORT_PATH))
    args = parser.parse_args()

    prompts = capture_prompts()
    roster_cg, _ = _gen_capture()
    # A roster cg instance used only for coercion scoring (fresh each run).
    coerce_cg = ContentGenerator(_CaptureOllama(), _NoCache(),
                                 {"llm": {"cache_enabled": False},
                                  "dungeon": {"max_depth": 26}})

    plan: Dict[str, Dict[str, str]] = {
        "map": {
            "current": prompts["map"],
            "bounds_check": map_bounds_prompt(prompts["map"]),
            "four_rooms": map_four_rooms_prompt(prompts["map"]),
        },
        "roster": {
            "current": prompts["roster"],
            "strict_symbol_ranges": roster_strict_prompt(prompts["roster"]),
            "slot_choices": roster_slot_choices_prompt(prompts["roster"]),
        },
        "floor_plan": {"current": prompts["floor_plan"]},
        "clues": {"current": prompts["clues"]},
        "corpse_lines": {"current": prompts["corpse_lines"]},
        "run_theme": {"current": prompts["run_theme"]},
        "content_monsters": {
            "current": prompts["content_monsters"],
            "word_tier": content_monsters_word_tier_prompt(prompts["content_monsters"]),
        },
        "content_items": {
            "current": prompts["content_items"],
            "numeric_fields": content_items_numeric_prompt(prompts["content_items"]),
        },
    }

    if args.dry_run:
        for kind, group in plan.items():
            for name, prompt in group.items():
                print(f"prompt {kind}:{name} chars={len(prompt)} sha={I.sha16(prompt)}")
                assert len(prompt) > 80
        assert "BOUNDS CHECK" in plan["map"]["bounds_check"]
        assert "exactly 4 rooms" in plan["map"]["four_rooms"]
        assert "BOUNDS CHECK" in prompts["map"]
        assert "g for minions, s for soldiers, e for the elite, B for the boss" in prompts["roster"]
        assert "TIER: 3 (elite" in plan["content_monsters"]["word_tier"]
        assert "no dice notation" in plan["content_items"]["numeric_fields"]
        # The applied game prompts now carry these rules.
        assert "minion, soldier, elite, boss" in prompts["content_monsters"]
        assert "no dice notation" in prompts["content_items"]
        assert "symbol (ONE ASCII letter)" in prompts["content_items"]
        # Valid examples pass through the real scoring paths.
        valid_map = json.loads(I.build_map_schema(WIDTH, HEIGHT))
        mchecks, _ = score_map_engine(valid_map, True)
        assert mchecks["all_rules_pass"], mchecks
        bad_map = json.loads(json.dumps(valid_map))
        bad_map["rooms"][-1]["x"] = 75
        bad_map["rooms"][-1]["width"] = 14
        bchecks, bdetails = score_map_engine(bad_map, True)
        # The engine clamps the bad room, so the map still builds; the raw
        # prompt check still names the model violation.
        assert bchecks["all_rules_pass"], bchecks
        assert bdetails["models_rooms"][-1]["x"] == 75, bdetails
        assert check_map_data(bad_map, WIDTH, HEIGHT)["coords_in_bounds"] is False
        valid_roster = {"mobs": [
            {"name": f"Goblin {i}", "symbol": s, "tier": t, "hp": 8, "power": p,
             "defense": 0, "speed": 100, "skills": [], "ai_type": "aggressive"}
            for i, (s, t, p) in enumerate([
                ("g", "minion", 9), ("a", "minion", 10), ("w", "minion", 11),
                ("s", "soldier", 12), ("f", "soldier", 13), ("b", "soldier", 12),
                ("e", "elite", 14), ("B", "boss", 17),
            ])
        ]}
        rchecks, _ = score_roster_engine(coerce_cg, valid_roster, True)
        assert rchecks["all_rules_pass"], rchecks
        good_plan = {"strategy": "quiet", "tone": "calm", "goal": "Find the gate.",
                     "knobs": {"level_drift_rate": 0.1}}
        pchecks, _ = score_floor_plan(good_plan, True)
        assert pchecks["all_rules_pass"], pchecks
        bad_plan = {"strategy": "rush", "tone": "x" * 90, "goal": "Find gate.",
                    "knobs": {"made_up_knob": 4}}
        bpchecks, _ = score_floor_plan(bad_plan, True)
        assert not bpchecks["all_rules_pass"], bpchecks
        good_clues = {"clues": [
            {"kind": "note", "text": "The stones remember the first wardens.", "target_mob": ""},
            {"kind": "bark", "text": "They always dig down.", "target_mob": "goblin"},
        ]}
        cchecks, _ = score_clues(good_clues, True)
        assert cchecks["all_rules_pass"], cchecks
        bad_clues = {"clues": [{"kind": "speech", "text": "x" * 100}]}
        bcchecks, _ = score_clues(bad_clues, True)
        assert not bcchecks["all_rules_pass"], bcchecks
        good_corpse = {"lines": ["A quiet end.", "The walls keep it.", "Dust settles.",
                                 "No song for this one.", "The dark drinks deep.",
                                 "Another name lost."]}
        clchecks, _ = score_corpse_lines(good_corpse, True)
        assert clchecks["all_rules_pass"], clchecks
        good_theme = {"theme": "A forgotten prison below the hill.",
                      "mood": "cynical"}
        tchecks, _ = score_run_theme(good_theme, True)
        assert tchecks["all_rules_pass"], tchecks
        bad_theme = {"theme": "line one\nline two", "mood": "angry"}
        btchecks, _ = score_run_theme(bad_theme, True)
        assert not btchecks["all_rules_pass"], btchecks
        good_mobs = {"mobs": [
            {"name": "Bone Rat", "symbol": "r", "tier": "minion", "hp": 4,
             "power": 9, "defense": 0, "speed": 100, "skills": [], "ai_type": "aggressive"},
            {"name": "Grave Knight", "symbol": "K", "tier": "elite", "hp": 20,
             "power": 14, "defense": 3, "speed": 90, "skills": ["slash"], "ai_type": "defensive"},
        ]}
        cmchecks, _ = score_content_monsters(good_mobs, True)
        assert cmchecks["all_rules_pass"], cmchecks
        numeric_mobs = json.loads(json.dumps(good_mobs))
        numeric_mobs["mobs"][0]["tier"] = 1
        numeric_mobs["mobs"][1]["tier"] = 3
        nmchecks, nmdetails = score_content_monsters(numeric_mobs, True)
        assert not nmchecks["all_rules_pass"], nmchecks
        assert nmchecks["engine_tier_ok"], nmdetails
        assert nmdetails["current_engine_tiers"] == ["minion", "elite"], nmdetails
        good_items = {"items": [
            {"name": f"Item {i}", "type": "weapon", "symbol": "/", "damage": 2,
             "defense": 0, "to_hit": 1, "weight": 3, "value": 20,
             "description": "A plain blade."}
            for i in range(3)
        ]}
        ichecks, _ = score_content_items(good_items, True)
        assert ichecks["all_rules_pass"], ichecks
        print("dry-run ok")
        return 0

    kinds = ([k.strip() for k in args.only.split(",") if k.strip()]
             if args.only else list(plan.keys()))
    for kind in kinds:
        assert kind in plan, f"unknown kind {kind}"

    if REPORT_PATH.exists() and args.out == str(REPORT_PATH):
        try:
            report = json.loads(Path(args.out).read_text())
        except Exception:
            report = {}
    else:
        report = {}
    if not report:
        report = {
            "meta": {
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "model": I.MODEL,
                "model_details": "",
                "params": I.BASE_PARAMS,
                "ollama_url": I.OLLAMA_URL,
                "playtest_report": "playtest/reports/dm-run-2026-12-26-long.json",
            },
            "variants": {},
        }
    report["meta"]["timestamp"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")

    only_variants = {v.strip() for v in args.variant.split(",") if v.strip()}
    for kind in kinds:
        group: Dict[str, Any] = {}
        for vname, prompt in plan[kind].items():
            if only_variants and vname not in only_variants:
                continue
            n = args.samples or DEFAULT_N[kind]
            rule_keys = {
                "map": ["parse_ok", "room_refs_ok", "rooms_4_to_8",
                        "rooms_no_overlap", "rooms_in_bounds",
                        "engine_first_valid", "engine_valid", "stairs_up_down"],
                "roster": I.ROSTER_RULE_KEYS + [
                    "unique_names", "engine_count_ok", "engine_tiers_ok",
                    "engine_powers_ok", "engine_accepted",
                    "engine_coercion_clean"],
                "floor_plan": ["parse_ok", "strategy_valid", "tone_fit",
                               "goal_fit", "knobs_known", "knobs_in_range"],
                "clues": ["parse_ok", "clues_is_list", "has_clues",
                          "count_within_max", "kinds_valid", "text_nonempty",
                          "text_len_ok"],
                "corpse_lines": ["parse_ok", "lines_is_list", "count_exact",
                                 "all_nonempty", "no_newlines", "len_le_180"],
                "run_theme": ["parse_ok", "has_theme", "theme_one_line",
                              "theme_len_ok", "mood_valid"],
                "content_monsters": ["parse_ok", "mobs_is_list", "count_exact",
                                     "names_present", "symbol_single_ascii",
                                     "tier_word_valid", "stats_int",
                                     "engine_tier_ok"],
                "content_items": ["parse_ok", "items_is_list", "count_exact",
                                 "names_present", "types_valid",
                                 "symbol_single_ascii", "fields_complete",
                                 "numeric_fields_ok"],
            }[kind]
            group[vname] = run_variant(kind, vname, prompt, n,
                                       cg=coerce_cg, rule_keys=rule_keys)
        report["variants"][kind] = group

    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, default=str) + "\n")
    write_markdown(out_path.with_suffix(".md"), report)
    print(f"wrote {out_path} and {out_path.with_suffix('.md')}")
    for kind in kinds:
        for vname, rec in report["variants"][kind].items():
            rules = rec["summary"]["rules"]
            brief = " ".join(
                f"{k}={I.pct(v['pass'], v['n'])}"
                for k, v in rules.items()
                if k in ("parse_ok", "all_rules_pass") or not k.startswith("engine") is False
            )
            print(f"SUMMARY {kind}:{vname} n={rec['summary']['n']} {brief}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
