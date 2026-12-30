#!/usr/bin/env node
// store.js — SQLite node/edge store for mosan (v0.19.0). No dependencies
// beyond Node's built-in node:sqlite (Node >= 22.5; this machine runs 26).
// Data lives in one database file under MOSAN_ROOT (default ~/Code/.mosan):
//   mosan.db (+ WAL files while open)
// Tables form a small node graph:
//   projects(slug PK, name, root, description, created, updated)
//   states(slug PK, body JSON, updated)
//   nodes(seq PK, id UNIQUE, project, type, kind, status, model, text,
//         body JSON, created, updated)   -- type: note|proposal|node
//         model = name of the model that made the node (null if unknown)
//   edges(project, src, rel, dst, UNIQUE(project,src,rel,dst))
//   tags(project, node_id, tag, PK(project,node_id,tag))
// Compatibility: the public API matches the old JSON store (see
// store_json.js, kept as fallback). Notes and proposals are nodes.
// Edges are built from evidence[], from_review, files[], data_ref.path,
// file names named in a proposal target, and ids mentioned in text.
// Reads run as SQL. Writes run in short BEGIN IMMEDIATE transactions
// with WAL mode and a busy timeout, so several Freebuff sessions on one
// machine can read freely and take turns writing. Every call uses the
// same on-disk database; there is no in-memory cache of records.

const fs = require("fs");
const path = require("path");
const os = require("os");
const crypto = require("crypto");

function dataRoot() {
  if (process.env.MOSAN_ROOT) return path.resolve(process.env.MOSAN_ROOT);
  // DarkDelve copy default: <DarkDelve repo>/.mosan (this file is mcp/mosan/store.js).
  return path.resolve(__dirname, "..", "..", ".mosan");
}
function now() { return new Date().toISOString(); }
function uid(prefix) {
  return `${prefix}_${Date.now().toString(36)}_${crypto.randomBytes(3).toString("hex")}`;
}
function slugOf(name) {
  return String(name || "").trim().toLowerCase()
    .replace(/[^a-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 80) || "default";
}
function ensureDir(p) { fs.mkdirSync(p, { recursive: true }); }
function sleepMs(ms) {
  try { Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms); }
  catch { const end = Date.now() + ms; while (Date.now() < end) { /* spin */ } }
}

// ---- engine pick: node:sqlite, else the legacy JSON store ----
let DatabaseSync = null;
try {
  ({ DatabaseSync } = require("node:sqlite"));
  const probe = new DatabaseSync(":memory:");
  probe.exec("CREATE TABLE t(x)");
  probe.close();
} catch (e) {
  DatabaseSync = null;
}
const ENGINE = DatabaseSync ? "sqlite" : "json-legacy";
if (!DatabaseSync) {
  console.error("[mosan-store] node:sqlite unavailable, falling back to legacy JSON store (store_json.js)");
}

// ================= SQLite engine =================
let db = null;
function dbPath() { return path.join(dataRoot(), "mosan.db"); }
function openDb() {
  if (db) return db;
  ensureDir(dataRoot());
  db = new DatabaseSync(dbPath());
  db.exec("PRAGMA journal_mode=WAL");
  db.exec("PRAGMA busy_timeout=5000");
  db.exec("PRAGMA foreign_keys=ON");
  db.exec(`CREATE TABLE IF NOT EXISTS projects (
    slug TEXT PRIMARY KEY, name TEXT, root TEXT, description TEXT,
    created TEXT, updated TEXT)`);
  db.exec(`CREATE TABLE IF NOT EXISTS states (
    slug TEXT PRIMARY KEY, body TEXT, updated TEXT)`);
  db.exec(`CREATE TABLE IF NOT EXISTS nodes (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT UNIQUE NOT NULL, project TEXT NOT NULL, type TEXT NOT NULL,
    kind TEXT, status TEXT, model TEXT, text TEXT, body TEXT,
    created TEXT, updated TEXT)`);
  db.exec(`CREATE INDEX IF NOT EXISTS idx_nodes_proj_type_seq
    ON nodes(project, type, seq DESC)`);
  db.exec(`CREATE INDEX IF NOT EXISTS idx_nodes_proj_status_seq
    ON nodes(project, status, seq DESC)`);
  // v0.19.0 migration: add the model column to a database made before it
  const nodeCols = db.prepare("PRAGMA table_info(nodes)").all().map((c) => c.name);
  if (!nodeCols.includes("model")) db.exec("ALTER TABLE nodes ADD COLUMN model TEXT");
  db.exec(`CREATE INDEX IF NOT EXISTS idx_nodes_proj_model
    ON nodes(project, model, seq DESC)`);
  db.exec(`CREATE TABLE IF NOT EXISTS edges (
    project TEXT NOT NULL, src TEXT NOT NULL, rel TEXT NOT NULL, dst TEXT NOT NULL,
    UNIQUE(project, src, rel, dst))`);
  db.exec(`CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(project, dst, rel)`);
  db.exec(`CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(project, src, rel)`);
  db.exec(`CREATE TABLE IF NOT EXISTS tags (
    project TEXT NOT NULL, node_id TEXT NOT NULL, tag TEXT NOT NULL,
    PRIMARY KEY(project, node_id, tag))`);
  db.exec(`CREATE INDEX IF NOT EXISTS idx_tags_tag ON tags(project, tag)`);
  return db;
}

