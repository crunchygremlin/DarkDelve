#!/usr/bin/env node
// ingest.js — convert DarkDelve project documents into DarkDelve Mosan nodes.
// DarkDelve code (not part of the copied Mosan store).
//
// NODE RULE: one idea, one command, one concept or one query per node, each
// node linked by edges (mosan_note / mosan_node / mosan_link descriptions).
// This script splits docs into small verbatim units: heading maps (one heading),
// table rows, list items, short paragraphs, commands, queries and code blocks.
// Roo XML rules become one node per rule/principle/step block; .roomodes becomes
// one mode node plus atomic mode instruction nodes. Every unit links to its file
// node (in_file, contains), file concept (is_a), heading map (part_of), systems
// (about concept:system:<slug>), plan (about concept:plan:<id>) and process
// steps (part_of step:<slug> for Roo modes).
//
// Scope: architecture/*.md, plans/**/*.md, docs/*.md (active, or moved under
// archive/graphed-2026-12-20/ with the same relative path), README.md,
// CHANGELOG.md, .roo/rules*/**/*.xml|md and .roomodes. It also seeds the
// dev-process step chain (hub + 7 steps). Runtime data (playtest/, logs/,
// saves/, cache/), venv/ and source code are not read here.
//
// Files are NOT changed (no pointer stubs). Archived docs keep their logical
// path (architecture/..., plans/..., docs/...) in the graph, with
// meta.archivePath on the file node. Idempotent: an existing
// resource-file-graph node with the same meta.path is skipped. --reset deletes
// the previous ingest graph nodes (source=ingest.js / model=darkdelve-ingest)
// and their edges/tags before rebuilding; notes and proposals are kept.
//
// Usage:
//   node mcp/ingest.js [--root /path/to/DarkDelve] [--dry-run] [--reset]
"use strict";

const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const store = require("./mosan/store.js");
const taxonomy = require("./taxonomy.js");

const PROJECT = "darkdelve";
const MODEL = process.env.MOSAN_MODEL || "darkdelve-ingest";
const LIMIT_CHARS = 800;
const XML_BLOCK_CHARS = 1200;
const args = parseArgs(process.argv.slice(2));
const ROOT = path.resolve(args.root || path.join(__dirname, ".."));
const ARCHIVE_REL = "archive/graphed-2026-12-20";
const DRY = !!args["dry-run"];

const PROCESS_STEPS = [
  { slug: "intake", title: "Intake", text: "Intake: read the task and classify its complexity (orchestrator rules). Query the graph for architecture routing (darkdelve_query file=architecture/INDEX.md), attention topics (file=architecture/ATTENTION.md) and gotchas (file=architecture/gotchas.md, kind=gotcha), and use darkdelve_topic for the touched systems. Record task state with mosan_state before routing to design." },
  { slug: "design", title: "Design", text: "Design: architect writes plans/<task>_design.md with exact files, functions, imports and tests (see .roomodes architect and .roo/rules-architect). Query existing plans and gotchas first with darkdelve_query file=plans/... or darkdelve_topic; stay inside the documented architecture boundaries." },
  { slug: "sign-off", title: "Sign-off", text: "Sign-off: do not implement proposals or plans tagged gated or marked DO NOT IMPLEMENT WITHOUT HUMAN SIGN-OFF (stat_system_overhaul_proposal is superseded by FZ-001). Get Danny's sign-off and record it as a decision note before design moves to code." },
  { slug: "implement", title: "Implement", text: "Implement: dark-coder follows the design exactly (no design decisions). Read the architecture docs and gotchas for every touched system with darkdelve_query, then make the changes. Record kept decisions and new gotchas as nodes." },
  { slug: "tests", title: "Tests", text: "Tests: run the test suite (pytest; see pytest.ini) and add tests for new files and fixed bugs (global .roo/rules/rules.md). Save test results with mosan_log and a data_ref pointer, not raw logs in notes." },
  { slug: "playtest", title: "Playtest", text: "Playtest: play-testor runs the existing Ollama or MCP playtester, checks telemetry and reproduces bugs with focused commands (.roo/rules-play-testor). Store telemetry paths in mosan_log via data_ref. Report findings to the orchestrator." },
  { slug: "record", title: "Record", text: "Record: finish with the Mosan loop: update the graph (decisions, gotchas, plan status), mosan_closeout, mosan_review, one mosan_propose per review cause, then the final mosan_state." },
];

const HUB_TEXT = "DarkDelve development process: the start route for every task. This node is the hub; its steps are procedure nodes tagged step:<slug>, linked part_of -> hub and next -> the next step. Read the hub, then follow the steps in order. Modes and rules link to their steps.";

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i++) {
    if (argv[i].startsWith("--")) out[argv[i].slice(2)] = (i + 1 < argv.length && !argv[i + 1].startsWith("--")) ? argv[++i] : true;
  }
  return out;
}
function sha(s) { return crypto.createHash("sha256").update(s, "utf8").digest("hex"); }
function toRel(abs) { return path.relative(ROOT, abs).split(path.sep).join("/"); }
function sourceAbs(rel) {
  const active = path.join(ROOT, rel);
  if (fs.existsSync(active)) return active;
  const archived = path.join(ROOT, ARCHIVE_REL, rel);
  if (fs.existsSync(archived)) return archived;
  return active;
}
function archivedPathOf(rel) {
  const active = path.join(ROOT, rel);
  if (fs.existsSync(active)) return null;
  const archived = path.join(ROOT, ARCHIVE_REL, rel);
  return fs.existsSync(archived) ? ARCHIVE_REL + "/" + rel.split(path.sep).join("/") : null;
}

