#!/usr/bin/env node
// test-client.js — black-box stdio test for the DarkDelve MCP server.
// Runs against a temp MOSAN_ROOT so the real darkdelve DB is never touched.
"use strict";

const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const SERVER = path.join(__dirname, "server.js");
const REPO = path.join(__dirname, "..");
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "darkdelve-mcp-test-"));

const child = spawn(process.execPath, [SERVER], { env: { ...process.env, MOSAN_ROOT: tmp }, stdio: ["pipe", "pipe", "pipe"] });
let buf = "";
const waits = new Map();
let nextId = 1;
let stderr = "";
child.stderr.on("data", (d) => { stderr += d.toString(); });
child.stdout.on("data", (d) => {
  buf += d.toString();
  let idx;
  while ((idx = buf.indexOf("\n")) >= 0) {
    const line = buf.slice(0, idx).trim();
    buf = buf.slice(idx + 1);
    if (!line) continue;
    let msg;
    try { msg = JSON.parse(line); } catch { continue; }
    const w = waits.get(msg.id);
    if (w) { waits.delete(msg.id); w(msg); }
  }
});

function rpc(method, params) {
  const id = nextId++;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => { waits.delete(id); reject(new Error("timeout: " + method)); }, 10000);
    waits.set(id, (msg) => { clearTimeout(timer); if (msg.error) reject(new Error(msg.error.message)); else resolve(msg.result); });
    child.stdin.write(JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n");
  });
}
function tool(name, args) {
  return rpc("tools/call", { name, arguments: args || {} }).then((r) => {
    const text = r.content && r.content[0] && r.content[0].text || "";
    let parsed = null;
    try { parsed = JSON.parse(text); } catch { /* keep text */ }
    return { text, parsed };
  });
}
function check(cond, msg) { if (!cond) throw new Error("FAIL: " + msg); }

