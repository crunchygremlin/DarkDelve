#!/usr/bin/env python3
"""Run the recorded DarkDelve plays and write replay JSON files.

Each play is one full seeded run driven by BuffyAgent (the local LLM is the DM,
not the player). The replay JSON goes to ``playtest/replays/`` and the
self-contained HTML viewer can be rebuilt with ``--build``.

Usage:
    python playtest/play_replays.py --seeds 20260601,20260603,20260605 --turns 2500 \
        --llm --build
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", default="20260601,20260603,20260605",
                        help="comma list of seeds, one play each")
    parser.add_argument("--turns", type=int, default=2500, help="max turns per play")
    parser.add_argument("--prep-timeout", type=float, default=90.0,
                        help="max seconds to wait for the next DM floor plan")
    llm_group = parser.add_mutually_exclusive_group()
    llm_group.add_argument("--llm", dest="llm", action="store_true", default=True,
                           help="enable the DM LLM (default)")
    llm_group.add_argument("--no-llm", dest="llm", action="store_false",
                           help="disable the DM LLM and use fallbacks")
    parser.add_argument("--out-dir", default="playtest/replays")
    parser.add_argument("--prefix", default="play")
    parser.add_argument("--build", action="store_true",
                        help="rebuild playtest/replay_visualizer.html after the runs")
    args = parser.parse_args()

    from playtest.replay_recorder import run_recorded_play

    seeds = [int(s) for s in args.seeds.split(",") if s.strip()]
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = PROJECT_ROOT / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    def log(message: str) -> None:
        print(message, file=sys.stderr, flush=True)

    for index, seed in enumerate(seeds, start=1):
        run_name = f"Play {index}"
        out_path = out_dir / f"{args.prefix}{index}_seed{seed}.json"
        log(f"=== {run_name}: seed {seed} (llm={args.llm}, max_turns={args.turns}) ===")

        def progress(played, game, agent, recorder, _name=run_name, _seed=seed):
            log(f"{_name} seed {_seed}: turn {played} depth {game.state.depth} "
                f"hp {game.player.hp}/{game.player.max_hp} level {game.player.level} "
                f"kills {game.state.kills}")

        payload = run_recorded_play(
            seed=seed,
            run_name=run_name,
            max_turns=args.turns,
            llm=args.llm,
            prep_timeout=args.prep_timeout,
            out_path=out_path,
            progress=progress,
            log=log,
        )
        run = payload["run"]
        log(f"--- {run_name} done: {run['status']} depth {run['depth_reached']} "
            f"turns {run['turns']} kills {run['kills']} level {run['level']} "
            f"elapsed {run['elapsed_seconds']}s -> {out_path} "
            f"({out_path.stat().st_size} bytes)")

    if args.build:
        from playtest.build_replay_viewer import build_viewer

        viewer = build_viewer(out_dir, PROJECT_ROOT / "playtest" / "replay_visualizer.html")
        log(f"viewer written: {viewer}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
