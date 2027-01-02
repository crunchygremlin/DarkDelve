# DarkDelve Mosan MCP

DarkDelve has its own sub-Mosan: a copy of main Mosan with its own database
inside this repo. It holds DarkDelve dev-process data (state, notes, proposals,
lessons, plans, docs, process graph) and the game content catalog (items,
monsters, dungeon levels, level themes, special areas, playtest runs). The game
must not load it.

## Status

Step 3: content catalog and playtest notebook. Database project `darkdelve`
holds the dev-process graph converted from architecture docs, plans, docs, Roo
rules, Roo modes and the process step chain, plus 469 content nodes: 113 items
(14 base items + 99 cached), 273 monsters (9 floor-1 templates, 3 legacy mob
types, the final-challenge boss and 260 cached), 26 dungeon levels, 27 cached
level themes, 15 special areas and 15 generation rule nodes, plus playtest-run
nodes and observation notes. Every graph node holds one idea, one command, one
concept or one query, and every node has edges. Graphed docs under
`architecture/`, `plans/` and `docs/` are archived under
`archive/graphed-2026-12-20/` with the same relative paths; graph paths stay
logical. Roo rules, `.roomodes`, README and CHANGELOG stay in place. Source
code, tests, playtest, logs, saves, cache and venv are not ingested. The
database `.mosan/mosan.db` is committed as a development file; WAL/SHM and
`.bak` backups are ignored.

## Layout

- `mosan/` — copy of main Mosan 0.24.0 from `~/Code/mosan/mcp`. Only `store.js`
  differs: `dataRoot()` defaults to `<DarkDelve repo>/.mosan`. Do not edit code
  there; see `mosan/README.local.md`.
- `server.js` — DarkDelve MCP server: copy of the Mosan 0.24.0 server plus the 10
  DarkDelve tools; uses `mosan/store.js`. The MCP entry `darkdelve` runs this.
- `darkdelve-nodes.js` — read-only query layer (kinds, tags, concepts, systems,
  file and step lookup, concept inference).
- `taxonomy.js` — DarkDelve system concepts (`concept:system:<slug>`), plan id
  and Roo mode helpers.
- `ingest.js` — node-rule docs-to-nodes ingest: one idea, command or query per
  node, each linked by edges. Idempotent: rerun skips files already in the DB;
  `--reset` rebuilds the ingest graph nodes.
- `export-content.py` — reads live game data through the venv (config YAMLs,
  item generator, depth scaling, floor plans, final challenge, guardian ledger,
  areas) and prints one JSON document.
- `content-nodes.js` — shared content and playtest node builders
  (`itemSpec`, `monsterSpec`, `levelSpec`, `areaSpec`, `ruleSpec`,
  `playtestSpec`) and `upsertContent` (update in place by `ckey:<key>` tag).
- `ingest-content.js` — builds the content catalog from the exporter plus
  `cache/content.db`; idempotent, `--reset` deletes only content nodes.
- `ingest-playtest.js` — ingests a `balance_probe.py --json-out` file as
  `playtest-run` nodes, one per seed, keyed `playtest:<batch>:<seed>`.
- `test-client.js` — black-box stdio test using a temp `MOSAN_ROOT`.
- `../.mosan/mosan.db` — SQLite store (`projects`, `states`, `nodes`, `edges`,
  `tags`), project `darkdelve`, root `/home/danny/Code/DarkDelve`.
- `../.roo/mcp.json` and `~/.agents/mcp.json` — entry `darkdelve` ->
  `mcp/server.js`.
- `../.roo/rules/mosan.md` — Mosan process rules loaded by Roo modes.

## Tools (22)

Generic Mosan 0.24.0 tools (12): `mosan_status`, `mosan_project`, `mosan_state`,
`mosan_note`, `mosan_log`, `mosan_read`, `mosan_closeout`, `mosan_review`,
`mosan_propose`, `mosan_links`, `mosan_node`, `mosan_link`. Pass
`project: "darkdelve"`. New notes and nodes get `system:<slug>` tags and
`about concept:system:<slug>` edges inferred from the text. The generic tools
include plan mode (state `plan` and `milestones` with a `done_when` proof; the
test lead call checks the current milestone), the structured role calls
(proposal `integrator: {decision, reason}`; state `playtest: {goals, achieved,
evidence}` then `director: {decision, reason}`), the integrator pass and test
lead call wording, and session-history sampling (`mosan_read` type=sessions)
(mosan: p_mxzz3j7h_d18605).

