#!/usr/bin/env python3
"""Probe the depth-26 endgame for both choices (leave and free).

For each choice, the probe starts a deterministic game with the DM entity
memory enabled, builds depth 26 directly, fights the Warden, resolves the
endgame choice, and writes the Victory text plus the EntityMemory file flags
to the report JSON. The goal is to prove the whole endgame path:

    python playtest/endgame_probe.py --out playtest/reports/endgame-probe.json

No Ollama call is made: the DM story prompts are turned off and only the
entity memory and endgame path are exercised.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import random
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

CHOICES = (
    ("leave", "A", "left", False, True),
    ("free", "B", "freed", True, False),
)
DM_OFF_PROMPT_KEYS = (
    "enable_run_theme",
    "enable_floor_plan",
    "enable_clue_generation",
    "enable_map_generation",
    "enable_content_generation",
    "enable_corpse_lines",
)


def _adjacent_floor(game, warden):
    """Return a walkable tile next to the Warden for the player to stand on."""
    for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0)):
        x, y = warden.x + dx, warden.y + dy
        if 0 <= x < game.dungeon_map.shape[0] and 0 <= y < game.dungeon_map.shape[1]:
            if not bool(game.dungeon_map[x, y]):
                return x, y
    raise RuntimeError("no walkable tile next to the Warden")


def run_choice(seed: int, name: str, key: str, ending: str,
               freed: bool, hostile: bool) -> dict:
    import darkdelve
    from src.domain.value_objects.entity_memory import EntityMemory

    config = darkdelve.CONFIG
    dm_config = config["dungeon_master"]
    dm_config["enabled"] = True
    for prompt_key in DM_OFF_PROMPT_KEYS:
        dm_config[prompt_key] = False
    config["game"]["seed"] = seed
    random.seed(seed)
    np.random.seed(seed)

    with tempfile.TemporaryDirectory(prefix=f"dd_endgame_{name}_") as tmpdir:
        memory_path = Path(tmpdir) / "entity_memory.json"
        dm_config["entity_memory_path"] = str(memory_path)
        with patch.object(darkdelve.EmbeddedOllama, "start", return_value=False):
            game = darkdelve.Game()
            game.state.player_class = "warrior"
            game.initialize()
        game.endgame_choice = key
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                game.generate_level(26, "main")
            reached_depth = int(game.state.depth)
            warden = game._final_challenge_entity
            if warden is None:
                raise RuntimeError("Warden did not spawn at depth 26")
            warden_hp_start = int(warden.hp)
            player = game.player
            player.x, player.y = _adjacent_floor(game, warden)
            attacks = 0
            with contextlib.redirect_stdout(io.StringIO()):
                with patch("src.application.game_session.game.time.sleep"):
                    while warden.is_alive and player.is_alive and attacks < 30:
                        attacks += 1
                        game.attack(player, warden)
                    if not warden.is_alive and not game._final_defeated:
                        game.main_loop(action="e", render_to_stdout=False)
            death_cause = getattr(game.state, "death_cause", None)
            messages = list(game.message_log)
            victory_line = next((m for m in messages if "VICTORY" in m), None)
            ending_line = next(
                (m for m in messages
                 if ("You free the entity" in m or "You leave the entity bound" in m)),
                None,
            )
            if memory_path.exists():
                memory = EntityMemory.load(str(memory_path)).to_dict()
            else:
                memory = EntityMemory().to_dict()
            return {
                "choice": name,
                "choice_key": key,
                "ending": ending,
                "reached_depth": reached_depth,
                "depth": int(game.state.depth),
                "warden": str(getattr(warden, "name", "")),
                "warden_hp_start": warden_hp_start,
                "warden_defeated": not warden.is_alive,
                "attacks": attacks,
                "player_alive": bool(player.is_alive),
                "status": "victory" if death_cause == "Victory" else "other",
                "victory": death_cause == "Victory",
                "death_cause": death_cause,
                "victory_line": victory_line,
                "ending_line": ending_line,
                "entity_memory": memory,
            }
        finally:
            with contextlib.redirect_stdout(io.StringIO()):
                try:
                    game.cleanup()
                except Exception:
                    pass


def _check_choice(result: dict, ending: str, freed: bool, hostile: bool) -> bool:
    mem = result["entity_memory"]
    return (
        result["reached_depth"] == 26
        and result["depth"] == 26
        and result["warden_defeated"] is True
        and result["victory"] is True
        and result["death_cause"] == "Victory"
        and result["victory_line"] is not None
        and result["ending_line"] is not None
        and mem.get("final_challenge_beaten") is True
        and mem.get("freed") is freed
        and mem.get("hostile") is hostile
        and mem.get("last_run_ending") == ending
        and mem.get("mood") == ("serene" if freed else "insane_hostile")
        and mem.get("runs_completed") == 1
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20260605)
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    started = time.time()
    results = []
    checks = {}
    for name, key, ending, freed, hostile in CHOICES:
        result = run_choice(args.seed, name, key, ending, freed, hostile)
        results.append(result)
        checks[name] = _check_choice(result, ending, freed, hostile)

    ok = all(checks.values())
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "seed": args.seed,
        "depth_reached": 26,
        "warden": results[0]["warden"] if results else "",
        "choices": results,
        "checks": checks,
        "ok": ok,
        "elapsed_seconds": round(time.time() - started, 2),
    }
    out = Path(args.out) if args.out else PROJECT_ROOT / "playtest/reports/endgame-probe.json"
    if not out.is_absolute():
        out = PROJECT_ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    for result in results:
        mem = result["entity_memory"]
        print(
            f"{result['choice']}: {result['status']} depth {result['depth']} "
            f"warden_defeated={result['warden_defeated']} attacks={result['attacks']} "
            f"freed={mem.get('freed')} hostile={mem.get('hostile')} "
            f"last_run_ending={mem.get('last_run_ending')} "
            f"final_challenge_beaten={mem.get('final_challenge_beaten')} "
            f"runs_completed={mem.get('runs_completed')}"
        )
    print(f"checks: {checks}")
    print(f"wrote {out}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
