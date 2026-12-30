#!/usr/bin/env node
// server.js — DarkDelve MCP server (zero dependencies, stdio JSON-RPC 2.0).
// DarkDelve-specific superset of the copied Mosan 0.25.0 server: the 12
// generic Mosan tools plus darkdelve_status, darkdelve_query, darkdelve_topic,
// darkdelve_step_check and the content/playtest front ends (darkdelve_item,
// darkdelve_monster, darkdelve_level, darkdelve_area, darkdelve_playtest,
// darkdelve_observe). Transport only; the store lives in ./mosan/store.js.
//
// Logs go to stderr; stdout is the JSON-RPC stream. Do not print to stdout.

const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const readline = require("readline");
const os = require("os");
const store = require("./mosan/store");
const nodesDb = require("./darkdelve-nodes");
const contentNodes = require("./content-nodes");

const PROTOCOL_VERSION = "2024-11-05";
const SERVER_INFO = { name: "darkdelve", version: "0.25.0-darkdelve.1" };
const DARKDELVE = "darkdelve";
const SESSION_ID = "s_" + Date.now().toString(36) + "_" + process.pid.toString(36) + "_" + crypto.randomBytes(2).toString("hex");
let sessionWrites = 0;
function benefitContext(extra) {
  return {
    session_id: SESSION_ID,
    setup: SERVER_INFO.name + " " + SERVER_INFO.version,
    setup_version: SERVER_INFO.version,
    actual_writes: sessionWrites + (extra || 0),
  };
}
const ROUTE = "1. Call darkdelve_status (or mosan_status) first and after compaction. " +
  "2. Search the graph before reading docs: darkdelve_query (kind, tag, concept, contains, file, related_to, depth, limit) or darkdelve_topic topic=<system>. " +
  "3. Read the dev process: darkdelve_query tag=darkdelve-process, then darkdelve_step_check step=<slug> (intake, design, sign-off, implement, tests, playtest, record). " +
  "4. Content catalog and playtest notebook: darkdelve_query kind=item|monster|level|level-theme|area|playtest-run or tag=ckey:<key>; add content with darkdelve_item, darkdelve_monster, darkdelve_level, darkdelve_area; record runs with darkdelve_playtest and findings with darkdelve_observe linked to content keys (item:..., monster:..., level:<depth>, area:...). " +
  "5. NODE RULE: one idea, one command, one concept or one query per node; split multi-point notes and link them with edges. Write facts with mosan_note or mosan_node; DarkDelve system concept edges and tags are inferred from the text. A plan, skill or rule edit needs mosan_propose first. " +
  "6. End order: mosan_closeout, mosan_review, one mosan_propose per review cause, then final mosan_state last.";

let sessionModel = null;
function envModel() {
  const v = process.env.MOSAN_MODEL;
  if (typeof v !== "string") return null;
  const s = v.trim().slice(0, 120);
  return s || null;
}
function modelFromValue(v) {
  if (typeof v !== "string") return null;
  const s = v.trim().slice(0, 120);
  return s || null;
}
function effectiveModel(args, meta) {
  return modelFromValue(args && args.model)
    || modelFromValue(meta && meta.model)
    || sessionModel
    || envModel()
    || null;
}
function stampModel(args, meta) {
  const m = effectiveModel(args, meta);
  if (m && !args.model) args.model = m;
  return m;
}
const SENTINEL = "MOSAN-MCP-v1";

const CONTRACT =
  "Usage contract: status first and after compaction; before a long run write step in one line with mosan_state; " +
  "state after each finished step; search past notes first (mosan_read, mosan_links) before you wing a decision or action; if you wing it (no note covers the case), save a note tagged wip with what you did and the result so the next session can improve it; tool descriptions and server instructions are the hard rules, notes are working suggestions/WIP until confirmed; note for a kept fact, choice or wall as soon as it is kept, during the work - do not wait for closeout or review; save a note by default, skip only secrets, raw logs or one-off debug chatter with no choice kept; if you state a fact or a choice in your final answer, save a Mosan note for it first; a kept choice includes keeping a default, for example keeping CRLF line ends, or a repeat count or timing bound; plan mode: when a project or idea has more than one step and state has no plan, write plan and an ordered list of milestones in mosan_state before you work: plan is a short text; each milestone is {id, title, done_when, status} where status is open, active, done or dropped and done_when is the proof or check that shows the milestone is done; work the current milestone (the active one, or the first open one); mark a milestone done only when its done_when proof passes, then make the next open milestone active; keep the loop going while milestones are open, and do not call the goal done while milestones are open; end order: closeout, then review, then a notes sweep that only back-checks that facts and kept choices already have notes and saves any missing one (it should normally find none), then the integrator pass: one mosan_propose per review cause, checked for fit against the target, its rules and past proposals, with the smallest safe change and a final status applied (do now), deferred (queue) or rejected (no); then the test lead call: did this turn change code, a rule or balance? if yes, a re-test is required: run the smallest re-test (command, check or seed) now and continue the loop until it passes; do not end the turn with the re-test only written in next; say no re-test needed only when nothing changed or the re-test already passed this turn; if state has milestones, check the current milestone's done_when proof in the same test lead call, and mark it done with the next open milestone active only when the proof passes; then a final mosan_state as the last call; log after a run you will report; " +
  "role calls: proposals take an integrator call in integrator={decision: take|queue|reject, reason}; take maps to status applied (do now), queue to deferred (queue), reject to rejected (no); a final proposal status is refused without an integrator call; in the final mosan_state the playtester makes a call in state.playtest={goals, achieved, evidence} to say whether this run achieved its playtest goals, then the director makes a call in state.director={decision: continue|blocked, reason} after checking the plan against the state; continue means the plan moves to the next step and needs playtest.achieved true, and it marks the current milestone done with the next open active; blocked means the plan stays on the current milestone and cannot mark it done or dropped; a final state with a current milestone is refused unless that mosan_state call includes both playtest and director calls; " +
  "read and propose before a skill/rule edit; before you edit PLAN.md or any skill, rule or instruction file, even in the middle of the work, read past proposals for that file/target (mosan_read kind=proposal, file or target), then call mosan_propose first; closeout before every final answer, even when no file changed (text then says what you checked); " +
  "skill-update contract: the model writes the real rule/change into the skill or plan and adds the proposal ref id on that rule, for example (mosan: p_...). The proposal stores the full record: reason, evidence, change, check, result, files and target. A rejected proposal writes nothing to the skill. Before a new change, read old proposals for the same file/target to avoid loops; " +
  "that last state text (last_result) names each proposal id and its status (applied, rejected, or deferred), or says none found; do not end a turn on a review result; review is also the place for helped/blocked/better and the helpfulness counts (useful_nodes, not_useful_nodes, node_writes); " +
  "wrong-project guard: a write to a project whose root does not contain server_cwd is refused; set confirm_root:true only when the user asked you to switch projects; " +
  "for each cause in the last review, file one mosan_propose with from_review set to that review note id; " +
  "a final state (step done/complete/finished, or patch.final true) is refused while any warning is open: fix the warning, file the proposal, or close it rejected with a reason, then write the final state; " +
  "a review cause you cannot settle this turn: file one mosan_propose with from_review set, status deferred, defer_reason (why it stays open), and defer_until (when or what closes it); a deferred proposal counts as answered for its cause and does not block the final state, but it stays listed in status open_deferred until you set it applied or rejected; the server still cannot force a new turn, defer only makes the open issue legal and visible; " +
  "each note, proposal and node records the model that made it (model field; from the call argument, the session start, or the MOSAN_MODEL setting; null when unknown);";

