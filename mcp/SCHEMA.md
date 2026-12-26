# DarkDelve graph schema

Schema for the DarkDelve content catalog, rule/knob/monster-concept nodes and
grounded playtest data in `.mosan/mosan.db` (project `darkdelve`). Every content
node carries a stable key tag `ckey:<key>`, so a rerun of `ingest-content.js`
updates it in place and keeps its id. One idea per node; link with edges.

## Node kinds

| kind | key (`ckey:<key>`) | extra tags | meta fields | edges |
|---|---|---|---|---|
| `rule` | `rule:<slug>` | `content:rule`, `rule_scope:<map\|floor-plan\|knob\|theme\|roster\|prompt\|game>`, `source:<file>` | `title`, `scope`, `rule`, `source`, `description` | `is_a concept:content:rule`, `about concept:system:<slug>` |
| `knob` | `knob:<name>` (strategy, dial) or `knob:<section>.<key>` (config) | `knob`, `knob_kind:<strategy\|dm_control\|theme_dial\|config>`, `config_section:<section>` | `title`, `name`, `knob_kind`, `section`, `config_key`, `value_kind`, `minimum`, `maximum`, `default`, `current`, `description`, `exposed_to_llm`, `reader`, `source` | `is_a concept:content:knob`, `about concept:system:<slug>` |
| `monster-concept` | `monster-concept:<tier\|ai_type\|role\|behavior>:<value>` | `monster-concept`, `concept_type:<type>`, `concept_value:<slug>` | `concept_type`, `value`, `description`, `actions[]`, `conditions[]`, `source` | `is_a concept:content:monster-concept`, `about concept:content:monster`, `about concept:system:<ai-agents\|combat>` |
| `monster` | `monster:<slug>` | `content:monster`, `monster_kind:<base\|template\|instance>`, `tier:<tier>`, `ai:<ai_type>` | stats, `ai_type`, `role`, `source`, `rosters[]` | `is_a concept:content:monster`, `has_tier`, `has_ai_type`, `has_role`, `in_depth` |
| `playtest-run` | `playtest:<batch>:<seed>` | `content:playtest`, `result:<outcome>`, `batch:<batch>` | outcome, depth, turns, kills, `death_cause`, `killed_by`, `llm`, `design_checks` | `killed_by`, `in_depth`, `part_of step:playtest`, `verifies rule:*` |
| `observation` / `note` | (no ckey) | `playtest:note` | `edges` | `about rule:*`, `about knob:*`, `about monster-concept:*` |

`level`, `level-theme`, `area`, `item` and the existing `rule` nodes keep their
old keys (`level:<depth>`, `level-theme:<branch>:<depth>`, `area:<slug>`,
`item:<slug>`, `rule:<slug>`, `floor-plan:<name>`).

## Edge verbs

| verb | from -> to | meaning |
|---|---|---|
| `is_a` | content node -> `concept:content:<family>` | node family (`rule`, `knob`, `monster-concept`, ...) |
| `about` | content node -> `concept:system:<slug>` | which game system the node belongs to |
| `has_tier` | monster -> `monster-concept:tier:<tier>` | tier of a monster (minion/soldier/elite/boss) |
| `has_ai_type` | monster -> `monster-concept:ai_type:<ai>` | AI type of a monster |
| `has_role` | monster -> `monster-concept:role:<role>` | role of a floor-1 template monster |
| `verifies` | playtest-run -> `rule:<slug>` | this run produced grounded checks for that rule |
| `killed_by` | playtest-run -> monster | killer parsed from `death_cause` |
| `in_depth` | monster/playtest-run -> `level:<depth>` | depth of a monster or end depth of a run |
| `variant_of` | level-theme -> `level:<depth>` | cached LLM theme for that depth |

## Monsters: base vs instance

- `monster_kind:base`: floor-1 templates from `config/floor1_monsters.yaml`
  (9): dungeon_guard, guard_sergeant, giant_spider, spider_queen, cave_rat,
  rat_king, troll_scavenger, fungal_creeper, cave_bat.
- `monster_kind:template`: legacy `src/domain/entities/mob.py` mob types
  (goblin, orc, dragon) and the final-challenge Warden.
- `monster_kind:instance`: cached LLM roster monsters from `cache/content.db`
  (one node per name+tier+stats signature, tagged `source:cache`).

