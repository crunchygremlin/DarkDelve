#!/usr/bin/env node
// ingest-content.js — add DarkDelve game content to the darkdelve Mosan graph.
// DarkDelve code (not part of the copied Mosan store).
//
// Reads the game's live content (via mcp/export-content.py) plus the LLM
// content cache (cache/content.db when present) and upserts one graph node per
// item, monster, dungeon depth, level theme, special area and generation rule.
// Every node carries a stable content key tag (ckey:<key>) and edges:
// is_a concept:content:<family>, about system concepts, in_depth -> level node,
// in_branch -> area node, variant_of -> depth node.
//
// Usage:
//   node mcp/ingest-content.js [--reset] [--dry-run] [--root PATH] [--input FILE]
//
// --reset deletes existing content nodes (tag ckey:*) and their edges/tags
// before rebuilding; notes, proposals and doc nodes are kept.
"use strict";

const fs = require("fs");
const path = require("path");
const { execFileSync } = require("child_process");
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
function openDb() {
  if (!fs.existsSync(store.dbPath())) return null;
  const { DatabaseSync } = require("node:sqlite");
  const d = new DatabaseSync(store.dbPath());
  d.exec("PRAGMA busy_timeout = 5000");
  return d;
}
function dbTotals() {
  const d = openDb();
  if (!d) return { nodes: 0, edges: 0, tags: 0 };
  try {
    const s = store.slugOf(PROJECT);
    return {
      nodes: d.prepare("SELECT COUNT(*) AS c FROM nodes WHERE project=?").get(s).c,
      edges: d.prepare("SELECT COUNT(*) AS c FROM edges WHERE project=?").get(s).c,
      tags: d.prepare("SELECT COUNT(*) AS c FROM tags WHERE project=?").get(s).c,
    };
  } finally { d.close(); }
}

function loadExported() {
  if (args.input) return JSON.parse(fs.readFileSync(path.resolve(ROOT, String(args.input)), "utf8"));
  const venv = path.join(ROOT, "venv", "bin", "python");
  const python = fs.existsSync(venv) ? venv : "python3";
  const out = execFileSync(python, [path.join(__dirname, "export-content.py")], {
    cwd: ROOT,
    encoding: "utf8",
    env: { ...process.env, PYTHONPATH: ROOT },
    maxBuffer: 32 * 1024 * 1024,
  });
  return JSON.parse(out);
}

function readCacheRows() {
  const cacheDb = path.join(ROOT, "cache", "content.db");
  if (!fs.existsSync(cacheDb)) return [];
  const { DatabaseSync } = require("node:sqlite");
  const d = new DatabaseSync(cacheDb, { readOnly: true });
  try {
    return d.prepare("SELECT key, response FROM generations ORDER BY key").all().map((r) => {
      let parsed = null;
      try { parsed = JSON.parse(r.response); } catch { parsed = null; }
      return { key: r.key, data: parsed };
    });
  } finally { d.close(); }
}

function numOrNull(v) {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v === "string") {
    const m = v.match(/-?\d+(?:\.\d+)?/);
    if (m) return Number(m[0]);
  }
  return null;
}
function tierName(raw) {
  if (typeof raw === "number" || /^\d+$/.test(String(raw))) {
    return ({ 1: "minion", 2: "soldier", 3: "elite", 4: "boss", 5: "boss" })[Number(raw)] || "minion";
  }
  return String(raw || "minion").toLowerCase();
}
function itemNum(v) {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v === "string") {
    const m = v.match(/^\+?\s*(\d+)(?:\s*(?:lbs?|gold).*)?$/i);
    if (m) return Number(m[1]);
  }
  return null;
}

// ---- canonical specs from the live game --------------------------------

