#!/usr/bin/env python3
"""Run one DarkDelve playtest with the DM LLM and record design checks.

Drives the deterministic SmartExplorationAgent through a seeded game, with the
Dungeon Master LLM optionally enabled, and writes one JSON report with the run
outcome (including death_cause and killed_by) plus the grounded design checks
from src/domain/value_objects/design_checks.py.

Usage:
    venv/bin/python playtest/dm_run.py --seed 20260605 --turns 200 --llm \
        --map-gen --out playtest/reports/dm-run-2026-12-25.json
"""

from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def killed_by_from(death_cause: Any) -> Any:
    """Parse the killer name from a death cause string."""
    if not death_cause:
        return None
    match = re.search(r"killed by (.+?)(?: at depth\b|$)", str(death_cause), re.I)
    return match.group(1).strip() if match else None


OLLAMA_TAGS_URL = "http://127.0.0.1:11434/api/tags"


def _ollama_ready(url: str = OLLAMA_TAGS_URL) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False


def ensure_ollama(timeout: int = 30) -> bool:
    """Check Ollama and start `ollama serve` when it is down.

    Keeps one Ollama process alive across the seeds (mosan: p_my3lxzq4_5af552).
    """
    if _ollama_ready():
        return True
    log_path = PROJECT_ROOT / "logs" / "ollama-serve.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log = open(log_path, "ab")
    subprocess.Popen(
        ["ollama", "serve"],
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _ollama_ready():
            return True
        time.sleep(0.5)
    return False


def _wait_for_floor_prep(game: Any, depth: int, flags: Dict[str, bool],
                         timeout: float) -> bool:
    """Let the background DM worker finish the next floor's plan and map.

    A human player spends real time on a floor before taking the stairs; this
    loop gives the async DM requests the same room so the design checks see
    the prepared plan and map at the next floor (mosan: p_my3lxzq4_5af552).

    A timed-out wait records a missing floor plan in the run data
    (mosan: p_my3lxzpl_b45845).
    """
    dm_config = game.config.get("dungeon_master", {})
    want_plan = bool(dm_config.get("enable_floor_plan", True))
    want_map = bool(flags.get("enable_map_generation", False))
    if not want_plan and not want_map:
        return True
    deadline = time.time() + max(0.0, timeout)
    while True:
        game._process_llm_responses()
        has_plan = bool(game._pending_floor_plans.get(depth)) or not want_plan
        has_map = bool(game._pending_next_map.get(depth)) or not want_map
        if has_plan and has_map:
            return True
        if time.time() >= deadline:
            return False
        time.sleep(0.25)


def _new_game(seed: int, llm: bool, flags: Dict[str, bool],
              dials: Dict[str, Any], player_class: str):
    import darkdelve
    from unittest.mock import patch

    config = darkdelve.CONFIG
    config["dungeon_master"]["enabled"] = bool(llm)
    if llm:
        for key, value in flags.items():
            config["dungeon_master"][key] = bool(value)
        if dials:
            config["dungeon_master"]["theme_dials"].update(dials)
    config["game"]["seed"] = seed
    random.seed(seed)
    np.random.seed(seed)
    if not llm:
        with patch.object(darkdelve.EmbeddedOllama, "start", return_value=False):
            game = darkdelve.Game()
            game.state.player_class = player_class
            game.initialize()
    else:
        game = darkdelve.Game()
        game.state.player_class = player_class
        game.initialize()
    return game


def run_one(seed: int, turns: int, llm: bool, player_class: str,
            start_depth: int, flags: Dict[str, bool],
            dials: Dict[str, Any], prep_timeout: float = 180.0,
            endgame_choice: str = "leave") -> Dict[str, Any]:
    from unittest.mock import patch

    game = _new_game(seed, llm, flags, dials, player_class)
    game.endgame_choice = endgame_choice
    from playtest.smart_playtest import SmartExplorationAgent

    try:
        if start_depth > 1:
            for depth in range(2, start_depth + 1):
                game.generate_level(depth, "main")
            game.turn = 0
            game.state.turn = 0
        agent = SmartExplorationAgent(game=game, seed=seed)
        played = 0
        sleep_target = "src.application.game_session.game.time.sleep"
        waited_depth = None
        while game.running and game.player.is_alive and played < turns:
            if llm and game.state.depth != waited_depth:
                waited_depth = game.state.depth
                if not _wait_for_floor_prep(game, waited_depth + 1, flags, prep_timeout):
                    print(f"seed {seed}: floor prep for depth {waited_depth + 1} timed out")
            with patch(sleep_target):
                action = agent.decide().action
                game.main_loop(action=action, render_to_stdout=False)
            played += 1
        player = game.player
        status = "died" if not player.is_alive else (
            "max_turns" if played >= turns else "ended"
        )
        checks = list(getattr(game, "design_checks", None) or [])
        from src.domain.value_objects.design_checks import summarize_design_checks
        summary = summarize_design_checks(checks)
        death_cause = getattr(game.state, "death_cause", None)
        entity_memory = None
        if getattr(game, "dm_enabled", False) and getattr(game, "dm_agent", None) is not None:
            entity_memory = game.dm_agent.get_entity_memory().to_dict()
        return {
            "seed": seed,
            "policy": "SmartExploration",
            "status": status,
            "outcome": status,
            "depth": game.state.depth,
            "start_depth": start_depth,
            "turns": played,
            "kills": game.state.kills,
            "level": player.level,
            "power": player.power,
            "max_hp": player.max_hp,
            "death_cause": death_cause,
            "killed_by": killed_by_from(death_cause),
            "victory": death_cause == "Victory",
            "endgame_choice": endgame_choice,
            "entity_memory": entity_memory,
            "llm": bool(llm),
            "flags": dict(flags),
            "dials": dict(dials),
            "design_checks": {"summary": summary, "floors": checks},
        }
    finally:
        game.cleanup()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20260605)
    parser.add_argument("--seeds", default="", help="comma list of seeds (overrides --seed)")
    parser.add_argument("--turns", type=int, default=200)
    parser.add_argument("--llm", action="store_true", help="enable the DM LLM (Ollama)")
    parser.add_argument("--player-class", default="warrior")
    parser.add_argument("--start-depth", type=int, default=1)
    parser.add_argument("--endgame-choice", choices=("leave", "free", "A", "B"),
                        default="leave", help="endgame branch when the Warden falls")
    parser.add_argument("--map-gen", action="store_true", help="enable LLM map generation")
    parser.add_argument("--content-gen", action="store_true", help="enable LLM floor content")
    parser.add_argument("--corpse-lines", action="store_true", help="enable corpse-line pool")
    parser.add_argument("--alignment", type=int, default=None)
    parser.add_argument("--grit", type=int, default=None)
    parser.add_argument("--genre", default=None)
    parser.add_argument("--prep-timeout", type=float, default=180.0,
                        help="max seconds to wait for the next floor plan/map per floor")
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    seeds = [int(s) for s in args.seeds.split(",") if s.strip()] if args.seeds else [args.seed]
    flags = {
        "enable_map_generation": args.map_gen,
        "enable_content_generation": args.content_gen,
        "enable_corpse_lines": args.corpse_lines,
    }
    dials: Dict[str, Any] = {}
    if args.alignment is not None:
        dials["alignment"] = args.alignment
    if args.grit is not None:
        dials["grit"] = args.grit
    if args.genre is not None:
        dials["genre"] = args.genre

    if args.llm and not ensure_ollama():
        print("warning: Ollama is not responding; LLM runs will fall back",
              file=sys.stderr)

    runs: List[Dict[str, Any]] = []
    for seed in seeds:
        runs.append(run_one(seed, args.turns, args.llm, args.player_class,
                            args.start_depth, flags, dials, args.prep_timeout,
                            endgame_choice=args.endgame_choice))
    payload = {
        "runs": runs,
        "config": {"llm": args.llm, "flags": flags, "dials": dials,
                   "turns": args.turns, "player_class": args.player_class,
                   "endgame_choice": args.endgame_choice},
    }
    out = args.out or f"playtest/reports/dm-run-{seeds[0]}.json"
    out_path = Path(out)
    if not out_path.is_absolute():
        out_path = PROJECT_ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    for run in runs:
        print(f"seed {run['seed']}: {run['status']} depth {run['depth']} "
              f"turns {run['turns']} checks {json.dumps(run['design_checks']['summary'])}")
    print(f"wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
