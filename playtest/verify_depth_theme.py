#!/usr/bin/env python3
"""
Play Tester verification harness for TASK_DEPTH_THEME (depth-aware monster power
scaling + themed dungeon levels). In-process only (no MCP server, no display).

Verifies:
  1. DEPTH SCALING  - depth_power_band + ContentGenerator.generate_monster_roster
                      (LLM forced to deterministic fallback) keeps every monster's
                      power inside the depth band and never boss-tier at shallow depth.
  2. LEVEL 2 GOBLIN HOME - Game.generate_level(2) places soldier/elite checkpoint
                      guards near BOTH stairs and minion supply mobs elsewhere.
  3. LEVEL 1 SPIDERS+GOBLINS - Game.generate_level(1) only spawns spider/goblin mobs.
  4. DEEPER THEME - monster_theme_for_depth(6/8/2) == undead/elemental/goblin.
  5. NO COMBAT REGRESSION - CombatResolver.resolve_attack respects CB-001 caps.

Telemetry is written to playtest/playtest_telemetry.json.
"""
import sys
import os
import json
import random
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

import darkdelve as dd
from darkdelve import (
    Game, Entity, MobTier, ContentGenerator, CombatResolver, CONFIG, Inventory,
)
from src.domain.value_objects.depth_scaling import (
    depth_power_band, monster_theme_for_depth,
)

# Tier -> intel_tier mapping used by Game._spawn_monster (see darkdelve.py:2972)
TIER_INT = {"minion": 1, "soldier": 2, "elite": 3, "boss": 4}
GUARD_INTS = {TIER_INT["soldier"], TIER_INT["elite"]}

random.seed(12345)

telemetry = {"tests": {}}


def make_forced_fallback_cg():
    """ContentGenerator whose LLM always returns None -> deterministic fallback + post-coercion."""
    cg = ContentGenerator(MagicMock(), MagicMock(), dict(CONFIG))
    cg.ollama.generate_json.return_value = None
    return cg


# ---------------------------------------------------------------------------
# 1. DEPTH SCALING
# ---------------------------------------------------------------------------
def test_depth_scaling():
    depths = [1, 2, 3, 5, 8, 12, 20]
    rows = {}
    overall_ok = True
    for d in depths:
        band = depth_power_band(d)  # max_depth=26, threat_bias=1.0 default
        theme = monster_theme_for_depth(d)
        cg = make_forced_fallback_cg()
        roster = cg.generate_monster_roster(theme, d, threat_bias=1.0)
        powers = [t.power for t in roster.mobs.values()]
        tiers = {t.tier.name: 0 for t in roster.mobs.values()}
        for t in roster.mobs.values():
            tiers[t.tier.name] += 1
        in_band = all(band[0] <= p <= band[1] for p in powers)
        max_p = max(powers)
        # Boss-tier leak only matters where the band ceiling is < 30.
        boss_leak = (band[1] < 30) and (max_p >= 30)
        ok = in_band and not boss_leak
        overall_ok = overall_ok and ok
        rows[d] = {
            "theme": theme,
            "band": list(band),
            "count": len(powers),
            "powers": powers,
            "tiers": tiers,
            "max_power": max_p,
            "all_in_band": in_band,
            "boss_tier_leak": boss_leak,
            "pass": ok,
        }
    telemetry["tests"]["depth_scaling"] = {"depths": rows, "pass": overall_ok}
    return overall_ok


# ---------------------------------------------------------------------------
# 4. DEEPER THEME (pure function checks)
# ---------------------------------------------------------------------------
def test_deeper_theme():
    checks = {
        6: "undead",
        8: "elemental",
        2: "goblin",
    }
    results = {}
    ok = True
    for d, expected in checks.items():
        got = monster_theme_for_depth(d)
        c_ok = got == expected
        ok = ok and c_ok
        results[d] = {"expected": expected, "got": got, "pass": c_ok}
    telemetry["tests"]["deeper_theme"] = {"checks": results, "pass": ok}
    return ok


