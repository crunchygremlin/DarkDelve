"""HUD and map rendering for the runtime game."""

from typing import List

import numpy as np

from src.application.services.commander_llm import get_llm_metrics
from src.domain.entities.core_entities import Entity
from src.presentation.theme import COLORS

class UI:
    def __init__(self, renderer, config: dict):
        self.renderer = renderer
        self.config = config
        self.display_config = config['display']
        self.map_width = config['dungeon']['width']
        self.map_height = config['dungeon']['height']
        self.console_width = self.display_config.get("width", self.display_config.get("screen_width", self.map_width))
        self.console_height = self.display_config.get("height", self.display_config.get("screen_height", self.map_height))
        # UI area starts at the bottom of the map area, but must fit within console_height
        # Reserve 8 rows for UI: status bar, help text, 3 combat message lines, 3 combat log
        # Layout:
        #   ui_y + 0: status bar (HP, AC, Level, Depth, Turn, Gold, Nutrition)
        #   ui_y + 1: help text
        #   ui_y + 2: Player Actions message line
        #   ui_y + 3: Actions Against Player message line
        #   ui_y + 4: Observable/Ambient message line
        #   ui_y + 5: Combat log line 1
        #   ui_y + 6: Combat log line 2
        #   ui_y + 7: Combat log line 3
        if self.console_height > self.map_height + 8:
            self.ui_y = self.map_height + 1
        else:
            # Ensure UI fits within console_height - reserve 8 rows for UI elements
            self.ui_y = max(0, self.console_height - 8)
        # Ensure ui_y is at least map_height to keep UI below map area
        self.ui_y = max(self.ui_y, self.map_height)
        # Camera offset for viewport - centers on player
        self.camera_x = 0
        self.camera_y = 0
    
    def _render_text(self, x: int, y: int, text: str, color):
        """Render text character by character to avoid tile rendering issues"""
        for i, char in enumerate(text):
            self.renderer.print(x + i, y, char, color)
    
    def update_camera(self, player_x: int, player_y: int, dungeon_map: np.ndarray):
        """Update camera to center on player position."""
        # Center the camera on the player
        self.camera_x = player_x - self.console_width // 2
        self.camera_y = player_y - self.console_height // 2
        
        # Clamp camera to map bounds
        self.camera_x = max(0, min(self.camera_x, dungeon_map.shape[0] - self.console_width))
        self.camera_y = max(0, min(self.camera_y, dungeon_map.shape[1] - self.console_height))
    
    def render_dungeon(self, dungeon_map: np.ndarray, fov: np.ndarray, explored: np.ndarray, player=None):
        # DarkDelve's generated maps are indexed as dungeon_map[x, y].
        width, height = dungeon_map.shape
        
        # Update camera to center on player if player is provided
        if player is not None:
            self.update_camera(player.x, player.y, dungeon_map)
        
        for y in range(height):
            for x in range(width):
                # Apply camera offset to get screen coordinates
                screen_x = x - self.camera_x
                screen_y = y - self.camera_y
                
                # Only render if within console bounds
                if screen_x < 0 or screen_x >= self.console_width:
                    continue
                if screen_y < 0 or screen_y >= self.console_height:
                    continue
                    
                # Keep rendering safe if a caller passes differently shaped arrays.
                if y >= fov.shape[1] or x >= fov.shape[0]:
                    continue
                if y >= explored.shape[1] or x >= explored.shape[0]:
                    continue
                    
                # Skip stair positions — they are rendered separately
                if hasattr(self, 'stair_down_pos') and self.stair_down_pos and x == self.stair_down_pos[0] and y == self.stair_down_pos[1]:
                    continue
                if hasattr(self, 'stair_up_pos') and self.stair_up_pos and x == self.stair_up_pos[0] and y == self.stair_up_pos[1]:
                    continue
                
                # Use explicit bool conversion to avoid NumPy array truth ambiguity
                if bool(fov[x, y]):
                    if dungeon_map[x, y]:  # True = wall
                        self.renderer.print(screen_x, screen_y, "#", COLORS['wall'])
                    else:  # False = floor
                        self.renderer.print(screen_x, screen_y, ".", COLORS['floor'])
                elif bool(explored[x, y]):
                    if dungeon_map[x, y]:  # True = wall
                        self.renderer.print(screen_x, screen_y, "#", (30, 30, 30))
                    else:  # False = floor
                        self.renderer.print(screen_x, screen_y, ".", (50, 50, 50))
    
    def render_stairs(self, dungeon_map: np.ndarray, fov: np.ndarray, explored: np.ndarray, player=None,
                      stair_down_pos=None, stair_up_pos=None):
        """Render stairs - only visible when in FOV or explored."""
        width, height = dungeon_map.shape
        
        # Update camera to center on player if player is provided
        if player is not None:
            self.update_camera(player.x, player.y, dungeon_map)
        
        # Render stairs - only visible when in FOV or explored
        if stair_down_pos:
            sx, sy = stair_down_pos
            if 0 <= sx < width and 0 <= sy < height:
                # Check if stairs are in FOV or explored
                in_fov = bool(fov[sx, sy]) if fov is not None and sx < fov.shape[0] and sy < fov.shape[1] else False
                is_explored = bool(explored[sx, sy]) if explored is not None and sx < explored.shape[0] and sy < explored.shape[1] else False
                
                if in_fov or is_explored:
                    screen_x = sx - self.camera_x
                    screen_y = sy - self.camera_y
                    if 0 <= screen_x < self.console_width and 0 <= screen_y < self.console_height:
                        self.renderer.print(screen_x, screen_y, ">", COLORS['gold'])
        
        if stair_up_pos:
            sx, sy = stair_up_pos
            if 0 <= sx < width and 0 <= sy < height:
                # Check if stairs are in FOV or explored
                in_fov = bool(fov[sx, sy]) if fov is not None and sx < fov.shape[0] and sy < fov.shape[1] else False
                is_explored = bool(explored[sx, sy]) if explored is not None and sx < explored.shape[0] and sy < explored.shape[1] else False
                
                if in_fov or is_explored:
                    screen_x = sx - self.camera_x
                    screen_y = sy - self.camera_y
                    if 0 <= screen_x < self.console_width and 0 <= screen_y < self.console_height:
                        self.renderer.print(screen_x, screen_y, "<", COLORS['gold'])
    
    def render_entities(self, entities: List[Entity], fov: np.ndarray, player=None):
        # DarkDelve's FOV arrays are indexed as fov[x, y].
        height, width = fov.shape[1], fov.shape[0]
        player_x = getattr(player, "x", None)
        player_y = getattr(player, "y", None)
        visible_entities: List[Entity] = []
        player_entity = None

        for entity in entities:
            if 0 <= entity.x < width and 0 <= entity.y < height:
                # Skip dead entities — they should not be rendered.
                if hasattr(entity, 'is_alive') and not entity.is_alive:
                    continue
                # Only render entities in field of view, the player, or entities sharing the player's tile.
                at_player_position = (
                    player is not None
                    and player_x is not None
                    and player_y is not None
                    and entity.x == player_x
                    and entity.y == player_y
                )
                # Explicit bool conversion for NumPy array element
                if bool(fov[entity.x, entity.y]) or entity is player or at_player_position:
                    if entity is player:
                        player_entity = entity
                    else:
                        visible_entities.append(entity)

        if player_entity is None and player is not None:
            render_player_x = getattr(player, "x", None)
            render_player_y = getattr(player, "y", None)
            if render_player_x is not None and render_player_y is not None and 0 <= render_player_x < width and 0 <= render_player_y < height:
                player_entity = player

        for entity in visible_entities:
            # Apply camera offset to get screen coordinates
            screen_x = entity.x - self.camera_x
            screen_y = entity.y - self.camera_y
            # Only render if within console bounds
            if 0 <= screen_x < self.console_width and 0 <= screen_y < self.console_height:
                self.renderer.print(screen_x, screen_y, entity.char, entity.color)
        if player_entity is not None:
            # Apply camera offset for player
            screen_x = player_entity.x - self.camera_x
            screen_y = player_entity.y - self.camera_y
            if 0 <= screen_x < self.console_width and 0 <= screen_y < self.console_height:
                self.renderer.print(screen_x, screen_y, player_entity.char, player_entity.color)
    
    def render_combat_log(self, combat_log):
        events = getattr(combat_log, "events", [])
        if events:
            recent = combat_log.get_recent(3)
            for i, event in enumerate(recent):
                # Render combat log at ui_y + 5, 6, 7 (below the 3 message lines)
                self._render_text(0, self.ui_y + 5 + i, f"  {event}"[:self.console_width], COLORS['text'])

    def render_combat_messages(self, game):
        """
        Render three categorized combat message lines.
        
        Reads from game.combat_message_log which is a dict with keys:
          - "player_actions": list of str (most recent last)
          - "against_player": list of str (most recent last)
          - "observable": list of str (most recent last)
        
        Each line shows the most recent message in its category.
        If no message exists, show an empty line.
        """
        combat_msgs = getattr(game, "combat_message_log", None)
        if combat_msgs is None:
            # Fallback: render nothing if attribute doesn't exist
            return
        
        # Line 1: Player Actions (ui_y + 2) - yellow/bright color
        player_actions = combat_msgs.get("player_actions", [])
        if player_actions:
            msg = player_actions[-1]
            prefix = "[YOU] "
            self._render_text(0, self.ui_y + 2, (prefix + msg)[:self.console_width], COLORS['hp_high'])
        else:
            self._render_text(0, self.ui_y + 2, "[YOU] "[:self.console_width], COLORS['text_dim'])
        
        # Line 2: Actions Against Player (ui_y + 3) - red color
        against_player = combat_msgs.get("against_player", [])
        if against_player:
            msg = against_player[-1]
            prefix = "[ATK] "
            self._render_text(0, self.ui_y + 3, (prefix + msg)[:self.console_width], COLORS['hp_low'])
        else:
            self._render_text(0, self.ui_y + 3, "[ATK] "[:self.console_width], COLORS['text_dim'])
        
        # Line 3: Observable/Ambient (ui_y + 4) - dim color
        observable = combat_msgs.get("observable", [])
        if observable:
            msg = observable[-1]
            prefix = "[OBS] "
            self._render_text(0, self.ui_y + 4, (prefix + msg)[:self.console_width], COLORS['text'])
        else:
            self._render_text(0, self.ui_y + 4, "[OBS] "[:self.console_width], COLORS['text_dim'])

    def render_ui(self, player, state, combat_log, turn, game=None):
        metrics = get_llm_metrics()
        hp = getattr(player, "hp", "?")
        max_hp = getattr(player, "max_hp", "?")
        level = getattr(player, "level", "?")
        depth = getattr(state, "depth", "?")
        try:
            armor_class = player.armor_class
        except AttributeError:
            armor_class = getattr(player, "armor_class", "?")
        status = (
            f"HP {hp}/{max_hp}  AC {armor_class}  "
            f"Level {level}  Depth {depth}  Turn {turn}  "
            f"Gold {getattr(player, 'gold', 0)}  Nutrition {getattr(player, 'nutrition', 0)}/{getattr(player, 'max_nutrition', 0)}"
        )
        self._render_text(0, self.ui_y, status[:self.console_width], COLORS['text'])
        self._render_text(0, self.ui_y + 1, "WASD=Move  E=Wait  I=Inv  C=Char  ,=Pickup  >=Down  <=Up  ESC=Menu", COLORS['text_dim'])
        # Stair indicator: show when player is standing on a stair tile
        if game is not None:
            stair_down = getattr(game, 'stair_down_pos', None)
            stair_up = getattr(game, 'stair_up_pos', None)
            px, py = getattr(player, 'x', None), getattr(player, 'y', None)
            on_down = stair_down and px == stair_down[0] and py == stair_down[1]
            on_up = stair_up and px == stair_up[0] and py == stair_up[1]
            if on_down:
                self._render_text(0, self.ui_y + 5, "YOU ARE ON STAIRS DOWN - press > to descend", COLORS['gold'])
            elif on_up:
                self._render_text(0, self.ui_y + 5, "YOU ARE ON STAIRS UP - press < to ascend", COLORS['gold'])

        # MAPINFO: expose player/stairs world coordinates to LLM playtesters
        # (console frames only show the viewport, so off-screen stairs are invisible).
        if game is not None:
            px, py = getattr(player, "x", None), getattr(player, "y", None)
            stair_down = getattr(game, "stair_down_pos", None)
            stair_up = getattr(game, "stair_up_pos", None)
            if px is not None and py is not None:
                down = f"({stair_down[0]},{stair_down[1]})" if stair_down else "?"
                up = f"({stair_up[0]},{stair_up[1]})" if stair_up else "?"
                info = f"MAPINFO player=({px},{py}) stairs_down={down} stairs_up={up}"
                self._render_text(0, self.ui_y + 1, info[:self.console_width], COLORS["text_dim"])

        if game is not None:
            self.render_combat_messages(game)

        # Combat log at ui_y + 5, 6, 7
        self.render_combat_log(combat_log)
        
        # LLM activity feed (if DM enabled)
        if game is not None and getattr(game, 'dm_enabled', False) and getattr(game, 'llm_logger', None):
            recent = game.llm_logger.get_recent_entries(3)
            for i, entry in enumerate(recent):
                status = "OK" if entry.success else "FAIL"
                self._render_text(0, self.console_height - 4 + i,
                    f"DM T{entry.turn_number} {entry.call_type} {entry.latency_ms:.0f}ms {status}",
                    COLORS['gold'])
