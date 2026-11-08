"""Small runtime systems owned by the game session."""

from typing import Set

from src.domain.entities.core_entities import Entity, Item


def clamp(value: int, min_val: int, max_val: int) -> int:
    return max(min_val, min(value, max_val))

class IdentificationSystem:
    def __init__(self):
        self.identified_types: Set[str] = set()
    
    def identify_type(self, type_id: str):
        self.identified_types.add(type_id)
    
    def identify_item(self, item: Item):
        item.identified = True
        self.identify_type(item.id)
    
    def get_display_name(self, item: Item) -> str:
        if item.identified or item.id in self.identified_types:
            return f"{item.name}{item.get_stat_string()}"
        return item.appearance or f"unidentified {item.item_type.value}"

class SurvivalSystem:
    def __init__(self, config: dict):
        self.config = config['gameplay']
    
    def tick(self, player: Entity):
        player.nutrition -= self.config.get('base_nutrition_per_turn', 1)
        player.nutrition = clamp(player.nutrition, 0, self.config.get('max_nutrition', 2000))
        
        if player.nutrition <= 0:
            player.hp -= 1
        elif player.nutrition <= self.config.get('starving_threshold', 200):
            player.apply_effect("starving", 10)
    
    def eat(self, player: Entity, food_value: int):
        player.nutrition = clamp(player.nutrition + food_value, 0, self.config.get('max_nutrition', 2000))