const TOOLS = [
  {
    name: "mosan_status",
    description:
      "You start a session, or you returned after compaction and no longer see " + SENTINEL + ". or you have lost your place.Call this first. It returns the registry and the selected project's state plus recent notes/proposals. If project is omitted, it also tries to pick the project from the current folder. Example: first call in a new project returns found:false and the registry, then you register the project. For the selected project, current_milestone is the active or first open milestone, and plan_hint warns when a goal or plan has no milestones. " + CONTRACT,
    inputSchema: {
      type: "object",
      properties: {
        project: { type: "string", description: "Project slug/name. Optional; when omitted, server may pick from current folder." },
        cwd: { type: "string", description: "Optional folder path used to pick a project when project is omitted." },
        recent: { type: "number", description: "How many recent notes to include (default 5, max 20)." },
      },
    },
  },
  {
    name: "mosan_project",
    description:
      "You start work on a project with no Mosan record yet, or its root or purpose just changed. Call this to register it. Example: register a new folder with its root path and a one-line purpose before the first note. Skip if the project is already registered with the same root.",
    inputSchema: {
      type: "object",
      properties: {
        project: { type: "string", description: "Project slug/name (required)." },
        root: { type: "string", description: "Project root path (optional)." },
        description: { type: "string", description: "One-line purpose (optional)." },
      },
      required: ["project"],
    },
  },
  {
    name: "mosan_state",
    description:
      "You just started or completed working on a plan step, or you just finished the review proposals. Use this to record your state. so a compacted or interupted session can resume (step, next, last_result, active_files, invariants, open_questions, goal, blocked, plan, milestones, playtest, director). Role calls: in a final state with a current milestone, the playtester makes a call in patch.playtest={goals, achieved, evidence} to say whether this run achieved its playtest goals, then the director makes a call in patch.director={decision: continue|blocked, reason} after checking the plan against the state; continue means the plan moves to the next step and needs achieved=true, and it marks the current milestone done with the next open active; blocked means the plan stays on the current milestone; this mosan_state call must include both calls. Example: after setup, write step='setup done', next='run the bench'. Skip if you are about to call mosan_closeout in the same turn; it writes the same fields. Do not skip the final mosan_state after review/propose: it is the required last call, it is a state write and not a note, and its last_result must name each proposal id and its status (applied, rejected, or deferred), or say none found. A final state (step contains done/complete/finished, or patch.final is true) is refused while any warning is open. A deferred proposal (status deferred, with defer_reason) does not block the final state; it stays in open_deferred in status until applied or rejected. Test lead call: if this turn changed code, a rule or balance, run the smallest re-test (command, check or seed) now and continue the loop until it passes; do not end the turn with the re-test only written in next. If milestones are set, the re-test includes the current milestone's done_when proof; update the milestone list only when that proof passes. Set next to the next action, or to no re-test needed only when nothing changed or the re-test already passed this turn. Plan mode: state.plan is a short plan; state.milestones is an ordered list of {id, title, done_when, status} where status is open, active, done or dropped. Every milestone needs done_when: the proof or check that shows it is done. Only one milestone can be active; a missing id defaults to m1, m2, and a missing status defaults to open. Work the current milestone (the active one, or the first open one). Mark it done only when its done_when proof passes, then make the next open milestone active. Keep the loop going while milestones are open; do not call the goal done while milestones are open. Writes to a project whose root does not contain server_cwd are refused unless confirm_root:true (set it only when the user asked you to switch projects).",
    inputSchema: {
      type: "object",
      properties: {
        project: { type: "string", description: "Project slug/name." },
        confirm_root: { type: ["boolean", "string"], description: "Set true only when the user asked you to switch projects. Allows a write when server_cwd is not under the project root." },
        patch: {
          type: "object",
          description: "Fields to update. Omit to read only.",
          properties: {
            step: { type: "string" },
            next: { type: "string" },
            last_result: { type: "string" },
            active_files: { type: "array", items: { type: "string" } },
            invariants: { type: "array", items: { type: "string" } },
            open_questions: { type: "array", items: { type: "string" } },
            goal: { type: "string" },
            tool_benefit: {
              type: "object",
              description: "Tool benefit for this configuration: {configuration, useful_nodes, not_useful_nodes, node_writes}; shown in status.",
              properties: {
                configuration: { type: "string" },
                useful_nodes: { type: "number" },
                not_useful_nodes: { type: "number" },
                node_writes: { type: "number" },
              },
            },
            plan: { type: "string", description: "Plan mode: short plan for the project or idea." },
            milestones: {
              type: "array",
              description: "Plan mode: ordered milestones. Each needs title and done_when (the proof or check); status defaults to open and id to m1, m2.",
              items: {
                type: "object",
                properties: {
                  id: { type: "string" },
                  title: { type: "string" },
                  done_when: { type: "string", description: "The proof or check that shows the milestone is done." },
                  status: { type: "string", enum: ["open", "active", "done", "dropped"] },
                },
                required: ["title", "done_when"],
              },
            },
            playtest: {
              type: "object",
              description: "Playtester call: says whether this run achieved its playtest goals.",
              properties: {
                goals: { anyOf: [{ type: "string" }, { type: "array", items: { type: "string" } }], description: "The playtest goal(s) for this run." },
                achieved: { type: "boolean", description: "True when the run achieved the playtest goals." },
                evidence: { type: "string", description: "Short proof or result from the run." },
              },
              required: ["goals", "achieved"],
            },
            director: {
              type: "object",
              description: "Director call: evaluates the plan against the state and calls whether the plan is blocked or should continue (continue moves on; blocked keeps the current milestone).",
              properties: {
                decision: { type: "string", enum: ["continue", "blocked"] },
                reason: { type: "string" },
              },
              required: ["decision", "reason"],
            },
            blocked: {},
            meta: { type: "object" },
            final: { type: "boolean" },
          },
        },
      },
      required: ["project"],
    },
  },
  {
    name: "mosan_note",
    description:
      "NODE RULE: one idea, one command, one concept or one query per node; split a multi-point note into separate notes and link them with mosan_link. Save the note during the work as soon as the fact or choice is kept; do not wait for closeout or review. If you wing it (no note covers the case), add tag 'wip' and what you learned so the next session can improve it. You just picked an option, learned a fact or something interesting a later session would need, found a solution, hit a wall, or saw something you did not expect. Save by default: a kept choice, including keeping a default (for example keeping CRLF line ends), a repeat count or a timing bound, is a decision even if it looks small. Skip only secrets, raw logs or one-off debug chatter with no choice kept. If you state a fact or a choice in your final answer, save a note for it first; do not leave it only in chat text. Save one short fact, decision, wall or lesson in two sentences or less; add files[] or a data_ref pointer if needed. Example: decision note '20 repeats for the small files, 5 for the large one'. Record a fault you made or found and fixed as kind 'lesson', even if you fixed it at once; do not leave it only in closeout or review text. Do not use for command output; use mosan_log for that. Kinds: observation, hypothesis, decision, lesson, risk, question, note.",
    inputSchema: {
      type: "object",
      properties: {
        project: { type: "string" },
        kind: { type: "string", description: "observation|hypothesis|decision|lesson|risk|question|note" },
        text: { type: "string", description: "One idea, one command, one concept or one query (one short fact/decision/lesson)." },
        files: { type: "array", items: { type: "string" }, description: "Related file paths." },
        data_ref: { type: "object", description: "Optional pointer to backing data: {path, kind, lines, command, note}." },
                tags: { type: "array", items: { type: "string" } },
        meta: { type: "object", description: "Optional small structured fields." },
        model: { type: "string", description: "Model name that made this note. Optional; the server fills it from the session or MOSAN_MODEL when you omit it." },
        confirm_root: { type: ["boolean", "string"], description: "Set true only when the user asked you to switch projects. Allows a write when server_cwd is not under the project root." },
      },
      required: ["project", "text"],
    },
  },
  {
    name: "mosan_log",
    description:
      "You just ran a command whose result you will report: a test, build, benchmark, or script run. Call this now with a small summary and key numbers only, and a data_ref that points at the output file. Never paste the raw log. Example: after a bench script writes results.csv, log the outcome with data_ref to results.csv. Usual meta keys: exit_code, rows.",
    inputSchema: {
      type: "object",
      properties: {
        project: { type: "string" },
        text: { type: "string", description: "Small summary: what ran, key numbers, outcome." },
        data_ref: { type: "object", description: "Pointer to backing data: {path, kind, lines, command, note}. Optional but preferred." },
        files: { type: "array", items: { type: "string" }, description: "Files involved." },
        tags: { type: "array", items: { type: "string" } },
        meta: { type: "object", description: "Small structured metrics (counts, scores, ids)." },
        model: { type: "string", description: "Model name that made this log. Optional; the server fills it from the session or MOSAN_MODEL when you omit it." },
        confirm_root: { type: ["boolean", "string"], description: "Set true only when the user asked you to switch projects. Allows a write when server_cwd is not under the project root." },
      },
      required: ["project", "text"],
    },
  },
  {
    name: "mosan_read",
    description:
      "Search Mosan first before you wing a decision or action, and before you edit a skill, rule or instruction file. Search past notes, logs and proposals before you change a rule or debug a repeat fault. Example: before changing a rule, read proposals for that file or target to see old changes and why. Returns newest first; filter by kind, tag, contains, file, target or from_review, or expand one item by id. Use kind='proposal' with file/target/tag to get change history for one concept in one call. Use type='node' or type='all' to include graph nodes (graphify.js and mosan_node records), and near_id with depth to read notes and nodes reachable around a node id, file:<path> or concept:... anchor, sorted by hop distance. Use type='sessions' to sample recent Freebuff chat history instead of notes: one row per recent chat with steps, tool calls, Mosan tool count and a chars/4 token-cost estimate, plus a comparison of sessions with and without Mosan tools. Skip at session start when mosan_status already returned the recent notes you need.",
    inputSchema: {
      type: "object",
      properties: {
        project: { type: "string" },
        kind: { type: "string", description: "Filter notes by kind, or 'proposal' to read proposals." },
        id: { type: "string", description: "Expand one note/proposal by id." },
        tag: { type: "string" },
        contains: { type: "string", description: "Substring match in note/proposal text, reason, target or files. In sessions mode: substring match in the session transcript." },
        file: { type: "string", description: "Proposal history filter: file path/name touched by the proposal." },
        target: { type: "string", description: "Proposal history filter: target file/rule/concept." },
        from_review: { type: "string", description: "Proposal history filter: review note id." },
        status: { type: "string", description: "Proposal status filter: proposed|checked|applied|rejected|deferred." },
        limit: { type: "number", description: "Max items (default 20, max 200); in sessions mode default 5, max 50." },
        offset: { type: "number" },
        since: { type: "string", description: "ISO timestamp; return notes (or sessions) at or after it." },
        model: { type: "string", description: "Filter notes/proposals by the model that made them." },
        type: { type: "string", description: "Record type to read: note | node | proposal | all | sessions. Default note; near_id without type reads note and node records. sessions samples recent Freebuff chat history and estimates token cost." },
        session_project: { type: "string", description: "Sessions mode: only this Freebuff project folder name (e.g. 'Code', 'stardrive-ship-lab')." },
        near_id: { type: "string", description: "Anchor node id, file:<path>, concept:... or raw file path. Return records reachable within depth hops, excluding the anchor, sorted by hop distance then newest." },
        depth: { type: "number", description: "Traversal depth in hops for near_id (1-2, default 1)." },
      },
      required: ["project"],
    },
  },
  {
    name: "mosan_closeout",
    description:
      "You are about to give your final answer. Call this after the work, before that answer, even when no file changed; then text says what you checked and that nothing changed. End order: closeout, then mosan_review, then mosan_propose if the review found a change, then a final mosan_state as the last call. One call writes the final state plus one closeout note. Example: text='bench done; the output file has header + 6 rows', with data_ref to that file. this is also your review stage. read back your mosan writes and compare to the steps. is there a problem? note it here. if you have a goal, did you reach it? if not, note why. if you did, note what you learned. if you are blocked, note what is missing. if you are done, note what is next. pay attention. Test lead call: if this turn changed code, a rule or balance, run the smallest re-test (command, check or seed) now; a needed re-test means continue the loop, not end the turn. If it fails, fix and loop back through closeout and review. Do not end with the re-test only written in next. Set next to the next action, or to no re-test needed only when nothing changed or the re-test already passed this turn. Role calls: pass playtest={goals, achieved, evidence} and director={decision: continue|blocked, reason} to record the playtester call on whether this run achieved its playtest goals and the director call on whether the plan is blocked or should continue; continue needs playtest.achieved true and marks the current milestone done with the next open active; blocked keeps the current milestone; the final mosan_state still needs both calls in that call when a milestone is current. Plan mode: pass plan and milestones to update them; mark the current milestone done only when its done_when proof passes, then make the next open milestone active; do not call the goal done while milestones are open. Tool benefit: pass useful_nodes, not_useful_nodes, node_writes and configuration; it is saved in state.tool_benefit and shown by status.",
    inputSchema: {
      type: "object",
      properties: {
        project: { type: "string" },
        text: { type: "string", description: "Small summary of finished work. Also sets last_result if last_result is omitted. " },
        step: { type: "string", description: "Final step, e.g. 'done; crawl complete'." },
        next: { type: "string", description: "Next action after the test lead call; no re-test needed only when nothing changed or the re-test passed." },
        last_result: { type: "string", description: "Last result. Defaults to text." },
        active_files: { type: "array", items: { type: "string" } , description: "files for the next session to open first." },
        open_questions: { type: "array", items: { type: "string" } },
        invariants: { type: "array", items: { type: "string" } },
        goal: { type: "string" },
        plan: { type: "string", description: "Plan mode: short plan for the project or idea." },
        milestones: {
          type: "array",
          description: "Plan mode: ordered milestones. Each needs title and done_when (the proof or check); status defaults to open and id to m1, m2.",
          items: {
            type: "object",
            properties: {
              id: { type: "string" },
              title: { type: "string" },
              done_when: { type: "string", description: "The proof or check that shows the milestone is done." },
              status: { type: "string", enum: ["open", "active", "done", "dropped"] },
            },
            required: ["title", "done_when"],
          },
        },
        playtest: {
          type: "object",
          description: "Playtester call: says whether this run achieved its playtest goals.",
          properties: {
            goals: { anyOf: [{ type: "string" }, { type: "array", items: { type: "string" } }], description: "The playtest goal(s) for this run." },
            achieved: { type: "boolean", description: "True when the run achieved the playtest goals." },
            evidence: { type: "string", description: "Short proof or result from the run." },
          },
          required: ["goals", "achieved"],
        },
        director: {
          type: "object",
          description: "Director call: evaluates the plan against the state and calls whether the plan is blocked or should continue (continue moves on; blocked keeps the current milestone).",
          properties: {
            decision: { type: "string", enum: ["continue", "blocked"] },
            reason: { type: "string" },
          },
          required: ["decision", "reason"],
        },
        blocked: {},
        configuration: { type: "string", description: "Label for the tested tool setup, e.g. 'concept-auto-expand-v1'; saved in state.tool_benefit." },
        useful_nodes: { type: "number", description: "Tool benefit: useful nodes read this session." },
        not_useful_nodes: { type: "number", description: "Tool benefit: nodes read that did not help." },
        node_writes: { type: "number", description: "Tool benefit: nodes written this session." },
        files: { type: "array", items: { type: "string" }, description: "Files touched. files this note is about." },
        data_ref: { type: "object", description: "Optional pointer to backing data: {path, kind, lines, command, note}." },
        tags: { type: "array", items: { type: "string" } },
        meta: { type: "object", description: "Optional small structured fields." },
        model: { type: "string", description: "Model name that made this closeout note. Optional; the server fills it from the session or MOSAN_MODEL when you omit it." },
        confirm_root: { type: ["boolean", "string"], description: "Set true only when the user asked you to switch projects. Allows a write when server_cwd is not under the project root." },
      },
      required: ["project", "text"],
    },
  },
  {
    name: "mosan_review",
    description:
      "Review your work through the mosan process. call this after closeout to review what you did and verify your results. look for problems and possible enhancements. incorrect results. if working with a skill or a plan use this review process to decide and record if changes should be made to them. then use the propose tool to make those changes. Helpfulness review: count the Mosan nodes you read this session and pass useful_nodes (how many were useful: they changed or confirmed your next action), not_useful_nodes (how many were not useful: they did not apply to this task, or were stale) and node_writes (how many nodes you wrote to Mosan this session: mosan_note, mosan_log, mosan_node, mosan_closeout, mosan_review, mosan_propose). The three counts are saved in the review meta and added to the review text as 'Helpfulness: useful nodes=N, not useful nodes=M, node writes=K.' Pass configuration (a label for the tested tool setup) to record tool benefit in state.tool_benefit for status. Notes sweep is a back-check only: list facts and kept choices from the work and confirm each already has a mosan_note saved during the work; save a note only for a missing one (including a kept default such as CRLF line ends). Review must not be the first place a fact is recorded. Do not end the turn on this result: after the sweep, do the integrator pass (one mosan_propose per cause, checked for fit against the target and its past proposals, with the smallest safe change and status applied = do now, deferred = queue, or rejected = no), then the test lead call (if this turn changed code, a rule or balance, run the smallest re-test now and continue the loop until it passes; do not end with it only in next), then a final mosan_state as the last call. If state has milestones, verify the current milestone's done_when proof and name the pass or fail in the review. Example: after a closeout, review the notes and logs to see if you are blocked or if you learned something that should be added to the skill/rules. like what blocked you or a gotcha you ran into that you dont have a solution to yet, or a lesson learned. ",
    inputSchema: {
      type: "object",
      properties: {
        project: { type: "string" },
        helped: { type: "string", description: "How did Mosan help you this session?" },
        blocked: { type: "string", description: "What blocked you, or what was missing from Mosan?" },
        better: { type: "string", description: "One fix: what could Mosan do better to help you next time?" },
        useful_nodes: { type: "number", description: "Helpfulness review: how many Mosan nodes you read this session were useful (they changed or confirmed your next action)." },
        not_useful_nodes: { type: "number", description: "Helpfulness review: how many Mosan nodes you read this session were not useful (they did not apply to this task, or were stale)." },
        node_writes: { type: "number", description: "Helpfulness review: how many nodes you wrote to Mosan this session (mosan_note, mosan_log, mosan_node, mosan_closeout, mosan_review, mosan_propose)." },
        configuration: { type: "string", description: "Label for the tested tool setup, e.g. 'concept-auto-expand-v1'; saved in state.tool_benefit." },
        text: { type: "string", description: "Optional free-text summary. If given, it becomes the note text; otherwise text is built from helped/blocked/better. Helpfulness counts are appended when given." },
        files: { type: "array", items: { type: "string" } },
        data_ref: { type: "object", description: "Optional pointer to backing data: {path, kind, lines, command, note}." },
        tags: { type: "array", items: { type: "string" } },
        meta: { type: "object", description: "Optional small structured fields." },
        model: { type: "string", description: "Model name that made this review note. Optional; the server fills it from the session or MOSAN_MODEL when you omit it." },
        confirm_root: { type: ["boolean", "string"], description: "Set true only when the user asked you to switch projects. Allows a write when server_cwd is not under the project root." },
      },
      required: ["project"],
    },
  },
  {
        name: "mosan_propose",
    description:
      "You are about to edit PLAN.md, a skill, rule or instruction file, even in the middle of the work. First read past proposals for the same file/target (mosan_read kind='proposal', file or target). Then call this to record target, reason, evidence note ids and the proposed change. Integrator pass: check the change fits what exists - read the target, its rules and invariants, and past proposals for it; decide do it now (applied), queue it (deferred), or reject it (rejected) with the reason; pick the smallest safe change. Integrator call: set integrator={decision: take|queue|reject, reason}; take maps to applied, queue to deferred, reject to rejected; a final proposal status is refused without an integrator call. When the proposal answers a cause in a review, set from_review to that review note id: one proposal per cause, and the server counts them against the causes in that review. The model makes the real skill/plan edit. Put the rule/change in the skill and add the proposal ref id on that rule, for example: (mosan: p_...). Keep the full reason, evidence, check and result here in the proposal, not copied into the skill. If you reject the proposal, write nothing to the skill. After your check, update status to checked, applied or rejected with the result. If you cannot settle a review cause this turn, file it deferred instead of rejected: status deferred, from_review set, defer_reason saying why it stays open, defer_until saying when or what closes it. A deferred proposal counts for its cause and does not block the final state, and it shows in status open_deferred until you apply or reject it later. After the last proposal, the next call must be a final mosan_state; its last_result names each proposal id and its status (applied, rejected, or deferred), or says none found.",
    inputSchema: {
      type: "object",
      properties: {
        project: { type: "string" },
        id: { type: "string", description: "Existing proposal id to update." },
        status: { type: "string", description: "proposed|checked|applied|rejected|deferred" },
        integrator: {
          type: "object",
          description: "Integrator call: whether the proposal is taken. decision take maps to applied, queue to deferred, reject to rejected; a final status needs this call.",
          properties: {
            decision: { type: "string", enum: ["take", "queue", "reject"] },
            reason: { type: "string" },
          },
          required: ["decision", "reason"],
        },
        target: { type: "string", description: "File/rule to change." },
        reason: { type: "string", description: "Why the change is needed." },
        evidence: { type: "array", items: { type: "string" }, description: "Note ids or short evidence refs." },
        change: { type: "string", description: "The proposed change (small, concrete)." },
        from_review: { type: "string", description: "Review note id this proposal answers. One proposal per cause in that review." },
        defer_reason: { type: "string", description: "Required for status deferred: why this issue stays open." },
        defer_until: { type: "string", description: "For status deferred: when or what closes it, e.g. next session or a user decision." },
        confirm_root: { type: ["boolean", "string"], description: "Set true only when the user asked you to switch projects." },
        check: { type: "string", description: "How to verify / verification result." },
        result: { type: "string", description: "Outcome after check/apply." },
        files: { type: "array", items: { type: "string" } },
        data_ref: { type: "object" },
        tags: { type: "array", items: { type: "string" } },
        model: { type: "string", description: "Model name that made this proposal. Optional; set only when you create it. Later updates keep the first model and ignore this field." },
      },
      required: ["project"],
    },
  },
  {
    name: "mosan_links",
    description:
      "You need the graph around one item. Read incoming and outgoing links for one note, proposal, node id, concept:... anchor, file:<path> anchor or raw file path by SQL. Links come from evidence, from_review, files, data_ref, target_file and mentions in text, plus any mosan_link you added by hand. Use depth 2-3 to also get neighbours (hydrated node summaries) and traversed edges up to that many hops (undirected, cycle-safe), and rel to filter by one edge verb or an array of verbs. Returns found:false with empty lists when the id is not in this project; it does not reject. Example: read links for a file anchor to find notes, nodes and proposals linked to it.",
    inputSchema: {
      type: "object",
      properties: {
        project: { type: "string" },
        id: { type: "string", description: "Note, proposal or node id, concept:... anchor, file:<path> anchor or raw file path to expand." },
        depth: { type: "number", description: "Traversal depth in hops (1-3, default 1). Depth > 1 also returns neighbours and edges." },
        rel: { type: ["string", "array"], items: { type: "string" }, description: "Optional edge rel filter: one verb or an array of verbs." },
      },
      required: ["project", "id"],
    },
  },
  {
    name: "mosan_node",
    description:
      "NODE RULE: one idea, one command, one concept or one query per node. You create a graph node that is not a note or proposal, for example a knob or a named thing with one short text. Save by default only for kept facts. The node gets an id you can link with mosan_link and read with mosan_links. Use mosan_note for a fact or lesson; use mosan_node only when the item needs a stable id as a graph node.",
    inputSchema: {
      type: "object",
      properties: {
        project: { type: "string" },
        kind: { type: "string", description: "Node kind, for example knob. Default note." },
        text: { type: "string", description: "One idea or one concept (one short statement)." },
        files: { type: "array", items: { type: "string" } },
        data_ref: { type: "object" },
        tags: { type: "array", items: { type: "string" } },
        meta: { type: "object" },
        model: { type: "string", description: "Model name that made this node. Optional; the server fills it from the session or MOSAN_MODEL when you omit it." },
        confirm_root: { type: ["boolean", "string"] },
      },
      required: ["project", "text"],
    },
  },
  {
    name: "mosan_link",
    description:
      "You add one graph edge by hand between two ids or a file ref. Fields: src, rel, dst. rel is a directional verb from src to dst; prefer the canonical verbs: requires, blocks, applies_to, caused_by, verifies, supersedes, contains, in_file, is_a, part_of, evidence_of. Legacy or custom verbs still work. File destinations use file:<path>. Duplicate edges are ignored. Use mosan_links to read the result.",
    inputSchema: {
      type: "object",
      properties: {
        project: { type: "string" },
        src: { type: "string", description: "Source node id, concept:... anchor or file:<path> anchor." },
        rel: { type: "string", description: "Directional edge verb from src to dst. Canonical verbs: requires, blocks, applies_to, caused_by, verifies, supersedes, contains, in_file, is_a, part_of, evidence_of. Legacy/custom verbs are allowed." },
        dst: { type: "string", description: "Destination node id, concept:... anchor or file:<path> anchor." },
        confirm_root: { type: ["boolean", "string"] },
      },
      required: ["project", "src", "rel", "dst"],
    },
  },
  {
    name: "darkdelve_status",
    description:
      "Call first at session start and after compaction. Returns " + SENTINEL + ", the DarkDelve route, project state, tool benefit, graph counts by kind, recent notes, open warnings and the live schema (kinds, systems, concepts, files). Read-only. Use darkdelve_query or darkdelve_topic to read nodes.",
    inputSchema: { type: "object", properties: {} },
  },
  {
    name: "darkdelve_query",
    description:
      "Search the DarkDelve graph before reading a doc or making a design decision. The read/search tool for ingested architecture docs, plans, gotchas, Roo rules and process nodes; graph nodes hold one idea, one command, one concept or one query each and are linked by edges. Filters: id, kind, tag, concept, contains (node text), file, related_to, depth, limit, expand. concept accepts a full concept:* id or an exact concept leaf name (case/space/underscore normalized), including plan ids; tag accepts a bare step name. Results are ranked (tag/plan/title match, then kind, then newest) and graph expansion is on by default: it walks direct meaningful edges from the top 3 hits, then small concept hops only, and adds a separate RELATED block plus next_searches. Pass expand=false to turn expansion off. Returns full node text, id, kind, title, tags, meta and a links line (edges out and in). On no match it returns unknown filter values and the live schema. Read-only. No score promise.",
    inputSchema: {
      type: "object",
      properties: {
        id: { type: "string", description: "One node id" },
        kind: { type: "string", description: "Node kind, e.g. gotcha, rule, procedure, command, query, table-row, note, doc-map, roo-mode, resource-file-graph" },
        tag: { type: "string", description: "Tag, e.g. plan:FZ-001, system:combat, path:architecture/gotchas.md, step:intake; a bare step name resolves to step:<slug>" },
        concept: { type: "string", description: "Edge target or exact concept leaf, e.g. 'combat', 'system:combat', 'FUZION-AC-001' or 'concept:system:combat'. Ambiguous leaves list candidates." },
        contains: { type: "string", description: "Text search in node text" },
        file: { type: "string", description: "Source file path, e.g. architecture/gotchas.md or plans/FZ-001_design.md" },
        related_to: { type: "string", description: "Node id or concept:* target, e.g. concept:system:combat" },
        depth: { type: "number", description: "Hop count for related_to: 1 (default) or 2" },
        expand: { type: "boolean", description: "Auto graph expansion from the top 3 hits (default true). Pass false to turn it off." },
        limit: { type: "number", description: "Max nodes (default 10, max 50)" },
      },
    },
  },
  {
    name: "darkdelve_topic",
    description:
      "Everything the graph knows about one DarkDelve system or topic (for example combat, fov-perception, dm, story-endgame, fuzion-stats, playtest, inventory-items). Returns nodes tagged or linked to concept:system:<slug>, ordered gotcha, rule, procedure, roo-mode, command, query, decision, result, question, table-row, note, doc-map, table-intro, code, resource-file-graph, plus a RELATED auto-expansion block from the top hits (pass expand=false to turn it off). Read-only. Use before changing that system's code or docs; call with no topic to list known systems.",
    inputSchema: {
      type: "object",
      properties: {
        topic: { type: "string", description: "System slug or name, e.g. combat, map-dungeon, dm, playtest" },
        kind: { type: "string", description: "Optional node kind filter" },
        expand: { type: "boolean", description: "Auto graph expansion from the top 3 hits (default true). Pass false to turn it off." },
        limit: { type: "number", description: "Max nodes (default 15, max 50)" },
      },
      required: ["topic"],
    },
  },
  {
    name: "darkdelve_step_check",
    description:
      "Follows the DarkDelve dev-process step graph. Finds the step node tagged step:<slug> (intake, design, sign-off, implement, tests, playtest, record) and returns the step text plus every node linked to it (mode rules, plans, gotchas, notes). Use before and during that step. On a miss: query tag=darkdelve-process.",
    inputSchema: {
      type: "object",
      properties: {
        step: { type: "string", description: "Step slug or name, e.g. intake, design, sign-off, implement, tests, playtest, record" },
        limit: { type: "number", description: "Max nodes per kind (default 20, max 50)" },
      },
      required: ["step"],
    },
  },
  {
    name: "darkdelve_item",
    description:
      "Add or update one game item node in the DarkDelve content catalog (kind=item). Use it to record every item to the graph for balance and design. Key defaults to item:<slug(name)>; an existing node with the same key is updated in place. Links: is_a concept:content:item, about inventory-items and combat. Read back with darkdelve_query kind=item or tag=ckey:<key>.",
    inputSchema: {
      type: "object",
      properties: {
        key: { type: "string", description: "Content key, e.g. item:iron_longsword. Default item:<slug(name)>." },
        name: { type: "string", description: "Item name (required)." },
        item_type: { type: "string", description: "weapon|armor|accessory|potion|scroll|food|misc" },
        rarity: { type: "string", description: "common|uncommon|rare|epic|legendary" },
        damage_bonus: { type: "number" },
        defense_bonus: { type: "number" },
        to_hit_bonus: { type: "number" },
        weight: { type: "number" },
        value: { type: "number" },
        special_effect: { type: "string" },
        effect_strength: { type: "number" },
        description: { type: "string" },
        depth: { type: "number" },
        source: { type: "string" },
        tags: { type: "array", items: { type: "string" } },
        meta: { type: "object" },
        files: { type: "array", items: { type: "string" } },
        confirm_root: { type: ["boolean", "string"] },
      },
      required: ["name"],
    },
  },
  {
    name: "darkdelve_monster",
    description:
      "Add or update one monster node in the DarkDelve content catalog (kind=monster). Key defaults to monster:<slug(name)>; an existing node with the same key is updated in place. Links: is_a concept:content:monster, about combat, in_depth -> level:<depth> when depth is given. Read back with darkdelve_query kind=monster or tag=monster_name:<slug>.",
    inputSchema: {
      type: "object",
      properties: {
        key: { type: "string", description: "Content key, e.g. monster:cave_rat. Default monster:<slug(name)>." },
        name: { type: "string", description: "Monster name (required)." },
        tier: { type: "string", description: "minion|soldier|elite|boss" },
        hp: { type: "number" },
        power: { type: "number" },
        defense: { type: "number" },
        speed: { type: "number" },
        skills: { type: "array", items: { type: "string" } },
        ai_type: { type: "string" },
        role: { type: "string" },
        loyalty: { type: "number" },
        commands: { type: "array", items: { type: "string" } },
        group_size: { type: "array", items: { type: "number" } },
        depth: { type: "number", description: "Depth where this monster appears; links in_depth to level:<depth>." },
        description: { type: "string" },
        source: { type: "string" },
        tags: { type: "array", items: { type: "string" } },
        meta: { type: "object" },
        files: { type: "array", items: { type: "string" } },
        confirm_root: { type: ["boolean", "string"] },
      },
      required: ["name"],
    },
  },
  {
    name: "darkdelve_level",
    description:
      "Add or update one dungeon level/depth node in the DarkDelve content catalog (kind=level). Key defaults to level:<depth>. Records theme, power/defense bands, tier mix, ward-stone flag and hazards; links is_a concept:content:level, about map-dungeon and difficulty-balance. Read back with darkdelve_query kind=level tag=depth:<n>.",
    inputSchema: {
      type: "object",
      properties: {
        key: { type: "string", description: "Content key, e.g. level:3. Default level:<depth>." },
        depth: { type: "number", description: "Depth number (required)." },
        branch: { type: "string", description: "main|catacombs|abyss (default main)." },
        name: { type: "string" },
        monster_theme: { type: "string" },
        power_band: { type: "array", items: { type: "number" }, description: "[min, max] monster power band." },
        defense_band: { type: "array", items: { type: "number" }, description: "[min, max] monster defense band." },
        tier_mix: { type: "object", description: "Counts per tier, e.g. {minion:2,soldier:3,elite:2,boss:1}." },
        stone_depth: { type: "boolean", description: "True when this depth holds a ward-stone den." },
        tile_set: { type: "string" },
        hazards: { type: "array", items: { type: "string" } },
        room_types: { type: "array", items: { type: "string" } },
        description: { type: "string" },
        source: { type: "string" },
        tags: { type: "array", items: { type: "string" } },
        meta: { type: "object" },
        files: { type: "array", items: { type: "string" } },
        confirm_root: { type: ["boolean", "string"] },
      },
      required: ["depth"],
    },
  },
  {
    name: "darkdelve_area",
    description:
      "Add or update one special area node in the DarkDelve content catalog (kind=area): a layout, branch, special encounter, repair station or room type. Key defaults to area:<slug(name)>. Links is_a concept:content:area and appears_at level nodes for each depth in depths[]. Read back with darkdelve_query kind=area.",
    inputSchema: {
      type: "object",
      properties: {
        key: { type: "string", description: "Content key, e.g. area:warden_cell. Default area:<slug(name)>." },
        name: { type: "string", description: "Area name (required)." },
        area_type: { type: "string", description: "level-layout|branch|special-encounter|final-challenge|repair-station|room-type" },
        depth: { type: "number" },
        depths: { type: "array", items: { type: "number" }, description: "Depths this area appears at; links appears_at level:<depth>." },
        description: { type: "string" },
        features: { type: "array", items: { type: "string" } },
        source: { type: "string" },
        tags: { type: "array", items: { type: "string" } },
        meta: { type: "object" },
        files: { type: "array", items: { type: "string" } },
        confirm_root: { type: ["boolean", "string"] },
      },
      required: ["name"],
    },
  },
  {
    name: "darkdelve_playtest",
    description:
      "Record one playtest run in the DarkDelve graph (kind=playtest-run): seed, policy, outcome, end depth, turns, kills, level, power, max HP, death cause. Links in_depth -> level:<depth>, killed_by -> monster node, part_of -> playtest step, about play and difficulty-balance systems. Key defaults to playtest:<batch>:<seed>; an existing key is updated in place. Use during playtests; pair with darkdelve_observe for findings.",
    inputSchema: {
      type: "object",
      properties: {
        key: { type: "string", description: "Content key, e.g. playtest:2026-12-20-baseline:20260601." },
        seed: { type: ["number", "string"] },
        policy: { type: "string", description: "Agent or player policy, default SmartExploration." },
        outcome: { type: "string", description: "died|max_turns|win|ended" },
        depth: { type: "number", description: "End depth of the run." },
        start_depth: { type: "number" },
        turns: { type: "number" },
        kills: { type: "number" },
        level: { type: "number" },
        power: { type: "number" },
        max_hp: { type: "number" },
        death_cause: { type: "string" },
        killed_by: { type: "string", description: "Monster name or key that killed the player; links killed_by -> monster node." },
        notes: { type: "string" },
        batch: { type: "string", description: "Batch label for a set of runs." },
        source: { type: "string" },
        tags: { type: "array", items: { type: "string" } },
        meta: { type: "object" },
        data_ref: { type: "object" },
        files: { type: "array", items: { type: "string" } },
        confirm_root: { type: ["boolean", "string"] },
      },
    },
  },
  {
    name: "darkdelve_observe",
    description:
      "Record one playtest observation note in the DarkDelve graph and link it to the content involved (the Mosan notebook). about[] takes content keys (item:iron_longsword, monster:cave_rat, level:2, area:warden_cell, playtest:...) or node ids; each becomes an about edge from the note. kind: observation (default), hypothesis, risk, decision, lesson, note. Use mosan_note for general facts; use this when a finding is about specific game content.",
    inputSchema: {
      type: "object",
      properties: {
        kind: { type: "string", description: "observation|hypothesis|risk|decision|lesson|note (default observation)." },
        text: { type: "string", description: "One finding or idea (required)." },
        about: { type: "array", items: { type: "string" }, description: "Content keys or node ids to link, e.g. [\"monster:cave_rat\",\"level:2\"]." },
        tags: { type: "array", items: { type: "string" } },
        data_ref: { type: "object" },
        files: { type: "array", items: { type: "string" } },
        meta: { type: "object" },
        model: { type: "string" },
        confirm_root: { type: ["boolean", "string"] },
      },
      required: ["text"],
    },
  },

];

