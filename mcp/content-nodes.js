#!/usr/bin/env node
// content-nodes.js — DarkDelve content catalog and playtest notebook helpers.
// DarkDelve-specific code (not part of the copied Mosan store).
//
// Content nodes are graph nodes with a stable content key (tag ckey:<key>):
//   item:<slug>            one item
//   monster:<slug>         one monster
//   level:<depth>          one dungeon depth
//   level-theme:<branch>:<depth>  one cached level theme
//   area:<slug>            one special area / branch / room type
//   playtest:<batch>:<seed>  one playtest run
// Every node follows the node rule: one item, monster, level, area or run per
// node, linked by edges (is_a concept:content:<family>, about system concepts,
// in_depth -> level node, in_branch -> area node, killed_by -> monster node).
"use strict";

const crypto = require("crypto");
const store = require("./mosan/store.js");
const nodesDb = require("./darkdelve-nodes.js");

const PROJECT = "darkdelve";
const MODEL = process.env.MOSAN_MODEL || "darkdelve-content";
const SOURCE = "darkdelve-content";
const MAX_TEXT = 1200;

function slug(s) {
  return String(s == null ? "" : s).trim().toLowerCase()
    .replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 60) || "x";
}
function hash6(s) {
  return crypto.createHash("sha1").update(String(s || ""), "utf8").digest("hex").slice(0, 6);
}
function clip(text, n) {
  const s = String(text == null ? "" : text).replace(/\s+/g, " ").trim();
  const max = n || MAX_TEXT;
  return s.length > max ? s.slice(0, max - 1).trimEnd() + "…" : s;
}
function uniq(arr) {
  return [...new Set((arr || []).filter((x) => x != null && String(x).trim() !== "").map(String))];
}
function openDb() {
  const fs = require("fs");
  if (!fs.existsSync(store.dbPath())) return null;
  const { DatabaseSync } = require("node:sqlite");
  const d = new DatabaseSync(store.dbPath());
  d.exec("PRAGMA busy_timeout = 5000");
  return d;
}

// Find a content node id by its stable key tag (ckey:<key>).
function findByKey(key) {
  const d = openDb();
  if (!d) return null;
  try {
    const r = d.prepare(
      "SELECT n.id FROM nodes n JOIN tags t ON t.project=n.project AND t.node_id=n.id " +
      "WHERE n.project=? AND n.type='node' AND t.tag=? ORDER BY n.seq DESC LIMIT 1"
    ).get(store.slugOf(PROJECT), "ckey:" + key);
    return r ? r.id : null;
  } finally { d.close(); }
}

// Resolve a content key, node id, tag, concept or file ref to an edge target.
// Returns null when nothing matches (caller decides whether to warn or skip).
function resolveRef(ref) {
  const raw = String(ref == null ? "" : ref).trim();
  if (!raw) return null;
  if (raw.startsWith("concept:") || raw.startsWith("file:")) return raw;
  const d = openDb();
  if (!d) return null;
  try {
    const s = store.slugOf(PROJECT);
    const byId = d.prepare("SELECT id FROM nodes WHERE project=? AND id=?").get(s, raw);
    if (byId) return byId.id;
    const byTag = (tag) => {
      const r = d.prepare(
        "SELECT n.id FROM nodes n JOIN tags t ON t.project=n.project AND t.node_id=n.id " +
        "WHERE n.project=? AND t.tag=? ORDER BY n.seq DESC LIMIT 1"
      ).get(s, tag);
      return r ? r.id : null;
    };
    const direct = byTag("ckey:" + raw) || byTag(raw);
    if (direct) return direct;
    // Bare names: "Cave Rat" -> monster_name:cave_rat, "Iron Longsword" -> item_name:iron_longsword.
    const bare = byTag("monster_name:" + slug(raw)) || byTag("item_name:" + slug(raw));
    return bare || null;
  } finally { d.close(); }
}

function resolveEdges(edges, warnings) {
  const out = [];
  const seen = new Set();
  for (const e of Array.isArray(edges) ? edges : []) {
    if (!e || !e.rel || !e.dst) continue;
    const dst = resolveRef(e.dst);
    if (!dst) {
      if (warnings) warnings.push("edge " + e.rel + " -> " + e.dst + " not found; skipped");
      continue;
    }
    const k = e.rel + "|" + dst;
    if (seen.has(k)) continue;
    seen.add(k);
    out.push({ rel: String(e.rel), dst });
  }
  return out;
}

