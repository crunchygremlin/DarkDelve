from __future__ import annotations
from dataclasses import dataclass
from typing import List, Tuple, Any, Optional
import random

# Tier comparison is done by .name string to AVOID importing MobTier from darkdelve
# (prevents a circular import: darkdelve imports this module).
GUARD_TIER_NAMES = ("SOLDIER", "ELITE")
MINION_TIER_NAME = "MINION"


@dataclass
class GoblinHomePlacement:
    template_key: str      # roster key (mob name lowercased, spaces->underscores)
    x: int
    y: int
    role: str              # "checkpoint_guard" | "supply"


def _room_index_containing(pos: Tuple[int, int], rooms: List[Tuple]) -> Optional[int]:
    x, y = pos
    for idx, (x1, y1, x2, y2, cx, cy) in enumerate(rooms):
        if x1 <= x <= x2 and y1 <= y <= y2:
            return idx
    return None


def _adjacent_in_room(pos: Tuple[int, int], rooms: List[Tuple]) -> Tuple[int, int]:
    x, y = pos
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        nx, ny = x + dx, y + dy
        if _room_index_containing((nx, ny), rooms) is not None:
            return (nx, ny)
    return pos  # fallback: anchor on the stair itself


def plan_goblin_home_layout(
    rooms: List[Tuple],
    stair_up: Tuple[int, int],
    stair_down: Tuple[int, int],
    roster: Any,
    rng: random.Random = random,
) -> List[GoblinHomePlacement]:
    """Return an explicit placement plan for a goblin-home level.

    - 2 checkpoint guards adjacent to EACH stair (up & down).
    - 1 supply/domestic mob at the center of every OTHER room.
    Positions are INTENDED anchors; Game._spawn_monster_near() snaps them to a
    free floor tile at spawn time.
    """
    guard_keys = [k for k, t in roster.mobs.items() if t.tier.name in GUARD_TIER_NAMES]
    minion_keys = [k for k, t in roster.mobs.items() if t.tier.name == MINION_TIER_NAME]
    if not guard_keys:
        guard_keys = list(roster.mobs.keys())
    if not minion_keys:
        minion_keys = list(roster.mobs.keys())

    stair_room_idxs = {
        i for i in (_room_index_containing(stair_up, rooms),
                    _room_index_containing(stair_down, rooms))
        if i is not None
    }

    placements: List[GoblinHomePlacement] = []
    # Checkpoint guards by the stairs.
    for stair in (stair_up, stair_down):
        for _ in range(2):
            ax, ay = _adjacent_in_room(stair, rooms)
            placements.append(GoblinHomePlacement(
                template_key=rng.choice(guard_keys), x=ax, y=ay, role="checkpoint_guard"))

    # Supply / domestic mobs in the remaining rooms.
    for idx, (x1, y1, x2, y2, cx, cy) in enumerate(rooms):
        if idx in stair_room_idxs:
            continue
        placements.append(GoblinHomePlacement(
            template_key=rng.choice(minion_keys), x=cx, y=cy, role="supply"))
    return placements