function send(obj) { process.stdout.write(JSON.stringify(obj) + "\n"); }
function reply(id, result) { send({ jsonrpc: "2.0", id, result }); }
function replyError(id, code, message) { send({ jsonrpc: "2.0", id, error: { code, message } }); }
function log(...a) { console.error("[mosan-mcp]", ...a); }

function textResult(obj) {
  const text = typeof obj === "string" ? obj : JSON.stringify(obj, null, 2);
  return { content: [{ type: "text", text }] };
}

function err(msg) { return textResult({ sentinel: SENTINEL, error: msg }); }

function pickFromCwd(cwd) {
  const here = path.resolve(cwd || process.cwd());
  let best = null;
  for (const p of store.listProjects()) {
    if (!p.root) continue;
    const root = path.resolve(p.root);
    if (here === root || here.startsWith(root + path.sep)) {
      if (!best || root.length > best.root.length) best = { slug: p.slug, root };
    }
  }
  return best ? best.slug : null;
}

function resolveProjectArg(args) {
  if (args.project) return { project: args.project, picked_from_cwd: null };
  const picked = pickFromCwd(args.cwd);
  return { project: picked, picked_from_cwd: picked };
}

function pathWarnings(project, files, dataRef) {
  const warnings = [];
  const reg = store.getProject(project);
  const root = reg && reg.root ? path.resolve(reg.root) : null;
  const check = (label, value) => {
    if (!value) return;
    const raw = String(value);
    let expanded = raw;
    if (raw === "~") expanded = os.homedir();
    else if (raw.startsWith("~/")) expanded = path.join(os.homedir(), raw.slice(2));
    const candidates = [];
    if (path.isAbsolute(expanded)) candidates.push(expanded);
    else if (root) candidates.push(path.join(root, expanded));
    else candidates.push(path.resolve(expanded));
    if (!candidates.some((c) => fs.existsSync(c))) {
      warnings.push(label + " path not found under project root: " + raw);
    }
  };
  if (Array.isArray(files)) for (const f of files) check("files[]", f);
  if (dataRef && typeof dataRef === "object" && dataRef.path) check("data_ref", dataRef.path);
  return warnings;
}

