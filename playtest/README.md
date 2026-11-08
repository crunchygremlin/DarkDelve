# DarkDelve Ollama Player AI Playtest

This directory contains the local Ollama-driven playtesting subsystem. The
original playtester launches [`darkdelve.py`](../darkdelve.py:1) as a subprocess,
scrapes the ANSI-cleared console frames from stdout, asks Ollama for one JSON
action, and injects that action back into the game stdin.

DarkDelve also supports an in-process library mode. With
`playtest.enabled: true` in [`config/game.yaml`](../config/game.yaml:138),
`darkdelve.py` initializes a [`Game`](../darkdelve.py:1774) instance and drives
it through [`MCPPlaytester`](../src/infrastructure/services/mcp_integration.py:44).
That path renders plain-text frames from the game console buffer, passes them to
the existing `PlayerAgent`, applies the returned action with
[`Game.main_loop()`](../darkdelve.py:2031), and writes the same telemetry format
used by the subprocess playtester.

## Usage

Start OpenRouter and ensure the configured model is available:

```bash
# No local server needed - using OpenRouter
# Model cohere/north-mini-code:free is available via OpenRouter
```

Run the subprocess playtester from the project root:

```bash
python ollama_playtester.py
```

Run the game in in-process playtester mode:

```bash
python darkdelve.py
```

Enable it in [`config/game.yaml`](../config/game.yaml:138):

```yaml
playtest:
  enabled: true
  config_path: playtest/playtest_config.yaml
```

The in-process mode uses the same `playtest/playtest_config.yaml` settings for
OpenRouter endpoint, model, persona, max turns, telemetry path, and instruction path.
It does not require a separate MCP server, FastAPI service, or subprocess game
window.

Useful subprocess overrides:

```bash
python ollama_playtester.py --persona "Aggressive Stress-Tester" --max-turns 50
python ollama_playtester.py --model cohere/north-mini-code:free --endpoint https://openrouter.ai/api/v1
python ollama_playtester.py --game-command python darkdelve.py
```

Configuration lives in [`playtest_config.yaml`](playtest_config.yaml). Telemetry
is appended to [`playtest_telemetry.json`](playtest_telemetry.json) when it is
created by a run.

For quick local validation you can temporarily set
`playtest.playtest_config.max_turns` to a small number in
`playtest/playtest_config.yaml`, run `python darkdelve.py`, then restore the
normal value. The game config flag `playtest.enabled` should remain `false` for
normal human play.

## Operator instruction bus

The playtester can read live operator instructions from
[`playtest/instructions.json`](instructions.json). This keeps the game window and
operator instruction channel separate: the game continues to render normally, while
you update the communication file and the next prompt sent to Ollama includes the
active instructions.

The JSON payload shape is:

```json
{
  "enabled": true,
  "target": "player",
  "setup": "Persistent guidance for this session.",
  "push": "One-shot instruction for the next prompt."
}
```

- `setup`: persistent instructions that remain active until you edit the file.
- `push`: one-shot/live instruction for the current session. Clear it by setting
  `"push": ""` or by calling `InstructionBus.clear_push()`.
- `enabled`: when `false`, the payload is ignored.
- `target`: controls which LLM prompt receives the instructions:
  - `player`: the Ollama Player AI prompt.
  - `dungeon_master` or `dm`: DarkDelve content/Dungeon Master prompts.
  - `commander`: commander-side local LLM prompt.
  - `game`: the game process prompt target, currently reserved for future use.
  - `all`: inject into every supported target.

Use `--instructions` to point the playtester at a different communication file:

```bash
python ollama_playtester.py --instructions playtest/instructions.json
```

Example live workflow:

1. Start the game window normally, or start the playtester.
2. Edit `playtest/instructions.json` with `setup` and/or `push`.
3. Ask the operator assistant to read the file and summarize the active
   instructions.