# ---------------------------------------------------------------------------
# 2. LEVEL 2 GOBLIN HOME (Game integration)
# ---------------------------------------------------------------------------
def test_level2_goblin_home():
    g = Game()
    g.content_generator = make_forced_fallback_cg()
    g.dm_enabled = False
    g.player = Entity(
        x=0, y=0, char="@", name="Hero", blocks=True,
        hp=30, max_hp=30, power=5, defense=2, speed=100,
    )
    g.generate_level(2, "main")

    monsters = [e for e in g.entities if e is not g.player and e.blocks]
    stair_up = g.stair_up_pos
    stair_down = g.stair_down_pos

    def manhattan(a, b):
        return abs(a[0] - b[0]) + abs(a[1] - b[1])

    def guards_near(stair, radius=4):
        return [e for e in monsters
                if e.intel_tier in GUARD_INTS
                and manhattan((e.x, e.y), stair) <= radius]

    guards_up = guards_near(stair_up)
    guards_down = guards_near(stair_down)
    minions = [e for e in monsters if e.intel_tier == TIER_INT["minion"]]
    # supply = minions NOT adjacent to either stair (i.e. placed in other rooms)
    supply = [e for e in minions
              if manhattan((e.x, e.y), stair_up) > 3
              and manhattan((e.x, e.y), stair_down) > 3]
    bosses = [e for e in monsters if e.intel_tier == TIER_INT["boss"]]

    up_ok = len(guards_up) >= 2
    down_ok = len(guards_down) >= 2
    supply_ok = len(supply) >= 1
    theme_ok = (g.current_theme is not None
                and g.current_theme.monster_theme == "goblin")

    result = {
        "depth": 2,
        "monster_theme": g.current_theme.monster_theme if g.current_theme else None,
        "total_monsters": len(monsters),
        "stair_up_pos": list(stair_up),
        "stair_down_pos": list(stair_down),
        "guards_near_up": len(guards_up),
        "guards_near_down": len(guards_down),
        "minion_count": len(minions),
        "supply_in_other_rooms": len(supply),
        "boss_count": len(bosses),
        "up_ok": up_ok,
        "down_ok": down_ok,
        "supply_ok": supply_ok,
        "theme_ok": theme_ok,
        "sample_guard_dist_up": [manhattan((e.x, e.y), stair_up) for e in guards_up],
        "sample_guard_dist_down": [manhattan((e.x, e.y), stair_down) for e in guards_down],
        "pass": up_ok and down_ok and supply_ok and theme_ok,
    }
    telemetry["tests"]["level2_goblin_home"] = result
    return result["pass"]


# ---------------------------------------------------------------------------
# 3. LEVEL 1 SPIDERS + GOBLINS (Game integration)
# ---------------------------------------------------------------------------
def test_level1_spiders_goblins():
    g = Game()
    g.content_generator = make_forced_fallback_cg()
    g.dm_enabled = False
    g.player = Entity(
        x=0, y=0, char="@", name="Hero", blocks=True,
        hp=30, max_hp=30, power=5, defense=2, speed=100,
    )
    g.generate_level(1, "main")

    monsters = [e for e in g.entities if e is not g.player and e.blocks]
    allowed = {"Dungeon Guard", "Guard Sergeant", "Giant Spider", "Spider Queen"}
    off_theme = [e.name for e in monsters if e.name not in allowed]
    result = {
        "depth": 1,
        "total_monsters": len(monsters),
        "monster_names": sorted({e.name for e in monsters}),
        "off_theme_monsters": off_theme,
        "pass": len(off_theme) == 0 and len(monsters) > 0,
    }
    telemetry["tests"]["level1_spiders_goblins"] = result
    return result["pass"]


