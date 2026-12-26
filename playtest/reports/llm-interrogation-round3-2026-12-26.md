# Local DM LLM interrogation

- Date: 2026-12-26T04:32:36-0800
- Model: `qwen2.5-coder:7b-instruct` ()
- Params: {"temperature": 0.7, "top_p": 0.9, "num_predict": 1024, "num_ctx": 4096}
- Playtest evidence: playtest/reports/dm-run-2026-12-26-long.json

## Rule pass rates

### map

| Variant | Samples | parse_ok | room_refs_ok | rooms_4_to_8 | rooms_no_overlap | rooms_in_bounds | engine_first_valid | engine_valid | stairs_up_down | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| current | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 |

### roster

| Variant | Samples | parse_ok | exactly_8_monsters | tier_mix_exact | power_in_band | defense_in_band | highest_power_is_boss | ascii_symbols | unique_names | engine_count_ok | engine_tiers_ok | engine_powers_ok | engine_accepted | engine_coercion_clean | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| current | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 3/4 | 3/4 |

### floor_plan

| Variant | Samples | parse_ok | strategy_valid | tone_fit | goal_fit | knobs_known | knobs_in_range | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|
| current | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 |

### run_theme

| Variant | Samples | parse_ok | has_theme | theme_one_line | theme_len_ok | mood_valid | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|
| current | 4 | 4/4 | 4/4 | 4/4 | 3/4 | 4/4 | 3/4 |

### content_monsters

| Variant | Samples | parse_ok | mobs_is_list | count_exact | names_present | symbol_single_ascii | tier_word_valid | stats_int | engine_tier_ok | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| current | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 |

### content_items

| Variant | Samples | parse_ok | items_is_list | count_exact | names_present | types_valid | symbol_single_ascii | fields_complete | numeric_fields_ok | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| current | 4 | 1/4 | 1/4 | 1/4 | 1/4 | 1/4 | 1/4 | 1/4 | 1/4 | 1/4 |

## Prompt variants

- map:current: chars=2409 sha=effe56697d337298 changed=False
- roster:current: chars=1358 sha=1d9c7aaca99ff81d changed=False
- floor_plan:current: chars=3377 sha=36e16fc83088adf1 changed=False
- run_theme:current: chars=463 sha=d5ebc951d1b48ecb changed=False
- content_monsters:current: chars=622 sha=0ce05a96f4257bbf changed=False
- content_items:current: chars=1864 sha=2308da934b24211b changed=False

## Violation examples

- roster/current sample 3: failed ['engine_coercion_clean']
  - roster: {"symbols": ["g", "g", "g", "s", "s", "s", "e", "B"], "powers": [10, 12, 9, 12, 14, 13, 14, 17], "tiers_raw": ["minion", "minion", "minion", "soldier", "soldier", "soldier", "elite", "boss"], "engine": {"parsed": true, "mobs": 8, "tiers": {"minion": 3, "soldier": 3, "elite": 1, "boss": 1}, "powers_ok": true, "tiers_ok": true, "count_ok": true, "coercion": {"power_clamped": 0, "defense_clamped": 0, "tiers_changed": 4}}}
- run_theme/current sample 0: failed ['theme_len_ok']
  - theme/mood: {"theme": "In the depths of an abandoned temple, you stumble upon a forgotten treasure that grants you a glimpse into the past. But with great power comes great responsibility.", "mood": "hopeful"}
- content_items/current sample 0: failed ['parse_ok', 'items_is_list', 'count_exact', 'names_present', 'types_valid', 'symbol_single_ascii', 'fields_complete', 'numeric_fields_ok']
  - item gaps: {"missing_fields": null, "unparseable_fields": null, "coerced_damage": null, "types": null}
- content_items/current sample 1: failed ['parse_ok', 'items_is_list', 'count_exact', 'names_present', 'types_valid', 'symbol_single_ascii', 'fields_complete', 'numeric_fields_ok']
  - item gaps: {"missing_fields": null, "unparseable_fields": null, "coerced_damage": null, "types": null}
