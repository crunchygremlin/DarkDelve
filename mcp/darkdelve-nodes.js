#!/usr/bin/env node
// darkdelve-nodes.js — read-only node query helper for the DarkDelve MCP.
// DarkDelve code (not part of the copied Mosan store). It opens the DarkDelve
// Mosan database read-only and runs SELECT queries. Project is fixed to
// "darkdelve". The database path comes from the copied Mosan store
// (MOSAN_ROOT if set, else <DarkDelve repo>/.mosan/mosan.db).
"use strict";

const fs = require("fs");
const store = require("./mosan/store.js");
const taxonomy = require("./taxonomy.js");

const PROJECT = "darkdelve";

function slug() { return store.slugOf(PROJECT); }

function openDb() {
  if (!fs.existsSync(store.dbPath())) return null;
  const { DatabaseSync } = require("node:sqlite");
  const d = new DatabaseSync(store.dbPath());
  d.exec("PRAGMA busy_timeout = 5000");
  return d;
}

function parseBody(row) {
  let b = {};
  try { b = JSON.parse(row.body || "{}"); } catch { b = {}; }
  if (row.model && !b.model) b.model = row.model;
  return b;
}

function shape(row) {
  const b = parseBody(row);
  const meta = b.meta && typeof b.meta === "object" ? b.meta : null;
  return {
    id: row.id,
    kind: row.kind,
    title: (meta && (meta.title || meta.heading)) || null,
    heading: (meta && meta.heading) || null,
    text: row.text || "",
    concept: (meta && meta.concept) || null,
    tags: Array.isArray(b.tags) ? b.tags : [],
    files: Array.isArray(b.files) ? b.files : [],
    model: row.model || b.model || null,
    meta,
  };
}

// Edges out and in for one node (file: targets skipped).
function linksFor(d, s, id, cap) {
  const limit = Math.min(Math.max(parseInt(cap || 12, 10) || 12, 1), 50);
  const out = [];
  const inc = [];
  for (const r of d.prepare("SELECT rel, dst FROM edges WHERE project=? AND src=? ORDER BY rel, dst").all(s, id)) {
    if (String(r.dst).indexOf("file:") === 0) continue;
    if (out.length < limit) out.push({ rel: r.rel, dst: r.dst });
  }
  for (const r of d.prepare("SELECT rel, src FROM edges WHERE project=? AND dst=? ORDER BY rel, src").all(s, id)) {
    if (String(r.src).indexOf("file:") === 0) continue;
    if (inc.length < limit) inc.push({ rel: r.rel, src: r.src });
  }
  return { out, in: inc };
}

function nodeLinks(id, cap) {
  const d = openDb();
  if (!d) return { out: [], in: [] };
  try { return linksFor(d, slug(), String(id), cap); } finally { d.close(); }
}

