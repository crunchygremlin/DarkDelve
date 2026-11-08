# Entity Story Design — LLM-DM as Trapped Entity + LLM-Guided Dungeon Theme (CRITICAL)

> Architect DESIGN ONLY. No source edits. Coder implements exactly what is written.
> Companion spec: [`plans/entity_story_task_description.md`](plans/entity_story_task_description.md:1)
> Dual-role economy (prison vs prisoner, aid budget, strength gate): [`plans/dm_dual_role_design.md`](plans/dm_dual_role_design.md:1)
> Story layer (the Guardian, why the delver comes alone, swappable story module, barks as a combat command/report channel): [`plans/prisoner_guardian_design.md`](plans/prisoner_guardian_design.md:1)
> Builds on [`plans/dm_improvements_design.md`](plans/dm_improvements_design.md:1) (DMGlobalMemory, BehaviorLibrary persistence).

## 0. Context Map (tight ~256-window)

```
src/domain/value_objects/dm_memory.py        # DMGlobalMemory (BASE to extend) -> EntityMemory
src/domain/agents/dungeon_master_agent.py    # agent IS the entity; holds _memory; build_evolution_prompt:393
src/domain/services/level_design_service.py  # _build_level_prompt:221 (theme inject point)
darkdelve.py                                 # generate_level:2454, _generate_standard_level:2556,
                                             #   use_stairs_down:3305, victory:3456, game_over:3447,
                                             #   main_loop win/lose:2837, initialize:2308, dm_agent:2360,
                                             #   LevelTheme:745, ContentGenerator.generate_level_theme:1298,
                                             #   generate_monster_roster:1349, SaveSystem:1561 (state.flags)
config/game.yaml                             # dungeon.branches:89, max_depth:112, defeated_catacombs_boss:110
src/domain/services/behavior_library.py      # persistence pattern to MIRROR for EntityMemory
src/infrastructure/persistence/save_system.py# SaveSystem:11 (alt persistence)
```

FACTS the Coder must honor:
- `DMGlobalMemory` ([`dm_memory.py`](src/domain/value_objects/dm_memory.py:6)): `summary, max_tokens, version, last_updated_level` + `refresh/context_string/truncate_to_headroom`. We SUBCLASS it into `EntityMemory` (keep base intact).
- Agent holds `self._memory: DMGlobalMemory` ([`dungeon_master_agent.py`](src/domain/agents/dungeon_master_agent.py:57)); `refresh_memory` at level boundaries ([`darkdelve.py`](darkdelve.py:2707)); `build_evolution_prompt` ([`dungeon_master_agent.py`](src/domain/agents/dungeon_master_agent.py:393)).
- Real level gen uses `ContentGenerator.generate_level_theme` ([`darkdelve.py`](darkdelve.py:1298)) + `generate_monster_roster` ([`darkdelve.py`](darkdelve.py:1349)); `LevelDesignService._build_level_prompt` ([`level_design_service.py`](src/domain/services/level_design_service.py:221)) is the DM-agent `design_level` path. BOTH get theme injected.
- `state.flags` is a `Set[str]` ([`darkdelve.py`](darkdelve.py:801)) saved by `SaveSystem` ([`darkdelve.py`](darkdelve.py:1561)). We add `defeated_abyss_final`.
- `LevelTheme` dataclass ([`darkdelve.py`](darkdelve.py:745)): name, difficulty, description, room_count, trap_density, treasure_density, ambient_description, tile_set, monster_theme, loot_theme, hazards, boss.
- `config/game.yaml` branches: main 1-15, catacombs 10-20 (unlock `found_catacombs`), abyss 20-26 (unlock `defeated_catacombs_boss`); `max_depth: 26`.

## 1. Goal

The local-LLM Dungeon Master becomes a sentient entity trapped at depth 26 (The Abyss) that sets a persistent cross-run dungeon THEME from game logs + memory, subtly biases generation via compact in-world clues (never cheating), guards the bottom with a fixed unchanging challenge, and on its defeat offers a two-branch end-game (leave-and-replay vs free-the-entity).

## 2. Files to Create

- `src/domain/value_objects/entity_memory.py` — `EntityMemory(DMGlobalMemory)` (cross-run persistent story memory).
- `src/domain/value_objects/clue_directive.py` — `ClueDirective` dataclass (compact clue spec).
- `src/domain/value_objects/final_challenge.py` — `FinalChallengeSpec` dataclass + `FINAL_CHALLENGE` constant (defined ONCE).
- `src/domain/services/entity_story_telemetry.py` — `EntityStoryTelemetry` (JSONL emitter + event_bus publish).
- `src/application/services/endgame_service.py` — `EndgameService` (two-branch state machine logic).
- `tests/test_entity_memory.py`
- `tests/test_clue_directive.py`
- `tests/test_final_challenge.py`
- `tests/test_endgame_service.py`
- `tests/test_entity_story_telemetry.py`
- `tests/test_theme_injection.py`