function isBusy(e) {
  const m = String((e && e.message) || e || "");
  return /busy|locked/i.test(m);
}
function withTxn(fn) {
  const d = openDb();
  let lastErr = null;
  for (let attempt = 0; attempt < 60; attempt++) {
    try {
      d.exec("BEGIN IMMEDIATE");
      const r = fn(d);
      d.exec("COMMIT");
      return r;
    } catch (e) {
      lastErr = e;
      try { d.exec("ROLLBACK"); } catch { /* no txn */ }
      if (isBusy(e)) { sleepMs(Math.min(40 + attempt * 15, 300)); continue; }
      throw e;
    }
  }
  throw lastErr || new Error("database busy");
}

// ---- path normalisation for file edges (same file -> same node) ----
function lookupProjectRoot(projectSlug) {
  try {
    const reg = DatabaseSync ? getProject(projectSlug) : legacyStore().getProject(projectSlug);
    return reg && reg.root ? path.resolve(reg.root) : null;
  } catch { return null; }
}
function normFileRef(projectSlug, raw) {
  let s = String(raw || "").trim();
  if (!s) return null;
  let expanded = s;
  if (s === "~") expanded = os.homedir();
  else if (s.startsWith("~/")) expanded = path.join(os.homedir(), s.slice(2));
  if (path.isAbsolute(expanded)) {
    const root = lookupProjectRoot(projectSlug);
    if (root && (expanded === root || expanded.startsWith(root + path.sep))) {
      return path.relative(root, expanded).split(path.sep).join("/");
    }
    return expanded.split(path.sep).join("/");
  }
  let rel = s.split("\\").join("/");
  while (rel.startsWith("./")) rel = rel.slice(2);
  return rel;
}
function fileEdgeDst(projectSlug, raw) {
  const n = normFileRef(projectSlug, raw);
  return n ? "file:" + n : null;
}
function mentionedIds(text, selfId) {
  const out = new Set();
  for (const m of String(text || "").match(/[np]_[a-z0-9_]+/g) || []) {
    if (m !== selfId) out.add(m);
  }
  return [...out];
}

function insertEdges(d, slug, rec, isProposal) {
  const add = (rel, dst) => {
    if (!dst) return;
    d.prepare("INSERT OR IGNORE INTO edges(project,src,rel,dst) VALUES (?,?,?,?)")
      .run(slug, rec.id, rel, String(dst));
  };
  for (const f of Array.isArray(rec.files) ? rec.files : []) add("file", fileEdgeDst(slug, f));
  if (rec.data_ref && typeof rec.data_ref === "object" && rec.data_ref.path) {
    add("data_ref", fileEdgeDst(slug, rec.data_ref.path));
  }
  if (isProposal) {
    for (const ev of Array.isArray(rec.evidence) ? rec.evidence : []) add("evidence", ev);
    if (rec.from_review) add("from_review", rec.from_review);
    const target = String(rec.target || "");
    for (const m of target.match(/[A-Za-z0-9_./-]+\.(md|txt|rst|py|js|ts|json|yaml|yml)/g) || []) {
      add("target_file", fileEdgeDst(slug, m));
    }
  }
  for (const mid of mentionedIds(rec.text, rec.id)) add("mentions", mid);
  if (isProposal) for (const mid of mentionedIds(rec.change, rec.id)) add("mentions", mid);
  const extra = rec.meta && Array.isArray(rec.meta.edges) ? rec.meta.edges : [];
  for (const e of extra) {
    if (e && e.rel && e.dst) add(String(e.rel), String(e.dst));
  }
}
function replaceEdges(d, slug, rec, isProposal) {
  d.prepare("DELETE FROM edges WHERE project=? AND src=?").run(slug, rec.id);
  insertEdges(d, slug, rec, isProposal);
}
function insertTags(d, slug, rec) {
  const st = d.prepare("INSERT OR IGNORE INTO tags(project,node_id,tag) VALUES (?,?,?)");
  for (const t of Array.isArray(rec.tags) ? rec.tags : []) {
    if (t) st.run(slug, rec.id, String(t));
  }
}
function replaceTags(d, slug, rec) {
  d.prepare("DELETE FROM tags WHERE project=? AND node_id=?").run(slug, rec.id);
  insertTags(d, slug, rec);
}
function touchProject(d, slug) {
  d.prepare("UPDATE projects SET updated=? WHERE slug=?").run(now(), slug);
}

function modelOf(src) {
  if (!src || typeof src !== "object") return null;
  let v = src.model;
  if (v == null && src.meta && typeof src.meta === "object") v = src.meta.model;
  if (typeof v !== "string") return null;
  v = v.trim().slice(0, 120);
  return v || null;
}
function bodyOf(row) {
  let b;
  try { b = JSON.parse(row.body || "{}"); } catch { return {}; }
  if (row.model && !b.model) b.model = row.model;
  return b;
}
function likePattern(s) {
  return "%" + String(s).toLowerCase().replace(/[%_\\]/g, "\\$&") + "%";
}