function canonicalSpecs(data) {
  const specs = [];
  const maxDepth = data.game && data.game.max_depth ? data.game.max_depth : 26;

  for (const d of data.depths || []) {
    specs.push(content.levelSpec({
      depth: d.depth,
      branch: d.branch,
      branches: d.branches,
      monster_theme: d.monster_theme,
      power_band: d.power_band,
      defense_band: d.defense_band,
      tier_mix: d.tier_mix,
      stone_depth: d.stone_depth,
      source: "src/domain/value_objects/depth_scaling.py",
    }));
  }

  for (const a of data.areas || []) {
    specs.push(content.areaSpec({
      key: a.key,
      name: a.name,
      area_type: a.area_type,
      depth: a.depth,
      depths: a.depths,
      description: a.description,
      features: a.features,
      source: a.source,
    }));
  }

  // Knobs and monster concepts come before monsters so monster edges resolve.
  for (const k of data.knobs || []) {
    specs.push(content.knobSpec(k));
  }
  for (const c of data.monster_concepts || []) {
    specs.push(content.monsterConceptSpec(c));
  }

  for (const m of data.floor1_monsters || []) {
    const tier = m.role === "leader" ? "elite" : (m.role === "minion" || m.role === "solitary" || m.role === "worker" ? "minion" : "soldier");
    const edges = [
      { rel: "has_tier", dst: "monster-concept:tier:" + content.slug(tier) },
    ];
    if (m.ai_type) edges.push({ rel: "has_ai_type", dst: "monster-concept:ai_type:" + content.slug(m.ai_type) });
    if (m.role) edges.push({ rel: "has_role", dst: "monster-concept:role:" + content.slug(m.role) });
    specs.push(content.monsterSpec({
      key: "monster:" + content.slug(m.name),
      name: m.name,
      tier,
      hp: m.hp,
      power: m.power,
      defense: m.defense,
      speed: m.speed,
      ai_type: m.ai_type,
      role: m.role,
      loyalty: m.loyalty,
      commands: m.commands,
      group_size: m.group_size,
      depth: 1,
      monster_kind: "base",
      edges,
      description: "Floor 1 template (" + m.key + "), symbol " + m.symbol + ".",
      source: "config/floor1_monsters.yaml",
      meta: { floor1_key: m.key, fears_guards: m.fears_guards, loot_behavior: m.loot_behavior, collects_items: m.collects_items },
    }));
  }

  for (const m of data.mob_types || []) {
    const tier = m.mob_type === "dragon" ? "boss" : (m.mob_type === "orc" ? "soldier" : "minion");
    specs.push(content.monsterSpec({
      key: "monster:" + content.slug(m.name),
      name: m.name,
      tier,
      hp: m.health,
      power: m.power,
      defense: m.defense,
      monster_kind: "template",
      edges: [{ rel: "has_tier", dst: "monster-concept:tier:" + content.slug(tier) }],
      description: "Legacy mob type " + m.mob_type + "; stats " + JSON.stringify(m.stats) + ".",
      source: "src/domain/entities/mob.py",
      meta: { mob_type: m.mob_type, stats: m.stats },
    }));
  }

  const fin = data.final_challenge;
  if (fin) {
    specs.push(content.monsterSpec({
      key: "monster:" + content.slug(fin.name),
      name: fin.name,
      tier: "boss",
      hp: fin.hp,
      power: fin.power,
      defense: fin.defense,
      speed: fin.speed,
      skills: fin.abilities,
      ai_type: "commander",
      role: "final-challenge",
      depth: fin.depth,
      monster_kind: "template",
      edges: [
        { rel: "has_tier", dst: "monster-concept:tier:boss" },
        { rel: "has_ai_type", dst: "monster-concept:ai_type:commander" },
      ],
      description: "Final challenge at depth " + fin.depth + " (" + fin.kind + "); save flag " + fin.save_flag + ".",
      source: "src/domain/value_objects/final_challenge.py",
    }));
  }

  // Starting gear from classes -> tags on the matching base items.
  const gearByItem = new Map();
  for (const c of data.classes || []) {
    for (const g of c.start_gear || []) {
      const key = content.slug(g);
      if (!gearByItem.has(key)) gearByItem.set(key, []);
      gearByItem.get(key).push(c.id);
    }
  }
  for (const it of data.items || []) {
    specs.push(content.itemSpec({
      key: "item:" + content.slug(it.id || it.name),
      name: it.name,
      item_type: it.item_type,
      rarity: "common",
      damage_bonus: it.damage_bonus,
      defense_bonus: it.defense_bonus,
      to_hit_bonus: it.to_hit_bonus,
      weight: it.weight,
      value: it.value,
      special_effect: it.special_effect,
      effect_strength: it.effect_strength,
      description: it.description,
      source: "src/application/services/content_generator.py",
      start_gear: gearByItem.get(content.slug(it.id)) || [],
    }));
  }

  // Generation rules (point budget, rarity, pools, durability, enums, themes).
  const ir = data.item_rules || {};
  const g = data.guardian || {};
  const depthTheme = new Map();
  for (const d of data.depths || []) {
    if (!depthTheme.has(d.monster_theme)) depthTheme.set(d.monster_theme, []);
    depthTheme.get(d.monster_theme).push(d.depth);
  }
  const themeText = [...depthTheme.entries()].map(([theme, ds]) => {
    const ranges = [];
    let start = ds[0], prev = ds[0];
    for (const x of ds.slice(1)) {
      if (x === prev + 1) { prev = x; continue; }
      ranges.push(start === prev ? String(start) : start + "-" + prev);
      start = prev = x;
    }
    ranges.push(start === prev ? String(start) : start + "-" + prev);
    return theme + " at depths " + ranges.join(", ");
  }).join("; ");

  const rules = [
    {
      key: "rule:item_point_budget",
      name: "Item point budget",
      text: "Item point budget (Fuzion-style): centre = min(40, 10 + (depth-1)*3); factor = (0.75 + 0.25*pressure) * scale; low = max(4, round((5 + centre/4)*factor)); high = max(low+1, round((8 + centre/3)*factor)). Costs: +1 to hit = " + (ir.costs && ir.costs.to_hit) + ", +1 damage = " + (ir.costs && ir.costs.damage) + ", +1 defense = " + (ir.costs && ir.costs.defense) + ", plus effect cost. Samples at pressure 1.0: " + Object.entries(ir.budget_samples || {}).map(([d, b]) => "depth " + d + "=" + b[0] + "-" + b[1]).join(", ") + ".",
      tags: ["content:item-rule"],
      edges: [{ rel: "about", dst: "concept:content:item" }, { rel: "about", dst: "concept:system:inventory-items" }, { rel: "about", dst: "concept:system:difficulty-balance" }],
      source: "src/domain/value_objects/item_points.py",
    },
    {
      key: "rule:item_rarity",
      name: "Item rarity table",
      text: "Item rarity: weights common " + ir.rarity_weights.common + ", uncommon " + ir.rarity_weights.uncommon + ", rare " + ir.rarity_weights.rare + ", epic " + ir.rarity_weights.epic + ", legendary " + ir.rarity_weights.legendary + "; point fraction of budget common " + ir.rarity_fraction.common + ", uncommon " + ir.rarity_fraction.uncommon + ", rare " + ir.rarity_fraction.rare + ", epic " + ir.rarity_fraction.epic + ", legendary " + ir.rarity_fraction.legendary + "; name prefix " + JSON.stringify(ir.rarity_prefix) + "; value multiplier " + JSON.stringify(ir.rarity_value) + ".",
      tags: ["content:item-rule", "content:item-rarity"],
      edges: [{ rel: "about", dst: "concept:content:item" }, { rel: "about", dst: "concept:system:inventory-items" }],
      source: "src/application/services/procedural_item_generator.py",
    },
    {
      key: "rule:item_type_pools",
      name: "Item type weights and base names",
      text: "Item type weights " + JSON.stringify(ir.type_weights) + "; base name pools " + JSON.stringify(ir.pools) + ".",
      tags: ["content:item-rule", "content:item-pools"],
      edges: [{ rel: "about", dst: "concept:content:item" }, { rel: "about", dst: "concept:system:inventory-items" }],
      source: "src/application/services/procedural_item_generator.py",
    },
    {
      key: "rule:item_effects",
      name: "Procedural item effects",
      text: "Procedural item effects: weapon spends points on +1 to hit (cost 4, 50% if budget >= 12) or +2 to hit (30% if budget >= 20), then damage = max(1, (points - to_hit*4)//3); armor defense = clamp(1..8, points//3), encumbrance = min(4, 1 + defense//3); potion heal = clamp(10..120, points*2); scroll learn_spell = 1; food nutrition = clamp(100..900, points*50); misc has a 35% chance of turn_undead = max(1, points//3).",
      tags: ["content:item-rule", "content:item-effects"],
      edges: [{ rel: "about", dst: "concept:content:item" }, { rel: "about", dst: "concept:system:inventory-items" }],
      source: "src/application/services/procedural_item_generator.py",
    },
    {
      key: "rule:item_durability",
      name: "Item durability table",
      text: "Item durability: base durability " + JSON.stringify(data.game && data.game.durability && data.game.durability.base) + "; hit loss " + (data.game.durability.hit_loss) + ", block loss " + (data.game.durability.block_loss) + ", crit loss " + (data.game.durability.crit_loss) + "; degraded threshold " + (data.game.durability.degradation_threshold) + "; repair stations " + JSON.stringify(data.game.durability.repair_stations) + ".",
      tags: ["content:item-rule", "content:item-durability"],
      edges: [{ rel: "about", dst: "concept:content:item" }, { rel: "about", dst: "concept:system:inventory-items" }],
      source: "config/game.yaml",
    },
    {
      key: "rule:item_powers",
      name: "Item powers and defenses",
      text: "Item powers: " + (ir.powers || []).join(", ") + ". Item defenses: " + (ir.defenses || []).join(", ") + ".",
      tags: ["content:item-rule", "content:item-enums"],
      edges: [{ rel: "about", dst: "concept:content:item" }, { rel: "about", dst: "concept:system:inventory-items" }],
      source: "src/domain/value_objects/item_creation.py",
    },
    {
      key: "rule:item_modifiers",
      name: "Item modifiers",
      text: "Item modifiers: " + (ir.modifiers || []).join(", ") + ".",
      tags: ["content:item-rule", "content:item-enums"],
      edges: [{ rel: "about", dst: "concept:content:item" }, { rel: "about", dst: "concept:system:inventory-items" }],
      source: "src/domain/value_objects/item_creation.py",
    },
    {
      key: "rule:item_curses",
      name: "Item curses",
      text: "Item curses: " + (ir.curses || []).join(", ") + ".",
      tags: ["content:item-rule", "content:item-enums"],
      edges: [{ rel: "about", dst: "concept:content:item" }, { rel: "about", dst: "concept:system:inventory-items" }],
      source: "src/domain/value_objects/item_creation.py",
    },
    {
      key: "rule:depth_monster_themes",
      name: "Depth monster themes",
      text: "Monster theme by depth: " + themeText + ".",
      tags: ["content:monster-rule", "content:depth-theme"],
      edges: [{ rel: "about", dst: "concept:content:monster" }, { rel: "about", dst: "concept:system:map-dungeon" }, { rel: "about", dst: "concept:system:difficulty-balance" }],
      source: "src/domain/value_objects/depth_scaling.py",
    },
    {
      key: "rule:guardian_pressure",
      name: "Guardian pool and pressure",
      text: "Guardian pool: total " + g.total + ", base containment " + g.base_containment + " (+" + g.containment_per_stone + " per stone, cap " + g.containment_cap + "), base denial " + g.base_denial + ", denial floor " + g.denial_floor + ". Pressure = denial / " + g.base_denial + " (1.0 at start, " + (g.pressure_by_stones && g.pressure_by_stones["8"]) + " at 8 stones). Monster power band centre shifts by round((pressure-1)*5); defense band centre shifts by round((pressure-1)*4). Stone depths: " + (g.stone_depths || []).join(", ") + ".",
      tags: ["content:monster-rule", "content:guardian"],
      edges: [{ rel: "about", dst: "concept:content:level" }, { rel: "about", dst: "concept:system:difficulty-balance" }, { rel: "about", dst: "concept:system:dm" }],
      source: "src/domain/value_objects/guardian_ledger.py",
    },
  ];
  for (const r of rules) specs.push(content.ruleSpec(r));

  for (const fp of data.floor_plans || []) {
    specs.push(content.ruleSpec({
      key: "floor-plan:" + fp.name,
      name: "Floor plan: " + fp.name,
      text: "Floor plan " + fp.name + ": spawn delta " + (fp.spawn_delta >= 0 ? "+" : "") + fp.spawn_delta + ", item delta " + (fp.item_delta >= 0 ? "+" : "") + fp.item_delta + ", item power scale " + fp.item_power_scale + ", clues " + fp.clue_count + ". " + fp.description,
      tags: ["content:floor-plan", "plan:" + content.slug(fp.name)],
      edges: [{ rel: "about", dst: "concept:system:dm" }, { rel: "about", dst: "concept:system:map-dungeon" }],
      source: "src/domain/value_objects/floor_plan.py",
      meta: { spawn_delta: fp.spawn_delta, item_delta: fp.item_delta, item_power_scale: fp.item_power_scale, clue_count: fp.clue_count },
    }));
  }

  // Validation rules and game rules (rule:* nodes with scope + system links).
  for (const r of [...(data.validation_rules || []), ...(data.game_rules || [])]) {
    specs.push(content.ruleSpec({
      key: r.key,
      name: r.name,
      text: r.text,
      scope: r.scope,
      about: r.about,
      tags: r.tags,
      meta: r.meta,
      source: r.source,
    }));
  }
  return specs;
}

