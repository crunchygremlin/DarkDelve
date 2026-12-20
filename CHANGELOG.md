# Changelog

All notable changes to this project are documented in this file.

## Unreleased

### Added

- Added direct in-process local AI playtester integration through [`src/infrastructure/services/mcp_integration.py`](src/infrastructure/services/mcp_integration.py).
- Added `Game.process_action()` and action-aware `Game.main_loop()` support for non-blocking playtester-driven turns.
- Added textual frame extraction via `Game.render_frame_text()` for local Ollama player-agent prompts.
- Added `playtest.enabled` and `playtest.config_path` configuration in [`config/game.yaml`](config/game.yaml).
- Added playtester integration tests and action-level regression tests.
- Documented in-process playtester usage, contracts, and gotchas in the architecture and playtest documentation.
- Clues now render: notes are read on pickup, murals and clue barks appear on sight, and the story banks fill a floor when the model returns nothing.
- Added `GuardianLedger`; monster power/defense bands now shift with the Guardian's denial pressure instead of the inert `threat_bias`.
- Added validated per-floor plans: the DM picks a strategy, tone, and local goal before generation, and deterministic helpers clamp spawns, loot counts, and item power (fallback: `standard`).
- Floor loot is now generated procedurally from a Fuzion-style point budget scaled by depth and Guardian pressure, replacing the per-theme cached item list.
