"""Versioned save/load format for the runtime game."""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from src.application.game_session.game_state import GameState
from src.domain.entities.core_entities import Entity, Inventory, Item
from src.domain.services.energy_system import EnergySystem

class SaveSystem:
    SAVE_VERSION = "v2"
    
    def __init__(self, path: Path):
        self.path = path
        self.path.mkdir(parents=True, exist_ok=True)
    
    def save(self, state: GameState, player: Entity, dungeon_map: np.ndarray,
             entities: List[Entity], energy_system: EnergySystem, *,
             dm_context: Optional[Dict[str, Any]] = None,
             explored: Optional[np.ndarray] = None,
             theme: Optional[Any] = None):
        save_data = {
            "version": self.SAVE_VERSION,
            "state": {
                "run_id": state.run_id,
                "seed": state.seed,
                "turn": state.turn,
                "depth": state.depth,
                "branch": state.branch,
                "kills": state.kills,
                "gold_found": state.gold_found,
                "items_identified": state.items_identified,
                "start_time": state.start_time,
                "death_cause": state.death_cause,
                "player_name": state.player_name,
                "player_class": state.player_class,
                "flags": list(state.flags),
                # The Guardian's ledger survives the save: pressure is per-run.
                "stones_taken": int(getattr(state, "stones_taken", 0) or 0),
            },
            "player": {
                "x": player.x, "y": player.y,
                "hp": player.hp, "max_hp": player.max_hp,
                "power": player.power, "defense": player.defense,
                "speed": player.speed, "level": player.level,
                "home_position": list(getattr(player, "home_position", (0, 0))),
                "char": getattr(player, "char", "@"),
                "color": list(getattr(player, "color", (255, 255, 255))),
                "blocks": getattr(player, "blocks", True),
                "intel_tier": getattr(player, "intel_tier", 3),
                "is_commander": getattr(player, "is_commander", False),
                "xp": player.xp, "xp_to_next": player.xp_to_next,
                "skill_points": player.skill_points,
                "known_skills": player.known_skills,
                "nutrition": player.nutrition,
                "max_nutrition": player.max_nutrition,
                "gold": player.gold,
                "kill_count": player.kill_count,
                "stats": player.stats,
                "effects": player.effects,
                "identified_types": list(player.identified_types),
                "flags": list(getattr(player, "flags", set())),
                "inventory": self._serialize_inventory(player.inventory),
            },
            # The DM's per-floor scorecard is part of the run, not a cache.
            "dm_context": dm_context or {},
            "explored": explored.tolist() if explored is not None else None,
            "theme": self._serialize_theme(theme),
        }
        
        # P4 FIX: Serialize Fuzion fields
        if hasattr(player, 'characteristics') and player.characteristics is not None:
            save_data["player"]["characteristics"] = player.characteristics.to_dict()
        if hasattr(player, 'derived') and player.derived is not None:
            save_data["player"]["derived"] = {
                "stun": player.derived.stun,
                "hits": player.derived.hits,
                "sd": player.derived.sd,
                "rec": player.derived.rec,
                "run": player.derived.run,
                "sprint": player.derived.sprint,
                "leap": player.derived.leap,
                "ed": player.derived.ed,
                "end": player.derived.end,
                "spd": player.derived.spd,
                "res": player.derived.res,
                "hum": player.derived.hum,
            }
        if hasattr(player, 'skill_set') and player.skill_set is not None:
            save_data["player"]["skill_set"] = player.skill_set.as_dict()
        
        save_data["dungeon_map"] = dungeon_map.tolist()
        save_data["entities"] = [self._serialize_entity(e) for e in entities if e is not player]
        save_data["energy_system"] = [
            {"id": getattr(e["entity"], "id", None),
             "energy": e["energy"], "speed": e["speed"]}
            for e in energy_system.entities
        ]
        
        save_file = self.path / f"save_{state.run_id}.json"
        with open(save_file, 'w') as f:
            json.dump(save_data, f)

    def _serialize_theme(self, theme: Optional[Any]) -> Optional[Dict[str, Any]]:
        if theme is None:
            return None
        fields = (
            "name", "difficulty", "description", "room_count",
            "trap_density", "treasure_density", "ambient_description",
            "tile_set", "monster_theme", "loot_theme", "hazards", "boss",
        )
        return {field: getattr(theme, field, None) for field in fields}
    
    def _serialize_inventory(self, inv: Inventory) -> Dict:
        return {
            "max_weight": inv.max_weight,
            "items": [self._serialize_item(item) for item in inv.items],
            "equipment": {slot.value: self._serialize_item(item) if item else None for slot, item in inv.equipment.items()},
        }
    
    def _serialize_item(self, item: Item) -> Dict:
        return {
            "id": item.id, "name": item.name, "item_type": item.item_type.value,
            "symbol": item.symbol, "weight": item.weight, "value": item.value,
            "damage_bonus": item.damage_bonus, "defense_bonus": item.defense_bonus,
            "to_hit_bonus": item.to_hit_bonus, "encumbrance": item.encumbrance,
            "special_effect": item.special_effect, "effect_strength": item.effect_strength,
            "description": item.description, "equipped": item.equipped,
            "equipped_slot": item.equipped_slot.value if item.equipped_slot else None,
            "identified": item.identified, "appearance": item.appearance,
            "effects": dict(item.effects or {}),
            "dc": item.dc, "kd": item.kd, "sd": item.sd, "ed": item.ed,
            "required_skill": item.required_skill,
        }
    
    def _serialize_entity(self, entity: Entity) -> Dict:
        item = getattr(entity, "item", None)
        return {
            "id": getattr(entity, "id", None),
            "x": entity.x, "y": entity.y, "char": entity.char,
            "color": list(entity.color), "name": entity.name, "blocks": entity.blocks,
            "hp": entity.hp, "max_hp": entity.max_hp, "power": entity.power,
            "defense": entity.defense, "speed": entity.speed,
            "intel_tier": entity.intel_tier, "is_commander": entity.is_commander,
            "home_position": list(entity.home_position), "effects": entity.effects,
            "item": self._serialize_item(item) if item is not None else None,
            "is_clue": getattr(entity, "is_clue", False),
            "note_text": getattr(entity, "note_text", ""),
            "is_final_challenge": getattr(entity, "is_final_challenge", False),
            "is_stone": getattr(entity, "is_stone", False),
            "stone_depth": getattr(entity, "stone_depth", 0),
            "is_milestone": getattr(entity, "is_milestone", False),
            "milestone_depth": getattr(entity, "milestone_depth", 0),
        }
    
    def load(self, run_id: str) -> Optional[Dict]:
        save_file = self.path / f"save_{run_id}.json"
        if save_file.exists():
            with open(save_file) as f:
                data = json.load(f)
            # P4 FIX: Migrate v1 saves to v2
            if data.get("version") == "v1":
                data = self.migrate_v1_to_v2(data)
            return data
        return None

    def latest_run_id(self) -> Optional[str]:
        """The most recently written run, or None when there are no saves."""
        saves = sorted(
            self.path.glob("save_*.json"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        if not saves:
            return None
        return saves[0].stem[len("save_"):]
    
    def migrate_v1_to_v2(self, state: Dict) -> Dict:
        """Migrate v1 save format to v2 with Fuzion fields."""
        player_data = state.get("player", {})
        # Add characteristics if missing
        if "characteristics" not in player_data:
            from src.domain.value_objects.fuzion_stats import PrimaryCharacteristics, DerivedCharacteristics, SkillSet
            player_data["characteristics"] = PrimaryCharacteristics().to_dict()
            player_data["derived"] = DerivedCharacteristics.from_primary(PrimaryCharacteristics()).to_dict()
            player_data["skill_set"] = SkillSet.everyman().as_dict()
        state["player"] = player_data
        state["version"] = "v2"
        return state
    
    def delete(self, run_id: str):
        save_file = self.path / f"save_{run_id}.json"
        if save_file.exists():
            save_file.unlink()