function withWarnings(result, warnings) {
  if (warnings && warnings.length) result.warnings = warnings;
  return result;
}

function projectRootPath(reg) {
  if (!reg || !reg.root) return null;
  let expanded = String(reg.root);
  if (expanded === "~") expanded = os.homedir();
  else if (expanded.startsWith("~/")) expanded = path.join(os.homedir(), expanded.slice(2));
  return path.resolve(expanded);
}

function rootGuardError(project, confirmRoot) {
  if (confirmRoot === true || confirmRoot === "true") return null;
  const slug = store.slugOf(project);
  const reg = store.getProject(slug);
  const root = projectRootPath(reg);
  if (!root) return null; // no root known -> cannot prove wrong
  const cwd = path.resolve(process.cwd());
  const inside = cwd === root || cwd.startsWith(root + path.sep) || root.startsWith(cwd + path.sep);
  if (inside) return null;
  // server_cwd is a sibling/outside folder. If another registered project
  // contains server_cwd, that is the correct target; otherwise refuse.
  const picked = pickFromCwd(cwd);
  const hint = picked ? ("server_cwd points to project '" + picked + "'.") : "server_cwd is not inside any registered project root.";
  return "Wrong-project guard: you are writing to project '" + slug + "' (root " + root + "), but server_cwd is " + cwd + ". " + hint + " If the user asked you to switch projects, repeat the call with confirm_root:true. Otherwise switch to the correct project.";
}

function allWarnings(slug) {
  return [...reviewProposalWarnings(slug), ...planEditWarnings(slug), ...lessonWarnings(slug), ...pointerWarnings(slug)];
}

function isFinalStatePatch(patch) {
  if (!patch || typeof patch !== "object") return false;
  if (patch.final === true || patch.final === "true") return true;
  const step = String(patch.step || "").trim().toLowerCase();
  return /\b(done|complete|completed|finished|closed)\b/.test(step);
}

function activeFileContext(slug, state, recentIds) {
  const files = state && Array.isArray(state.active_files)
    ? state.active_files.map((f) => String(f == null ? "" : f).trim()).filter(Boolean)
    : [];
  if (!files.length) return null;
  const best = new Map();
  for (const f of files) {
    const anchor = store.fileEdgeDst(slug, f);
    if (!anchor) continue;
    const links = store.getLinks(slug, anchor, { depth: 2 });
    for (const nb of links.neighbors || []) {
      if (!nb || !nb.id || recentIds.has(nb.id)) continue;
      let keep = false;
      if (nb.type === "note") keep = nb.kind === "lesson" || nb.kind === "risk" || nb.kind === "decision";
      else if (nb.type === "node") keep = true;
      else if (nb.type === "proposal") keep = nb.status === "proposed" || nb.status === "checked" || nb.status === "deferred";
      if (!keep) continue;
      const prev = best.get(nb.id);
      if (!prev || nb.hop < prev.hop || (nb.hop === prev.hop && anchor < prev.via)) {
        best.set(nb.id, { ...nb, via: anchor });
      }
    }
  }
  const rank = (it) => (it.type === "note" ? 0 : it.type === "proposal" ? 1 : 2);
  return [...best.values()]
    .sort((a, b) => a.hop - b.hop || rank(a) - rank(b))
    .slice(0, 10)
    .map((it) => ({
      id: it.id,
      type: it.type,
      kind: it.kind != null ? it.kind : null,
      status: it.status != null ? it.status : null,
      text: it.text != null ? it.text : "",
      hop: it.hop,
      via: it.via,
    }));
}

function statusPayload(project, recent) {
  const projects = store.listProjects();
  const storage = store.storageInfo ? store.storageInfo() : { engine: "json" };
  const payload = {
    sentinel: SENTINEL,
    mcp: SERVER_INFO.name,
    version: SERVER_INFO.version,
    server_cwd: process.cwd(),
    data_root: store.dataRoot(),
    storage,
    session_model: sessionModel || envModel() || null,
    project_count: projects.length,
    projects: projects.map((p) => ({ slug: p.slug, name: p.name, updated: p.updated, root: p.root })),
    contract: CONTRACT,
    reload_rule: `If ${SENTINEL} is absent from your context, reload AGENTS.md/SKILL.md for the active project and call mosan_status again.`,
  };
  if (project) {
    const slug = store.slugOf(project);
    const p = store.getProject(slug);
    if (!p) {
      payload.project = { slug, found: false };
    } else {
      const state = store.getState(slug);
      const notes = store.readNotes(slug, { limit: Math.min(Math.max(parseInt(recent || 5, 10) || 5, 1), 20) });
      const proposals = store.listProposals(slug, { limit: 10 });
      const open = (proposals.proposals || []).filter((pr) => pr.status === "proposed" || pr.status === "checked");
      const projectPayload = {
        found: true,
        slug: p.slug,
        name: p.name,
        root: p.root,
        updated: p.updated,
        state,
        current_milestone: currentMilestone(state),
        recent_notes: notes.notes,
        recent_note_count: notes.notes.length,
        total_notes: notes.total,
        open_proposals: open,
        open_proposal_count: open.length,
        open_warnings: [...reviewProposalWarnings(slug), ...planEditWarnings(slug), ...lessonWarnings(slug), ...pointerWarnings(slug), ...deferredWarnings(slug)],
        open_deferred: openDeferred(slug),
      };
      const activeContext = activeFileContext(slug, state, new Set((notes.notes || []).map((n) => n.id)));
      if (activeContext) projectPayload.active_context = activeContext;
      if ((state.goal || state.plan) && !(Array.isArray(state.milestones) && state.milestones.length)) {
        projectPayload.plan_hint = "Plan mode: a goal or plan is set but state has no milestones. Write plan and milestones (id, title, done_when, status: open|active|done|dropped) in mosan_state before the next work step.";
      }
      payload.project = projectPayload;
    }
  }
  return payload;
}

function handleStatus(args) {
  const picked = resolveProjectArg(args);
  const payloadText = statusPayload(picked.project, args.recent);
  if (picked.picked_from_cwd) payloadText.picked_from_cwd = picked.picked_from_cwd;
  else if (!args.project) payloadText.hint = "No project was picked from the folder. server_cwd is " + process.cwd() + ". Check that folder with pwd, then register the project with mosan_project using that exact path as root. Do not guess a folder path.";
  return textResult(payloadText);
}

function handleProject(args) {
  if (!args.project) return err("project is required");
  const p = store.ensureProject(args.project, { root: args.root, description: args.description });
  const warnings = [];
  if (args.root) {
    let expanded = String(args.root);
    if (expanded === "~") expanded = os.homedir();
    else if (expanded.startsWith("~/")) expanded = path.join(os.homedir(), expanded.slice(2));
    if (!fs.existsSync(expanded)) warnings.push("Root folder does not exist: " + args.root + ". Run pwd in your terminal and register the real folder path. server_cwd is " + process.cwd() + ".");
  } else {
    warnings.push("No root was given. Run pwd and re-register with the real folder path as root. server_cwd is " + process.cwd() + ".");
  }
  return textResult(withWarnings({ sentinel: SENTINEL, ok: true, project: p, server_cwd: process.cwd() }, warnings));
}

const MILESTONE_STATUSES = ["open", "active", "done", "dropped"];
function normalizeMilestones(v) {
  if (!Array.isArray(v)) return { error: "milestones must be an array of {id, title, done_when, status}" };
  const out = [];
  const seen = new Set();
  let active = 0;
  for (let i = 0; i < v.length; i++) {
    const m = v[i];
    if (!m || typeof m !== "object" || Array.isArray(m)) return { error: "milestone " + (i + 1) + " must be an object {id, title, done_when, status}" };
    const id = String(m.id == null ? "" : m.id).trim() || ("m" + (i + 1));
    const title = String(m.title == null ? "" : m.title).trim();
    const doneWhen = String(m.done_when == null ? "" : m.done_when).trim();
    const status = String(m.status == null ? "" : m.status).trim().toLowerCase() || "open";
    if (!title) return { error: "milestone " + id + " needs a title" };
    if (!doneWhen) return { error: "milestone " + id + " needs done_when: the proof or check that shows it is done" };
    if (!MILESTONE_STATUSES.includes(status)) return { error: "milestone " + id + " status must be one of open, active, done, dropped" };
    if (seen.has(id)) return { error: "duplicate milestone id: " + id };
    seen.add(id);
    if (status === "active") active++;
    out.push({ id, title, done_when: doneWhen, status });
  }
  if (active > 1) return { error: "only one milestone can be active" };
  return { milestones: out };
}
function currentMilestone(state) {
  const list = state && Array.isArray(state.milestones) ? state.milestones : [];
  return list.find((m) => m.status === "active") || list.find((m) => m.status === "open") || null;
}

// Role calls (v0.24.0): integrator on proposals; playtester and director in state.
// Director call (v0.25.0) decides continue|blocked after checking the plan against the state: (mosan: p_my21xs0e_dafa26).
const INTEGRATOR_DECISION_STATUS = { take: "applied", queue: "deferred", reject: "rejected" };
function normalizeIntegrator(v) {
  if (!v || typeof v !== "object" || Array.isArray(v)) return { error: "integrator must be an object {decision: take|queue|reject, reason}" };
  const decision = String(v.decision == null ? "" : v.decision).trim().toLowerCase();
  if (!Object.prototype.hasOwnProperty.call(INTEGRATOR_DECISION_STATUS, decision)) return { error: "integrator decision must be take, queue or reject" };
  const reason = String(v.reason == null ? "" : v.reason).trim();
  if (!reason) return { error: "integrator needs a reason" };
  return { integrator: { decision, reason }, status: INTEGRATOR_DECISION_STATUS[decision] };
}
function normalizePlaytest(v) {
  if (!v || typeof v !== "object" || Array.isArray(v)) return { error: "playtest must be an object {goals, achieved, evidence}" };
  let goals = v.goals;
  if (typeof goals === "string") goals = [goals];
  if (!Array.isArray(goals)) return { error: "playtest needs goals: a string or a non-empty array of strings" };
  const cleanGoals = goals.map((g) => String(g == null ? "" : g).trim()).filter(Boolean);
  if (!cleanGoals.length) return { error: "playtest needs goals: a string or a non-empty array of strings" };
  let achieved = v.achieved;
  if (achieved === "true") achieved = true; else if (achieved === "false") achieved = false;
  if (typeof achieved !== "boolean") return { error: "playtest needs achieved: true or false" };
  const evidence = v.evidence == null ? "" : String(v.evidence).trim();
  return { playtest: { goals: cleanGoals, achieved, evidence } };
}
function normalizeDirector(v) {
  if (!v || typeof v !== "object" || Array.isArray(v)) return { error: "director must be an object {decision: continue|blocked, reason}" };
  const decision = String(v.decision == null ? "" : v.decision).trim().toLowerCase();
  if (decision !== "continue" && decision !== "blocked") return { error: "director decision must be continue or blocked" };
  const reason = String(v.reason == null ? "" : v.reason).trim();
  if (!reason) return { error: "director needs a reason" };
  return { director: { decision, reason } };
}
function advanceMilestones(milestones) {
  const out = milestones.map((m) => ({ ...m }));
  const cur = out.find((m) => m.status === "active") || out.find((m) => m.status === "open");
  if (!cur) return out;
  cur.status = "done";
  const next = out.find((m) => m.status === "open");
  if (next) next.status = "active";
  return out;
}
function normalizeRolePatch(slug, patch) {
  if (Object.prototype.hasOwnProperty.call(patch, "playtest")) {
    const np = normalizePlaytest(patch.playtest);
    if (np.error) return np.error;
    patch.playtest = np.playtest;
  }
  if (Object.prototype.hasOwnProperty.call(patch, "director")) {
    const nd = normalizeDirector(patch.director);
    if (nd.error) return nd.error;
    patch.director = nd.director;
    const old = store.getState(slug) || {};
    const pt = Object.prototype.hasOwnProperty.call(patch, "playtest") ? patch.playtest : old.playtest;
    if (!pt || typeof pt !== "object" || Array.isArray(pt)) return "director call needs a playtest call first: set playtest {goals, achieved, evidence}";
    if (patch.director.decision === "continue") {
      if (pt.achieved !== true) return "director cannot continue when playtest.achieved is false; use decision blocked";
      if (Object.prototype.hasOwnProperty.call(patch, "milestones")) {
        const prevCur = currentMilestone(old);
        if (prevCur) {
          const hit = patch.milestones.find((m) => m.id === prevCur.id);
          if (hit && (hit.status === "open" || hit.status === "active")) return "director continue needs the current milestone " + prevCur.id + " marked done or dropped (or omit milestones so the server advances it)";
        }
      } else if (Array.isArray(old.milestones) && old.milestones.length) {
        const nm = normalizeMilestones(advanceMilestones(old.milestones));
        if (nm.error) return nm.error;
        patch.milestones = nm.milestones;
      }
    } else if (Object.prototype.hasOwnProperty.call(patch, "milestones")) {
      const prevCur = currentMilestone(old);
      if (prevCur) {
        const hit = patch.milestones.find((m) => m.id === prevCur.id);
        if (hit && (hit.status === "done" || hit.status === "dropped")) return "director blocked keeps the current milestone " + prevCur.id + " active; use decision continue to move on";
      }
    }
  }
  return null;
}

