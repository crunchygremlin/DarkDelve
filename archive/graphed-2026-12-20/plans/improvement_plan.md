# DarkDelve Improvement Plan

**Status:** Complete — Workstreams 1–5 and W4 Phases A–F complete
**Date:** 2026-11-07
**Baseline commit:** `23bffc7` (branch `master`)
**Scope selected:** test/CI trust, docs refresh, repo hygiene, architecture, playtest agent

Deliberately **out of scope** for this plan: rebalancing floor 2, unifying the two combat
math paths, and LLM prompt/content tuning. They are follow-ups once the harness can
measure a run honestly (see §7).

---

## 1. Measured baseline

Full suite (`python -m pytest -q`):

| Result | Count |
|---|---|
| Passed | 1,327 |
| Failed | 0 |
| Subtests passed | 24 |
| Wall time | ~35 s |

The original baseline had 16 failures. W1 closed them, and the first full run after D1
exposed one more order-dependent test, now also fixed:

| # | Failure | Root cause | Resolution |
|---|---|---|---|
| 14 | `tests/test_ollama_gpu_persistence.py` | `keep_alive` / `_model_loaded` / `purge()` were absent | Implemented in `OllamaService`, `EmbeddedOllama`, and config (D1) |
| 1 | `test_d_and_u_handlers_at_correct_indentation` | Hardcoded source line numbers | Replaced with an AST sibling check |
| 1 | `test_04_monsters_approach_when_player_moves_away` | Class-level shared game, no seed | Seeded per-test reset; RNG restored |
| 1 | `test_player_stays_on_walkable_tiles` | Expected a floor tile occupied by a blocking monster to be walkable | Skips occupied tiles |

Supporting facts:

- `pytest.ini` and `requirements-dev.txt` now exist; pytest, pytest-timeout, and Pillow are
  declared. `requirements.txt` keeps only runtime packages.
- No `.github/workflows`; CI is deferred by D3. `scripts/check.sh` is the local entry point.
- `darkdelve.py` is ~4,380 lines. Top-level classes by size: `Game` ~1,834,
  `Entity` 261, `UI` 258, `ContentGenerator` 191, `EmbeddedOllama` ~160,
  `SaveSystem` 129, `Inventory` 113. It imports 25 modules from `src/`.
- `src/` has 161 modules / 25,549 lines and a parallel model layer
  (`src/domain/entities/entity.py`, `src/domain/components/inventory.py`) that the monolith
  does **not** use. The two `Entity`/`Inventory` implementations are not interchangeable.
- Root clutter was tracked in git: backups, 12 `debug_*.py`, 3 `generate_*tileset.py`,
  `scan.py`, and 5 literal brace-expansion packages. W3 removed or moved it.
- `.gitignore` used to list itself and repeat entries; runtime state was tracked. W3
  rewrote the ignore rules and untracked `cache/`, `logs/`, and playtest telemetry.
  `highscores.json` stays tracked intentionally: it is shared run history (D2).
- Recorded runs stall at depth 2: of 20 highscores, 3 died on depth 1, 16 on depth 2, 1 on
  depth 3, and all 20 record `cause: "Unknown"`.

---

## 2. Decisions needed

### D1. What to do about `keep_alive` / `purge` (14 red tests) — decided: implement

**What it means, plainly:** Ollama loads the 7B model into GPU/RAM on first use. By default
it may unload it after a few minutes of inactivity; the next request then pays a multi-second
reload. `keep_alive` tells Ollama how long to keep the model resident (`"2h"` = two hours),
and `purge` unloads it immediately when the game exits so the GPU is freed. This game calls
the LLM repeatedly while generating levels, themes, rosters, and DM narration, so keeping the
model resident is a real performance win and purging on exit is polite.

The tests describe a complete contract:

- `OllamaService(keep_alive="2h")`, per-call override, `None` omits the field
- `_started` / `_model_loaded` flags, `purge()` sends `keep_alive="0"` and clears the flag,
  failures return `False` instead of raising
- `stop()` purges before terminating the process
- `config/game.yaml` exposes `llm.keep_alive: "2h"` and `EmbeddedOllama` honours it

**Options:**

1. **Implement it (recommended).** ~60 lines across `ollama_service.py`, `EmbeddedOllama`,
   and `config/game.yaml`; the tests already specify the behaviour and the empty test in the
   file becomes a real assertion. Matches the design intent recorded in
   `playtest/gpu_persistence_report.md`.