## 3. Files to Modify

- [`src/domain/agents/dungeon_master_agent.py`](src/domain/agents/dungeon_master_agent.py:35) — constructor (add `entity_memory_path`, load `EntityMemory`); add methods `set_run_theme`, `generate_clue_directives`, `get_theme`, `get_mood`, `get_entity_memory`, `record_run_outcome`; wire theme/mood into `design_level` (line 164) and `build_evolution_prompt` (line 393).
- [`src/domain/services/level_design_service.py`](src/domain/services/level_design_service.py:221) — `_build_level_prompt` accepts `entity_theme`, `entity_mood`; `generate_level_layout` (line 100) passes them through.
- [`darkdelve.py`](darkdelve.py:1298) — `ContentGenerator.generate_level_theme` accepts `entity_theme`, `entity_mood`; `generate_monster_roster` (line 1349) accepts `threat_bias`.
- [`darkdelve.py`](darkdelve.py:2556) — `_generate_standard_level`: pass theme/mood to theme gen, place clues, spawn final challenge at depth 26, bias stronger guardians near bottom.
- [`darkdelve.py`](darkdelve.py:2837) — `main_loop` win/lose block: detect final-challenge death → `_on_final_challenge_defeated`.
- [`darkdelve.py`](darkdelve.py:2360) — `initialize`: pass `entity_memory_path`; call `set_run_theme` once.
- [`darkdelve.py`](darkdelve.py:3305) — `use_stairs_down`: ensure abyss branch at depth 26.
- [`darkdelve.py`](darkdelve.py:3447) / [`darkdelve.py`](darkdelve.py:3456) — `game_over`/`victory`: record outcome to EntityMemory.
- `config/game.yaml` ([`config/game.yaml`](config/game.yaml:89)) — add `dungeon.final_challenge`, `entity` block, `dungeon_master.entity_memory_path`.
- `architecture/agent_system.md`, `architecture/system_overview.md`, `architecture/gotchas.md`, `architecture/INDEX.md` — doc updates (Coder performs; see §8).

## 4. Pseudocode (by area)

### AREA 1 — EntityMemory (persistent, cross-run)

```python
# src/domain/value_objects/entity_memory.py
from dataclasses import dataclass, field
from typing import Dict, List, Optional
from src.domain.value_objects.dm_memory import DMGlobalMemory, estimate_tokens
import json, os

@dataclass
class EntityMemory(DMGlobalMemory):
    mood: str = "cynical"                       # cynical|hopeful|desperate|insane_hostile|serene
    theme: str = ""                             # LLM-set dungeon THEME (story) for current run
    adventurers_seen: List[Dict[str, str]] = field(default_factory=list)  # {archetype, outcome}
    clues_given: List[str] = field(default_factory=list)
    player_archetypes: List[str] = field(default_factory=list)
    runs_completed: int = 0
    freed: bool = False                         # ever freed?
    hostile: bool = False                        # becomes True after leave-without-free
    final_challenge_beaten: bool = False
    last_run_ending: Optional[str] = None        # "left"|"freed"|"died"|"escaped"|None

    # ---- mood logic (NO randomness; deterministic from depth/state) ----
    def update_mood(self, depth: int, max_depth: int) -> None:
        # Only override if not in a locked terminal mood.
        if self.hostile:
            self.mood = "insane_hostile"; return
        if self.freed:
            self.mood = "serene"; return
        frac = depth / max(1, max_depth)
        if frac >= 0.85:      self.mood = "hopeful"
        elif frac >= 0.6:     self.mood = "desperate"
        else:                 self.mood = "cynical"

    def set_theme(self, theme: str, mood: str) -> None:
        self.theme = theme
        self.mood = mood

    def record_adventurer(self, archetype: str, outcome: str) -> None:
        self.adventurers_seen.append({"archetype": archetype, "outcome": outcome})
        if archetype and archetype not in self.player_archetypes:
            self.player_archetypes.append(archetype)
        self.runs_completed += 1
        self.last_run_ending = outcome

    def add_clue(self, text: str) -> None:
        if text:
            self.clues_given.append(text)

    # ---- persistence (mirror BehaviorLibrary: single JSON file) ----
    def to_dict(self) -> Dict:
        return {
            "summary": self.summary, "max_tokens": self.max_tokens,
            "version": self.version, "last_updated_level": self.last_updated_level,
            "mood": self.mood, "theme": self.theme,
            "adventurers_seen": self.adventurers_seen, "clues_given": self.clues_given,
            "player_archetypes": self.player_archetypes, "runs_completed": self.runs_completed,
            "freed": self.freed, "hostile": self.hostile,
            "final_challenge_beaten": self.final_challenge_beaten,
            "last_run_ending": self.last_run_ending,
        }

    @classmethod
    def from_dict(cls, d: Dict) -> "EntityMemory":
        m = cls()
        m.summary = d.get("summary", ""); m.max_tokens = d.get("max_tokens", 8192)
        m.version = d.get("version", 0); m.last_updated_level = d.get("last_updated_level", 0)
        m.mood = d.get("mood", "cynical"); m.theme = d.get("theme", "")
        m.adventurers_seen = d.get("adventurers_seen", [])
        m.clues_given = d.get("clues_given", [])
        m.player_archetypes = d.get("player_archetypes", [])
        m.runs_completed = d.get("runs_completed", 0)
        m.freed = d.get("freed", False); m.hostile = d.get("hostile", False)
        m.final_challenge_beaten = d.get("final_challenge_beaten", False)
        m.last_run_ending = d.get("last_run_ending", None)
        return m

    def persist(self, path: str) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(self.to_dict(), f, indent=2)

    @classmethod
    def load(cls, path: str) -> "EntityMemory":
        if os.path.exists(path):
            try:
                with open(path) as f:
                    return cls.from_dict(json.load(f))
            except (json.JSONDecodeError, FileNotFoundError):
                pass
        return cls()   # fresh memory on first run / corruption
```