function walk(dir, out) {
  if (!fs.existsSync(dir)) return out;
  for (const ent of fs.readdirSync(dir, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
    const abs = path.join(dir, ent.name);
    if (ent.isDirectory()) {
      if (ent.name === "__pycache__" || ent.name === ".git" || ent.name === ".nodify-backup") continue;
      walk(abs, out);
    } else if (ent.isFile()) out.push(abs);
  }
  return out;
}

function listIngestFiles() {
  const out = [];
  for (const sub of ["architecture", "plans", "docs"]) {
    for (const base of [ROOT, path.join(ROOT, ARCHIVE_REL)]) {
      for (const abs of walk(path.join(base, sub), [])) {
        if (!/\.md$/i.test(abs)) continue;
        out.push(path.relative(base, abs).split(path.sep).join("/"));
      }
    }
  }
  for (const name of ["README.md", "CHANGELOG.md", ".roomodes"]) {
    const abs = path.join(ROOT, name);
    if (fs.existsSync(abs)) out.push(toRel(abs));
  }
  for (const abs of walk(path.join(ROOT, ".roo"), [])) {
    if (/\.(xml|md)$/i.test(abs) && /\/rules(?:-[^/]+)?\//.test(abs.replace(/\\/g, "/"))) out.push(toRel(abs));
  }
  return [...new Set(out)].sort();
}

function docTypeOf(rel) {
  if (rel.startsWith("architecture/")) return "architecture";
  if (rel.startsWith("plans/")) return "plan";
  if (rel.startsWith("docs/")) return "docs";
  if (rel === "README.md" || rel === "CHANGELOG.md") return "root";
  if (rel.startsWith(".roo/") || rel === ".roomodes") return "roo";
  return "doc";
}
function fileConceptOf(rel) {
  return "concept:file:" + rel.replace(/[^A-Za-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
}

function mdClean(s) {
  return String(s || "").replace(/`+/g, "").replace(/\*\*|__/g, "").replace(/\s+/g, " ").trim();
}
function snippet(text, n = 56) {
  let first = "";
  for (const ln of String(text || "").split("\n")) {
    if (ln.trim()) { first = ln.trim(); break; }
  }
  first = mdClean(first.replace(/^#{1,6}\s+/, "")) || mdClean(text);
  return first.slice(0, n).replace(/[\s,;:\-.]+$/, "") + (first.length > n ? "…" : "");
}
function cellsOf(row) {
  return row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => mdClean(c));
}

const LIST_RE = /^(\s{0,3})([-*+]|\d+[.)])\s+/;
const HEAD_RE = /^(#{1,6})\s+(.+?)\s*$/;
const SEP_RE = /^\s*\|?[\s:|-]+\|?\s*$/;
const HR_RE = /^\s*([-*_]\s*){3,}$/;
const SHELL_START = /^(?:cd\s|printf\s|awk\s|python3?\s|pytest\b|pip\b|NOBUILD=|ROOT=|ls\s|for\s+\w+\s+in\s|grep\s|bash\s|sh\s|\/mnt\/|node\s|git\s|cat\s|echo\s|mkdir\s|cp\s|mv\s|rm\s|sqlite3\s|curl\s|wget\s|chmod\s|touch\s|export\s|source\s)/;

function headingKind(h) {
  h = String(h || "").toLowerCase();
  if (/\bgotchas?\b|\bpitfalls?\b|\bcommon (?:issues|pitfalls|errors|problems)\b|\brisks?\b|\bknown (?:issues|problems)\b/.test(h)) return "gotcha";
  if (/\brules?\b|\bconstraints?\b|\brequirements?\b|\benforcement\b|\bprinciples?\b/.test(h)) return "rule";
  if (/\bprocedure\b|\bworkflow\b|\bsteps?\b|\bprocess\b|\bplan\b|\bimplementation\b|\bchecklist\b|\bguide\b|\bprotocol\b/.test(h)) return "procedure";
  if (/\bresults?\b|\bfindings?\b|\boutcomes?\b|\bmeasured\b/.test(h)) return "result";
  if (/\bquestions?\b|\bgaps?\b|\bopen issues?\b/.test(h)) return "question";
  if (/\bdecisions?\b/.test(h)) return "decision";
  return "note";
}
function classifyText(text, heading, isItem) {
  const t = String(text || "").trim();
  if (/\bdarkdelve_(query|status|topic|step_check)\b|\bmosan_(note|node|link|state|read|closeout|review|propose)\b/.test(t) && (isItem || t.length <= 350)) return "query";
  if (t.length <= 300 && /^(?:[-*+]\s+|\d+[.)]\s+)?(?:cd|python3?|pytest|pip|node|npm|git|bash|sh|mkdir|cp|mv|rm|cat|grep|find|sqlite3|curl|wget|awk|sed|ls|chmod|touch|source|export)\b/.test(t)) return "command";
  if (/^(?:[-*+]\s+)?(?:\*\*[^*\n]{2,80}\.\*\*|Never:|Always:|Do not\b|Don't\b|Must\b)/.test(t)) return "rule";
  return headingKind(heading);
}

// ---- splitting helpers ----------------------------------------------------

function splitLongSpan(doc, start, end, limit) {
  const text = doc.slice(start, end);
  if (text.length <= limit) return [[start, end]];
  const cuts = [];
  const re = /[.!?](?:["')\]]+)?\s+/g;
  let m;
  while ((m = re.exec(text))) {
    const p = m.index + m[0].length;
    const nxt = text.slice(p, p + 3);
    if (nxt.startsWith("\n") || /^[A-Z`*(0-9\["']/.test(nxt)) cuts.push(p);
  }
  if (!cuts.length) {
    const out = [];
    for (let i = 0; i < text.length; i += limit) out.push([start + i, Math.min(start + i + limit, end)]);
    return out;
  }
  const bounds = [0, ...cuts, text.length];
  const pieces = [];
  let cs = 0, ce = 0;
  for (let i = 0; i < bounds.length - 1; i++) {
    const s = bounds[i], e = bounds[i + 1];
    if (ce === 0) { cs = s; ce = e; }
    else if (e - cs <= limit) ce = e;
    else { pieces.push([cs, ce]); cs = s; ce = e; }
  }
  pieces.push([cs, ce]);
  const out = [];
  for (const [s, e] of pieces) {
    let a = start + s, b = start + e;
    while (a < b && /\s/.test(doc[a])) a++;
    while (b > a && /\s/.test(doc[b - 1])) b--;
    if (a < b) out.push([a, b]);
  }
  return out.length ? out : [[start, end]];
}

// Split plain text (roomodes block scalar) into short units.
function splitPlainText(text) {
  const paras = String(text || "").replace(/\r\n/g, "\n").split(/\n\s*\n/).map((s) => s.trim()).filter(Boolean);
  const blocks = [];
  for (const para of paras) {
    const lines = para.split("\n");
    const itemLines = lines.filter((l) => LIST_RE.test(l));
    if (itemLines.length && lines.every((l) => LIST_RE.test(l) || /^\s+/.test(l))) {
      const base = Math.min(...itemLines.map((l) => l.match(/^\s*/)[0].length));
      let cur = null;
      const flush = () => { if (cur) { blocks.push(cur.join("\n").trim()); cur = null; } };
      for (const l of lines) {
        if (LIST_RE.test(l) && l.match(/^\s*/)[0].length === base) { flush(); cur = [l]; }
        else if (cur) cur.push(l);
        else cur = [l];
      }
      flush();
    } else blocks.push(para);
  }
  const out = [];
  for (const b of blocks) {
    if (b.length <= LIMIT_CHARS) { out.push(b); continue; }
    const cuts = [];
    const re = /[.!?](?:["')\]]+)?\s+/g;
    let m;
    while ((m = re.exec(b))) cuts.push(m.index + m[0].length);
    if (!cuts.length) { for (let i = 0; i < b.length; i += LIMIT_CHARS) out.push(b.slice(i, i + LIMIT_CHARS).trim()); continue; }
    const bounds = [0, ...cuts, b.length];
    let cs = 0, ce = 0;
    for (let i = 0; i < bounds.length - 1; i++) {
      const s = bounds[i], e = bounds[i + 1];
      if (ce === 0) { cs = s; ce = e; }
      else if (e - cs <= LIMIT_CHARS) ce = e;
      else { out.push(b.slice(cs, ce).trim()); cs = s; ce = e; }
    }
    out.push(b.slice(cs, ce).trim());
  }
  return out.filter(Boolean);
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
  for (const m of merged) covered += Math.max(0, m[1] - m[0]);
  return { covered, total, pct: total ? Math.round((covered / total) * 1000) / 10 : 0 };
}
function lineMap(raw) {
  const offs = [0];
  for (let i = 0; i < raw.length; i++) if (raw[i] === "\n") offs.push(i + 1);
  return offs;
}
function lineAt(offs, pos) {
  let lo = 0, hi = offs.length - 1;
  while (lo < hi) { const mid = Math.ceil((lo + hi) / 2); if (offs[mid] <= pos) lo = mid; else hi = mid - 1; }
  return lo + 1;
}

// ---- Markdown splitter ----------------------------------------------------

function splitMarkdownDoc(doc, rel) {
  const lines = doc.split("\n");
  const offs = [];
  let pos = 0;
  for (const l of lines) { offs.push(pos); pos += l.length + 1; }
  const lineEnd = (i) => offs[i] + lines[i].length;
  const n = lines.length;
  const units = [];
  const stack = [];
  let seq = 0;
  const gotchaFile = rel === "architecture/gotchas.md";

  function headingOf() { return stack.length ? stack[stack.length - 1] : null; }
  function hdTitle() { const h = headingOf(); return h ? h.title : ""; }
  function hdLevel() { const h = headingOf(); return h ? h.level : 0; }
  function addUnit(u) {
    u.key = String(++seq).padStart(4, "0");
    const h = headingOf();
    u.headingKey = u.headingKey != null ? u.headingKey : (h ? h.key : null);
    u.heading = u.heading != null ? u.heading : (h ? h.title : "");
    if (u.start == null) throw new Error("unit without start: " + u.title);
    units.push(u);
    return u;
  }
  function classifyFor(text, isItem) {
    if (gotchaFile && hdLevel() >= 2) return "gotcha";
    const k = classifyText(text, hdTitle(), isItem);
    return k === "note" && gotchaFile && hdLevel() >= 2 ? "gotcha" : k;
  }
  function emitText(kind, start, end, opts = {}) {
    const raw = doc.slice(start, end).replace(/\n+$/, "");
    if (!raw.trim()) return null;
    const hd = opts.heading != null ? opts.heading : hdTitle();
    const sn = snippet(raw);
    let title = opts.title;
    if (!title) title = hd && sn && !mdClean(hd).startsWith(sn.replace(/…$/, "")) ? hd + " — " + sn : (hd || sn);
    return addUnit({
      kind, title: String(title).slice(0, 140), text: raw, start, end: start + raw.length,
      lineStart: opts.lineStart, lineEnd: opts.lineEnd, tags: opts.tags || [], heading: hd,
    });
  }
  function emitSplit(kind, start, end, opts = {}) {
    const spans = splitLongSpan(doc, start, end, LIMIT_CHARS);
    const out = [];
    spans.forEach(([s, e], k) => {
      const o = { ...opts };
      if (!o.title) {
        const raw = doc.slice(s, e).replace(/\n+$/, "");
        const hd = opts.heading != null ? opts.heading : hdTitle();
        const sn = snippet(raw);
        o.title = hd && sn && !mdClean(hd).startsWith(sn.replace(/…$/, "")) ? hd + " — " + sn : (hd || sn);
        if (spans.length > 1) o.title += " (" + (k + 1) + "/" + spans.length + ")";
      }
      const u = emitText(kind, s, e, o);
      if (u) out.push(u);
    });
    return out;
  }

  let i = 0;
  if (lines.length && lines[0].trim() === "---") {
    let j = 1;
    while (j < n && lines[j].trim() !== "---") j++;
    if (j < n) {
      emitSplit("note", offs[0], lineEnd(j), { title: "Front matter — " + rel, tags: ["front-matter"], heading: "" });
      i = j + 1;
    }
  }

  while (i < n) {
    const ln = lines[i];
    if (!ln.trim()) { i++; continue; }
    if (HR_RE.test(ln)) { i++; continue; }

    const hm = HEAD_RE.exec(ln.trimEnd());
    if (hm) {
      const lvl = hm[1].length, title = hm[2].trim();
      while (stack.length && stack[stack.length - 1].level >= lvl) stack.pop();
      const parent = stack.length ? stack[stack.length - 1] : null;
      const u = addUnit({
        kind: "doc-map", title, text: ln.trimEnd(), start: offs[i], end: lineEnd(i),
        lineStart: i + 1, lineEnd: i + 1, tags: ["doc-map"], heading: title,
        level: lvl, parentKey: parent ? parent.key : null, headingKey: parent ? parent.key : null,
      });
      stack.push({ level: lvl, key: u.key, title });
      i++;
      continue;
    }

    if (ln.trim().startsWith("```")) {
      const lang = ln.trim().replace(/^`+/, "").replace(/`+$/, "").trim();
      let j = i + 1;
      while (j < n && !lines[j].trim().startsWith("```")) j++;
      const close = Math.min(j, n - 1);
      const inner = [];
      for (let k = i + 1; k < close; k++) inner.push({ line: k, text: lines[k] });
      const firstCode = inner.find((x) => x.text.trim() && !x.text.trim().startsWith("#"));
      const shell = /^(bash|sh|shell|zsh)$/i.test(lang) || (!!firstCode && SHELL_START.test(firstCode.text.trim()));
      const hd = hdTitle();
      if (shell) {
        const groups = [];
        let cur = [];
        let loopDepth = 0;
        let heredoc = null;
        const flush = () => { if (cur.length) { groups.push(cur); cur = []; } };
        for (const x of inner) {
          const t = x.text;
          if (heredoc) { cur.push(x); if (t.trim() === heredoc) heredoc = null; continue; }
          if (!t.trim()) { flush(); continue; }
          const trim = t.trim();
          const isComment = trim.startsWith("#");
          const prev = cur.length ? cur[cur.length - 1].text : "";
          const cont = prev.trimEnd().endsWith("\\") || /^\s/.test(t) || loopDepth > 0;
          const isPureAssign = (v) => /^[a-z_][A-Za-z0-9_]*=\S*(\s+#.*)?$/.test(v);
          const hasCmd = cur.some((c) => {
            const v = c.text.trim();
            if (!v || v.startsWith("#")) return false;
            return !isPureAssign(v);
          });
          if (hasCmd && !cont && !isComment && !isPureAssign(trim)) flush();
          cur.push(x);
          const hdMatch = trim.match(/<<-?\s*['"]?([A-Za-z_][A-Za-z0-9_]*)['"]?/);
          if (hdMatch) heredoc = hdMatch[1];
          if (/^for\b/.test(trim)) loopDepth++;
          if (/^done\b/.test(trim) && loopDepth > 0) loopDepth--;
        }
        flush();
        let prevKey = null;
        for (const g of groups) {
          const s = offs[g[0].line], e = lineEnd(g[g.length - 1].line);
          const firstCmd = g.map((x) => x.text.trim()).find((t) => t && !t.startsWith("#")) || g[0].text.trim();
          const u = emitText("command", s, e, {
            title: (hd ? hd + " — " : "") + snippet(firstCmd),
            tags: ["command", "run"], lineStart: g[0].line + 1, lineEnd: g[g.length - 1].line + 1,
          });
          if (u) { if (prevKey) units.find((x) => x.key === prevKey).nextKey = u.key; prevKey = u.key; }
        }
      } else {
        const sAll = offs[i], eAll = lineEnd(close);
        if (eAll - sAll <= 1200) {
          emitText("code", sAll, eAll, {
            title: (hd ? hd + " — " : "") + "code: " + snippet(inner[0] ? inner[0].text : ln),
            tags: ["code", "template"], lineStart: i + 1, lineEnd: close + 1,
          });
        } else {
          // Split long code blocks by blank lines, then by line groups <= 900 chars.
          let gStart = i, gEnd = i;
          const chunks = [];
          let cur = [], curStart = i, curChars = 0;
          for (let k = i; k <= close; k++) {
            const l = lines[k];
            const add = l.length + 1;
            if (cur.length && curChars + add > 900) { chunks.push([curStart, cur[cur.length - 1]]); cur = []; curChars = 0; }
            if (!cur.length) curStart = k;
            cur.push(k); curChars += add;
          }
          if (cur.length) chunks.push([curStart, cur[cur.length - 1]]);
          for (const [a, b] of chunks) {
            emitSplit("code", offs[a], lineEnd(b), {
              title: (hd ? hd + " — " : "") + "code", tags: ["code", "template"],
              lineStart: a + 1, lineEnd: b + 1,
            });
          }
        }
      }
      i = close + 1;
      continue;
    }

    if (ln.trimStart().startsWith("|")) {
      const nxt = i + 1 < n ? lines[i + 1] : "";
      if (SEP_RE.test(nxt) && nxt.includes("-")) {
        let j = i + 2;
        const rows = [];
        while (j < n) {
          if (lines[j].trimStart().startsWith("|") && lines[j].trim() !== "") { rows.push(j); j++; continue; }
          if (lines[j].trim() === "" && j + 1 < n && lines[j + 1].trimStart().startsWith("|") && lines[j + 1].trim() !== "") { j++; continue; }
          break;
        }
        const hd = hdTitle();
        emitText("table-intro", offs[i], lineEnd(i + 1), {
          title: (hd ? hd + " — " : "") + "table", tags: ["table", "table-intro"],
          lineStart: i + 1, lineEnd: i + 2,
        });
        for (const r of rows) {
          const cl = cellsOf(lines[r]);
          const first = cl.slice(0, 2).filter(Boolean).join(" : ");
          emitText("table-row", offs[r], lineEnd(r), {
            title: ((hd ? hd + " — " : "") + (first || snippet(lines[r]))).slice(0, 140),
            tags: ["table", "table-row"], lineStart: r + 1, lineEnd: r + 1,
          });
        }
        i = j;
        continue;
      }
    }

    if (LIST_RE.test(ln)) {
      const baseIndent = ln.match(/^\s*/)[0].length;
      const items = [];
      let cur = null, j = i;
      while (j < n) {
        const l = lines[j];
        if (!l.trim()) {
          let k = j + 1;
          while (k < n && !lines[k].trim()) k++;
          if (k >= n) break;
          const nxtL = lines[k];
          const ind = nxtL.match(/^\s*/)[0].length;
          const isItem = LIST_RE.test(nxtL) && ind === baseIndent;
          const isHeading = HEAD_RE.test(nxtL.trimEnd()) || nxtL.trim().startsWith("```") || nxtL.trimStart().startsWith("|");
          if (isItem || (!isHeading && ind > baseIndent)) { j = k; continue; }
          break;
        }
        if (HEAD_RE.test(l.trimEnd()) || l.trim().startsWith("```") || l.trimStart().startsWith("|")) break;
        const ind = l.match(/^\s*/)[0].length;
        const m = LIST_RE.exec(l);
        if (m && ind === baseIndent) { cur = { start: j, end: j }; items.push(cur); }
        else if (cur) cur.end = j;
        else break;
        j++;
      }
      for (const it of items) {
        const s = offs[it.start], e = lineEnd(it.end);
        const txt = doc.slice(s, e);
        const kind = classifyFor(txt, true);
        emitSplit(kind, s, e, {
          tags: kind === "query" ? ["query", "mcp"] : [kind],
          lineStart: it.start + 1, lineEnd: it.end + 1,
        });
      }
      i = j;
      continue;
    }

    let j = i + 1;
    while (j < n) {
      const l = lines[j];
      if (!l.trim()) break;
      if (HEAD_RE.test(l.trimEnd()) || l.trim().startsWith("```") || l.trimStart().startsWith("|") || LIST_RE.test(l)) break;
      j++;
    }
    const s = offs[i], e = lineEnd(j - 1);
    const raw = doc.slice(s, e);
    if (HR_RE.test(raw.trim())) { i = j; continue; }
    const kind = classifyFor(raw, false);
    emitSplit(kind, s, e, { tags: kind === "query" ? ["query", "mcp"] : [kind], lineStart: i + 1, lineEnd: j });
    i = j;
  }

  return { lines, offs, units };
}

// ---- XML (Roo rule) splitter ---------------------------------------------

const XML_BLOCK_TAGS = new Set([
  "principle", "pitfall", "rule", "item", "convention", "criterion", "condition",
  "gotcha", "pattern", "example", "scenario", "decision_point", "takeaway", "strategy", "step",
]);
const XML_KIND = {
  rule: "rule", principle: "rule", pitfall: "gotcha", gotcha: "gotcha", item: "rule",
  convention: "rule", criterion: "rule", condition: "rule", checkpoint: "rule", check: "rule",
  fix: "rule", fix_rules: "rule", correct_approach: "rule", takeaway: "rule",
  step: "procedure", action: "procedure", strategy: "procedure", pattern: "procedure",
  example: "note", scenario: "note", decision_point: "question", question: "question",
  code: "code", template: "code", tool: "tool",
};

function buildXmlTree(raw) {
  const re = /<!--[\s\S]*?-->|<\?[\s\S]*?\?>|<\/?([A-Za-z_][\w-]*)(?:\s[^<>]*?)?(\/?)>/g;
  const root = { name: "#root", start: 0, openEnd: 0, innerStart: 0, innerEnd: raw.length, end: raw.length, children: [], parent: null };
  const stack = [root];
  let m;
  while ((m = re.exec(raw))) {
    const text = m[0];
    if (text.startsWith("<!--") || text.startsWith("<?")) continue;
    const closing = text.startsWith("</");
    const name = m[1];
    const selfClose = m[2] === "/";
    if (closing) {
      for (let k = stack.length - 1; k >= 1; k--) {
        if (stack[k].name === name) {
          const node = stack[k];
          node.innerEnd = m.index;
          node.end = m.index + text.length;
          stack.length = k;
          break;
        }
      }
    } else {
      const parent = stack[stack.length - 1];
      const node = {
        name, start: m.index, openEnd: m.index + text.length,
        innerStart: m.index + text.length, innerEnd: m.index + text.length,
        end: m.index + text.length, children: [], parent,
      };
      parent.children.push(node);
      if (!selfClose) stack.push(node);
    }
  }
  return root;
}
function cleanXml(s) {
  return String(s || "").replace(/<[^>]+>/g, " ").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&").replace(/\s+/g, " ").trim();
}
function firstXmlChildText(node, raw, names) {
  for (const c of node.children) {
    if (names.includes(c.name)) {
      const t = cleanXml(raw.slice(c.innerStart, c.innerEnd));
      if (t) return t;
    }
  }
  return "";
}

function parseXmlDoc(rel, raw, mode) {
  const root = buildXmlTree(raw);
  const lm = lineMap(raw);
  const units = [];
  let seq = 0;

  function emitRange(a, b, kind, tag, titleBase) {
    while (a < b && /\s/.test(raw[a])) a++;
    while (b > a && /\s/.test(raw[b - 1])) b--;
    if (a >= b) return;
    const text = raw.slice(a, b);
    const title = titleBase || snippet(cleanXml(text), 70);
    units.push({
      key: String(++seq).padStart(4, "0"),
      kind, title: `${tag}: ${title}`.slice(0, 140), text,
      start: a, end: b, lineStart: lineAt(lm, a), lineEnd: lineAt(lm, b - 1),
      heading: tag, tags: [tag, kind],
    });
  }
  function emitSpan(node, kind) {
    let a = node.start, b = node.end;
    while (a < b && /\s/.test(raw[a])) a++;
    while (b > a && /\s/.test(raw[b - 1])) b--;
    if (a >= b) return;
    const tag = node.name;
    const title = snippet(firstXmlChildText(node, raw, ["name", "title", "description", "question", "condition", "scenario"]) || cleanXml(raw.slice(a, b)), 70);
    if (b - a <= XML_BLOCK_CHARS) { emitRange(a, b, kind, tag, title); return; }
    let i = a, part = 0;
    while (i < b) {
      let end = Math.min(b, i + 900);
      if (end < b) { const nl = raw.lastIndexOf("\n", end); if (nl > i + 200) end = nl; }
      emitRange(i, end, kind, tag, `${title} (${part + 1})`);
      part++;
      i = end;
      while (i < b && /\s/.test(raw[i])) i++;
    }
  }
  function walk(node) {
    if (node.name === "#root") { for (const c of node.children) walk(c); return; }
    const rawLen = node.end - node.start;
    if (node.children.length === 0) {
      const inner = raw.slice(node.innerStart, node.innerEnd);
      if (inner.trim()) emitSpan(node, XML_KIND[node.name] || "note");
      return;
    }
    if (XML_BLOCK_TAGS.has(node.name) && rawLen <= XML_BLOCK_CHARS) {
      emitSpan(node, XML_KIND[node.name] || "note");
      return;
    }
    for (const c of node.children) walk(c);
  }
  walk(root);
  return { units };
}

// ---- .roomodes parser -----------------------------------------------------

const MODE_KEYS = new Set(["roleDefinition", "whenToUse", "customInstructions"]);
function parseRoomodes(raw) {
  const lines = raw.split("\n");
  const starts = [];
  for (let i = 0; i < lines.length; i++) {
    const m = /^\s+-\s+slug:\s*(\S+)\s*$/.exec(lines[i]);
    if (m) starts.push({ index: i, slug: m[1] });
  }
  const modes = [];
  for (let k = 0; k < starts.length; k++) {
    const start = starts[k].index;
    const end = k + 1 < starts.length ? starts[k + 1].index : lines.length;
    const block = lines.slice(start, end);
    const slug = starts[k].slug;
    const keyRe = /^ {4}([A-Za-z_][\w-]*):(?:\s*(.*))?$/;
    const keys = [];
    let cur = null;
    for (let i = 1; i < block.length; i++) {
      const m = keyRe.exec(block[i]);
      if (m) {
        if (cur) keys.push(cur);
        cur = { key: m[1], headerLine: i, value: (m[2] || "").trim(), lines: [block[i]], contentLines: [] };
        continue;
      }
      if (cur) {
        cur.lines.push(block[i]);
        cur.contentLines.push(block[i]);
      }
    }
    if (cur) keys.push(cur);
    const nameKey = keys.find((x) => x.key === "name");
    const title = (nameKey && nameKey.value) || slug;
    const headerParts = [block[0].trimEnd()];
    for (const key of keys) {
      if (["name", "groups", "source"].includes(key.key)) headerParts.push(...key.lines);
    }
    const headerText = headerParts.join("\n").replace(/\s+$/, "");
    const units = [];
    for (const key of keys) {
      if (!MODE_KEYS.has(key.key)) continue;
      let content;
      if (key.value && !/^[|>]/.test(key.value)) {
        content = [key.value, ...key.contentLines].join("\n").trim();
      } else {
        const nonEmpty = key.contentLines.filter((l) => l.trim());
        const minIndent = nonEmpty.length ? Math.min(...nonEmpty.map((l) => l.match(/^ */)[0].length)) : 0;
        content = key.contentLines.map((l) => l.slice(minIndent)).join("\n").trim();
      }
      if (!content) continue;
      for (const piece of splitPlainText(content)) {
        let kind = classifyText(piece, key.key === "whenToUse" ? "when to use" : "rules", false);
        if (key.key === "whenToUse" && kind === "procedure") kind = "note";
        if (key.key !== "whenToUse" && kind === "note" && /^(You |Do not|Never|Always|Read |Use |Run |Keep |Report |Check |Treat |Build |Work |Follow )/.test(piece)) kind = "rule";
        units.push({
          key: key.key + ":" + units.length,
          keyName: key.key,
          kind,
          title: ((key.key === "roleDefinition" ? "Role" : key.key === "whenToUse" ? "When to use" : "Instructions") + ": " + snippet(piece, 60)).slice(0, 140),
          text: piece,
          tags: ["mode:" + slug, "mode-" + key.key.toLowerCase(), "roo-mode-unit", kind],
        });
      }
    }
    modes.push({ slug, title, headerText, lineStart: start + 1, lineEnd: end, units });
  }
  return modes;
}

// ---- references -----------------------------------------------------------

function addReferenceEdges(edges, rel, text, ownPlanId, limit = 12) {
  const dir = path.posix.dirname(rel);
  const refs = new Set();
  const tryAdd = (raw) => {
    let s = String(raw || "").trim();
    if (!s || /^(?:https?:|mailto:|#|data:)/i.test(s)) return;
    s = s.replace(/^<|>$/g, "").split("#")[0].trim();
    s = s.replace(/(\.[A-Za-z0-9]+):\d+(?:-\d+)?$/, "$1");
    if (!s) return;
    const candidates = [path.resolve(ROOT, dir, s), path.resolve(ROOT, s.replace(/^\/+/, ""))];
    for (const abs of candidates) {
      if (!abs.startsWith(ROOT + path.sep)) continue;
      let target = abs;
      const logical = path.relative(ROOT, abs).split(path.sep).join("/");
      if (!fs.existsSync(target)) {
        const alt = path.join(ROOT, ARCHIVE_REL, logical);
        if (!fs.existsSync(alt)) continue;
        target = alt;
      }
      if (!fs.statSync(target).isFile()) continue;
      if (logical !== rel) refs.add("file:" + logical);
      return;
    }
  };
  let m;
  const linkRe = /\[[^\]]*\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g;
  while ((m = linkRe.exec(text))) tryAdd(m[1]);
  const codeRe = /`([^`\n]+)`/g;
  while ((m = codeRe.exec(text))) {
    const t = m[1].trim();
    if (/^[\w./-]+\.(?:py|md|ya?ml|json|txt|html|xml|db)$/i.test(t) || /^(?:plans|architecture|docs|src|tests|config|tools|playtest)\/[\w./-]+$/.test(t)) tryAdd(t);
  }
  const planRe = /(?<![A-Za-z0-9_])(FUZION-[A-Z]+-\d+|INV-U-KEY-\d+|T-\d{4}(?:-\d+){2,3}|FZ-\d+|CB-\d+|BF-\d+)(?![\d-])/g;
  const plans = new Set();
  while ((m = planRe.exec(text))) {
    if (m[1] !== ownPlanId) plans.add(m[1]);
  }
  let added = 0;
  for (const r of refs) {
    if (added >= limit) break;
    edges.push({ rel: "see_also", dst: r });
    added++;
  }
  for (const p of plans) {
    if (added >= limit + 6) break;
    edges.push({ rel: "references", dst: "concept:plan:" + p });
  }
}

// ---- DB helpers -----------------------------------------------------------

function openDb() {
  if (!fs.existsSync(store.dbPath())) return null;
  const { DatabaseSync } = require("node:sqlite");
  const d = new DatabaseSync(store.dbPath());
  d.exec("PRAGMA busy_timeout=5000");
  return d;
}
function findFileNode(rel) {
  const d = openDb();
  if (!d) return null;
  try {
    return d.prepare(
      "SELECT id FROM nodes WHERE project=? AND type='node' AND kind='resource-file-graph' AND json_extract(body,'$.meta.path')=? LIMIT 1"
    ).get(store.slugOf(PROJECT), rel) || null;
  } finally { d.close(); }
}
function nodeIdByTag(tag, kind) {
  const d = openDb();
  if (!d) return null;
  try {
    const sql = "SELECT n.id FROM nodes n JOIN tags t ON t.project=n.project AND t.node_id=n.id WHERE n.project=? AND t.tag=?" + (kind ? " AND n.kind=?" : "") + " ORDER BY n.seq DESC LIMIT 1";
    const params = kind ? [store.slugOf(PROJECT), tag, kind] : [store.slugOf(PROJECT), tag];
    const r = d.prepare(sql).get(...params);
    return r ? r.id : null;
  } finally { d.close(); }
}
function fetchStepMap() {
  const map = {};
  for (const s of PROCESS_STEPS) map[s.slug] = nodeIdByTag("step:" + s.slug, "procedure");
  return map;
}
function resetIngestGraph() {
  const d = openDb();
  if (!d) return { nodes: 0, edges: 0, tags: 0 };
  const s = store.slugOf(PROJECT);
  try {
    const rows = d.prepare(
      "SELECT id FROM nodes WHERE project=? AND type='node' AND (model=? OR json_extract(body,'$.meta.source')='ingest.js' OR json_extract(body,'$.meta.plan')='ingest.js')"
    ).all(s, MODEL);
    const ids = rows.map((r) => r.id);
    if (!ids.length) return { nodes: 0, edges: 0, tags: 0 };
    const chunks = [];
    for (let i = 0; i < ids.length; i += 400) chunks.push(ids.slice(i, i + 400));
    let edges = 0, tags = 0, nodes = 0;
    d.exec("BEGIN IMMEDIATE");
    try {
      for (const ch of chunks) {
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

// ---- process seed ---------------------------------------------------------

function seedProcess() {
  const existingHub = nodeIdByTag("darkdelve-process", "procedure");
  const existingSteps = fetchStepMap();
  const allExist = existingHub && PROCESS_STEPS.every((s) => existingSteps[s.slug]);
  if (allExist) return { created: false, steps: PROCESS_STEPS.length, map: existingSteps, hubId: existingHub };

  const hub = store.appendGenericNode(PROJECT, {
    kind: "procedure",
    text: HUB_TEXT,
    tags: ["darkdelve-process", "process-hub"],
    meta: {
      role: "hub", concept: "concept:process:dev", title: "DarkDelve development process",
      source: "ingest.js", edges: [{ rel: "is_a", dst: "concept:process:dev" }],
    },
    model: MODEL,
  });
  const map = {};
  for (const step of PROCESS_STEPS) {
    const rec = store.appendGenericNode(PROJECT, {
      kind: "procedure",
      text: step.text,
      tags: ["process-step", "step:" + step.slug],
      meta: {
        role: "step", step: step.slug, title: step.title, concept: "concept:process:dev",
        source: "ingest.js",
        edges: [
          { rel: "part_of", dst: hub.id },
          { rel: "is_a", dst: "concept:process:dev" },
          { rel: "about", dst: "concept:step:" + step.slug },
        ],
      },
      model: MODEL,
    });
    map[step.slug] = rec.id;
    store.addEdge(PROJECT, hub.id, "has_step", rec.id);
  }
  for (let i = 0; i + 1 < PROCESS_STEPS.length; i++) {
    store.addEdge(PROJECT, map[PROCESS_STEPS[i].slug], "next", map[PROCESS_STEPS[i + 1].slug]);
  }
  return { created: true, steps: PROCESS_STEPS.length, map, hubId: hub.id };
}

// ---- markdown ingest ------------------------------------------------------

function planStatusOf(text) {
  const m = /^[ \t]*(?:[-*][ \t]+)?(?:\*\*)?Status:?(?:\*\*)?[ \t]*(.+)$/im.exec(text);
  if (!m) return null;
  return m[1].trim().replace(/\s+/g, " ").slice(0, 160);
}
function statusTagOf(status) {
  if (!status) return null;
  const w = /^[A-Za-z][A-Za-z-]*/.exec(status);
  return w ? "status:" + w[0].toLowerCase() : null;
}

function ingestMarkdown(rel, counts, stepMap) {
  const raw = fs.readFileSync(sourceAbs(rel), "utf8");
  const docType = docTypeOf(rel);
  const planId = docType === "plan" ? taxonomy.planIdOf(rel) : null;
  const fileConcept = fileConceptOf(rel);
  const isRoo = docType === "roo";
  const rooMode = isRoo ? (taxonomy.modeOfRooPath(rel) || "global") : null;
  const rooSteps = isRoo ? taxonomy.stepsForMode(rooMode).filter((s) => stepMap && stepMap[s]) : [];
  const parsed = splitMarkdownDoc(raw, rel);
  const units = parsed.units;
  const cov = coverageOf(units.map((u) => [u.start, u.end]), raw.length);
  const long = units.filter((u) => u.text.length > 1200);
  counts.longUnits.push(...long.map((u) => ({ path: rel, kind: u.kind, chars: u.text.length, title: u.title })));
  if (raw.length) counts.coverage.push({ path: rel, pct: cov.pct });
  if (DRY) {
    counts.unitsCreated += units.length;
    for (const u of units) counts.byKind[u.kind] = (counts.byKind[u.kind] || 0) + 1;
    return { planned: true, units: units.length, coveragePct: cov.pct };
  }
  if (findFileNode(rel)) { counts.filesSkipped++; return { skipped: true, units: units.length }; }

  const fileDigest = sha(raw);
  const headings = parsed.lines.map((l) => l.trimEnd()).filter((l) => HEAD_RE.test(l)).map((l) => HEAD_RE.exec(l)[2].trim());
  const firstHeading = headings[0] || path.posix.basename(rel);
  const status = docType === "plan" ? planStatusOf(raw) : null;
  const gated = docType === "plan" && ((status && /\bGATED\b|DO NOT IMPLEMENT/i.test(status)) || /\bGATED\b/i.test(raw.slice(0, 400)));
  const recs = [];
  const keyToId = {};
  for (const u of units) {
    const systems = taxonomy.inferSystems((u.heading || "") + "\n" + u.text);
    const tags = ["path:" + rel, "doctype:" + docType, u.kind, ...(u.tags || [])];
    if (planId) tags.push("plan:" + planId);
    if (isRoo) tags.push("mode:" + rooMode);
    for (const s of systems) tags.push("system:" + s);
    const edges = [{ rel: "is_a", dst: fileConcept }];
    if (planId) edges.push({ rel: "about", dst: "concept:plan:" + planId });
    if (isRoo) edges.push({ rel: "about", dst: "concept:mode:" + rooMode });
    for (const s of systems) edges.push({ rel: "about", dst: "concept:system:" + s });
    for (const step of rooSteps) edges.push({ rel: "part_of", dst: stepMap[step] });
    addReferenceEdges(edges, rel, u.text, planId);
    const meta = {
      path: rel, archivePath: archivedPathOf(rel), docType, source: "ingest.js", plan: "ingest.js",
      key: u.key, title: u.title, kindHint: u.kind, heading: u.heading || "",
      level: u.level || 0, span: [u.start, u.end], lineSpan: [u.lineStart || 0, u.lineEnd || 0],
      textSha256: sha(u.text), fileSha256: fileDigest, planId: planId || null,
      concept: fileConcept, edges,
    };
    const rec = store.appendGenericNode(PROJECT, {
      kind: u.kind, text: u.text, files: [rel], tags: [...new Set(tags)], meta, model: MODEL,
    });
    keyToId[u.key] = rec.id;
    recs.push({ id: rec.id, key: u.key, title: u.title, kind: u.kind, textSha256: meta.textSha256 });
    counts.byKind[u.kind] = (counts.byKind[u.kind] || 0) + 1;
  }
  // key edges (heading maps and command sequences)
  let keyEdges = 0;
  for (const u of units) {
    const src = keyToId[u.key];
    if (!src) continue;
    if (u.parentKey && keyToId[u.parentKey]) keyEdges += store.addEdge(PROJECT, src, "part_of", keyToId[u.parentKey]).created ? 1 : 0;
    if (u.headingKey && keyToId[u.headingKey] && u.headingKey !== u.parentKey) keyEdges += store.addEdge(PROJECT, src, "part_of", keyToId[u.headingKey]).created ? 1 : 0;
    if (u.nextKey && keyToId[u.nextKey]) keyEdges += store.addEdge(PROJECT, src, "next", keyToId[u.nextKey]).created ? 1 : 0;
  }
  // file node
  const fileSystems = taxonomy.inferSystems(headings.join("\n") + "\n" + firstHeading);
  const fileTags = ["resource-file", "path:" + rel, "doctype:" + docType, ...fileSystems.map((s) => "system:" + s)];
  if (planId) fileTags.push("plan:" + planId);
  if (isRoo) fileTags.push("mode:" + rooMode);
  if (statusTagOf(status)) fileTags.push(statusTagOf(status));
  if (gated) fileTags.push("gated");
  const fileEdges = recs.map((r) => ({ rel: "contains", dst: r.id }));
  fileEdges.push({ rel: "is_a", dst: fileConcept }, { rel: "about", dst: "concept:doctype:" + docType });
  if (planId) fileEdges.push({ rel: "about", dst: "concept:plan:" + planId });
  if (isRoo) fileEdges.push({ rel: "about", dst: "concept:mode:" + rooMode });
  for (const step of rooSteps) fileEdges.push({ rel: "part_of", dst: stepMap[step] });
  for (const s of fileSystems) fileEdges.push({ rel: "about", dst: "concept:system:" + s });
  const fileRec = store.appendGenericNode(PROJECT, {
    kind: "resource-file-graph",
    text: `${rel} as graph nodes (${recs.length} nodes, coverage ${cov.pct}%).`,
    files: [rel],
    tags: [...new Set(fileTags)],
    meta: {
      path: rel, archivePath: archivedPathOf(rel), docType, title: firstHeading, sha256: fileDigest, source: "ingest.js", plan: "ingest.js",
      coveragePct: cov.pct, coveredChars: cov.covered, lineCount: raw.split("\n").length,
      bytes: Buffer.byteLength(raw, "utf8"), nodes: recs, headings, planId: planId || null,
      status: status || null, gated: !!gated, edges: fileEdges,
    },
    model: MODEL,
  });
  let inFile = 0;
  for (const r of recs) inFile += store.addEdge(PROJECT, r.id, "in_file", fileRec.id).created ? 1 : 0;
  counts.filesCreated++;
  counts.unitsCreated += recs.length;
  return { created: true, fileNode: fileRec.id, units: recs.length, coveragePct: cov.pct, keyEdges, inFile };
}

// ---- Roo XML ingest -------------------------------------------------------

function ingestRooXml(rel, counts, stepMap) {
  const raw = fs.readFileSync(sourceAbs(rel), "utf8");
  const mode = taxonomy.modeOfRooPath(rel) || "global";
  const parsed = parseXmlDoc(rel, raw, mode);
  const units = parsed.units;
  const cov = coverageOf(units.map((u) => [u.start, u.end]), raw.length);
  const long = units.filter((u) => u.text.length > 1200);
  counts.longUnits.push(...long.map((u) => ({ path: rel, kind: u.kind, chars: u.text.length, title: u.title })));
  if (raw.length) counts.coverage.push({ path: rel, pct: cov.pct });
  if (DRY) {
    counts.unitsCreated += units.length;
    for (const u of units) counts.byKind[u.kind] = (counts.byKind[u.kind] || 0) + 1;
    return { planned: true, units: units.length, coveragePct: cov.pct };
  }
  if (findFileNode(rel)) { counts.filesSkipped++; return { skipped: true, units: units.length }; }

  const fileConcept = fileConceptOf(rel);
  const fileDigest = sha(raw);
  const steps = taxonomy.stepsForMode(mode).filter((s) => stepMap[s]);
  const recs = [];
  for (const u of units) {
    const systems = taxonomy.inferSystems(u.text);
    const tags = ["path:" + rel, "doctype:roo", "mode:" + mode, u.kind, ...u.tags];
    for (const s of systems) tags.push("system:" + s);
    const edges = [{ rel: "is_a", dst: fileConcept }, { rel: "about", dst: "concept:mode:" + mode }];
    for (const s of systems) edges.push({ rel: "about", dst: "concept:system:" + s });
    for (const step of steps) edges.push({ rel: "part_of", dst: stepMap[step] });
    const meta = {
      path: rel, docType: "roo", source: "ingest.js", plan: "ingest.js",
      key: u.key, title: u.title, xmlTag: u.tags[0], mode,
      span: [u.start, u.end], lineSpan: [u.lineStart, u.lineEnd],
      textSha256: sha(u.text), fileSha256: fileDigest, concept: fileConcept, edges,
    };
    const rec = store.appendGenericNode(PROJECT, {
      kind: u.kind, text: u.text, files: [rel], tags: [...new Set(tags)], meta, model: MODEL,
    });
    recs.push({ id: rec.id, key: u.key, title: u.title, kind: u.kind, textSha256: meta.textSha256 });
    counts.byKind[u.kind] = (counts.byKind[u.kind] || 0) + 1;
  }
  const systems = taxonomy.inferSystems(raw);
  const fileEdges = recs.map((r) => ({ rel: "contains", dst: r.id }));
  fileEdges.push({ rel: "is_a", dst: fileConcept }, { rel: "about", dst: "concept:mode:" + mode });
  for (const s of systems) fileEdges.push({ rel: "about", dst: "concept:system:" + s });
  for (const step of steps) fileEdges.push({ rel: "part_of", dst: stepMap[step] });
  const fileRec = store.appendGenericNode(PROJECT, {
    kind: "resource-file-graph",
    text: `${rel} as graph nodes (${recs.length} nodes, coverage ${cov.pct}%).`,
    files: [rel],
    tags: [...new Set(["resource-file", "path:" + rel, "doctype:roo", "mode:" + mode, ...systems.map((s) => "system:" + s)])],
    meta: {
      path: rel, archivePath: archivedPathOf(rel), docType: "roo", title: path.posix.basename(rel), sha256: fileDigest,
      source: "ingest.js", plan: "ingest.js", coveragePct: cov.pct, coveredChars: cov.covered,
      mode, nodes: recs, edges: fileEdges,
    },
    model: MODEL,
  });
  let inFile = 0;
  for (const r of recs) inFile += store.addEdge(PROJECT, r.id, "in_file", fileRec.id).created ? 1 : 0;
  counts.rooNodesCreated = (counts.rooNodesCreated || 0) + 1;
  counts.filesCreated++;
  counts.unitsCreated += recs.length;
  return { created: true, fileNode: fileRec.id, units: recs.length, coveragePct: cov.pct, inFile };
}

// ---- .roomodes ingest -----------------------------------------------------

function ingestRoomodes(rel, counts, stepMap) {
  const raw = fs.readFileSync(sourceAbs(rel), "utf8");
  const modes = parseRoomodes(raw);
  const unitCount = modes.reduce((n, m) => n + m.units.length, 0);
  if (DRY) {
    counts.modeNodesCreated = (counts.modeNodesCreated || 0) + modes.length;
    counts.unitsCreated += modes.length + unitCount;
    for (const m of modes) for (const u of m.units) counts.byKind[u.kind] = (counts.byKind[u.kind] || 0) + 1;
    return { planned: true, modes: modes.length, units: modes.length + unitCount };
  }
  if (findFileNode(rel)) { counts.filesSkipped++; return { skipped: true, modes: modes.length, units: unitCount }; }
  const fileConcept = fileConceptOf(rel);
  const fileDigest = sha(raw);
  const recs = [];
  for (const m of modes) {
    const steps = taxonomy.stepsForMode(m.slug).filter((s) => stepMap[s]);
    const modeSystems = taxonomy.inferSystems(m.headerText);
    const modeEdges = [{ rel: "is_a", dst: fileConcept }, { rel: "about", dst: "concept:mode:" + m.slug }];
    for (const s of modeSystems) modeEdges.push({ rel: "about", dst: "concept:system:" + s });
    for (const step of steps) modeEdges.push({ rel: "part_of", dst: stepMap[step] });
    const modeRec = store.appendGenericNode(PROJECT, {
      kind: "roo-mode",
      text: m.headerText,
      files: [rel],
      tags: [...new Set(["roo-mode", "path:" + rel, "doctype:roo", "mode:" + m.slug, ...modeSystems.map((s) => "system:" + s)])],
      meta: {
        path: rel, docType: "roo", source: "ingest.js", plan: "ingest.js",
        key: "mode:" + m.slug, title: m.title, mode: m.slug, lineSpan: [m.lineStart, m.lineEnd],
        textSha256: sha(m.headerText), fileSha256: fileDigest, concept: fileConcept, edges: modeEdges,
      },
      model: MODEL,
    });
    recs.push({ id: modeRec.id, key: "mode:" + m.slug, title: m.title, kind: "roo-mode", textSha256: sha(m.headerText) });
    counts.byKind["roo-mode"] = (counts.byKind["roo-mode"] || 0) + 1;
    for (const u of m.units) {
      const systems = taxonomy.inferSystems(u.text);
      const tags = ["path:" + rel, "doctype:" + "roo", "mode:" + m.slug, u.kind, ...u.tags];
      for (const s of systems) tags.push("system:" + s);
      const edges = [
        { rel: "is_a", dst: fileConcept },
        { rel: "about", dst: "concept:mode:" + m.slug },
        { rel: "part_of", dst: modeRec.id },
      ];
      for (const s of systems) edges.push({ rel: "about", dst: "concept:system:" + s });
      for (const step of steps) edges.push({ rel: "part_of", dst: stepMap[step] });
      const meta = {
        path: rel, docType: "roo", source: "ingest.js", plan: "ingest.js",
        key: u.key, title: u.title, keyName: u.keyName, mode: m.slug,
        lineSpan: [m.lineStart, m.lineEnd], textSha256: sha(u.text), fileSha256: fileDigest,
        concept: fileConcept, edges,
      };
      const rec = store.appendGenericNode(PROJECT, {
        kind: u.kind, text: u.text, files: [rel], tags: [...new Set(tags)], meta, model: MODEL,
      });
      store.addEdge(PROJECT, modeRec.id, "contains", rec.id);
      recs.push({ id: rec.id, key: u.key, title: u.title, kind: u.kind, textSha256: meta.textSha256 });
      counts.byKind[u.kind] = (counts.byKind[u.kind] || 0) + 1;
    }
    counts.modeNodesCreated = (counts.modeNodesCreated || 0) + 1;
  }
  const systems = taxonomy.inferSystems(raw);
  const fileEdges = recs.map((r) => ({ rel: "contains", dst: r.id }));
  fileEdges.push({ rel: "is_a", dst: fileConcept });
  for (const s of systems) fileEdges.push({ rel: "about", dst: "concept:system:" + s });
  const fileRec = store.appendGenericNode(PROJECT, {
    kind: "resource-file-graph",
    text: `${rel} as graph nodes (${recs.length} nodes).`,
    files: [rel],
    tags: [...new Set(["resource-file", "path:" + rel, "doctype:roo", ...systems.map((s) => "system:" + s)])],
    meta: {
      path: rel, archivePath: archivedPathOf(rel), docType: "roo", title: rel, sha256: fileDigest, source: "ingest.js", plan: "ingest.js",
      modes: modes.map((m) => ({ slug: m.slug, title: m.title })), nodes: recs, edges: fileEdges,
    },
    model: MODEL,
  });
  let inFile = 0;
  for (const r of recs) inFile += store.addEdge(PROJECT, r.id, "in_file", fileRec.id).created ? 1 : 0;
  counts.roomodesModes = (counts.roomodesModes || 0) + modes.length;
  counts.filesCreated++;
  counts.unitsCreated += recs.length;
  return { created: true, fileNode: fileRec.id, modes: modes.length, units: recs.length, inFile };
}

// ---- relations / totals ---------------------------------------------------

function linkKnownRelations() {
  const d = openDb();
  if (!d) return { supersedes: false };
  try {
    const find = (planId) => {
      const r = d.prepare(
        "SELECT n.id FROM nodes n JOIN tags t ON t.project=n.project AND t.node_id=n.id WHERE n.project=? AND n.kind='resource-file-graph' AND t.tag=? ORDER BY n.seq DESC LIMIT 1"
      ).get(store.slugOf(PROJECT), "plan:" + planId);
      return r ? r.id : null;
    };
    const from = find("FZ-001");
    const to = find("stat_system_overhaul_proposal");
    if (from && to) store.addEdge(PROJECT, from, "supersedes", to);
    return { supersedes: !!(from && to) };
  } finally { d.close(); }
}
function dbCounts() {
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

function main() {
  const started = Date.now();
  const files = listIngestFiles();
  const counts = {
    markdown: 0, rooRules: 0, roomodes: 0, filesCreated: 0, filesSkipped: 0,
    unitsCreated: 0, byKind: {}, longUnits: [], coverage: [],
    rooNodesCreated: 0, modeNodesCreated: 0,
  };
  const coverageSummaries = [];
  if (!fs.existsSync(ROOT)) throw new Error("root not found: " + ROOT);

  let reset = null;
  if (!DRY) {
    store.ensureProject(PROJECT, { root: ROOT });
    if (args.reset) reset = resetIngestGraph();
  }
  let stepMap = {};
  let process = null;
  if (!DRY) {
    process = seedProcess();
    stepMap = process.map;
  }

  for (const rel of files) {
    if (rel === ".roomodes") {
      ingestRoomodes(rel, counts, stepMap);
    } else if (rel.startsWith(".roo/") && /\.xml$/i.test(rel)) {
      ingestRooXml(rel, counts, stepMap);
    } else {
      ingestMarkdown(rel, counts, stepMap);
    }
  }
  // Report file classes by actual path (Roo md rules count as Roo rules).
  counts.markdown = files.filter((rel) => rel !== ".roomodes" && !rel.startsWith(".roo/")).length;
  counts.rooRules = files.filter((rel) => rel.startsWith(".roo/")).length;
  counts.roomodes = files.includes(".roomodes") ? 1 : 0;

  let relations = null;
  if (!DRY) relations = linkKnownRelations();
  const db = dbCounts();
  const covs = counts.coverage.map((c) => c.pct);
  const summary = {
    project: PROJECT,
    root: ROOT,
    db: store.dbPath(),
    dryRun: DRY,
    files: { total: files.length, markdown: counts.markdown, rooRules: counts.rooRules, roomodes: counts.roomodes },
    created: {
      files: counts.filesCreated,
      units: counts.unitsCreated,
      modeNodes: counts.modeNodesCreated,
      byKind: counts.byKind,
    },
    skipped: { files: counts.filesSkipped },
    coverage: covs.length ? { min: Math.min(...covs), avg: Math.round((covs.reduce((a, b) => a + b, 0) / covs.length) * 10) / 10 } : null,
    lowCoverage: counts.coverage.filter((c) => c.pct < 90).sort((a, b) => a.pct - b.pct).slice(0, 12),
    longUnitCount: counts.longUnits.length,
    longUnits: counts.longUnits.slice(0, 12),
    reset,
    process: DRY ? { planned: true, steps: PROCESS_STEPS.length } : { created: process.created, steps: process.steps, hubId: process.hubId },
    relations,
    dbTotals: db,
    durationMs: Date.now() - started,
  };
  if (DRY) {
    summary.filesCreated = undefined;
    summary.process = undefined;
    summary.reset = undefined;
    summary.relations = undefined;
    summary.dbTotals = undefined;
  } else {
    summary.filesCreated = undefined;
  }
  console.log(JSON.stringify(summary, null, 2));
}

try { main(); } catch (e) { console.error("ERROR: " + (e && e.stack || e)); process.exit(1); }
