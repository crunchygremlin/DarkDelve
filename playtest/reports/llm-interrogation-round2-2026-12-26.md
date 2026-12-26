# Local DM LLM interrogation - round 2

- Date: 2026-12-26T04:19:20-0800
- Model: `qwen2.5-coder:7b-instruct` ()
- Params: {"temperature": 0.7, "top_p": 0.9, "num_predict": 1024, "num_ctx": 4096}
- Playtest evidence: playtest/reports/dm-run-2026-12-26.json

## Rule pass rates

### map

| Variant | Samples | parse_ok | room_refs_ok | rooms_4_to_8 | rooms_no_overlap | rooms_in_bounds | engine_first_valid | engine_valid | stairs_up_down | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| current | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 3/4 | 4/4 | 4/4 | 4/4 | 3/4 |
| bounds_check | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 |
| four_rooms | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 |

### roster

| Variant | Samples | parse_ok | exactly_8_monsters | tier_mix_exact | power_in_band | defense_in_band | highest_power_is_boss | ascii_symbols | unique_names | engine_count_ok | engine_tiers_ok | engine_powers_ok | engine_accepted | engine_coercion_clean | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| current | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 3/4 | 4/4 | 4/4 | 4/4 | 4/4 | 3/4 | 2/4 |
| strict_symbol_ranges | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 2/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 2/4 |

### floor_plan

| Variant | Samples | parse_ok | strategy_valid | tone_fit | goal_fit | knobs_known | knobs_in_range | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|
| current | 3 | 3/3 | 3/3 | 3/3 | 2/3 | 3/3 | 2/3 | 1/3 |

### clues

| Variant | Samples | parse_ok | clues_is_list | has_clues | count_within_max | kinds_valid | text_nonempty | text_len_ok | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| current | 3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |

### corpse_lines

| Variant | Samples | parse_ok | lines_is_list | count_exact | all_nonempty | no_newlines | len_le_180 | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|
| current | 3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |

### run_theme

| Variant | Samples | parse_ok | has_theme | theme_one_line | theme_len_ok | mood_valid | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|
| current | 3 | 3/3 | 3/3 | 3/3 | 3/3 | 2/3 | 2/3 |

### content_monsters

| Variant | Samples | parse_ok | mobs_is_list | count_exact | names_present | symbol_single_ascii | tier_word_valid | stats_int | engine_tier_ok | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| current | 3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 0/3 | 3/3 | 0/3 | 0/3 |
| word_tier | 3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |

### content_items

| Variant | Samples | parse_ok | items_is_list | count_exact | names_present | types_valid | symbol_single_ascii | fields_complete | numeric_fields_ok | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| current | 3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 |
| numeric_fields | 3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 2/3 | 2/3 |

## Prompt variants

- map:current: chars=2060 sha=ec8b7dfbd38e1409 changed=False
- map:bounds_check: chars=2409 sha=effe56697d337298 changed=True
- map:four_rooms: chars=2100 sha=f8fae783970dc162 changed=True
- roster:current: chars=1105 sha=5e31ecb50a06b3f7 changed=False
- roster:strict_symbol_ranges: chars=1249 sha=fc8129704b4065c3 changed=True
- floor_plan:current: chars=3174 sha=24c26acc0e925ad2 changed=False
- clues:current: chars=595 sha=883c64757930b524 changed=False
- corpse_lines:current: chars=339 sha=9980c0c6d0d2b8e9 changed=False
- run_theme:current: chars=366 sha=5a43abbbd185f277 changed=False
- content_monsters:current: chars=541 sha=ee12c606da15a66e changed=False
- content_monsters:word_tier: chars=617 sha=b77287e6e197e18e changed=True
- content_items:current: chars=1493 sha=33966dd881adedc3 changed=False
- content_items:numeric_fields: chars=1643 sha=3c60b354c1d0bf58 changed=True

## Violation examples

- map/current sample 3: failed ['rooms_in_bounds']
  - violations: ["coords_out_of_bounds"]
  - out of bounds: [{"kind": "room", "room_id": "exit", "x": 75, "y": 3, "width": 15, "height": 9}, {"kind": "corridor", "endpoint": [82, 7]}]
- roster/current sample 1: failed ['engine_coercion_clean']
  - roster: {"symbols": ["g", "g", "g", "g", "g", "g", "g", "g"], "powers": [10, 12, 9, 12, 13, 12, 15, 17], "tiers_raw": ["minion", "minion", "minion", "soldier", "soldier", "soldier", "elite", "boss"], "engine": {"parsed": true, "mobs": 8, "tiers": {"minion": 3, "soldier": 3, "elite": 1, "boss": 1}, "powers_ok": true, "tiers_ok": true, "count_ok": true, "coercion": {"power_clamped": 0, "defense_clamped": 0, "tiers_changed": 2}}}
