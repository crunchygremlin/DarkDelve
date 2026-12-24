#!/usr/bin/env node
// store_json.js — fallback JSON/JSONL store for mosan (used only when
// node:sqlite is unavailable). Kept in step with store.js, including the
// v0.19.0 `model` field that names the model that made each note/proposal.
// No dependencies.
// Data lives under MOSAN_ROOT (default ~/Code/.mosan). Never caches: every
// call reads from disk so state survives process restarts and is visible to
// other tools.

const fs = require("fs");
const path = require("path");
const os = require("os");
const crypto = require("crypto");

function dataRoot() {
  if (process.env.MOSAN_ROOT) return path.resolve(process.env.MOSAN_ROOT);
  return path.join(os.homedir(), "Code", ".mosan");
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
function readJson(p, fallback) {
  try { return JSON.parse(fs.readFileSync(p, "utf8")); } catch { return fallback; }
}
function writeJson(p, obj) {
  ensureDir(path.dirname(p));
  const tmp = p + ".tmp." + process.pid;
  fs.writeFileSync(tmp, JSON.stringify(obj, null, 2) + "\n");
  fs.renameSync(tmp, p);
}
function appendJsonl(p, obj) {
  ensureDir(path.dirname(p));
  fs.appendFileSync(p, JSON.stringify(obj) + "\n");
}
function readJsonl(p) {
  try {
    return fs.readFileSync(p, "utf8").split("\n").filter(Boolean).map((line) => {
      try { return JSON.parse(line); } catch { return { _bad: true, raw: line.slice(0, 200) }; }
    });
  } catch { return []; }
}

function projectsFile() { return path.join(dataRoot(), "projects.json"); }
function projectDir(slug) { return path.join(dataRoot(), "projects", slug); }
function stateFile(slug) { return path.join(projectDir(slug), "state.json"); }
function notesFile(slug) { return path.join(projectDir(slug), "notes.jsonl"); }
function proposalsFile(slug) { return path.join(projectDir(slug), "proposals.json"); }

function loadRegistry() {
  return readJson(projectsFile(), { version: 1, projects: {} });
}
function saveRegistry(reg) { writeJson(projectsFile(), reg); }

function ensureProject(name, meta = {}) {
  const slug = slugOf(name);
  const reg = loadRegistry();
  const existing = reg.projects[slug] || {};
  reg.projects[slug] = {
    slug,
    name: String(name || slug),
    root: meta.root || existing.root || null,
    created: existing.created || now(),
    updated: now(),
    description: meta.description || existing.description || null,
  };
  saveRegistry(reg);
  ensureDir(projectDir(slug));
  const sf = stateFile(slug);
  if (!fs.existsSync(sf)) {
    writeJson(sf, {
      project: slug,
      updated: now(),
      step: null,
      next: null,
      last_result: null,
      active_files: [],
      invariants: [],
      open_questions: [],
    });
  }
  if (!fs.existsSync(proposalsFile(slug))) writeJson(proposalsFile(slug), { version: 1, proposals: [] });
  return reg.projects[slug];
}

function listProjects() {
  const reg = loadRegistry();
  return Object.values(reg.projects).sort((a, b) => String(b.updated).localeCompare(String(a.updated)));
}

function getProject(name) {
  const slug = slugOf(name);
  const reg = loadRegistry();
  return reg.projects[slug] || null;
}

function getState(name) {
  const slug = slugOf(name);
  ensureProject(name);
  return readJson(stateFile(slug), { project: slug, updated: null });
}

function patchState(name, patch) {
  const slug = slugOf(name);
  ensureProject(name);
  const cur = getState(slug);
  // Plan mode state fields (mosan: p_mxzyjnso_7deb15); role calls (mosan: p_my005jtj_8358f0).
  const allowed = ["step", "next", "last_result", "active_files", "invariants", "open_questions", "goal", "blocked", "plan", "milestones", "playtest", "director"];
  for (const k of allowed) {
    if (Object.prototype.hasOwnProperty.call(patch, k)) cur[k] = patch[k];
  }
  // allow free-form extra fields under "meta" only to stay generic
  if (patch.meta && typeof patch.meta === "object") {
    cur.meta = { ...(cur.meta || {}), ...patch.meta };
  }
  cur.updated = now();
  cur.project = slug;
  writeJson(stateFile(slug), cur);
  const reg = loadRegistry();
  if (reg.projects[slug]) { reg.projects[slug].updated = now(); saveRegistry(reg); }
  return cur;
}

function appendNote(name, note) {
  const slug = slugOf(name);
  ensureProject(name);
  const rec = {
    id: uid("n"),
    ts: now(),
    project: slug,
    kind: String(note.kind || "note").slice(0, 40),
    text: String(note.text || ""),
    files: Array.isArray(note.files) ? note.files.slice(0, 50).map(String) : [],
    data_ref: note.data_ref && typeof note.data_ref === "object" ? note.data_ref : (note.data_ref ? { ref: String(note.data_ref) } : null),
    tags: Array.isArray(note.tags) ? note.tags.slice(0, 30).map(String) : [],
    model: typeof (note.model || (note.meta && note.meta.model)) === "string" ? String(note.model || note.meta.model).trim().slice(0, 120) || null : null,
    meta: note.meta && typeof note.meta === "object" ? note.meta : undefined,
  };
  appendJsonl(notesFile(slug), rec);
  const reg = loadRegistry();
  if (reg.projects[slug]) { reg.projects[slug].updated = now(); saveRegistry(reg); }
  return rec;
}

function readNotes(name, opts = {}) {
  const slug = slugOf(name);
  ensureProject(name);
  let notes = readJsonl(notesFile(slug)).filter((n) => !n._bad);
  if (opts.id) notes = notes.filter((n) => n.id === opts.id);
  if (opts.kind) {
    // `review` is the current kind. `survey` was the old name for the same
    // notes, so reads for either name return both old and new notes.
    if (opts.kind === "review" || opts.kind === "survey") {
      notes = notes.filter((n) => n.kind === "review" || n.kind === "survey");
    } else {
      notes = notes.filter((n) => n.kind === opts.kind);
    }
  }
  if (opts.tag) {
    if (opts.tag === "review" || opts.tag === "survey") {
      notes = notes.filter((n) => (n.tags || []).some((t) => t === "review" || t === "survey"));
    } else {
      notes = notes.filter((n) => (n.tags || []).includes(opts.tag));
    }
  }
  if (opts.contains) {
    const needle = String(opts.contains).toLowerCase();
    notes = notes.filter((n) => (n.text || "").toLowerCase().includes(needle) || (n.files || []).some((f) => f.toLowerCase().includes(needle)));
  }
  if (opts.since) notes = notes.filter((n) => String(n.ts || "") >= String(opts.since));
  if (opts.model) notes = notes.filter((n) => (n.model || (n.meta && n.meta.model)) === String(opts.model));
  const total = notes.length;
  const limit = Math.min(Math.max(parseInt(opts.limit || 20, 10) || 20, 1), 200);
  const offset = Math.max(parseInt(opts.offset || 0, 10) || 0, 0);
  // newest first by default
  const ordered = notes.slice().reverse();
  const slice = ordered.slice(offset, offset + limit);
  return { total, offset, limit, notes: slice };
}

function listProposals(name, opts = {}) {
  const slug = slugOf(name);
  ensureProject(name);
  const doc = readJson(proposalsFile(slug), { version: 1, proposals: [] });
  let props = doc.proposals || [];
  if (opts.status) props = props.filter((p) => p.status === opts.status);
  if (opts.id) props = props.filter((p) => p.id === opts.id);
  if (opts.model) props = props.filter((p) => p.model === String(opts.model));
  if (opts.target) {
    const q = String(opts.target).toLowerCase();
    props = props.filter((p) => String(p.target || "").toLowerCase().includes(q));
  }
  if (opts.file) {
    const q = String(opts.file).toLowerCase();
    props = props.filter((p) => (Array.isArray(p.files) ? p.files : []).some((f) => String(f).toLowerCase().includes(q)) || String(p.target || "").toLowerCase().includes(q));
  }
  if (opts.tag) props = props.filter((p) => (Array.isArray(p.tags) ? p.tags : []).includes(String(opts.tag)));
  if (opts.contains) {
    const q = String(opts.contains).toLowerCase();
    props = props.filter((p) => [p.change, p.reason, p.target].some((v) => String(v || "").toLowerCase().includes(q)));
  }
  if (opts.from_review) props = props.filter((p) => String(p.from_review || "") === String(opts.from_review));
  const total = props.length;
  const limit = Math.min(Math.max(parseInt(opts.limit || 20, 10) || 20, 1), 200);
  const ordered = props.slice().reverse().slice(0, limit);
  return { total, proposals: ordered };
}

function upsertProposal(name, proposal) {
  const slug = slugOf(name);
  ensureProject(name);
  const doc = readJson(proposalsFile(slug), { version: 1, proposals: [] });
  const props = doc.proposals || [];
  const nowTs = now();
  if (proposal.id) {
    const i = props.findIndex((p) => p.id === proposal.id);
    if (i >= 0) {
      const cur = props[i];
      const allowed = ["status", "target", "reason", "evidence", "change", "check", "result", "files", "data_ref", "tags", "from_review", "defer_reason", "defer_until", "integrator"];
      for (const k of allowed) if (Object.prototype.hasOwnProperty.call(proposal, k)) cur[k] = proposal[k];
      // keep the model that made the proposal; fill it only if it was unknown
      if (!cur.model && typeof proposal.model === "string" && proposal.model.trim()) cur.model = proposal.model.trim().slice(0, 120);
      cur.updated = nowTs;
      props[i] = cur;
      doc.proposals = props;
      writeJson(proposalsFile(slug), doc);
      return cur;
    }
  }
  const rec = {
    id: proposal.id || uid("p"),
    ts: nowTs,
    updated: nowTs,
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
    defer_reason: proposal.defer_reason ? String(proposal.defer_reason).slice(0, 4000) : null,
    defer_until: proposal.defer_until ? String(proposal.defer_until) : null,
    data_ref: proposal.data_ref && typeof proposal.data_ref === "object" ? proposal.data_ref : (proposal.data_ref ? { ref: String(proposal.data_ref) } : null),
    tags: Array.isArray(proposal.tags) ? proposal.tags.slice(0, 30).map(String) : [],
    integrator: proposal.integrator && typeof proposal.integrator === "object" && !Array.isArray(proposal.integrator) ? { decision: String(proposal.integrator.decision || ""), reason: String(proposal.integrator.reason || "") } : null,
    model: typeof proposal.model === "string" && proposal.model.trim() ? proposal.model.trim().slice(0, 120) : null,
  };
  props.push(rec);
  doc.proposals = props;
  writeJson(proposalsFile(slug), doc);
  const reg = loadRegistry();
  if (reg.projects[slug]) { reg.projects[slug].updated = now(); saveRegistry(reg); }
  return rec;
}

module.exports = {
  dataRoot, slugOf, now, uid,
  ensureProject, listProjects, getProject,
  getState, patchState,
  appendNote, readNotes,
  listProposals, upsertProposal,
};
