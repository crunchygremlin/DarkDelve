#!/usr/bin/env node
// graphify.js — apply an LLM node plan to one resource file.
//
// The LLM (not this script) decides the nodes: one concept per node,
// verbatim excerpt text, kind, tags, typed edges to concepts/other nodes.
// This script only checks and stores: every excerpt must occur verbatim
// in the file, coverage of the file is reported, then nodes are written
// to the Mosan store and the file becomes a pointer stub. The original
// is kept in .nodify-backup/<ts>/ for restore.
//
// Plan file (JSON):
//   { "project": "shiplab", "file": "rel/path.md", "model": "...",
//     "nodes": [ { "key": "torp-mk1", "title": "...", "kind": "weapon",
//                  "text": "<verbatim excerpt>", "concept": "weapon:x",
//                  "tags": ["..."],
//                  "edges": [{ "rel": "part_of", "dst": "concept:cluster:C1" }] } ] }
//
// Usage:
//   node graphify.js --plan plans/c1.json [--dry-run]
//   node graphify.js --plan plans/c1.json --verify
"use strict";
const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const store = require("./store.js");

function args() {
  const a = process.argv.slice(2);
  const out = {};
  for (let i = 0; i < a.length; i++) {
    if (a[i].startsWith("--")) out[a[i].slice(2)] = (i + 1 < a.length && !a[i + 1].startsWith("--")) ? a[++i] : true;
  }
  return out;
}
const A = args();
if (!A.plan) { console.error("need --plan plan.json"); process.exit(2); }
const dryRun = !!A["dry-run"];
const doVerify = !!A.verify;
const plan = JSON.parse(fs.readFileSync(path.resolve(String(A.plan)), "utf8"));
const project = plan.project || "shiplab";
const rel = String(plan.file || "");
if (!rel) { console.error("plan has no file"); process.exit(2); }
const root = A.root ? path.resolve(String(A.root)) : (plan.root ? path.resolve(plan.root) : null);
const projRec = store.getProject(project);
const projRoot = root || (projRec && projRec.root) || process.cwd();
const abs = path.join(projRoot, rel);
const ts = new Date().toISOString().replace(/[:.]/g, "-");
const backupDir = path.join(projRoot, ".nodify-backup", ts);
const FILE_KIND = "resource-file-graph";

function sha(s) { return crypto.createHash("sha256").update(s, "utf8").digest("hex"); }
function openDb() {
  const { DatabaseSync } = require("node:sqlite");
  const d = new DatabaseSync(path.join(store.dataRoot(), "mosan.db"));
  d.exec("PRAGMA busy_timeout = 5000");
  return d;
}
function findFileNode() {
  const d = openDb();
  try {
    const rows = d.prepare(`SELECT body FROM nodes WHERE project=? AND type='node' AND kind=? ORDER BY seq DESC`).all(store.slugOf(project), FILE_KIND);
    for (const r of rows) {
      const b = JSON.parse(r.body || "{}");
      if (b.meta && b.meta.path === rel) return b;
    }
    return null;
  } finally { d.close(); }
}
function coverageOf(spans, total) {
  const sorted = spans.slice().sort((a, b) => a[0] - b[0]);
  const merged = [];
  for (const s of sorted) {
    const last = merged[merged.length - 1];
    if (last && s[0] <= last[1]) last[1] = Math.max(last[1], s[1]);
    else merged.push([s[0], s[1]]);
  }
  let covered = 0;
  for (const m of merged) covered += m[1] - m[0];
  const gaps = [];
  let cur = 0;
  for (const m of merged) { if (m[0] > cur) gaps.push([cur, m[0]]); cur = Math.max(cur, m[1]); }
  if (cur < total) gaps.push([cur, total]);
  return { merged, covered, total, pct: total ? Math.round((covered / total) * 1000) / 10 : 0, gaps };
}

function validate(original) {
  const problems = [];
  const spans = [];
  const nodes = Array.isArray(plan.nodes) ? plan.nodes : [];
  if (!nodes.length) problems.push("plan has no nodes");
  const seen = new Set();
  for (const n of nodes) {
    if (!n.key) { problems.push("node without key"); continue; }
    if (seen.has(n.key)) problems.push("duplicate key " + n.key);
    seen.add(n.key);
    if (!n.text) { problems.push(n.key + ": empty text"); continue; }
    const at = original.indexOf(n.text);
    if (at < 0) { problems.push(n.key + ": excerpt not found verbatim"); continue; }
    spans.push([at, at + n.text.length]);
    n._span = [at, at + n.text.length];
  }
  return { problems, spans, cov: coverageOf(spans, original.length) };
}

