# Local DM LLM interrogation

- Date: 2026-12-26T02:30:56-0800
- Model: `qwen2.5-coder:7b-instruct` (parameter_size=7.6B, quantization_level=Q4_K_M)
- Params: {"temperature": 0.7, "top_p": 0.9, "num_predict": 1024, "num_ctx": 4096}
- Ollama: http://127.0.0.1:11434/api/generate

## Rule pass rates

### theme

| Variant | Samples | parse_ok | single_tile_set | single_monster_theme | single_loot_theme | allowed_hazards | three_tone_markers | no_pipe_lists | all_rules_pass | single_tile_set_current |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | 6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| one_value_explicit | 6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| dials_grit-2 | 3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| dials_grit+2 | 3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| bright_tiles | 3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| bright_clean_good | 3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 2/3 | 3/3 |

### map

| Variant | Samples | parse_ok | size_ok | rooms_4_to_8 | rooms_no_overlap | corridors_centred | stairs_in_rooms | entities_in_rooms | all_rooms_reachable | coords_in_bounds | all_rules_pass | first_valid |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | 5 | 5/5 | 5/5 | 5/5 | 5/5 | 0/5 | 3/5 | 4/5 | 1/5 | 5/5 | 0/5 | 1/5 |
| centres_explicit | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 0/4 | 2/4 | 0/4 | 0/4 | 3/4 | 0/4 | 0/4 |
| rules_first | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 0/4 | 2/4 | 1/4 | 1/4 | 2/4 | 0/4 | 0/4 |
| format_json | 4 | 4/4 | 4/4 | 4/4 | 3/4 | 0/4 | 1/4 | 2/4 | 2/4 | 4/4 | 0/4 | 0/4 |
| two_step | 4 | 3/4 | 3/4 | 3/4 | 2/4 | 2/4 | 2/4 | 2/4 | 1/4 | 2/4 | 0/4 | 1/4 |
| game_exact | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 0/4 | 1/4 | 0/4 | 2/4 | 3/4 | 0/4 | 0/4 |
| room_refs | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 3/4 | 3/4 | 4/4 |
| code_prompt | 4 | 4/4 | - | 4/4 | 4/4 | - | - | - | - | - | - | - |

### roster

| Variant | Samples | parse_ok | exactly_8_monsters | tier_mix_exact | power_in_band | defense_in_band | highest_power_is_boss | ascii_symbols | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | 5 | 5/5 | 4/5 | 4/5 | 4/5 | 5/5 | 3/5 | 3/5 | 1/5 |
| tier_slots | 5 | 5/5 | 5/5 | 5/5 | 1/5 | 5/5 | 4/5 | 5/5 | 0/5 |
| tier_slots_bands | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 |
| code_prompt | 4 | - | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 3/4 | - |

## Self-audit vs truth

- theme: 3 replies audited, 12/15 rule calls match truth, said-followed-but-failed=0, said-failed-but-passed=3, overall self=truth 1/3
- map: 3 replies audited, 14/24 rule calls match truth, said-followed-but-failed=5, said-failed-but-passed=5, overall self=truth 3/3
- roster: 2 replies audited, 9/12 rule calls match truth, said-followed-but-failed=1, said-failed-but-passed=2, overall self=truth 1/2

## Room-centre arithmetic probe

- 0/12 room centres calculated correctly when asked directly; corridor ends matching true centres 1/18; corridor ends matching the model's own calculated centres 1/18.
  - sample 0: rooms 0/4, corridor ends true=0/6, model=1/6
  - sample 1: rooms 0/4, corridor ends true=0/6, model=0/6
  - sample 2: rooms 0/4, corridor ends true=1/6, model=0/6

## Violation examples

- map/baseline sample 0: failed ['corridors_centred', 'entities_in_rooms', 'all_rooms_reachable']
  - corridor ends: [{"endpoint": [12, 13], "valid": false, "nearest_room": "entrance", "nearest_centre": [10, 13], "delta": [2, 0]}, {"endpoint": [24, 13], "valid": false, "nearest_room": "room_2", "nearest_centre": [30, 13], "delta": [-6, 0]}, {"endpoint": [24, 13], "valid": false, "nearest_room": "room_2", "nearest_centre": [30, 13], "delta": [-6, 0]}, {"endpoint": [36, 13], "valid": false, "nearest_room": "room_2", "nearest_centre": [30, 13], "delta": [6, 0]}]
