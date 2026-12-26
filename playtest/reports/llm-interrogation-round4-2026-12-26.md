# Local DM LLM interrogation

- Date: 2026-12-26T04:37:23-0800
- Model: `qwen2.5-coder:7b-instruct` ()
- Params: {"temperature": 0.7, "top_p": 0.9, "num_predict": 1024, "num_ctx": 4096}
- Playtest evidence: playtest/reports/dm-run-2026-12-26-long.json

## Rule pass rates

### roster

| Variant | Samples | parse_ok | exactly_8_monsters | tier_mix_exact | power_in_band | defense_in_band | highest_power_is_boss | ascii_symbols | unique_names | engine_count_ok | engine_tiers_ok | engine_powers_ok | engine_accepted | engine_coercion_clean | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| current | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 3/4 | 3/4 |

### run_theme

| Variant | Samples | parse_ok | has_theme | theme_one_line | theme_len_ok | mood_valid | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|
| current | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 |

### content_items

| Variant | Samples | parse_ok | items_is_list | count_exact | names_present | types_valid | symbol_single_ascii | fields_complete | numeric_fields_ok | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| current | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 |

## Prompt variants

- roster:current: chars=1483 sha=09cf97ece2bbfa05 changed=False
- run_theme:current: chars=506 sha=090822e798cc9c4d changed=False
- content_items:current: chars=1923 sha=a27500591e3f32b4 changed=False

## Violation examples

- roster/current sample 0: failed ['engine_coercion_clean']
  - roster: {"symbols": ["g", "g", "g", "s", "s", "s", "e", "B"], "powers": [10, 12, 11, 13, 13, 12, 15, 17], "tiers_raw": ["minion", "minion", "minion", "soldier", "soldier", "soldier", "elite", "boss"], "engine": {"parsed": true, "mobs": 8, "tiers": {"minion": 3, "soldier": 3, "elite": 1, "boss": 1}, "powers_ok": true, "tiers_ok": true, "count_ok": true, "coercion": {"power_clamped": 0, "defense_clamped": 0, "tiers_changed": 2}}}