function systemEdges(text, meta, tags) {
  return nodesDb.inferConceptEdges({ text, meta, tags });
}

// Insert or update one content node. spec: {kind, key, text, tags, meta, edges,
// files, data_ref, model}. Existing node with the same ckey tag is updated in
// place (same id); otherwise a new node is created through the Mosan store.
function upsertContent(spec, opts) {
  opts = opts || {};
  const warnings = [];
  const key = String(spec.key || "").trim();
  if (!key) throw new Error("content key is required");
  const kind = String(spec.kind || "note");
  const text = clip(spec.text || "");
  if (!text) throw new Error("content text is required");
  const tags = uniq([...(spec.tags || []), "ckey:" + key]);
  const baseMeta = spec.meta && typeof spec.meta === "object" ? { ...spec.meta } : {};
  const edges = resolveEdges([...(spec.edges || []), ...systemEdges(text, baseMeta, tags)], warnings);
  const meta = {
    ...baseMeta,
    key,
    content: baseMeta.content || kind,
    source: baseMeta.source || spec.source || SOURCE,
    edges,
  };
  const files = Array.isArray(spec.files) ? spec.files.map(String) : [];
  const dataRef = spec.data_ref && typeof spec.data_ref === "object" ? spec.data_ref : null;
  const model = spec.model || MODEL;
  const slugProject = store.slugOf(PROJECT);
  const existingId = opts.forceNew ? null : findByKey(key);
  if (existingId) {
    const d = openDb();
    try {
      const row = d.prepare("SELECT * FROM nodes WHERE project=? AND id=?").get(slugProject, existingId);
      if (!row) throw new Error("content node vanished: " + existingId);
      let old = {};
      try { old = JSON.parse(row.body || "{}"); } catch { old = {}; }
      const rec = {
        id: existingId,
        ts: old.ts || row.created || store.now(),
        project: slugProject,
        kind,
        text,
        files,
        data_ref: dataRef,
        tags,
        model,
        meta,
      };
      const now = store.now();
      d.exec("BEGIN IMMEDIATE");
      try {
        d.prepare("UPDATE nodes SET kind=?, model=?, text=?, body=?, updated=? WHERE project=? AND id=?")
          .run(kind, model, text, JSON.stringify(rec), now, slugProject, existingId);
        d.prepare("DELETE FROM tags WHERE project=? AND node_id=?").run(slugProject, existingId);
        const insTag = d.prepare("INSERT OR IGNORE INTO tags(project,node_id,tag) VALUES (?,?,?)");
        for (const t of tags) insTag.run(slugProject, existingId, t);
        d.prepare("DELETE FROM edges WHERE project=? AND src=?").run(slugProject, existingId);
        const insEdge = d.prepare("INSERT OR IGNORE INTO edges(project,src,rel,dst) VALUES (?,?,?,?)");
        for (const e of edges) insEdge.run(slugProject, existingId, e.rel, e.dst);
        for (const f of files) insEdge.run(slugProject, existingId, "file", store.fileEdgeDst(slugProject, f));
        if (dataRef && dataRef.path) insEdge.run(slugProject, existingId, "data_ref", store.fileEdgeDst(slugProject, dataRef.path));
        d.exec("COMMIT");
      } catch (e) {
        try { d.exec("ROLLBACK"); } catch { /* ignore */ }
        throw e;
      }
      return { rec, created: false, warnings };
    } finally { d.close(); }
  }
  const rec = store.appendGenericNode(PROJECT, {
    kind, text, tags, meta, files, data_ref: dataRef, model,
  });
  return { rec, created: true, warnings };
}

// ---- spec builders --------------------------------------------------------

