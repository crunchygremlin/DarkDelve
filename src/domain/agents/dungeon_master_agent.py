"""Dungeon Master Agent for LLM-powered game management."""

import json
import time
import uuid
from typing import Dict, List, Optional, Any
from src.domain.value_objects.behavior_script import BehaviorScript
from src.domain.value_objects.perception import PerceptionStatus
from src.domain.value_objects.social import SocialStructure
from src.domain.value_objects.floor_plan import STRATEGIES
from src.domain.value_objects.theme_dials import theme_tone_block
from src.domain.value_objects.power_levels import PlayerProfile
from src.domain.value_objects.llm_logging import (
    LLMLogger, LLMCallLog, ContextWindowDiagnostics, estimate_tokens
)
from src.domain.value_objects.truncation_info import TruncationInfo
from src.domain.value_objects.dm_memory import DMGlobalMemory
from src.domain.value_objects.entity_memory import EntityMemory
from src.domain.value_objects.clue_directive import ClueDirective
from src.domain.value_objects.final_challenge import FINAL_CHALLENGE
from src.domain.services.entity_story_telemetry import EntityStoryTelemetry
from src.domain.services.behavior_library import BehaviorLibrary
from src.domain.services.swarm_template_service import SwarmTemplateService
from src.domain.services.cache_miss_tracker import CacheMissTracker
from src.domain.services.llm_map_generator import LLMMapGenerator
from src.domain.services.level_design_service import LevelDesignService
from src.infrastructure.repositories.content_repository import ContentRepository

__all__ = ["DungeonMasterAgent"]

ALLOWED_MOODS = ("cynical", "hopeful", "desperate", "insane_hostile", "serene")


