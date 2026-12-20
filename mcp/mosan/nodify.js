#!/usr/bin/env node
// nodify.js — convert one resource file into Mosan nodes (sections) and replace
// the file with a pointer stub. Reversible: --restore rebuilds the file from
// the nodes and checks it against the saved original.
//
// Usage:
//   node nodify.js --project shiplab --root /abs/project/root --file rel/path.md [--dry-run]
//   node nodify.js --project shiplab --root /abs/project/root --file rel/path.md --restore
//   node nodify.js --project shiplab --root /abs/project/root --file rel/path.md --verify
//
// Node text holds the section VERBATIM (exact lines, joined with \n). The file
// node carries meta { path, sha256, lineEnding, order:[ids], sections:[{id,heading,level,lines}] }.
// Idempotency: a tag nodified:<sha256> on the file node; re-running with the
// same content is a no-op. Re-running with changed content is refused.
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
const project = A.project || "shiplab";
const root = A.root ? path.resolve(String(A.root)) : process.cwd();
const rel = String(A.file || "");
if (!rel) { console.error("need --file rel/path"); process.exit(2); }
const dryRun = !!A["dry-run"];
const doRestore = !!A.restore;
const doVerify = !!A.verify;
const abs = path.join(root, rel);
const ts = new Date().toISOString().replace(/[:.]/g, "-");
const backupDir = path.join(root, ".nodify-backup", ts);

function sha(s) { return crypto.createHash("sha256").update(s, "utf8").digest("hex"); }
function readFile(p) { return fs.readFileSync(p, "utf8"); }
function detectEol(text) { return text.includes("\r\n") ? "\r\n" : "\n"; }

