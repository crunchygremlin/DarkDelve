# Level-theme choice probe (2026-12-26)

- Model: qwen2.5-coder:7b-instruct
- Time: 2026-12-26T05:23:36-0800
- Prompt params: {"temperature": 0.7, "top_p": 0.9, "num_predict": 1024, "num_ctx": 4096}
- Current prompt sha256: af04ce1588753e4f
- Base prompt says crypt example: True

## Tile-set distribution per condition

| condition | n | temp | payload | tiles | crypt % | monsters | names with crypt/tomb/grave |
|---|---:|---:|---|---|---:|---|---|
| options_temp0.0 | 5 | 0.0 | options | crypt=5 | 100% | undead=5 | crypt=5 |
| options_temp0.7 | 6 | 0.7 | options | crypt=6 | 100% | goblin=3, undead=3 | crypt=4 |
| options_temp1.0 | 5 | 1.0 | options | crypt=5 | 100% | goblin=3, undead=2 | crypt=2 |
| options_temp1.3 | 5 | 1.3 | options | crypt=5 | 100% | goblin=2, undead=3 | crypt=1 |
| game_payload_temp0.0 | 4 | 0.0 | top_level | crypt=3, ruins=1 | 75% | goblin=3, undead=1 | crypt=1, tomb=2 |
| game_payload_temp0.7 | 4 | 0.7 | top_level | crypt=4 | 100% | goblin=2, undead=2 | tomb=1 |
| example_ruins | 5 | 0.7 | options | crypt=1, ruins=4 | 20% | goblin=2, undead=3 | crypt=1 |
| example_crystal | 5 | 0.7 | options | crypt=2, crystal=3 | 40% | goblin=2, undead=3 | crypt=1 |
| explicit_no_crypt | 5 | 0.7 | options | cave=1, crypt=2, fungal=1, ruins=1 | 40% | goblin=1, undead=4 | - |
| theme_prison | 4 | 0.7 | options | crypt=3, ruins=1 | 75% | goblin=1, undead=3 | crypt=1 |
| theme_bright_garden | 4 | 0.7 | options | crypt=1, ruins=3 | 25% | goblin=3, undead=1 | - |
| theme_crystal_cavern | 4 | 0.7 | options | crystal=4 | 0% | elemental=3, undead=1 | - |
| dials_clean_good | 5 | 0.7 | options | crypt=3, ruins=2 | 60% | elemental=1, goblin=4 | crypt=2 |

## Prompt (base condition)

```
Generate a roguelike level theme for depth 2 in the main branch.
DUNGEON THEME: Echoes of Despair
DUNGEON MOOD: cynical
THEME: Echoes of Despair | MOOD: cynical
Match the name, description and hazards to this theme, mood and tone.

Pick ONE value for each field below (do not copy the list of options):
- tile_set: one of cave, ruins, crypt, fungal, crystal, abyssal
- monster_theme: one of goblin, undead, demon, beast, elemental, abyssal
- loot_theme: one of martial, arcane, divine, primal
- hazards: zero or more of traps, lava, gas, darkness
Return JSON:
        {
          "name": "theme name",
          "description": "atmospheric description",
          "tone_markers": ["three concrete images of the tone"],
          "tile_set": "crypt",
          "room_types": ["standard", "vault"],
          "monster_theme": "goblin",
          "loot_theme": "martial",
          "hazards": ["traps"],
          "boss": {"name": "", "abilities": []}
        }
```

## Finding notes

- The JSON example in the real prompt hardcodes `"tile_set": "crypt"`; the anti-crypt line only exists in the dials style rule, which is empty when the default dials are 0/0 and no genre is set.
- The game sends `temperature`/`top_p`/`num_predict` at the top level of the Ollama request; Ollama's API reads them from `options`. In the probe, top-level temperature 0.0 varied like default sampling, while options temperature 0.0 repeated the same reply.

