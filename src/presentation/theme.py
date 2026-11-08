"""Shared terminal colors and roguelike symbol definitions."""

from typing import Dict

COLORS = {
    'player': (255, 255, 0),
    'wall': (80, 80, 80),
    'floor': (100, 100, 100),
    'door': (150, 100, 50),
    'gold': (255, 215, 0),
    'blood': (200, 0, 0),
    'poison': (0, 200, 0),
    'magic': (150, 100, 255),
    'water': (100, 150, 255),
    'fire': (255, 100, 0),
    'item': (200, 200, 100),
    'enemy_weak': (100, 200, 100),
    'enemy_normal': (100, 150, 200),
    'enemy_tough': (200, 100, 100),
    'enemy_boss': (255, 0, 0),
    'equipment': (150, 150, 150),
    'text': (220, 220, 220),
    'text_dim': (150, 150, 150),
    'hp_high': (0, 255, 0),
    'hp_med': (255, 255, 0),
    'hp_low': (255, 0, 0),
}

ROGUELIKE_SYMBOLS = {
    'floor': {'char': '.', 'color': COLORS['floor'], 'walkable': True},
    'wall': {'char': '#', 'color': COLORS['wall'], 'walkable': False},
    'door': {'char': '+', 'color': COLORS['door'], 'walkable': True},
    'stair_down': {'char': '>', 'color': COLORS['gold'], 'walkable': True},
    'stair_up': {'char': '<', 'color': COLORS['gold'], 'walkable': True},
    'player': {'char': '@', 'color': COLORS['player'], 'walkable': False},
    'weapon': {'char': '/', 'color': COLORS['item']},
    'armor': {'char': '[', 'color': COLORS['equipment']},
    'potion': {'char': '!', 'color': COLORS['poison']},
    'scroll': {'char': '?', 'color': COLORS['magic']},
    'gold': {'char': '$', 'color': COLORS['gold']},
    'food': {'char': ',', 'color': COLORS['item']},
    'enemy_minion': {'char': 'g', 'color': COLORS['enemy_weak']},
    'enemy_soldier': {'char': 's', 'color': COLORS['enemy_normal']},
    'enemy_elite': {'char': 'E', 'color': COLORS['enemy_tough']},
    'enemy_boss': {'char': 'B', 'color': COLORS['enemy_boss']},
}

def get_symbol(symbol_type: str) -> dict:
    return ROGUELIKE_SYMBOLS.get(symbol_type, ROGUELIKE_SYMBOLS['floor'])
