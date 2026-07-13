# Task Description: LLM-DM as Trapped Entity + LLM-Guided Dungeon Theme (CRITICAL)

## Complexity: CRITICAL
Touches save system (cross-run persistence), game loop / end-game state machine,
level generation + theme, entity memory. Pipeline: Orchestrator -> Architect ->
Orchestrator -> Coder -> Orchestrator -> Play Tester -> Orchestrator -> Debugger (on fail).

## Primary Goal
The local-LLM Dungeon Master IS a sentient entity trapped at the bottom of the dungeon
(depth 26, The Abyss per config/game.yaml). It guides ALL level creation via an
LLM-set dungeon THEME derived from game logs + its persistent cross-run memory, with
logical evolution as the player descends. It cannot cheat (no player invulnerability,
no direct win) but subtly influences the dungeon through in-world clues and biased
generation. A FIXED final challenge guards the bottom; beating it triggers a two-branch
end-game. Mostly gameplay, not walls of text.

## Design Foundations (already exist — EXTEND, do not rebuild)
- LevelDesignService._build_level_prompt + DungeonMasterAgent.build_evolution_prompt
  already do theme/continuity. Extend them.
- config/game.yaml: max_depth 26; branches main(1-15), catacombs(10-20, unlock
  found_catacombs), abyss(20-26, unlock defeated_catacombs_boss). Bottom = depth 26.
- SaveSystem + game_session.save_state exist. DMGlobalMemory (just built) persists like
  BehaviorLibrary. Extend to cross-run EntityMemory.

## Scope (Architect designs these)
1. EntityMemory (persistent, cross-run): extends DMGlobalMemory; accumulates adventurers
   seen, clues given, outcomes, player archetypes; written to disk (cache/entity_memory.jsonl
   or via SaveSystem). At run start the LLM reads logs + memory to SET the dungeon THEME
   (entity mood/story). Entity starts cynical (many failed adventurers) but hope rises as a
   player nears the bottom.
2. Theme injection + logical evolution: inject THEME + entity mood into LevelDesignService
   prompts and build_evolution_prompt; tie theme arcs to branches (catacombs/abyss); deeper
   = theme intensifies. Threat scales with depth (stronger monsters guard deeper levels and
   the bottom — per user clarification).
3. Subtle influence / clue directives: LLM emits compact "clue directives" the Coder turns
   into in-world objects — readable notes (items), murals/environmental text, NPC barks.
   NO walls of text, NO speeches, NO invulnerability. Entity may bias mob placement, item
   seeding, hazard rooms to help a promising adventurer.
4. Fixed bottom challenge: a FINAL challenge (guardian creature / trap / puzzle) at depth 26,
   defined ONCE, persisted, UNCHANGED until beaten (save flag e.g. defeated_abyss_final).
   Stronger monsters guard the approach. This is the "prepare for the bottom" encounter.
5. End-game state machine (end-game code): on defeating the final challenge, present TWO
   options:
   (A) Leave the dungeon and play again — everything differs EXCEPT the entity, which
       remembers it was not freed; on replay the entity may become hostile/insane (crueler
       themes, harder, may hunt the player) but still wants freedom.
   (B) Free the entity — wipe run-specific state, KEEP entity memory, full fresh start.
6. "How do they eat": entity magically sustains the dungeon via the power at the bottom (the
   dungeon IS its body); some factions raid other levels/surface for flavor (theme only).
7. Telemetry/events: entity_mood, theme_set, clue_placed, endgame_choice.

## Constraints
- All existing 86+ tests must stay green; add tests for EntityMemory persistence, theme
  injection, fixed-bottom flag, end-game branch logic, clue placement.
- Entity MUST NOT make player invulnerable or directly win. Influence is subtle/bias only.
- Architect produces DESIGN ONLY (markdown). Returns to Orchestrator.

## Key Files (read before designing)
- plans/dm_improvements_design.md (prior DM work this builds on)
- src/domain/agents/dungeon_master_agent.py (build_evolution_prompt:393, _level_history)
- src/domain/services/level_design_service.py (_build_level_prompt, generate_level_layout)
- src/domain/value_objects/dm_memory.py (DMGlobalMemory — extend to EntityMemory)
- src/infrastructure/persistence/save_system.py (SaveSystem:11)
- src/application/game_session/game_session.py (save_state:297)
- config/game.yaml (dungeon.branches:89, max_depth:112, defeated_catacombs_boss:110)
- darkdelve.py (game loop / end-game hook point)
- src/domain/services/behavior_library.py (persistence pattern to mirror)
- architecture/agent_system.md, system_overview.md, gotchas.md