// ---- cached LLM seed content (cache/content.db) -------------------------

function cacheSpecs(rows) {
  const levels = [];
  const items = new Map();
  const monsters = new Map();
  for (const row of rows) {
    if (!row.data || typeof row.data !== "object") continue;
    const key = row.key;
    let m = /^level_(\d+)_(.+)$/.exec(key);
    if (m) {
      const depth = Number(m[1]);
      const branch = m[2];
      const d = row.data;
      const spec = content.levelSpec({
        kind: "level-theme",
        key: "level-theme:" + branch + ":" + depth,
        name: d.name || ("Level " + depth + " " + branch),
        depth,
        branch,
        monster_theme: d.monster_theme || null,
        tile_set: d.tile_set || null,
        hazards: Array.isArray(d.hazards) ? d.hazards : [],
        room_types: Array.isArray(d.room_types) ? d.room_types : [],
        description: (d.description || "") + (d.ambient ? " Ambient: " + d.ambient : ""),
        source: "cache/content.db",
        tags: ["content:level-theme", "source:cache", "cache:level"],
        meta: { loot_theme: d.loot_theme || null, boss: d.boss || null, cache_key: key },
      });
      spec.edges = [
        { rel: "is_a", dst: "concept:content:level-theme" },
        { rel: "variant_of", dst: "level:" + depth },
        { rel: "about", dst: "concept:system:map-dungeon" },
        { rel: "about", dst: "concept:system:content-generation" },
      ];
      levels.push(spec);
      continue;
    }
    if (key.startsWith("items_")) {
      for (const it of Array.isArray(row.data.items) ? row.data.items : []) {
        const name = String(it.name || "Unnamed item").trim();
        const k = content.slug(name);
        let rec = items.get(k);
        if (!rec) { rec = { first: it, name, sets: new Set(), variants: [] }; items.set(k, rec); }
        rec.sets.add(key);
        rec.variants.push({ set: key, type: it.type || null, rarity: it.rarity || null, damage: it.damage, defense: it.defense, to_hit: it.to_hit, weight: it.weight, value: it.value, special: it.special });
      }
      continue;
    }
    m = /^monsters_(.+)_(\d+)$/.exec(key);
    if (m) {
      const theme = m[1];
      const depth = Number(m[2]);
      for (const mob of Array.isArray(row.data.mobs) ? row.data.mobs : []) {
        const name = String(mob.name || "Unnamed monster").trim();
        const sig = [name.toLowerCase(), mob.tier, mob.hp, mob.power, mob.defense].join("|");
        let rec = monsters.get(sig);
        if (!rec) { rec = { mob, name, sig, rosters: new Set(), theme, depth }; monsters.set(sig, rec); }
        rec.rosters.add(key);
      }
    }
  }

  const itemSpecs = [];
  for (const [k, rec] of items) {
    const it = rec.first;
    const raw = {
      name: rec.name,
      type: it.type || null,
      rarity: it.rarity || null,
      damage: it.damage,
      defense: it.defense,
      to_hit: it.to_hit,
      weight: it.weight,
      value: it.value,
      special: it.special || null,
      appearance: it.appearance || null,
    };
    const text = content.clip(
      rec.name + " is a " + (raw.type || "misc") + (raw.rarity ? " (" + raw.rarity + ")" : "") +
      " cached item from " + [...rec.sets].join(", ") + ": " +
      (it.description || "no description") +
      " [damage " + (raw.damage != null ? raw.damage : "-") +
      ", defense " + (raw.defense != null ? raw.defense : "-") +
      ", to_hit " + (raw.to_hit != null ? raw.to_hit : "-") +
      ", weight " + (raw.weight != null ? raw.weight : "-") +
      ", value " + (raw.value != null ? raw.value : "-") +
      ", special " + (raw.special || "-") + "]"
    );
    const spec = content.itemSpec({
      key: "item:cache:" + k,
      name: rec.name,
      item_type: it.type || "misc",
      rarity: it.rarity || "",
      damage_bonus: itemNum(it.damage),
      defense_bonus: itemNum(it.defense),
      to_hit_bonus: itemNum(it.to_hit),
      weight: itemNum(it.weight),
      value: itemNum(it.value),
      description: it.description || "",
      text,
      tags: ["source:cache", "cache:items", "item_name:" + k],
      source: "cache/content.db",
      meta: { raw, sets: [...rec.sets], variants: rec.variants },
    });
    itemSpecs.push(spec);
  }

  const monsterSpecs = [];
  for (const rec of monsters.values()) {
    const mob = rec.mob;
    const tier = tierName(mob.tier);
    const spec = content.monsterSpec({
      key: "monster:cache:" + content.slug(rec.name) + ":" + content.hash6(rec.sig),
      name: rec.name,
      tier,
      hp: numOrNull(mob.hp),
      power: numOrNull(mob.power),
      defense: numOrNull(mob.defense),
      speed: numOrNull(mob.speed),
      skills: Array.isArray(mob.skills) ? mob.skills : [],
      ai_type: mob.ai_type || null,
      depth: rec.depth >= 1 && rec.depth <= 26 ? rec.depth : null,
      description: "Cached LLM roster monster from " + [...rec.rosters].join(", ") + ".",
      monster_kind: "instance",
      edges: [
        { rel: "has_tier", dst: "monster-concept:tier:" + content.slug(tier) },
        ...(mob.ai_type ? [{ rel: "has_ai_type", dst: "monster-concept:ai_type:" + content.slug(mob.ai_type) }] : []),
      ],
      tags: ["source:cache", "cache:monsters", "monster_name:" + content.slug(rec.name), "roster:" + content.slug(rec.theme)],
      source: "cache/content.db",
      meta: { rosters: [...rec.rosters], theme: rec.theme, raw_tier: mob.tier, cache_kind: "monster" },
    });
    spec.kind = "monster";
    monsterSpecs.push(spec);
  }
  return { levels, items: itemSpecs, monsters: monsterSpecs };
}

