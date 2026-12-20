#!/usr/bin/env node
// taxonomy.js — DarkDelve vocabulary for the sub-Mosan graph.
// DarkDelve-specific code (not part of the copied Mosan store).
// Systems are concepts (concept:system:<slug>) inferred from text.
"use strict";

const path = require("path");

const SYSTEMS = [
  { slug: "combat", label: "Combat", re: /(?:\bcombat\b|CombatResolver|FuzionDamage|attack roll|attack bonus|damage (?:calc|calculation|roll|bonus|cap|dice)|to-hit|hit result|armor (?:value|class)|critical (?:hit|fail)|CombatEvent|CombatLog|\bDV\b|\bAV\b)/i },
  { slug: "energy-turn", label: "Energy and turn order", re: /(?:\benergy\b|EnergySystem|tick_energy|next_actor|turn order|turn processing|speed scaling|game loop|main_loop)/i },
  { slug: "entity-components", label: "Entities and components", re: /(?:\bEntity\b|MobTemplate|entity (?:system|type|factory)|component system|\bcomponents?\b)/i },
  { slug: "map-dungeon", label: "Map and dungeon", re: /(?:\bdungeon\b|dungeon_map|map generation|map system|\btiles?\b|\brooms?\b|\bcorridors?\b|DungeonGenerator|level (?:generation|design|layout)|floor1_(?:generator|spawner)|level_layout_planner|procedural generation)/i },
  { slug: "fov-perception", label: "FOV and perception", re: /(?:\bFOV\b|field of view|visibility|PerceptionService|PerceptionStatus|PerceptionModifiers|PerceptionComponent|\bperception\b|\bsight\b|\bhearing\b|echolocation)/i },
  { slug: "ai-agents", label: "Agents and AI", re: /(?:\bagents?\b|RandomAgent|LLMAgent|CommanderAgent|AgentManager|AgentTurnProcessor|behavior (?:tree|script|engine|library)|BehaviorScript|action dispatcher|ActionType|\bswarm\b|pathfind|navigation)/i },
  { slug: "movement", label: "Movement and collision", re: /(?:\bmovement\b|move_to|move_towards|collision|find_path|tunnel_between|Chebyshev|Manhattan|position immutability)/i },
  { slug: "inventory-items", label: "Inventory and items", re: /(?:\binventory\b|\bequipment\b|pickup|ItemStats|ItemType|\bconsumables?\b|\bpotion|\bscroll|identified|identification|procedural[ _]item|loot|\bweapons?\b|\barmou?r\b)/i },
  { slug: "content-generation", label: "LLM content generation", re: /(?:content generation|ContentGenerator|ContentCache|content\.db|ContentSeeder|ContentRepository|ContentGenerationService|LLM cache|cached (?:LLM|content)|generated (?:item|content|monster|roster)|floor1 description)/i },
  { slug: "dm", label: "Dungeon Master", re: /(?:DungeonMasterAgent|dungeon master|\bDM\b|FloorPlanDirector|floor plan|GuardianLedger|guardian ledger|\bpressure\b|_place_clue_directives|\bclues?\b|stones_taken|siphon|FloorRecord|difficulty feedback)/i },
  { slug: "story-endgame", label: "Story and endgame", re: /(?:StoryModule|story module|\bGuardian\b|\bPrisoner\b|\bWarden\b|\bendgame\b|EndgameService|EntityMemory|entity memory|story bank|\bbarks?\b|\bcodex\b|dungeon theme|\bmood\b)/i },
  { slug: "fuzion-stats", label: "Fuzion stats and skills", re: /(?:Fuzion|PrimaryCharacteristics|DerivedCharacteristics|SkillSet|Rule-of-X|StatContainer|BaseStats|DerivedStats|PowerLevels|stat system|power level|characteristics)/i },
  { slug: "playtest", label: "Playtest harness", re: /(?:playtest|play test|ollama_playtester|PlayerAgent|player_agent|telemetry|instruction bus|ConsoleFrameParser|PlaytestAnalyzer|playtest_config)/i },
  { slug: "rendering-ui", label: "Rendering and UI", re: /(?:\bUI\b|renderer|rendering|viewport|camera|\bconsole\b|\btileset\b|input handler|\bHUD\b|\bemoji\b|show_inventory|text rendering)/i },
  { slug: "persistence-save", label: "Persistence and save", re: /(?:save system|save\/load|save file|SaveSystem|\bpersistence\b|high ?scores?|highscores|serialization|permadeath)/i },
  { slug: "workflow-modes", label: "Workflow and Roo modes", re: /(?:workflow|WorkflowController|orchestrator|architect|\bcoder\b|debugger|play-testor|mode-writer|\bRoo\b|\.roomodes|pipeline engine|task classification|handoff|sign-off)/i },
  { slug: "events", label: "Event system", re: /(?:EventBus|event bus|event system|event routing|event handler|GameEvent)/i },
  { slug: "game-session", label: "Game session and state", re: /(?:GameSession|game session|GameState|game state|game loop|main_loop|run seed|death cause|turn processing)/i },
  { slug: "difficulty-balance", label: "Difficulty and balance", re: /(?:difficulty|dynamic difficulty|\bDDA\b|rebalance|DepthScaling|depth scaling|tier mix|monster band)/i },
  { slug: "testing-quality", label: "Tests and quality", re: /(?:pytest|test suite|regression test|unit test|test file|tests\/|characterization)/i },
];

function inferSystems(text) {
  const hay = String(text || "");
  if (!hay.trim()) return [];
  const out = [];
  for (const s of SYSTEMS) if (s.re.test(hay)) out.push(s.slug);
  return out;
}

function systemSlugs() { return SYSTEMS.map((s) => s.slug); }
function systemBySlug(slug) { return SYSTEMS.find((s) => s.slug === slug) || null; }

// Plan cluster id from a plans/ path. Known ids (FZ-001, T-2026-06-26-001,
// FUZION-AC-001, ...) stay exact; other names lose the _design/_plan suffix.
function planIdOf(rel) {
  const base = path.posix.basename(String(rel || "")).replace(/\.md$/i, "");
  let m = /^((?:FUZION-[A-Z]+-\d+|INV-U-KEY-\d+|T-\d{4}(?:-\d+){2,3}|FZ-\d+|CB-\d+|BF-\d+))(?:_|$)/.exec(base);
  if (m) return m[1];
  const stripped = base.replace(/_(design|plan|task_description|task|todo)$/i, "");
  return stripped || base;
}

// Mode name from a Roo rule path: .roo/rules-architect/1_workflow.xml -> architect;
// .roo/rules/mosan.md -> mosan; .roo/rules/rules.md -> rules.
function modeOfRooPath(rel) {
  let m = /^\.roo\/rules-([^/]+)\//.exec(rel);
  if (m) return m[1];
  m = /^\.roo\/rules\/(.+)$/.exec(rel);
  if (m) return m[1].replace(/\.(md|xml)$/i, "");
  return null;
}

const MODE_STEPS = {
  orchestrator: ["intake", "record"],
  architect: ["design", "sign-off"],
  "dark-coder": ["implement"],
  "dark-debug": ["tests"],
  "play-testor": ["playtest"],
  "mode-writer": ["record"],
  rules: ["tests", "record"],
  mosan: ["record"],
};

function stepsForMode(mode) {
  return MODE_STEPS[String(mode || "")] || [];
}

module.exports = {
  SYSTEMS,
  inferSystems,
  systemSlugs,
  systemBySlug,
  planIdOf,
  modeOfRooPath,
  stepsForMode,
  MODE_STEPS,
};