function ensureProject(name, meta = {}) {
  const slug = slugOf(name);
  const d = openDb();
  return withTxn((dd) => {
    const ex = dd.prepare("SELECT * FROM projects WHERE slug=?").get(slug);
    const ts = now();
    if (!ex) {
      dd.prepare("INSERT INTO projects(slug,name,root,description,created,updated) VALUES (?,?,?,?,?,?)")
        .run(slug, String(name || slug), meta.root || null, meta.description || null, ts, ts);
      const st = { project: slug, updated: ts, step: null, next: null, last_result: null, active_files: [], invariants: [], open_questions: [] };
      dd.prepare("INSERT OR IGNORE INTO states(slug,body,updated) VALUES (?,?,?)")
        .run(slug, JSON.stringify(st), ts);
    } else {
      const root = meta.root || ex.root || null;
      const desc = meta.description || ex.description || null;
      if (root !== ex.root || desc !== ex.description) {
        dd.prepare("UPDATE projects SET root=?, description=?, updated=? WHERE slug=?")
          .run(root, desc, ts, slug);
      }
      dd.prepare("INSERT OR IGNORE INTO states(slug,body,updated) VALUES (?,?,?)")
        .run(slug, JSON.stringify({ project: slug, updated: ts, step: null, next: null, last_result: null, active_files: [], invariants: [], open_questions: [] }), ts);
    }
    return rowToProject(dd.prepare("SELECT * FROM projects WHERE slug=?").get(slug));
  });
}
function rowToProject(r) {
  if (!r) return null;
  return { slug: r.slug, name: r.name, root: r.root, created: r.created, updated: r.updated, description: r.description };
}
function listProjects() {
  const d = openDb();
  return d.prepare("SELECT * FROM projects ORDER BY updated DESC").all().map(rowToProject);
}
function getProject(name) {
  const slug = slugOf(name);
  const d = openDb();
  return rowToProject(d.prepare("SELECT * FROM projects WHERE slug=?").get(slug)) || null;
}
function getState(name) {
  const slug = slugOf(name);
  ensureProject(name);
  const d = openDb();
  const r = d.prepare("SELECT body FROM states WHERE slug=?").get(slug);
  if (!r) return { project: slug, updated: null };
  return JSON.parse(r.body);
}
function patchState(name, patch) {
  const slug = slugOf(name);
  ensureProject(name);
  return withTxn((d) => {
    const r = d.prepare("SELECT body FROM states WHERE slug=?").get(slug);
    const cur = r ? JSON.parse(r.body) : { project: slug, active_files: [], invariants: [], open_questions: [] };
    // Plan mode state fields (mosan: p_mxzyjnso_7deb15); role calls (mosan: p_my005jtj_8358f0).
    const allowed = ["step", "next", "last_result", "active_files", "invariants", "open_questions", "goal", "blocked", "plan", "milestones", "playtest", "director", "tool_benefit", "tool_benefit_history"];
    for (const k of allowed) {
      if (Object.prototype.hasOwnProperty.call(patch, k)) cur[k] = patch[k];
    }
    if (patch.meta && typeof patch.meta === "object") {
      cur.meta = { ...(cur.meta || {}), ...patch.meta };
    }
    cur.updated = now();
    cur.project = slug;
    d.prepare("INSERT INTO states(slug,body,updated) VALUES (?,?,?) ON CONFLICT(slug) DO UPDATE SET body=excluded.body, updated=excluded.updated")
      .run(slug, JSON.stringify(cur), cur.updated);
    touchProject(d, slug);
    return cur;
  });
}

