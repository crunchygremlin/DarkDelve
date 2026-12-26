# Mosan process

DarkDelve has its own sub-Mosan. It holds DarkDelve dev-process data (state,
notes, proposals, lessons, plans, docs) and the game content catalog (items,
monsters, dungeon levels, level themes, special areas, generation rules,
playtest runs). The game must not load it (mosan: p_mxvwtrt2_f1b0e1).

- MCP entry: `darkdelve` (`mcp/server.js`). `mcp/mosan/` is the copied upstream store.
- Database: `.mosan/mosan.db`. Project slug: `darkdelve`. The DB is committed as a
  development file; WAL/SHM and `.bak` backups are ignored.
- Tools: `mosan_*` (upstream Mosan 0.25.0) plus `darkdelve_status`,
  `darkdelve_query`, `darkdelve_topic`, `darkdelve_step_check`, `darkdelve_item`,
  `darkdelve_monster`, `darkdelve_level`, `darkdelve_area`,
  `darkdelve_playtest`, `darkdelve_observe`. Pass `project: "darkdelve"` on
  every `mosan_*` call. In a session with both servers, use the `darkdelve__*`
  tools for DarkDelve writes; bare `mosan__*` tools write to the hub DB
  (mosan: p_mxvwzutr_e3717f). After editing `mcp/server.js`, start a new session
  to load new tools (mosan: p_mxvwzute_389436). Plan mode (Mosan 0.25.0): for a
  multi-step idea write `plan` and `milestones` (`done_when` proof, status) in
  `mosan_state`; work the current milestone and mark it done only when its proof
  passes; the test lead call checks that proof (mosan: p_mxzz3j7h_d18605). Role
  calls: a proposal takes the integrator call
  `integrator: {decision: take|queue|reject, reason}` (a final status needs
  it); the final state with a current milestone takes the playtester call
  `playtest: {goals, achieved, evidence}` then the director call
  `director: {decision: continue|blocked, reason}`; the director checks the
  plan against the state: `continue` needs achieved=true and moves the current
  milestone to the next open active, `blocked` keeps it
  (mosan: p_my005jtx_b8b5fb) (mosan: p_my22r7z4_c62ffb).
- Graph: architecture docs, plans, docs, Roo rules, Roo modes and the dev-process
  step chain are stored by `mcp/ingest.js` (node-rule rebuild 2026-12-20)
  (mosan: p_mxvt6m4h_1f8010). Each graph node holds one idea, one command, one
  concept or one query, linked by edges (file, heading, system, plan, step).
  File nodes are `resource-file-graph`. Graphed docs under architecture/, plans/
  and docs/ are archived under archive/graphed-2026-12-20/ with the same relative
  paths; graph paths stay logical (architecture/..., plans/..., docs/...). Roo
  rules, .roomodes, README and CHANGELOG stay in place; source code and runtime
  data are not ingested (mosan: p_mxvufqjt_2023c4).
- Content catalog: `mcp/ingest-content.js` adds one node per item, monster,
  dungeon level, level theme, special area and generation rule from live game
  data plus `cache/content.db`; keys are tags `ckey:<key>` (`item:<slug>`,
  `monster:<slug>`, `level:<depth>`, `area:<slug>`, `rule:<slug>`).
  `--reset` deletes only content nodes. Playtest runs (`playtest-run`) and
  observation notes link to content keys with `about` edges
  (mosan: p_mxvwtrt2_f1b0e1).

## Start

1. Call `darkdelve_status` (or `mosan_status` with `project: "darkdelve"`) first,
   and again after compaction.
2. Use `darkdelve_query` (kind, tag, concept, contains, file, related_to) or
   `darkdelve_topic topic=<system>` before reading a doc or making a design decision.
3. Follow the process: `darkdelve_query tag=darkdelve-process`, then
   `darkdelve_step_check step=<slug>` (intake, design, sign-off, implement, tests,
   playtest, record).
4. Use `mosan_read` before you make a design decision or debug a repeat fault.

## During work

- Use `mosan_state` to record the current step and the next action.
- Save a note (`mosan_note`) as soon as you keep a fact, choice, risk or wall.
  One idea per note. If you state a fact in your final answer, save its note first.
  New notes and nodes get `system:<slug>` tags and `concept:system:<slug>` edges
  inferred from the text.
- Save your own mistake, or a bug you found and fixed, as `kind: "lesson"`.
- For test or playtest runs, use `mosan_log` with a short summary and a `data_ref`
  pointer to the output file. Do not paste raw logs into notes.
- Playtest notebook: read content first (`darkdelve_query kind=item|monster|level|area`
  or `tag=ckey:<key>`). Record each run with `darkdelve_playtest` (seed, policy,
  outcome, depth, turns, kills, death cause) and each finding with
  `darkdelve_observe` linked to content keys in `about[]`. For scripted probe
  batches run `playtest/balance_probe.py --json-out` and
  `node mcp/ingest-playtest.js --file <json> --batch <label>`, then `mosan_log`
  with `data_ref` (mosan: p_mxvwtrt2_f1b0e1).
- Before you edit a plan, skill or rule file, read past proposals for that target
  (`mosan_read` with `kind: "proposal"`), then call `mosan_propose` first. When it
  is applied, write one short sentence and `(mosan: p_...)` in the file.

## End

Do this before `attempt_completion`:

1. `mosan_closeout` with a short summary of what you checked and changed.
2. `mosan_review` with `helped`, `blocked`, `better`.
3. One `mosan_propose` for each `blocked` or `better` cause, with `from_review`
   set to the review note id. Mark it `applied` or `rejected` with a reason.
4. Final `mosan_state` as the last Mosan call. Name each proposal id and its
   status, or say none found.

Do not end a task on a review result.

Setup record: sub-Mosan added 2026-12-20 (mosan: p_mxvpgq0x_13d484).
Graph tools and first ingest added 2026-12-20 (mosan: p_mxvr76g2_32493f).
Content catalog and playtest notebook added 2026-12-20 (mosan: p_mxvwtrt2_f1b0e1).
Main Mosan 0.23.0 update (plan mode, integrator pass, test lead call, sessions) 2026-12-23 (mosan: p_mxzz3j7h_d18605).
Main Mosan 0.24.0 update (integrator, playtester and director role calls) 2026-12-23 (mosan: p_my005jtx_b8b5fb).
