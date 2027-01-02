#!/usr/bin/env python3
"""Record a full DarkDelve run as replay JSON for the HTML visualizer.

The recorder hooks the live ``Game`` (no game code is changed):
  * ``add_message``      -> per-turn messages (filtered)
  * ``pickup_item``      -> items / gold / clues picked up
  * ``on_kill``          -> player kills and XP
  * ``_claim_milestone`` / ``_claim_stone`` -> special pickups
  * ``_generate_dungeon_map`` -> room rectangles per depth
  * ``Floor1Generator``  -> floor 1 dens and side rooms (patched around init)

Each frame holds the player position and stats, newly explored tiles, visible
entities and important messages. Levels hold the map, theme, floor plan, rooms
and special rooms (with discovered/entered turns).
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

SCHEMA_VERSION = "darkdelve-replay-v1"

_DEN_LABELS = {
    "giant_spider": "Giant Spider Den",
    "spider_queen": "Spider Queen's Lair",
    "dungeon_guard": "Guard Post",
    "cave_rat": "Monster Den",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _raw_item_field(item, key: str) -> str:
    """Read a value from item.* or item.effects (procedural items put stats there)."""
    effects = getattr(item, "effects", None) or {}
    if key in effects:
        return effects[key]
    return getattr(item, key, None)


def _item_dict(item) -> dict:
    try:
        item_type = item.item_type.value
    except Exception:
        item_type = str(getattr(item, "item_type", ""))

    def as_int(value) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    return {
        "id": str(getattr(item, "id", "")),
        "name": str(getattr(item, "name", "")),
        "type": str(item_type),
        "symbol": str(getattr(item, "symbol", "")),
        "weight": as_int(getattr(item, "weight", 0)),
        "value": as_int(_raw_item_field(item, "value")),
        "damage_bonus": as_int(_raw_item_field(item, "damage_bonus")),
        "defense_bonus": as_int(_raw_item_field(item, "defense_bonus")),
        "to_hit_bonus": as_int(_raw_item_field(item, "to_hit_bonus")),
        "special_effect": str(getattr(item, "special_effect", None) or ""),
        "effect_strength": as_int(getattr(item, "effect_strength", 0)),
        "description": str(getattr(item, "description", "") or ""),
    }


def _is_gold_item(item) -> bool:
    name = (getattr(item, "name", "") or "").lower()
    return "gold" in name or str(getattr(item, "id", "")).startswith("gold_")


def _entity_kind(entity):
    """Replay glyph class, or None for entities the map should not draw."""
    if getattr(entity, "is_final_challenge", False):
        return "final"
    if getattr(entity, "is_stone", False):
        return "stone"
    if getattr(entity, "is_milestone", False):
        return "milestone"
    if getattr(entity, "is_adventurer", False):
        return "adventurer"
    if getattr(entity, "is_adventurer_chaser", False):
        return "chaser"
    if getattr(entity, "is_clue", False):
        return "clue"
    if getattr(entity, "is_corpse", False):
        return "corpse"
    if getattr(entity, "item", None) is not None:
        return "gold" if _is_gold_item(entity.item) else "item"
    if not getattr(entity, "is_alive", True):
        return None
    if getattr(entity, "is_room_guard", False):
        return "guard"
    if getattr(entity, "is_commander", False):
        return "boss"
    if getattr(entity, "blocks", False):
        return "monster"
    return "other"


def _special_tags(entity) -> list[tuple[str, str, str]]:
    """Return (kind, label, detail) tags for one entity (non-floor1 levels)."""
    tags: list[tuple[str, str, str]] = []
    name = str(getattr(entity, "name", "") or "")
    if getattr(entity, "is_final_challenge", False):
        tags.append(("final_challenge", "Warden Chamber", name or "The Warden of the Abyss"))
    if getattr(entity, "is_room_guard", False):
        tags.append(("guarded_cache", "Guarded Cache Room", "Room guards and a cache of supplies"))
    if getattr(entity, "is_stone", False):
        tags.append(("siphon_den", "Siphon Node Den", name or "Siphon node"))
    if getattr(entity, "is_adventurer", False):
        tags.append(("adventurer", "Fleeing Adventurer", f"{name or 'Adventurer'} — crying for help"))
    if getattr(entity, "is_milestone", False):
        tags.append(("milestone", "Milestone Marker", name or "Milestone marker"))
    if getattr(entity, "is_commander", False) and not getattr(entity, "is_final_challenge", False):
        tags.append(("boss", "Boss Lair", name or "Boss"))
    return tags


def _filter_messages(texts) -> list[str]:
    out: list[str] = []
    for text in texts:
        s = str(text).strip()
        if not s:
            continue
        if s.startswith("Warning: Could not start Ollama"):
            continue
        if s.startswith("Warning: Could not ensure model"):
            continue
        if "[d10:" in s:
            continue
        if s.startswith("Gained ") and s.endswith(" XP."):
            continue
        if " barks:" in s:
            continue
        out.append(s)
    return out


class ReplayRecorder:
    """Attach to one live Game and record every turn into a replay dict."""

    def __init__(self, game, run_name: str, seed: int, dm_llm: bool,
                 flags: dict | None = None, dials: dict | None = None,
                 floor1_data=None, floor1_rooms=None):
        self.game = game
        self.run_name = run_name
        self.seed = int(seed)
        self.dm_llm = bool(dm_llm)
        self.flags = dict(flags or {})
        self.dials = dict(dials or {})
        self.floor1_data = floor1_data
        self.floor1_rooms = [dict(r) for r in (floor1_rooms or [])]
        self.rooms_by_depth: dict[int, list] = {}
        self.levels: dict[int, dict] = {}
        self.turns: list[dict] = []
        self.items_picked: list[dict] = []
        self.gold_picked: list[dict] = []
        self.special_pickups: list[dict] = []
        self.kills: list[dict] = []
        self.level_ups: list[dict] = []
        self.descents: list[dict] = []
        self.pending_messages: list[str] = list(getattr(game, "message_log", None) or [])
        self.current_depth = int(game.state.depth)
        self._last_explored: set[tuple[int, int]] | None = None
        self._last_level: int | None = None
        self._install_hooks()

    # ------------------------------------------------------------------ hooks
    def _install_hooks(self) -> None:
        game = self.game
        recorder = self

        orig_add = game.add_message

        def hooked_add(msg, _orig=orig_add, _rec=recorder):
            _rec.pending_messages.append(str(msg))
            return _orig(msg)

        game.add_message = hooked_add

        orig_pickup = game.pickup_item

        def hooked_pickup(_orig=orig_pickup, _rec=recorder):
            return _rec._wrap_pickup(_orig)

        game.pickup_item = hooked_pickup

        orig_on_kill = game.on_kill

        def hooked_on_kill(killer, victim, _orig=orig_on_kill, _rec=recorder):
            return _rec._wrap_on_kill(_orig, killer, victim)

        game.on_kill = hooked_on_kill

        orig_milestone = game._claim_milestone

        def hooked_milestone(entity, _orig=orig_milestone, _rec=recorder):
            result = _orig(entity)
            _rec.special_pickups.append({
                "turn": int(game.turn),
                "depth": int(game.state.depth),
                "kind": "milestone",
                "label": f"Milestone: {getattr(entity, 'name', 'Milestone')}",
                "detail": "You reach the marker. You are healed and fed; the way down feels shorter now.",
            })
            return result

        game._claim_milestone = hooked_milestone

        orig_stone = game._claim_stone

        def hooked_stone(entity, _orig=orig_stone, _rec=recorder):
            result = _orig(entity)
            detail = "Siphon node claimed."
            try:
                detail = f"You prise the {game.story.stone.name} free. {game.story.stone.claim_text}"
            except Exception:
                pass
            _rec.special_pickups.append({
                "turn": int(game.turn),
                "depth": int(game.state.depth),
                "kind": "stone",
                "label": f"Siphon Node: {getattr(entity, 'name', 'Siphon node')}",
                "detail": detail.strip(),
            })
            return result

        game._claim_stone = hooked_stone

        orig_map = game._generate_dungeon_map

        def hooked_map(depth, branch, _orig=orig_map, _rec=recorder):
            result = _orig(depth, branch)
            try:
                rooms = result[5]
                _rec.rooms_by_depth[int(depth)] = [
                    [int(v) for v in room[:6]] for room in rooms
                ]
            except Exception:
                pass
            return result

        game._generate_dungeon_map = hooked_map

    def _wrap_on_kill(self, orig, killer, victim):
        game = self.game
        result = orig(killer, victim)
        if killer is game.player:
            self.kills.append({
                "turn": int(game.turn),
                "depth": int(game.state.depth),
                "name": str(getattr(victim, "name", "Unknown")),
                "xp": int((getattr(victim, "max_hp", 0) or 0)
                          + 2 * (getattr(victim, "power", 0) or 0)),
            })
        return result

    def _wrap_pickup(self, orig):
        game = self.game
        player = game.player
        depth = int(game.state.depth)
        turn = int(game.turn)
        x, y = int(player.x), int(player.y)
        inv_before = {id(item) for item in player.inventory.items}
        gold_before = int(player.gold)
        here = [e for e in game.entities if e is not player and e.x == x and e.y == y]
        was_corpse = any(getattr(e, "is_corpse", False) for e in here)
        result = orig()
        new_items = [item for item in player.inventory.items if id(item) not in inv_before]
        for item in new_items:
            rec = _item_dict(item)
            rec.update({
                "turn": turn,
                "depth": depth,
                "x": x,
                "y": y,
                "source": "corpse" if was_corpse else "floor",
            })
            self.items_picked.append(rec)
        gold_gain = int(player.gold) - gold_before
        if gold_gain > 0:
            self.gold_picked.append({
                "turn": turn, "depth": depth, "x": x, "y": y, "amount": gold_gain,
            })
        if not new_items and gold_gain <= 0:
            for e in here:
                if not any(e is o for o in game.entities) and getattr(e, "is_clue", False):
                    self.special_pickups.append({
                        "turn": turn,
                        "depth": depth,
                        "kind": "clue",
                        "label": "Clue note",
                        "detail": str(getattr(e, "note_text", "") or getattr(e, "name", "")).strip(),
                    })
        return result

    # ------------------------------------------------------------------ levels
    def _build_floor1_specials(self) -> list[dict]:
        try:
            from src.application.services.floor1_spawner import DEN_TYPE_REMAP
        except Exception:
            DEN_TYPE_REMAP = {}
        dens = list(getattr(self.floor1_data, "dens", None) or [])
        specials: list[dict] = []
        for index, den in enumerate(dens):
            if index >= len(self.floor1_rooms):
                break
            room = self.floor1_rooms[index]
            x1 = int(room.get("x", 0))
            y1 = int(room.get("y", 0))
            x2 = x1 + int(room.get("w", 1)) - 1
            y2 = y1 + int(room.get("h", 1)) - 1
            center = room.get("center") or ((x1 + x2) // 2, (y1 + y2) // 2)
            ctype = getattr(den, "creature_type", "monster")
            ctype = DEN_TYPE_REMAP.get(ctype, ctype)
            label = _DEN_LABELS.get(ctype, "Monster Den")
            count = int(getattr(den, "count", 0) or 0)
            pretty = str(ctype).replace("_", " ").title()
            specials.append({
                "id": f"d1_s{index + 1}",
                "depth": 1,
                "kind": "monster_den",
                "kinds": ["monster_den"],
                "label": label,
                "detail": f"{count} × {pretty}",
                "x1": x1, "y1": y1, "x2": x2, "y2": y2,
                "cx": int(center[0]), "cy": int(center[1]),
                "discovered_turn": None,
                "entered_turn": None,
            })
        return specials

    def _collect_standard_specials(self, depth: int, rooms: list) -> list[dict]:
        game = self.game
        groups: dict = {}
        for entity in game.entities:
            if entity is game.player:
                continue
            tags = _special_tags(entity)
            if not tags:
                continue
            room_index = None
            for i, room in enumerate(rooms):
                x1, y1, x2, y2 = room[0], room[1], room[2], room[3]
                if x1 <= entity.x <= x2 and y1 <= entity.y <= y2:
                    room_index = i
                    break
            if room_index is None:
                key = ("point", int(entity.x), int(entity.y))
                box = (int(entity.x), int(entity.y), int(entity.x), int(entity.y))
            else:
                key = ("room", room_index)
                room = rooms[room_index]
                box = (int(room[0]), int(room[1]), int(room[2]), int(room[3]))
            group = groups.setdefault(key, {"box": box, "tags": {}})
            for kind, label, detail in tags:
                entry = group["tags"].setdefault(kind, {"label": label, "details": []})
                if detail and detail not in entry["details"]:
                    entry["details"].append(detail)
        order = ["final_challenge", "guarded_cache", "siphon_den", "adventurer", "milestone", "boss"]
        specials: list[dict] = []
        for index, (_key, group) in enumerate(groups.items(), start=1):
            kinds = [kind for kind in order if kind in group["tags"]]
            labels: list[str] = []
            details: list[str] = []
            for kind in kinds:
                label = group["tags"][kind]["label"]
                if label not in labels:
                    labels.append(label)
                for detail in group["tags"][kind]["details"]:
                    if detail not in details:
                        details.append(detail)
            x1, y1, x2, y2 = group["box"]
            specials.append({
                "id": f"d{depth}_s{index}",
                "depth": depth,
                "kind": kinds[0],
                "kinds": kinds,
                "label": " + ".join(labels),
                "detail": "; ".join(details),
                "x1": x1, "y1": y1, "x2": x2, "y2": y2,
                "cx": (x1 + x2) // 2, "cy": (y1 + y2) // 2,
                "discovered_turn": None,
                "entered_turn": None,
            })
        return specials

    def _build_level(self, depth: int) -> dict:
        if depth in self.levels:
            return self.levels[depth]
        game = self.game
        dungeon_map = game.dungeon_map
        width, height = int(dungeon_map.shape[0]), int(dungeon_map.shape[1])
        rows = [
            "".join("#" if bool(dungeon_map[x, y]) else "." for x in range(width))
            for y in range(height)
        ]
        rooms: list[list[int]] = []
        if depth == 1:
            for room in self.floor1_rooms:
                x1 = int(room.get("x", 0))
                y1 = int(room.get("y", 0))
                x2 = x1 + int(room.get("w", 1)) - 1
                y2 = y1 + int(room.get("h", 1)) - 1
                center = room.get("center") or ((x1 + x2) // 2, (y1 + y2) // 2)
                rooms.append([x1, y1, x2, y2, int(center[0]), int(center[1])])
            specials = self._build_floor1_specials()
        else:
            raw_rooms = self.rooms_by_depth.get(depth, [])
            rooms = [[int(v) for v in room[:6]] for room in raw_rooms]
            specials = self._collect_standard_specials(depth, rooms)

        theme = game.current_theme
        if depth == 1:
            name = "Dungeon Entrance"
            description = (
                "The entrance level. A wide main path runs from the entrance to the "
                "stairs down; monster dens branch off to the sides."
            )
            monster_theme = "spiders and goblins"
            loot_theme = "martial"
            hazards: list = []
            tile_set = "stone"
            ambient = "The air smells of damp stone and something rotten."
        else:
            name = str(getattr(theme, "name", "") or f"Depth {depth}")
            description = str(getattr(theme, "description", "") or "")
            monster_theme = str(getattr(theme, "monster_theme", "") or "")
            loot_theme = str(getattr(theme, "loot_theme", "") or "")
            hazards = list(getattr(theme, "hazards", []) or [])
            tile_set = str(getattr(theme, "tile_set", "") or "")
            ambient = str(getattr(theme, "ambient_description", "") or "")

        plan = getattr(game, "floor_plan", None)
        floor_goal = str(getattr(plan, "goal", "") or "") if plan else ""
        strategy = str(getattr(plan, "strategy", "") or "") if plan else ""
        tone = str(getattr(plan, "tone", "") or "") if plan else ""
        knobs = dict(getattr(plan, "knobs", {}) or {}) if plan else {}
        strategy_description = ""
        try:
            strategy_description = str(plan.config.description) if plan else ""
        except Exception:
            pass
        dm_theme = ""
        if getattr(game, "dm_enabled", False) and getattr(game, "dm_agent", None) is not None:
            try:
                dm_theme = str(game.dm_agent.get_theme() or "")
            except Exception:
                pass

        level_tags: list[str] = []
        if depth == 1:
            level_tags.append("Entrance level — monster dens branch off the main path")
        if depth == 2 and monster_theme == "goblin":
            level_tags.append(
                "Goblin Home — checkpoint guards at both stairs, supply mobs in every other room"
            )
        try:
            from src.domain.value_objects.final_challenge import FINAL_CHALLENGE
            if depth == int(FINAL_CHALLENGE.depth):
                level_tags.append("The Warden of the Abyss guards the way to the entity")
        except Exception:
            pass

        down = getattr(game, "stair_down_pos", None)
        up = getattr(game, "stair_up_pos", None)
        level = {
            "depth": depth,
            "name": name,
            "description": description,
            "monster_theme": monster_theme,
            "loot_theme": loot_theme,
            "hazards": hazards,
            "tile_set": tile_set,
            "ambient": ambient,
            "floor_goal": floor_goal,
            "strategy": strategy,
            "strategy_description": strategy_description,
            "tone": tone,
            "plan_knobs": knobs,
            "dm_theme": dm_theme,
            "level_tags": level_tags,
            "width": width,
            "height": height,
            "rows": rows,
            "stairs_up": [int(up[0]), int(up[1])] if up else None,
            "stairs_down": [int(down[0]), int(down[1])] if down else None,
            "rooms": rooms,
            "special_rooms": specials,
        }
        self.levels[depth] = level
        return level

    # ------------------------------------------------------------------ frames
    def _visible_entities(self) -> list:
        game = self.game
        fov = game.fov
        player = game.player
        if fov is None:
            return []
        out = []
        for entity in game.entities:
            if entity is player:
                continue
            x, y = int(entity.x), int(entity.y)
            if not (0 <= x < fov.shape[0] and 0 <= y < fov.shape[1]):
                continue
            if not bool(fov[x, y]):
                continue
            kind = _entity_kind(entity)
            if kind is None:
                continue
            out.append([
                x, y, str(entity.char), str(entity.name), kind,
                int(getattr(entity, "hp", 0) or 0), int(getattr(entity, "max_hp", 0) or 0),
            ])
        out.sort(key=lambda r: (r[1], r[0], r[4], r[3]))
        return out

    def _record_frame(self, action, macro_goal=None, reasoning=None) -> dict:
        game = self.game
        player = game.player
        depth = int(game.state.depth)
        turn = int(game.turn)

        current = set()
        if game.explored is not None:
            current = {(int(x), int(y)) for x, y in np.argwhere(game.explored)}
        if self._last_explored is None:
            new_tiles = current
        else:
            new_tiles = current - self._last_explored
        self._last_explored = current

        level = self.levels.get(depth)
        if level is not None:
            explored = game.explored
            px, py = int(player.x), int(player.y)
            for special in level["special_rooms"]:
                if special.get("discovered_turn") is None and explored is not None:
                    sub = explored[special["x1"]:special["x2"] + 1, special["y1"]:special["y2"] + 1]
                    if bool(sub.any()):
                        special["discovered_turn"] = turn
                if (special.get("entered_turn") is None
                        and special["x1"] <= px <= special["x2"]
                        and special["y1"] <= py <= special["y2"]):
                    special["entered_turn"] = turn

        messages = _filter_messages(self.pending_messages)
        self.pending_messages = []
        inventory = []
        if getattr(player, "inventory", None) is not None:
            inventory = [item.name + ("*" if item.equipped else "")
                         for item in player.inventory.items]
        frame = {
            "turn": turn,
            "depth": depth,
            "x": int(player.x),
            "y": int(player.y),
            "hp": int(player.hp),
            "max_hp": int(player.max_hp),
            "level": int(player.level),
            "xp": int(player.xp),
            "xp_next": int(player.xp_to_next),
            "power": int(player.power),
            "ac": int(player.defense_value),
            "armor_bonus": int(player.armor_value),
            "gold": int(player.gold),
            "kills": int(game.state.kills),
            "nutrition": int(getattr(player, "nutrition", 0) or 0),
            "action": action,
            "macro_goal": macro_goal,
            "reasoning": reasoning,
            "new_tiles": [[int(x), int(y)] for x, y in sorted(new_tiles)],
            "visible": self._visible_entities(),
            "messages": messages,
            "inventory": inventory,
        }
        self.turns.append(frame)
        return frame

    def capture_initial(self) -> dict:
        depth = int(self.game.state.depth)
        self.current_depth = depth
        self._last_explored = None
        self._build_level(depth)
        self._last_level = int(self.game.player.level)
        return self._record_frame(None, None, None)

    def record_turn(self, action: str, macro_goal=None, reasoning=None) -> dict:
        game = self.game
        depth = int(game.state.depth)
        if depth != self.current_depth:
            self.descents.append({
                "turn": int(game.turn),
                "from": int(self.current_depth),
                "to": depth,
                "x": int(game.player.x),
                "y": int(game.player.y),
            })
            self.current_depth = depth
            if depth not in self.levels:
                self._build_level(depth)
            self._last_explored = None
        elif depth not in self.levels:
            self._build_level(depth)
        frame = self._record_frame(action, macro_goal, reasoning)
        level = int(game.player.level)
        if self._last_level is not None and level > self._last_level:
            for new_level in range(self._last_level + 1, level + 1):
                self.level_ups.append({
                    "turn": int(game.turn), "depth": depth, "level": new_level,
                })
        self._last_level = level
        return frame

    # ------------------------------------------------------------------ finalize
    def finalize(self, status: str, elapsed: float, max_turns: int,
                 prep_timeouts: list | None = None) -> dict:
        game = self.game
        player = game.player
        special_rooms: list[dict] = []
        for depth in sorted(self.levels):
            for special in self.levels[depth]["special_rooms"]:
                entry = dict(special)
                entry["depth"] = depth
                special_rooms.append(entry)
        final_inventory: list[dict] = []
        final_equipment: dict[str, str] = {}
        if player is not None and getattr(player, "inventory", None) is not None:
            for item in player.inventory.items:
                rec = _item_dict(item)
                rec["equipped"] = bool(item.equipped)
                rec["equipped_slot"] = (item.equipped_slot.value
                                        if getattr(item, "equipped_slot", None) else None)
                final_inventory.append(rec)
            for slot, item in player.inventory.equipment.items():
                if item is not None:
                    final_equipment[slot.value] = item.name
        summary = {
            "name": self.run_name,
            "seed": int(self.seed),
            "player_class": str(getattr(game.state, "player_class", "warrior")),
            "dm_llm": bool(self.dm_llm),
            "flags": dict(self.flags),
            "dials": dict(self.dials),
            "status": status,
            "death_cause": getattr(game.state, "death_cause", None),
            "turns": int(game.turn),
            "max_turns": int(max_turns),
            "depth_reached": int(game.state.depth),
            "kills": int(game.state.kills),
            "level": int(player.level) if player else 0,
            "power": int(player.power) if player else 0,
            "hp": int(player.hp) if player else 0,
            "max_hp": int(player.max_hp) if player else 0,
            "gold": int(player.gold) if player else 0,
            "stones_taken": int(getattr(game.state, "stones_taken", 0) or 0),
            "nutrition": int(getattr(player, "nutrition", 0) or 0),
            "elapsed_seconds": round(float(elapsed), 2),
            "final_inventory": final_inventory,
            "final_equipment": final_equipment,
            "prep_timeouts": list(prep_timeouts or []),
        }
        return {
            "schema": SCHEMA_VERSION,
            "recorded_at": _utc_now(),
            "run": summary,
            "levels": {str(depth): self.levels[depth] for depth in sorted(self.levels)},
            "turns": self.turns,
            "items_picked": self.items_picked,
            "gold_picked": self.gold_picked,
            "special_pickups": self.special_pickups,
            "kills": self.kills,
            "level_ups": self.level_ups,
            "descents": self.descents,
            "special_rooms": special_rooms,
        }


def run_recorded_play(seed: int, run_name: str = "Play", max_turns: int = 2500,
                      llm: bool = True, prep_timeout: float = 90.0,
                      out_path: str | Path | None = None, progress=None,
                      log=print) -> dict:
    """Run one seeded game, record every turn, write the replay JSON."""
    from playtest.dm_run import _new_game, _wait_for_floor_prep, ensure_ollama, killed_by_from
    from playtest.replay_player import BuffyAgent
    from src.application.services.floor1_generator import Floor1Generator

    if llm and not ensure_ollama():
        log("warning: Ollama is not responding; the DM LLM will fall back")

    flags = {
        "enable_map_generation": False,
        "enable_content_generation": False,
        "enable_corpse_lines": False,
    }
    dials: dict = {}

    cap: dict = {}
    orig_generate = Floor1Generator.generate
    orig_side = Floor1Generator._generate_side_rooms

    def _cap_generate(self):
        data = orig_generate(self)
        cap["data"] = data
        return data

    def _cap_side(self, dungeon_map, main_path, room_count=4):
        rooms = orig_side(self, dungeon_map, main_path, room_count)
        cap["rooms"] = [dict(r) for r in rooms]
        return rooms

    started = time.time()
    Floor1Generator.generate = _cap_generate
    Floor1Generator._generate_side_rooms = _cap_side
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            game = _new_game(seed, llm, flags, dials, "warrior")
    finally:
        Floor1Generator.generate = orig_generate
        Floor1Generator._generate_side_rooms = orig_side

    game.endgame_choice = "leave"
    agent = BuffyAgent(game=game, seed=seed)
    recorder = ReplayRecorder(
        game, run_name=run_name, seed=seed, dm_llm=llm, flags=flags, dials=dials,
        floor1_data=cap.get("data"), floor1_rooms=cap.get("rooms"),
    )
    played = 0
    waited_depth = None
    prep_timeouts: list[dict] = []
    sleep_target = "src.application.game_session.game.time.sleep"
    last_progress_depth = int(game.state.depth)

    try:
        with contextlib.redirect_stdout(io.StringIO()):
            recorder.capture_initial()
        while game.running and game.player.is_alive and played < max_turns:
            if llm and int(game.state.depth) != waited_depth:
                waited_depth = int(game.state.depth)
                with contextlib.redirect_stdout(io.StringIO()):
                    ok = _wait_for_floor_prep(game, waited_depth + 1, flags, prep_timeout)
                if not ok:
                    prep_timeouts.append({"depth": waited_depth + 1, "turn": int(game.turn)})
                    log(f"{run_name} seed {seed}: floor prep for depth {waited_depth + 1} timed out")
            with patch(sleep_target):
                decision = agent.decide()
                action = decision.action
                with contextlib.redirect_stdout(io.StringIO()):
                    game.main_loop(action=action, render_to_stdout=False)
                recorder.record_turn(
                    action, macro_goal=decision.macro_goal, reasoning=decision.reasoning
                )
            played += 1
            if progress is not None and (
                int(game.state.depth) != last_progress_depth or played % 100 == 0
            ):
                last_progress_depth = int(game.state.depth)
                progress(played, game, agent, recorder)
    finally:
        pass

    elapsed = time.time() - started
    player = game.player
    death_cause = getattr(game.state, "death_cause", None)
    if death_cause == "Victory":
        status = "victory"
    elif not player.is_alive:
        status = "died"
    elif played >= max_turns:
        status = "max_turns"
    elif not game.running:
        status = "ended"
    else:
        status = "stopped"

    payload = recorder.finalize(status, elapsed, max_turns, prep_timeouts)
    payload["run"]["killed_by"] = killed_by_from(death_cause)

    if out_path is not None:
        path = Path(out_path)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
            encoding="utf-8",
        )

    try:
        with contextlib.redirect_stdout(io.StringIO()):
            game.cleanup()
    except Exception as exc:
        log(f"cleanup warning: {exc}")
    return payload