function noteRecord(slug, note, forced) {
  const rec = {
    id: (forced && forced.id) || uid("n"),
    ts: (forced && forced.ts) || now(),
    project: slug,
    kind: String(note.kind || "note").slice(0, 40),
    text: String(note.text || ""),
    files: Array.isArray(note.files) ? note.files.slice(0, 50).map(String) : [],
    data_ref: note.data_ref && typeof note.data_ref === "object" ? note.data_ref : (note.data_ref ? { ref: String(note.data_ref) } : null),
    tags: Array.isArray(note.tags) ? note.tags.slice(0, 30).map(String) : [],
    model: modelOf(note),
  };
  if (note.meta && typeof note.meta === "object") rec.meta = note.meta;
  return rec;
}
function appendNote(name, note) {
  const slug = slugOf(name);
  ensureProject(name);
  const rec = noteRecord(slug, note);
  withTxn((d) => {
    d.prepare("INSERT INTO nodes(id,project,type,kind,status,model,text,body,created,updated) VALUES (?,?,?,?,?,?,?,?,?,?)")
      .run(rec.id, slug, "note", rec.kind, null, rec.model, rec.text, JSON.stringify(rec), rec.ts, rec.ts);
    insertTags(d, slug, rec);
    insertEdges(d, slug, rec, false);
    touchProject(d, slug);
  });
  return rec;
}
function appendGenericNode(name, node) {
  const slug = slugOf(name);
  ensureProject(name);
  const rec = noteRecord(slug, node);
  withTxn((d) => {
    d.prepare("INSERT INTO nodes(id,project,type,kind,status,model,text,body,created,updated) VALUES (?,?,?,?,?,?,?,?,?,?)")
      .run(rec.id, slug, "node", rec.kind, null, rec.model, rec.text, JSON.stringify(rec), rec.ts, rec.ts);
    insertTags(d, slug, rec);
    insertEdges(d, slug, rec, false);
    touchProject(d, slug);
  });
  return rec;
}
function getNodeRecord(name, id) {
  const slug = slugOf(name);
  const d = openDb();
  const r = d.prepare("SELECT * FROM nodes WHERE project=? AND id=?").get(slug, id);
  return r ? bodyOf(r) : null;
}
function addEdge(name, src, rel, dst) {
  const slug = slugOf(name);
  ensureProject(name);
  return withTxn((d) => {
    const before = d.prepare("SELECT COUNT(*) AS c FROM edges WHERE project=? AND src=? AND rel=? AND dst=?")
      .get(slug, src, rel, dst).c;
    d.prepare("INSERT OR IGNORE INTO edges(project,src,rel,dst) VALUES (?,?,?,?)").run(slug, src, rel, dst);
    const after = d.prepare("SELECT COUNT(*) AS c FROM edges WHERE project=? AND src=? AND rel=? AND dst=?")
      .get(slug, src, rel, dst).c;
    touchProject(d, slug);
    return { project: slug, src, rel, dst, created: after > before };
  });
}
// Normalise an anchor: node id (n_/p_), concept:..., file:..., or a raw file
// path (normalised via fileEdgeDst when it looks like a path or exists in edges).
function normalizeAnchor(projectSlug, raw) {
  const s = String(raw == null ? "" : raw).trim();
  if (!s) return null;
  if (/^(?:n_|p_|file:|concept:)/.test(s)) return s;
  const looksLikePath = /[\\/]/.test(s) || s === "~" || /\.[A-Za-z0-9_-]{1,10}$/.test(s);
  const norm = fileEdgeDst(projectSlug, s);
  if (!norm) return s;
  if (looksLikePath) return norm;
  if (DatabaseSync) {
    try {
      const d = openDb();
      const hit = d.prepare("SELECT 1 AS ok FROM edges WHERE project=? AND (src=? OR dst=?) LIMIT 1")
        .get(slugOf(projectSlug), norm, norm);
      if (hit) return norm;
    } catch { /* keep raw value */ }
  }
  return s;
}

function relList(rel) {
  if (typeof rel === "string") return rel ? [rel] : [];
  if (Array.isArray(rel)) return [...new Set(rel.filter((r) => typeof r === "string" && r))];
  return [];
}

