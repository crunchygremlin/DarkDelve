# DarkDelve

A traditional roguelike with local LLM content generation. Single binary, no external dependencies.

## Features

- **Traditional roguelike gameplay**: Turn-based, grid-based, permadeath, procedural generation
- **Local LLM integration**: Uses Ollama (qwen2.5-coder:7b) for dynamic content generation
- **Embedded Ollama**: Game manages Ollama subprocess automatically
- **Persistent caching**: SQLite cache for LLM generations survives restarts
- **Character classes**: Warrior, Rogue, Mage, Cleric with unique skills
- **Energy-based turn system**: Speed-based scheduling like classic roguelikes
- **Full inventory/equipment**: Weight management, equipment slots, identification minigame
- **Hunger/food clock**: Classic survival pressure
- **Multi-level dungeon**: 26 levels with branches (Catacombs, Abyss)
- **Save/Load**: Save on quit, permadeath on death
- **High scores**: Local leaderboard
- **Single binary distribution**: PyInstaller build with bundled Ollama

## Quick Start

### Prerequisites
- Python 3.9+
- pip packages: `tcod numpy pyyaml requests`

### Development Run
```bash
# Install dependencies
pip install -r requirements.txt

# Run directly
python darkdelve.py
```

### Build Standalone Executable
```bash
# Install PyInstaller
pip install pyinstaller

# Build (downloads Ollama binaries automatically)
python build.py

# Run the executable
./dist/darkdelve
```

## Controls

| Key | Action |
|-----|--------|
| WASD / Arrow Keys | Move / Attack |
| Space | Wait |
| `,` / `g` | Pick up item |
| `i` | Inventory |
| `c` | Character screen |
| `>` | Descend stairs |
| `<` | Ascend stairs |
| `ESC` | Menu (Save & Quit / Quit) |

## Gameplay

### Character Classes
- **Warrior**: High HP, melee combat, shield block
- **Rogue**: High DEX, backstab, evasion, trap disarm
- **Mage**: Spells (fireball, blink, shield), low HP
- **Cleric**: Healing, turn undead, divine strike

### Systems
- **Combat**: d10 attack rolls against Defense Value (DV), critical hits, damage dice
- **Identification**: Potions/scrolls unidentified until used or identified
- **Hunger**: Nutrition decreases each turn; starvation causes damage
- **Permadeath**: Death deletes save; high score recorded
- **Progression**: XP from kills, level up for HP and skill points

### LLM Content Generation
The game uses a local Ollama instance to generate:
- Level themes (atmosphere, hazards, tile sets)
- Monster rosters (unique enemies per level)
- Items (weapons, armor, potions, scrolls with special effects)

All generations are cached in SQLite for instant reuse.

## Milestones

Plan: DM LLM impact on play and fun. Three milestones are done.

- **m8 — Tone dials.** Alignment (-2 evil..+2 good), grit (-2 clean..+2 gritty) and a free-text genre reach the level theme and floor-plan prompts. The theme prompt now asks for three concrete `tone_markers`, bans gore words at grit -2 and requires blood/rot at grit +2. The floor-plan `tone` is shown to the player in the floor-goal message. New tests: `tests/test_theme_dials.py`.
- **m9 — Melee range.** One rule: Manhattan distance <= 1, matching `CombatResolver`. The AI stepped in first before attacking. New tests: `tests/test_melee_range_gap.py`.
- **m10 — Remove dead knob.** Removed `enable_level_design` from `config/game.yaml`; no code read it. An unseeded test (`test_floor1_telemetry`) was made deterministic by pinning seed 20260605.
- **m11 — Corpse-line pool.** Opt-in `enable_corpse_lines` (default off). One LLM call per floor fills a pool of 6 lines; `on_kill` picks from it, so per-kill latency is zero. Measured 2.33s (depth 2) and 2.81s (depth 3). The lines now obey the tone dials (alignment, grit, genre).

Suite: 1472 passed, 24 subtests. Playtest seed 20260605, 120 turns, depth 3, alive, 22 kills.

## Configuration

Edit `config/game.yaml` to customize:
- Display settings (resolution, tileset)
- Dungeon parameters (size, rooms, depth)
- LLM settings (model, temperature, timeout)
- Gameplay toggles (permadeath, hunger, identification)
- Class stats and starting gear

## Project Structure

```
DarkDelve/
├── darkdelve.py          # Entry point and compatibility facade
├── src/                  # Application, domain, infrastructure, presentation
├── build.py              # Build script
├── config/
│   └── game.yaml         # All configuration
├── assets/
│   └── tilesets/         # Font tilesheet
├── vendor/               # Bundled Ollama binaries (gitignored)
├── cache/                # LLM generation cache (gitignored)
├── saves/                # Save files (gitignored)
├── highscores.json       # Leaderboard
├── requirements.txt      # Python dependencies
└── README.md
```

## Distribution

The build script creates a standalone executable with:
- Bundled Ollama binary for the platform
- Config, assets, and vendor directories
- No installation required - just run the binary

## License

MIT License - See LICENSE file for details.

---

*Combat and architecture references verified on 2026-11-07 against commit `abfb048`.*