function itemSpec(input) {
  const a = input || {};
  const name = String(a.name || a.title || "").trim();
  if (!name) throw new Error("name is required");
  const key = String(a.key || ("item:" + slug(name)));
  const type = String(a.item_type || a.type || "misc").trim().toLowerCase();
  const rarity = String(a.rarity || "").trim().toLowerCase();
  const parts = [];
  parts.push(name + " is a " + type + (rarity ? " (" + rarity + ")" : "") + " item");
  if (a.damage_bonus) parts.push("+" + a.damage_bonus + " damage");
  if (a.to_hit_bonus) parts.push("+" + a.to_hit_bonus + " to hit");
  if (a.defense_bonus) parts.push("+" + a.defense_bonus + " defense");
  if (a.weight != null && a.weight !== "") parts.push("weight " + a.weight);
  if (a.value != null && a.value !== "") parts.push("value " + a.value);
  if (a.special_effect) parts.push("effect " + a.special_effect + (a.effect_strength ? "+" + a.effect_strength : ""));
  const desc = a.description ? String(a.description).trim() : "";
  const text = a.text || clip(parts.join(", ") + (desc ? ". " + desc : "."));
  const tags = ["content:item", "item_type:" + slug(type)];
  if (rarity) tags.push("rarity:" + slug(rarity));
  if (a.source) tags.push("source:" + slug(a.source));
  for (const g of Array.isArray(a.start_gear) ? a.start_gear : []) tags.push("start_gear:" + slug(g));
  tags.push(...(Array.isArray(a.tags) ? a.tags : []));
  const meta = {
    title: name,
    content: "item",
    item_type: type,
    rarity: rarity || null,
    stats: {
      damage_bonus: a.damage_bonus != null ? a.damage_bonus : null,
      defense_bonus: a.defense_bonus != null ? a.defense_bonus : null,
      to_hit_bonus: a.to_hit_bonus != null ? a.to_hit_bonus : null,
      weight: a.weight != null ? a.weight : null,
      value: a.value != null ? a.value : null,
      special_effect: a.special_effect || null,
      effect_strength: a.effect_strength != null ? a.effect_strength : null,
    },
    description: desc,
    source: a.source || SOURCE,
    ...(a.meta && typeof a.meta === "object" ? a.meta : {}),
  };
  const edges = [
    { rel: "is_a", dst: "concept:content:item" },
    { rel: "about", dst: "concept:system:inventory-items" },
  ];
  if (["weapon", "armor", "accessory"].includes(type)) edges.push({ rel: "about", dst: "concept:system:combat" });
  if (a.depth != null) edges.push({ rel: "in_depth", dst: "level:" + a.depth });
  return { kind: "item", key, text, tags, meta, edges, files: a.files, data_ref: a.data_ref, model: a.model };
}

function monsterSpec(input) {
  const a = input || {};
  const name = String(a.name || a.title || "").trim();
  if (!name) throw new Error("name is required");
  const key = String(a.key || ("monster:" + slug(name)));
  const tier = a.tier != null ? String(a.tier).trim().toLowerCase() : "";
  const parts = [];
  parts.push(name + " is a " + (tier ? tier + " " : "") + "monster" + (a.ai_type ? " (" + a.ai_type + ")" : ""));
  const stats = [];
  if (a.hp != null) stats.push(a.hp + " HP");
  if (a.power != null) stats.push("power " + a.power);
  if (a.defense != null) stats.push("defense " + a.defense);
  if (a.speed != null) stats.push("speed " + a.speed);
  if (stats.length) parts.push(stats.join(", "));
  if (Array.isArray(a.skills) && a.skills.length) parts.push("skills " + a.skills.join(", "));
  if (a.role) parts.push("role " + a.role);
  if (a.loyalty != null) parts.push("loyalty " + a.loyalty);
  if (Array.isArray(a.commands) && a.commands.length) parts.push("commands " + a.commands.join(", "));
  if (Array.isArray(a.group_size) && a.group_size.length) parts.push("group " + a.group_size.join("-"));
  const desc = a.description ? String(a.description).trim() : "";
  const text = a.text || clip(parts.join("; ") + (desc ? ". " + desc : "."));
  const tags = ["content:monster", "monster_name:" + slug(name)];
  if (tier) tags.push("tier:" + slug(tier));
  if (a.ai_type) tags.push("ai:" + slug(a.ai_type));
  if (a.monster_kind) tags.push("monster_kind:" + slug(a.monster_kind));
  if (a.depth != null) tags.push("depth:" + a.depth);
  if (a.source) tags.push("source:" + slug(a.source));
  tags.push(...(Array.isArray(a.tags) ? a.tags : []));
  const meta = {
    title: name,
    content: "monster",
    tier: tier || null,
    hp: a.hp != null ? a.hp : null,
    power: a.power != null ? a.power : null,
    defense: a.defense != null ? a.defense : null,
    speed: a.speed != null ? a.speed : null,
    skills: Array.isArray(a.skills) ? a.skills : [],
    ai_type: a.ai_type || null,
    role: a.role || null,
    loyalty: a.loyalty != null ? a.loyalty : null,
    commands: Array.isArray(a.commands) ? a.commands : [],
    group_size: Array.isArray(a.group_size) ? a.group_size : null,
    description: desc,
    source: a.source || SOURCE,
    ...(a.depth != null ? { depth: a.depth } : {}),
    ...(a.meta && typeof a.meta === "object" ? a.meta : {}),
  };
  const edges = [
    { rel: "is_a", dst: "concept:content:monster" },
    { rel: "about", dst: "concept:system:combat" },
  ];
  if (a.depth != null) edges.push({ rel: "in_depth", dst: "level:" + a.depth });
  for (const e of Array.isArray(a.edges) ? a.edges : []) edges.push(e);
  return { kind: "monster", key, text, tags, meta, edges, files: a.files, data_ref: a.data_ref, model: a.model };
}