// ---- reset ---------------------------------------------------------------

function resetContent() {
  const d = openDb();
  if (!d) return { nodes: 0, edges: 0, tags: 0 };
  const s = store.slugOf(PROJECT);
  try {
    const rows = d.prepare(
      "SELECT DISTINCT n.id FROM nodes n JOIN tags t ON t.project=n.project AND t.node_id=n.id " +
      "WHERE n.project=? AND n.type='node' AND t.tag LIKE 'ckey:%'"
    ).all(s);
    const ids = rows.map((r) => r.id);
    if (!ids.length) return { nodes: 0, edges: 0, tags: 0 };
    let edges = 0, tags = 0, nodes = 0;
    d.exec("BEGIN IMMEDIATE");
    try {
      for (let i = 0; i < ids.length; i += 400) {
        const ch = ids.slice(i, i + 400);
        const q = ch.map(() => "?").join(",");
        edges += d.prepare(`DELETE FROM edges WHERE project=? AND (src IN (${q}) OR dst IN (${q}))`).run(s, ...ch, ...ch).changes || 0;
        tags += d.prepare(`DELETE FROM tags WHERE project=? AND node_id IN (${q})`).run(s, ...ch).changes || 0;
        nodes += d.prepare(`DELETE FROM nodes WHERE project=? AND id IN (${q})`).run(s, ...ch).changes || 0;
      }
      d.exec("COMMIT");
    } catch (e) {
      try { d.exec("ROLLBACK"); } catch { /* ignore */ }
      throw e;
    }
    return { nodes, edges, tags };
  } finally { d.close(); }
}

