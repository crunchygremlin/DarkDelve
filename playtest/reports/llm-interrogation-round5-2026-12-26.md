# Local DM LLM interrogation

- Date: 2026-12-26T04:39:34-0800
- Model: `qwen2.5-coder:7b-instruct` ()
- Params: {"temperature": 0.7, "top_p": 0.9, "num_predict": 1024, "num_ctx": 4096}
- Playtest evidence: playtest/reports/dm-run-2026-12-26-long.json

## Rule pass rates

### roster

| Variant | Samples | parse_ok | exactly_8_monsters | tier_mix_exact | power_in_band | defense_in_band | highest_power_is_boss | ascii_symbols | unique_names | engine_count_ok | engine_tiers_ok | engine_powers_ok | engine_accepted | engine_coercion_clean | all_rules_pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| slot_choices | 4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 |

## Prompt variants

- roster:slot_choices: chars=1757 sha=dfa868d35425cce7 changed=False

## Violation examples