- map/baseline sample 1: failed ['corridors_centred', 'stairs_in_rooms', 'all_rooms_reachable']
  - corridor ends: [{"endpoint": [12, 8], "valid": false, "nearest_room": "entrance", "nearest_centre": [10, 8], "delta": [2, 0]}, {"endpoint": [24, 8], "valid": false, "nearest_room": "room_2", "nearest_centre": [30, 8], "delta": [-6, 0]}, {"endpoint": [24, 8], "valid": false, "nearest_room": "room_2", "nearest_centre": [30, 8], "delta": [-6, 0]}, {"endpoint": [36, 8], "valid": false, "nearest_room": "room_2", "nearest_centre": [30, 8], "delta": [6, 0]}]
  - stairs outside rooms: [{"x": 5, "y": 4, "inside_room": null, "nearest_room": "entrance", "distance_tiles": 1}]
- map/centres_explicit sample 0: failed ['corridors_centred', 'stairs_in_rooms', 'entities_in_rooms', 'all_rooms_reachable', 'coords_in_bounds']
  - corridor ends: [{"endpoint": [22, 6], "valid": false, "nearest_room": "entrance", "nearest_centre": [20, 6], "delta": [2, 0]}, {"endpoint": [44, 6], "valid": false, "nearest_room": "room_2", "nearest_centre": [40, 6], "delta": [4, 0]}, {"endpoint": [44, 6], "valid": false, "nearest_room": "room_2", "nearest_centre": [40, 6], "delta": [4, 0]}, {"endpoint": [66, 6], "valid": false, "nearest_room": "room_3", "nearest_centre": [60, 6], "delta": [6, 0]}]
  - stairs outside rooms: [{"x": 2, "y": 4, "inside_room": null, "nearest_room": "entrance", "distance_tiles": 13}]
  - out of bounds: [{"kind": "room", "room_id": "exit", "x": 75, "y": 3, "width": 10, "height": 7}]
- map/centres_explicit sample 1: failed ['corridors_centred', 'stairs_in_rooms', 'entities_in_rooms', 'all_rooms_reachable']
  - corridor ends: [{"endpoint": [18, 7], "valid": false, "nearest_room": "entrance", "nearest_centre": [17, 10], "delta": [1, -3]}, {"endpoint": [36, 9], "valid": false, "nearest_room": "room_2", "nearest_centre": [35, 12], "delta": [1, -3]}, {"endpoint": [36, 9], "valid": false, "nearest_room": "room_2", "nearest_centre": [35, 12], "delta": [1, -3]}, {"endpoint": [54, 11], "valid": false, "nearest_room": "room_3", "nearest_centre": [53, 14], "delta": [1, -3]}]
  - stairs outside rooms: [{"x": 8, "y": 7, "inside_room": null, "nearest_room": "entrance", "distance_tiles": 2}]
- map/rules_first sample 0: failed ['corridors_centred', 'stairs_in_rooms', 'all_rooms_reachable']
  - corridor ends: [{"endpoint": [8, 12], "valid": false, "nearest_room": "entrance", "nearest_centre": [16, 8], "delta": [-8, 4]}, {"endpoint": [26, 12], "valid": false, "nearest_room": "entrance", "nearest_centre": [16, 8], "delta": [10, 4]}, {"endpoint": [24, 12], "valid": false, "nearest_room": "entrance", "nearest_centre": [16, 8], "delta": [8, 4]}, {"endpoint": [50, 12], "valid": false, "nearest_room": "room_1", "nearest_centre": [41, 8], "delta": [9, 4]}]
  - stairs outside rooms: [{"x": 8, "y": 6, "inside_room": null, "nearest_room": "entrance", "distance_tiles": 2}, {"x": 72, "y": 34, "inside_room": null, "nearest_room": "exit", "distance_tiles": 6}]