(async () => {
  try {
    const init = await rpc("initialize", { clientInfo: { name: "test-client", version: "0.1.0" } });
    check(init.serverInfo && init.serverInfo.name === "darkdelve", "server name darkdelve");
    check(String(init.instructions || "").includes("MOSAN-MCP-v1"), "sentinel in instructions");
    child.stdin.write(JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) + "\n");

    const list = await rpc("tools/list", {});
    const names = list.tools.map((t) => t.name);
    for (const n of ["mosan_status", "mosan_note", "mosan_closeout", "mosan_review", "mosan_propose", "darkdelve_status", "darkdelve_query", "darkdelve_topic", "darkdelve_step_check", "darkdelve_item", "darkdelve_monster", "darkdelve_level", "darkdelve_area", "darkdelve_playtest", "darkdelve_observe"]) {
      check(names.includes(n), "tool " + n + " listed");
    }
    check(names.length === 22, "22 tools listed, got " + names.length);

    const proj = await tool("mosan_project", { project: "darkdelve", root: REPO, description: "test" });
    check(proj.text.includes('"ok": true'), "project registered");

    const note = await tool("mosan_note", { project: "darkdelve", kind: "decision", text: "Combat uses a d10 roll; FOV radius is 8." });
    const rec = note.parsed && note.parsed.note;
    check(rec && rec.id, "note saved");
    check(rec.tags.includes("system:combat"), "system:combat tag inferred");
    check(rec.tags.includes("system:fov-perception"), "system:fov-perception tag inferred");
    check(rec.meta && Array.isArray(rec.meta.edges) && rec.meta.edges.some((e) => e.dst === "concept:system:combat"), "concept edge inferred");

    const st = await tool("darkdelve_status", {});
    check(st.text.includes("MOSAN-MCP-v1"), "status sentinel");
    check(st.text.includes("nodes=1"), "status counts the note");

    const q = await tool("darkdelve_query", { kind: "decision" });
    check(q.text.includes(rec.id), "query finds the note");
    check(q.text.includes("[darkdelve") || q.text.includes("node(s)"), "query footer");

    const no = await tool("darkdelve_query", { kind: "no-such-kind" });
    check(no.text.includes("Unknown filter value"), "no-match reports unknown filter");

    const topic = await tool("darkdelve_topic", { topic: "combat" });
    check(topic.text.includes(rec.id), "topic finds the note");

    const step = await tool("darkdelve_step_check", { step: "intake" });
    check(step.text.includes("MISSING"), "missing step is reported");

    const lvl = await tool("darkdelve_level", { depth: 2, branch: "main", monster_theme: "goblin", power_band: [10, 18], defense_band: [0, 6], tier_mix: { minion: 3, soldier: 3, elite: 1, boss: 1 } });
    check(lvl.parsed && lvl.parsed.ok && lvl.parsed.action === "created", "level created");
    check(lvl.parsed.key === "level:2", "level key level:2");
    const lvl2 = await tool("darkdelve_level", { depth: 2, branch: "main", monster_theme: "goblin" });
    check(lvl2.parsed && lvl2.parsed.action === "updated" && lvl2.parsed.level.id === lvl.parsed.level.id, "level updated in place");

    const mob = await tool("darkdelve_monster", { name: "Cave Rat", tier: "minion", hp: 3, power: 1, defense: 0, speed: 90, ai_type: "swarm", depth: 2 });
    check(mob.parsed && mob.parsed.ok && mob.parsed.key === "monster:cave_rat", "monster created");
    check(mob.parsed.monster.meta.edges.some((e) => e.rel === "in_depth"), "monster links in_depth");

    const item = await tool("darkdelve_item", { name: "Iron Longsword", item_type: "weapon", rarity: "common", damage_bonus: 3, to_hit_bonus: 1, value: 50 });
    check(item.parsed && item.parsed.ok && item.parsed.key === "item:iron_longsword", "item created");

    const area = await tool("darkdelve_area", { name: "Warden Cell", area_type: "final-challenge", depth: 2 });
    check(area.parsed && area.parsed.ok && area.parsed.area.kind === "area", "area created");

    const run = await tool("darkdelve_playtest", { seed: 20260601, policy: "SmartExploration", outcome: "died", depth: 2, turns: 120, kills: 3, level: 2, power: 12, max_hp: 18, death_cause: "Cave Rat", killed_by: "Cave Rat", batch: "test" });
    check(run.parsed && run.parsed.ok && run.parsed.action === "created", "playtest run created");
    check(run.parsed.run.meta.edges.some((e) => e.rel === "in_depth"), "playtest links in_depth");
    check(run.parsed.run.meta.edges.some((e) => e.rel === "killed_by"), "playtest links killed_by");

    const obs = await tool("darkdelve_observe", { text: "Cave Rat swarms kill at depth 2.", about: ["monster:cave_rat", "level:2", "missing:ref"] });
    check(obs.parsed && obs.parsed.ok && obs.parsed.note.kind === "observation", "observation saved");
    check(obs.parsed.note.meta.edges && obs.parsed.note.meta.edges.some((e) => e.rel === "about" && String(e.dst).startsWith("n_")), "observation links content node");
    check(obs.parsed.unresolved.includes("missing:ref"), "unresolved ref reported");

    const cq = await tool("darkdelve_query", { tag: "ckey:item:iron_longsword" });
    check(cq.text.includes("Iron Longsword"), "query finds item by ckey");
    const pr = await tool("darkdelve_query", { kind: "playtest-run" });
    check(pr.text.includes("seed 20260601"), "query finds playtest run");

    const planState = await tool("mosan_state", { project: "darkdelve", patch: { plan: "Plan mode test", milestones: [{ title: "First", done_when: "test-client passes", status: "active" }, { title: "Second", done_when: "second proof" }] } });
    check(planState.parsed && planState.parsed.ok && planState.parsed.state.milestones.length === 2, "plan mode state saved");
    check(planState.parsed.current_milestone && planState.parsed.current_milestone.id === "m1", "plan mode current milestone returned");
    const planBad = await tool("mosan_state", { project: "darkdelve", patch: { milestones: [{ title: "No proof" }] } });
    check(planBad.parsed && /done_when/.test(String(planBad.parsed.error || "")), "milestone needs done_when");
    const planStatus = await tool("mosan_status", { project: "darkdelve" });
    check(planStatus.parsed && planStatus.parsed.project && planStatus.parsed.project.current_milestone && planStatus.parsed.project.current_milestone.id === "m1", "status current_milestone");
    check(/plan mode/i.test(String(init.instructions || "")) && /integrator pass/i.test(String(init.instructions || "")) && /test lead call/i.test(String(init.instructions || "")), "0.23 contract in instructions");
    check(/role calls/i.test(String(init.instructions || "")) && /integrator=\{decision/i.test(String(init.instructions || "")) && /state\.playtest/i.test(String(init.instructions || "")) && /state\.director/i.test(String(init.instructions || "")), "0.24 role calls in instructions");
    const finalNoPlaytest = await tool("mosan_state", { project: "darkdelve", patch: { step: "done", final: true } });
    check(finalNoPlaytest.parsed && /playtest/i.test(String(finalNoPlaytest.parsed.error || "")), "final state needs playtest call");
    const finalNoDirector = await tool("mosan_state", { project: "darkdelve", patch: { step: "done", final: true, playtest: { goals: "test-client passes", achieved: true } } });
    check(finalNoDirector.parsed && /director/i.test(String(finalNoDirector.parsed.error || "")), "final state needs director call");
    const finalAdvance = await tool("mosan_state", { project: "darkdelve", patch: { step: "done", final: true, playtest: { goals: "test-client passes", achieved: true, evidence: "plan block passed" }, director: { decision: "continue", reason: "plan matches state: first proof passed" } } });
    check(finalAdvance.parsed && finalAdvance.parsed.ok && finalAdvance.parsed.state.milestones[0].status === "done" && finalAdvance.parsed.state.milestones[1].status === "active", "director continue moves current milestone");
    check(finalAdvance.parsed.state.playtest.achieved === true && finalAdvance.parsed.state.director.decision === "continue", "playtest and director calls saved");
    const roleProposal = await tool("mosan_propose", { project: "darkdelve", target: "AGENTS.md", reason: "roles test", evidence: [], change: "probe", integrator: { decision: "reject", reason: "probe only" } });
    check(roleProposal.parsed && roleProposal.parsed.ok && roleProposal.parsed.proposal.status === "rejected" && roleProposal.parsed.proposal.integrator.decision === "reject", "integrator reject maps to rejected");
    const roleProposalBad = await tool("mosan_propose", { project: "darkdelve", target: "AGENTS.md", reason: "roles test", evidence: [], change: "probe", status: "applied" });
    check(roleProposalBad.parsed && /integrator/i.test(String(roleProposalBad.parsed.error || "")), "final proposal status needs integrator call");
    console.log("ok plan mode + milestones (Mosan 0.23.0)");
    console.log("ok role calls: integrator + playtester + director (Mosan 0.25.0)");
    console.log("ok 22 tools; project, note inference, status, query, topic, step miss, content and playtest tools passed");
  } catch (e) {
    console.error(e.stack || e.message);
    if (stderr) console.error("server stderr:", stderr.slice(-2000));
    process.exitCode = 1;
  } finally {
    child.stdin.end();
    child.kill();
    try { fs.rmSync(tmp, { recursive: true, force: true }); } catch { /* ignore */ }
  }
})();