// Undirected, cycle-safe walk over edges up to depth hops (1..3, default 1).
// Returns { project, depth, starts, nodes: [{ id, hop }], edges: [{ src, rel, dst, hop, direction }] }.
// uses correlated rowid lookups so SQLite uses idx_edges_src and idx_edges_dst.
function traverseNeighbors(name, startIds, opts = {}) {
  const slug = slugOf(name);
  const d = openDb();
  const rawDepth = parseInt(opts.depth == null ? 1 : opts.depth, 10);
  const depth = Math.min(Math.max(Number.isFinite(rawDepth) ? rawDepth : 1, 1), 3);
  const rels = relList(opts.rel);
  const rawStarts = Array.isArray(startIds) ? startIds : (startIds == null ? [] : [startIds]);
  const starts = [];
  for (const raw of rawStarts) {
    const id = normalizeAnchor(slug, raw);
    if (id && !starts.includes(id)) starts.push(id);
  }
  const cappedStarts = starts.slice(0, 100);
  if (!cappedStarts.length) return { project: slug, depth, starts: [], nodes: [], edges: [] };
  const startSql = cappedStarts.map(() => "SELECT ? AS id").join(" UNION ALL ");
  const relSql = rels.length ? ` AND rel IN (${rels.map(() => "?").join(",")})` : "";
  const nextId = "CASE WHEN e.src = walk.node_id THEN e.dst ELSE e.src END";
  const sql = `WITH RECURSIVE
    starts(id) AS (${startSql}),
    walk(node_id, hop, visited, src, rel, dst, direction) AS (
      SELECT id, 0, '|' || id || '|', NULL, NULL, NULL, NULL FROM starts
      UNION ALL
      SELECT
        ${nextId},
        walk.hop + 1,
        walk.visited || ${nextId} || '|',
        e.src, e.rel, e.dst,
        CASE WHEN e.src = walk.node_id THEN 'outgoing' ELSE 'incoming' END
      FROM walk, edges e
      WHERE walk.hop < ?
        AND instr(walk.visited, '|' || ${nextId} || '|') = 0
        AND e.rowid IN (
          SELECT rowid FROM edges WHERE project=? AND src = walk.node_id${relSql}
          UNION ALL
          SELECT rowid FROM edges WHERE project=? AND dst = walk.node_id${relSql}
        )
    )
    SELECT node_id, hop, src, rel, dst, direction FROM walk WHERE hop > 0`;
  const params = [...cappedStarts, depth, slug, ...rels, slug, ...rels];
  const rows = d.prepare(sql).all(...params);
  const nodeHops = new Map();
  const edgeMap = new Map();
  for (const r of rows) {
    const hop = Number(r.hop);
    const prevHop = nodeHops.get(r.node_id);
    if (prevHop == null || hop < prevHop) nodeHops.set(r.node_id, hop);
    if (r.src != null) {
      const key = [r.src, r.rel, r.dst, r.direction].join("\u0000");
      const ex = edgeMap.get(key);
      if (!ex || hop < ex.hop) {
        edgeMap.set(key, { src: r.src, rel: r.rel, dst: r.dst, hop, direction: r.direction });
      }
    }
  }
  const nodes = [...nodeHops.entries()]
    .map(([id, hop]) => ({ id, hop }))
    .sort((a, b) => a.hop - b.hop || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  const edges = [...edgeMap.values()]
    .sort((a, b) => a.hop - b.hop
      || String(a.src).localeCompare(String(b.src))
      || String(a.rel).localeCompare(String(b.rel))
      || String(a.dst).localeCompare(String(b.dst))
      || String(a.direction).localeCompare(String(b.direction)));
  return { project: slug, depth, starts: cappedStarts, nodes, edges };
}

function getLinks(name, id, opts = {}) {
  const slug = slugOf(name);
  const d = openDb();
  const normId = normalizeAnchor(slug, id) || id;
  const rawDepth = parseInt(opts.depth == null ? 1 : opts.depth, 10);
  const depth = Math.min(Math.max(Number.isFinite(rawDepth) ? rawDepth : 1, 1), 3);
  const rels = relList(opts.rel);
  const relWhere = rels.length ? ` AND rel IN (${rels.map(() => "?").join(",")})` : "";
  const node = d.prepare("SELECT id,type,kind,status,model,created FROM nodes WHERE project=? AND id=?").get(slug, normId);
  const out = d.prepare(`SELECT rel,dst FROM edges WHERE project=? AND src=?${relWhere} ORDER BY rel,dst`).all(slug, normId, ...rels);
  const inc = d.prepare(`SELECT rel,src FROM edges WHERE project=? AND dst=?${relWhere} ORDER BY rel,src`).all(slug, normId, ...rels);
  const res = {
    id: normId,
    found: !!node,
    type: node ? node.type : null,
    kind: node ? node.kind : null,
    status: node ? node.status : null,
    model: node ? (node.model || null) : null,
    outgoing: out.map((e) => ({ rel: e.rel, dst: e.dst })),
    incoming: inc.map((e) => ({ rel: e.rel, src: e.src })),
  };
  if (depth > 1) {
    const trav = traverseNeighbors(slug, [normId], { depth, rel: rels.length ? rels : null });
    const hopMap = {};
    for (const n of trav.nodes) hopMap[n.id] = n.hop;
    let neighbors = [];
    if (Object.keys(hopMap).length) {
      const rows = d.prepare(
        `SELECT nodes.id AS id, nodes.type AS type, nodes.kind AS kind, nodes.status AS status, nodes.text AS text, nh.value AS hop
         FROM json_each(?) AS nh
         JOIN nodes ON nodes.id = nh.key
         WHERE nodes.project = ?
         ORDER BY CAST(nh.value AS INTEGER) ASC, nodes.seq DESC`
      ).all(JSON.stringify(hopMap), slug);
      neighbors = rows.map((r) => ({
        id: r.id,
        type: r.type,
        kind: r.kind != null ? r.kind : null,
        status: r.status != null ? r.status : null,
        text: r.text != null ? r.text : "",
        hop: Number(r.hop),
      }));
    }
    res.neighbors = neighbors;
    res.edges = trav.edges;
  }
  return res;
}

function readNotes(name, opts = {}) {
  const slug = slugOf(name);
  ensureProject(name);
  const d = openDb();
  const limit = Math.min(Math.max(parseInt(opts.limit || 20, 10) || 20, 1), 200);
  const offset = Math.max(parseInt(opts.offset || 0, 10) || 0, 0);
  const where = ["project=?"];
  const params = [slug];
  const validTypes = ["note", "node", "proposal", "all"];
  let typeMode = typeof opts.type === "string" && validTypes.includes(opts.type) ? opts.type : null;
  if (!typeMode) typeMode = opts.near_id ? "all" : "note";
  if (typeMode === "note") where.push("nodes.type='note'");
  else if (typeMode === "node") where.push("nodes.type='node'");
  else if (typeMode === "proposal") where.push("nodes.type='proposal'");
  else where.push("nodes.type IN ('note','node')");
  if (opts.id) { where.push("nodes.id=?"); params.push(opts.id); }
  if (opts.kind) {
    if (opts.kind === "review" || opts.kind === "survey") {
      where.push("nodes.kind IN ('review','survey')");
    } else { where.push("nodes.kind=?"); params.push(opts.kind); }
  }
  if (opts.tag) {
    if (opts.tag === "review" || opts.tag === "survey") {
      where.push("EXISTS (SELECT 1 FROM tags t WHERE t.project=nodes.project AND t.node_id=nodes.id AND t.tag IN ('review','survey'))");
    } else {
      where.push("EXISTS (SELECT 1 FROM tags t WHERE t.project=nodes.project AND t.node_id=nodes.id AND t.tag=?)");
      params.push(opts.tag);
    }
  }
  if (opts.contains) {
    const pat = likePattern(opts.contains);
    where.push("(lower(nodes.text) LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM edges e WHERE e.project=nodes.project AND e.src=nodes.id AND e.rel='file' AND lower(e.dst) LIKE ? ESCAPE '\\'))");
    params.push(pat, pat);
  }
  if (opts.since) { where.push("nodes.created>=?"); params.push(String(opts.since)); }
  if (opts.model) { where.push("nodes.model=?"); params.push(String(opts.model)); }
  let nearJoin = "";
  const joinParams = [];
  let orderBy = "nodes.seq DESC";
  let hasNear = false;
  const nearId = opts.near_id ? normalizeAnchor(slug, opts.near_id) : null;
  if (opts.near_id) {
    const rawDepth = parseInt(opts.depth == null ? 1 : opts.depth, 10);
    const nearDepth = Math.min(Math.max(Number.isFinite(rawDepth) ? rawDepth : 1, 1), 2);
    const trav = traverseNeighbors(slug, [nearId || opts.near_id], { depth: nearDepth });
    const hopMap = {};
    for (const n of trav.nodes) {
      if (n.id === nearId) continue;
      hopMap[n.id] = n.hop;
    }
    if (!Object.keys(hopMap).length) return { total: 0, offset, limit, notes: [] };
    hasNear = true;
    nearJoin = " JOIN json_each(?) AS nh ON nh.key = nodes.id";
    joinParams.push(JSON.stringify(hopMap));
    orderBy = "CAST(nh.value AS INTEGER) ASC, nodes.seq DESC";
  }
  const sqlWhere = where.join(" AND ");
  const allParams = [...joinParams, ...params];
  const total = d.prepare(`SELECT COUNT(*) AS c FROM nodes${nearJoin} WHERE ${sqlWhere}`).get(...allParams).c;
  const cols = hasNear ? "nodes.*, nh.value AS _hop" : "nodes.*";
  const rows = d.prepare(`SELECT ${cols} FROM nodes${nearJoin} WHERE ${sqlWhere} ORDER BY ${orderBy} LIMIT ? OFFSET ?`)
    .all(...allParams, limit, offset);
  const notes = rows.map((row) => {
    const rec = bodyOf(row);
    if (hasNear) rec.hop = Number(row._hop);
    return rec;
  });
  return { total, offset, limit, notes };
}

function listProposals(name, opts = {}) {
  const slug = slugOf(name);
  ensureProject(name);
  const d = openDb();
  const where = ["project=?", "type='proposal'"];
  const params = [slug];
  if (opts.status) { where.push("status=?"); params.push(opts.status); }
  if (opts.id) { where.push("id=?"); params.push(opts.id); }
  if (opts.model) { where.push("model=?"); params.push(String(opts.model)); }
  if (opts.target) {
    const pat = likePattern(opts.target);
    where.push("(EXISTS (SELECT 1 FROM edges e WHERE e.project=nodes.project AND e.src=nodes.id AND e.rel IN ('targets','target_file') AND lower(e.dst) LIKE ? ESCAPE '\\') OR lower(json_extract(body,'$.target')) LIKE ? ESCAPE '\\')");
    params.push(pat, pat);
  }
  if (opts.file) {
    const pat = likePattern(opts.file);
    where.push("EXISTS (SELECT 1 FROM edges e WHERE e.project=nodes.project AND e.src=nodes.id AND e.rel='file' AND lower(e.dst) LIKE ? ESCAPE '\\')");
    params.push(pat);
  }
  if (opts.tag) {
    where.push("EXISTS (SELECT 1 FROM tags t WHERE t.project=nodes.project AND t.node_id=nodes.id AND t.tag=?)");
    params.push(String(opts.tag));
  }
  if (opts.contains) {
    const pat = likePattern(opts.contains);
    where.push("(lower(text) LIKE ? ESCAPE '\\' OR lower(json_extract(body,'$.reason')) LIKE ? ESCAPE '\\' OR lower(json_extract(body,'$.target')) LIKE ? ESCAPE '\\')");
    params.push(pat, pat, pat);
  }
  if (opts.from_review) { where.push("json_extract(body,'$.from_review')=?"); params.push(String(opts.from_review)); }
  const sqlWhere = where.join(" AND ");
  const total = d.prepare(`SELECT COUNT(*) AS c FROM nodes WHERE ${sqlWhere}`).get(...params).c;
  const limit = Math.min(Math.max(parseInt(opts.limit || 20, 10) || 20, 1), 200);
  const rows = d.prepare(`SELECT * FROM nodes WHERE ${sqlWhere} ORDER BY seq DESC LIMIT ?`).all(...params, limit);
  return { total, proposals: rows.map(bodyOf) };
}

function upsertProposal(name, proposal) {
  const slug = slugOf(name);
  ensureProject(name);
  return withTxn((d) => {
    if (proposal.id) {
      const r = d.prepare("SELECT * FROM nodes WHERE project=? AND id=? AND type='proposal'").get(slug, proposal.id);
      if (r) {
        const cur = bodyOf(r);
        const allowed = ["status", "target", "reason", "evidence", "change", "check", "result", "files", "data_ref", "tags", "from_review", "defer_reason", "defer_until", "integrator"];
        for (const k of allowed) if (Object.prototype.hasOwnProperty.call(proposal, k)) cur[k] = proposal[k];
        // keep the model that made the proposal; fill it only if it was unknown
        if (!cur.model) { const m = modelOf(proposal); if (m) cur.model = m; }
        cur.updated = now();
        d.prepare("UPDATE nodes SET status=?, text=?, model=?, body=?, updated=? WHERE project=? AND id=?")
          .run(cur.status, String(cur.change || ""), cur.model || null, JSON.stringify(cur), cur.updated, slug, cur.id);
        replaceTags(d, slug, cur);
        replaceEdges(d, slug, cur, true);
        return cur;
      }
    }
    const ts = now();
    const rec = {
      id: proposal.id || uid("p"),
      ts,
      updated: ts,
      project: slug,
      status: String(proposal.status || "proposed").slice(0, 30),
      target: proposal.target ? String(proposal.target) : null,
      reason: String(proposal.reason || "").slice(0, 4000),
      evidence: Array.isArray(proposal.evidence) ? proposal.evidence.slice(0, 50).map(String) : [],
      change: String(proposal.change || "").slice(0, 8000),
      check: proposal.check ? String(proposal.check).slice(0, 2000) : null,
      result: proposal.result ? String(proposal.result).slice(0, 2000) : null,
      files: Array.isArray(proposal.files) ? proposal.files.slice(0, 50).map(String) : [],
      from_review: proposal.from_review ? String(proposal.from_review) : null,
      defer_reason: proposal.defer_reason ? String(proposal.defer_reason) : null,
      defer_until: proposal.defer_until ? String(proposal.defer_until) : null,
      data_ref: proposal.data_ref && typeof proposal.data_ref === "object" ? proposal.data_ref : (proposal.data_ref ? { ref: String(proposal.data_ref) } : null),
      tags: Array.isArray(proposal.tags) ? proposal.tags.slice(0, 30).map(String) : [],
      integrator: proposal.integrator && typeof proposal.integrator === "object" && !Array.isArray(proposal.integrator) ? { decision: String(proposal.integrator.decision || ""), reason: String(proposal.integrator.reason || "") } : null,
      model: modelOf(proposal),
    };
    d.prepare("INSERT INTO nodes(id,project,type,kind,status,model,text,body,created,updated) VALUES (?,?,?,?,?,?,?,?,?,?)")
      .run(rec.id, slug, "proposal", "proposal", rec.status, rec.model, rec.change, JSON.stringify(rec), ts, ts);
    insertTags(d, slug, rec);
    insertEdges(d, slug, rec, true);
    touchProject(d, slug);
    return rec;
  });
}

function storageInfo() {
  return { engine: ENGINE, path: ENGINE === "sqlite" ? dbPath() : dataRoot() };
}
function closeDb() {
  if (db) { try { db.close(); } catch { /* ignore */ } db = null; }
}

// ---- legacy JSON import (idempotent) ----
function readLegacyJson(p, fallback) {
  try { return JSON.parse(fs.readFileSync(p, "utf8")); } catch { return fallback; }
}
function readLegacyJsonl(p) {
  try {
    return fs.readFileSync(p, "utf8").split("\n").filter(Boolean).map((line) => {
      try { return JSON.parse(line); } catch { return null; }
    }).filter(Boolean);
  } catch { return []; }
}
function importLegacyProject(name) {
  if (!DatabaseSync) return { project: slugOf(name), engine: ENGINE, imported: 0 };
  const slug = slugOf(name);
  const dir = path.join(dataRoot(), "projects", slug);
  if (!fs.existsSync(dir)) return { project: slug, engine: ENGINE, imported: 0, notes: 0, proposals: 0, edges: 0 };
  const reg = readLegacyJson(path.join(dataRoot(), "projects.json"), { projects: {} });
  const meta = (reg.projects && reg.projects[slug]) || {};
  ensureProject(slug, { root: meta.root, description: meta.description });
  const legacyNotes = readLegacyJsonl(path.join(dir, "notes.jsonl"));
  const legacyProps = readLegacyJson(path.join(dir, "proposals.json"), { proposals: [] }).proposals || [];
  const legacyState = readLegacyJson(path.join(dir, "state.json"), null);
  let notes = 0, proposals = 0;
  withTxn((d) => {
    if (legacyState) {
      d.prepare("INSERT INTO states(slug,body,updated) VALUES (?,?,?) ON CONFLICT(slug) DO UPDATE SET body=excluded.body, updated=excluded.updated")
        .run(slug, JSON.stringify(legacyState), legacyState.updated || now());
    }
    for (const n of legacyNotes) {
      const ex = d.prepare("SELECT id FROM nodes WHERE project=? AND id=?").get(slug, n.id);
      if (!ex) {
        d.prepare("INSERT INTO nodes(id,project,type,kind,status,model,text,body,created,updated) VALUES (?,?,?,?,?,?,?,?,?,?)")
          .run(n.id, slug, "note", n.kind || "note", null, n.model || null, n.text || "", JSON.stringify(n), n.ts || now(), n.ts || now());
        insertTags(d, slug, n);
        notes++;
      }
      insertEdges(d, slug, n, false);
    }
    for (const p of legacyProps) {
      const ex = d.prepare("SELECT id FROM nodes WHERE project=? AND id=?").get(slug, p.id);
      if (!ex) {
        d.prepare("INSERT INTO nodes(id,project,type,kind,status,model,text,body,created,updated) VALUES (?,?,?,?,?,?,?,?,?,?)")
          .run(p.id, slug, "proposal", "proposal", p.status || "proposed", modelOf(p), p.change || "", JSON.stringify(p), p.ts || now(), p.updated || p.ts || now());
        insertTags(d, slug, p);
        proposals++;
      }
      insertEdges(d, slug, p, true);
    }
    touchProject(d, slug);
  });
  const d = openDb();
  const edges = d.prepare("SELECT COUNT(*) AS c FROM edges WHERE project=?").get(slug).c;
  return { project: slug, engine: ENGINE, imported: notes + proposals, notes, proposals, edges };
}
function importAllLegacy() {
  const base = path.join(dataRoot(), "projects");
  let slugs = [];
  try { slugs = fs.readdirSync(base).filter((f) => fs.statSync(path.join(base, f)).isDirectory()); } catch { slugs = []; }
  return slugs.sort().map((s) => importLegacyProject(s));
}

// ================= JSON fallback delegation =================
let legacy = null;
function legacyStore() {
  if (!legacy) legacy = require("./store_json");
  return legacy;
}
function fbGetLinks(name, id, opts = {}) {
  const slug = slugOf(name);
  const rawId = String(id == null ? "" : id);
  const normId = /^(?:n_|p_|file:|concept:)/.test(rawId) ? rawId : (fileEdgeDst(slug, rawId) || rawId);
  const out = [];
  const inc = [];
  const L = legacyStore();
  const props = L.listProposals(slug, { limit: 200 }).proposals || [];
  for (const p of props) {
    for (const ev of p.evidence || []) if (ev === normId) inc.push({ rel: "evidence", src: p.id });
    if (p.from_review === normId) inc.push({ rel: "from_review", src: p.id });
    if (p.id === normId) {
      for (const ev of p.evidence || []) out.push({ rel: "evidence", dst: ev });
      if (p.from_review) out.push({ rel: "from_review", dst: p.from_review });
    }
  }
  const note = L.readNotes(slug, { id: normId, limit: 1 }).notes[0] || null;
  if (note) for (const f of note.files || []) out.push({ rel: "file", dst: f });
  const prop = props.find((p) => p.id === normId) || null;
  const res = { id: normId, found: !!(note || prop), type: note ? "note" : (prop ? "proposal" : null), kind: note ? note.kind : null, status: prop ? prop.status : null, model: null, outgoing: out, incoming: inc };
  const depth = Math.min(Math.max(parseInt(opts.depth == null ? 1 : opts.depth, 10) || 1, 1), 3);
  if (depth > 1) { res.neighbors = []; res.edges = []; }
  return res;
}
function fbReadNotes(name, opts = {}) {
  const limit = Math.min(Math.max(parseInt(opts.limit || 20, 10) || 20, 1), 200);
  const offset = Math.max(parseInt(opts.offset || 0, 10) || 0, 0);
  if (opts.type === "node" || opts.type === "proposal" || opts.near_id) {
    return { total: 0, offset, limit, notes: [] };
  }
  return legacyStore().readNotes(name, opts);
}
function fbTraverseNeighbors(name, startIds, opts = {}) {
  const slug = slugOf(name);
  const rawStarts = Array.isArray(startIds) ? startIds : (startIds == null ? [] : [startIds]);
  const starts = [];
  for (const raw of rawStarts) {
    const id = normalizeAnchor(slug, raw);
    if (id && !starts.includes(id)) starts.push(id);
  }
  const rawDepth = parseInt(opts.depth == null ? 1 : opts.depth, 10);
  const depth = Math.min(Math.max(Number.isFinite(rawDepth) ? rawDepth : 1, 1), 3);
  return { project: slug, depth, starts, nodes: [], edges: [] };
}

// ================= public API =================
const api = DatabaseSync ? {
  dataRoot, slugOf, now, uid, engine: ENGINE,
  ensureProject, listProjects, getProject, getState, patchState,
  appendNote, appendGenericNode, getNodeRecord, addEdge, getLinks,
  readNotes, listProposals, upsertProposal, fileEdgeDst, traverseNeighbors,
  storageInfo, dbPath, closeDb,
  importLegacyProject, importAllLegacy,
} : {
  dataRoot, slugOf, now, uid, engine: ENGINE,
  ensureProject: (...a) => legacyStore().ensureProject(...a),
  listProjects: (...a) => legacyStore().listProjects(...a),
  getProject: (...a) => legacyStore().getProject(...a),
  getState: (...a) => legacyStore().getState(...a),
  patchState: (...a) => legacyStore().patchState(...a),
  appendNote: (...a) => legacyStore().appendNote(...a),
  appendGenericNode: (...a) => legacyStore().appendNote(...a),
  getNodeRecord: (name, id) => legacyStore().readNotes(name, { id, limit: 1 }).notes[0] || legacyStore().listProposals(name, { id, limit: 1 }).proposals[0] || null,
  addEdge: () => { throw new Error("mosan_link needs the SQLite store (node:sqlite unavailable)"); },
  getLinks: fbGetLinks,
  fileEdgeDst,
  traverseNeighbors: fbTraverseNeighbors,
  readNotes: fbReadNotes,
  listProposals: (...a) => legacyStore().listProposals(...a),
  upsertProposal: (...a) => legacyStore().upsertProposal(...a),
  storageInfo: () => ({ engine: ENGINE, path: dataRoot() }),
  dbPath: () => null,
  closeDb: () => {},
  importLegacyProject: (name) => ({ project: slugOf(name), engine: ENGINE, imported: 0 }),
  importAllLegacy: () => [],
};
module.exports = api;