2. **Delete the feature.** Remove `tests/test_ollama_gpu_persistence.py` and the report.
   Honest, but gives up model-residency performance and leaves no GPU cleanup on exit.
3. **Leave red.** Not recommended; it normalises a failing suite.

**Recommendation:** option 1, with guardrails. `keep_alive` is only a request field; it does
not require the model to be present, and the tests mock `requests.post`, so no GPU or model
is needed to make them green. When the model *is* available it removes the reload pause;
when it is not, the parameter is never sent and `purge()` is a no-op.

The delay you are worried about is real but comes from a different place:
`EmbeddedOllama.start()` waits up to 30 s, `ensure_model()` may POST `/api/pull` with a
300 s timeout, and every `generate()` call still attempts a request (30 s default) even
after startup failed. Fix that at the same time:

- track an `available` flag after `start()` / `ensure_model()`;
- when it is false, content generation returns the deterministic fallback immediately
  instead of attempting a call and waiting for a timeout;
- make the model pull opt-in or bound it, rather than silently blocking for five minutes.

**Decision:** option 1. `keep_alive`/`purge` and the fast-fail guard are implemented. The
`available` flag lives on `EmbeddedOllama`; once startup or a call fails, generation returns
immediately, so missing Ollama costs one bounded attempt rather than 30 s per call.

### D2. Which runtime artifacts should stop being tracked — decided

`highscores.json` **stays tracked as shared run history**. It is game data, not a cache:
committing it preserves the leaderboard across machines. Do not add it to `.gitignore` and
do not `git rm --cached` it. Append-only changes are expected; if concurrent runs ever
collide, resolve by keeping both entries rather than truncating history.

Everything else in this list is generated and should be untracked with `git rm --cached`
(files stay on disk) and ignored:

- `cache/` (including `content.db`)
- `logs/`
- `playtest/telemetry*.json`, `playtest/playtest_telemetry.json`, `playtest/debug_output.json`

`playtest/instructions.json` stays tracked — it is configuration, not output.

### D3. CI — decided

Use a local `scripts/check.sh` only for now; no GitHub Actions workflow. The script captures
and returns pytest's exit status. Revisit CI later if the repo is pushed and `tcod` imports
cleanly on a headless runner. GPU tests are out of scope for CI; the `keep_alive` tests mock
`requests.post`, so they are CPU-only.

---

## 3. Workstream 1 — Test and CI trust (P0)

**Exit criterion:** `python -m pytest -q` reports 0 failed, no test reads source line
numbers, the suite passes twice in a row, and the full run is under 60 s.

**Status:** complete. `scripts/check.sh` reports **1,327 passed, 0 failed** in ~35 s.

### 1.1 Resolve the keep_alive cluster (per D1)

Files: `src/infrastructure/external/ollama_service.py`,
`darkdelve.py` (`EmbeddedOllama`), `config/game.yaml`,
`tests/test_ollama_gpu_persistence.py`.

Acceptance:

- Constructor default is `"2h"`; per-call `keep_alive=` overrides; `None` omits the key.
- `generate()` sets `_model_loaded = True` only on a successful call.
- `purge()` is a no-op returning `True` when not started or not loaded; sends
  `POST /api/generate` with `keep_alive: "0"`; returns `False` on exception or non-200.
- `stop()` purges before `terminate()`.
- `EmbeddedOllama` reads `llm.keep_alive` from config and includes it in its payload.
- The empty `test_default_keep_alive_is_2h` body is replaced with a real assertion.
- 14 currently failing tests pass; the config test passes.

Also add the fast-fail guard from D1: when Ollama is unavailable, content generation returns
fallback content without issuing a request, so a missing model cannot cost 30 s per call.

**Status:** implemented. `tests/test_ollama_gpu_persistence.py` passes 15/15.

### 1.2 Replace the line-number indentation test

File: `tests/test_inventory_use_drop_dispatch.py`.

Delete `test_d_and_u_handlers_at_correct_indentation` and keep the three behavioural tests
(U consumes a potion and heals, D removes and drops, RETURN equips). If a structural guard
is still wanted, implement it with `ast`: parse `darkdelve.py`, locate
`Game.show_inventory`, find the `elif` chain, and assert the `D` and `U` `elif` nodes have
the same `col_offset` as the `RETURN` `elif`. No line numbers, no whitespace counting.

Acceptance: the file passes regardless of how many lines are added above
`show_inventory()`.