4. The playtester injects `target: "player"` instructions into the Player AI
   prompt before asking Ollama for the next action.
5. Clear `push` after the one-shot instruction has been used.

The in-process playtester also reads `target: "player"` instructions through the
same `InstructionBus`, so live operator guidance works in both subprocess and
library modes.

## Ollama protocol

Every call to `/api/generate` includes:

```json
{
  "format": "json"
}
```

The expected model response schema is:

```json
{
  "macro_goal": "string",
  "reasoning": "string",
  "action": "w|a|s|d|e|i",
  "telemetry_notes": "string"
}
```

If Ollama returns malformed JSON, missing fields, or an invalid action, the agent
sanitizes where possible, logs the issue in telemetry, and falls back to a safe
action (`e`, wait one turn).

## Telemetry format

`playtest_telemetry.json` is a JSON array. Each player turn appends one object:

```json
{
  "event_type": "turn",
  "timestamp": "2026-06-21T00:00:00+00:00",
  "turn_number": 1,
  "stats": {
    "hp": 34,
    "max_hp": 34,
    "ac": 2,
    "level": 1,
    "depth": 1,
    "turn": 0,
    "gold": 0,
    "nutrition": 100,
    "max_nutrition": 100,
    "raw_status": "HP 34/34  AC 2  Level 1  Depth 1  Turn 0"
  },
  "action": "w",
  "macro_goal": "Explore north while preserving health",
  "reasoning": "The north tile is visible floor with no adjacent enemy.",
  "telemetry_notes": "",
  "issues": [],
  "fallback_used": false,
  "history": [],
  "frame": "...",
  "stderr_tail": "",
  "active_instructions": "Setup instructions:\nExplore carefully."
}
```

Crash or non-zero-exit records use `event_type: "crash"` and include:

- `status`
- `returncode`
- `final_map`
- `stderr_tail`
- `error_message` when an exception interrupted the loop

A normal player death uses `event_type: "death"` with `status: "died"`. The
smart runner treats `exit`, `max_turns`, `max_depth`, and `died` as successful
outcomes (exit code 0); only `crash` and `error` return a non-zero exit code.

In-process runs return a JSON summary with `status`, `turns`, `stderr_tail`,
`error_message`, `final_frame`, and `telemetry_entries`. Normal successful
endpoints are `exit`, `max_turns`, `max_depth`, and `died`; `error` means the
in-process loop raised an exception.

## Remote playtest API

[`playtest/tester_api.py`](tester_api.py) exposes one in-process game as a small
JSON HTTP API, so an external model or script can drive turns itself and choose
the scenario instead of handing the player role to a local model. It uses only
the standard library and shares the same `render_frame_text()` /
`main_loop(action=...)` stepping as the in-process playtester.

```bash
python playtest/tester_api.py --host 127.0.0.1 --port 8765
```

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | server and active-session state |
| `GET` | `/scenario-schema` | allowed scenario keys and actions |
| `POST` | `/sessions` | start a scenario, return the first observation |
| `GET` | `/sessions/<id>` | current observation |
| `GET` | `/sessions/<id>/telemetry?limit=50` | per-turn history |
| `POST` | `/sessions/<id>/actions` | apply one action |
| `DELETE` | `/sessions/<id>` | close the session and free the game |

```bash
curl -s -X POST localhost:8765/sessions \
  -d '{"seed": 20260605, "player_class": "rogue", "max_turns": 50}'
curl -s -X POST localhost:8765/sessions/<id>/actions -d '{"action": "d"}'
curl -s -X DELETE localhost:8765/sessions/<id>
```

Scenario keys: `seed`, `player_class` (`warrior`, `mage`, `rogue`, `cleric`),
`llm` (boolean, enables local Ollama content and Dungeon Master generation;
off by default so a run never touches the GPU), `max_turns`, `start_depth`
(1–50, begin on that floor instead of the entrance), `tourist` (boolean: the
player takes no damage and never starves, for reading a level rather than
surviving it), and `dungeon` (`width`, `height`, `max_rooms`, `room_min_size`,
`room_max_size`). Unknown keys are rejected with the allowed list rather than
silently ignored.