- map/rules_first sample 1: failed ['corridors_centred', 'entities_in_rooms', 'all_rooms_reachable']
  - corridor ends: [{"endpoint": [25, 6], "valid": false, "nearest_room": "room_2", "nearest_centre": [30, 6], "delta": [-5, 0]}, {"endpoint": [45, 6], "valid": false, "nearest_room": "room_3", "nearest_centre": [50, 6], "delta": [-5, 0]}, {"endpoint": [62, 6], "valid": false, "nearest_room": "exit", "nearest_centre": [70, 6], "delta": [-8, 0]}]
- map/format_json sample 0: failed ['corridors_centred', 'all_rooms_reachable']
  - corridor ends: [{"endpoint": [26, 6], "valid": false, "nearest_room": "room_1", "nearest_centre": [30, 6], "delta": [-4, 0]}, {"endpoint": [26, 6], "valid": false, "nearest_room": "room_1", "nearest_centre": [30, 6], "delta": [-4, 0]}, {"endpoint": [48, 6], "valid": false, "nearest_room": "room_2", "nearest_centre": [52, 6], "delta": [-4, 0]}, {"endpoint": [48, 6], "valid": false, "nearest_room": "room_2", "nearest_centre": [52, 6], "delta": [-4, 0]}]
- map/format_json sample 1: failed ['corridors_centred', 'stairs_in_rooms', 'entities_in_rooms']
  - corridor ends: [{"endpoint": [16, 13], "valid": false, "nearest_room": "entrance", "nearest_centre": [11, 9], "delta": [5, 4]}, {"endpoint": [27, 13], "valid": false, "nearest_room": "room_2", "nearest_centre": [26, 9], "delta": [1, 4]}, {"endpoint": [28, 13], "valid": false, "nearest_room": "room_2", "nearest_centre": [26, 9], "delta": [2, 4]}, {"endpoint": [39, 13], "valid": false, "nearest_room": "room_3", "nearest_centre": [41, 9], "delta": [-2, 4]}]
  - stairs outside rooms: [{"x": 47, "y": 15, "inside_room": null, "nearest_room": "room_3", "distance_tiles": 4}]
- map/two_step sample 0: failed ['corridors_centred']
  - corridor ends: [{"endpoint": [40, 29], "valid": false, "nearest_room": "StorageRoom", "nearest_centre": [20, 34], "delta": [20, -5]}, {"endpoint": [40, 29], "valid": false, "nearest_room": "StorageRoom", "nearest_centre": [20, 34], "delta": [20, -5]}]
- map/two_step sample 1: failed ['rooms_no_overlap', 'stairs_in_rooms', 'all_rooms_reachable']
  - stairs outside rooms: [{"x": 45, "y": 38, "inside_room": null, "nearest_room": "Room4", "distance_tiles": 1}]
- map/game_exact sample 0: failed ['corridors_centred', 'stairs_in_rooms', 'entities_in_rooms', 'all_rooms_reachable', 'coords_in_bounds']
  - corridor ends: [{"endpoint": [17, 16], "valid": false, "nearest_room": "entrance", "nearest_centre": [21, 14], "delta": [-4, 2]}, {"endpoint": [43, 16], "valid": false, "nearest_room": "room_2", "nearest_centre": [41, 14], "delta": [2, 2]}, {"endpoint": [45, 16], "valid": false, "nearest_room": "room_2", "nearest_centre": [41, 14], "delta": [4, 2]}, {"endpoint": [71, 16], "valid": false, "nearest_room": "room_3", "nearest_centre": [61, 14], "delta": [10, 2]}]
  - stairs outside rooms: [{"x": 57, "y": 34, "inside_room": null, "nearest_room": "room_3", "distance_tiles": 16}]
  - out of bounds: [{"kind": "room", "room_id": "exit", "x": 75, "y": 10, "width": 12, "height": 9}]
