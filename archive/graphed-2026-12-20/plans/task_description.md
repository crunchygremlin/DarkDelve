# Task: Depth-aware monster power scaling + level theming (SYSTEM)

## Goal
Monster power must align with floor depth. Levels should be themed by the creatures
that LIVE there, so the player can gain power and delve deeper:
- L1: spiders + goblins.
- L2: a GOBLIN HOME — guard/checkpoint mobs around stairs up/down; the
  rest of the rooms are goblin supplies / living space (domestic, weak).
- Deeper: food grows scarce, so monsters that do NOT need to eat dominate
  (elementals, undead). Progression: player grows strong enough to descend.

## Why it is broken now
- `generate_monster_roster(theme, depth, threat_bias)` at darkdelve.py:1409 asks the
  LLM for a FIXED tier mix (3 minion/3 soldier/1 elite/1 boss) with NO depth
  power scaling. `threat_bias` (darkdelve.py:2592) is computed but the prompt
  ignores it for power.
- CB-001 (plans/CB-001_design.md) caps power ONLY in combat math
  (combat_factors.py POWER_CAP=40, DEFENSE_CAP=30, POWER_ATTACK_DIVISOR=4).
  It does NOT cap the `power` value used for tier/strength assignment or LLM
  roster generation. So a depth-2 monster is still generated boss-tier and
  "acts many levels stronger than the character."
- `MobTemplate` (darkdelve.py:663) carries power/defense/to_hit_bonus/
  damage_bonus/hp/tier. `MobTier` (darkdelve.py:358) = MINION/SOLDIER/ELITE/BOSS.
- Flow: generate_level (darkdelve.py:2473) -> _generate_standard_level
  (2570) -> generate_level_theme (1358, sets monster_theme) ->
  generate_monster_roster (1409). L1 uses _generate_floor1 / floor1_spawner.py.

## Architect reading list (summaries)
1. architecture/dungeon_item_systems.md — Difficulty-aware generator vision:
   DungeonLevel (rooms with room_type: normal/treasure/boss/puzzle/shrine/trap),
   MobSpawn (mob_type, position, social_structure_hint), PowerLevels, DifficultyMode.
   level_design_service.generate_level_layout + floor1_spawner.spawn_all exist.
   APPLIES: goblin-home layout = room_type + MobSpawn placement; power scaling =
   PowerLevels / DungeonLevel.difficulty.
2. architecture/map_system.md — Room-and-corridor gen, dungeon_map[x,y], rooms
   list, stairs up near entrance / down far. APPLIES: place checkpoint guards near
   stair_up_pos / stair_down_pos; supply rooms in other rooms.
3. architecture/entity_ai_system.md (PowerLevels S147, MobTier config S342) —
   PowerLevels dataclass (offensive/defensive: melee_strength, evasion...); per-mob
   config with power_levels (goblin melee_strength:5). PlayerProfile from Stats+
   PowerLevels. APPLIES: depth->power band must set monster power consistent with
   character progression.
4. plans/CB-001_design.md — Combat rebalance: combat_factors.py caps power in
   COMBAT MATH only. APPLIES: new scaling sets `power` BEFORE CB-001 caps, so
   depth-2 monsters are not generated boss-tier. Keep CB-001 as backstop.

## Deliverable (Architect design doc at plans/)
A design specifying:
(a) Depth->power band formula/table (expected monster power ~ character power at
    that depth; tiers within band).
(b) Depth->monster-type theme map (L1 spiders/goblins; L2 goblin home; deeper
    elementals/undead as food scarce).
(c) L2 layout rules: checkpoint/guard mobs adjacent to stair up/down; weak
    supply/domestic mobs+items in other rooms; treat as living space.
(d) Deeper bias: as depth up & food down, weight selection to elementals/undead.
(e) Integration: modify generate_monster_roster prompt + post-coercion to apply the
    depth band; modify _generate_standard_level to set monster_theme per depth map
    and place checkpoint guards near stairs; align floor1_spawner (L1 spiders/
    goblins). Deterministic fallback if LLM unavailable. Keep CB-001 caps.
(f) Tests: depth-2 roster power <= band; L2 has guards near stairs; deeper
    levels favor elementals/undead.

## Constraints
- Do NOT edit source code (Architect only designs). Return design doc to Orchestrator.
- Keep LLM content generation working; provide deterministic fallback.
- Must be testable (per project rules: add tests for the problem).
- Respect 500-line read limit on data/telemetry files.