A new monster should first be a base/template node; roster-generated monsters
are instances linked to a tier concept, not new base rules.

## Rules and knobs

- Validation rules live in `rule:*` nodes with `scope` = `map`, `floor-plan`,
  `knob`, `theme`, `prompt` or `roster`. Source of truth is the cited code file
  (`map_builder.py`, `floor_plan.py`, `strategy_knobs.py`, `theme_dials.py`,
  `llm_map_generator.py`, `content_generator.py`, `depth_scaling.py`).
- Game rules (`scope:game`) cover combat, energy/turn, hunger, XP, FOV,
  inventory, classes, skills, status effects, death and dungeon depth branches.
- A `knob` node holds one config or LLM knob: current value, range (for
  strategy knobs and dials), which module reads it, and whether the DM LLM sees
  it (`exposed_to_llm`). Strategy knobs and tone dials are `exposed_to_llm:true`.

## Grounded playtest data

`playtest/dm_run.py` records passive design checks for each floor the game
builds with the DM LLM. Checks never change game behavior; they are written to
the run JSON under `design_checks` and stored on the `playtest-run` node meta:

```json
{
  "summary": {
    "floors_checked": 2,
    "floor_plan": {"checked": 2, "missing": 0, "strategy_valid": 2,
                   "strategy_fallback": 0, "tone_trimmed": 0, "goal_trimmed": 0,
                   "knobs_proposed": 3, "knobs_accepted": 3, "knobs_clamped": 1,
                   "knobs_dropped": 0},
    "theme": {"checked": 2, "monster_theme_valid": 2, "monster_theme_fallback": 0,
              "tile_set_invalid": 0, "invalid_hazards": 0, "loot_theme_invalid": 0},
    "map": {"checked": 1, "first_valid": 0, "repaired": 1, "rejected": 0,
            "outcomes": {"repaired": 1}, "error_kinds": {"unreachable_rooms": 1},
            "prompt_violations": {"rooms_out_of_range": 1}},
    "roster": {"checked": 2, "llm": 2, "fallback": 0, "power_clamped": 0,
               "defense_clamped": 0, "tiers_changed": 0}
  },
  "floors": [
    {"depth": 2, "kind": "floor_plan", "...": "..."},
    {"depth": 2, "kind": "theme", "...": "..."},
    {"depth": 2, "kind": "map", "outcome": "repaired", "errors": ["..."],
     "error_kinds": ["unreachable_rooms"], "prompt_checks": {"violations": ["..."]}},
    {"depth": 2, "kind": "roster", "source": "llm", "power_clamped": 0}
  ]
}
```

- `floor_plan.missing` counts floors where `enable_floor_plan` was on but no
  plan was ready when the floor built (async reply arrived too late). A missing
  floor is recorded as `{"kind": "floor_plan", "checked": false, "missing": true}`
  and is not counted in `checked`.
- `theme` checks read `ContentGenerator.last_theme_check`: the raw LLM reply
  values and validity before the engine clamp (pipe-joined option lists and
  unknown values are rejected; see `rule:theme_value_clamp`).
- The playtest-run node links `verifies` to the rule nodes its summary covers:
  floor plan -> `rule:validate_floor_plan`, `rule:knob_overrides_clamp`;
  theme -> `rule:theme_prompt_constraints`, `rule:monster_theme_resolution`,
  `rule:theme_value_clamp`;
  map -> `rule:map_prompt_constraints`, the five `rule:validate_map_*` nodes,
  `rule:repair_map`, `rule:map_repair_acceptance`;
  roster -> `rule:roster_band_clamp`.
- Notebook findings are saved with `darkdelve_observe` and `about` references
  to `rule:*`, `knob:*` or `monster-concept:*` keys, so each rule keeps its
  grounded evidence and violation counts.

## Commands

```bash
node mcp/export-content.py  # not runnable directly; ingest calls it with venv python
node mcp/ingest-content.js  # upsert content, knobs, concepts, rules
venv/bin/python playtest/dm_run.py --seed 20260605 --turns 200 --llm --map-gen \
    --out playtest/reports/dm-run-2026-12-25.json
node mcp/ingest-playtest.js --file playtest/reports/dm-run-2026-12-25.json \
    --batch 2026-12-25-design-schema --source dm_run
```
