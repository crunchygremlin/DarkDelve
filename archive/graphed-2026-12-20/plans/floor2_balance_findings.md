# Where runs actually end — 30-seed sweep

**Date:** 2026-11-08
**Harness:** `playtest/smart_playtest.py --no-llm --turns 500 --label sweep`
**Seeds:** 20260601–20260630, warrior, deterministic content (no Ollama, no GPU)
**Raw data:** `playtest/telemetry/smart_summary_*_sweep.json` (git-ignored)

This is measurement, not rebalancing. No game numbers were changed.

## Result

| Metric | Value |
|---|---:|
| Runs | 30 |
| Crashes / invalid actions | 0 |
| Died | 23 |
| Survived to the 500-turn cap | 7 |
| Median run length | 201 turns |
| Deaths on depth 1 | 0 |
| Deaths on depth 2 | 8 |
| Deaths on depth 3 | 8 |
| Deaths on depth 4 | 7 |
| Deaths on depth 5+ | 0 |

Every death recorded a real cause; nothing reports `Unknown`.

## What the deaths look like

Depth 2 and 3 are the goblin band, and the killers are the ranged and support
mobs, not the melee line:

| Killer | Count |
|---|---:|
| Goblin Shaman | 4 |
| Goblin Warrior | 4 |
| Goblin Archer | 3 |
| Goblin Warchief | 2 |
| Dire Goblin Scout | 2 |
| Gorgon | 2 |
| Goblin King, Goblin Scout, Goblin Overlord, Demonic Troll, Bone Orc Berserker, Rusty Goblin | 1 each |

Depth 4 changes character: the deaths there are Gorgon, Demonic Troll, Bone Orc
Berserker, and Dire Goblin Scout — larger single hits rather than a swarm.

## What this changes about the old picture

The improvement plan recorded a depth-2 wall: of 20 leaderboard entries, 16 died
on depth 2 and one on depth 3. With the current agent and combat math, deaths are
spread 8 / 8 / 7 across depths 2–4 and nothing dies on the entrance floor. The
wall is no longer a single choke point; it is a gradual difficulty ramp.

Two observations that the numbers support:

1. **The turn cap is now hiding outcomes.** 7 of 30 runs never resolved. One
   (`20260629`) sat on depth 2 for all 500 turns, which looks like an
   exploration or retreat loop rather than survival. `20260625` reached depth 4
   with 44 kills and still never finished.
2. **Ranged goblins are the sharpest early edge.** Shaman and Archer account for
   7 of 23 deaths between them, both before the player has depth-4 gear.

## Suggested next steps (each needs its own measurement)

- Re-run the seven max-turns seeds with `--turns 1500` and a depth histogram per
  50 turns, to separate "stuck" from "careful". Start with `20260629`.
- Log damage-taken-by-source in telemetry, so the Shaman/Archer share is confirmed
  rather than inferred from the killer's name.
- Only then consider depth-2/3 tuning (ranged damage or early armour), and re-run
  this exact seed set as the comparison baseline.

## Caveats

- One class (warrior), one deterministic agent policy, no LLM content.
- `--no-llm` means dungeon shape and rosters come from fallbacks, so layout does
  not represent a Dungeon-Master run.
- The sweep writes deaths to `highscores.json`; that file was restored afterwards
  so 30 synthetic runs do not enter the shared leaderboard.