- roster/current sample 2: failed ['unique_names']
  - roster: {"symbols": ["g", "g", "g", "g", "g", "g", "g", "G"], "powers": [10, 9, 11, 12, 12, 12, 14, 17], "tiers_raw": ["minion", "minion", "minion", "soldier", "soldier", "soldier", "elite", "boss"], "engine": {"parsed": true, "mobs": 8, "tiers": {"minion": 3, "soldier": 3, "elite": 1, "boss": 1}, "powers_ok": true, "tiers_ok": true, "count_ok": true, "coercion": {"power_clamped": 0, "defense_clamped": 0, "tiers_changed": 0}}}
- roster/strict_symbol_ranges sample 1: failed ['unique_names']
  - roster: {"symbols": ["g", "g", "g", "s", "s", "s", "e", "B"], "powers": [10, 11, 9, 13, 12, 12, 14, 17], "tiers_raw": ["minion", "minion", "minion", "soldier", "soldier", "soldier", "elite", "boss"], "engine": {"parsed": true, "mobs": 8, "tiers": {"minion": 3, "soldier": 3, "elite": 1, "boss": 1}, "powers_ok": true, "tiers_ok": true, "count_ok": true, "coercion": {"power_clamped": 0, "defense_clamped": 0, "tiers_changed": 0}}}
- roster/strict_symbol_ranges sample 2: failed ['unique_names']
  - roster: {"symbols": ["g", "g", "g", "s", "s", "s", "e", "B"], "powers": [9, 10, 11, 12, 13, 13, 14, 17], "tiers_raw": ["minion", "minion", "minion", "soldier", "soldier", "soldier", "elite", "boss"], "engine": {"parsed": true, "mobs": 8, "tiers": {"minion": 3, "soldier": 3, "elite": 1, "boss": 1}, "powers_ok": true, "tiers_ok": true, "count_ok": true, "coercion": {"power_clamped": 0, "defense_clamped": 0, "tiers_changed": 0}}}
- floor_plan/current sample 1: failed ['knobs_in_range']
  - check: {"checked": true, "raw_is_dict": true, "strategy": "treasure_bait", "strategy_valid": true, "tone_chars": 7, "tone_trimmed": false, "goal_chars": 119, "goal_trimmed": false, "knobs_proposed": 3, "knobs_accepted": 3, "knobs_clamped": 1, "knobs_dropped": 0, "knob_issues": ["guarded_resource_room_items:8->6"]}
- floor_plan/current sample 2: failed ['goal_fit']
  - check: {"checked": true, "raw_is_dict": true, "strategy": "den_heavy", "strategy_valid": true, "tone_chars": 7, "tone_trimmed": false, "goal_chars": 160, "goal_trimmed": true, "knobs_proposed": 3, "knobs_accepted": 3, "knobs_clamped": 0, "knobs_dropped": 0, "knob_issues": []}
- run_theme/current sample 0: failed ['mood_valid']
  - theme/mood: {"theme": "A forgotten temple filled with hidden treasures and dangerous secrets.", "mood": "suspenseful"}
- content_monsters/current sample 0: failed ['tier_word_valid', 'engine_tier_ok']
  - tiers: {"raw_tiers": [3, 3], "intended_tiers": ["elite", "elite"], "current_engine_tiers": ["minion", "minion"]}
- content_monsters/current sample 1: failed ['tier_word_valid', 'engine_tier_ok']
  - tiers: {"raw_tiers": [3, 3], "intended_tiers": ["elite", "elite"], "current_engine_tiers": ["minion", "minion"]}
- content_items/current sample 0: failed ['symbol_single_ascii', 'fields_complete', 'numeric_fields_ok']
  - item gaps: {"missing_fields": {"symbol": 3}, "unparseable_fields": {"damage": 3, "defense": 2}, "coerced_damage": [0, 0, 0], "types": ["weapon", "weapon", "armor"]}
- content_items/current sample 1: failed ['symbol_single_ascii', 'fields_complete', 'numeric_fields_ok']
  - item gaps: {"missing_fields": {"symbol": 3}, "unparseable_fields": {"damage": 3, "defense": 1, "to_hit": 1, "weight": 1}, "coerced_damage": [0, 0, 0], "types": ["weapon", "armor", "potion"]}
- content_items/numeric_fields sample 2: failed ['numeric_fields_ok']
  - item gaps: {"missing_fields": {}, "unparseable_fields": {"damage": 1, "weight": 1}, "coerced_damage": [0, 0, 0], "types": ["weapon", "armor", "potion"]}