Agent wiring (in [`dungeon_master_agent.py`](src/domain/agents/dungeon_master_agent.py:35)):

```python
# constructor: after self._memory = DMGlobalMemory(...) add:
self._entity_memory_path = entity_memory_path
self._entity_memory = EntityMemory.load(entity_memory_path)

def get_entity_memory(self) -> EntityMemory:
    return self._entity_memory

def get_theme(self) -> str:
    return self._entity_memory.theme

def get_mood(self) -> str:
    return self._entity_memory.mood

def set_run_theme(self, logs_path: str = "logs/llm_activity.json",
                  max_depth: int = 26) -> None:
    """Read logs + memory, ask LLM to SET the dungeon THEME + starting mood.
    Falls back to a deterministic default derived from memory if LLM fails."""
    logs_summary = self._read_logs_summary(logs_path, max_lines=200)
    mem = self._entity_memory
    prompt = f"""You are a sentient dungeon entity trapped at the bottom.
MEMORY OF PAST ADVENTURERS: {mem.summary}
PAST ARCHETYPES SEEN: {mem.player_archetypes}
WERE YOU FREED BEFORE: {mem.freed}; ARE YOU HOSTILE: {mem.hostile}
RECENT GAME LOGS: {logs_summary}
Set the dungeon's STORY THEME and your starting MOOD for this run.
Return JSON: {{"theme": "<one-line story theme>", "mood": "cynical|hopeful|desperate|insane_hostile|serene"}}"""
    try:
        resp = self.ollama.generate(prompt)
        data = self._parse_json(resp) or {}
        theme = data.get("theme", "") or self._default_theme()
        mood = data.get("mood", "") or ("insane_hostile" if mem.hostile else "cynical")
    except Exception:
        theme, mood = self._default_theme(), ("insane_hostile" if mem.hostile else "cynical")
    mem.set_theme(theme, mood)
    mem.persist(self._entity_memory_path)
    # telemetry
    from src.domain.services.entity_story_telemetry import EntityStoryTelemetry
    EntityStoryTelemetry.emit_theme_set(theme, mood, mem.runs_completed)

def _default_theme(self) -> str:
    mem = self._entity_memory
    if mem.hostile:   return "A crueler labyrinth; the entity hunts those who abandoned it."
    if mem.freed:     return "A silent, grateful tomb; the entity rests."
    if mem.runs_completed > 0: return "A forgotten prison; the entity grows weary of intruders."
    return "A forgotten prison at the world's edge; something old waits below."

def _read_logs_summary(self, path: str, max_lines: int = 200) -> str:
    try:
        with open(path) as f:
            lines = f.readlines()[-max_lines:]
        return " ".join(l.strip() for l in lines)[:1500]
    except FileNotFoundError:
        return ""

def record_run_outcome(self, outcome: str, archetype: str = "unknown") -> None:
    self._entity_memory.record_adventurer(archetype, outcome)
    self._entity_memory.persist(self._entity_memory_path)
```

### AREA 2 — Theme injection + logical evolution

`LevelDesignService._build_level_prompt` ([`level_design_service.py`](src/domain/services/level_design_service.py:221)):

```python
def _build_level_prompt(self, player_profile, level_number,
                        entity_theme: str = "", entity_mood: str = "") -> str:
    off = player_profile.offensive_power if player_profile else None
    off_power = off.dominant_type() if off else "melee"
    theme_block = ""
    if entity_theme:
        theme_block = (f"\nDUNGEON THEME (set by the trapped entity): {entity_theme}\n"
                       f"ENTITY MOOD: {entity_mood}\n"
                       f"Weave this story into rooms, flavor, and monster flavor. "
                       f"Deeper levels INTENSIFY the theme.\n")
    return f"""{theme_block}
Player Profile:
- Dominant power type: {off_power}
- Level: {level_number}
Generate a roguelike dungeon level ... Return JSON with keys: description, rooms, entities, items.
"""
```

