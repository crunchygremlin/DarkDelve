"""Entity Story Telemetry for emitting entity mood/theme/clue/endgame events."""

import json
import os
import time


class EntityStoryTelemetry:
    """Telemetry emitter for entity story events to JSONL and event bus."""
    
    PATH = "playtest/telemetry/entity_story.jsonl"
    
    @classmethod
    def _emit(cls, entry: dict) -> None:
        """Write entry to JSONL file."""
        os.makedirs(os.path.dirname(cls.PATH), exist_ok=True)
        with open(cls.PATH, "a") as f:
            f.write(json.dumps(entry) + "\n")
    
    @classmethod
    def emit_entity_mood(cls, depth: int, mood: str, theme: str) -> None:
        """Emit entity mood event."""
        cls._emit({
            "event_type": "entity_mood",
            "timestamp": time.time(),
            "depth": depth,
            "mood": mood,
            "theme": theme
        })
    
    @classmethod
    def emit_theme_set(cls, theme: str, mood: str, run: int) -> None:
        """Emit theme set event."""
        cls._emit({
            "event_type": "theme_set",
            "timestamp": time.time(),
            "theme": theme,
            "mood": mood,
            "run": run
        })
    
    @classmethod
    def emit_clue_placed(cls, depth: int, kind: str, text: str) -> None:
        """Emit clue placed event."""
        cls._emit({
            "event_type": "clue_placed",
            "timestamp": time.time(),
            "depth": depth,
            "kind": kind,
            "text": text
        })
    
    @classmethod
    def emit_floor_plan(cls, depth: int, strategy: str, tone: str, goal: str,
                        pressure: float) -> None:
        """Emit the validated floor intent chosen before generation."""
        cls._emit({
            "event_type": "floor_plan",
            "timestamp": time.time(),
            "depth": depth,
            "strategy": strategy,
            "tone": tone,
            "goal": goal,
            "pressure": pressure
        })

    @classmethod
    def emit_stone_claimed(cls, depth: int, stones_taken: int) -> None:
        """Emit a siphon-node claim without exposing it as a stat to the player."""
        cls._emit({
            "event_type": "stone_claimed",
            "timestamp": time.time(),
            "depth": depth,
            "stones_taken": stones_taken,
        })

    @classmethod
    def emit_endgame_choice(cls, choice: str, hostile_after: bool, freed: bool) -> None:
        """Emit endgame choice event."""
        cls._emit({
            "event_type": "endgame_choice",
            "timestamp": time.time(),
            "choice": choice,
            "hostile_after": hostile_after,
            "freed": freed
        })