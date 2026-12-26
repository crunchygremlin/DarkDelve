# LLM contribution to the game (DM)

What the DM LLM changes today, and where it only sets numbers.

## Mob strategy

- The DM produces a floor plan per floor: `strategy`, `tone`, `goal`, and knob overrides.
- `strategy` picks one of standard / gauntlet / den_heavy / treasure_bait / quiet.
- The strategy changes spawn counts, item counts, item power scale, and clue count. It does not change monster AI or behavior text.
- The strategy name and description are NOT shown to the player. Only `goal` and `tone` are shown ("Floor goal: ... (tone: ...)").
- Monster behavior scripts are generated separately per entity by the LLM, not by the floor strategy.

Gap: the player never sees why the floor feels different. The strategy is invisible.

## Theme in dungeon design

- The DM sets a run theme and mood (entity memory). These reach `generate_level_theme`.
- The level theme sets name, description, tone_markers, tile_set, monster_theme, loot_theme, hazards, boss.
- `monster_theme` is then overwritten by `monster_theme_for_depth(depth)` (depth-based), so the LLM's monster_theme choice is discarded.
- The theme description and tone are shown when entering the floor.
- Hazards clamp by dial: clean (grit < 0) drops lava and darkness, good (alignment > 0) drops gas, and an emptied list falls back to traps (p_my15c36j_b8dd5c).

Gap: the LLM's `monster_theme` is ignored; the roster is themed by depth, not by the LLM.

## Text the DM already adds

- Floor goal + tone (shown).
- Level name + description + tone markers (shown).
- Corpse lines (opt-in pool, shown on kill).
- Clue directives (notes, murals, barks).
- Entity mood telemetry.

## Next focus

Make the DM's strategy and theme visible as text, and let the DM's monster_theme choice reach the roster. Both are text/visibility changes before any new mechanic.