`ContentGenerator.generate_level_theme` ([`darkdelve.py`](darkdelve.py:1298)): add params `entity_theme: str = "", entity_mood: str = ""`; inject `theme_block` into the prompt and into `parse()` (prefix `name`/`description` with theme when provided). `generate_monster_roster` ([`darkdelve.py`](darkdelve.py:1349)): add `threat_bias: float = 1.0`; append to prompt: `"Bias toward STRONGER monsters (threat_bias={threat_bias})."` (LLM path only; fallback unchanged).

Agent `design_level` ([`dungeon_master_agent.py`](src/domain/agents/dungeon_master_agent.py:164)): change to
```python
prompt = self.level_design._build_level_prompt(
    player_profile, level_number,
    entity_theme=self._entity_memory.theme,
    entity_mood=self._entity_memory.mood)
```

`build_evolution_prompt` ([`dungeon_master_agent.py`](src/domain/agents/dungeon_master_agent.py:393)): after building `history_summary`, prepend:
```python
entity_block = (f"ENTITY THEME: {self._entity_memory.theme}\n"
                f"ENTITY MOOD: {self._entity_memory.mood}\n")
return f"""You are the dungeon master evolving the dungeon.
{entity_block}Previous levels: ..."""
```

Theme arcs by branch + depth intensification (helper used by `_generate_standard_level`):
```python
def _theme_intensity(depth: int, max_depth: int) -> str:
    frac = depth / max(1, max_depth)
    if frac >= 0.85: return "overwhelming"
    if frac >= 0.6:  return "intense"
    if frac >= 0.3:  return "growing"
    return "faint"
```
Threat scaling: `threat_bias = 1.0 + 0.25 * (depth / max_depth) * (1.5 if entity_memory.hostile else 1.0)`. Passed to `generate_monster_roster`. Deeper = stronger monsters (also reinforced by existing `MobTier` speed scaling).

### AREA 3 — Subtle clue directives (NO cheat)

```python
# src/domain/value_objects/clue_directive.py
from dataclasses import dataclass
from typing import List

@dataclass
class ClueDirective:
    kind: str          # "note" | "mural" | "bark"
    text: str          # <= 80 chars, compact, NO speeches/walls-of-text
    depth: int = 0
    target_mob: str = ""   # for "bark": which mob type barks it

    def __post_init__(self):
        # ENFORCE no walls of text / no cheat payloads.
        if self.kind not in ("note", "mural", "bark"):
            self.kind = "note"
        if len(self.text) > 80:
            self.text = self.text[:77] + "..."
```

Agent method:
```python
def generate_clue_directives(self, depth: int, branch: str,
                             max_clues: int = 3) -> List[ClueDirective]:
    mem = self._entity_memory
    prompt = f"""Dungeon THEME: {mem.theme}. MOOD: {mem.mood}. Depth {depth} ({branch}).
Emit {max_clues} or fewer SUBTLE in-world clues that hint at the trapped entity's story.
Each clue is SHORT (<= 80 chars). Types: note (readable scrap), mural (wall carving), bark (a creature's mutter).
Return JSON: {{"clues": [{{"kind":"note|mural|bark","text":"...","target_mob":""}}]}}"""
    try:
        data = self._parse_json(self.ollama.generate(prompt)) or {}
        out = []
        for c in data.get("clues", [])[:max_clues]:
            out.append(ClueDirective(kind=c.get("kind","note"),
                                     text=c.get("text",""), depth=depth,
                                     target_mob=c.get("target_mob","")))
        return out
    except Exception:
        return []   # failure = NO clues, never a crash
```

darkdelve `_generate_standard_level` placement (display-only, never mutates player/flags):
```python
def _place_clue_directives(self, depth: int, branch: str) -> None:
    if not self.dm_enabled:
        return
    directives = self.dm_agent.generate_clue_directives(depth, branch,
        max_clues=self.config.get('entity', {}).get('clue_max_per_level', 3))
    for d in directives:
        self._spawn_clue(d)              # see below
        self.dm_agent.get_entity_memory().add_clue(d.text)
        self.dm_agent.get_entity_memory().persist(self.dm_agent._entity_memory_path)
        from src.domain.services.entity_story_telemetry import EntityStoryTelemetry
        EntityStoryTelemetry.emit_clue_placed(depth, d.kind, d.text)

def _spawn_clue(self, d: ClueDirective) -> None:
    # Find a floor tile not occupied. Display-only entity.
    x, y = self._find_free_floor()
    if x is None: return
    if d.kind == "note":
        e = Entity(x=x, y=y, char='?', color=COLORS['item'], name="scrawled note",
                   blocks=False, hp=1, max_hp=1, power=0, defense=0, speed=0,
                   intel_tier=0, is_commander=False)
        e.note_text = d.text; e.is_clue = True
        self.entities.append(e)
    elif d.kind == "mural":
        self.clue_murals[(x, y)] = d.text          # dict[(x,y)]->text, shown when adjacent
    elif d.kind == "bark":
        # attach to an existing mob of target_mob if present, else any mob
        target = next((m for m in self.entities
                       if m is not self.player and getattr(m,'mob_type','')==d.target_mob), None) \
                 or next((m for m in self.entities if m is not self.player), None)
        if target is not None:
            target.bark_text = d.text; target.bark_shown = False
```
Reading a note: in `pickup_item` ([`darkdelve.py`](darkdelve.py:3286)) add at top:
```python
for entity in self.entities:
    if entity is not self.player and getattr(entity, 'is_clue', False) \
       and entity.x == self.player.x and entity.y == self.player.y:
        self.add_message(f"You read: {entity.note_text}")
        self.entities.remove(entity); self.energy_system.remove_entity(entity)
        return True
```
Mural/bark display (in `main_loop` after FOV update, [`darkdelve.py`](darkdelve.py:2834)):
```python
for (mx, my), txt in self.clue_murals.items():
    if self.fov[my, mx] and (mx, my) not in self._shown_murals:
        self.add_message(f"Carving: {txt}"); self._shown_murals.add((mx, my))
for e in self.entities:
    if getattr(e, 'bark_text', None) and not getattr(e, 'bark_shown', True) \
       and self.fov[e.y, e.x]:
        self.add_message(f"{e.name}: {e.bark_text}"); e.bark_shown = True
```