function levelSpec(input) {
  const a = input || {};
  const depth = a.depth != null ? parseInt(a.depth, 10) : NaN;
  if (!Number.isFinite(depth)) throw new Error("depth is required");
  const branch = String(a.branch || "main").trim().toLowerCase();
  const key = String(a.key || ("level:" + depth));
  const name = String(a.name || a.title || ("Depth " + depth + " (" + branch + ")")).trim();
  const parts = [];
  parts.push("Depth " + depth + " (" + branch + ")");
  if (a.monster_theme) parts.push(a.monster_theme + " theme");
  if (Array.isArray(a.power_band) && a.power_band.length === 2) parts.push("monster power band " + a.power_band[0] + "-" + a.power_band[1]);
  if (Array.isArray(a.defense_band) && a.defense_band.length === 2) parts.push("defense band " + a.defense_band[0] + "-" + a.defense_band[1]);
  if (a.tier_mix && typeof a.tier_mix === "object") {
    const tm = ["minion", "soldier", "elite", "boss"].filter((k) => a.tier_mix[k] != null)
      .map((k) => a.tier_mix[k] + " " + k).join(", ");
    if (tm) parts.push("tier mix " + tm);
  }
  if (a.stone_depth) parts.push("ward-stone den");
  if (a.tile_set) parts.push("tile set " + a.tile_set);
  if (Array.isArray(a.hazards) && a.hazards.length) parts.push("hazards " + a.hazards.join(", "));
  const desc = a.description ? String(a.description).trim() : "";
  const text = a.text || clip(parts.join("; ") + (desc ? ". " + desc : "."));
  const tags = ["content:level", "depth:" + depth, "branch:" + slug(branch)];
  if (a.monster_theme) tags.push("theme:" + slug(a.monster_theme));
  if (a.stone_depth) tags.push("stone:yes");
  if (a.source) tags.push("source:" + slug(a.source));
  tags.push(...(Array.isArray(a.tags) ? a.tags : []));
  const meta = {
    title: name,
    content: "level",
    depth,
    branch,
    branches: Array.isArray(a.branches) ? a.branches : [branch],
    monster_theme: a.monster_theme || null,
    power_band: Array.isArray(a.power_band) ? a.power_band : null,
    defense_band: Array.isArray(a.defense_band) ? a.defense_band : null,
    tier_mix: a.tier_mix && typeof a.tier_mix === "object" ? a.tier_mix : null,
    stone_depth: !!a.stone_depth,
    tile_set: a.tile_set || null,
    hazards: Array.isArray(a.hazards) ? a.hazards : [],
    room_types: Array.isArray(a.room_types) ? a.room_types : [],
    description: desc,
    source: a.source || SOURCE,
    ...(a.meta && typeof a.meta === "object" ? a.meta : {}),
  };
  const edges = [
    { rel: "is_a", dst: "concept:content:level" },
    { rel: "about", dst: "concept:system:map-dungeon" },
    { rel: "about", dst: "concept:system:difficulty-balance" },
  ];
  if (a.branch && a.branch !== "main") edges.push({ rel: "in_branch", dst: "area:" + branch });
  return { kind: a.kind || "level", key, text, tags, meta, edges, files: a.files, data_ref: a.data_ref, model: a.model };
}

