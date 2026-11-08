"""Translate tcod key events into runtime game actions."""

from typing import List

import numpy as np
import tcod

from src.application.game_session.game_state import GameState
from src.domain.entities.core_entities import Entity

class InputHandler:
    def __init__(self, config: dict):
        self.config = config
    
    def handle_event(self, event: tcod.event.Event, player: Entity, dungeon_map: np.ndarray, entities: List[Entity], state: GameState, game: 'Game') -> bool:
        if isinstance(event, tcod.event.Quit):
            return True  # Quit game

        if isinstance(event, tcod.event.KeyDown):
            key = event.sym

            # When a UI overlay (menu, inventory, character) is showing, the
            # overlay's own event loop owns all key input.  Do not process
            # movement or action keys here or the player will move/act while
            # the overlay is open.
            if game.showing_menu or game.showing_inventory or game.showing_character:
                return False

            # Movement
            dx, dy = 0, 0
            if key == tcod.event.KeySym.W: dy = -1
            elif key == tcod.event.KeySym.S: dy = 1
            elif key == tcod.event.KeySym.A: dx = -1
            elif key == tcod.event.KeySym.D: dx = 1
            elif key == tcod.event.KeySym.UP: dy = -1
            elif key == tcod.event.KeySym.DOWN: dy = 1
            elif key == tcod.event.KeySym.LEFT: dx = -1
            elif key == tcod.event.KeySym.RIGHT: dx = 1
            elif key == tcod.event.KeySym.PERIOD:  # Pickup
                game.pickup_item()
                return False
            elif key == tcod.event.KeySym.COMMA:  # Pickup (alternative)
                game.pickup_item()
                return False
            elif key == tcod.event.KeySym.G:  # Pickup
                game.pickup_item()
                return False
            elif key == tcod.event.KeySym.I:  # Inventory
                game.show_inventory()
                return False
            elif key == tcod.event.KeySym.C:  # Character
                game.show_character()
                return False
            elif key == tcod.event.KeySym.GREATER:  # Stairs down
                game.use_stairs_down()
                return False
            elif key == tcod.event.KeySym.LESS:  # Stairs up
                game.use_stairs_up()
                return False
            elif key == tcod.event.KeySym.ESCAPE:  # Menu
                game.show_menu()
                return False
            elif key in (tcod.event.KeySym.SPACE, tcod.event.KeySym.E):  # Wait
                dx, dy = 0, 0
            else:
                return False
            
            # Execute movement
            if dx != 0 or dy != 0:
                new_x = player.x + dx
                new_y = player.y + dy
                
                # Check for entity at target
                target_entity = None
                for e in entities:
                    if e.is_alive and e.x == new_x and e.y == new_y and e.blocks:
                        target_entity = e
                        break
                
                if target_entity:
                    # Attack
                    game.attack(player, target_entity)
                elif dungeon_map is not None:
                    # Move
                    player.move_to(new_x, new_y, dungeon_map, entities)
            
            return False
        
        return False