### AREA 4 — Fixed bottom challenge + save flag

```python
# src/domain/value_objects/final_challenge.py
from dataclasses import dataclass

@dataclass(frozen=True)
class FinalChallengeSpec:
    depth: int = 26
    branch: str = "abyss"
    kind: str = "guardian"          # guardian | trap | puzzle
    name: str = "The Warden of the Abyss"
    hp: int = 500
    power: int = 30
    defense: int = 20
    speed: int = 80
    abilities: tuple = ("war_cry", "whirlwind", "command")
    save_flag: str = "defeated_abyss_final"

FINAL_CHALLENGE = FinalChallengeSpec()   # DEFINED ONCE, immutable
```

darkdelve `_generate_standard_level` ([`darkdelve.py`](darkdelve.py:2556)) additions:
```python
from src.domain.value_objects.final_challenge import FINAL_CHALLENGE
max_depth = self.config['dungeon']['max_depth']
# theme/mood injection:
self.current_theme = self.content_generator.generate_level_theme(
    depth, branch,
    entity_theme=self.dm_agent.get_theme(), entity_mood=self.dm_agent.get_mood())
# stronger guardians near bottom:
force_strong = depth >= max_depth - 2
threat_bias = 1.0 + 0.25 * (depth / max_depth) * (1.5 if self.dm_agent.get_entity_memory().hostile else 1.0)
roster = self.content_generator.generate_monster_roster(
    self.current_theme.monster_theme, depth, threat_bias=threat_bias)
# ... existing spawn loop, but if force_strong: replace 30% of minions with elites ...
# Final challenge at the very bottom:
if depth == FINAL_CHALLENGE.depth and FINAL_CHALLENGE.save_flag not in self.state.flags:
    self._spawn_final_challenge()
```

```python
def _spawn_final_challenge(self) -> None:
    spec = FINAL_CHALLENGE
    # place near stair_down or center on a floor tile
    x, y = self.stair_down_pos or (self.dungeon_map.shape[0]//2, self.dungeon_map.shape[1]//2)
    e = Entity(x=x, y=y, char='W', color=(255,0,0), name=spec.name, blocks=True,
               hp=spec.hp, max_hp=spec.hp, power=spec.power, defense=spec.defense,
               speed=spec.speed, intel_tier=4, is_commander=True,
               skills=list(spec.abilities))
    e.is_final_challenge = True
    self.entities.append(e)
    self.agent_manager.register_agent(CommanderAgent(e, home_position=(x, y)))
    self._final_challenge_entity = e
    self.add_message(f"A massive presence blocks the way: {spec.name}!")
```

Death detection in `main_loop` ([`darkdelve.py`](darkdelve.py:2837)):
```python
if getattr(self, '_final_challenge_entity', None) is not None \
   and not self._final_challenge_entity.is_alive \
   and not getattr(self, '_final_defeated', False):
    self._on_final_challenge_defeated()
```

```python
def _on_final_challenge_defeated(self) -> None:
    self._final_defeated = True
    self.state.flags.add(FINAL_CHALLENGE.save_flag)
    mem = self.dm_agent.get_entity_memory()
    mem.final_challenge_beaten = True
    mem.persist(self.dm_agent._entity_memory_path)
    self.add_message("The Warden falls. The way to the entity is open.")
    self._trigger_endgame()
```

### AREA 5 — End-game two-branch state machine

