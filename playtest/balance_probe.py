#!/usr/bin/env python3
"""Measure DarkDelve's difficulty curve without an LLM.

Two modes:

    python playtest/balance_probe.py --accuracy
        Print, per depth, the player's chance to hit the generated roster and
        the monsters' chance to hit the player. This is the mechanism behind
        the death curve: hit chance, not damage, is what collapses.

    python playtest/balance_probe.py --survival --seeds 8 --turns 300
        Run the deterministic SmartExplorationAgent from depth 1 in parallel
        and report where runs end. Same policy, so two runs of this are a
        before/after comparison.

Neither mode touches Ollama or the GPU.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _new_game(seed: int):
    """Initialise a deterministic game with no local model."""
    import darkdelve
    from unittest.mock import patch

    darkdelve.CONFIG["dungeon_master"]["enabled"] = False
    darkdelve.CONFIG["game"]["seed"] = seed
    random.seed(seed)
    np.random.seed(seed)
    with patch.object(darkdelve.EmbeddedOllama, "start", return_value=False):
        game = darkdelve.Game()
        game.initialize()
    game.endgame_choice = "leave"
    return game


def _hit_chance(attack_bonus: int, defense_value: int) -> float:
    """Chance for a d10 attack to land, using CombatResolver's rules."""
    hits = 0
    for roll in range(1, 11):
        if roll == 1:
            continue
        if roll == 10 or roll + attack_bonus >= defense_value:
            hits += 1
    return hits / 10.0


def accuracy_report(depths: list[int]) -> list[dict]:
    game = _new_game(20260605)
    player = game.player
    rows = []
    try:
        for depth in depths:
            if depth > 1:
                for step in range(2, depth + 1):
                    game.generate_level(step, "main")
            monsters = [e for e in game.entities if e is not player and e.blocks and e.is_alive]
            if not monsters:
                continue
            player_atk = player.power // 2 + player.to_hit_bonus
            monster_dv = [m.defense_value for m in monsters]
            player_hit = sum(_hit_chance(player_atk, dv) for dv in monster_dv) / len(monster_dv)
            monster_hit = sum(
                _hit_chance(m.power // 2, player.defense_value) for m in monsters
            ) / len(monsters)
            rows.append(
                {
                    "depth": depth,
                    "player_level": player.level,
                    "player_power": player.power,
                    "player_max_hp": player.max_hp,
                    "monster_count": len(monsters),
                    "monster_dv": round(sum(monster_dv) / len(monster_dv), 1),
                    "player_hit_pct": round(player_hit * 100, 1),
                    "monster_hit_pct": round(monster_hit * 100, 1),
                    "monster_damage_cap": max(1, player.max_hp // 5),
                }
            )
    finally:
        game.cleanup()
    return rows


def _survival_run(job: tuple[int, int, int]) -> dict:
    seed, max_turns, start_depth = job
    from unittest.mock import patch

    game = _new_game(seed)
    from playtest.smart_playtest import SmartExplorationAgent

    try:
        if start_depth > 1:
            for depth in range(2, start_depth + 1):
                game.generate_level(depth, "main")
            game.turn = 0
            game.state.turn = 0
        agent = SmartExplorationAgent(game=game, seed=seed)
        turns = 0
        sleep_target = "src.application.game_session.game.time.sleep"
        with patch(sleep_target):
            while game.running and game.player.is_alive and turns < max_turns:
                action = agent.decide().action
                game.main_loop(action=action, render_to_stdout=False)
                turns += 1
        player = game.player
        return {
            "seed": seed,
            "status": "died" if not player.is_alive else (
                "max_turns" if turns >= max_turns else "ended"
            ),
            "depth": game.state.depth,
            "turns": turns,
            "kills": game.state.kills,
            "level": player.level,
            "power": player.power,
            "max_hp": player.max_hp,
            "death_cause": game.state.death_cause,
        }
    finally:
        game.cleanup()


def survival_report(seeds: int, max_turns: int, workers: int, start_depth: int) -> dict:
    jobs = [(20260601 + offset, max_turns, start_depth) for offset in range(seeds)]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        runs = list(pool.map(_survival_run, jobs))
    depths = [r["depth"] for r in runs]
    return {
        "runs": runs,
        "summary": {
            "count": len(runs),
            "died": sum(1 for r in runs if r["status"] == "died"),
            "max_turns": sum(1 for r in runs if r["status"] == "max_turns"),
            "deaths_by_depth": {
                d: sum(1 for r in runs if r["depth"] == d and r["status"] == "died")
                for d in sorted(set(depths))
                if any(r["depth"] == d and r["status"] == "died" for r in runs)
            },
            "median_turns": sorted(r["turns"] for r in runs)[len(runs) // 2],
            "median_level": sorted(r["level"] for r in runs)[len(runs) // 2],
            "median_power": sorted(r["power"] for r in runs)[len(runs) // 2],
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accuracy", action="store_true")
    parser.add_argument("--survival", action="store_true")
    parser.add_argument("--depths", default="1,2,3,4,6,8,10,14,18,22,26")
    parser.add_argument("--seeds", type=int, default=8)
    parser.add_argument("--turns", type=int, default=300)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--start-depth", type=int, default=1)
    parser.add_argument("--json-out", default="")
    args = parser.parse_args()

    payload: dict = {}
    if args.accuracy:
        rows = accuracy_report([int(d) for d in args.depths.split(",") if d.strip()])
        header = (f"{'depth':>5} {'lvl':>3} {'power':>5} {'maxhp':>5} {'mobs':>4} "
                  f"{'mob_dv':>6} {'you_hit%':>8} {'they_hit%':>9} {'dmg_cap':>7}")
        print(header)
        print("-" * len(header))
        for r in rows:
            print(f"{r['depth']:>5} {r['player_level']:>3} {r['player_power']:>5} "
                  f"{r['player_max_hp']:>5} {r['monster_count']:>4} {r['monster_dv']:>6} "
                  f"{r['player_hit_pct']:>8} {r['monster_hit_pct']:>9} {r['monster_damage_cap']:>7}")
        payload["accuracy"] = rows

    if args.survival:
        result = survival_report(args.seeds, args.turns, args.workers, args.start_depth)
        print(json.dumps(result["summary"], indent=2, sort_keys=True))
        print(json.dumps(result["runs"], indent=2, sort_keys=True))
        payload["survival"] = result

    if args.json_out:
        Path(args.json_out).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        print(f"wrote {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
