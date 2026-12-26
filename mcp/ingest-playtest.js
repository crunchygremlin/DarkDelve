#!/usr/bin/env node
// ingest-playtest.js — record balance_probe.py runs in the darkdelve Mosan graph.
// DarkDelve code (not part of the copied Mosan store).
//
// Reads the JSON written by:
//   venv/bin/python playtest/balance_probe.py --survival --seeds N --turns T \
//       --json-out playtest/reports/<file>.json
// and upserts one playtest-run node per run (key playtest:<batch>:<seed>), so
// the same batch can be re-run without duplicate nodes. Each node links to its
// end-depth level node, its playtest step and the play/difficulty systems; the
// data_ref points at the JSON file.
//
// Usage:
//   node mcp/ingest-playtest.js --file playtest/reports/runs.json --batch 2026-12-20-baseline \
//       [--policy SmartExploration] [--source balance_probe] [--dry-run] [--root PATH]
"use strict";

const fs = require("fs");
const path = require("path");
const store = require("./mosan/store.js");
const content = require("./content-nodes.js");

const PROJECT = "darkdelve";
const args = parseArgs(process.argv.slice(2));
const ROOT = path.resolve(args.root || path.join(__dirname, ".."));
const DRY = !!args["dry-run"];

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i++) {
    if (argv[i].startsWith("--")) out[argv[i].slice(2)] = (i + 1 < argv.length && !argv[i + 1].startsWith("--")) ? argv[++i] : true;
  }
  return out;
}
function dbTotals() {
  const p = store.dbPath();
  if (!fs.existsSync(p)) return { nodes: 0, edges: 0, tags: 0 };
  const { DatabaseSync } = require("node:sqlite");
  const d = new DatabaseSync(p);
  try {
    const s = store.slugOf(PROJECT);
    return {
      nodes: d.prepare("SELECT COUNT(*) AS c FROM nodes WHERE project=?").get(s).c,
      edges: d.prepare("SELECT COUNT(*) AS c FROM edges WHERE project=?").get(s).c,
      tags: d.prepare("SELECT COUNT(*) AS c FROM tags WHERE project=?").get(s).c,
    };
  } finally { d.close(); }
}

// Rule nodes verified by the passive design checks recorded in a run.
const DESIGN_RULES = {
  floor_plan: ["rule:validate_floor_plan", "rule:knob_overrides_clamp"],
  theme: ["rule:theme_prompt_constraints", "rule:monster_theme_resolution", "rule:theme_value_clamp"],
  map: ["rule:map_prompt_constraints", "rule:validate_map_rooms", "rule:validate_map_stairs_on_floor",
        "rule:validate_map_entities_on_floor", "rule:validate_map_reachability",
        "rule:validate_map_stair_warnings", "rule:repair_map", "rule:map_repair_acceptance"],
  roster: ["rule:roster_band_clamp"],
};
function designVerifies(dc) {
  const s = dc && dc.summary && typeof dc.summary === "object" ? dc.summary : null;
  if (!s) return [];
  const out = [];
  if (s.floor_plan && s.floor_plan.checked > 0) out.push(...DESIGN_RULES.floor_plan);
  if (s.theme && s.theme.checked > 0) out.push(...DESIGN_RULES.theme);
  if (s.map && s.map.checked > 0) out.push(...DESIGN_RULES.map);
  if (s.roster && s.roster.checked > 0) out.push(...DESIGN_RULES.roster);
  return out;
}

function main() {
  if (!args.file) throw new Error("--file is required (JSON output from balance_probe.py or dm_run.py)");
  const fileAbs = path.resolve(ROOT, String(args.file));
  if (!fs.existsSync(fileAbs)) throw new Error("file not found: " + args.file);
  const payload = JSON.parse(fs.readFileSync(fileAbs, "utf8"));
  const runs = (payload.survival && Array.isArray(payload.survival.runs) && payload.survival.runs)
    || (Array.isArray(payload.runs) && payload.runs)
    || (Array.isArray(payload) ? payload : []);
  if (!runs.length) throw new Error("no runs found in " + args.file);
  const batch = String(args.batch || "manual");
  const policy = String(args.policy || "SmartExploration");
  const source = String(args.source || "balance_probe");
  const relFile = path.relative(ROOT, fileAbs).split(path.sep).join("/");
  const metrics = payload.survival && payload.survival.summary ? payload.survival.summary : (payload.summary || null);
  const llm = payload.config && payload.config.llm != null ? !!payload.config.llm : null;

  if (!DRY) store.ensureProject(PROJECT, { root: ROOT });
  const dataRef = {
    path: relFile,
    kind: "json",
    command: (source === "dm_run"
      ? "venv/bin/python playtest/dm_run.py --llm --out "
      : "venv/bin/python playtest/balance_probe.py --survival --json-out ") + relFile,
    note: (source === "dm_run" ? "DM design-check runs" : "balance probe survival runs") +
      " (" + runs.length + " runs, batch " + batch + ")",
  };
  const warnings = [];
  let created = 0, updated = 0;
  const byOutcome = {}, byDepth = {};
  for (const run of runs) {
    const outcome = String(run.status || run.outcome || "ended");
    const depth = run.depth != null ? run.depth : null;
    byOutcome[outcome] = (byOutcome[outcome] || 0) + 1;
    if (depth != null) byDepth[depth] = (byDepth[depth] || 0) + 1;
    const spec = content.playtestSpec({
      key: "playtest:" + content.slug(batch) + ":" + (run.seed != null ? run.seed : content.slug(JSON.stringify(run))),
      seed: run.seed,
      policy,
      outcome,
      depth,
      start_depth: args["start-depth"] != null ? Number(args["start-depth"]) : null,
      turns: run.turns,
      kills: run.kills,
      level: run.level,
      power: run.power,
      max_hp: run.max_hp,
      death_cause: run.death_cause,
      killed_by: run.killed_by,
      design_checks: run.design_checks || null,
      verifies: designVerifies(run.design_checks || null),
      llm,
      batch,
      source,
      data_ref: dataRef,
      tags: ["source:" + content.slug(source)],
      meta: { batch_summary: metrics || undefined, config: payload.config || undefined },
    });
    if (DRY) { created++; continue; }
    const res = content.upsertContent(spec);
    if (res.created) created++; else updated++;
    if (res.warnings && res.warnings.length && warnings.length < 20) warnings.push(spec.key + ": " + res.warnings.join("; "));
  }
  console.log(JSON.stringify({
    project: PROJECT,
    root: ROOT,
    db: store.dbPath(),
    dryRun: DRY,
    file: relFile,
    batch,
    policy,
    runs: runs.length,
    created,
    updated,
    byOutcome,
    byDepth,
    warnings,
    dbTotals: DRY ? undefined : dbTotals(),
  }, null, 2));
}

try { main(); } catch (e) { console.error("ERROR: " + (e && e.stack || e)); process.exit(1); }