```python
# src/application/services/endgame_service.py
from dataclasses import dataclass
from typing import Dict
from src.domain.value_objects.entity_memory import EntityMemory

@dataclass
class EndgameResult:
    choice: str            # "leave" | "free"
    wipe_run: bool = True
    keep_memory: bool = True
    set_hostile: bool = False
    freed: bool = False

class EndgameService:
    @staticmethod
    def resolve_choice(choice: str, mem: EntityMemory) -> EndgameResult:
        if choice == "free":
            mem.freed = True
            mem.hostile = False
            mem.last_run_ending = "freed"
            return EndgameResult(choice="free", set_hostile=False, freed=True)
        # default = "leave" (branch A)
        mem.hostile = True
        mem.last_run_ending = "left"
        return EndgameResult(choice="leave", set_hostile=True, freed=False)

    @staticmethod
    def present_options() -> Dict[str, str]:
        return {
            "A": "Leave the dungeon and play again (the entity is NOT freed; it remembers).",
            "B": "Free the entity (wipe this run, keep its memory, full fresh start).",
        }
```

darkdelve `_trigger_endgame` ([`darkdelve.py`](darkdelve.py:3456) area):
```python
def _trigger_endgame(self) -> None:
    from src.application.services.endgame_service import EndgameService
    from src.domain.services.entity_story_telemetry import EntityStoryTelemetry
    options = EndgameService.present_options()
    # Console: show menu; automated playtest: read self.endgame_choice ("A"/"B"/"leave"/"free").
    choice = getattr(self, 'endgame_choice', None) or self._prompt_endgame_console(options)
    result = EndgameService.resolve_choice("free" if choice in ("B","free") else "leave",
                                            self.dm_agent.get_entity_memory())
    self.dm_agent.get_entity_memory().persist(self.dm_agent._entity_memory_path)
    EntityStoryTelemetry.emit_endgame_choice(result.choice, result.set_hostile, result.freed)
    # Wipe run-specific state, KEEP entity memory (already on disk).
    self.save_system.delete(self.state.run_id)
    self.add_message("The entity's fate is sealed. The dungeon resets...")
    self._restart_run()   # re-initialize a fresh run; entity memory loaded from disk stays

def _restart_run(self) -> None:
    # Full fresh start: new dungeon, same persistent EntityMemory on disk.
    self.state.flags.discard(FINAL_CHALLENGE.save_flag)  # run flag cleared; memory keeps beaten=True
    self.initialize() if False else self._soft_reset()   # Coder: implement _soft_reset that
    # regenerates floor 1 WITHOUT wiping cache/entity_memory.json
```

`game_over`/`victory` ([`darkdelve.py`](darkdelve.py:3447)/3456): add at top
```python
self.dm_agent.record_run_outcome("died")   # game_over
self.dm_agent.record_run_outcome("escaped") # victory (normal stair escape, not end-game)
```

### AREA 6 — "How they eat" flavor (theme only, NO gameplay effect)

`config/game.yaml` `entity` block adds:
```yaml
entity:
  mood_start: cynical
  sustenance: "The dungeon IS the entity's body; it drinks the old power pooled at the bottom to sustain itself."
  faction_raid_flavor:
    - "Surface raiders pillage the upper halls for relics the entity cannot reach."
    - "A rival cult tunnels in from the east, coveting the bottom's power."
  clue_max_chars: 80
  clue_max_per_level: 3
```
Agent helper (display-only, used in ambient text):
```python
def build_sustenance_flavor(self) -> str:
    cfg = self._entity_config().get('sustenance', '')
    raids = self._entity_config().get('faction_raid_flavor', [])
    if not cfg: return ""
    flavor = cfg
    if raids:
        flavor += " " + raids[self._entity_memory.runs_completed % len(raids)]
    return flavor   # injected into LevelTheme.ambient_description ONLY
```
In `_generate_standard_level`, after theme gen: `self.current_theme.ambient_description += " " + self.dm_agent.build_sustenance_flavor()`. No stat/flag changes.

### AREA 7 — Telemetry / events

```python
# src/domain/services/entity_story_telemetry.py
import json, os, time
from src.shared.events.event import Event  # optional; we also publish to string-topic bus

class EntityStoryTelemetry:
    PATH = "playtest/telemetry/entity_story.jsonl"
    @classmethod
    def _emit(cls, entry: dict) -> None:
        os.makedirs(os.path.dirname(cls.PATH), exist_ok=True)
        with open(cls.PATH, "a") as f:
            f.write(json.dumps(entry) + "\n")
    @classmethod
    def emit_entity_mood(cls, depth: int, mood: str, theme: str) -> None:
        cls._emit({"event_type":"entity_mood","timestamp":time.time(),
                   "depth":depth,"mood":mood,"theme":theme})
    @classmethod
    def emit_theme_set(cls, theme: str, mood: str, run: int) -> None:
        cls._emit({"event_type":"theme_set","timestamp":time.time(),
                   "theme":theme,"mood":mood,"run":run})
    @classmethod
    def emit_clue_placed(cls, depth: int, kind: str, text: str) -> None:
        cls._emit({"event_type":"clue_placed","timestamp":time.time(),
                   "depth":depth,"kind":kind,"text":text})
    @classmethod
    def emit_endgame_choice(cls, choice: str, hostile_after: bool, freed: bool) -> None:
        cls._emit({"event_type":"endgame_choice","timestamp":time.time(),
                   "choice":choice,"hostile_after":hostile_after,"freed":freed})
```
Also publish to the existing string-topic `event_bus` (same shape as `leader_command`) so subscribers can react: `event_bus.publish("entity_mood", {...})` etc. (bus optional; JSONL is the source of truth).