DarkDelve tools (10):

- `darkdelve_status` — first call: sentinel, route, state, node/edge counts,
  recent notes, open warnings, live schema. Read-only.
- `darkdelve_query` — read/search the graph: `id`, `kind`, `tag`, `concept`,
  `contains`, `file`, `related_to`, `depth`, `limit`. Returns node text, meta and
  links. Read-only.
- `darkdelve_topic` — all nodes for one system concept (e.g. `combat`, `dm`,
  `story-endgame`, `fuzion-stats`, `playtest`). Read-only.
- `darkdelve_step_check` — the dev-process step graph: `intake`, `design`,
  `sign-off`, `implement`, `tests`, `playtest`, `record`.
- `darkdelve_item` — add or update one item node (`kind=item`), key
  `item:<slug>` (default). Stats: type, rarity, damage/defense/to-hit, weight,
  value, effect, description, depth.
- `darkdelve_monster` — add or update one monster node (`kind=monster`), key
  `monster:<slug>` (default). Stats: tier, hp, power, defense, speed, skills,
  ai_type, depth (links `in_depth`).
- `darkdelve_level` — add or update one dungeon depth (`kind=level`), key
  `level:<depth>` (default). Fields: branch, theme, power/defense bands, tier
  mix, stone depth, tile set, hazards, room types.
- `darkdelve_area` — add or update one special area (`kind=area`), key
  `area:<slug>` (default): layout, branch, encounter, repair station, room
  type. `depths[]` links `appears_at` level nodes.
- `darkdelve_playtest` — record one playtest run (`kind=playtest-run`), key
  `playtest:<batch>:<seed>` (default). Links `in_depth`, `killed_by`,
  `part_of` the playtest step, and the play/difficulty systems.
- `darkdelve_observe` — record one notebook note (`kind=observation`,
  `hypothesis`, `risk`, `decision`, `lesson` or `note`) and link it to content
  with `about[]` (content keys, node ids or names).

Content keys are tags `ckey:<key>`: `item:<slug>`, `monster:<slug>`,
`level:<depth>`, `level-theme:<branch>:<depth>`, `area:<slug>`,
`playtest:<batch>:<seed>`, `rule:<slug>`, `floor-plan:<name>`. Read the catalog
with `darkdelve_query kind=item|monster|level|level-theme|area|rule|playtest-run`
or `tag=ckey:<key>`. `upsertContent` updates an existing key in place and
keeps the same node id; edge targets resolve by node id, `ckey:`, tag or bare
name.

## Ingest

```bash
node mcp/ingest.js            # ingest missing files into the darkdelve DB
node mcp/ingest.js --dry-run  # count only, no writes
node mcp/ingest.js --reset    # delete ingest graph nodes, then rebuild
```

Scope: `architecture/*.md`, `plans/**/*.md`, `docs/*.md`, `README.md`,
`CHANGELOG.md`, `.roo/rules*/**/*.xml|md`, `.roomodes`; also seeds the process
hub and 7 steps. Docs under `architecture/`, `plans/` and `docs/` are read from
the active path if present, else from `archive/graphed-2026-12-20/<rel>`; graph
paths stay logical and file nodes carry `meta.archivePath`. `--reset` deletes
only ingest nodes (`source=ingest.js` / `model=darkdelve-ingest`) and their
edges/tags; notes and proposals stay.

The ingest follows the node tool rules: one idea, one command, one concept or
one query per node, each node linked by edges.
- Markdown is split into verbatim units: headings -> `doc-map` nodes, table
  rows -> `table-row` (header -> `table-intro`), list items and short paragraphs
  -> `note`, `rule`, `procedure`, `gotcha`, `result`, `question`, `decision`,
  `query` or `command`, shell fences -> `command`, other code -> `code`.
  `architecture/gotchas.md` units become `gotcha`. Paragraphs split at sentence
  boundaries up to 800 chars.
- Roo rule XML becomes one node per rule, principle, pitfall, convention, step,
  pattern, example or code block (blocks up to 1,200 chars; longer ones split).
