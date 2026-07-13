"""Endgame Service for handling the two-branch state machine after final challenge."""

from dataclasses import dataclass
from typing import Dict
from src.domain.value_objects.entity_memory import EntityMemory


@dataclass
class EndgameResult:
    """Result of an endgame choice."""
    choice: str            # "leave" | "free"
    wipe_run: bool = True
    keep_memory: bool = True
    set_hostile: bool = False
    freed: bool = False


class EndgameService:
    """Service for resolving endgame choices."""
    
    @staticmethod
    def resolve_choice(choice: str, mem: EntityMemory) -> EndgameResult:
        """Resolve an endgame choice and update entity memory.
        
        Args:
            choice: "leave" or "free"
            mem: EntityMemory to update
            
        Returns:
            EndgameResult with the outcome
        """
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
        """Return the available endgame options."""
        return {
            "A": "Leave the dungeon and play again (the entity is NOT freed; it remembers).",
            "B": "Free the entity (wipe this run, keep its memory, full fresh start).",
        }