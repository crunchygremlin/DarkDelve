#!/usr/bin/env python3
"""Deterministic exploration agent for DarkDelve playtests.

The agent is intentionally simple: it never calls an LLM, so runs are fast and
reproducible. It uses the live ``Game`` object for state, BFS for navigation,
and the real inventory/item APIs for healing, eating, and equipping upgrades.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections import Counter, deque
from pathlib import Path
from unittest.mock import patch

import numpy as np

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.infrastructure.services.mcp_integration import MCPPlaytester
from ollama_playtester import PlaytestConfig, TelemetryStore
from player_agent import PlayerAgent, PlayerDecision
from playtest.instruction_bus import InstructionBus


DIRECTIONS = (("w", 0, -1), ("d", 1, 0), ("s", 0, 1), ("a", -1, 0))
ALLOWED_ACTIONS = {
    "w", "a", "s", "d", "e", "i", ",", ">", "<",
    "m", "up", "down", "enter", "escape",
}
DEFAULT_SEED = 20260605


class SmartExplorationAgent(PlayerAgent):
    """Priority policy: survive -> fight -> loot -> descend -> explore."""

    def __init__(self, game=None, safe_action: str = "e", max_depth: int | None = None,
                 seed: int = DEFAULT_SEED):
        super().__init__()
        self.game = game
        self.safe_action = safe_action
        self.max_depth = max_depth
        self.history = []
        self.turn_count = 0
        self.last_pos = None
        self.last_action = None
        self.stuck_count = 0
        self.retreat_direction = None
        self.retreat_turns = 0
        self.explored_positions: set[tuple[int, int]] = set()
        self.level_key = None
        self.level_start_turn = 0
        self.level_kills = 0
        self.stop_requested = False
        self.action_counts: Counter[str] = Counter()
        self.notes: list[str] = []
        self._failed_uses: set[str] = set()
        self._rng = random.Random(seed)

    # ------------------------------------------------------------------ state
    def _start_level_if_needed(self) -> None:
        game = self.game
        key = (game.state.depth, getattr(game.state, "branch", "main"))
        if key == self.level_key:
            return
        self.level_key = key
        self.explored_positions = {(game.player.x, game.player.y)}
        self.last_pos = (game.player.x, game.player.y)
        self.last_action = None
        self.stuck_count = 0
        self.retreat_direction = None
        self.retreat_turns = 0
        self._failed_uses = set()
        self.level_start_turn = self.turn_count
        self.level_kills = game.state.kills
        self.notes.append(f"entered depth {key[0]} ({key[1]})")

    def _walkable(self, x: int, y: int) -> bool:
        game = self.game
        dungeon_map = game.dungeon_map
        if dungeon_map is None:
            return False
        if not (0 <= x < dungeon_map.shape[0] and 0 <= y < dungeon_map.shape[1]):
            return False
        if dungeon_map[x, y]:  # True = wall
            return False
        player = game.player
        for entity in game.entities:
            if entity is player or not entity.is_alive or not entity.blocks:
                continue
            if entity.x == x and entity.y == y:
                return False
        return True

    def _bfs_path(self, goal) -> list[tuple[int, int]] | None:
        """Return a path from the player to the first tile satisfying goal."""
        game = self.game
        start = (game.player.x, game.player.y)
        if goal(start):
            return [start]

        queue = deque([start])
        parent: dict[tuple[int, int], tuple[int, int] | None] = {start: None}
        while queue:
            current = queue.popleft()
            for _, dx, dy in DIRECTIONS:
                nxt = (current[0] + dx, current[1] + dy)
                if nxt in parent or not self._walkable(*nxt):
                    continue
                parent[nxt] = current
                if goal(nxt):
                    path = [nxt]
                    while parent[path[-1]] is not None:
                        path.append(parent[path[-1]])
                    path.reverse()
                    return path
                queue.append(nxt)
        return None

    @staticmethod
    def _direction_to(source, target) -> str:
        dx = target[0] - source[0]
        dy = target[1] - source[1]
        if abs(dx) >= abs(dy):
            return "d" if dx > 0 else "a"
        return "s" if dy > 0 else "w"

    # ------------------------------------------------------------------ policy
    def _adjacent_enemies(self) -> list:
        game = self.game
        player = game.player
        enemies = []
        for entity in game.entities:
            if entity is player or not entity.is_alive or not entity.blocks:
                continue
            distance = abs(entity.x - player.x) + abs(entity.y - player.y)
            if distance == 1:
                enemies.append(entity)
        return enemies

    def _use_consumable(self) -> str | None:
        player = self.game.player
        inventory = getattr(player, "inventory", None)
        if inventory is None:
            return None

        want_heal = player.hp <= max(1, int(player.max_hp * 0.45))
        want_food = player.nutrition <= 400
        if not want_heal and not want_food:
            return None

        for item in list(inventory.items):
            if item.id in self._failed_uses:
                continue
            effect = (item.special_effect or "").lower()
            if want_heal and ("heal" in effect or effect.startswith("heal+")):
                if player.use_item(item):
                    self.notes.append(f"used {item.name} to heal")
                    return f"used {item.name} to heal"
                self._failed_uses.add(item.id)
            if want_food and ("nutrition" in effect or "food" in effect):
                if player.use_item(item):
                    self.notes.append(f"ate {item.name}")
                    return f"ate {item.name}"
                self._failed_uses.add(item.id)
        return None

    def _equip_upgrades(self) -> None:
        player = self.game.player
        inventory = getattr(player, "inventory", None)
        if inventory is None:
            return
        for item in list(inventory.items):
            if item.equipped or item.item_type.value not in {"weapon", "armor", "accessory"}:
                continue
            slots = inventory._get_valid_slots_for_item(item)
            if not slots:
                continue
            slot = slots[0]
            current = inventory.equipment.get(slot)
            new_score = (item.damage_bonus or 0) + (item.defense_bonus or 0)
            old_score = 0 if current is None else (current.damage_bonus or 0) + (current.defense_bonus or 0)
            if current is None or new_score > old_score:
                if inventory.equip(item.id, slot):
                    self.notes.append(f"equipped {item.name} in {slot.value}")

    def _retreat_action(self) -> str | None:
        game = self.game
        player = game.player
        enemies = self._adjacent_enemies()
        if not enemies:
            self.retreat_direction = None
            self.retreat_turns = 0
            return None

        candidates: list[tuple[str, int]] = []
        for action, dx, dy in DIRECTIONS:
            nx, ny = player.x + dx, player.y + dy
            if not self._walkable(nx, ny):
                continue
            distance = min(
                abs(entity.x - nx) + abs(entity.y - ny)
                for entity in enemies
            )
            candidates.append((action, distance))
        if not candidates:
            self.retreat_direction = None
            self.retreat_turns = 0
            return None

        # Commit to one retreat direction for a few turns. Alternating
        # opposite moves (w/s or a/d) keeps the player in the same danger
        # pocket and bypasses the normal stuck detector.
        if self.retreat_direction and self.retreat_turns < 4:
            for action, distance in candidates:
                if action == self.retreat_direction and distance >= 2:
                    self.retreat_turns += 1
                    return self.retreat_direction

        reverse = {"w": "s", "s": "w", "a": "d", "d": "a"}.get(self.last_action)
        candidates.sort(key=lambda item: (item[1], item[0] != reverse), reverse=True)
        action, distance = candidates[0]
        if distance <= 1:
            # Every free tile is still adjacent; fighting is better than
            # spending turns shuffling in place.
            self.retreat_direction = None
            self.retreat_turns = 0
            return None
        self.retreat_direction = action
        self.retreat_turns = 1
        return action

    def _stairs_step(self) -> str | None:
        stairs = getattr(self.game, "stair_down_pos", None)
        if not stairs:
            return None
        player = self.game.player
        if (player.x, player.y) == tuple(stairs):
            return ">"

        path = self._bfs_path(lambda pos: pos == tuple(stairs))
        if path and len(path) > 1:
            return self._direction_to((player.x, player.y), path[1])

        # The stairs may be occupied by a guard. Walk to an adjacent tile;
        # the fight policy will clear the blocker on a following turn.
        path = self._bfs_path(
            lambda pos: abs(pos[0] - stairs[0]) + abs(pos[1] - stairs[1]) == 1
        )
        if path and len(path) > 1:
            return self._direction_to((player.x, player.y), path[1])
        return None

    def _explore_step(self) -> str | None:
        path = self._bfs_path(lambda pos: pos not in self.explored_positions)
        if path and len(path) > 1:
            return self._direction_to((self.game.player.x, self.game.player.y), path[1])
        return None

    def _random_free_direction(self) -> str:
        options = [
            action for action, dx, dy in DIRECTIONS
            if self._walkable(self.game.player.x + dx, self.game.player.y + dy)
        ]
        return self._rng.choice(options) if options else self.safe_action

    def _decision(self, goal: str, reason: str, action: str, notes: str) -> PlayerDecision:
        decision = PlayerDecision(
            macro_goal=goal,
            reasoning=reason,
            action=action,
            telemetry_notes=notes,
        )
        self.record_turn(decision)
        self.action_counts[action] += 1
        self.last_action = action
        return decision

    def decide(self, map_text="", stats=None, history=None, instruction_text=None) -> PlayerDecision:
        self.turn_count += 1
        game = self.game
        if game is None or getattr(game, "player", None) is None:
            return self._decision("wait", "No game state", self.safe_action, "no_state")

        player = game.player
        self._start_level_if_needed()
        self.explored_positions.add((player.x, player.y))
        if player.hp > max(1, int(player.max_hp * 0.3)):
            self.retreat_direction = None
            self.retreat_turns = 0

        if self.max_depth and game.state.depth >= self.max_depth:
            self.stop_requested = True
            return self._decision(
                "max_depth", f"Reached depth {game.state.depth}", self.safe_action, "stop"
            )

        self._equip_upgrades()
        consumable = self._use_consumable()
        if consumable:
            self.retreat_direction = None
            self.retreat_turns = 0
            return self._decision("survive", consumable, self.safe_action, "consumable")

        enemies = self._adjacent_enemies()
        if enemies:
            if player.hp <= max(1, int(player.max_hp * 0.3)):
                retreat = self._retreat_action()
                if retreat:
                    return self._decision("retreat", "Low HP; backing away", retreat, "retreat")
            target = min(enemies, key=lambda entity: entity.hp)
            action = self._direction_to((player.x, player.y), (target.x, target.y))
            return self._decision(
                "fight", f"Attacking {target.name} ({target.hp} hp)", action, "combat"
            )
        self.retreat_direction = None
        self.retreat_turns = 0

        # Loot the tile we are standing on before leaving it.
        for entity in game.entities:
            if (
                entity is not player
                and getattr(entity, "item", None) is not None
                and entity.x == player.x
                and entity.y == player.y
            ):
                return self._decision("loot", f"Picking up {entity.item.name}", ",", "loot")

        stairs_step = self._stairs_step()
        if stairs_step:
            if stairs_step == ">":
                return self._decision("descend", "Taking stairs down", ">", "stairs")
            return self._decision("descend", "Moving toward stairs", stairs_step, "stairs")

        pos = (player.x, player.y)
        if pos == self.last_pos:
            self.stuck_count += 1
        else:
            self.stuck_count = 0
            self.last_pos = pos
        if self.stuck_count >= 4:
            self.stuck_count = 0
            return self._decision("unstick", "Stuck; trying another direction",
                                  self._random_free_direction(), "unstick")

        explore_step = self._explore_step()
        if explore_step:
            return self._decision("explore", "Exploring an unseen tile", explore_step, "explore")

        return self._decision("wait", "No reachable objective", self.safe_action, "idle")


def _summary(game, result, seed: int, elapsed: float, agent: SmartExplorationAgent) -> dict:
    player = game.player
    alive = bool(player and player.is_alive)
    status = result.status
    if not alive and status in {"exit", "max_turns"}:
        status = "died"
    summary = {
        "status": status,
        "seed": seed,
        "run_id": game.state.run_id,
        "depth": game.state.depth,
        "branch": getattr(game.state, "branch", "main"),
        "turns": result.turns,
        "kills": game.state.kills,
        "hp": getattr(player, "hp", 0),
        "max_hp": getattr(player, "max_hp", 0),
        "nutrition": getattr(player, "nutrition", 0),
        "death_cause": game.state.death_cause,
        "max_depth": agent.max_depth,
        "elapsed_seconds": round(elapsed, 2),
        "action_counts": dict(agent.action_counts),
    }
    if status in {"crash", "error"}:
        summary["error_message"] = getattr(result, "error_message", "")
    return summary


def run_smart_playtest(
    max_turns: int = 500,
    seed: int = DEFAULT_SEED,
    max_depth: int | None = None,
    hide_ui: bool = True,
    no_llm: bool = False,
    telemetry_dir: str | Path = "playtest/telemetry",
    label: str = "",
) -> tuple[object, dict]:
    """Run one seeded playtest and write both turn telemetry and a summary."""
    import darkdelve

    darkdelve.CONFIG["game"]["seed"] = seed
    random.seed(seed)
    np.random.seed(seed)

    if no_llm:
        darkdelve.CONFIG["dungeon_master"]["enabled"] = False
        with patch.object(darkdelve.EmbeddedOllama, "start", return_value=False):
            game = darkdelve.Game()
            game.initialize()
    else:
        game = darkdelve.Game()
        game.initialize()

    game.endgame_choice = "leave"
    agent = SmartExplorationAgent(game=game, max_depth=max_depth, seed=seed)
    suffix = f"_{label}" if label else ""
    telemetry_path = Path(telemetry_dir) / f"smart_{seed}{suffix}.jsonl"
    config = PlaytestConfig(
        max_turns=max_turns,
        telemetry_path=telemetry_path,
        instruction_path=Path("playtest/instructions.json"),
    )
    tester = MCPPlaytester(
        config=config,
        game=game,
        agent=agent,
        telemetry_store=TelemetryStore(),
        instruction_bus=InstructionBus(Path(config.instruction_path)),
        auto_initialize=False,
        render_to_stdout=not hide_ui,
    )

    print(f"Starting smart playtest: seed={seed} max_turns={max_turns} "
          f"max_depth={max_depth or 'none'} no_llm={no_llm}")
    start_time = time.time()
    result = tester.run()
    elapsed = time.time() - start_time

    summary = _summary(game, result, seed, elapsed, agent)
    telemetry_dir = Path(telemetry_dir)
    telemetry_dir.mkdir(parents=True, exist_ok=True)
    summary_path = telemetry_dir / f"smart_summary_{seed}{suffix}.json"
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    try:
        game.cleanup()
    except Exception as exc:  # cleanup must never hide the run result
        print(f"cleanup warning: {exc}", file=sys.stderr)

    print(json.dumps(summary, indent=2, sort_keys=True))
    print(f"telemetry: {telemetry_path}")
    print(f"summary:   {summary_path}")
    return result, summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run a deterministic DarkDelve playtest")
    parser.add_argument("--turns", type=int, default=500, help="Max turns")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Deterministic run seed")
    parser.add_argument("--max-depth", type=int, default=0, help="Stop after reaching this depth")
    parser.add_argument("--showui", action="store_true", help="Show UI (slower)")
    parser.add_argument("--no-llm", action="store_true",
                        help="Skip Ollama and use deterministic content fallbacks")
    parser.add_argument("--label", default="", help="Optional summary filename label")
    parser.add_argument("--telemetry-dir", default="playtest/telemetry")
    args = parser.parse_args()

    result, summary = run_smart_playtest(
        max_turns=args.turns,
        seed=args.seed,
        max_depth=args.max_depth or None,
        hide_ui=not args.showui,
        no_llm=args.no_llm,
        telemetry_dir=args.telemetry_dir,
        label=args.label,
    )
    sys.exit(0 if summary["status"] in {"max_turns", "exit", "max_depth", "died"} else 1)
