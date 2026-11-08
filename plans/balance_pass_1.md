# Balance pass 1 — why runs ended at depth 3, and what moved

**Date:** 2026-11-08
**Probe:** `playtest/balance_probe.py` (new) — `--accuracy` for the mechanism,
`--survival` for outcomes. No Ollama, no GPU, deterministic agent.

## What the numbers said before any change

| Measure | Baseline |
|---|---|
| 30 seeds × 500 turns (previous sweep) | deaths at depths 2 / 3 / 4 = 8 / 8 / 7 |
| 8 seeds × 300 turns | 3 died (depth 2–3), 5 hit the cap |
| Player `power` in **every** run | **5** |
| Median level at 300 turns | 4 |

The accuracy probe gives the reason:

| Depth | Player hit % | Monster hit % | Monster DV |
|---:|---:|---:|---:|
| 1 | 80 | 60 | 6.0 |
| 4 | 70 | 90 | 7.0 |
| 8 | 58 | 90 | 8.2 |
| 14 | 39 | 90 | 10.1 |
| 26 | 31 | 90 | 10.9 |

Two stats were frozen at character creation:

- `player.power` never changed. Level-up added max HP and a skill point, so the
  attack value that monster DV is compared against stayed at its starting 5 while
  DV climbed with depth. `depth_scaling.PLAYER_POWER_PER_DEPTH` already documents
  the intended curve — nothing implemented it.
- Monsters hit ~90% from depth 3 on: their attack bonus grows with their power
  while the player's DV stays near 6, so later floors are not harder to hit with,
  they simply never miss.

Damage caps made it worse rather than better: monster damage to the player is
capped at `max_hp // 5` (five hits kill you at any depth) and player damage to a
monster was floored so every monster takes up to **four** hits. A 1-v-1 fight was
a narrow win with one spare hit — so any second adjacent monster was fatal by
construction, which is exactly how the goblin shaman/archer deaths happened.

## Changes

1. `Game.check_level_up` now raises `power` by 2 per level (plus the existing HP).
2. `compute_player_damage_floor` now guarantees **≤2 hits** to kill a monster
   instead of ≤4 (`(hp + 1) // 2`). Monster damage caps are untouched.

## After

| Measure | Before | After |
|---|---|---|
| 8–12 seeds × 300 turns | 3/8 died | **2/12 died** |
| Death depths (300 turns) | 2, 3 | 2 |
| Median level (300 turns) | 4 | 4 |
| Median power (300 turns) | 5 | **11** |
| 3 seeds × 1500 turns | not measured | all died at **depth 5, 7, 7** (542–1011 turns, level 6–8) |

The depth where runs end moved from 2–4 to 5–7. The curve now exists; it is
still not a curve that reaches 26.

## What is still binding

The 1500-turn runs died with power 15–19 and level 6–8, which is enough accuracy
to land hits. They died to attrition: monsters hit ~90%, each capped hit removes
1/5 of current max HP, and there is no healing except a level-up and whatever
potions the agent finds. Depth now costs turns, not accuracy.

Levers for pass 2, in the order I would measure them:

1. **Healing economy** — potion drop rate or a rest/shrine on stairs. Cheapest
   fix for attrition, and it does not touch the hit math.
2. **Player DV growth** — raise `defense` on level-up so monster hit rate falls
   from 90% toward 60–70% at depth.
3. **Aggro/room density** — fewer simultaneous engagements rather than weaker
   monsters.
4. **Reconsider depth 26** — if a run is meant to be ~1500 turns, 26 floors is
   60 turns per floor. Either the goal moves shallower or floors get shorter.

## Caveats

- One class (warrior), one deterministic policy, `--no-llm` content.
- 3 seeds × 1500 turns is small; treat the 5–7 band as directional.
- Deaths in the probe write to `highscores.json`, which is restored before commits.
