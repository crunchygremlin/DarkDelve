# Game Systems Cheat Sheet

Quick reference for all major game systems. Update this when systems change.

---

## Core Architecture

| System | Location | Key Class/Function | Purpose |
|--------|----------|-------------------|---------|
| Game Loop | `src/application/game_session/game.py` | `Game.main_loop()` | Drives the entire game; processes player + monster turns |
| Energy/Turn Scheduler | `src/domain/services/energy_system.py` | `EnergySystem` | Determines who acts and when |
| Entity System | `src/domain/entities/core_entities.py` | `Entity` | Base class for all game objects (player, mobs, items) |
| Game State | `src/application/game_session/game_state.py` | `GameState` | Per-run seed, depth, kills, score, and death cause |
| Map/Dungeon | `src/application/game_session/game.py` | `dungeon_map` (np.ndarray) | 2D grid; `True`=wall, `False`=floor |
| Rendering / Input | `src/presentation/ui.py`, `src/presentation/input_handler.py` | `UI`, `InputHandler` | HUD/map rendering and keyboard action dispatch |
| FOV | `src/domain/services/fov_system.py` | `FOVSystem` | Computes visible tiles from player position |
| Content Generation | `src/application/services/content_generator.py` | `ContentGenerator` | LLM-powered theme/monster/item generation |

## Combat

| Component | Location | Purpose |
|-----------|----------|---------|
| Combat Resolver | `src/domain/services/combat_resolver.py` | `CombatResolver.resolve_attack()` | Monolith attack path |
| Combat Config | `src/domain/value_objects/combat_config.py` | `COMBAT_CONFIG` | Single source of combat constants |
| Combat Event | `src/domain/value_objects/core_types.py` | `CombatEvent` | Result object for attacks (re-exported by `darkdelve.py`) |
| Hit Results | `src/domain/value_objects/core_types.py` | `HitResult` enum | HIT, MISS, CRITICAL, CRITICAL_FAIL |
| Combat Log | `src/domain/value_objects/core_types.py` | `CombatLog` | Records all combat events |

### Combat Formula

Two combat paths currently coexist. Do not treat either as the universal
formula; the monolith and the modular services are the known drift.

```text
Monolith path (CombatResolver.resolve_attack):
  attack = d10 + dex modifier + half of raw power + weapon to-hit
  DV     = BASE_DV + dex modifier + int(defense * DEFENSE_COMPRESSION) + dodge
  damage = weapon dice + half of raw power + damage bonus - armor value (min 1)
  natural 10 = critical; natural 1 = critical fail

Modular Fuzion path (src/domain/services/combat_factors.py):
  attack = d10 + reflex + min(power, POWER_CAP) // POWER_ATTACK_DIVISOR
           + to-hit + weapon mastery + level
  DV     = BASE_DV + reflex + int(min(defense, DEFENSE_CAP) * DEFENSE_COMPRESSION)
           + dodge + skill/level terms
  damage = weapon dice + half of raw power + damage bonus - armor value (min 1)
```

The constants live in `combat_config.py`: `DIE_SIDES=10`, `BASE_DV=6`,
`DEFENSE_COMPRESSION=0.2`, `POWER_CAP=40`, `DEFENSE_CAP=30`, and
`POWER_ATTACK_DIVISOR=4`. The monolith path still uses half of raw power and
does not apply `POWER_CAP`; that is the current drift, not a second source of
truth.

## Dungeon Master (dual role)

The local-LLM `DungeonMasterAgent` runs **both sides** of the dungeon: the Prison
(which wants the player stopped) and the Prisoner (the entity at depth 26, which
wants the player to arrive able to beat it). It sets the run theme and mood, biases
monster bands, leaves clues, and keeps cross-run memory. It never writes player
stats, never sets a win flag, and the Warden is frozen.

| Lever | Location | Rule |
|---|---|---|
| Theme + mood | `src/domain/value_objects/entity_memory.py` | set once per run by the LLM; mood follows depth (cynical → desperate → hopeful), `hostile`/`freed` are terminal |
| Clues | `src/domain/agents/dungeon_master_agent.py` → `Game._place_clue_directives` | 2–4 per floor, ≤80 chars. Notes are read on pickup; murals and clue barks render on sight; when the model returns nothing, the story banks fill the floor |
| Floor plan | `src/domain/services/floor_plan_director.py` → `Game._generate_standard_level` | one LLM call per floor returns strategy/tone/goal; the engine validates, clamps spawns (3–18) and loot (4–16), and falls back to `standard` on any failure |
| Loot | `src/application/services/procedural_item_generator.py` | procedural point-budgeted items: depth and pressure set the Fuzion-style point budget, and stats/effects are the spend, so loot power is capped without a model call |
| Pressure | `src/domain/value_objects/guardian_ledger.py` → `Game._generate_standard_level` | `GuardianLedger` turns `stones_taken` into `pressure = denial / 45`; pressure shifts the monster band centre (power 0→−4, defense 0→−3) before the cap clamp |
| Difficulty feedback | `Game._record_level_performance` → `FloorRecord` | one scorecard per floor (damage, turns, close calls, kills, stones) fed to the next floor plan as context; it never scales stats |
| Endgame | `src/application/services/endgame_service.py` | leave → entity becomes hostile; free → serene; memory persists |

