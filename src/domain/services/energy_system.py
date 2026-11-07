"""Energy-based turn scheduler used by the runtime game loop."""

import random
from typing import Dict, List, Optional

from src.domain.entities.core_entities import Entity


class EnergySystem:
    def __init__(self):
        self.entities: List[Dict] = []  # {entity, energy, speed}
        self.turn_count = 0

    def add_entity(self, entity: Entity, speed: int = None, initial_energy: int = 0):
        if speed is None:
            speed = entity.speed
        self.entities.append({"entity": entity, "energy": initial_energy, "speed": speed})

    def remove_entity(self, entity: Entity):
        self.entities = [e for e in self.entities if e["entity"] is not entity]

    def next_actor(self, skip_entity=None) -> Optional[Entity]:
        actors = [e for e in self.entities if e["energy"] >= 100 and e["entity"].is_alive and e["entity"] is not skip_entity]
        if not actors:
            return None
        # Pick the fastest actor among those eligible.
        # Speed determines turn order: faster actors always go first.
        # When speeds are equal, pick randomly to ensure fairness.
        # Energy is only an eligibility threshold (>= 100 to act).
        # This creates natural speed-based turn frequency:
        # - Player (speed=100) acts every frame (gains 100, spends 100)
        # - Minion (speed=50) acts every 2 frames (gains 50/frame, needs 100)
        max_speed = max(e["speed"] for e in actors)
        top_actors = [e for e in actors if e["speed"] == max_speed]
        actor = random.choice(top_actors)
        actor["energy"] -= 100
        return actor["entity"]

    def tick_energy(self) -> None:
        """Increment energy for all entities once per game tick.

        Energy accumulates without cap. Faster actors build up energy
        faster and get more turns. When an actor is picked, 100 energy
        is deducted. This naturally creates speed-based turn frequency:
        - Player (speed=100): gains 100/frame, acts every frame
        - Minion (speed=50): gains 50/frame, acts every 2 frames
        """
        for e in self.entities:
            e["energy"] += e["speed"]

    def get_player_turn_fraction(self, player: Entity) -> float:
        for e in self.entities:
            if e["entity"] is player:
                return e["energy"] / 100.0
        return 0.0