An observation contains the rendered ASCII `frame`, parsed `stats`, player
position and HP, inventory, recent messages, `legal_actions`, plus `depth`,
`kills`, `goal` (the run's win condition), `victory` (boolean), and `status`
(`running`, `died`, `max_turns`, `victory`, `exit`, `closed`). The goal is to
kill the Warden of the Abyss at depth 26: `victory` is the terminal status for
that, while `exit` means the player left the dungeon with the run unfinished
(walking out of the entrance is not a win and does not record one).
`frame_colors`
carries the palette the text frame drops: one row per frame row with six hex
characters (`rrggbb`) per cell, so the colour of `frame[y][x]` is
`frame_colors[y][6 * x:6 * x + 6]`. Remembered floor and lit floor share the
same `.` glyph and differ only here. `camera` is the world position of the
frame's top-left map cell, `player_screen` is the player inside the frame, and
`map_size` gives the dungeon's dimensions, because the map scrolls once the
player moves away from the origin. Only one
session runs at a time because the game uses process-global configuration and
RNG state; a second `POST /sessions` while one is running returns `409`. The
server has no authentication and binds to localhost by default, so do not
expose it beyond a trusted network.

## Built-in personas

- `Default`: cautious survival and exploration.
- `Aggressive Stress-Tester`: seeks combat, risky exploration, and balance edge
  cases while avoiding obviously suicidal actions.
- `Boundary Pushing Explorer`: probes map edges, unusual items, stairs, inventory
  interactions, and repeated action patterns that may reveal state bugs.

## Deterministic smart playtest

`playtest/smart_playtest.py` is a no-LLM exploration agent for fast, seeded runs.
It uses BFS over walkable tiles, fights adjacent enemies, loots its own tile,
uses healing/food from the inventory, equips upgrades, and descends when the
stairs are reachable. It resets its explored set when the depth changes.

Run a reproducible 500-turn game with deterministic content fallbacks:

```bash
python playtest/smart_playtest.py --no-llm --seed 20260605 --turns 500 --label nightly
```

Useful options:

- `--seed N` — seed Python and NumPy before the game is created.
- `--turns N` — safety cap on player turns.
- `--max-depth N` — stop successfully once depth N is reached.
- `--no-llm` — skip Ollama content generation; fastest and fully repeatable.
- `--label NAME` — suffix for the telemetry and summary filenames.

Each run writes turn telemetry to
`playtest/telemetry/smart_<seed>_<label>.jsonl` and a one-object summary to
`playtest/telemetry/smart_summary_<seed>_<label>.json`. The summary contains
status, depth, turns, kills, HP, nutrition, action counts, and `death_cause`.
Turn events include `player_position` plus depth, HP, and nutrition in `stats`,
so a run can be audited without parsing the rendered frame.

Example results from the first night of runs:

| Seed | Depth | Turns | Kills | Cause |
|---|---:|---:|---:|---|
| 20260605 | 3 | 139 | 23 | Killed by Goblin Overlord at depth 3 |
| 20260606 | 4 | 305 | 24 | Killed by Stone Troll at depth 4 |
| 20260607 | 4 | 383 | 35 | Killed by Dragon Wyrm at depth 4 |

For comparison, the previous greedy agent died on depth 2 at turn 71, and the
leaderboard recorded `Unknown` because death causes were never set.

A 10-seed soak (`20260601`–`20260610`) produced nine deaths with real causes and
one max-turn run, with no crashes. It exposed a low-HP retreat oscillation; after
committing to a retreat direction, a second soak removed the long loops, reduced
depth-2 deaths from five to three, and reached depth 6. Soak telemetry and
summaries stay under `playtest/telemetry/` (ignored by git).