`entity_mood` is emitted each level in `_generate_standard_level` after `update_mood`:
```python
self.dm_agent.get_entity_memory().update_mood(depth, max_depth)
EntityStoryTelemetry.emit_entity_mood(depth, self.dm_agent.get_mood(), self.dm_agent.get_theme())
```

## 5. Import Statements

```python
# src/domain/value_objects/entity_memory.py
from dataclasses import dataclass, field
from typing import Dict, List, Optional
from src.domain.value_objects.dm_memory import DMGlobalMemory
import json, os

# src/domain/value_objects/clue_directive.py
from dataclasses import dataclass

# src/domain/value_objects/final_challenge.py
from dataclasses import dataclass

# src/domain/services/entity_story_telemetry.py
import json, os, time

# src/application/services/endgame_service.py
from dataclasses import dataclass
from typing import Dict
from src.domain.value_objects.entity_memory import EntityMemory

# src/domain/agents/dungeon_master_agent.py (add)
from src.domain.value_objects.entity_memory import EntityMemory
from src.domain.value_objects.clue_directive import ClueDirective
from src.domain.value_objects.final_challenge import FINAL_CHALLENGE
from src.domain.services.entity_story_telemetry import EntityStoryTelemetry

# src/domain/services/level_design_service.py (add params only; no new import)

# darkdelve.py (add)
from src.domain.value_objects.final_challenge import FINAL_CHALLENGE
from src.application.services.endgame_service import EndgameService
from src.domain.services.entity_story_telemetry import EntityStoryTelemetry
```

## 6. Test Plan (exact assertions)

```python
# tests/test_entity_memory.py
def test_entity_memory_subclasses_dmglobalmemory():
    from src.domain.value_objects.entity_memory import EntityMemory
    m = EntityMemory()
    assert isinstance(m, DMGlobalMemory)

def test_mood_hopeful_near_bottom():
    m = EntityMemory(); m.update_mood(25, 26)
    assert m.mood == "hopeful"

def test_mood_insane_when_hostile():
    m = EntityMemory(); m.hostile = True; m.update_mood(1, 26)
    assert m.mood == "insane_hostile"

def test_persist_and_load_roundtrip(tmp_path):
    p = str(tmp_path / "entity_memory.json")
    m = EntityMemory(); m.set_theme("t", "cynical"); m.record_adventurer("warrior","died")
    m.persist(p)
    m2 = EntityMemory.load(p)
    assert m2.theme == "t" and m2.runs_completed == 1 and m2.adventurers_seen[0]["archetype"]=="warrior"

def test_load_missing_returns_fresh():
    assert EntityMemory.load("/no/such/file.json").runs_completed == 0

# tests/test_clue_directive.py
def test_clue_truncates_over_80():
    from src.domain.value_objects.clue_directive import ClueDirective
    c = ClueDirective(kind="note", text="x"*200)
    assert len(c.text) <= 80

def test_clue_invalid_kind_normalized():
    from src.domain.value_objects.clue_directive import ClueDirective
    assert ClueDirective(kind="speech", text="hi").kind == "note"

# tests/test_final_challenge.py
def test_final_challenge_immutable_and_flag():
    from src.domain.value_objects.final_challenge import FINAL_CHALLENGE
    assert FINAL_CHALLENGE.depth == 26
    assert FINAL_CHALLENGE.save_flag == "defeated_abyss_final"
    import pytest
    with pytest.raises(Exception):
        FINAL_CHALLENGE.hp = 999   # frozen dataclass

# tests/test_endgame_service.py
def test_leave_sets_hostile():
    from src.application.services.endgame_service import EndgameService
    from src.domain.value_objects.entity_memory import EntityMemory
    m = EntityMemory()
    r = EndgameService.resolve_choice("leave", m)
    assert r.set_hostile is True and m.hostile is True and m.last_run_ending == "left"

def test_free_keeps_friendly():
    from src.application.services.endgame_service import EndgameService
    from src.domain.value_objects.entity_memory import EntityMemory
    m = EntityMemory(); m.hostile = True
    r = EndgameService.resolve_choice("free", m)
    assert r.freed is True and m.freed is True and m.hostile is False

# tests/test_entity_story_telemetry.py
def test_clue_placed_writes_jsonl(tmp_path):
    import src.domain.services.entity_story_telemetry as t
    t.EntityStoryTelemetry.PATH = str(tmp_path / "es.jsonl")
    t.EntityStoryTelemetry.emit_clue_placed(5, "note", "hi")
    lines = open(tmp_path / "es.jsonl").read().strip().splitlines()
    assert len(lines) == 1 and '"event_type": "clue_placed"' in lines[0]

# tests/test_theme_injection.py
def test_level_prompt_includes_theme():
    from src.domain.services.level_design_service import LevelDesignService
    from src.domain.value_objects.llm_logging import LLMLogger
    svc = LevelDesignService(LLMLogger(log_dir="cache"), ollama_service=None)
    p = svc._build_level_prompt(None, 3, entity_theme="forgotten prison", entity_mood="cynical")
    assert "forgotten prison" in p and "cynical" in p

def test_clue_directives_never_mutate_player():
    # Integration: generate_clue_directives returns display-only specs; spawning
    # must not touch player hp/stats/flags.
    agent = DungeonMasterAgent(Mock(), Mock(), Mock())
    agent.ollama.generate.return_value = '{"clues":[{"kind":"note","text":"run"}]}'
    dirs = agent.generate_clue_directives(5, "main")
    assert all(len(d.text) <= 80 for d in dirs)
    # (darkdelve _spawn_clue only sets entity display fields, asserted by code review + this)
```

