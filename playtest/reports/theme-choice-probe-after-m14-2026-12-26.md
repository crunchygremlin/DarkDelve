# Level-theme choice probe (2026-12-26)

- Model: qwen2.5-coder:7b-instruct
- Time: 2026-12-26T06:23:32-0800
- Prompt params: {"temperature": 0.7, "top_p": 0.9, "num_predict": 1024, "num_ctx": 4096}
- Current prompt sha256: 1747b648f9eacd49
- Base prompt says crypt example: False

## Tile-set distribution per condition

| condition | n | temp | payload | tiles | crypt % | monsters | names with crypt/tomb/grave |
|---|---:|---:|---|---|---:|---|---|
| options_temp0.0 | 5 | 0.0 | options | ruins=5 | 0% | undead=5 | - |
| options_temp0.7 | 6 | 0.7 | options | ruins=6 | 0% | beast=1, undead=5 | - |
| options_temp1.0 | 5 | 1.0 | options | abyssal=1, crypt=1, ruins=3 | 20% | demon=1, undead=4 | - |
| options_temp1.3 | 5 | 1.3 | options | crypt=1, ruins=4 | 20% | undead=5 | - |
| game_payload_temp0.0 | 4 | 0.0 | top_level | ruins=4 | 0% | undead=4 | crypt=1 |
| game_payload_temp0.7 | 4 | 0.7 | top_level | abyssal=1, crypt=1, ruins=2 | 25% | undead=4 | - |
| example_ruins | 5 | 0.7 | options | ruins=5 | 0% | beast=1, demon=1, undead=3 | - |
| example_crystal | 5 | 0.7 | options | crystal=4, ruins=1 | 0% | elemental=2, undead=3 | - |
| explicit_no_crypt | 5 | 0.7 | options | crypt=1, ruins=4 | 20% | beast=1, undead=4 | tomb=1 |
| theme_prison | 4 | 0.7 | options | cave=1, ruins=3 | 0% | demon=1, undead=3 | - |
| theme_bright_garden | 4 | 0.7 | options | garden=2, temple=2 | 0% | beast=3, elemental=1 | - |
| theme_crystal_cavern | 4 | 0.7 | options | crystal=4 | 0% | elemental=2, undead=2 | crypt=2 |
| dials_clean_good | 5 | 0.7 | options | garden=3, temple=2 | 0% | beast=3, elemental=2 | - |
| dials_gritty_evil | 4 | 0.7 | options | ruins=4 | 0% | undead=4 | - |

## Prompt (base condition)

```
Generate a roguelike level theme for depth 2 in the main branch.
DUNGEON THEME: Echoes of Despair
DUNGEON MOOD: cynical
THEME: Echoes of Despair | MOOD: cynical
Match the name, description and hazards to this theme, mood and tone.
Choose tile_set, monster_theme and loot_theme to fit the dungeon theme; do not default to crypt.
The level name must be new, not a copy of the dungeon theme.

Pick ONE value for each field below (do not copy the list of options):
- tile_set: one of cave, ruins, crypt, fungal, crystal, abyssal, temple, garden
- monster_theme: one of goblin, undead, demon, beast, elemental, abyssal
- loot_theme: one of martial, arcane, divine, primal
- hazards: zero or more of traps, lava, gas, darkness
Return JSON:
        {
          "name": "theme name",
          "description": "atmospheric description",
          "tone_markers": ["three concrete images of the tone"],
          "tile_set": "<one allowed tile_set word>",
          "room_types": ["standard", "vault"],
          "monster_theme": "<one allowed monster_theme word>",
          "loot_theme": "<one allowed loot_theme word>",
          "hazards": ["traps"],
          "boss": {"name": "", "abilities": []}
        }
```

## Finding notes

- Base prompt has a hardcoded crypt example: False; always-on anti-default rule: True.
- When the JSON example hardcoded crypt, the model copied it at every temperature tested (0.0, 0.7, 1.0, 1.3).
- The game previously sent temperature/top_p/num_predict at the top level of the Ollama request, where Ollama ignores them.