function splitSections(text) {
  const lines = text.split(/\r?\n/);
  const sections = [];
  let cur = null;
  const push = () => { if (cur) sections.push(cur); };
  for (const line of lines) {
    const m = line.match(/^(#{1,6})\s+(.*)$/);
    if (m && m[1].length <= 2) {
      push();
      cur = { heading: m[2].trim(), level: m[1].length, lines: [line] };
    } else {
      if (!cur) cur = { heading: "", level: 0, lines: [] };
      cur.lines.push(line);
    }
  }
  push();
  // trailing empty section from final newline is kept (it is part of the file)
  return sections;
}
function joinSections(sections) {
  const lines = [];
  for (const s of sections) lines.push(...s.lines);
  return lines.join("\n");
}
function slug(s) {
  return String(s).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "section";
}
function stubText(fileNode, sections) {
  const out = [];
  out.push(`# ${sections[0] && sections[0].heading ? sections[0].heading : rel}`);
  out.push("");
  out.push(`This file is stored as Mosan nodes. It is a pointer stub. Read the nodes for the content.`);
  out.push("");
  out.push(`- project: ${project}`);
  out.push(`- file node: ${fileNode.id}`);
  out.push(`- sha256: ${fileNode.meta.sha256}`);
  out.push(`- sections: ${sections.length}`);
  out.push("");
  for (const s of sections) {
    out.push(`- section: ${s.id} — ${s.heading || "(preamble)"}`);
  }
  out.push("");
  out.push(`Rebuild the original: node mosan/mcp/nodify.js --project ${project} --root <root> --file ${rel} --restore`);
  out.push("");
  return out.join("\n");
}
function openDb() {
  const { DatabaseSync } = require('node:sqlite');
  const dbPath = path.join(store.dataRoot(), 'mosan.db');
  const d = new DatabaseSync(dbPath);
  d.exec('PRAGMA busy_timeout = 5000');
  return d;
}
function findFileNodeByPath() {
  const d = openDb();
  try {
    const rows = d.prepare(`SELECT body FROM nodes WHERE project=? AND type='node' AND kind='resource-file' ORDER BY seq DESC`).all(store.slugOf(project));
    for (const r of rows) {
      const b = JSON.parse(r.body || '{}');
      if (b.meta && b.meta.path === rel) return b;
    }
    return null;
  } finally { d.close(); }
}

function main() {
  const exists = fs.existsSync(abs);
  if (doRestore || doVerify) {
    const fn = findFileNodeByPath();
    if (!fn) { console.error("no file node for " + rel); process.exit(1); }
    const order = fn.meta.order || [];
    const secs = [];
    for (const id of order) {
      const n = store.getNodeRecord(project, id);
      if (!n) { console.error("missing section node " + id); process.exit(1); }
      const meta = fn.meta.sections.find((s) => s.id === id) || {};
      secs.push({ id, heading: meta.heading || "", level: meta.level || 0, lines: n.text.split("\n") });
    }
    const rebuilt = joinSections(secs);
    const withEol = fn.meta.lineEnding === "\r\n" ? rebuilt.split("\n").join("\r\n") : rebuilt;
    if (doVerify) {
      const cur = exists ? readFile(abs) : null;
      const okHash = cur != null && sha(cur) === fn.meta.sha256;
      const okRebuild = sha(withEol) === fn.meta.sha256;
      console.log(JSON.stringify({ file: rel, fileNode: fn.id, sections: secs.length, rebuildMatchesHash: okRebuild, fileMatchesHash: okHash, fileIsStub: cur != null && cur.includes("pointer stub") }, null, 2));
      process.exit(okRebuild ? 0 : 1);
    }
    // restore
    fs.mkdirSync(backupDir, { recursive: true });
    if (exists) fs.copyFileSync(abs, path.join(backupDir, path.basename(rel) + ".stub.bak"));
    fs.writeFileSync(abs, withEol, "utf8");
    const ok = sha(readFile(abs)) === fn.meta.sha256;
    console.log(JSON.stringify({ restored: rel, fileNode: fn.id, sections: secs.length, hashOk: ok, backupOfStub: backupDir }, null, 2));
    process.exit(ok ? 0 : 1);
  }

  if (!exists) { console.error("file not found: " + abs); process.exit(1); }
  const original = readFile(abs);
  if (original.includes("This file is stored as Mosan nodes")) {
    console.log(JSON.stringify({ file: rel, alreadyStub: true }, null, 2));
    process.exit(0);
  }
  const eol = detectEol(original);
  const text = original.split(/\r?\n/).join("\n");
  const digest = sha(original);
  const sections = splitSections(original);
  const rebuilt = joinSections(sections.map((s) => ({ lines: s.lines })));
  const rebuiltNorm = rebuilt.split(/\r?\n/).join("\n");
  if (rebuiltNorm !== text) { console.error("split/rejoin mismatch; refusing"); process.exit(1); }

  if (dryRun) {
    console.log(JSON.stringify({
      dryRun: true, file: rel, project, sha256: digest, lineEnding: eol === "\r\n" ? "CRLF" : "LF",
      bytes: Buffer.byteLength(original, "utf8"), lines: original.split(/\r?\n/).length,
      sections: sections.map((s, i) => ({ i, heading: s.heading, level: s.level, lines: s.lines.length, chars: s.lines.join("\n").length })),
    }, null, 2));
    return;
  }

  // existing file node?
  const prev = findFileNodeByPath();
  if (prev) {
    if (prev.meta.sha256 === digest) { console.log(JSON.stringify({ file: rel, alreadyNodified: true, fileNode: prev.id }, null, 2)); return; }
    console.error("file changed since nodify (stored sha " + prev.meta.sha256 + " != now " + digest + "); refusing. Restore first or edit nodes.");
    process.exit(1);
  }

  // create section nodes first (need ids for file node meta + edges)
  const secRecs = [];
  for (let i = 0; i < sections.length; i++) {
    const s = sections[i];
    const rec = store.appendGenericNode(project, {
      kind: "resource-section",
      text: s.lines.join("\n"),
      files: [rel],
      tags: ["nodify", "resource-section", "path:" + rel],
      meta: { path: rel, index: i, heading: s.heading, level: s.level, sha256: sha(s.lines.join("\n")) },
      model: process.env.MOSAN_MODEL || "nodify-script",
    });
    secRecs.push({ id: rec.id, heading: s.heading, level: s.level, index: i });
  }
  const fileRec = store.appendGenericNode(project, {
    kind: "resource-file",
    text: `# ${sections[0] ? sections[0].heading : rel}\n\nSource file ${rel} (${sections.length} sections). Content lives in section nodes.`,
    files: [rel],
    tags: ["nodify", "resource-file", "path:" + rel],
    meta: {
      path: rel,
      sha256: digest,
      lineEnding: eol,
      order: secRecs.map((r) => r.id),
      sections: secRecs,
      edges: secRecs.map((r) => ({ rel: "contains", dst: r.id })),
    },
    model: process.env.MOSAN_MODEL || "nodify-script",
  });
  // back-edges section -> file
  for (const r of secRecs) store.addEdge(project, r.id, "in_file", fileRec.id);
  // file -> source file edge
  store.addEdge(project, fileRec.id, "file", "file:" + rel.replace(/\\/g, "/"));

  // backup then write stub
  fs.mkdirSync(backupDir, { recursive: true });
  fs.copyFileSync(abs, path.join(backupDir, path.basename(rel) + ".orig.bak"));
  const stub = stubText(fileRec, secRecs.map((r) => ({ id: r.id, heading: r.heading })));
  fs.writeFileSync(abs, stub, "utf8");

  console.log(JSON.stringify({
    nodified: rel, project, fileNode: fileRec.id, sha256: digest,
    sections: secRecs.length, sectionIds: secRecs.map((r) => r.id),
    backup: path.join(backupDir, path.basename(rel) + ".orig.bak"), stubBytes: Buffer.byteLength(stub, "utf8"),
  }, null, 2));
}

try { main(); } catch (e) { console.error("ERROR: " + (e && e.stack || e)); process.exit(1); }