class DungeonMasterAgent:
    """
    LLM-powered dungeon master that:
    - Generates behavior scripts for entities based on their perception status
    - Designs levels and seeds items based on player profile
    - Manages social structures and loyalty
    - Requests full map access when needed
    """

    def __init__(
        self,
        ollama_service,
        level_design_service: LevelDesignService,
        llm_logger: LLMLogger,
        social_service=None,
        content_repository=None,
        model_name: str = "qwen2.5-coder:7b-instruct",
        temperature: float = 0.7,
        max_prompt_chars: int = 8000,
    ):
        self.agent_id = "dungeon_master"
        self.ollama = ollama_service
        self.level_design = level_design_service
        self.logger = llm_logger
        self.social_service = social_service
        self.content_repository = content_repository
        self._level_history: List[Dict[str, Any]] = []
        self._model_name = model_name
        self._temperature = temperature
        self._max_prompt_chars = max_prompt_chars
        self._llm_map_generator = LLMMapGenerator(ollama_service, llm_logger)
        self._memory = DMGlobalMemory(max_tokens=llm_logger.metrics.max_context_tokens)
        self._behavior_library = BehaviorLibrary(content_repository)
        self._swarm_template_service = SwarmTemplateService()
        self._cache_miss_tracker = CacheMissTracker(similarity_threshold=0.75)
        self._entity_memory_path = "cache/entity_memory.json"
        self._entity_memory = EntityMemory.load(self._entity_memory_path)

    def set_model(self, model_name: str, temperature: float = 0.7):
        """Set the model to use for generation."""
        self._model_name = model_name
        self._temperature = temperature

    def get_performance_report(self) -> str:
        """Get a performance report from the logger."""
        return self.logger.get_performance_report()

    def generate_behavior_script(
        self,
        entity_id: str,
        mob_type: str,
        perception: PerceptionStatus,
        social_context: str,
        valid_conditions: List[str],
        valid_actions: List[str],
    ) -> Optional[BehaviorScript]:
        """Generate a behavior script for an entity via LLM.
        
        Decision order:
        1. Check behavior library for cached script
        2. Generate via LLM if not found
        3. Return fallback if LLM fails
        """
        # 1. Check behavior library first
        template = self._behavior_library.select_script(mob_type, social_context)
        if template:
            return template
        
        prompt = self._build_behavior_prompt(
            entity_id, mob_type, perception, social_context,
            valid_conditions, valid_actions
        )
        
        call_id = str(uuid.uuid4())
        
        # Track prompt for cache miss
        self._cache_miss_tracker.track_prompt(prompt, "behavior_generation")
        
        # Prepare prompt with truncation and memory
        prepared = self._prepare_prompt(prompt, "behavior_generation", call_id)
        
        # Estimate tokens and check headroom
        prompt_tokens = self.logger.estimate_prompt_tokens(prepared)
        headroom_diag = self.logger.check_headroom(prepared)
        
        start = time.time()
        try:
            response = self.ollama.generate(prepared)
            latency = (time.time() - start) * 1000
            response_tokens = estimate_tokens(response)
            script = self._parse_behavior_response(entity_id, response, valid_conditions, valid_actions)
            
            # Store in library if successful
            if script:
                self._behavior_library._entries[mob_type] = script
                self._behavior_library._persist()
            
            # Calculate context after the call
            context_after = headroom_diag.max_context_tokens - headroom_diag.headroom_tokens + response_tokens
            
            self.logger.log_call(LLMCallLog(
                call_id=call_id,
                timestamp=start,
                context="behavior_generation",
                entity_id=entity_id,
                prompt_summary=prompt[:200],
                response_summary=response[:200],
                latency_ms=latency,
                tokens_used=prompt_tokens + response_tokens,
                success=True,
                behavior_script_id=script.script_id if script else None,
                prompt_tokens=prompt_tokens,
                response_tokens=response_tokens,
                context_before_tokens=headroom_diag.max_context_tokens - headroom_diag.headroom_tokens,
                context_after_tokens=context_after,
                context_headroom=headroom_diag.max_context_tokens - context_after,
                model=self._model_name,
                temperature=self._temperature,
            ))
            return script
        except Exception as e:
            latency = (time.time() - start) * 1000
            self.logger.log_call(LLMCallLog(
                call_id=call_id,
                timestamp=start,
                context="behavior_generation",
                entity_id=entity_id,
                prompt_summary=prompt[:200],
                response_summary="",
                latency_ms=latency,
                tokens_used=prompt_tokens,
                success=False,
                error=str(e),
                prompt_tokens=prompt_tokens,
                model=self._model_name,
                temperature=self._temperature,
            ))
            # 3. Return fallback if LLM fails
            return self._behavior_library.get_fallback(mob_type)


    def _build_behavior_prompt(
        self, entity_id, mob_type, perception, social_context,
        valid_conditions, valid_actions
    ) -> str:
        """Build the behavior generation prompt for the LLM."""
        perception_summary = f"""
- Can see player: {perception.can_see_player}
- Can hear player: {perception.can_hear_player}
- Player noise level: {perception.player_noise_level:.1f}
- Player distance estimate: {perception.player_distance_estimate:.1f}
- Visible threats: {len(perception.visible_threats)}
- Visible allies: {len(perception.visible_allies)}
- Visible items: {len(perception.visible_items)}
- Environment danger: {perception.environment_danger:.1f}
- Light level: {perception.light_level:.1f}
- Time since player seen: {perception.time_since_player_seen:.1f}s
"""
        return f"""You are the dungeon master for a roguelike game. Generate a behavior script for an entity.

ENTITY: {entity_id} (type: {mob_type})

PERCEPTION STATUS:
{perception_summary}

SOCIAL CONTEXT:
{social_context}

AVAILABLE CONDITIONS: {', '.join(valid_conditions)}
AVAILABLE ACTIONS: {', '.join(valid_actions)}

Respond with a JSON behavior tree. Use this exact format:
{{
  "script_id": "script_{entity_id}",
  "root": {{
    "node_id": "root",
    "node_type": "selector",
    "priority": 0,
    "children": [
      {{
        "node_id": "combat_check",
        "node_type": "sequence",
        "priority": 10,
        "conditions": [{{"condition_type": "can_see_player", "operator": "==", "value": true}}],
        "action": {{"action_type": "attack", "target": "player"}}
      }},
      {{
        "node_id": "investigate",
        "node_type": "sequence",
        "priority": 5,
        "conditions": [{{"condition_type": "can_hear_player", "operator": "==", "value": true}}],
        "action": {{"action_type": "search", "target": "player_last_known_position"}}
      }},
      {{
        "node_id": "patrol",
        "node_type": "action",
        "priority": 0,
        "action": {{"action_type": "patrol"}}
      }}
    ]
  }}
}}

Respond with ONLY the JSON, no other text."""

    def _parse_behavior_response(
        self, entity_id, response, valid_conditions, valid_actions
    ) -> Optional[BehaviorScript]:
        """Parse LLM response into a BehaviorScript."""
        try:
            start = response.find('{')
            end = response.rfind('}') + 1
            if start < 0 or end <= 0:
                return None
            data = json.loads(response[start:end])
            data["entity_id"] = entity_id
            from src.domain.services.behavior_script_service import BehaviorScriptService
            svc = BehaviorScriptService(action_dispatcher=None)
            return svc.parse_script_from_json(data)
        except Exception:
            return None

    def generate_item_batch(
        self,
        tags: List[str],
        count: int,
        player_summary: str = "Unknown",
    ) -> Optional[Dict[str, Any]]:
        """Generate new items seeded from content.db."""
        if not self.content_repository:
            return None
        from src.application.services.content_seeder import ContentSeeder
        seeder = ContentSeeder(self.content_repository)
        prompt = seeder.build_item_prompt(tags, count, player_summary)
        return self._call_llm_json(prompt, "item_generation")

    def generate_monster_batch(
        self,
        tags: List[str],
        count: int,
        tier: int = 3,
        player_summary: str = "Unknown",
    ) -> Optional[Dict[str, Any]]:
        """Generate new monsters seeded from content.db."""
        if not self.content_repository:
            return None
        from src.application.services.content_seeder import ContentSeeder
        seeder = ContentSeeder(self.content_repository)
        prompt = seeder.build_monster_prompt(tags, count, tier, player_summary)
        return self._call_llm_json(prompt, "monster_generation")

    def _call_llm_json(self, prompt: str, context: str) -> Optional[Dict[str, Any]]:
        """Call LLM and return parsed JSON, or None on failure."""
        import json
        start = time.time()
        try:
            response = self.ollama.generate(prompt)
            latency = (time.time() - start) * 1000
            self.logger.log_call(LLMCallLog(
                call_id=str(uuid.uuid4()),
                timestamp=start,
                context=context,
                entity_id=None,
                prompt_summary=prompt[:200],
                response_summary=response[:200],
                latency_ms=latency,
                tokens_used=estimate_tokens(prompt) + estimate_tokens(response),
                success=True,
                prompt_tokens=estimate_tokens(prompt),
                response_tokens=estimate_tokens(response),
                model=self._model_name,
                temperature=self._temperature,
            ))
            return self._parse_json(response)
        except Exception as e:
            latency = (time.time() - start) * 1000
            self.logger.log_call(LLMCallLog(
                call_id=str(uuid.uuid4()),
                timestamp=start,
                context=context,
                entity_id=None,
                prompt_summary=prompt[:200],
                response_summary="",
                latency_ms=latency,
                tokens_used=0,
                success=False,
                error=str(e),
                model=self._model_name,
                temperature=self._temperature,
            ))
            return None

    @staticmethod
    def _parse_json(response: str) -> Optional[Dict[str, Any]]:
        import json
        start = response.find('{')
        end = response.rfind('}') + 1
        if start >= 0 and end > start:
            try:
                return json.loads(response[start:end])
            except json.JSONDecodeError:
                pass
        return None

    def update_context(self, record: Dict[str, Any]) -> None:
        """Append a level record to the level history, bounded to 10 entries."""
        self._level_history.append(record)
        self._level_history = self._level_history[-10:]  # Keep last 10


    def design_evolved_level(self, context: Dict[str, Any], level_number: int) -> Dict[str, Any]:
        """Design an evolved level based on performance history."""
        prompt = self.build_evolution_prompt(context, level_number)
        result = self._call_llm_json(prompt, "level_evolution")
        return result if result is not None else {}

    def get_difficulty_adjustment(self) -> float:
        """Get difficulty adjustment based on performance history."""
        if not self._level_history:
            return 1.0
        # Calculate based on recent performance
        recent = self._level_history[-3:]
        total_killed = sum(r.get('monsters_killed', 0) for r in recent)
        total_spawned = sum(r.get('total_monsters', 1) for r in recent)
        if total_spawned == 0:
            return 1.0
        ratio = total_killed / total_spawned
        if ratio > 0.9:
            return 1.2  # Increase difficulty
        elif ratio < 0.5:
            return 0.8  # Decrease difficulty
        return 1.0

    def get_narrative_continuity(self) -> str:
        """Get narrative continuity string from level history."""
        if not self._level_history:
            return "The dungeon awaits..."
        return f"Continuing from {self._level_history[-1].get('theme_name', 'previous depths')}..."

    def get_performance_summary(self) -> Dict[str, Any]:
        """Get performance summary from level history."""
        if not self._level_history:
            return {"status": "no_data"}
        return {
            "levels_completed": len(self._level_history),
            "avg_turns": sum(r.get('turns_taken', 0) for r in self._level_history) / len(self._level_history),
        }

    def build_dm_evolution_context(self, level_number: int) -> Dict[str, Any]:
        """Build context for DM evolution."""
        return {
            "level_number": level_number,
            "level_history": self._level_history,
            "difficulty_adjustment": self.get_difficulty_adjustment(),
            "narrative_continuity": self.get_narrative_continuity(),
            "performance_summary": self.get_performance_summary(),
        }

    def record_level_performance(self, level_data: Dict[str, Any]) -> None:
        """Record level performance data."""
        self.update_context(level_data)


    # === New methods for unified DM functionality ===

    def evaluate_player_stats(
        self,
        player_stats: Dict[str, int],
        current_level: int
    ) -> Dict[str, Any]:
        """Evaluate player stats and return difficulty adjustment.
        
        Moved from LLMWorker - logic identical.
        
        Args:
            player_stats: Dict of stat name to value
            current_level: Current level number
            
        Returns:
            Dict with difficulty_modifier (defaults to 1.0 on failure)
        """
        prompt = self._build_evaluation_prompt(player_stats, current_level)
        call_id = str(uuid.uuid4())
        
        # Track prompt for cache miss
        self._cache_miss_tracker.track_prompt(prompt, "difficulty_evaluation")
        
        # Prepare prompt with truncation and memory
        prepared = self._prepare_prompt(prompt, "difficulty_evaluation", call_id)
        
        start = time.time()
        try:
            response = self.ollama.generate(prepared)
            latency = (time.time() - start) * 1000
            return self._parse_evaluation_response(response)
        except Exception:
            return {"difficulty_modifier": 1.0}

    def _build_evaluation_prompt(
        self,
        player_stats: Dict[str, int],
        current_level: int
    ) -> str:
        """Build the player stats evaluation prompt."""
        stats_str = "\n".join(f"{k}: {v}" for k, v in player_stats.items())
        return f"""Evaluate player strength for level {current_level}.

Player stats:
{stats_str}

Return JSON: {{"difficulty_modifier": 1.0}}"""

    def _parse_evaluation_response(self, response: str) -> Dict[str, Any]:
        """Parse LLM response into difficulty adjustment."""
        try:
            start = response.find('{')
            end = response.rfind('}') + 1
            if start >= 0 and end > start:
                return json.loads(response[start:end])
        except Exception:
            pass
        return {"difficulty_modifier": 1.0}

    def generate_map(
        self,
        description: str,
        width: int = 60,
        height: int = 40,
        depth: int = 1
    ) -> Optional[Any]:
        """Generate a map via LLMMapGenerator.
        
        Args:
            description: Map description
            width: Map width
            height: Map height
            depth: Level depth
            
        Returns:
            MapBuilder if successful, None on failure
        """
        # Unpack (builder, used_llm); callers expect a MapBuilder or None (mosan: p_my0mtcdy_c6b835).
        builder, _used_llm = self._llm_map_generator.generate_map(description, width, height, depth)
        return builder

    def refresh_memory(self, level_number: int, narrative: str) -> None:
        """Refresh DM memory with new narrative.
        
        Args:
            level_number: Current level number
            narrative: Narrative text to add
        """
        diag = self.logger.check_headroom(narrative, system_prompt=self._memory.summary)
        headroom = diag.headroom_tokens
        self._memory.refresh(narrative, headroom)
        self._memory.last_updated_level = level_number
        self.logger.log_memory_refresh(level_number, len(self._memory.summary), headroom)

    def get_memory_context(self) -> str:
        """Get memory context for prompts."""
        diag = self.logger.check_headroom("", system_prompt=self._memory.summary)
        return self._memory.truncate_to_headroom(diag.headroom_tokens)

    def _prepare_prompt(self, prompt: str, context: str, call_id: str) -> str:
        """Prepare prompt with truncation and memory injection.
        
        Args:
            prompt: Original prompt
            context: Context string for logging
            call_id: Call ID for logging
            
        Returns:
            Prepared prompt
        """
        truncated, info = self.logger.truncate_prompt(prompt, self._max_prompt_chars)
        if info.was_truncated:
            self.logger.log_truncation(call_id, context, info)
        # Inject global memory context at top
        memory = self.get_memory_context()
        if memory:
            truncated = f"DM MEMORY:\n{memory}\n\n{truncated}"
        return truncated

    def set_swarm_template_service(self, svc) -> None:
        """Inject swarm template service."""
        self._swarm_template_service = svc

    def set_behavior_library(self, lib) -> None:
        """Inject behavior library."""
        self._behavior_library = lib

    def set_cache_miss_tracker(self, tracker) -> None:
        """Inject cache miss tracker."""
        self._cache_miss_tracker = tracker

    def set_memory(self, mem) -> None:
        """Inject DM memory."""
        self._memory = mem

    def get_entity_memory(self) -> EntityMemory:
        """Return the entity memory."""
        return self._entity_memory

    def get_theme(self) -> str:
        """Return the current theme."""
        return self._entity_memory.theme

    def get_mood(self) -> str:
        """Return the current mood."""
        return self._entity_memory.mood

    def set_default_run_theme(self) -> None:
        """Apply the deterministic theme/mood when no theme is set yet.

        Called before the async run-theme request so a slow local model never
        blocks startup and the game still has a stable story theme.
        """
        mem = self._entity_memory
        if mem.theme:
            return
        mood = "insane_hostile" if mem.hostile else "cynical"
        mem.set_theme(self._default_theme(), mood)
        mem.persist(self._entity_memory_path)

    def set_run_theme(self, logs_path: str = "logs/llm_activity.json",
                      max_depth: int = 26) -> None:
        """Read logs + memory, ask LLM to SET the dungeon THEME + starting mood.
        
        Falls back to a deterministic default derived from memory if LLM fails.
        """
        logs_summary = self._read_logs_summary(logs_path, max_lines=200)
        mem = self._entity_memory
        prompt = f"""You are a sentient dungeon entity trapped at the bottom.
MEMORY OF PAST ADVENTURERS: {mem.summary}
PAST ARCHETYPES SEEN: {mem.player_archetypes}
WERE YOU FREED BEFORE: {mem.freed}; ARE YOU HOSTILE: {mem.hostile}
RECENT GAME LOGS: {logs_summary}
Set the dungeon's STORY THEME and your starting MOOD for this run.
Keep "theme" to one line, one short sentence of 15 words or fewer, and 160 characters or fewer.
"mood" must be exactly one of: cynical, hopeful, desperate, insane_hostile, serene.
Return JSON: {{"theme": "<one-line story theme>", "mood": "cynical"}}"""
        fallback_mood = "insane_hostile" if mem.hostile else "cynical"
        try:
            resp = self.ollama.generate(prompt)
            data = self._parse_json(resp) or {}
            theme = str(data.get("theme", "") or self._default_theme()).strip()
            if "\n" in theme or "\r" in theme:
                theme = theme.splitlines()[0].strip()
            theme = theme[:160] or self._default_theme()
            mood = str(data.get("mood", "") or fallback_mood).strip().lower()
            if mood not in ALLOWED_MOODS:
                mood = fallback_mood
        except Exception:
            theme, mood = self._default_theme(), fallback_mood
        mem.set_theme(theme, mood)
        mem.persist(self._entity_memory_path)
        # telemetry
        EntityStoryTelemetry.emit_theme_set(theme, mood, mem.runs_completed)

    def _default_theme(self) -> str:
        """Return deterministic default theme based on memory state."""
        mem = self._entity_memory
        if mem.hostile:
            return "A crueler labyrinth; the entity hunts those who abandoned it."
        if mem.freed:
            return "A silent, grateful tomb; the entity rests."
        if mem.runs_completed > 0:
            return "A forgotten prison; the entity grows weary of intruders."
        return "A forgotten prison at the world's edge; something old waits below."

    def _read_logs_summary(self, path: str, max_lines: int = 200) -> str:
        """Read last max_lines from logs file, truncated to 1500 chars."""
        try:
            with open(path) as f:
                lines = f.readlines()[-max_lines:]
            return " ".join(l.strip() for l in lines)[:1500]
        except FileNotFoundError:
            return ""

    def record_run_outcome(self, outcome: str, archetype: str = "unknown") -> None:
        """Record an adventurer outcome to entity memory."""
        self._entity_memory.record_adventurer(archetype, outcome)
        self._entity_memory.persist(self._entity_memory_path)

    def generate_clue_directives(self, depth: int, branch: str,
                                 max_clues: int = 3, floor_goal: str = "",
                                 tone: str = "") -> List[ClueDirective]:
        """Generate subtle in-world clues that hint at the trapped entity's story.
        
        Returns display-only specs; never mutates player stats/flags.
        """
        mem = self._entity_memory
        design_block = ""
        if floor_goal or tone:
            design_block = (f"FLOOR TONE: {tone}\nFLOOR GOAL: {floor_goal}\n"
                            f"Let the clues serve that goal without stating it outright.\n")
        prompt = f"""Dungeon THEME: {mem.theme}. MOOD: {mem.mood}. Depth {depth} ({branch}).
{design_block}Emit {max_clues} or fewer SUBTLE in-world clues that hint at the trapped entity's story.
Each clue is SHORT (<= 80 chars). Types: note (readable scrap), mural (wall carving), bark (a creature's mutter).
Return JSON: {{"clues": [{{"kind":"note|mural|bark","text":"...","target_mob":""}}]}}"""
        try:
            data = self._parse_json(self.ollama.generate(prompt)) or {}
            out = []
            for c in data.get("clues", [])[:max_clues]:
                out.append(ClueDirective(kind=c.get("kind", "note"),
                                         text=c.get("text", ""), depth=depth,
                                         target_mob=c.get("target_mob", "")))
            return out
        except Exception:
            return []   # failure = NO clues, never a crash

    def design_floor_plan(self, depth: int, branch: str, pressure: float,
                          theme: str = "", mood: str = "",
                          stones_taken: int = 0,
                          player_power: int = 0,
                          last_floor: str = "",
                          knobs: str = "",
                          player_stats: str = "",
                          level_history: str = "",
                          current_depth: int = 0,
                          current_mobs: str = "",
                          previous_mobs: str = "",
                          dials: str = "") -> Dict[str, Any]:
        """Ask the model for floor intent: strategy, tone, goal and knob tweaks.

        The model sees the current engine knob values and ranges. Every value it
        proposes is whitelisted and clamped by ``validate_floor_plan``.
        (mosan: p_mxwe83yx_d93bf4)

        Called while the party is still on the floor below, so the plan is ready
        at the stairs. The current floor's mobs are passed in; some of them will
        appear on the next floor, and the model must keep the floors connected.
        """
        strategies = "\n".join(
            f"- {s.name}: {s.description}" for s in STRATEGIES.values()
        )
        prompt = f"""You are the designer of a dungeon floor, not its referee.
You are preparing floor {depth} ({branch}) while the party is still on floor {current_depth or depth - 1}.
Design floor {depth} as a whole before it exists.
ENTITY THEME: {theme or self._entity_memory.theme}
ENTITY MOOD: {mood or self._entity_memory.mood}
{dials or ""}
{theme_tone_block(theme or self._entity_memory.theme, mood or self._entity_memory.mood, dials or "")}
GUARDIAN PRESSURE: {pressure:.2f} (1.0 = full garrison, 0.18 = almost drained)
STONES TAKEN: {stones_taken}
PLAYER POWER: {player_power}
PLAYER STATS: {player_stats or "(unknown)"}
LEVEL HISTORY: {level_history or "(none yet)"}
LAST FLOOR: {last_floor or "none (first floor)"}
DEPTH: {depth}
CURRENT FLOOR CREATURES: {current_mobs or "(none)"}
CREATURES FROM EARLIER FLOORS: {previous_mobs or "(none)"}
The engine carries a few of the current floor's creatures onto floor {depth} as survivors.
Keep the two floors connected: the next floor should read as the same place, one level down.
Choose exactly ONE strategy:
{strategies}
GAME KNOBS (current values; the engine enforces the listed ranges):
{knobs or "(none listed)"}
You set intent only. The engine sets every number, band, cap and spawn count.
Use the last floor to keep the next contest legible: do not answer a walkover with
another walkover, and do not answer a near-death floor with a wall.
A floor goal is a local objective for this floor, never a new win condition.
Keep "tone" to 80 characters or fewer and "goal" to 120 characters or fewer.
Optionally return knob changes for this floor in "knobs" (unknown names are
ignored and values are clamped to the listed ranges; omit to keep current values).
When you return "knobs", use only values inside the listed range; never write a
value above the maximum or below the minimum.
Use only names from GAME KNOBS above. GUARDIAN PRESSURE and STONES TAKEN are
inputs you cannot set; they come from the player's actions.
Return JSON: {{"strategy": "...", "tone": "...", "goal": "...", "knobs": {{...}}}}"""
        # M6: simple cache to reduce repeat calls (same inputs => same plan).
        cache_key = (depth, branch, round(float(pressure), 2), stones_taken,
                     player_power, last_floor, knobs, player_stats, level_history,
                     theme or self._entity_memory.theme, mood or self._entity_memory.mood,
                     current_depth, current_mobs, previous_mobs, dials)
        cache = getattr(self, '_floor_plan_cache', None)
        if cache is None:
            cache = {}
            self._floor_plan_cache = cache
        if cache_key in cache:
            return dict(cache[cache_key])

        import time as _t
        start = _t.time()
        try:
            raw = self.ollama.generate(prompt)
            elapsed_ms = round((_t.time() - start) * 1000, 2)
            result = self._parse_json(raw) or {}
            # Record latency/cost metric (M6).
            metrics = getattr(self, '_floor_plan_metrics', None)
            if metrics is None:
                metrics = []
                self._floor_plan_metrics = metrics
            metrics.append({'depth': depth, 'elapsed_ms': elapsed_ms, 'cached': False,
                            'prompt_chars': len(prompt), 'response_chars': len(raw or '')})
            cache[cache_key] = dict(result)
            return result
        except Exception:
            elapsed_ms = round((_t.time() - start) * 1000, 2)
            metrics = getattr(self, '_floor_plan_metrics', None)
            if metrics is None:
                metrics = []
                self._floor_plan_metrics = metrics
            metrics.append({'depth': depth, 'elapsed_ms': elapsed_ms, 'cached': False, 'error': True})
            return {}

    def generate_corpse_lines(self, depth: int, branch: str = "main",
                              theme: str = "", mood: str = "",
                              dials: str = "", tone_rules: str = "",
                              count: int = 6) -> List[str]:
        """Ask the model for 6-8 short corpse lines for this floor in one call.
        Tone rules come from the dials (mosan: p_my1bnhsv_5c2489).

        The pool is filled when the floor is built; on a kill the game picks
        from it, so per-kill latency is zero. Returns [] on any failure so the
        caller can fall back to a template. (mosan: p_my15c36p_a7d569)
        """
        count = max(3, min(10, int(count or 6)))
        cache = getattr(self, '_corpse_line_cache', None)
        if cache is None:
            cache = {}
            self._corpse_line_cache = cache
        cache_key = (depth, branch, theme or self._entity_memory.theme,
                     mood or self._entity_memory.mood, dials, count)
        if cache_key in cache:
            return list(cache[cache_key])

        prompt = f"""You write the voice of a dungeon floor.
Floor {depth} ({branch}). Theme: {theme or self._entity_memory.theme or 'dungeon'}.
Mood: {mood or self._entity_memory.mood or 'grim'}.
{dials or ''}
{tone_rules or ''}
Write {count} short corpse lines (one sentence each) for creatures killed on
this floor. Each line must fit the theme, mood and tone. No gore beyond the tone.
Return JSON: {{"lines": ["...", "..."]}}"""
        start = time.time()
        lines: List[str] = []
        try:
            raw = self.ollama.generate(prompt)
            result = self._parse_json(raw) or {}
            lines = [str(x).strip() for x in (result.get('lines') or []) if str(x).strip()]
            lines = lines[:count]
        except Exception:
            lines = []
        elapsed_ms = round((time.time() - start) * 1000, 2)
        metrics = getattr(self, '_corpse_line_metrics', None)
        if metrics is None:
            metrics = []
            self._corpse_line_metrics = metrics
        metrics.append({'depth': depth, 'branch': branch, 'count': len(lines),
                        'elapsed_ms': elapsed_ms, 'cached': False,
                        'error': not bool(lines)})
        try:
            self.logger.log_call(LLMCallLog(
                call_id=f"corpse_lines_{time.time()}",
                timestamp=start,
                context="corpse_lines",
                entity_id=None,
                prompt_summary=prompt[:200],
                response_summary=str(lines)[:200],
                latency_ms=elapsed_ms,
                tokens_used=0,
                success=bool(lines),
                turn_number=0,
                call_type='corpse_lines',
            ))
        except Exception:
            pass
        cache[cache_key] = list(lines)
        return lines

    def design_level(
        self,
        player_profile: PlayerProfile,
        level_number: int,
        map_data: Optional[List[List[int]]] = None,
    ) -> Dict[str, Any]:
        """Design a level via LLM based on player profile."""
        prompt = self.level_design._build_level_prompt(
            player_profile, level_number,
            entity_theme=self._entity_memory.theme,
            entity_mood=self._entity_memory.mood)
        
        # Estimate tokens and check headroom
        prompt_tokens = self.logger.estimate_prompt_tokens(prompt)
        headroom_diag = self.logger.check_headroom(prompt)
        
        start = time.time()
        try:
            response = self.ollama.generate(prompt)
            latency = (time.time() - start) * 1000
            response_tokens = estimate_tokens(response)
            level_config = self.level_design._parse_level_response(response)
            
            # Calculate context after the call
            context_after = headroom_diag.max_context_tokens - headroom_diag.headroom_tokens + response_tokens
            
            self.logger.log_call(LLMCallLog(
                call_id=str(uuid.uuid4()),
                timestamp=start,
                context="level_design",
                entity_id=None,
                prompt_summary=prompt[:200],
                response_summary=response[:200],
                latency_ms=latency,
                tokens_used=prompt_tokens + response_tokens,
                success=True,
                prompt_tokens=prompt_tokens,
                response_tokens=response_tokens,
                context_before_tokens=headroom_diag.max_context_tokens - headroom_diag.headroom_tokens,
                context_after_tokens=context_after,
                context_headroom=headroom_diag.max_context_tokens - context_after,
                model=self._model_name,
                temperature=self._temperature,
            ))
            return level_config
        except Exception as e:
            latency = (time.time() - start) * 1000
            self.logger.log_call(LLMCallLog(
                call_id=str(uuid.uuid4()),
                timestamp=start,
                context="level_design",
                entity_id=None,
                prompt_summary=prompt[:200],
                response_summary="",
                latency_ms=latency,
                tokens_used=prompt_tokens,
                success=False,
                error=str(e),
                prompt_tokens=prompt_tokens,
                model=self._model_name,
                temperature=self._temperature,
            ))
            return {}

    def build_evolution_prompt(self, context: Dict[str, Any], depth: int = 1) -> str:
        """Build the evolution prompt for the LLM."""
        previous_levels = context.get("previous_levels", [])
        performance_summary = context.get("performance_summary", "No previous level data.")
        difficulty_adjustment = context.get("difficulty_adjustment", 1.0)
        narrative_continuity = context.get("narrative_continuity", "First level -- no previous narrative.")
        
        # Build history summary
        history_summary = ""
        for rec in previous_levels[-3:]:
            history_summary += f"Level {rec.get('depth', '?')}: {rec.get('theme', rec.get('theme_name', 'Unknown'))}\n"
        
        # Entity block for theme/mood injection
        entity_block = (f"ENTITY THEME: {self._entity_memory.theme}\n"
                        f"ENTITY MOOD: {self._entity_memory.mood}\n")
        
        # Map difficulty to direction
        if difficulty_adjustment >= 1.2:
            direction = "significantly harder"
        elif difficulty_adjustment > 1.0:
            direction = "slightly harder"
        elif difficulty_adjustment <= 0.8:
            direction = "easier"
        else:
            direction = "similar difficulty"
        
        return f"""You are the dungeon master evolving the dungeon.
{entity_block}Previous levels:
{history_summary}
Performance summary: {performance_summary}
Difficulty adjustment: {difficulty_adjustment} ({direction})
Narrative continuity: {narrative_continuity}

Design level {depth} with appropriate difficulty and theme continuity."""