function areaSpec(input) {
  const a = input || {};
  const name = String(a.name || a.title || "").trim();
  if (!name) throw new Error("name is required");
  const key = String(a.key || ("area:" + slug(name)));
  const desc = a.description ? String(a.description).trim() : "";
  const text = a.text || clip(name + (desc ? ": " + desc : "."));
  const tags = ["content:area"];
  if (a.area_type) tags.push("area_type:" + slug(a.area_type));
  if (a.depth != null) tags.push("depth:" + a.depth);
  if (a.source) tags.push("source:" + slug(a.source));
  tags.push(...(Array.isArray(a.tags) ? a.tags : []));
  const meta = {
    title: name,
    content: "area",
    area_type: a.area_type || null,
    depth: a.depth != null ? a.depth : null,
    depths: Array.isArray(a.depths) ? a.depths : null,
    description: desc,
    features: Array.isArray(a.features) ? a.features : [],
    source: a.source || SOURCE,
    ...(a.meta && typeof a.meta === "object" ? a.meta : {}),
  };
  const edges = [{ rel: "is_a", dst: "concept:content:area" }];
  if (a.depth != null) edges.push({ rel: "in_depth", dst: "level:" + a.depth });
  for (const d of Array.isArray(a.depths) ? a.depths : []) {
    if (Number.isFinite(Number(d))) edges.push({ rel: "appears_at", dst: "level:" + Number(d) });
  }
  return { kind: "area", key, text, tags, meta, edges, files: a.files, data_ref: a.data_ref, model: a.model };
}

function ruleSpec(input) {
  const a = input || {};
  const name = String(a.name || a.title || "").trim();
  if (!name) throw new Error("name is required");
  const key = String(a.key || ("rule:" + slug(name)));
  const text = a.text || clip(name + ": " + (a.description || ""));
  const tags = [
    "content:rule",
    ...(a.scope ? ["rule_scope:" + slug(a.scope)] : []),
    ...(Array.isArray(a.tags) ? a.tags : []),
  ];
  if (a.source) tags.push("source:" + slug(a.source));
  const meta = {
    title: name,
    content: "rule",
    description: a.description || "",
    scope: a.scope || null,
    rule: a.rule || null,
    source: a.source || SOURCE,
    ...(a.meta && typeof a.meta === "object" ? a.meta : {}),
  };
  const edges = [{ rel: "is_a", dst: "concept:content:rule" }];
  for (const dst of Array.isArray(a.about) ? a.about : []) edges.push({ rel: "about", dst });
  for (const e of Array.isArray(a.edges) ? a.edges : []) edges.push(e);
  return { kind: "rule", key, text, tags, meta, edges, files: a.files, data_ref: a.data_ref, model: a.model };
}

function knobSpec(input) {
  const a = input || {};
  const name = String(a.name || "").trim();
  if (!name) throw new Error("name is required");
  const key = String(a.key || ("knob:" + slug(name)));
  const kind = String(a.knob_kind || "config");
  const range = (a.minimum != null && a.maximum != null)
    ? " range " + a.minimum + ".." + a.maximum : "";
  const current = a.current !== undefined ? " current " + JSON.stringify(a.current) : "";
  const text = a.text || clip(
    "Knob " + name + " (" + kind + ", " + (a.section || "config") + "." + (a.config_key || name) + ")" +
    range + current + ". " + (a.description || "")
  );
  const tags = ["knob", "knob_kind:" + slug(kind)];
  if (a.section) tags.push("config_section:" + slug(a.section));
  tags.push(...(Array.isArray(a.tags) ? a.tags : []));
  const meta = {
    title: name,
    content: "knob",
    name,
    knob_kind: kind,
    section: a.section || null,
    config_key: a.config_key || null,
    value_kind: a.value_kind || null,
    minimum: a.minimum != null ? a.minimum : null,
    maximum: a.maximum != null ? a.maximum : null,
    default: a.default != null ? a.default : null,
    current: a.current !== undefined ? a.current : null,
    description: a.description || "",
    exposed_to_llm: !!a.exposed_to_llm,
    reader: a.reader || null,
    source: a.source || SOURCE,
    ...(a.meta && typeof a.meta === "object" ? a.meta : {}),
  };
  const edges = [{ rel: "is_a", dst: "concept:content:knob" }];
  for (const dst of Array.isArray(a.about) ? a.about : []) edges.push({ rel: "about", dst });
  return { kind: "knob", key, text, tags, meta, edges, files: a.files, data_ref: a.data_ref, model: a.model };
}

