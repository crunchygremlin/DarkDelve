"""Dungeon corridor carving and grid pathfinding for the runtime game."""

import random
from heapq import heappop, heappush
from typing import List, Tuple

import numpy as np

from src.domain.entities.core_entities import Entity
from src.shared.utils.math_utils import heuristic


def tunnel_between(start: Tuple[int, int], end: Tuple[int, int]):
    x1, y1 = start
    x2, y2 = end
    if random.random() < 0.5:
        for x in range(min(x1, x2), max(x1, x2) + 1):
            yield x, y1
        for y in range(min(y1, y2), max(y1, y2) + 1):
            yield x2, y
    else:
        for y in range(min(y1, y2), max(y1, y2) + 1):
            yield x1, y
        for x in range(min(x1, x2), max(x1, x2) + 1):
            yield x, y2


def find_path(start: Tuple[int, int], goal: Tuple[int, int], dungeon_map: np.ndarray, entities: List[Entity]) -> List[Tuple[int, int]]:
    blocked = set()
    for e in entities:
        if e.blocks and e.is_alive:
            blocked.add((e.x, e.y))

    open_set = [(0, start)]
    came_from = {}
    g_score = {start: 0}
    f_score = {start: heuristic(start, goal)}

    while open_set:
        current = heappop(open_set)[1]

        if current == goal:
            path = [current]
            while current in came_from:
                current = came_from[current]
                path.append(current)
            return list(reversed(path))

        for dx, dy in [(0, 1), (1, 0), (0, -1), (-1, 0), (1, 1), (-1, -1), (1, -1), (-1, 1)]:
            neighbor = (current[0] + dx, current[1] + dy)

            if not (0 <= neighbor[0] < dungeon_map.shape[0] and 0 <= neighbor[1] < dungeon_map.shape[1]):
                continue
            if dungeon_map[neighbor[0], neighbor[1]]:  # Wall = blocked, skip
                continue
            if neighbor in blocked and neighbor != goal:
                continue

            tentative_g = g_score[current] + (1.414 if abs(dx) + abs(dy) == 2 else 1)

            if neighbor not in g_score or tentative_g < g_score[neighbor]:
                came_from[neighbor] = current
                g_score[neighbor] = tentative_g
                f = tentative_g + heuristic(neighbor, goal)
                f_score[neighbor] = f
                heappush(open_set, (f, neighbor))

    return [start]