function main() {
  const started = Date.now();
  if (!fs.existsSync(ROOT)) throw new Error("root not found: " + ROOT);
  const data = loadExported();
  const canonical = canonicalSpecs(data);
  const cacheRows = readCacheRows();
  const cached = cacheSpecs(cacheRows);
  const all = [
    ...canonical,
    ...cached.levels,
    ...cached.items,
    ...cached.monsters,
  ].filter((s) => s && s.key);

  const byKind = {};
  for (const s of all) byKind[s.kind] = (byKind[s.kind] || 0) + 1;

  if (DRY) {
    console.log(JSON.stringify({
      project: PROJECT,
      root: ROOT,
      db: store.dbPath(),
      dryRun: true,
      planned: { total: all.length, byKind },
      cache: { rows: cacheRows.length, levels: cached.levels.length, items: cached.items.length, monsters: cached.monsters.length },
    }, null, 2));
    return;
  }

  store.ensureProject(PROJECT, { root: ROOT });
  const reset = args.reset ? resetContent() : null;
  const warnings = [];
  let created = 0, updated = 0;
  const createdByKind = {}, updatedByKind = {};
  for (const spec of all) {
    const res = content.upsertContent(spec);
    if (res.created) { created++; createdByKind[spec.kind] = (createdByKind[spec.kind] || 0) + 1; }
    else { updated++; updatedByKind[spec.kind] = (updatedByKind[spec.kind] || 0) + 1; }
    if (res.warnings && res.warnings.length && warnings.length < 30) warnings.push(spec.key + ": " + res.warnings.join("; "));
  }
  console.log(JSON.stringify({
    project: PROJECT,
    root: ROOT,
    db: store.dbPath(),
    dryRun: false,
    reset,
    planned: { total: all.length, byKind },
    created: { total: created, byKind: createdByKind },
    updated: { total: updated, byKind: updatedByKind },
    cache: { rows: cacheRows.length, levels: cached.levels.length, items: cached.items.length, monsters: cached.monsters.length },
    warnings,
    dbTotals: dbTotals(),
    durationMs: Date.now() - started,
  }, null, 2));
}

try { main(); } catch (e) { console.error("ERROR: " + (e && e.stack || e)); process.exit(1); }