function monsterConceptSpec(input) {
  const a = input || {};
  const ctype = String(a.concept_type || "concept").trim().toLowerCase();
  const value = String(a.value || "").trim();
  if (!value) throw new Error("value is required");
  const key = String(a.key || ("monster-concept:" + slug(ctype) + ":" + slug(value)));
  const parts = [ctype.replace("_", " ") + ": " + value];
  if (a.description) parts.push(String(a.description).trim());
  if (Array.isArray(a.actions) && a.actions.length) parts.push("actions: " + a.actions.join(", "));
  if (Array.isArray(a.conditions) && a.conditions.length) parts.push("conditions: " + a.conditions.join(", "));
  const text = a.text || clip(parts.join(". "));
  const tags = ["monster-concept", "concept_type:" + slug(ctype), "concept_value:" + slug(value)];
  tags.push(...(Array.isArray(a.tags) ? a.tags : []));
  const meta = {
    title: ctype + ": " + value,
    content: "monster-concept",
    concept_type: ctype,
    value,
    description: a.description || "",
    actions: Array.isArray(a.actions) ? a.actions : [],
    conditions: Array.isArray(a.conditions) ? a.conditions : [],
    source: a.source || SOURCE,
    ...(a.meta && typeof a.meta === "object" ? a.meta : {}),
  };
  const edges = [
    { rel: "is_a", dst: "concept:content:monster-concept" },
    { rel: "about", dst: "concept:content:monster" },
    { rel: "about", dst: (ctype === "behavior" || ctype === "ai_type") ? "concept:system:ai-agents" : "concept:system:combat" },
  ];
  return { kind: "monster-concept", key, text, tags, meta, edges, files: a.files, data_ref: a.data_ref, model: a.model };
}

