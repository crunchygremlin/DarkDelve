"""Field-of-view computation and explored-tile tracking for the runtime game."""

import numpy as np
import tcod


class FOVSystem:
    def __init__(self, radius: int = 8):
        self.radius = radius
        self.explored = None

    def compute(self, dungeon_map: np.ndarray, player_x: int, player_y: int) -> np.ndarray:
        # Initialize our explored fog-of-war tracking array if it doesn't exist
        if self.explored is None or self.explored.shape != dungeon_map.shape:
            self.explored = np.zeros(dungeon_map.shape, dtype=bool)

        # DarkDelve dungeon maps are indexed as dungeon_map[x, y].
        # True means blocked/wall, False means walkable/floor. tcod expects
        # transparency arrays in the same [x, y] order, so invert the map directly.
        transparency_array = ~dungeon_map

        # dungeon_map.shape is (num_x, num_y) — first index is x, second is y.
        num_x, num_y = dungeon_map.shape
        safe_x = max(0, min(int(player_x), num_x - 1))
        safe_y = max(0, min(int(player_y), num_y - 1))

        # tcod's pov argument is (row, column) = (x, y) for our array layout.
        fov = tcod.map.compute_fov(
            transparency=transparency_array,
            pov=(safe_x, safe_y),
            radius=self.radius,
            algorithm=tcod.constants.FOV_BASIC
        )

        self.explored |= fov
        return fov