Pressure moves the band at depths below `POWER_CAP`, and clues are rendered. Stones
are placed on depths 3, 6, 9, 12, 15, 18, 21 and 24 in a guarded den; claiming one
adds `stones_taken` and a per-depth flag, so re-climbing cannot mint a second. A node
is a **one-pass offer**: leave the floor without claiming it and the den seals
(`siphon_forfeit_depth_N`), so a stone can never be collected on the way back up.
Taking a stone raises containment, which makes later floors quieter *and* poorer;
skipping keeps the garrison strong and its floors crowded, so a rich floor is only
ever banked by leaving the node behind. The economy that spends them is still design only (see the design doc's §3 "Verified
gaps in the levers"). The per-floor scorecard is now recorded
and passed to the floor plan as context; it is deliberately not a difficulty
multiplier, so the DM shapes the next floor's intent without touching stats.

Currently the DM has a **voice**, a **theme**, and a per-floor **plan** (strategy,
tone, local goal), but no aid budget and no strength gate: it cannot spend to help
a struggling player, and nothing checks whether the player can beat the Warden. The
two-purse economy is in
[`plans/dm_dual_role_design.md`](../plans/dm_dual_role_design.md) and is **not
implemented**; the plan/validator half now exists without the purses.

### The story layer (Guardian and Prisoner)

The fiction sits behind a swappable `StoryModule` so the systems stay story-blind
(text banks included, so clues and themes work with no model available). The
reference module is **the prison**: a **Guardian** — the Warden at depth 26 — whose
power is one pool split between containing the Prisoner and denying the delver,
and a **Prisoner** that siphons from that pool. One integer therefore drives both
the next floor's pressure and the prisoner's aid: a stone taken is a transfer, not
a bonus. The Guardian wins if you leave; the Prisoner wins if you kill the Guardian;
the delver comes alone because a crowd would force the Guardian to abandon
containment. Barks are specified as a **combat command channel** — leaders issue
orders, subordinates report back, the chain of command routes both, and the player
decodes the vocabulary by watching what follows each bark (`SkillSet.language`
shortcuts it, gated per tongue). The story text pack (the **prison** module), bark
routing and the codex are implemented (`story_module.py` / `story/prison.py`,
`bark.py` / `bark_channel.py`, `bark_codex.py`); the Guardian ledger and stones are
implemented; the strength gate is not. Design and build order:
[`plans/prisoner_guardian_design.md`](../plans/prisoner_guardian_design.md).

That proposal also has the prisoner **expecting the player to die** — it bets small
on hopeful candidates rather than building a champion — and funds its purse from
**siphon crystals**: one per selected floor, locked in a guarded den. Claiming one
gives the prisoner two aid points on the *next* floor and costs the prison one
pressure point, because the crystal was the prison's power. No crystal may change
the Warden's stats; that rule is what keeps the final fight unwinnable by farming.

## Movement

| Function | Location | Behavior |
|----------|----------|----------|
| `Entity.move_to()` | `src/domain/entities/core_entities.py` | Absolute position move with collision check |
| `Entity.move()` | `src/domain/entities/core_entities.py` | Delta move (legacy) |
| `Entity.move_towards()` | `src/domain/entities/core_entities.py` | One step toward target (Chebyshev) |
| `Entity.can_move_to()` | collision check | Bounds + wall + blocker check |
| `find_path()` | `src/domain/services/navigation.py` | A* path around walls and blocking entities |
| `tunnel_between()` | `src/domain/services/navigation.py` | Carves an L-shaped corridor between rooms |

## Agent AI System

| Component | Location | Purpose |
|-----------|----------|---------|
| Agent Base | `src/domain/agents/base.py` | `Agent`, `PerceptionResult` |
| RandomAgent | `src/domain/agents/llm_agent.py` | `RandomAgent` — default monster AI |
| LLMAgent | `src/domain/agents/llm_agent.py` | LLM-powered decisions (optional) |
| CommanderAgent | `src/domain/agents/commander_agent.py` | Boss AI with tactical orders |
| Agent Manager | `src/domain/agents/commander_agent.py` | `AgentManager` — tracks all agents |
| Turn Processor | `src/domain/agents/integration.py` | `AgentTurnProcessor` — executes agent actions |
| Actions | `src/domain/agents/actions.py` | `AgentAction`, `ActionType`, `ActionResult` |
| State | `src/domain/agents/state.py` | `AgentGameState`, `EntityState`, `ItemState` |

### Agent Decision Flow
```
AgentGameState → agent.perceive() → PerceptionResult → agent.decide() → AgentAction → processor.execute()
```

### Action Types
| Type | Effect |
|------|--------|
| `MOVE_NORTH/SOUTH/EAST/WEST` | Delta movement |
| `MOVE_TO` | Path toward target position |
| `ATTACK` | Melee attack on target at new position |
| `ATTACK_TARGET` | Attack specific entity by ID |
| `PICKUP` | Pick up item at feet |
| `WAIT` | Do nothing |
| `HOLD_POSITION` | Commander order |

## Perception

| Component | Location | Purpose |
|-----------|----------|---------|
| Perception Service | `src/domain/services/perception_service.py` | `PerceptionService` — computes what an entity perceives |
| Perception Status | `src/domain/value_objects/perception.py` | `PerceptionStatus`, `PerceptionModifiers` |
| Perception Component | `src/domain/components/perception_component.py` | `PerceptionComponent` — attached to entities |
| FOV Query | `src/application/game_queries/fov_query.py` | FOV query interface |

### Perception Modifiers (per mob type)
| Mob Type | Sight | Hearing | Special |
|----------|-------|---------|---------|
| Undead | 8 | 4 | magic_sense=8 |
| Goblin | 6 | 14 | noise_sensitivity=1.3 |
| Wolf | 8 | 18 | smell=12 |
| Bat | 2 | - | echolocation=14 |
| Default | 8 | 8 | - |

## Behavior Trees

| Component | Location | Purpose |
|-----------|----------|---------|
| Behavior Script Service | `src/domain/services/behavior_script_service.py` | Evaluates behavior trees |
| Behavior Script | `src/domain/value_objects/behavior_script.py` | `BehaviorScript`, `BehaviorNode`, `BehaviorAction` |
| Behavior Component | `src/domain/components/behavior_component.py` | Attached to entities with scripts |

### Node Types
- `ACTION` — performs an action if conditions pass
- `CONDITION` — checks a condition (no action)
- `SELECTOR` — tries children until one succeeds
- `SEQUENCE` — runs all children; fails if any fails
- `PARALLEL` — runs all; returns first action

## Dungeon Generation

| Component | Location | Purpose |
|-----------|----------|---------|
| Dungeon Generator | `src/application/services/dungeon_generator.py` | `DungeonGenerator` — procedural rooms + corridors |
| Level Design Service | `src/domain/services/level_design_service.py` | Higher-level level theming |
| Content Cache | `src/infrastructure/content_cache.py` | `ContentCache` — SQLite prompt-hash cache |
| Content DB | `cache/content.db` | Cached LLM-generated content |

## Player Systems

| System | Location | Purpose |
|--------|----------|---------|
| Inventory | `src/domain/components/inventory.py` | Item storage, weight limits |
| Equipment | `src/domain/components/equipment.py` | Equipped items (weapon/armor) |
| Survival | `src/domain/services/survival_service.py` | Hunger, effects |
| Player Agent | `player_agent.py` | LLM-based player controller (playtests) |

## Map Conventions

```
dungeon_map[x, y]  — indexed as [x, y] not [row, col]
True  = wall (blocked)
False = floor (walkable)

Entity.x = column position
Entity.y = row position

Distance: Chebyshev (max of abs dx, abs dy) for movement
          Manhattan (abs dx + abs dy) for perception
```

## Turn Processing Order

```
1. tick_energy() — all entities gain speed energy
2. next_actor() loop:
   a. Pick highest-energy actor (random tie-break)
   b. If player: process input, then BREAK (player acts once per frame)
   c. If monster: process AI action, continue loop
3. When no actor has ≥ 100 energy → frame ends
4. Wait for next player input
```

## Key Constants

| Constant | Value | Purpose |
|----------|-------|---------|
| Energy threshold | 100 | Energy needed to act |
| Default speed | 100 | Energy gained per tick |
| FOV radius | 8 | Player vision range |
| Melee range | 1 | Attack only at adjacent tiles |
| Base DV | 6 | Defense Value before reflex, defense, and dodge |
| Max nutrition | 2000 | Full hunger bar |
| XP to level 1→2 | 100 | Level up threshold |

---

## Recent Changes (map-rebuild branch)

- **Energy system fix**: `main_loop` now processes ALL actors with energy ≥ 100 per frame (was: only one)
- **Random tie-breaking**: `next_actor()` picks randomly among highest-energy actors (was: always first in list)
- **Player position in perception**: `PerceptionResult` now includes `player_position` so monsters can navigate toward the player even when outside FOV
- **Alternative step finding**: `_execute_movement()` tries perpendicular directions when blocked by non-enemies
- **Agent system setup**: Tests now properly initialize `AgentTurnProcessor` and register `RandomAgent` instances

---

*Combat and architecture references verified on 2026-11-07; W4 Phases D–F moved the runtime, generation, and presentation systems into `src/`.*
