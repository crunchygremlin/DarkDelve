"""Procedural room-and-corridor dungeon generation."""

import random
from typing import List, Tuple

import numpy as np

from src.domain.entities.core_entities import Entity, LevelTheme
from src.domain.services.navigation import tunnel_between


class DungeonGenerator:
    def __init__(self, config: dict):
        self.config = config
        self.dungeon_config = config['dungeon']

    def generate_level(self, depth: int, branch: str = "main", theme: LevelTheme = None) -> Tuple[np.ndarray, List[Entity], Tuple[int, int], Tuple[int, int]]:
        width = self.dungeon_config['width']
        height = self.dungeon_config['height']
        max_rooms = self.dungeon_config['max_rooms']
        room_min = self.dungeon_config['room_min_size']
        room_max = self.dungeon_config['room_max_size']

        # Start with all walls (True), then carve out rooms and corridors
        dungeon_map = np.ones((width, height), dtype=bool, order="F")
        rooms = []
        entities = []
        player_start = (width // 2, height // 2)
        stair_down = None
        stair_up = None

        for r in range(max_rooms):
            w = random.randint(room_min, room_max)
            h = random.randint(room_min, room_max)
            x = random.randint(0, width - w - 1)
            y = random.randint(0, height - h - 1)
            x1, y1, x2, y2 = x, y, x + w, y + h
            center_x = (x1 + x2) // 2
            center_y = (y1 + y2) // 2

            overlap = False
            for rx1, ry1, rx2, ry2, _, _ in rooms:
                if x1 < rx2 and x2 > rx1 and y1 < ry2 and y2 > ry1:
                    overlap = True
                    break
            if overlap:
                continue

            # Carve out the room (set to False = floor)
            # Use x1:x2+1 and y1:y2+1 to ensure the center is always carved
            dungeon_map[x1:x2+1, y1:y2+1] = False

            if len(rooms) == 0:
                player_start = (center_x, center_y)
            else:
                prev_center = (rooms[-1][4], rooms[-1][5])
                for tx, ty in tunnel_between(prev_center, (center_x, center_y)):
                    dungeon_map[tx, ty] = False

            rooms.append((x1, y1, x2, y2, center_x, center_y))

        # Place stairs
        if len(rooms) >= 2:
            stair_room = rooms[-1]
            stair_down = (stair_room[4], stair_room[5])
            stair_up = (rooms[0][4], rooms[0][5])

        return dungeon_map, entities, player_start, stair_down, stair_up, rooms