// Step slug for a step name: "sign off" -> "sign-off".
function stepSlug(name) {
  return String(name == null ? "" : name).trim().toLowerCase()
    .replace(/^step:/, "")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

// Step node for a step name or node id: node tagged step:<slug>, newest first.
function findStepNode(name) {
  const raw = String(name == null ? "" : name).trim();
  if (!raw) return null;
  const d = openDb();
  if (!d) return null;
  try {
    const s = slug();
    if (raw.indexOf("n_") === 0) {
      const r = d.prepare("SELECT * FROM nodes WHERE project=? AND id=?").get(s, raw);
      return r ? shape(r) : null;
    }
    const tag = "step:" + stepSlug(raw);
    const r = d.prepare(
      "SELECT n.* FROM nodes n JOIN tags t ON t.project=n.project AND t.node_id=n.id " +
      "WHERE n.project=? AND t.tag=? ORDER BY n.seq DESC LIMIT 1"
    ).get(s, tag);
    return r ? shape(r) : null;
  } finally { d.close(); }
}

function stats() {
  const d = openDb();
  if (!d) return { db: store.dbPath(), nodes: 0, edges: 0, tags: 0, exists: false };
  try {
    const s = slug();
    const n = d.prepare("SELECT COUNT(*) AS c FROM nodes WHERE project=?").get(s).c;
    const e = d.prepare("SELECT COUNT(*) AS c FROM edges WHERE project=?").get(s).c;
    const t = d.prepare("SELECT COUNT(*) AS c FROM tags WHERE project=?").get(s).c;
    const kinds = d.prepare("SELECT kind, COUNT(*) AS c FROM nodes WHERE project=? GROUP BY kind ORDER BY c DESC").all(s);
    return { db: store.dbPath(), nodes: n, edges: e, tags: t, kinds, exists: true };
  } finally { d.close(); }
}

function schema() {
  const d = openDb();
  const empty = { db: store.dbPath(), kinds: [], tags: [], concepts: [], systems: taxonomy.systemSlugs(), files: [] };
  if (!d) return empty;
  try {
    const s = slug();
    const kinds = d.prepare("SELECT DISTINCT kind FROM nodes WHERE project=? AND kind IS NOT NULL AND kind!='' ORDER BY kind").all(s).map((r) => r.kind);
    const tags = d.prepare("SELECT DISTINCT tag FROM tags WHERE project=? ORDER BY tag").all(s).map((r) => r.tag);
    const concepts = d.prepare("SELECT DISTINCT dst FROM edges WHERE project=? AND dst LIKE 'concept:%' ORDER BY dst").all(s).map((r) => r.dst);
    const files = d.prepare("SELECT DISTINCT json_extract(body,'$.meta.path') AS p FROM nodes WHERE project=? AND json_extract(body,'$.meta.path') IS NOT NULL ORDER BY p").all(s).map((r) => r.p).filter(Boolean);
    return { db: store.dbPath(), kinds, tags, concepts, systems: taxonomy.systemSlugs(), files };
  } finally { d.close(); }
}

function schemaText() {
  const sc = schema();
  const sysConcepts = sc.concepts.filter((c) => c.indexOf("concept:system:") === 0).map((c) => c.slice("concept:system:".length));
  const other = sc.concepts.filter((c) => c.indexOf("concept:system:") !== 0);
  const lines = [
    "schema (live, from darkdelve DB):",
    "kinds: " + (sc.kinds.length ? sc.kinds.join(", ") : "(none)"),
    "systems: " + (sysConcepts.length ? sysConcepts.join(", ") : "(none)"),
    "concepts: " + (other.length ? other.join(", ") : "(none)"),
    "files: " + sc.files.length + " file(s)",
    "tags: " + sc.tags.length + " tag(s)",
  ];
  return lines.join("\n");
}

function resolveFile(sc, raw) {
  const rel = String(raw || "").replace(/\\/g, "/").replace(/^\.\//, "");
  if (!rel) return null;
  if (sc.files.includes(rel)) return rel;
  const hits = sc.files.filter((f) => f.endsWith("/" + rel));
  return hits.length === 1 ? hits[0] : rel;
}

function like(s) {
  return "%" + String(s).toLowerCase().replace(/[%_\\]/g, "\\$&") + "%";
}

// filters: kind, tag, concept (edges dst), contains (text), file (meta.path or
// file: edge), id, related_to, depth. All reads are SELECT only.
function queryNodes(f) {
  f = f || {};
  const limit = Math.min(Math.max(parseInt(f.limit || 10, 10) || 10, 1), 50);
  const d = openDb();
  if (!d) return { db: store.dbPath(), total: 0, nodes: [] };
  try {
    const s = slug();
    const sc = schema();
    const where = ["n.project=?"];
    const params = [s];
    if (f.id) { where.push("n.id=?"); params.push(String(f.id)); }
    if (f.kind) { where.push("n.kind=?"); params.push(String(f.kind)); }
    if (f.contains) {
      where.push("lower(n.text) LIKE ? ESCAPE '\\'");
      params.push(like(f.contains));
    }
    if (f.tag) {
      where.push("EXISTS (SELECT 1 FROM tags t WHERE t.project=n.project AND t.node_id=n.id AND t.tag=?)");
      params.push(String(f.tag));
    }
    if (f.concept) {
      where.push("EXISTS (SELECT 1 FROM edges e WHERE e.project=n.project AND e.src=n.id AND e.dst=?)");
      params.push(String(f.concept));
    }
    if (f.file) {
      const rel = resolveFile(sc, f.file);
      where.push("(EXISTS (SELECT 1 FROM edges e2 WHERE e2.project=n.project AND e2.src=n.id AND e2.rel IN ('file','in_file') AND e2.dst=?) OR json_extract(n.body,'$.meta.path')=?)");
      params.push("file:" + rel, rel);
    }
    if (f.related_to) {
      const rel = relatedNodes({ to: f.related_to, depth: f.depth, limit: 50 });
      if (!rel.nodes.length) return { db: store.dbPath(), total: 0, nodes: [] };
      where.push("n.id IN (" + rel.nodes.map(() => "?").join(",") + ")");
      params.push(...rel.nodes.map((n) => n.id));
    }
    const sql = "SELECT n.* FROM nodes n WHERE " + where.join(" AND ") + " ORDER BY n.seq DESC LIMIT ?";
    params.push(limit);
    const rows = d.prepare(sql).all(...params);
    const nodes = rows.map((row) => {
      const n = shape(row);
      n.links = linksFor(d, s, n.id, 12);
      return n;
    });
    return { db: store.dbPath(), total: nodes.length, nodes };
  } finally { d.close(); }
}

// Walk the graph: nodes linked to target (node id or concept:*) in any
// direction. depth=2 also expands the neighbors' other links.
function relatedNodes(f) {
  f = f || {};
  const target = String(f.to || "").trim();
  const depth = Math.min(Math.max(parseInt(f.depth || 1, 10) || 1, 1), 2);
  const limit = Math.min(Math.max(parseInt(f.limit || 20, 10) || 20, 1), 50);
  const d = openDb();
  if (!d || !target) return { db: store.dbPath(), target, nodes: [], total: 0 };
  try {
    const s = slug();
    const seen = new Set([target]);
    let frontier = [target];
    const found = new Map();
    for (let dist = 1; dist <= depth; dist++) {
      const next = [];
      for (const cur of frontier) {
        const rows = d.prepare("SELECT src, rel, dst FROM edges WHERE project=? AND (src=? OR dst=?)").all(s, cur, cur);
        for (const r of rows) {
          const other = r.src === cur ? r.dst : r.src;
          if (!other || other.indexOf("file:") === 0) continue;
          if (seen.has(other)) continue;
          seen.add(other);
          next.push(other);
          if (other.indexOf("concept:") === 0) continue;
          let rec = found.get(other);
          if (!rec) { rec = { id: other, dist, rels: new Set() }; found.set(other, rec); }
          if (rec.rels.size < 8) rec.rels.add(r.rel);
        }
      }
      frontier = next;
      if (!frontier.length) break;
    }
    const ids = [...found.keys()];
    if (!ids.length) return { db: store.dbPath(), target, nodes: [], total: 0 };
    const rows = d.prepare("SELECT * FROM nodes WHERE project=? AND id IN (" + ids.map(() => "?").join(",") + ")").all(s, ...ids);
    const byId = new Map(rows.map((r) => [r.id, r]));
    const out = [];
    for (const rec of found.values()) {
      const row = byId.get(rec.id);
      if (!row) continue;
      const n = shape(row);
      n.dist = rec.dist;
      n.rels = [...rec.rels];
      out.push(n);
    }
    out.sort((a, b) => a.dist - b.dist);
    return { db: store.dbPath(), target, nodes: out.slice(0, limit), total: out.length };
  } finally { d.close(); }
}

// Resolve a topic name to one or more system slugs.
function resolveTopics(topic) {
  const q = stepSlug(topic);
  if (!q) return [];
  const known = taxonomy.systemSlugs();
  const hits = known.filter((x) => x === q || x.includes(q) || q.includes(x));
  return hits.length ? hits : [];
}

// Everything linked or tagged to a DarkDelve system concept.
function topicNodes(f) {
  f = f || {};
  const topic = String(f.topic || "").trim();
  const limit = Math.min(Math.max(parseInt(f.limit || 15, 10) || 15, 1), 50);
  const matched = resolveTopics(topic);
  const known = taxonomy.systemSlugs();
  if (!matched.length) return { db: store.dbPath(), topic, matched: [], known, total: 0, nodes: [] };
  const d = openDb();
  if (!d) return { db: store.dbPath(), topic, matched, known, total: 0, nodes: [] };
  try {
    const s = slug();
    const tags = matched.map((m) => "system:" + m);
    const concepts = matched.map((m) => "concept:system:" + m);
    const tagPh = tags.map(() => "?").join(",");
    const conPh = concepts.map(() => "?").join(",");
    const where = [
      "n.project=?",
      "(EXISTS (SELECT 1 FROM tags t WHERE t.project=n.project AND t.node_id=n.id AND t.tag IN (" + tagPh + ")) " +
      "OR EXISTS (SELECT 1 FROM edges e WHERE e.project=n.project AND e.src=n.id AND e.dst IN (" + conPh + ")))",
    ];
    const params = [s, ...tags, ...concepts];
    if (f.kind) { where.push("n.kind=?"); params.push(String(f.kind)); }
    const rows = d.prepare(
      "SELECT n.* FROM nodes n WHERE " + where.join(" AND ") + " ORDER BY n.seq DESC"
    ).all(...params);
    const rank = { gotcha: 0, rule: 1, procedure: 2, "roo-mode": 3, command: 4, query: 5, decision: 6, result: 7, question: 8, "playtest-run": 9, item: 10, monster: 10, level: 10, "level-theme": 11, area: 10, "table-row": 12, note: 13, "doc-map": 14, "table-intro": 15, code: 16, "resource-file-graph": 17 };
    const nodes = rows.map((row) => {
      const n = shape(row);
      n.links = linksFor(d, s, n.id, 8);
      return n;
    }).sort((a, b) => (rank[a.kind] == null ? 50 : rank[a.kind]) - (rank[b.kind] == null ? 50 : rank[b.kind]));
    return { db: store.dbPath(), topic, matched, known, total: nodes.length, nodes: nodes.slice(0, limit) };
  } finally { d.close(); }
}

// Report filter values that do not exist in the DB (for no-match help).
function missingFilters(f) {
  f = f || {};
  const sc = schema();
  const miss = [];
  if (f.kind && !sc.kinds.includes(String(f.kind))) miss.push("kind=" + f.kind);
  if (f.tag && !sc.tags.includes(String(f.tag))) miss.push("tag=" + f.tag);
  if (f.concept && !sc.concepts.includes(String(f.concept))) miss.push("concept=" + f.concept);
  if (f.file) {
    const rel = resolveFile(sc, f.file);
    if (!sc.files.includes(rel)) miss.push("file=" + f.file);
    if (f.kind !== "mode-rule") {
      // Roo rule nodes are files too; they are in sc.files via meta.path,
      // so this block is only a guard for typos.
    }
  }
  return miss;
}

// ---- graph helpers for new notes/nodes -----------------------------------

// Concept edges inferred for a note/node from the DarkDelve system vocabulary.
function inferConceptEdges(rec) {
  rec = rec || {};
  const meta = rec.meta && typeof rec.meta === "object" ? rec.meta : {};
  const hay = [rec.text, meta.heading, meta.title, ...(Array.isArray(rec.tags) ? rec.tags : [])].join("\n");
  const systems = taxonomy.inferSystems(hay);
  return systems.map((s) => ({ rel: "about", dst: "concept:system:" + s }));
}

function attachGraphEdges(meta, rec) {
  const m = meta && typeof meta === "object" ? { ...meta } : {};
  const edges = Array.isArray(m.edges) ? m.edges.slice() : [];
  const seen = new Set(edges.map((e) => (e && e.rel) + "|" + (e && e.dst)));
  for (const e of inferConceptEdges(rec)) {
    const k = e.rel + "|" + e.dst;
    if (!seen.has(k)) { seen.add(k); edges.push(e); }
  }
  if (edges.length) m.edges = edges;
  return m;
}

function inferSystemTags(rec) {
  rec = rec || {};
  const meta = rec.meta && typeof rec.meta === "object" ? rec.meta : {};
  const hay = [rec.text, meta.heading, meta.title, ...(Array.isArray(rec.tags) ? rec.tags : [])].join("\n");
  return taxonomy.inferSystems(hay).map((s) => "system:" + s);
}

function compact(n, len) {
  const max = len || 240;
  return String(n.text || "").replace(/\s+/g, " ").slice(0, max);
}

module.exports = {
  PROJECT,
  slug,
  openDb,
  shape,
  linksFor,
  nodeLinks,
  stepSlug,
  findStepNode,
  stats,
  schema,
  schemaText,
  resolveFile,
  queryNodes,
  relatedNodes,
  resolveTopics,
  topicNodes,
  missingFilters,
  inferConceptEdges,
  attachGraphEdges,
  inferSystemTags,
  compact,
};