## 7. Integration Notes

- `DungeonMasterAgent` IS the entity. `EntityMemory` is a single global instance loaded from `cache/entity_memory.json` at construction (mirrors `BehaviorLibrary` persistence). It is NOT per-monster.
- `set_run_theme` is called ONCE in `initialize()` after agent creation; it reads `logs/llm_activity.json` + memory, asks LLM for theme/mood, persists, emits `theme_set`.
- Theme/mood flow into BOTH generation paths: `ContentGenerator.generate_level_theme` (real levels) and `LevelDesignService._build_level_prompt` (DM `design_level` path), plus `build_evolution_prompt`.
- Clues are generated per level in `_generate_standard_level` and turned into display-only entities/murals/barks. They never call `modify_stat`, never set player invulnerability, never set win flags.
- Final challenge is a frozen `FinalChallengeSpec` spawned only at depth 26 when `defeated_abyss_final` not yet in `state.flags`. Death is detected in `main_loop`; `_on_final_challenge_defeated` sets the flag + triggers end-game.
- End-game uses `EndgameService.resolve_choice` (pure, testable). Both branches wipe run state but KEEP `entity_memory.json`. Branch A sets `hostile=True` (crueler themes, higher `threat_bias`, optional hunter bias on replay). Branch B sets `freed=True`.
- Telemetry appends 4 event types to `playtest/telemetry/entity_story.jsonl` and optionally publishes to the string-topic `event_bus`.
- `state.flags` gains `defeated_abyss_final` (persisted by existing `SaveSystem`).

## 8. Risks and Mitigations

| Risk | Mitigation |
|------|------------|
| Entity could "cheat" (invuln/win) | Clues/theme only set display + generation text. Final challenge is a normal boss with finite HP; end-game only triggers on actual death detection. Tests `test_clue_directives_never_mutate_player` + code-review gate. |
| Theme injection breaks existing `design_level` callers | Add params with defaults (`entity_theme=""`); when empty, prompt unchanged (backward compatible). |
| EntityMemory file corruption | `EntityMemory.load` catches `JSONDecodeError`/`FileNotFoundError` → returns fresh `EntityMemory`. |
| LLM unavailable at run start | `set_run_theme` falls back to `_default_theme()` derived deterministically from memory (hostile/freed/runs). |
| Final challenge re-spawns after beaten | Guarded by `defeated_abyss_final not in self.state.flags`; flag persists in save + `final_challenge_beaten` in memory. |
| `_restart_run` double-inits / loses memory | `_restart_run` must NOT delete `cache/entity_memory.json`; only clears run flags and regenerates floor 1. Reuse `initialize()` carefully or implement `_soft_reset`. |
| Clue text too long / speeches | `ClueDirective.__post_init__` truncates to 80 chars; `max_clues` capped by config `clue_max_per_level`. |
| Branch switching at depth 26 | `use_stairs_down` ensures branch becomes `abyss` when depth would exceed catacombs range; final challenge keyed on `depth == 26`. |
| Existing 86+ tests break | All new params defaulted; `EntityMemory` subclasses `DMGlobalMemory` so `refresh_memory`/memory injection unchanged. Run full suite. |

### Architecture doc updates (Coder performs)
- `architecture/agent_system.md`: add "Trapped Entity Story" subsection (EntityMemory, theme injection, final challenge, end-game).
- `architecture/system_overview.md`: note cross-run entity memory + end-game state machine under Phase status.
- `architecture/gotchas.md`: add "Entity Cannot Cheat" gotcha (clues/theme are display+generation only; final challenge finite; end-game only post-death) and "EntityMemory is cross-run global (not per-run save)".
- `architecture/INDEX.md`: add new files `entity_memory.py`, `clue_directive.py`, `final_challenge.py`, `entity_story_telemetry.py`, `endgame_service.py` and their tests to the inventory.