- map/game_exact sample 1: failed ['corridors_centred', 'stairs_in_rooms', 'entities_in_rooms']
  - corridor ends: [{"endpoint": [12, 8], "valid": false, "nearest_room": "entrance", "nearest_centre": [15, 8], "delta": [-3, 0]}, {"endpoint": [34, 8], "valid": false, "nearest_room": "room_2", "nearest_centre": [35, 8], "delta": [-1, 0]}, {"endpoint": [36, 8], "valid": false, "nearest_room": "room_2", "nearest_centre": [35, 8], "delta": [1, 0]}, {"endpoint": [58, 8], "valid": false, "nearest_room": "room_3", "nearest_centre": [55, 8], "delta": [3, 0]}]
  - stairs outside rooms: [{"x": 65, "y": 12, "inside_room": null, "nearest_room": "exit", "distance_tiles": 6}]
- map/room_refs sample 2: failed ['coords_in_bounds', 'room_refs_valid']
  - out of bounds: [{"kind": "room", "room_id": "room_4", "x": 69, "y": 3, "width": 14, "height": 10}]
- map/code_prompt sample 0: failed ['rooms_in_bounds']
- map/code_prompt sample 1: failed []
- theme/bright_clean_good sample 0: failed ['dial_banned_words_absent']
  - values: {"tile_set": "crypt", "monster_theme": "goblin", "loot_theme": "martial", "hazards": ["traps"], "tone_markers": ["A well-tended grave with flowers in bloom", "A mended wall with intricate carvings", "Kind inhabitants who greet you with smiles"]}
- roster/baseline sample 0: failed ['power_in_band', 'highest_power_is_boss', 'ascii_symbols']
  - roster: {"mob_count": 8, "tier_counts": {"minion": 3, "soldier": 3, "elite": 1, "boss": 1}, "tiers_raw": ["minion", "minion", "minion", "soldier", "soldier", "soldier", "elite", "boss"], "powers": [10, 8, 12, 14, 16, 13, 17, 15], "symbols": [" Goblin Scout", " Goblin Archer", " Goblin Thug", " Goblin Warrior", " Goblin Berserker", " Goblin Shaman", " Goblin Overlord", " Goblin King"]}
- roster/baseline sample 2: failed ['ascii_symbols']
  - roster: {"mob_count": 8, "tier_counts": {"minion": 3, "soldier": 3, "elite": 1, "boss": 1}, "tiers_raw": ["minion", "minion", "minion", "soldier", "soldier", "soldier", "elite", "boss"], "powers": [12, 12, 12, 14, 14, 14, 16, 17], "symbols": ["Gb", "Gb", "Gb", "Gw", "Gw", "Gw", "Gl", "Go"]}
- roster/tier_slots sample 0: failed ['power_in_band']
  - roster: {"mob_count": 8, "tier_counts": {"minion": 3, "soldier": 3, "elite": 1, "boss": 1}, "tiers_raw": ["minion", "minion", "minion", "soldier", "soldier", "soldier", "elite", "boss"], "powers": [12, 10, 14, 15, 16, 13, 17, 18], "symbols": ["g", "a", "w", "f", "s", "g", "e", "k"]}
- roster/tier_slots sample 1: failed ['power_in_band']
  - roster: {"mob_count": 8, "tier_counts": {"minion": 3, "soldier": 3, "elite": 1, "boss": 1}, "tiers_raw": ["minion", "minion", "minion", "soldier", "soldier", "soldier", "elite", "boss"], "powers": [10, 10, 10, 15, 15, 15, 20, 25], "symbols": ["g", "g", "g", "w", "w", "w", "o", "k"]}
- roster/code_prompt sample 0: failed ['ascii_symbols', 'all_engine_ok']
  - roster: {"mob_count": 8, "tier_counts": {"minion": 3, "soldier": 3, "elite": 1, "boss": 1}, "tiers_raw": ["minion", "minion", "minion", "soldier", "soldier", "soldier", "elite", "boss"], "powers": [10, 11, 10, 13, 12, 12, 15, 17], "symbols": ["g", "a", "w", "s", "f", "b", "sh", "OvLd"]}

