#!/usr/bin/env python3
"""BuffyAgent - the deterministic player policy for the recorded plays.

The local LLM is the DM, not the player. This policy plays like a careful
roguelike player: heal, equip upgrades, pick up every item it stands on and
detour for useful loot and nearby items, fight what blocks the way (and what
guards a special room), visit the floor's special rooms, and take the stairs
down as fast as the map allows.

It extends SmartExplorationAgent (same PlayerDecision interface) but replaces
the pathing: Dijkstra with a cost for stepping through a monster, so a monster
blocking a corridor is fought instead of making the agent wander.
"""

from __future__ import annotations

import heapq
from typing import Callable, Optional

from playtest.smart_playtest import DIRECTIONS, SmartExplorationAgent
from src.domain.value_objects.core_types import EquipmentSlot

INF = 10**9


class BuffyAgent(SmartExplorationAgent):
    """Heal -> equip -> fight -> loot -> special rooms -> stairs -> explore."""

    LOOT_DETOUR = 6          # max steps out of the way for a wanted item
    ANY_ITEM_DETOUR = 3      # max steps out of the way for any other item
    MONSTER_STEP_COST = 12   # path cost to step into a monster (fight it)
    HEAL_FRACTION = 0.60
    FOOD_THRESHOLD = 450
    FOOD_KEEP = 5

    def __init__(self, game=None, seed: int = 1):
        super().__init__(game=game, safe_action="wait", seed=seed)
        self._ignored_entities: set[str] = set()
        self._pickup_probe = None
        self._met_adventurers: set[str] = set()

    # ------------------------------------------------------------------ helpers
    def _start_level_if_needed(self) -> None:
        before = self.level_key
        super()._start_level_if_needed()
        if self.level_key != before:
            self._pickup_probe = None
            self._met_adventurers = set()

    def _floor(self, x: int, y: int) -> bool:
        m = self.game.dungeon_map
        if m is None or not (0 <= x < m.shape[0] and 0 <= y < m.shape[1]):
            return False
        return not bool(m[x, y])

    def _blocker_at(self, x: int, y: int):
        player = self.game.player
        for entity in self.game.entities:
            if entity is player or not entity.is_alive or not entity.blocks:
                continue
            if entity.x == x and entity.y == y:
                return entity
        return None

    # ------------------------------------------------------------------ item rules
    @staticmethod
    def _effect(item) -> str:
        return (getattr(item, "special_effect", "") or "").lower()

    def _is_heal(self, item) -> bool:
        return "heal" in self._effect(item) and int(getattr(item, "effect_strength", 0) or 0) > 0

    def _is_food(self, item) -> bool:
        effect = self._effect(item)
        return "nutrition" in effect or "food" in effect

    @staticmethod
    def _is_goldish(item) -> bool:
        return ("gold" in (getattr(item, "name", "") or "").lower()
                or str(getattr(item, "id", "")).startswith("gold_"))

    @staticmethod
    def _gear_score(item, item_type: str) -> float:
        if item_type == "weapon":
            return float((item.damage_bonus or 0) + 1.5 * (item.to_hit_bonus or 0))
        return float(item.defense_bonus or 0)

    def _wants_gear(self, item) -> bool:
        inventory = getattr(self.game.player, "inventory", None)
        if inventory is None:
            return False
        item_type = item.item_type.value
        if item_type == "weapon":
            slots = [EquipmentSlot.MAIN_HAND]
        elif item_type in ("armor", "accessory"):
            slots = inventory._get_valid_slots_for_item(item)
        else:
            return False
        if not slots:
            return False
        score = self._gear_score(item, item_type)
        for slot in slots:
            current = inventory.equipment.get(slot)
            if current is None:
                return True
            if score > self._gear_score(current, current.item_type.value):
                return True
        return False

    def _food_count(self) -> int:
        inventory = getattr(self.game.player, "inventory", None)
        if inventory is None:
            return 0
        return sum(1 for item in inventory.items if self._is_food(item))

    def _heal_count(self) -> int:
        inventory = getattr(self.game.player, "inventory", None)
        if inventory is None:
            return 0
        return sum(1 for item in inventory.items if self._is_heal(item))

    def _hostiles_near(self, radius: int, include_adjacent: bool = True) -> list:
        """Alive hostile blockers near the player that are inside the FOV."""
        game = self.game
        player = game.player
        fov = getattr(game, "fov", None)
        out = []
        for entity in game.entities:
            if entity is player or not entity.is_alive or not entity.blocks:
                continue
            if getattr(entity, "is_adventurer", False):
                continue
            dx = abs(entity.x - player.x)
            dy = abs(entity.y - player.y)
            if max(dx, dy) > radius:
                continue
            if not include_adjacent and dx + dy <= 1:
                continue
            if (fov is not None and 0 <= entity.x < fov.shape[0]
                    and 0 <= entity.y < fov.shape[1] and not bool(fov[entity.x, entity.y])):
                continue
            out.append(entity)
        return out

    def _wants_item(self, item) -> bool:
        if item is None:
            return False
        if self._is_goldish(item) or self._is_heal(item):
            return True
        if self._is_food(item):
            return self._food_count() < self.FOOD_KEEP
        return self._wants_gear(item)

    def _wanted_ground(self, entity) -> bool:
        if entity.id in self._ignored_entities:
            return False
        if (getattr(entity, "is_clue", False) or getattr(entity, "is_corpse", False)
                or getattr(entity, "is_stone", False) or getattr(entity, "is_milestone", False)):
            return True
        item = getattr(entity, "item", None)
        return item is not None and self._wants_item(item)

    def _ground_loot_here(self) -> list:
        player = self.game.player
        out = []
        for e in self.game.entities:
            if e is player or e.x != player.x or e.y != player.y:
                continue
            if e.id in self._ignored_entities:
                continue
            if self._wanted_ground(e) or getattr(e, "item", None) is not None:
                out.append(e)
        return out

    def _loot_targets(self) -> set[tuple[int, int]]:
        player = self.game.player
        return {(e.x, e.y) for e in self.game.entities
                if e is not player and not (e.x == player.x and e.y == player.y)
                and self._wanted_ground(e)}

    def _any_item_targets(self) -> set[tuple[int, int]]:
        player = self.game.player
        return {(e.x, e.y) for e in self.game.entities
                if e is not player and e.id not in self._ignored_entities
                and not (e.x == player.x and e.y == player.y)
                and getattr(e, "item", None) is not None}

    def _drop_from_inventory(self, item) -> None:
        inventory = self.game.player.inventory
        if item is None or item.equipped:
            return
        if inventory.remove_item(item.id):
            try:
                before = {id(e) for e in self.game.entities}
                self.game.drop_item(item, self.game.player.x, self.game.player.y)
                for e in self.game.entities:
                    if id(e) not in before and getattr(e, "item", None) is item:
                        self._ignored_entities.add(e.id)
            except Exception:
                pass

    def _trim_inventory(self) -> None:
        """Drop excess food, and junk only when the pack is nearly full."""
        inventory = getattr(self.game.player, "inventory", None)
        if inventory is None:
            return
        foods = [item for item in inventory.items
                 if not item.equipped and self._is_food(item)]
        while len(foods) > self.FOOD_KEEP:
            worst = min(foods, key=lambda i: (i.effect_strength or 0, i.weight or 0))
            foods.remove(worst)
            self._drop_from_inventory(worst)

        def junk_rank(item):
            keepish = self._is_food(item) or self._wants_gear(item)
            return (1 if keepish else 0, int(item.value or 0), int(item.weight or 0))

        while True:
            if (len(inventory.items) < inventory.capacity - 2
                    and inventory.get_total_weight() < inventory.max_weight - 3):
                break
            candidates = [item for item in inventory.items
                          if not item.equipped and not self._is_heal(item)
                          and not self._is_goldish(item)]
            if not candidates:
                break
            before_count = len(inventory.items)
            worst = min(candidates, key=junk_rank)
            self._drop_from_inventory(worst)
            if len(inventory.items) >= before_count:
                break

    # ------------------------------------------------------------------ Dijkstra
    def _path_to(self, goal_fn: Callable[[tuple[int, int]], bool],
                 cost_fn: Optional[Callable[[int, int], Optional[int]]] = None,
                 max_cost: int = INF):
        """Return (path including start, cost) to the first popped goal tile."""
        game = self.game
        start = (game.player.x, game.player.y)
        if goal_fn(start):
            return [start], 0
        dist = {start: 0}
        parent: dict[tuple[int, int], Optional[tuple[int, int]]] = {start: None}
        pq = [(0, start[0], start[1])]
        while pq:
            d, cx, cy = heapq.heappop(pq)
            cur = (cx, cy)
            if d != dist.get(cur):
                continue
            if goal_fn(cur):
                path = [cur]
                node = parent[cur]
                while node is not None:
                    path.append(node)
                    node = parent[node]
                path.reverse()
                return path, d
            for _, dx, dy in DIRECTIONS:
                nx, ny = cx + dx, cy + dy
                if not self._floor(nx, ny):
                    continue
                step = cost_fn(nx, ny) if cost_fn else 1
                if step is None:
                    continue
                nd = d + step
                if nd > max_cost:
                    continue
                nxt = (nx, ny)
                if nd < dist.get(nxt, INF):
                    dist[nxt] = nd
                    parent[nxt] = cur
                    heapq.heappush(pq, (nd, nx, ny))
        return None, None

    def _stairs_cost(self, x: int, y: int) -> int:
        return self.MONSTER_STEP_COST if self._blocker_at(x, y) is not None else 1

    def _free_cost(self, x: int, y: int) -> Optional[int]:
        return None if self._blocker_at(x, y) is not None else 1

    def _special_cost(self, x: int, y: int) -> Optional[int]:
        blocker = self._blocker_at(x, y)
        if blocker is None:
            return 1
        if getattr(blocker, "is_adventurer", False):
            return None  # never attack the adventurer; stand next to them
        return self.MONSTER_STEP_COST

    # ------------------------------------------------------------------ targets
    def _adjacent_enemies(self) -> list:
        """Blocking neighbours that are hostile (adventurers are not targets)."""
        player = self.game.player
        enemies = []
        for entity in self.game.entities:
            if entity is player or not entity.is_alive or not entity.blocks:
                continue
            if getattr(entity, "is_adventurer", False):
                continue
            if abs(entity.x - player.x) + abs(entity.y - player.y) == 1:
                enemies.append(entity)
        return enemies

    def _special_goals(self) -> set[tuple[int, int]]:
        """Tiles to visit for this floor's special rooms.

        Milestones auto-claim on step; siphon nodes and corpses need a pickup;
        room guards and the Warden are fought; the adventurer is met by
        standing next to them. Plain boss monsters are not hunted. When HP is
        low the optional fights (adventurer, guarded cache) are skipped, and
        the nearest ground healing item becomes the goal if there is no heal
        in the pack.
        """
        game = self.game
        player = game.player
        hp_frac = player.hp / max(1, player.max_hp)
        heal_count = self._heal_count()
        cautious = hp_frac < 0.45 or (heal_count == 0 and hp_frac < 0.70)
        emergency_heals = heal_count == 0 and hp_frac <= 0.70
        goals: set[tuple[int, int]] = set()
        for entity in game.entities:
            if entity is player or not getattr(entity, "is_alive", True):
                continue
            if getattr(entity, "is_adventurer", False):
                if cautious or entity.id in self._met_adventurers:
                    continue
                if abs(entity.x - player.x) + abs(entity.y - player.y) <= 1:
                    self._met_adventurers.add(entity.id)  # encounter reached
                    continue
                for _, dx, dy in DIRECTIONS:
                    nx, ny = entity.x + dx, entity.y + dy
                    if self._floor(nx, ny) and self._blocker_at(nx, ny) is None:
                        goals.add((nx, ny))
                continue
            if (getattr(entity, "is_milestone", False)
                    or getattr(entity, "is_final_challenge", False)):
                goals.add((entity.x, entity.y))
                continue
            if getattr(entity, "is_stone", False):
                if not cautious:
                    goals.add((entity.x, entity.y))
                continue
            if (getattr(entity, "is_room_guard", False)
                    and not cautious and not getattr(entity, "is_commander", False)):
                goals.add((entity.x, entity.y))
                continue
            if emergency_heals and getattr(entity, "item", None) is not None \
                    and self._is_heal(entity.item):
                goals.add((entity.x, entity.y))
        goals.discard((player.x, player.y))
        return goals

    # ------------------------------------------------------------------ consumables
    def _use_best_consumable(self) -> Optional[str]:
        player = self.game.player
        inventory = getattr(player, "inventory", None)
        if inventory is None:
            return None
        hp_frac = player.hp / max(1, player.max_hp)
        adjacent = self._adjacent_enemies()
        near = self._hostiles_near(3)
        if len(near) >= 3 or len(adjacent) >= 2:
            heal_threshold = 0.75
        elif len(near) >= 1 or len(adjacent) >= 1:
            heal_threshold = 0.62
        else:
            heal_threshold = 0.55
        want_heal = player.hp < player.max_hp and hp_frac <= heal_threshold
        want_food = int(getattr(player, "nutrition", 0)) <= self.FOOD_THRESHOLD
        if not want_heal and not want_food:
            return None
        heals, foods = [], []
        for item in list(inventory.items):
            if item.id in self._failed_uses:
                continue
            if self._is_heal(item):
                heals.append(item)
            elif self._is_food(item):
                foods.append(item)
        if want_heal and heals:
            item = max(heals, key=lambda i: (i.effect_strength or 0))
            if player.use_item(item):
                self.notes.append(f"used {item.name} to heal")
                return f"Used {item.name} to heal"
            self._failed_uses.add(item.id)
        if want_food and foods:
            item = max(foods, key=lambda i: (i.effect_strength or 0))
            if player.use_item(item):
                self.notes.append(f"ate {item.name}")
                return f"Ate {item.name}"
            self._failed_uses.add(item.id)
        return None

    # ------------------------------------------------------------------ equipment
    def _equip_upgrades(self) -> None:
        player = self.game.player
        inventory = getattr(player, "inventory", None)
        if inventory is None:
            return
        best_by_slot: dict = {}
        for item in list(inventory.items):
            item_type = item.item_type.value
            if item_type == "weapon":
                slots = [EquipmentSlot.MAIN_HAND]
            elif item_type in ("armor", "accessory"):
                slots = inventory._get_valid_slots_for_item(item)
            else:
                continue
            if not slots:
                continue
            score = self._gear_score(item, item_type)
            for slot in slots:
                current_best = best_by_slot.get(slot)
                if (current_best is None
                        or score > self._gear_score(current_best, current_best.item_type.value)):
                    best_by_slot[slot] = item
        for slot, item in best_by_slot.items():
            current = inventory.equipment.get(slot)
            if current is item:
                continue
            if current is None or self._gear_score(item, item.item_type.value) > self._gear_score(current, current.item_type.value):
                if inventory.equip(item.id, slot):
                    self.notes.append(f"equipped {item.name} in {slot.value}")
                    if current is not None and current is not item:
                        self._drop_from_inventory(current)

    # ------------------------------------------------------------------ pickup probe
    def _check_pickup_probe(self, player) -> None:
        probe = self._pickup_probe
        if not probe:
            return
        self._pickup_probe = None
        pos, inv_count, gold, ids = probe
        if (player.x, player.y) != pos:
            return
        if len(player.inventory.items) != inv_count or int(player.gold) != gold:
            return
        here = {e.id for e in self.game.entities
                if e is not player and e.x == player.x and e.y == player.y}
        still = ids & here
        if still and len(still) == len(ids):
            # pickup failed (inventory full): do not loop on it
            self._ignored_entities |= still

    # ------------------------------------------------------------------ decide
    def decide(self, map_text="", stats=None, history=None, instruction_text=None):
        self.turn_count += 1
        game = self.game
        if game is None or getattr(game, "player", None) is None:
            return self._decision("wait", "No game state", self.safe_action, "no_state")

        player = game.player
        self._start_level_if_needed()
        self.explored_positions.add((player.x, player.y))
        self._check_pickup_probe(player)
        self._trim_inventory()
        self._equip_upgrades()

        consumed = self._use_best_consumable()
        if consumed:
            return self._decision("survive", consumed, self.safe_action, "consumable")

        enemies = self._adjacent_enemies()
        if enemies:
            target = min(enemies, key=lambda e: (e.hp, e.name))
            action = self._direction_to((player.x, player.y), (target.x, target.y))
            return self._decision(
                "fight", f"Attacking {target.name} ({target.hp} hp)", action, "combat"
            )

        # Loot the tile we stand on before leaving it.
        here = self._ground_loot_here()
        if here:
            self._pickup_probe = (
                (player.x, player.y),
                len(player.inventory.items),
                int(player.gold),
                {e.id for e in here},
            )
            name = getattr(here[0], "name", "loot")
            return self._decision("loot", f"Picking up {name}", ",", "loot")

        # Special rooms: milestones, siphon dens, guarded caches, adventurers
        # and the Warden chamber.
        special_goals = self._special_goals()
        if special_goals:
            path, _ = self._path_to(
                lambda pos: pos in special_goals, cost_fn=self._special_cost
            )
            if path and len(path) > 1:
                nxt = path[1]
                blocker = self._blocker_at(*nxt)
                action = self._direction_to((player.x, player.y), nxt)
                if blocker is not None:
                    return self._decision(
                        "special",
                        f"Clearing {blocker.name} ({blocker.hp} hp) from a special room",
                        action,
                        "special",
                    )
                return self._decision(
                    "special", "Heading to a special room on this floor", action, "special"
                )

        # Short detour to nearby wanted loot (never through a monster).
        targets = self._loot_targets()
        if targets:
            path, _ = self._path_to(
                lambda pos: pos in targets,
                cost_fn=self._free_cost,
                max_cost=self.LOOT_DETOUR,
            )
            if path and len(path) > 1:
                action = self._direction_to((player.x, player.y), path[1])
                return self._decision("loot", "Detouring to a nearby item", action, "loot")

        # Very short detour to any other item lying near the route.
        targets = self._any_item_targets()
        if targets:
            path, _ = self._path_to(
                lambda pos: pos in targets,
                cost_fn=self._free_cost,
                max_cost=self.ANY_ITEM_DETOUR,
            )
            if path and len(path) > 1:
                action = self._direction_to((player.x, player.y), path[1])
                return self._decision("loot", "Detouring to a nearby item", action, "loot")

        # Stairs: Dijkstra may route through monsters; the next step attacks one.
        stairs = getattr(game, "stair_down_pos", None)
        if stairs:
            stairs = tuple(stairs)
            if (player.x, player.y) == stairs:
                return self._decision("descend", "Taking stairs down", ">", "stairs")
            path, _ = self._path_to(lambda pos: pos == stairs, cost_fn=self._stairs_cost)
            if path and len(path) > 1:
                action = self._direction_to((player.x, player.y), path[1])
                blocker = self._blocker_at(*path[1])
                if blocker is not None:
                    return self._decision(
                        "descend",
                        f"Clearing {blocker.name} ({blocker.hp} hp) from the way to the stairs",
                        action,
                        "stairs",
                    )
                return self._decision("descend", "Moving toward stairs", action, "stairs")

        # Explore: nearest floor tile that is not yet in game.explored.
        explored = game.explored
        if explored is not None:
            def unseen(pos):
                x, y = pos
                return (self._floor(x, y) and not bool(explored[x, y])
                        and self._blocker_at(x, y) is None)
            path, _ = self._path_to(unseen, cost_fn=self._free_cost)
            if path and len(path) > 1:
                action = self._direction_to((player.x, player.y), path[1])
                return self._decision("explore", "Exploring an unseen tile", action, "explore")

        pos = (player.x, player.y)
        if pos == self.last_pos:
            self.stuck_count += 1
        else:
            self.stuck_count = 0
            self.last_pos = pos
        if self.stuck_count >= 3:
            self.stuck_count = 0
            return self._decision("unstick", "Stuck; trying another direction",
                                  self._random_free_direction(), "unstick")
        return self._decision("wait", "No reachable objective", self.safe_action, "idle")