function stubText(fileNode, recs, cov) {
  const out = [];
  out.push(`# ${rel} — stored as Mosan graph nodes`);
  out.push("");
  out.push("This file is stored as Mosan nodes made by an LLM plan. It is a pointer stub. Read the nodes for the content.");
  out.push("");
  out.push(`- project: ${project}`);
  out.push(`- file node: ${fileNode.id}`);
  out.push(`- sha256: ${fileNode.meta.sha256}`);
  out.push(`- nodes: ${recs.length} (file coverage ${cov.pct}%)`);
  out.push(`- original backup: .nodify-backup/${ts}/${path.basename(rel)}.orig.bak`);
  out.push("");
  for (const r of recs) out.push(`- node: ${r.id} — ${r.title} (${r.kind})`);
  out.push("");
  return out.join("\n");
}

function main() {
  if (doVerify) {
    const fn = findFileNode();
    if (!fn) { console.error("no graph file node for " + rel); process.exit(1); }
    const bad = [];
    for (const meta of fn.meta.nodes || []) {
      const n = store.getNodeRecord(project, meta.id);
      if (!n) { bad.push(meta.id + " missing"); continue; }
      if (sha(n.text) !== meta.textSha256) bad.push(meta.id + " text changed");
    }
    console.log(JSON.stringify({ file: rel, fileNode: fn.id, nodes: (fn.meta.nodes || []).length, ok: bad.length === 0, bad }, null, 2));
    process.exit(bad.length ? 1 : 0);
  }

  if (!fs.existsSync(abs)) { console.error("file not found: " + abs); process.exit(1); }
  const original = fs.readFileSync(abs, "utf8");
  if (original.includes("stored as Mosan nodes") || original.includes("stored as Mosan graph nodes")) {
    console.log(JSON.stringify({ file: rel, alreadyStub: true }, null, 2));
    process.exit(0);
  }
  const digest = sha(original);
  const { problems, cov } = validate(original);

  if (dryRun) {
    console.log(JSON.stringify({
      dryRun: true, file: rel, project, sha256: digest, bytes: original.length,
      nodes: plan.nodes.length, problems,
      coveragePct: cov.pct, coveredChars: cov.covered,
      gaps: cov.gaps.slice(0, 12).map(([a, b]) => ({ from: a, to: b, chars: b - a, preview: original.slice(a, Math.min(b, a + 60)).replace(/\n/g, "\\n") })),
    }, null, 2));
    process.exit(problems.length ? 1 : 0);
  }
  if (problems.length) {
    console.error("plan problems:\n- " + problems.join("\n- "));
    process.exit(1);
  }

  const prev = findFileNode();
  if (prev) {
    if (prev.meta.sha256 === digest) { console.log(JSON.stringify({ file: rel, alreadyGraphified: true, fileNode: prev.id }, null, 2)); return; }
    console.error("file changed since graphify (stored sha != now); refusing");
    process.exit(1);
  }

  const model = process.env.MOSAN_MODEL || plan.model || "llm-plan";
  const recs = [];
  for (const n of plan.nodes) {
    const edges = [];
    if (n.concept) edges.push({ rel: "is_a", dst: String(n.concept) });
    for (const e of Array.isArray(n.edges) ? n.edges : []) if (e && e.rel && e.dst) edges.push({ rel: String(e.rel), dst: String(e.dst) });
    const rec = store.appendGenericNode(project, {
      kind: String(n.kind || "resource-node").slice(0, 40),
      text: n.text,
      files: [rel],
      tags: ["graphify", "path:" + rel, ...(Array.isArray(n.tags) ? n.tags.map(String) : [])],
      meta: {
        path: rel, source: "llm-plan", plan: path.basename(String(A.plan)),
        key: n.key, title: n.title || n.key, concept: n.concept || null,
        span: n._span, textSha256: sha(n.text), fileSha256: digest, edges,
      },
      model,
    });
    recs.push({ id: rec.id, key: n.key, title: n.title || n.key, kind: rec.kind, textSha256: sha(n.text) });
  }
  const fileRec = store.appendGenericNode(project, {
    kind: FILE_KIND,
    text: `${rel} as graph nodes (${recs.length} nodes, coverage ${cov.pct}%).`,
    files: [rel],
    tags: ["graphify", "resource-file", "path:" + rel],
    meta: {
      path: rel, sha256: digest, source: "llm-plan", plan: path.basename(String(A.plan)),
      coveragePct: cov.pct, coveredChars: cov.covered, nodes: recs,
      edges: recs.map((r) => ({ rel: "contains", dst: r.id })),
    },
    model,
  });
  for (const r of recs) store.addEdge(project, r.id, "in_file", fileRec.id);
  store.addEdge(project, fileRec.id, "file", "file:" + rel.replace(/\\/g, "/"));

  fs.mkdirSync(backupDir, { recursive: true });
  fs.copyFileSync(abs, path.join(backupDir, path.basename(rel) + ".orig.bak"));
  fs.writeFileSync(abs, stubText(fileRec, recs, cov), "utf8");

  console.log(JSON.stringify({
    graphified: rel, project, fileNode: fileRec.id, sha256: digest,
    nodes: recs.length, coveragePct: cov.pct,
    backup: path.join(backupDir, path.basename(rel) + ".orig.bak"),
  }, null, 2));
}

try { main(); } catch (e) { console.error("ERROR: " + (e && e.stack || e)); process.exit(1); }
