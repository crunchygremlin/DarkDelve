#!/usr/bin/env python3
"""Build the self-contained HTML replay visualizer from replay JSON files.

Reads ``playtest/replays/*.json`` and writes
``playtest/replay_visualizer.html`` with every run embedded, so the page works
offline straight from ``file://`` (no server, no network).

Usage:
    python playtest/build_replay_viewer.py
    python playtest/build_replay_viewer.py --replays playtest/replays \
        --out playtest/replay_visualizer.html
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_PATH = PROJECT_ROOT / "playtest" / "replay_visualizer_template.html"
PLACEHOLDER = "__REPLAY_DATA__"


def load_replays(replay_dir: Path) -> list[dict]:
    paths = sorted(replay_dir.glob("play*_seed*.json"))
    if not paths:
        paths = sorted(replay_dir.glob("*.json"))
    runs: list[dict] = []
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"skip {path.name}: {exc}", file=sys.stderr)
            continue
        if not isinstance(data, dict) or "turns" not in data or "run" not in data:
            print(f"skip {path.name}: not a replay file", file=sys.stderr)
            continue
        data["source_file"] = path.name
        runs.append(data)
    runs.sort(key=lambda r: (str(r.get("run", {}).get("name", "")), int(r.get("run", {}).get("seed", 0))))
    return runs


def build_viewer(replay_dir: Path | str = "playtest/replays",
                 out_path: Path | str = "playtest/replay_visualizer.html",
                 template_path: Path | str = TEMPLATE_PATH) -> Path:
    replay_dir = Path(replay_dir)
    if not replay_dir.is_absolute():
        replay_dir = PROJECT_ROOT / replay_dir
    out_path = Path(out_path)
    if not out_path.is_absolute():
        out_path = PROJECT_ROOT / out_path
    template_path = Path(template_path)
    if not template_path.is_absolute():
        template_path = PROJECT_ROOT / template_path

    runs = load_replays(replay_dir)
    if not runs:
        raise SystemExit(f"no replay JSON files found in {replay_dir}")
    template = template_path.read_text(encoding="utf-8")
    if PLACEHOLDER not in template:
        raise SystemExit(f"template {template_path} has no {PLACEHOLDER} placeholder")
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "runs": runs,
    }
    data_json = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    data_json = data_json.replace("</", "<\\/")
    html = template.replace(PLACEHOLDER, data_json)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    print(f"embedded {len(runs)} run(s): " + ", ".join(
        f"{r['run'].get('name')} seed {r['run'].get('seed')} "
        f"({r['run'].get('status')} depth {r['run'].get('depth_reached')}, "
        f"{r['run'].get('turns')} turns, {len(r.get('turns', []))} frames)"
        for r in runs
    ))
    print(f"wrote {out_path} ({out_path.stat().st_size} bytes)")
    return out_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replays", default="playtest/replays")
    parser.add_argument("--out", default="playtest/replay_visualizer.html")
    parser.add_argument("--template", default=str(TEMPLATE_PATH))
    args = parser.parse_args()
    build_viewer(args.replays, args.out, args.template)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