**Status:** implemented. `test_d_and_u_handlers_are_top_level_siblings_of_return` parses the
AST, finds the single RETURN/D/U handlers in `Game.show_inventory`, and compares
`col_offset`. Adding lines above the method cannot break it.

### 1.3 Stabilise the manual playtest

File: `tests/test_manual_playtest.py`.

`setUpClass` builds one `ManualPlaytest` for the whole class; `test_04` then depends on the
map, monster positions, and HP left by earlier tests. Passes alone, fails in suite order.

Proposed: create a fresh `ManualPlaytest` per test (or reset the game in `setUp`) with a
fixed seed, and stop sharing `cls.pt`. Keep the assertions behavioural — "at least one
monster closes distance" is acceptable once the world is deterministic. The 5-second waits
should also be reduced or made turn-based to cut runtime.

Acceptance: the class passes in normal order, reversed order, and alone.

**Status:** implemented. `setUp` saves the RNG state, seeds `20260605`, regenerates the level
with `new_game()`, and `tearDown` restores the RNG. Passes in normal, reversed, and isolated
order.

### 1.4 Add pytest configuration

New file: `pytest.ini`.

```ini
[pytest]
testpaths = tests
addopts = -q --strict-markers
markers =
    integration: exercises a real Game instance
    slow: takes more than a few seconds
filterwarnings =
    ignore:tcod.Console is deprecated:FutureWarning
```

Do **not** put `--timeout` in `addopts` until `pytest-timeout` is installed. Collection is
1,327 tests both with and without `testpaths = tests`; `playtest/` contributes no pytest
tests, so this does not silently drop anything.

**Status:** added.

### 1.5 Declare test dependencies

`requirements-dev.txt` declares `pytest>=8`, `pytest-timeout>=2`, and `Pillow>=10` (needed
by the kept tileset generator). Runtime `requirements.txt` stays lean.

### 1.6 Verification script

`scripts/check.sh` (added):

```bash
#!/usr/bin/env bash
set -uo pipefail
python -m pytest -q
status=$?
echo "pytest exit=$status"
exit $status
```

Use it locally; CI is deferred (D3).

---

## 4. Workstream 2 — Documentation truth pass (P1)

The docs describe the pre-Fuzion game. Current claims and corrections:

| Location | Current claim | Reality |
|---|---|---|
| `README.md:69` | "d20-based with AC" | d10, defense value (DV) base 6, no AC |
| `docs/how-the-game-works.md:220-243` | d20, `power//2`, "Armor Class" | d10, `power//4`, DV with 0.2 compression |
| `docs/game-systems.md:22` | `CombatResolver` at `darkdelve.py:756` | class is at ~1038; cite the symbol, not the line |
| `docs/game-systems.md:29-30` | `d20 + power//2` | `d10 + power//4`, caps 40/30 |
| `docs/game-systems.md:157` | "Base AC 10" | `COMBAT_CONFIG.BASE_DV = 6` |

Tasks:

1. Rewrite the combat section around `src/domain/value_objects/combat_config.py` as the
   single source of truth: die size, base DV, power divisor, caps, defense compression.
2. Replace line-number references with module/class/method names so they cannot rot.
3. Note the current split between `CombatResolver.resolve_attack()` (monolith) and
   `src/domain/services/combat_factors.py` (skills/level path) in a "Known drift" note;
   do not silently document one as if it were the only path.
4. Add a one-line "Verified against commit … on …" footer to each edited doc.
5. Refresh `playtest/README.md` to mention `playtest/smart_playtest.py` and its
   `--turns` / headless mode once the agent work lands.

**Status:** complete. README and both guides now describe d10/DV, cite
`COMBAT_CONFIG`, and label the monolith-vs-modular formula drift. Line-number
references in the edited docs are replaced with symbols. The acceptance grep
returns nothing.

Acceptance: `grep -rn "d20\|Armor Class\|Base AC\|power//2" README.md docs/` returns nothing;
every referenced symbol exists.

---

## 5. Workstream 3 — Repository hygiene (P1)

These were tracked; removals used `git rm` (not just `rm`).

1. **Delete backups — done:** removed tracked `darkdelve.py.backup2`,
   `.backup_before_fix`, and both `src/domain/entities/item.py.backup*` files. Untracked,
   ignored copies (`darkdelve.py.backup`, `.backup3`, `.backup4`) were left on disk.
2. **Move debug tools out of the root — done:** the 12 `debug_*.py` scripts and `scan.py`
   are in `tools/debug/`; their `sys.path` setup now points at the project root.