- `.roomodes` becomes 6 `roo-mode` nodes (slug, name, groups) plus atomic role,
  when-to-use and instruction nodes.
- Each unit links `is_a concept:file:<rel>`, `in_file` -> its file node,
  `part_of` -> its heading map (Markdown) or mode node (`.roomodes`),
  `about concept:system:<slug>` where systems are inferred, and plan/step edges.
  Every source file gets one `resource-file-graph` file node with `meta`
  (`path`, `sha256`, `coveragePct`, `nodes`, `status`, `gated`) and `contains`
  edges. Plan nodes/tags use `plan:<id>`; `FZ-001` supersedes
  `stat_system_overhaul_proposal`; only that proposal file node is `gated`.

Rebuild (2026-12-20): 91 files (73 docs, 17 Roo rules [14 XML, 3 md],
`.roomodes`; 71 docs read from `archive/graphed-2026-12-20/`) -> 8,619 unit/mode
nodes + 91 `resource-file-graph` file nodes (71 archived, 20 active) + 8 process
nodes (hub + 7 steps). DB after the rebuild: 8,752 nodes, 60,668 edges, 43,237
tags (includes process notes). Checks: 0 old section kinds, 0 graph nodes
without edges, 0 nodes over 1,200 chars (max 1,189), 0 verbatim span mismatches,
every file node `contains`/`in_file`/`meta.nodes` counts equal and sha256 matches.
Coverage average 96.8% (XML wrapper tags cause lower XML percentages). A rerun
skipped all 91 files and added 0 nodes. Backups: `.mosan/mosan-before-atomic.db.bak`
(old section graph) and `.mosan/mosan-before-archive.db.bak`.

### Content catalog

```bash
node mcp/ingest-content.js            # add or update all content nodes
node mcp/ingest-content.js --dry-run  # count only
node mcp/ingest-content.js --reset    # delete content nodes (tag ckey:*), rebuild
```

Sources: live game data via `export-content.py` (default items and classes,
floor-1 monster templates, legacy mob types, depths 1-26 with branches and
bands, floor plans, final challenge, guardian ledger, item rules, 15 areas)
and the LLM seed cache `cache/content.db` (73 rows: 12 item sets, 34 monster
rosters, 27 level themes). Cached items dedupe by name; cached monsters dedupe
by name+tier+stats and link `in_depth` to the roster depth. First build:
469 nodes (269 canonical, 200 cache-only or enriched) -> DB 9,237 nodes,
62,421 edges, 47,394 tags. A rerun updated all 469 in place and created 0.
After the baseline playtest batch and notebook notes (2026-12-20): DB 9,253
nodes, 62,515 edges, 47,484 tags (477 `ckey:*` nodes = 469 content + 8 runs).
Cached monster names can match several nodes; content-key lookups are exact,
bare-name lookups take the newest match.

### Playtest notebook

```bash
venv/bin/python playtest/balance_probe.py --survival --seeds 8 --turns 400 \
    --workers 4 --json-out playtest/reports/balance-2026-12-20.json
node mcp/ingest-playtest.js --file playtest/reports/balance-2026-12-20.json \
    --batch 2026-12-20-baseline
```

One `playtest-run` node per run (`playtest:<batch_slug>:<seed>`, where the
batch slug is lowercased with `_` for other characters) with `data_ref` to the
JSON file, `in_depth` to the end-depth level node and `killed_by` to the
monster node parsed from `death_cause`. If the killer has no monster node yet
(a newer cached LLM roster), the edge is skipped with a warning; run
`node mcp/ingest-content.js`, then re-run `ingest-playtest.js`
(mosan: p_my522ge2_e82114). For live MCP playtests use
`darkdelve_playtest` and `darkdelve_observe` to write findings next to the
content they are about. A live MCP session only sees new tools after restart.

## Parked

Source/test code ingest, pointer stubs for converted docs, live log/plan tool.

## Install

```json
{
  "mcpServers": {
    "darkdelve": {
      "command": "node",
      "args": ["/home/danny/Code/DarkDelve/mcp/server.js"]
    }
  }
}
```

`MOSAN_ROOT` points the server at another data dir (used by tests).