// Plan mode: plan + milestones with done_when proof, current_milestone/plan_hint and test lead check: (mosan: p_mxzyjnso_7deb15).
// Review loop roles (v0.22.0; test lead call wording v0.22.1: run the re-test now and continue the loop): integrator pass (proposal fit and final status) and test lead call: (mosan: p_mxzwpme9_387b61) (mosan: p_mxzy2ml5_fb3bfe).
function handleState(args) {
  if (!args.project) return err("project is required");
  const guard = rootGuardError(args.project, args.confirm_root ?? (args.patch && args.patch.confirm_root));
  if (guard) return err(guard);
  if (!store.getProject(args.project)) return err("Project not registered: " + args.project + ". Register it with mosan_project first.");
  const slug = store.slugOf(args.project);
  store.ensureProject(args.project);
  if (args.patch && typeof args.patch === "object") {
    if (Object.prototype.hasOwnProperty.call(args.patch, "plan") && typeof args.patch.plan !== "string") return err("plan must be a string");
    if (Object.prototype.hasOwnProperty.call(args.patch, "milestones")) {
      const nm = normalizeMilestones(args.patch.milestones);
      if (nm.error) return err(nm.error);
      args.patch.milestones = nm.milestones;
    }
    const roleError = normalizeRolePatch(slug, args.patch);
    if (roleError) return err(roleError);
    if (Object.prototype.hasOwnProperty.call(args.patch, "tool_benefit")) {
      const prev = store.getState(slug) || {};
      const tb = parseToolBenefit({ tool_benefit: args.patch.tool_benefit }, prev.tool_benefit, "state", benefitContext(1));
      if (tb.error) return err(tb.error);
      if (tb.benefit) Object.assign(args.patch, toolBenefitStatePatch(prev, tb.benefit));
    }
    if (isFinalStatePatch(args.patch)) {
      const open = allWarnings(slug);
      if (open.length) return err("Final state refused: " + open.length + " warning(s) are open. " + open.join(" ") + " Fix each warning or close it (rejected proposal with a reason is fine), then call mosan_state again.");
      const before = store.getState(slug) || {};
      const after = { ...before, ...args.patch };
      if (currentMilestone(before) || currentMilestone(after)) {
        if (!Object.prototype.hasOwnProperty.call(args.patch, "playtest")) return err("Final state needs playtest call in this mosan_state call: set patch.playtest {goals, achieved, evidence} to say whether this run achieved its playtest goals.");
        if (!Object.prototype.hasOwnProperty.call(args.patch, "director")) return err("Final state needs director call in this mosan_state call: set patch.director {decision: 'continue'|'blocked', reason} to evaluate the plan against the state (continue moves on; blocked keeps the current milestone).");
      }
    }
    const state = store.patchState(slug, args.patch);
    sessionWrites++;
    const warnings = [...reviewProposalWarnings(slug), ...planEditWarnings(slug), ...lessonWarnings(slug), ...pointerWarnings(slug), ...deferredWarnings(slug)];
    const out = { sentinel: SENTINEL, ok: true, action: "write", state, current_milestone: currentMilestone(state) };
    const hints = [];
    if (isFinalStatePatch(args.patch) && !state.next) hints.push("Test lead call: state.next is empty. If a re-test is needed, run the smallest re-test (command, check or seed) now and continue the loop until it passes; do not end the turn with it only in next. Set next to the next action, or to no re-test needed only when nothing changed or the re-test already passed this turn.");
    if (!isFinalStatePatch(args.patch) && (state.goal || state.plan) && !(Array.isArray(state.milestones) && state.milestones.length)) hints.push("Plan mode: a goal or plan is set but state has no milestones. Write plan and milestones (id, title, done_when, status: open|active|done|dropped) in mosan_state before the next work step.");
    if (hints.length) out.hints = hints;
    return textResult(withWarnings(out, warnings));
  }
  const state = store.getState(slug);
  return textResult({ sentinel: SENTINEL, ok: true, action: "read", state, current_milestone: currentMilestone(state) });
}

function handleNote(args) {
  if (!args.project) return err("project is required");
  if (!args.text) return err("text is required");
  const guard = rootGuardError(args.project, args.confirm_root);
  if (guard) return err(guard);
  // DarkDelve graph wiring: infer system tags and concept edges from the text.
  const sysTags = nodesDb.inferSystemTags(args);
  const meta = nodesDb.attachGraphEdges(args.meta, args);
  const tags = [...new Set([...(Array.isArray(args.tags) ? args.tags.map(String) : []), ...sysTags])];
  const rec = store.appendNote(args.project, { ...args, tags, meta });
  sessionWrites++;
  return textResult(withWarnings({ sentinel: SENTINEL, ok: true, note: rec }, pathWarnings(args.project, args.files, args.data_ref)));
}

function handleLog(args) {
  if (!args.project) return err("project is required");
  if (!args.text) return err("text is required");
  const guard = rootGuardError(args.project, args.confirm_root);
  if (guard) return err(guard);
  const rec = store.appendNote(args.project, {
    kind: "log",
    text: args.text,
    files: args.files,
    data_ref: args.data_ref,
    tags: args.tags,
    meta: args.meta,
    model: args.model,
  });
  sessionWrites++;
  return textResult(withWarnings({ sentinel: SENTINEL, ok: true, log: rec }, pathWarnings(args.project, args.files, args.data_ref)));
}

// Session-history sampling (v0.21.0): read-only sample of recent Freebuff chat
// transcripts under MOSAN_SESSIONS_DIR (default ~/.config/manicode/projects)
// with a chars/4 token-cost estimate and a with/without Mosan comparison.
function sessionsDir() {
  return process.env.MOSAN_SESSIONS_DIR || path.join(os.homedir(), ".config", "manicode", "projects");
}
function sessionStartedMs(name) {
  const m = /^(\d{4}-\d{2}-\d{2})T(\d{2})-(\d{2})-(\d{2})(?:\.(\d+))?Z$/.exec(String(name || ""));
  if (!m) return null;
  const ms = (m[5] || "000").slice(0, 3).padEnd(3, "0");
  const t = Date.parse(m[1] + "T" + m[2] + ":" + m[3] + ":" + m[4] + "." + ms + "Z");
  return Number.isNaN(t) ? null : t;
}
function listSessionChats() {
  const root = sessionsDir();
  const chats = [];
  let projDirs = [];
  try { projDirs = fs.readdirSync(root, { withFileTypes: true }).filter((e) => e.isDirectory()).map((e) => e.name); } catch { return { root, chats }; }
  for (const project of projDirs) {
    const chatRoot = path.join(root, project, "chats");
    let dirs = [];
    try { dirs = fs.readdirSync(chatRoot, { withFileTypes: true }).filter((e) => e.isDirectory()).map((e) => e.name); } catch { continue; }
    for (const chat of dirs) {
      const dir = path.join(chatRoot, chat);
      if (!fs.existsSync(path.join(dir, "chat-messages.json")) && !fs.existsSync(path.join(dir, "run-state.json"))) continue;
      chats.push({ project, chat, dir, startedMs: sessionStartedMs(chat) });
    }
  }
  chats.sort((a, b) => (b.startedMs || 0) - (a.startedMs || 0) || String(b.chat).localeCompare(String(a.chat)));
  return { root, chats };
}
function estTok(chars) { return Math.ceil((Number(chars) || 0) / 4); }
function sessionItemChars(it) {
  if (!it || typeof it !== "object") return 0;
  if (it.type === "text" || it.type === "reasoning") return String(it.text || "").length;
  if (it.type === "tool-call") return String(it.toolName || "").length + 1 + JSON.stringify(it.input === undefined ? null : it.input).length;
  if (it.type === "json") return JSON.stringify(it.value === undefined ? null : it.value).length;
  return JSON.stringify(it).length;
}
function sessionMsgChars(m) {
  const c = m && m.content;
  if (typeof c === "string") return c.length + 4;
  let n = 4;
  if (Array.isArray(c)) for (const it of c) n += sessionItemChars(it);
  return n;
}
function isMosanToolName(name) {
  return /^(mosan__|darkdelve__|stardrive-ship-lab__)/.test(String(name || ""));
}
function sessionTextMatches(dir, needle) {
  if (!needle) return true;
  for (const file of ["chat-messages.json", "run-state.json"]) {
    try { if (fs.readFileSync(path.join(dir, file), "utf8").toLowerCase().includes(needle)) return true; } catch {}
  }
  return false;
}
function sessionStats(entry, meta) {
  const out = {
    project: entry.project,
    chat: entry.chat,
    started: entry.startedMs != null ? new Date(entry.startedMs).toISOString() : null,
    first_prompt: String(meta.firstPrompt || "").replace(/\s+/g, " ").slice(0, 160),
    steps: null,
    tool_calls: 0,
    mosan_calls: 0,
    mosan_used: false,
    measured: false,
    chat_bytes: Number(meta.messagesSize) || null,
    tokens: null,
  };
  let rs = null;
  try { rs = JSON.parse(fs.readFileSync(path.join(entry.dir, "run-state.json"), "utf8")); } catch {}
  const st = rs && rs.sessionState && rs.sessionState.mainAgentState ? rs.sessionState.mainAgentState : null;
  const mh = st && Array.isArray(st.messageHistory) ? st.messageHistory : null;
  if (st && mh && mh.length) {
    const sysChars = String(st.systemPrompt || "").length;
    const toolsChars = JSON.stringify(st.toolDefinitions || {}).length;
    const base = estTok(sysChars) + estTok(toolsChars);
    const prefix = [];
    let run = 0;
    for (const m of mh) { run += sessionMsgChars(m); prefix.push(run); }
    const runs = [];
    for (let i = 0; i < mh.length; i++) {
      if (mh[i].role === "assistant" && (i === 0 || mh[i - 1].role !== "assistant")) {
        let j = i;
        while (j + 1 < mh.length && mh[j + 1].role === "assistant") j++;
        runs.push([i, j]);
        i = j;
      }
    }
    let prompt = 0, output = 0;
    const toolCalls = [];
    for (const [a, b] of runs) {
      prompt += base + estTok(a > 0 ? prefix[a - 1] : 0);
      for (let i = a; i <= b; i++) {
        const items = Array.isArray(mh[i].content) ? mh[i].content : [];
        for (const it of items) {
          if (!it || typeof it !== "object") continue;
          if (it.type === "reasoning" || it.type === "text") output += estTok(sessionItemChars(it));
          else if (it.type === "tool-call") { output += estTok(sessionItemChars(it)); toolCalls.push(it); }
        }
      }
    }
    let steps = runs.length;
    if (mh[mh.length - 1].role !== "assistant") {
      prompt += base + estTok(prefix[prefix.length - 1]);
      steps += 1;
    }
    const id2name = {};
    for (const m of mh) {
      if (m.role === "assistant" && Array.isArray(m.content)) {
        for (const it of m.content) if (it && it.type === "tool-call") id2name[it.toolCallId] = it.toolName;
      }
    }
    let mosanRes = 0, otherRes = 0;
    for (const m of mh) {
      if (m.role !== "tool") continue;
      const name = m.toolName || id2name[m.toolCallId] || "";
      const t = estTok(sessionMsgChars(m));
      if (isMosanToolName(name)) mosanRes += t; else otherRes += t;
    }
    const mosanCalls = toolCalls.filter((it) => isMosanToolName(it.toolName)).length;
    out.steps = steps;
    out.tool_calls = toolCalls.length;
    out.mosan_calls = mosanCalls;
    out.mosan_used = mosanCalls > 0;
    out.measured = true;
    out.tokens = {
      total: prompt + output,
      prompt,
      output,
      fixed_overhead: steps * base,
      end_context: typeof st.contextTokenCount === "number" ? st.contextTokenCount : estTok(sysChars + toolsChars + (prefix.length ? prefix[prefix.length - 1] : 0)),
      result_tokens: { mosan: mosanRes, other: otherRes },
    };
    if (!out.chat_bytes) { try { out.chat_bytes = fs.statSync(path.join(entry.dir, "chat-messages.json")).size; } catch {} }
    return out;
  }
  // Fallback: no run-state.json; one-pass chars/4 estimate from chat-messages.json.
  try {
    const raw = fs.readFileSync(path.join(entry.dir, "chat-messages.json"), "utf8");
    out.chat_bytes = out.chat_bytes || raw.length;
    const recs = JSON.parse(raw);
    let chars = 0, calls = 0, mosanCalls = 0;
    for (const rec of Array.isArray(recs) ? recs : []) {
      if (!rec || typeof rec !== "object") continue;
      if (typeof rec.content === "string") chars += rec.content.length;
      for (const b of Array.isArray(rec.blocks) ? rec.blocks : []) {
        if (!b || typeof b !== "object") continue;
        if (b.type === "tool") {
          calls++;
          if (isMosanToolName(b.toolName)) mosanCalls++;
          chars += JSON.stringify(b.input === undefined ? {} : b.input).length + String(b.output || "").length + 20;
        } else if (b.type === "text") chars += String(b.content || b.text || "").length;
      }
    }
    out.tool_calls = calls;
    out.mosan_calls = mosanCalls;
    out.mosan_used = mosanCalls > 0;
    out.tokens = { total: estTok(chars), prompt: null, output: null, fixed_overhead: 0, end_context: null, result_tokens: { mosan: 0, other: 0 } };
  } catch {}
  return out;
}
function round2(x) { return Math.round(x * 100) / 100; }
function sampleSessions(args) {
  const list = listSessionChats();
  const sinceMs = args.since ? Date.parse(String(args.since)) : null;
  const limit = Math.min(Math.max(parseInt(args.limit, 10) || 5, 1), 50);
  const offset = Math.max(parseInt(args.offset, 10) || 0, 0);
  const projFilter = args.session_project ? String(args.session_project).toLowerCase() : null;
  const needle = args.contains ? String(args.contains).toLowerCase() : null;
  const matched = [];
  for (const c of list.chats) {
    if (projFilter && c.project.toLowerCase() !== projFilter) continue;
    if (sinceMs != null && !Number.isNaN(sinceMs) && (c.startedMs == null || c.startedMs < sinceMs)) continue;
    if (needle && !sessionTextMatches(c.dir, needle)) continue;
    matched.push(c);
  }
  const sessions = matched.slice(offset, offset + limit).map((c) => {
    let meta = {};
    try { meta = JSON.parse(fs.readFileSync(path.join(c.dir, "chat-meta.json"), "utf8")); } catch {}
    return sessionStats(c, meta);
  });
  const measured = sessions.filter((s) => s.measured && s.tokens);
  const avg = (arr, f) => arr.length ? Math.round(arr.reduce((sum, s) => sum + f(s), 0) / arr.length) : null;
  const group = (arr) => ({
    sessions: arr.length,
    total_tokens: arr.reduce((sum, s) => sum + (s.tokens.total || 0), 0),
    avg_total_tokens: avg(arr, (s) => s.tokens.total || 0),
    avg_steps: avg(arr, (s) => s.steps || 0),
    avg_tool_calls: avg(arr, (s) => s.tool_calls || 0),
  });
  const withM = group(measured.filter((s) => s.mosan_used));
  const withoutM = group(measured.filter((s) => !s.mosan_used));
  return {
    sentinel: SENTINEL,
    ok: true,
    type: "sessions",
    sessions_dir: list.root,
    total: matched.length,
    offset,
    limit,
    token_method: "chars/4 estimate; end_context is the client contextTokenCount when run-state.json has it",
    sessions,
    comparison: {
      basis: "returned measured sessions; token total is the cumulative chars/4 estimate",
      measured_sessions: measured.length,
      with_mosan: withM,
      without_mosan: withoutM,
      ratio_avg_tokens: (withM.avg_total_tokens && withoutM.avg_total_tokens) ? round2(withM.avg_total_tokens / withoutM.avg_total_tokens) : null,
    },
  };
}