3. **Consolidate tileset generators — done:** the *asset* is required — config
   loads `assets/tilesets/proper_ascii_tileset.png` in `Game.initialize()`, and two tests
   reference it. The *generator* is only needed to reproduce the asset.
   - Kept `tools/generate_proper_tileset.py`; it resolves asset paths from the project
     root and is the only remaining generator. Its font load still passes a PNG to
     `ImageFont.truetype`, which falls through to Pillow's default font; that pre-existing
     quirk is documented here rather than changed, since regenerating could alter the
     committed PNG.
   - Deleted `generate_custom_tileset.py`, `generate_tileset.py`,
     `custom_ascii_tileset.png`, `new_tileset.png`, and the unused `test_scene.png` /
     `test_direct_render.png` artifacts.
   - `tests/test_tile_rendering.py` and `tools/debug/debug_tiles.py` now reference
     `proper_ascii_tileset.png`. `proper_ascii_tileset.png`, `character_mapping.json`, and
     the font atlas `dejavu10x10_gs_tc.png` stay.
   - Pillow is declared in `requirements-dev.txt`.
4. **Remove brace directories — done:** the five `src/.../{a,b,c}/__init__.py` packages
   were removed with `git rm -r`; nothing imported them.
5. **Rewrite `.gitignore` — done:** removed the self-ignore and duplicate lines; it now
   covers `cache/`, `logs/`, `playtest/telemetry/`, `playtest/*telemetry*.json`,
   `playtest/debug_output.json`, and `*.backup*`, plus `__pycache__/`, `venv/`, and
   `.pytest_cache/`.
6. **Untrack generated state — done** per D2: `cache/content.db`, `logs/*.json`, and the
   telemetry/debug JSON files were removed from the index with `git rm --cached`; they
   remain on disk and are ignored. `highscores.json` stays tracked.
7. **Commit the useful untracked work — done:** the smart agent and smoke test are
   committed with W5; the stale `playtest/repro_inventory_use_drop.py` was deleted (the
   behavioural regression test in `tests/` covers it).

**Status:** items 1–7 complete.

Acceptance: once this change is committed, `git status --porcelain` stays empty through a
launch/quit (`git check-ignore` confirms runtime outputs are ignored); root-level
`git ls-files | grep -E 'backup|^debug_|^scan\.py|\{'` returns nothing; suite still green.

---

## 6. Workstream 4 — Architecture extraction (P2, phased)

Goal: shrink `darkdelve.py` without a big-bang rewrite. Every phase keeps `darkdelve.py` as
a facade that re-exports the moved names, so imports and save files keep working.

### Phase order

| Phase | Move | Target | Risk |
|---|---|---|---|
| A | `HitResult`, `ItemType`, `EquipmentSlot`, `MobTier`, `SkillType`, `CombatEvent`, `CombatLog` | `src/domain/value_objects/` | Enums are imported widely; re-export |
| B | `Item`, `MobTemplate`, `MobRoster`, `LevelTheme` | `src/domain/entities/` | Dataclass field order; LLM JSON coercion |
| C | `Entity`, `Inventory` | `src/domain/entities/` | Duplicate models — see below |
| D | `CombatResolver`, `EnergySystem`, `FOVSystem`, `tunnel_between`, `find_path` | `src/domain/services/` | Pure logic, but combat is balance-sensitive |
| E | `DungeonGenerator`, `ContentGenerator`, `ContentCache` | `src/application/services/`, `src/infrastructure/` | LLM calls, seeds, cache keys |
| F | `Game` (1,831 lines) | application session + command handlers + presentation | Large; do last, in slices |

### Guardrails

- **Characterisation first.** Before Phase A, add seeded snapshot tests for one generated
  level and one combat exchange; compare before/after each phase.
