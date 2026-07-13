"""Entity Memory value object for cross-run persistent story memory."""

from dataclasses import dataclass, field
from typing import Dict, List, Optional
from src.domain.value_objects.dm_memory import DMGlobalMemory
import json
import os


@dataclass
class EntityMemory(DMGlobalMemory):
    """Cross-run persistent story memory for the trapped dungeon entity.
    
    Bounded by headroom tokens to prevent context overflow.
    """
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
        """Update mood based on depth and state. Only override if not in a locked terminal mood."""
        if self.hostile:
            self.mood = "insane_hostile"
            return
        if self.freed:
            self.mood = "serene"
            return
        frac = depth / max(1, max_depth)
        if frac >= 0.85:
            self.mood = "hopeful"
        elif frac >= 0.6:
            self.mood = "desperate"
        else:
            self.mood = "cynical"

    def set_theme(self, theme: str, mood: str) -> None:
        """Set the theme and mood for this run."""
        self.theme = theme
        self.mood = mood

    def record_adventurer(self, archetype: str, outcome: str) -> None:
        """Record an adventurer's archetype and outcome."""
        self.adventurers_seen.append({"archetype": archetype, "outcome": outcome})
        if archetype and archetype not in self.player_archetypes:
            self.player_archetypes.append(archetype)
        self.runs_completed += 1
        self.last_run_ending = outcome

    def add_clue(self, text: str) -> None:
        """Add a clue text to the record."""
        if text:
            self.clues_given.append(text)

    # ---- persistence (mirror BehaviorLibrary: single JSON file) ----
    def to_dict(self) -> Dict:
        """Serialize to dictionary for JSON persistence."""
        return {
            "summary": self.summary,
            "max_tokens": self.max_tokens,
            "version": self.version,
            "last_updated_level": self.last_updated_level,
            "mood": self.mood,
            "theme": self.theme,
            "adventurers_seen": self.adventurers_seen,
            "clues_given": self.clues_given,
            "player_archetypes": self.player_archetypes,
            "runs_completed": self.runs_completed,
            "freed": self.freed,
            "hostile": self.hostile,
            "final_challenge_beaten": self.final_challenge_beaten,
            "last_run_ending": self.last_run_ending,
        }

    @classmethod
    def from_dict(cls, d: Dict) -> "EntityMemory":
        """Deserialize from dictionary."""
        m = cls()
        m.summary = d.get("summary", "")
        m.max_tokens = d.get("max_tokens", 8192)
        m.version = d.get("version", 0)
        m.last_updated_level = d.get("last_updated_level", 0)
        m.mood = d.get("mood", "cynical")
        m.theme = d.get("theme", "")
        m.adventurers_seen = d.get("adventurers_seen", [])
        m.clues_given = d.get("clues_given", [])
        m.player_archetypes = d.get("player_archetypes", [])
        m.runs_completed = d.get("runs_completed", 0)
        m.freed = d.get("freed", False)
        m.hostile = d.get("hostile", False)
        m.final_challenge_beaten = d.get("final_challenge_beaten", False)
        m.last_run_ending = d.get("last_run_ending", None)
        return m

    def persist(self, path: str) -> None:
        """Persist to JSON file."""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(self.to_dict(), f, indent=2)

    @classmethod
    def load(cls, path: str) -> "EntityMemory":
        """Load from JSON file, returning fresh instance on missing/corrupt file."""
        if os.path.exists(path):
            try:
                with open(path) as f:
                    return cls.from_dict(json.load(f))
            except (json.JSONDecodeError, FileNotFoundError):
                pass
        return cls()   # fresh memory on first run / corruption