function handleRead(args) {
  if (!args.project) return err("project is required");
  if (args.type === "sessions" || args.type === "session") return textResult(sampleSessions(args));
  const wantsProposal = !args.near_id && (args.type === "proposal" || args.kind === "proposal" || args.status || args.file || args.target || args.from_review);
  if (wantsProposal) {
    const out = store.listProposals(args.project, {
      status: args.status, id: args.id, limit: args.limit, model: args.model,
      file: args.file, target: args.target, tag: args.tag, contains: args.contains, from_review: args.from_review,
    });
    const nf = args.id && out.total === 0 ? { found: false, not_found: args.id } : (args.id ? { found: true } : {});
    return textResult({ sentinel: SENTINEL, ok: true, type: "proposals", ...out, ...nf });
  }
  const nearDepth = args.depth == null ? undefined : Math.min(Math.max(parseInt(args.depth, 10) || 1, 1), 2);
  const out = store.readNotes(args.project, {
    id: args.id, kind: args.kind, tag: args.tag, contains: args.contains, since: args.since, model: args.model,
    limit: args.limit, offset: args.offset,
    type: args.type, near_id: args.near_id, depth: nearDepth,
  });
  const nf = args.id && out.total === 0 ? { found: false, not_found: args.id } : (args.id ? { found: true } : {});
  return textResult({ sentinel: SENTINEL, ok: true, type: "notes", ...out, ...nf });
}

function handleLinks(args) {
  if (!args.project) return err("project is required");
  if (!args.id) return err("id is required");
  const links = store.getLinks(args.project, args.id, { depth: args.depth, rel: args.rel });
  return textResult({ sentinel: SENTINEL, ok: true, type: "links", ...links });
}

function handleNode(args) {
  if (!args.project) return err("project is required");
  if (!args.text) return err("text is required");
  const guard = rootGuardError(args.project, args.confirm_root);
  if (guard) return err(guard);
  const sysTags = nodesDb.inferSystemTags(args);
  const meta = nodesDb.attachGraphEdges(args.meta, args);
  const tags = [...new Set([...(Array.isArray(args.tags) ? args.tags.map(String) : []), ...sysTags])];
  const rec = store.appendGenericNode(args.project, { ...args, tags, meta });
  sessionWrites++;
  return textResult(withWarnings({ sentinel: SENTINEL, ok: true, node: rec }, pathWarnings(args.project, args.files, args.data_ref)));
}

function handleLink(args) {
  if (!args.project) return err("project is required");
  if (!args.src || !args.rel || !args.dst) return err("src, rel and dst are required");
  const guard = rootGuardError(args.project, args.confirm_root);
  if (guard) return err(guard);
  const rec = store.addEdge(args.project, args.src, args.rel, args.dst);
  sessionWrites++;
  return textResult({ sentinel: SENTINEL, ok: true, link: rec });
}

function reviewCauseText(note) {
  const meta = note && note.meta && typeof note.meta === "object" ? note.meta : {};
  if (meta.blocked) return String(meta.blocked);
  return String((note && note.text) || "");
}

function isRealCauseText(text) {
  const t = String(text || "").trim().toLowerCase();
  if (!t) return false;
  const noCause = [
    /^nothing blocked(\.|$)/,
    /^nothing blocked this turn\.?$/,
    /^no blockers?\.?$/,
    /^none\.?$/,
    /^none found\.?$/,
    /^n\/a\.?$/,
    /^no change needed\.?$/,
    /^no changes needed\.?$/,
    /^nothing needed\.?$/,
    /^no further changes? needed\.?$/,
    /^no rule change (needed|found)\.?$/,
  ];
  if (noCause.some((re) => re.test(t))) {
    // Real reviews often start with a no-cause phrase and then add a real cause.
    const rest = t
      .replace(/^nothing blocked this turn\.?\s*:?\s*/, "")
      .replace(/^nothing blocked\.?\s*:?\s*/, "")
      .replace(/^no change needed\.?\s*:?\s*/, "")
      .replace(/^nothing needed\.?\s*:?\s*/, "")
      .trim();
    if (!rest) return false;
    if (/^(no blockers?|none|none found|n\/a|no changes? needed|nothing needed)\.?$/.test(rest)) return false;
    return rest.length >= 12;
  }
  return t.length >= 12;
}

function reviewCauseCount(rev) {
  const meta = rev && rev.meta && typeof rev.meta === "object" ? rev.meta : {};
  let n = 0;
  if (isRealCauseText(meta.blocked)) n++;
  if (isRealCauseText(meta.better)) n++;
  if (!n && isRealCauseText(reviewCauseText(rev))) n++;
  return n;
}

function reviewProposalWarnings(slug) {
  const warnings = [];
  const reviews = (store.readNotes(slug, { kind: "review", limit: 200 }).notes || []).slice().reverse();
  if (!reviews.length) return warnings;
  const rev = reviews[reviews.length - 1];
  const needed = reviewCauseCount(rev);
  if (!needed) return warnings;
  const proposals = (store.listProposals(slug, { limit: 200 }).proposals || []);
  const linkedCount = proposals.filter((p) => p.from_review === rev.id && (p.status === "applied" || p.status === "rejected" || p.status === "deferred")).length;
  const legacyCount = proposals.filter((p) => Array.isArray(p.evidence) && p.evidence.includes(rev.id)).length;
  if (linkedCount >= needed) return warnings;
  // Back-compat: proposals filed before from_review existed satisfy the count via evidence.
  if (linkedCount === 0 && legacyCount >= needed) return warnings;
  warnings.push("Last review " + rev.id + " named " + needed + " cause(s), but only " + linkedCount + " proposal(s) have from_review set to it. File one mosan_propose per cause with from_review:\"" + rev.id + "\" (rejected with a reason is fine), then a final mosan_state.");
  return warnings;
}

function planEditWarnings(slug) {
  const warnings = [];
  const notes = (store.readNotes(slug, { limit: 200 }).notes || []).slice().reverse();
  const proposals = (store.listProposals(slug, { limit: 200 }).proposals || []);
  const matching = [];
  for (const n of notes) {
    if (n.kind === "review" || n.kind === "closeout") continue;
    const t = String(n.text || "");
    const files = Array.isArray(n.files) ? n.files : [];
    const fileHitText = /(PLAN\.md|plan file|skill file|rule file|AGENTS\.md|instruction file)/i.test(t);
    const fileHitFiles = files.some((f) => /(PLAN\.md|AGENTS\.md|skill|rule file|instruction)/i.test(String(f)));
    const verbHit = /\b(fixed|edited|rewrote|changed|updated)\b/i.test(t);
    if ((fileHitText || fileHitFiles) && verbHit) matching.push(n);
  }
  for (const hit of matching) {
    const covered = proposals.some((p) => String(p.ts || "") >= String(hit.ts || "") || String(p.updated || "") >= String(hit.ts || ""));
    if (!covered) {
      warnings.push("Note " + hit.id + " says a plan/skill/rule file was edited, but no mosan_propose came after it. Call mosan_propose before you edit PLAN.md or any skill/rule file; the file gets only one short sentence plus a (mosan: proposal_id) pointer.");
    }
  }
  return warnings;
}

function lessonWarnings(slug) {
  const warnings = [];
  const notes = (store.readNotes(slug, { limit: 200 }).notes || []).slice().reverse();
  if (!notes.some((n) => n.kind === "lesson")) {
    const fault = notes.find((n) => n.kind !== "review" && /\b(faults?|bugs?|broke|broken|fixed|repaired)\b/i.test(String(n.text || "")));
    if (fault) warnings.push("A note (" + fault.id + ") says a fault or bug was found or fixed, but there is no lesson note. Save one mosan_note with kind \"lesson\" naming the fault and the fix.");
  }
  return warnings;
}

function pointerWarnings(slug) {
  const warnings = [];
  const reg = store.getProject(slug);
  const root = reg && reg.root ? path.resolve(reg.root) : process.cwd();
  const proposals = (store.listProposals(slug, { limit: 200 }).proposals || []).filter((p) => p.status === "applied");
  for (const p of proposals) {
    const candidates = [];
    for (const f of (Array.isArray(p.files) ? p.files : [])) {
      if (typeof f === "string" && f) candidates.push(f);
    }
    const target = String(p.target || "");
    if (/\bPLAN\.md\b/i.test(target)) candidates.push("PLAN.md");
    for (const m of target.match(/[A-Za-z0-9_./-]+\.(md|txt|rst|py|js|ts|json|yaml|yml)/g) || []) candidates.push(m);
    const seen = new Set();
    for (const raw of candidates) {
      let fp = String(raw);
      if (fp === "~") fp = os.homedir(); else if (fp.startsWith("~/")) fp = path.join(os.homedir(), fp.slice(2));
      fp = path.isAbsolute(fp) ? fp : path.join(root, fp);
      if (seen.has(fp)) continue; seen.add(fp);
      if (!fs.existsSync(fp)) continue;
      let text = ""; try { text = fs.readFileSync(fp, "utf8"); } catch { continue; }
      if (!text.includes("(mosan: " + p.id + ")")) {
        warnings.push("Applied proposal " + p.id + " has no pointer in " + raw + ". Add one short sentence with (mosan: " + p.id + ") to that file; keep full detail in the proposal.");
      }
    }
  }
  return warnings;
}

function deferredWarnings(slug) {
  const warnings = [];
  const open = (store.listProposals(slug, { limit: 200 }).proposals || []).filter((p) => p.status === "deferred");
  for (const p of open) {
    warnings.push("Deferred proposal " + p.id + " stays open" + (p.defer_reason ? ": " + p.defer_reason : " (no defer_reason set)") + (p.defer_until ? " Until: " + p.defer_until + "." : "") + " It does not block the final state. Set it applied or rejected when it is answered.");
  }
  return warnings;
}

function openDeferred(slug) {
  return (store.listProposals(slug, { limit: 200 }).proposals || []).filter((p) => p.status === "deferred");
}