- **No duplicate truths.** `src/domain/entities/entity.py` and
  `src/domain/components/inventory.py` are a parallel model used by `src/` services and by
  `tests/test_combat_balance_cb001.py`, while the monolith uses its own dataclasses. Phase C
  must pick one canonical model (likely the monolith's, which is richer) and adapt the
  services, or explicitly keep two models with mappers. Do not pretend the existing stubs
  are drop-in replacements.
- **Import direction.** Add `tests/test_architecture_boundaries.py` asserting no new
  module under `src/` imports `darkdelve`. It allowlists the three pre-existing Phase B/C
  cycles (`floor1_spawner.py`, `map_builder.py`, `mcp_integration.py`); new imports fail
  the test. `combat_damage_log.py` was moved onto `core_types.py`.
- **One phase per commit/PR**, full suite green, no behaviour diffs in snapshots.

**Status:** Phase A complete. `HitResult`, `ItemType`, `EquipmentSlot`, `MobTier`,
`SkillType`, `CombatEvent`, and `CombatLog` moved to
`src/domain/value_objects/core_types.py`; `darkdelve.py` imports and re-exports
them. Seeded level/combat snapshots and an architecture-boundary test were added.
`darkdelve.py` dropped from 4,380 to 4,260 lines. Three pre-existing
`src/ -> darkdelve` imports remain explicitly allowlisted for Phases B/C:
`floor1_spawner.py`, `map_builder.py`, and `mcp_integration.py`; the
`combat_damage_log.py` import was moved to the new module.

Phase B moved `Item`, `MobTemplate`, `MobRoster`, and `LevelTheme` to
`src/domain/entities/core_entities.py`, again with re-exports from `darkdelve.py`.
Field order, item glyph/equipment behaviour, and the LLM roster coercion are pinned by
`tests/test_phase_b_characterization.py`. `darkdelve.py` dropped from 4,260 to 4,069
lines.

Phase C moved the runtime `Inventory` and `Entity` into the same module, with
re-exports; `tests/test_phase_c_characterization.py` pins field order, equipment, weight,
movement, effect parsing, and use/drop behaviour. `darkdelve.py` dropped from 4,069 to
3,693 lines. The component-based model in `entity.py`, `item.py`, `mob.py`, and
`player.py` is deliberately kept as a separate legacy boundary rather than aliased: its
inventory/equipment representation differs, so a bridge or removal belongs in Phase F.

Phase D moved `CombatResolver`, `EnergySystem`, and `FOVSystem` into separate modules
under `src/domain/services/`, and moved `tunnel_between` plus `find_path` into
`src/domain/services/navigation.py`; `darkdelve.py` re-exports all of them.
`tests/test_phase_d_characterization.py` pins re-export identity, the monolith's
balance-sensitive half-power combat math, speed priority, FOV explored accumulation,
both corridor carving orders, and blocked/unreachable path handling. The seeded level
and combat snapshots are unchanged. `darkdelve.py` dropped from 3,693 to 3,484 lines.

Phase E moved `ContentCache` to `src/infrastructure/content_cache.py`, `DungeonGenerator`
to `src/application/services/dungeon_generator.py`, and `ContentGenerator` plus its
coercion helpers and deterministic fallback factories to
`src/application/services/content_generator.py`; `darkdelve.py` re-exports every public
name. `tests/test_phase_e_characterization.py` pins facade identity, prompt-hash cache
misses and use counts, cached LLM reads, cache writes, and invalid-cache recovery. The
seeded dungeon snapshot is unchanged. `darkdelve.py` dropped from 3,484 to 2,993 lines.

Phase F moved `Game` to `src/application/game_session/game.py`, `GameState` to
`src/application/game_session/game_state.py`, the runtime systems to
`src/application/game_session/systems.py`, `UI`/`InputHandler`/theme to
`src/presentation/`, and the save/highscore/Ollama/legacy-LLM support modules to their
infrastructure and application packages; `darkdelve.py` re-exports every public name.
`tests/test_phase_f_characterization.py` pins facade identity, module ownership, and
construction with the extracted runtime systems. The seeded level/combat snapshots and
the inventory dispatch/UI/story/playtest tests are unchanged.

### Target

The original target was under 1,500 lines after Phases A–D, revised to under 800 for
Phase F. The final facade is 240 lines. `darkdelve.py` dropped from 2,993 to 240 lines
across Phase F.

---

## 7. Workstream 5 — Playtest agent (P2)

This is instrumentation, not rebalancing: the goal is a harness that can tell us *why* a run
ends, so floor-2 changes can be made on evidence later.

### Current weaknesses in `playtest/smart_playtest.py`

- Stairs are checked **before** adjacent enemies, so the agent walks past a goblin guard to
  follow a stair vector.
- No pathfinding: it takes the first free adjacent tile, so it gets stuck in wall pockets.
  `explored_positions` is never reset when the depth changes.
- Never picks up, equips, eats, drinks, or rests; no hunger or HP policy.
- Blocks on `entity.blocks` without checking `is_alive`; no target selection or retreat.
- No death-cause reporting, which is why every highscore says `Unknown`.

### Tasks

1. **Priority state machine:** survive (heal/eat) → fight adjacent → descend → explore.
2. **BFS/A\*** over `not dungeon_map[x, y]`, treating blocking entities as obstacles,
   recomputed each turn (80×43 maps are small). Recompute the stair path when the frontier
   is exhausted.
3. **Item policy:** use a healing consumable below ~40% HP, eat below ~300 nutrition, equip
   better weapons/armor when found. Reuse `Inventory`/`Item` APIs rather than reimplementing.
4. **Per-level state:** reset explored set on depth change; track turns per depth and kills.
5. **Instrumentation:** set `GameState.death_cause` at the death path and include depth,
   turns, kills, HP, nutrition, and cause in telemetry. This also fixes the leaderboard's
   `"Unknown"` entries.
6. **Determinism:** fixed seed, no wall-clock decisions; add `--seed`, `--max-depth`,
   `--turns`, and a quiet mode that does not require Ollama (use deterministic fallbacks).
7. **Smoke test:** `tests/test_smart_playtest_smoke.py` runs 200 turns against a seeded game
   with LLM calls stubbed; asserts a valid action every turn, no exception, and that
   telemetry is written.

**Acceptance:** three consecutive seeded runs reach at least depth 2, one reaches depth 3,
and every run reports a cause of death. No balance numbers change in this workstream.

**Status:** complete. Seeds 20260605/20260606/20260607 died on depths 3/4/4 with causes
`Killed by Goblin Overlord`, `Killed by Stone Troll`, and `Killed by Dragon Wyrm`; the
200-turn smoke test passes; a 3-turn local-LLM smoke run also completed.

A 10-seed soak (20260601–20260610) produced nine deaths with real causes and one
max-turn run, with no crashes. It also exposed low-HP retreat oscillation (w/s or
a/d for 20+ turns). The agent now commits to a retreat direction for up to four
turns and avoids immediate reversal. A second soak removed the long oscillations,
reduced depth-2 deaths from five to three, and reached depth 6.

A 30-seed soak (20260601–20260630) confirmed the fix: 22 deaths with real causes,
8 max-turn survivors, no crashes, and no invalid actions. Depths were 9 at depth
2, 8 at depth 3, 9 at depth 4, 2 at depth 5, and 2 at depth 6; the longest A→B→A
streak was 1. The remaining depth-2 cluster is a balance question for the next
plan, not a harness bug.

---

## 8. Sequencing and rough effort

| Order | Work | Effort | Exit criterion |
|---|---|---|---|
| 1 | W1.2, W1.3, W1.4, W1.5 (test trust, no feature work) | 1 day | 2 red clusters gone; suite stable |
| 2 | W1.1 keep_alive (if D1 = implement) + report correction | 1 day | 15/15 GPU tests pass |
| 3 | W2 docs | 0.5 day | no stale d20/AC claims |
| 4 | W3 hygiene + D2 | 0.5–1 day | clean `git status` after a run |
| 5 | W5 agent v1 + death cause | 2–3 days | seeded run reaches depth 2–3 with a cause |
| 6 | W4 phases A–D | 1–1.5 weeks | `darkdelve.py` < 1,500 lines, snapshots unchanged |
| 7 | W4 phases E–F | 1–1.5 weeks | `darkdelve.py` < 800 lines, suite green |
| 8 | Revisit floor-2 balance with real telemetry | new plan | data-driven, not guessed |

Workstreams 1–3 are independent and can land in any order; W4 should not start until the
suite is green, otherwise refactor regressions are indistinguishable from the existing red.

---

## 9. Verification protocol

- Record the baseline output once, before changes:
  `python -m pytest -q 2>&1 | tail -5`.
- Every change: run the focused test file first, then the full suite. Preserve exit status
  (`set -o pipefail` or capture `$?`); do not pipe through `head`/`tail` in a way that hides
  failure.
- Never weaken an assertion to go green. The only test being deleted is the hardcoded
  indentation check, replaced by behaviour/AST coverage.
- After each refactor phase: full suite + seeded level/combat snapshots + save/load round
  trip.
- For W5: run the agent three times with the same seed; confirm identical action sequences
  (determinism) and identical telemetry shape.
- Docs: grep checks listed in §4.
- Hygiene: launch, play one turn, quit, then `git status --porcelain` must be empty.

---

## 10. Open questions

None outstanding. D1 and D3 are decided; W1–W3, W5, and W4 Phases A–F are complete.
The remaining follow-up is a data-driven floor-2 balance plan.