function playtestSpec(input) {
  const a = input || {};
  const outcome = String(a.outcome || a.status || "ended").trim().toLowerCase();
  const depth = a.depth != null ? parseInt(a.depth, 10) : (a.end_depth != null ? parseInt(a.end_depth, 10) : null);
  const seed = a.seed != null ? String(a.seed) : null;
  const policy = String(a.policy || "SmartExploration").trim();
  const batch = a.batch ? String(a.batch).trim() : "";
  const key = String(a.key || ("playtest:" + (batch ? slug(batch) + ":" : "") + (seed || slug(a.text || Date.now()))));
  const parts = [];
  parts.push("Playtest" + (seed ? " seed " + seed : "") + " (" + policy + ") " + outcome);
  if (depth != null) parts.push("at depth " + depth);
  if (a.turns != null) parts.push("after " + a.turns + " turns");
  if (a.kills != null) parts.push(a.kills + " kills");
  if (a.level != null) parts.push("level " + a.level);
  if (a.power != null) parts.push("power " + a.power);
  if (a.max_hp != null) parts.push("max HP " + a.max_hp);
  if (a.death_cause) parts.push("death cause: " + a.death_cause);
  const dc = a.design_checks && typeof a.design_checks === "object" ? a.design_checks : null;
  const dcs = dc && dc.summary && typeof dc.summary === "object" ? dc.summary : null;
  let checkText = "";
  if (dcs) {
    const fp = dcs.floor_plan || {};
    const th = dcs.theme || {};
    const mp = dcs.map || {};
    const ro = dcs.roster || {};
    checkText = "Design checks (" + (dcs.floors_checked || 0) + " floors): " +
      "floor plan ok " + (fp.strategy_valid || 0) + "/" + (fp.checked || 0) +
      ", knobs clamped " + (fp.knobs_clamped || 0) + ", dropped " + (fp.knobs_dropped || 0) +
      "; theme kept " + (th.monster_theme_valid || 0) + "/" + (th.checked || 0) +
      "; map accepted " + (mp.first_valid || 0) + ", repaired " + (mp.repaired || 0) +
      ", rejected " + (mp.rejected || 0) +
      "; roster llm " + (ro.llm || 0) + "/" + (ro.checked || 0) + ".";
  }
  const notes = a.notes || a.text || "";
  const text = clip(parts.join(", ") + (checkText ? ". " + checkText : "") + (notes ? ". " + notes : "."));
  const tags = ["content:playtest", "playtest:run", "result:" + slug(outcome), "policy:" + slug(policy)];
  if (depth != null) tags.push("depth:" + depth);
  if (batch) tags.push("batch:" + slug(batch));
  if (a.source) tags.push("source:" + slug(a.source));
  tags.push(...(Array.isArray(a.tags) ? a.tags : []));
  let killedBy = a.killed_by ? String(a.killed_by).trim() : "";
  if (!killedBy && a.death_cause) {
    const m = /killed by (.+?)(?: at depth\b|$)/i.exec(String(a.death_cause));
    if (m) killedBy = m[1].trim();
  }
  const meta = {
    title: "Playtest " + (seed || key),
    content: "playtest",
    seed,
    policy,
    outcome,
    start_depth: a.start_depth != null ? a.start_depth : null,
    depth,
    turns: a.turns != null ? a.turns : null,
    kills: a.kills != null ? a.kills : null,
    level: a.level != null ? a.level : null,
    power: a.power != null ? a.power : null,
    max_hp: a.max_hp != null ? a.max_hp : null,
    death_cause: a.death_cause || null,
    killed_by: killedBy || null,
    batch: batch || null,
    llm: a.llm != null ? !!a.llm : null,
    design_checks: dc,
    source: a.source || SOURCE,
    notes: notes || "",
    ...(a.meta && typeof a.meta === "object" ? a.meta : {}),
  };
  const edges = [
    { rel: "is_a", dst: "concept:content:playtest" },
    { rel: "about", dst: "concept:system:playtest" },
    { rel: "about", dst: "concept:system:difficulty-balance" },
    { rel: "part_of", dst: "step:playtest" },
  ];
  if (depth != null) edges.push({ rel: "in_depth", dst: "level:" + depth });
  if (killedBy) {
    // Bare slug resolves through the monster_name:<slug> tag (canonical or cache monster).
    edges.push({ rel: "killed_by", dst: killedBy.includes(":") ? killedBy : slug(killedBy) });
  }
  for (const ref of Array.isArray(a.verifies) ? a.verifies : []) {
    edges.push({ rel: "verifies", dst: ref });
  }
  return { kind: "playtest-run", key, text, tags, meta, edges, files: a.files, data_ref: a.data_ref, model: a.model };
}

// Record one playtest run node.
function recordPlaytest(input) {
  const spec = playtestSpec(input);
  return upsertContent(spec);
}

// Record one observation note linked to content nodes (the playtest notebook).
function recordObservation(input) {
  const a = input || {};
  const text = String(a.text || "").trim();
  if (!text) throw new Error("text is required");
  const allowed = ["observation", "hypothesis", "risk", "decision", "lesson", "note"];
  const kind = allowed.includes(String(a.kind || "").toLowerCase()) ? String(a.kind).toLowerCase() : "observation";
  const unresolved = [];
  const edges = [];
  for (const ref of Array.isArray(a.about) ? a.about : []) {
    const dst = resolveRef(ref);
    if (!dst) { unresolved.push(String(ref)); continue; }
    edges.push({ rel: "about", dst });
  }
  const tags = uniq(["playtest:note", ...(Array.isArray(a.tags) ? a.tags : [])]);
  const meta = {
    ...(a.meta && typeof a.meta === "object" ? a.meta : {}),
    edges,
  };
  const withGraph = nodesDb.attachGraphEdges(meta, { text, meta, tags });
  const sysTags = nodesDb.inferSystemTags({ text, meta: withGraph, tags });
  const rec = store.appendNote(PROJECT, {
    kind,
    text,
    files: a.files,
    data_ref: a.data_ref,
    tags: uniq([...tags, ...sysTags]),
    meta: withGraph,
    model: a.model,
  });
  return { rec, unresolved };
}

module.exports = {
  PROJECT,
  MODEL,
  SOURCE,
  slug,
  hash6,
  clip,
  findByKey,
  resolveRef,
  upsertContent,
  itemSpec,
  monsterSpec,
  levelSpec,
  areaSpec,
  ruleSpec,
  knobSpec,
  monsterConceptSpec,
  playtestSpec,
  recordPlaytest,
  recordObservation,
};