function handleCloseout(args) {
  if (!args.project) return err("project is required");
  const text = args.text || args.summary;
  if (!text) return err("text is required");
  const guard = rootGuardError(args.project, args.confirm_root);
  if (guard) return err(guard);
  if (!store.getProject(args.project)) return err("Project not registered: " + args.project + ". Register it with mosan_project first.");
  const slug = store.slugOf(args.project);
  store.ensureProject(args.project);

  const last = store.readNotes(slug, { limit: 1 });
  const prev = (last.notes || [])[0];
  if (prev && prev.kind === "closeout" && String(prev.text || "") === String(text)) {
    const age = Date.now() - Date.parse(prev.ts || 0);
    if (age >= 0 && age <= 60000) {
      return textResult(withWarnings({ sentinel: SENTINEL, ok: true, action: "closeout", skipped: true, reason: "same closeout text within 60s", note: prev, state: store.getState(slug) }, reviewProposalWarnings(slug)));
    }
  }

  const patch = { last_result: args.last_result || text };
  for (const k of ["step", "next", "active_files", "open_questions", "invariants", "goal", "blocked", "plan", "playtest", "director"]) {
    if (Object.prototype.hasOwnProperty.call(args, k)) patch[k] = args[k];
  }
  if (Object.prototype.hasOwnProperty.call(args, "milestones")) {
    const nm = normalizeMilestones(args.milestones);
    if (nm.error) return err(nm.error);
    patch.milestones = nm.milestones;
  }
  const roleError = normalizeRolePatch(slug, patch);
  if (roleError) return err(roleError);
  const prevState = store.getState(slug) || {};
  const tb = parseToolBenefit(args, prevState.tool_benefit, "closeout", benefitContext(1));
  if (tb.error) return err(tb.error);
  if (tb.benefit) Object.assign(patch, toolBenefitStatePatch(prevState, tb.benefit));
  const state = store.patchState(slug, patch);
  sessionWrites++;
  const tags = Array.isArray(args.tags) ? [...new Set(["closeout", ...args.tags])] : ["closeout"];
  const closeoutMeta = args.meta && typeof args.meta === "object" ? { ...args.meta } : {};
  if (tb.benefit) closeoutMeta.tool_benefit = tb.benefit;
  const note = store.appendNote(slug, {
    kind: "closeout",
    text,
    files: args.files,
    data_ref: args.data_ref,
    tags,
    meta: Object.keys(closeoutMeta).length ? closeoutMeta : args.meta,
    model: args.model,
  });
  const hints = [];
  if (state.goal) {
    const recent = store.readNotes(slug, { limit: 50 }).notes || [];
    const hasDecision = recent.some((n) => n.kind === "decision" || n.kind === "lesson");
    if (!hasDecision) hints.push("Goal is set but no decision/lesson note was found. If you made a choice, add one mosan_note (kind decision or lesson).");
  }
  if (/\b(fault|bug|broke|broken)\b/i.test(text)) {
    const recentNotes = store.readNotes(slug, { limit: 50 }).notes || [];
    if (!recentNotes.some((n) => n.kind === "lesson")) hints.push("Your closeout names a fault or bug. Add a mosan_note with kind lesson naming the fault and the fix; closeout text alone is not searchable later.");
  }
  if (!state.next) hints.push("Test lead call: state.next is empty. Did this turn change code, a rule or balance? If yes, run the smallest re-test (command, check or seed) now and continue the loop until it passes; do not end the turn with it only in next. Set next to the next action, or to no re-test needed only when nothing changed or the re-test already passed this turn.");
  if ((state.goal || state.plan) && !(Array.isArray(state.milestones) && state.milestones.length)) hints.push("Plan mode: a goal or plan is set but state has no milestones. Write plan and milestones (id, title, done_when, status: open|active|done|dropped) in mosan_state before the next work step.");
  if (currentMilestone(state) && (!state.playtest || !state.director)) hints.push("Plan mode role calls: the final mosan_state must include playtest {goals, achieved, evidence} then director {decision: continue|blocked, reason} while a milestone is current.");
  return textResult(withWarnings({ sentinel: SENTINEL, ok: true, action: "closeout", state, note, hints }, [...pathWarnings(slug, args.files, args.data_ref), ...reviewProposalWarnings(slug), ...planEditWarnings(slug), ...lessonWarnings(slug), ...pointerWarnings(slug), ...deferredWarnings(slug)]));
}

// Helpfulness counts in mosan_review (useful_nodes, not_useful_nodes, node_writes): (mosan: p_mxvp1sxg_5f4592).
function helpfulnessCount(v) {
  if (v === undefined || v === null || v === "") return null;
  const x = Number(v);
  if (!Number.isFinite(x) || x < 0) return NaN;
  return Math.round(x);
}

function handleReview(args) {
  if (!args.project) return err("project is required");
  const guard = rootGuardError(args.project, args.confirm_root);
  if (guard) return err(guard);
  const helped = args.helped ? String(args.helped).trim() : "";
  const blocked = args.blocked ? String(args.blocked).trim() : "";
  const better = args.better ? String(args.better).trim() : "";
  const usefulNodes = helpfulnessCount(args.useful_nodes);
  const notUsefulNodes = helpfulnessCount(args.not_useful_nodes);
  const nodeWrites = helpfulnessCount(args.node_writes);
  if (Number.isNaN(usefulNodes) || Number.isNaN(notUsefulNodes) || Number.isNaN(nodeWrites)) return err("useful_nodes, not_useful_nodes and node_writes must be numbers >= 0");
  if (!args.text && !helped && !blocked && !better) return err("text or helped/blocked/better is required");
  const helpParts = [];
  if (usefulNodes !== null) helpParts.push("useful nodes=" + usefulNodes);
  if (notUsefulNodes !== null) helpParts.push("not useful nodes=" + notUsefulNodes);
  if (nodeWrites !== null) helpParts.push("node writes=" + nodeWrites);
  const helpLine = helpParts.length ? "Helpfulness: " + helpParts.join(", ") + "." : "";
  const parts = [];
  if (helped) parts.push("Helped: " + helped);
  if (blocked) parts.push("Blocked: " + blocked);
  if (better) parts.push("Better: " + better);
  if (helpLine) parts.push(helpLine);
  const text = args.text ? (helpLine ? String(args.text) + " | " + helpLine : String(args.text)) : parts.join(" | ");
  const tags = Array.isArray(args.tags) ? [...new Set(["review", ...args.tags.map((t) => (String(t) === "survey" ? "review" : t))])] : ["review"];
  const meta = { ...(args.meta && typeof args.meta === "object" ? args.meta : {}), helped, blocked, better, useful_nodes: usefulNodes, not_useful_nodes: notUsefulNodes, node_writes: nodeWrites };
  const prevState = store.getState(args.project) || {};
  const tb = parseToolBenefit(args, prevState.tool_benefit, "review", benefitContext(1));
  if (tb.error) return err(tb.error);
  const rec = store.appendNote(args.project, {
    kind: "review",
    text,
    files: args.files,
    data_ref: args.data_ref,
    tags,
    meta,
    model: args.model,
  });
  sessionWrites++;
  let toolBenefit = null;
  if (tb.benefit) toolBenefit = store.patchState(args.project, toolBenefitStatePatch(prevState, tb.benefit)).tool_benefit;
  const hints = [];
  if (isRealCauseText(blocked) || isRealCauseText(better)) hints.push("Next: do the notes sweep if needed, then the integrator pass: file one mosan_propose per cause named in blocked/better (checked for fit against the target and its past proposals, smallest safe change; applied = do now, deferred = queue, a rejected proposal with a reason is fine), then the test lead call: if this turn changed code, a rule or balance, run the smallest re-test (command, check or seed) now and continue the loop until it passes (do not end with it only in next), then a final mosan_state as the last call. Do not end the turn on this review.");
  const missingCounts = [];
  if (usefulNodes === null) missingCounts.push("useful_nodes");
  if (notUsefulNodes === null) missingCounts.push("not_useful_nodes");
  if (nodeWrites === null) missingCounts.push("node_writes");
  if (missingCounts.length) hints.push("Helpfulness review: pass " + missingCounts.join(", ") + " in the review call (useful nodes, not-useful nodes, node writes).");
  const warnings = [...pathWarnings(args.project, args.files, args.data_ref), ...reviewProposalWarnings(store.slugOf(args.project)), ...planEditWarnings(store.slugOf(args.project)), ...lessonWarnings(store.slugOf(args.project)), ...pointerWarnings(store.slugOf(args.project)), ...deferredWarnings(store.slugOf(args.project))];
  return textResult(withWarnings({ sentinel: SENTINEL, ok: true, review: rec, ...(toolBenefit ? { tool_benefit: toolBenefit } : {}), hints }, warnings));
}

function handlePropose(args) {
  if (!args.project) return err("project is required");
  const guard = rootGuardError(args.project, args.confirm_root);
  if (guard) return err(guard);
  const finalStatus = ["applied", "deferred", "rejected"];
  if (Object.prototype.hasOwnProperty.call(args, "integrator")) {
    const ni = normalizeIntegrator(args.integrator);
    if (ni.error) return err(ni.error);
    if (args.status && String(args.status) !== ni.status) return err("integrator decision '" + ni.integrator.decision + "' maps to status '" + ni.status + "' (got '" + args.status + "')");
    args.integrator = ni.integrator;
    args.status = ni.status;
  } else if (finalStatus.includes(String(args.status || ""))) {
    return err("Proposal final status needs integrator call: pass integrator {decision: 'take'|'queue'|'reject', reason}. take = applied (do now), queue = deferred (queue), reject = rejected (no).");
  }
  const rec = store.upsertProposal(args.project, args);
  sessionWrites++;
  const warnings = [];
  if (rec.status === "deferred" && !rec.defer_reason) warnings.push("Deferred proposal " + rec.id + " has no defer_reason. Set defer_reason to why it stays open, and defer_until to when or what closes it.");
  if (rec.status === "applied" && !rec.result && !rec.check) warnings.push("Applied proposal " + rec.id + " has no check/result. Record how it was checked.");
  const out = { sentinel: SENTINEL, ok: true, proposal: rec };
  if (rec.status === "proposed" || rec.status === "checked") out.hints = ["Integrator pass: proposal " + rec.id + " is still " + rec.status + ". Check it fits the target and its past proposals, pick the smallest safe change, then set integrator {decision: take|queue|reject, reason} (take = applied, queue = deferred, reject = rejected)."];
  return textResult(withWarnings(out, warnings));
}

// --- DarkDelve graph tool handlers -----------------------------------------
function darkdelveSlug() { return store.slugOf(DARKDELVE); }

function formatNodeBlocks(nodes) {
  return nodes.map((n) => {
    const head = "[" + n.id + " | " + n.kind + " | " + (n.title || "") + "]" +
      (n.tags && n.tags.length ? " tags=" + n.tags.join(",") : "");
    const out = ((n.links && n.links.out) || []).map((e) => e.rel + "\u2192" + e.dst);
    const inc = ((n.links && n.links.in) || []).map((e) => e.rel + "\u2190" + e.src);
    const links = out.concat(inc);
    return head + (links.length ? "\nlinks: " + links.join(", ") : "") + "\n" + n.text;
  });
}

function helpfulnessCount(v) {
  if (v === undefined || v === null || v === "") return null;
  const x = Number(v);
  if (!Number.isFinite(x) || x < 0) return NaN;
  return Math.round(x);
}

function parseToolBenefit(a, prev, source, ctx) {
  a = a || {};
  const meta = a.meta && typeof a.meta === "object" ? a.meta : {};
  const tb = a.tool_benefit && typeof a.tool_benefit === "object" && !Array.isArray(a.tool_benefit) ? a.tool_benefit : null;
  const fields = ["useful_nodes", "not_useful_nodes", "node_writes"];
  const read = (k) => {
    if (tb && Object.prototype.hasOwnProperty.call(tb, k)) return tb[k];
    if (Object.prototype.hasOwnProperty.call(a, k)) return a[k];
    if (Object.prototype.hasOwnProperty.call(meta, k)) return meta[k];
    return undefined;
  };
  const hasAny = !!tb || fields.some((k) => read(k) !== undefined) || read("configuration") !== undefined;
  if (!hasAny) return { benefit: null };
  const p = prev && typeof prev === "object" && !Array.isArray(prev) ? prev : {};
  const rawCfg = read("configuration");
  const cfg = rawCfg != null && String(rawCfg).trim() ? String(rawCfg).trim().slice(0, 120) : (p.configuration || "default");
  const c = ctx && typeof ctx === "object" ? ctx : {};
  const benefit = { session_id: c.session_id || null, configuration: cfg };
  for (const k of fields) {
    const raw = read(k);
    if (raw === undefined || raw === null || raw === "") {
      benefit[k] = null;
    } else {
      const n = helpfulnessCount(raw);
      if (n === null || Number.isNaN(n)) return { error: k + " must be a number >= 0" };
      benefit[k] = n;
    }
  }
  benefit.node_writes_actual = c.actual_writes == null ? null : helpfulnessCount(c.actual_writes);
  benefit.setup = c.setup || null;
  benefit.setup_version = c.setup_version || null;
  benefit.source = source;
  benefit.updated = new Date().toISOString();
  return { benefit };
}

function toolBenefitStatePatch(prevState, benefit) {
  const hist = Array.isArray(prevState && prevState.tool_benefit_history)
    ? prevState.tool_benefit_history.filter((r) => r && typeof r === "object" && !Array.isArray(r)).map((r) => ({ ...r }))
    : [];
  const key = benefit.session_id;
  const idx = key ? hist.findIndex((r) => r.session_id === key) : -1;
  if (idx >= 0) hist[idx] = benefit;
  else hist.push(benefit);
  while (hist.length > 100) hist.shift();
  return { tool_benefit: benefit, tool_benefit_history: hist };
}

function formatToolBenefit(tb) {
  if (!tb || typeof tb !== "object") return "none";
  const parts = [];
  if (tb.configuration) parts.push("configuration=" + tb.configuration);
  if (tb.setup) parts.push("setup=" + tb.setup);
  if (tb.useful_nodes != null) parts.push("useful=" + tb.useful_nodes);
  if (tb.not_useful_nodes != null) parts.push("not_useful=" + tb.not_useful_nodes);
  if (tb.node_writes != null) parts.push("writes=" + tb.node_writes);
  if (tb.node_writes_actual != null) parts.push("writes_actual=" + tb.node_writes_actual);
  if (tb.session_id) parts.push("session=" + tb.session_id);
  if (tb.source) parts.push("source=" + tb.source);
  if (tb.updated) parts.push("updated=" + tb.updated);
  return parts.length ? parts.join("; ") : "none";
}

function handleDarkdelveStatus() {
  const st = nodesDb.stats();
  const state = store.getState(DARKDELVE) || {};
  const recent = (store.readNotes(DARKDELVE, { limit: 5 }).notes || []);
  const slug = darkdelveSlug();
  const warnings = [...reviewProposalWarnings(slug), ...planEditWarnings(slug), ...lessonWarnings(slug), ...pointerWarnings(slug), ...deferredWarnings(slug)];
  const kindText = (st.kinds || []).map((k) => k.kind + "=" + k.c).join(", ");
  const notes = recent.length ? recent.map((n) => "[" + n.id + " | " + n.kind + "] " + String(n.text || "").replace(/\s+/g, " ").slice(0, 100)).join("; ") : "none";
  const lines = [
    SENTINEL + " next: call darkdelve_query or darkdelve_topic before reading docs.",
    "status: darkdelve MCP (Mosan 0.25.0 store + DarkDelve graph tools)",
    "mosan_db=" + st.db + " nodes=" + st.nodes + " edges=" + st.edges + " tags=" + st.tags,
    "kinds: " + (kindText || "(none)"),
    "state: step=" + (state.step || "none") + "; next=" + (state.next || "none") + "; last_result=" + (state.last_result || "none"),
    ...(state.plan ? ["plan: " + state.plan] : []),
    ...(currentMilestone(state) ? ["current milestone: " + currentMilestone(state).id + " — " + currentMilestone(state).title + " (done_when: " + currentMilestone(state).done_when + ")"] : []),
    ...(state.playtest ? ["playtest: achieved=" + state.playtest.achieved + "; goals=" + (Array.isArray(state.playtest.goals) ? state.playtest.goals.join("; ") : state.playtest.goals) + (state.playtest.evidence ? "; evidence=" + state.playtest.evidence : "")] : []),
    ...(state.director ? ["director: " + state.director.decision + " — " + state.director.reason] : []),
    "tool benefit: " + formatToolBenefit(state.tool_benefit),
    "recent notes: " + notes,
    "open warnings: " + (warnings.length ? warnings.join("; ") : "none"),
    "route: " + ROUTE,
    nodesDb.schemaText(),
  ];
  return textResult(lines.join("\n"));
}

