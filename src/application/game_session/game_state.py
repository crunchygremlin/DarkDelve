"""Runtime state for a single DarkDelve run."""

import random
import time
import uuid
from dataclasses import dataclass, field
from typing import Optional, Set

@dataclass
class GameState:
    run_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    seed: int = field(default_factory=lambda: random.randint(0, 2**32-1))
    turn: int = 0
    depth: int = 1
    branch: str = "main"
    kills: int = 0
    gold_found: int = 0
    items_identified: int = 0
    start_time: float = field(default_factory=time.time)
    death_cause: Optional[str] = None
    player_name: str = "Adventurer"
    player_class: str = "warrior"
    flags: Set[str] = field(default_factory=set)
    # Stones siphoned from the Guardian's pool this run (see GuardianLedger).
    stones_taken: int = 0
    
    def calculate_score(self) -> int:
        base = self.depth * 100 + self.kills * 10 + self.gold_found
        time_bonus = max(0, 10000 - int(time.time() - self.start_time))
        return base + time_bonus
    
    def on_death(self, cause: str):
        self.death_cause = cause