# ---------------------------------------------------------------------------
# 5. NO COMBAT REGRESSION (CB-001 caps)
# ---------------------------------------------------------------------------
def test_combat_regression():
    # Build a depth-2 roster and pull a minion (weak) and the boss (strong) template.
    cg = make_forced_fallback_cg()
    roster = cg.generate_monster_roster("goblin", 2, threat_bias=1.0)
    mobs = list(roster.mobs.values())
    boss = max(mobs, key=lambda t: t.power)
    minion = min(mobs, key=lambda t: t.power)

    player = Entity(
        x=5, y=5, char="@", name="Hero", blocks=True,
        hp=30, max_hp=30, power=5, defense=2, speed=100,
        inventory=Inventory(max_weight=100), xp=0,
    )
    cap = max(1, player.max_hp // 5)  # clamp_monster_damage cap

    def make_monster(tpl):
        return Entity(
            x=6, y=5, char=tpl.symbol, name=tpl.name, blocks=True,
            hp=tpl.hp, max_hp=tpl.hp, power=tpl.power, defense=tpl.defense,
            speed=100, intel_tier=TIER_INT.get(tpl.tier.value, 1),
        )

    # Monster (minion, low power) attacks player -> should be able to MISS (no auto-hit)
    minion_e = make_monster(minion)
    hits = 0
    misses = 0
    max_dmg_to_player = 0
    N = 600
    for _ in range(N):
        ev = CombatResolver.resolve_attack(minion_e, player, "1d6")
        if ev.result.name in ("HIT", "CRITICAL"):
            hits += 1
        else:
            misses += 1
        max_dmg_to_player = max(max_dmg_to_player, ev.damage)
    minion_miss_rate = misses / N

    # Monster (boss, max band power) attacks player -> always hits but damage clamped
    boss_e = make_monster(boss)
    boss_max_dmg = 0
    boss_hits = 0
    for _ in range(N):
        ev = CombatResolver.resolve_attack(boss_e, player, "1d6")
        if ev.result.name in ("HIT", "CRITICAL"):
            boss_hits += 1
        boss_max_dmg = max(boss_max_dmg, ev.damage)

    # Player attacks boss -> damage floored, sane
    player_max_dmg = 0
    for _ in range(N):
        ev = CombatResolver.resolve_attack(player, boss_e, "1d6")
        player_max_dmg = max(player_max_dmg, ev.damage)

    no_auto_hit = minion_miss_rate > 0.0   # low-power mob can miss => resolver not forced-hit
    dmg_clamped = (max_dmg_to_player <= cap) and (boss_max_dmg <= cap)
    sane_player_dmg = player_max_dmg <= boss_e.max_hp  # never absurd

    result = {
        "player_max_hp": player.max_hp,
        "monster_damage_cap": cap,
        "minion_power": minion.power,
        "boss_power": boss.power,
        "minion_miss_rate": round(minion_miss_rate, 3),
        "max_dmg_to_player_from_minion": max_dmg_to_player,
        "boss_hit_rate": round(boss_hits / N, 3),
        "max_dmg_to_player_from_boss": boss_max_dmg,
        "max_dmg_to_monster_from_player": player_max_dmg,
        "no_auto_hit": no_auto_hit,
        "damage_clamped_to_cap": dmg_clamped,
        "sane_player_damage": sane_player_dmg,
        "pass": no_auto_hit and dmg_clamped and sane_player_dmg,
    }
    telemetry["tests"]["combat_regression"] = result
    return result["pass"]


def main():
    results = {}
    try:
        results["depth_scaling"] = test_depth_scaling()
    except Exception as e:
        telemetry["tests"]["depth_scaling"] = {"error": repr(e)}
        results["depth_scaling"] = False
    try:
        results["deeper_theme"] = test_deeper_theme()
    except Exception as e:
        telemetry["tests"]["deeper_theme"] = {"error": repr(e)}
        results["deeper_theme"] = False
    try:
        results["level2_goblin_home"] = test_level2_goblin_home()
    except Exception as e:
        telemetry["tests"]["level2_goblin_home"] = {"error": repr(e)}
        results["level2_goblin_home"] = False
    try:
        results["level1_spiders_goblins"] = test_level1_spiders_goblins()
    except Exception as e:
        telemetry["tests"]["level1_spiders_goblins"] = {"error": repr(e)}
        results["level1_spiders_goblins"] = False
    try:
        results["combat_regression"] = test_combat_regression()
    except Exception as e:
        telemetry["tests"]["combat_regression"] = {"error": repr(e)}
        results["combat_regression"] = False

    overall = all(results.values())
    telemetry["overall_pass"] = overall
    telemetry["summary"] = results

    out_path = Path(__file__).parent / "playtest_telemetry.json"
    with open(out_path, "w") as f:
        json.dump(telemetry, f, indent=2, default=str)

    print("=" * 70)
    print("TASK_DEPTH_THEME VERIFICATION SUMMARY")
    print("=" * 70)
    for k, v in results.items():
        print(f"  [{ 'PASS' if v else 'FAIL' }] {k}")
    print(f"  OVERALL: {'PASS' if overall else 'FAIL'}")
    print(f"  telemetry -> {out_path}")
    return 0 if overall else 1


if __name__ == "__main__":
    sys.exit(main())