function relatedBlock(exp, toolName) {
  let extra = "";
  if (exp && exp.nodes && exp.nodes.length) {
    const lines = exp.nodes.map((n) => {
      const head = `[${n.id} | ${n.kind} | rel=${n.rel}${n.dir === "in" ? " (in)" : ""} | hop=${n.hop} | via=${n.via}${n.through ? " through " + n.through : ""}]` + (n.title ? " " + n.title : "");
      return head + "\n" + n.text;
    });
    extra += `\n\nRELATED (graph expansion, ${exp.nodes.length} new node(s)):\n` + lines.join("\n");
  }
  if (exp && exp.next_searches && exp.next_searches.length) {
    extra += "\nnext_searches: " + exp.next_searches.map((s) => toolName + " " + s).join("; ");
  }
  return extra;
}

function expandOnFor(a) {
  const expandArg = a.expand;
  return !(expandArg === false || expandArg === "false" || expandArg === 0 || expandArg === "0" || a.id);
}

function handleDarkdelveQuery(args) {
  const a = args || {};
  const hasFilter = ["id", "kind", "tag", "concept", "contains", "file", "related_to"].some((k) => a[k] !== undefined && a[k] !== null && String(a[k]).trim() !== "");
  if (!hasFilter) {
    return textResult("no filter given. Use kind, tag, concept, contains, file, id, or related_to.\n" + nodesDb.schemaText());
  }
  const res = nodesDb.queryNodes(a);
  if (res.ambiguous_concepts && res.ambiguous_concepts.length) {
    return textResult("ambiguous concept '" + a.concept + "'. Candidates:\n" + res.ambiguous_concepts.map((c) => "  " + c).join("\n"));
  }
  if (!res.nodes.length) {
    const miss = nodesDb.missingFilters(a);
    const missLine = miss.length ? "\nUnknown filter value(s): " + miss.join(", ") : "";
    return textResult("no matching nodes (db=" + res.db + ")" + missLine + "\n" + nodesDb.schemaText());
  }
  const blocks = formatNodeBlocks(res.nodes);
  let extra = "";
  if (expandOnFor(a)) {
    const exp = nodesDb.expandRelated({ seeds: res.nodes.slice(0, 3).map((n) => n.id), exclude: res.nodes.map((n) => n.id), limit: 8 });
    extra = relatedBlock(exp, "darkdelve_query");
  }
  return textResult(blocks.join("\n\n") + extra + "\n[" + SENTINEL + " " + res.nodes.length + " node(s); db=" + res.db + "]");
}

function handleDarkdelveTopic(args) {
  const a = args || {};
  const topic = String(a.topic || "").trim();
  if (!topic) {
    return textResult("topic check: (no topic given)\nKnown systems: " + nodesDb.schema().systems.join(", ") + "\n");
  }
  const res = nodesDb.topicNodes(a);
  if (!res.matched.length) {
    return textResult("no matching system for topic '" + topic + "'.\nKnown systems: " + res.known.join(", ") + "\n" + nodesDb.schemaText());
  }
  if (!res.nodes.length) {
    return textResult("matched system(s): " + res.matched.map((m) => "concept:system:" + m).join(", ") + "\nno nodes linked or tagged yet.\n" + nodesDb.schemaText());
  }
  const blocks = formatNodeBlocks(res.nodes);
  let extra = "";
  if (expandOnFor(a)) {
    const exp = nodesDb.expandRelated({ seeds: res.nodes.slice(0, 3).map((n) => n.id), exclude: res.nodes.map((n) => n.id), limit: 8 });
    extra = relatedBlock(exp, "darkdelve_topic");
  }
  return textResult("topic: " + topic + " -> " + res.matched.map((m) => "concept:system:" + m).join(", ") +
    " (" + res.total + " node(s), showing " + res.nodes.length + ")\n\n" + blocks.join("\n\n") + extra +
    "\n[" + SENTINEL + " " + res.nodes.length + " of " + res.total + " node(s); db=" + res.db + "]");
}

function handleDarkdelveStepCheck(args) {
  const a = args || {};
  const step = String(a.step || "").trim();
  const lim = Math.min(Math.max(parseInt(a.limit || 20, 10) || 20, 1), 50);
  if (!step) return textResult("step check: (no step given)\n\nMISSING: pass a step slug or name, e.g. step='intake'.");
  const stepNode = nodesDb.findStepNode(step);
  if (!stepNode) {
    const slug = nodesDb.stepSlug(step);
    return textResult("step check: " + step + "\n\nMISSING: no step node tagged step:" + slug + ".\n" +
      "Hub: darkdelve_query tag=darkdelve-process.\n" +
      "See the steps in that hub; read the schema with darkdelve_status.");
  }
  const rel = nodesDb.relatedNodes({ to: stepNode.id, depth: 1, limit: 50 });
  const linked = rel.nodes.filter((n) => n.id !== stepNode.id);
  const order = ["procedure", "mode-rule", "roo-mode", "architecture", "gotcha", "plan", "plan-section", "doc", "doc-section", "rule", "lesson", "decision", "note"];
  const groups = new Map();
  for (const n of linked) {
    const key = order.includes(n.kind) ? n.kind : "other";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(n);
  }
  const sections = [];
  sections.push("step [" + stepNode.id + " | " + stepNode.kind + "]" + (stepNode.title ? " " + stepNode.title : ""));
  sections.push(stepNode.text);
  sections.push("");
  for (const k of [...order, "other"]) {
    const arr = groups.get(k);
    if (!arr || !arr.length) continue;
    sections.push(k.toUpperCase() + " (" + arr.length + "):");
    for (const n of arr.slice(0, lim)) sections.push("  [" + n.id + "] " + nodesDb.compact(n));
  }
  sections.push("");
  sections.push("FOUND: step node " + stepNode.id + " with " + linked.length + " linked node(s).");
  return textResult("step check: " + step + "\n\n" + sections.join("\n"));
}

// --- DarkDelve content and playtest front ends -----------------------------
function contentGuard(args) {
  return rootGuardError(DARKDELVE, args && args.confirm_root);
}

function handleDarkdelveItem(args) {
  const a = args || {};
  const guard = contentGuard(a); if (guard) return err(guard);
  try {
    const spec = contentNodes.itemSpec(a);
    const res = contentNodes.upsertContent(spec);
    sessionWrites++;
    return textResult(withWarnings({ sentinel: SENTINEL, ok: true, action: res.created ? "created" : "updated", key: spec.key, item: res.rec }, res.warnings));
  } catch (e) { return err(String(e && e.message || e)); }
}

function handleDarkdelveMonster(args) {
  const a = args || {};
  const guard = contentGuard(a); if (guard) return err(guard);
  try {
    const spec = contentNodes.monsterSpec(a);
    const res = contentNodes.upsertContent(spec);
    sessionWrites++;
    return textResult(withWarnings({ sentinel: SENTINEL, ok: true, action: res.created ? "created" : "updated", key: spec.key, monster: res.rec }, res.warnings));
  } catch (e) { return err(String(e && e.message || e)); }
}

function handleDarkdelveLevel(args) {
  const a = args || {};
  const guard = contentGuard(a); if (guard) return err(guard);
  try {
    const spec = contentNodes.levelSpec(a);
    const res = contentNodes.upsertContent(spec);
    sessionWrites++;
    return textResult(withWarnings({ sentinel: SENTINEL, ok: true, action: res.created ? "created" : "updated", key: spec.key, level: res.rec }, res.warnings));
  } catch (e) { return err(String(e && e.message || e)); }
}

function handleDarkdelveArea(args) {
  const a = args || {};
  const guard = contentGuard(a); if (guard) return err(guard);
  try {
    const spec = contentNodes.areaSpec(a);
    const res = contentNodes.upsertContent(spec);
    sessionWrites++;
    return textResult(withWarnings({ sentinel: SENTINEL, ok: true, action: res.created ? "created" : "updated", key: spec.key, area: res.rec }, res.warnings));
  } catch (e) { return err(String(e && e.message || e)); }
}

function handleDarkdelvePlaytest(args) {
  const a = args || {};
  const guard = contentGuard(a); if (guard) return err(guard);
  try {
    const res = contentNodes.recordPlaytest(a);
    sessionWrites++;
    const warnings = [...pathWarnings(DARKDELVE, a.files, a.data_ref), ...(res.warnings || [])];
    return textResult(withWarnings({ sentinel: SENTINEL, ok: true, action: res.created ? "created" : "updated", key: res.rec.meta ? res.rec.meta.key : undefined, run: res.rec }, warnings));
  } catch (e) { return err(String(e && e.message || e)); }
}

function handleDarkdelveObserve(args) {
  const a = args || {};
  const guard = contentGuard(a); if (guard) return err(guard);
  try {
    const res = contentNodes.recordObservation(a);
    sessionWrites++;
    const warnings = [...pathWarnings(DARKDELVE, a.files, a.data_ref)];
    if (res.unresolved && res.unresolved.length) warnings.push("unresolved about refs: " + res.unresolved.join(", "));
    return textResult(withWarnings({ sentinel: SENTINEL, ok: true, note: res.rec, unresolved: res.unresolved || [] }, warnings));
  } catch (e) { return err(String(e && e.message || e)); }
}

function handle(msg) {
  const { id, method, params } = msg;
  const hasId = id !== undefined && id !== null;

  if (method === "initialize") {
    const ci = params && params.clientInfo;
    const im = modelFromValue(ci && ci.model) || modelFromValue(params && params._meta && params._meta.model);
    if (im) sessionModel = im;
    return hasId ? reply(id, {
      protocolVersion: PROTOCOL_VERSION,
      capabilities: { tools: {} },
      serverInfo: SERVER_INFO,
      instructions:
        `${SENTINEL} DarkDelve Mosan MCP (project darkdelve). ${CONTRACT} ${ROUTE} ` +
        `If you no longer see ${SENTINEL} in context, you were compacted — reload DarkDelve rules and call darkdelve_status.`,
    }) : undefined;
  }
  if (method === "notifications/initialized") return undefined;
  if (method === "notifications/cancelled") return undefined;
  if (method === "ping") return hasId ? reply(id, {}) : undefined;
  if (method === "tools/list") return hasId ? reply(id, { tools: TOOLS }) : undefined;

  if (method === "tools/call") {
    const name = params && params.name;
    const args = (params && params.arguments) || {};
    try {
      stampModel(args, params && params._meta);
      if (name === "mosan_status") return hasId ? reply(id, handleStatus(args)) : undefined;
      if (name === "mosan_project") return hasId ? reply(id, handleProject(args)) : undefined;
      if (name === "mosan_state") return hasId ? reply(id, handleState(args)) : undefined;
      if (name === "mosan_note") return hasId ? reply(id, handleNote(args)) : undefined;
      if (name === "mosan_log") return hasId ? reply(id, handleLog(args)) : undefined;
      if (name === "mosan_read") return hasId ? reply(id, handleRead(args)) : undefined;
      if (name === "mosan_closeout") return hasId ? reply(id, handleCloseout(args)) : undefined;
      if (name === "mosan_review" || name === "mosan_survey") return hasId ? reply(id, handleReview(args)) : undefined; // mosan_survey kept as old alias
      if (name === "mosan_propose") return hasId ? reply(id, handlePropose(args)) : undefined;
      if (name === "mosan_links") return hasId ? reply(id, handleLinks(args)) : undefined;
      if (name === "mosan_node") return hasId ? reply(id, handleNode(args)) : undefined;
      if (name === "mosan_link") return hasId ? reply(id, handleLink(args)) : undefined;
      if (name === "darkdelve_status") return hasId ? reply(id, handleDarkdelveStatus()) : undefined;
      if (name === "darkdelve_query") return hasId ? reply(id, handleDarkdelveQuery(args)) : undefined;
      if (name === "darkdelve_topic") return hasId ? reply(id, handleDarkdelveTopic(args)) : undefined;
      if (name === "darkdelve_step_check") return hasId ? reply(id, handleDarkdelveStepCheck(args)) : undefined;
      if (name === "darkdelve_item") return hasId ? reply(id, handleDarkdelveItem(args)) : undefined;
      if (name === "darkdelve_monster") return hasId ? reply(id, handleDarkdelveMonster(args)) : undefined;
      if (name === "darkdelve_level") return hasId ? reply(id, handleDarkdelveLevel(args)) : undefined;
      if (name === "darkdelve_area") return hasId ? reply(id, handleDarkdelveArea(args)) : undefined;
      if (name === "darkdelve_playtest") return hasId ? reply(id, handleDarkdelvePlaytest(args)) : undefined;
      if (name === "darkdelve_observe") return hasId ? reply(id, handleDarkdelveObserve(args)) : undefined;
      return hasId ? replyError(id, -32602, `unknown tool: ${name}`) : undefined;
    } catch (e) {
      log("tool error", name, e && e.message);
      return hasId ? replyError(id, -32603, String(e && e.message || e)) : undefined;
    }
  }

  if (method === "resources/list") return hasId ? reply(id, { resources: [] }) : undefined;
  if (method === "prompts/list") return hasId ? reply(id, { prompts: [] }) : undefined;
  if (hasId) replyError(id, -32601, `method not found: ${method}`);
}

function main() {
  log(`starting; sentinel=${SENTINEL} data_root=${store.dataRoot()}`);
  const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
  rl.on("line", (line) => {
    const t = line.trim();
    if (!t) return;
    let msg;
    try { msg = JSON.parse(t); } catch (e) { log("bad json:", e.message); return; }
    try { handle(msg); } catch (e) { log("handler error:", e.stack || e.message); }
  });
  rl.on("close", () => process.exit(0));
}

if (require.main === module) main();
module.exports = { handle, TOOLS, SENTINEL, CONTRACT };
