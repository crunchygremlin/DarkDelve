#!/usr/bin/env python3
"""
Play Tester smoke test for the CRITICAL combat-crash fix.

Drives the REAL Game (in-process playtester, no MCP server configured):
  1. Boot + initialize a fresh run.
  2. Force the REAL LLM-style cached entry from cache/content.db through
     ContentGenerator.generate_items() (bypassing the prompt-hash miss that
     would otherwise fall back to defaults) and equip that weapon to the
     player -- this is the EXACT scenario that previously crashed at
     darkdelve.py:1028 (string to_hit_bonus reaching combat math).
  3. Engage a monster in melee (bump-attack) and resolve many attacks.
  4. Attempt to descend (exercises generate_level -> generate_items again).
  5. Capture telemetry to playtest/playtest_telemetry.json.

Any TypeError during attack resolution is the original bug; we assert none occur.
"""

import sys
import os
import json
import time
import sqlite3
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from darkdelve import (
    Game, ContentGenerator, ContentCache, ItemType, EquipmentSlot, _coerce_int,
)


class _FakeOllama:
    def generate_json(self, *a, **k):
        return None


class _SeededCache:
    """Fake cache that returns a specific real LLM JSON payload."""

    def __init__(self, payload):
        self.payload = payload

    def get(self, key, prompt):
        return self.payload

    def set(self, key, prompt, value, model):
        pass


def load_real_llm_items_json(theme_key):
    """Pull the actual LLM-generated JSON stored in cache/content.db."""
    con = sqlite3.connect("cache/content.db")
    row = con.execute(
        "SELECT response FROM generations WHERE key=?", (theme_key,)
    ).fetchone()
    con.close()
    return row[0] if row else None


def find_nearest_monster(game):
    nearest = None
    nd = float("inf")
    for e in game.entities:
        if e.is_alive and e.blocks and e is not game.player:
            d = abs(e.x - game.player.x) + abs(e.y - game.player.y)
            if d < nd:
                nd = d
                nearest = e
    return nearest, nd


def dir_to(game, tx, ty):
    dx = tx - game.player.x
    dy = ty - game.player.y
    if abs(dx) >= abs(dy):
        return "d" if dx > 0 else ("a" if dx < 0 else None)
    else:
        return "s" if dy > 0 else ("w" if dy < 0 else None)


def main():
    telemetry = {
        "test": "smoke_combat_coercion",
        "started_at": time.time(),
        "boot_ok": False,
        "llm_cache_key": "items_arcane|divine",
        "raw_llm_values": None,
        "equipped_item": None,
        "equipped_field_types": {},
        "player_bonus_types": {},
        "combat": {"attacks_attempted": 0, "attacks_resolved": 0,
                    "monster_hp_deltas": [], "type_errors": 0},
        "descend": {"attempted": False, "reached_depth": 1, "ok": False},
        "errors": [],
        "verdict": "UNKNOWN",
    }

    try:
        game = Game()
        game.initialize()
        telemetry["boot_ok"] = True
        telemetry["descend"]["reached_depth"] = game.state.depth

        # --- Force the REAL LLM string entry through generate_items ---
        raw_json = load_real_llm_items_json("items_arcane|divine")
        if raw_json is None:
            telemetry["errors"].append("Real LLM cache entry not found")
        else:
            raw_data = json.loads(raw_json)
            # Capture the raw (pre-coercion) values of the first weapon
            raw_weapon = next(
                (i for i in raw_data.get("items", []) if i.get("type") == "weapon"),
                raw_data.get("items", [{}])[0],
            )
            telemetry["raw_llm_values"] = {
                "to_hit": raw_weapon.get("to_hit"),
                "damage": raw_weapon.get("damage"),
                "weight": raw_weapon.get("weight"),
                "value": raw_weapon.get("value"),
            }

            gen = ContentGenerator(_FakeOllama(), _SeededCache(raw_json),
                                   {"llm": {"cache_enabled": True, "model": "test"}})
            llm_items = gen.generate_items("arcane|divine")
            weapon = next((i for i in llm_items if i.item_type == ItemType.WEAPON), None)
            if weapon is None:
                weapon = llm_items[0]

            game.player.inventory.add_item(weapon)
            slots = game.player.inventory._get_valid_slots_for_item(weapon)
            if slots:
                game.player.inventory.equip(weapon.id, slots[0])

            telemetry["equipped_item"] = {
                "name": weapon.name,
                "to_hit_bonus": weapon.to_hit_bonus,
                "damage_bonus": weapon.damage_bonus,
                "weight": weapon.weight,
                "value": weapon.value,
            }
            for f in ("to_hit_bonus", "damage_bonus", "defense_bonus", "weight", "value", "effect_strength"):
                telemetry["equipped_field_types"][f] = type(getattr(weapon, f)).__name__

            telemetry["player_bonus_types"] = {
                "to_hit_bonus": type(game.player.to_hit_bonus).__name__,
                "damage_bonus": type(game.player.damage_bonus).__name__,
            }

        # --- Engage a monster in melee ---
        target, dist = find_nearest_monster(game)
        if target is None:
            telemetry["errors"].append("No monster found on level 1")
        else:
            attacks = 0
            resolved = 0
            for _ in range(60):
                t, _ = find_nearest_monster(game)
                if t is None:
                    break
                if abs(t.x - game.player.x) <= 1 and abs(t.y - game.player.y) <= 1:
                    before = t.hp
                    d = dir_to(game, t.x, t.y)
                    if not d:
                        break
                    attacks += 1
                    try:
                        game.main_loop(action=d, render_to_stdout=False)
                        resolved += 1
                        telemetry["combat"]["monster_hp_deltas"].append(before - t.hp)
                    except TypeError as te:
                        telemetry["combat"]["type_errors"] += 1
                        telemetry["errors"].append(f"TypeError on attack {attacks}: {te}")
                        break
                    if not t.is_alive:
                        break
                else:
                    d = dir_to(game, t.x, t.y)
                    if not d:
                        break
                    try:
                        game.main_loop(action=d, render_to_stdout=False)
                    except TypeError as te:
                        telemetry["errors"].append(f"TypeError moving: {te}")
                        break
            telemetry["combat"]["attacks_attempted"] = attacks
            telemetry["combat"]["attacks_resolved"] = resolved

        # --- Attempt to descend (exercises generate_level -> generate_items again) ---
        telemetry["descend"]["attempted"] = True
        try:
            sx, sy = game.stair_down_pos
            for _ in range(80):
                if game.player.x == sx and game.player.y == sy:
                    break
                d = dir_to(game, sx, sy)
                if not d:
                    break
                game.main_loop(action=d, render_to_stdout=False)
            if game.player.x == sx and game.player.y == sy:
                game.main_loop(action=">", render_to_stdout=False)
                telemetry["descend"]["reached_depth"] = game.state.depth
                telemetry["descend"]["ok"] = (game.state.depth >= 2)
            else:
                telemetry["errors"].append("Could not navigate to stairs (blocked) -- descent skipped")
        except TypeError as te:
            telemetry["errors"].append(f"TypeError on descend: {te}")

        # --- Verdict ---
        no_type_errors = telemetry["combat"]["type_errors"] == 0
        all_int = all(v == "int" for v in telemetry["equipped_field_types"].values())
        player_int = (telemetry["player_bonus_types"].get("to_hit_bonus") == "int"
                      and telemetry["player_bonus_types"].get("damage_bonus") == "int")
        combat_ran = telemetry["combat"]["attacks_resolved"] > 0
        telemetry["verdict"] = "PASS" if (no_type_errors and all_int and player_int and combat_ran) else "FAIL"

    except Exception as e:  # noqa: BLE001
        telemetry["errors"].append(f"{type(e).__name__}: {e}")
        telemetry["verdict"] = "FAIL"

    telemetry["finished_at"] = time.time()
    out_path = Path("playtest/playtest_telemetry.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w") as f:
        json.dump(telemetry, f, indent=2)
    print(json.dumps(telemetry, indent=2))
    return telemetry["verdict"]


if __name__ == "__main__":
    verdict = main()
    sys.exit(0 if verdict == "PASS" else 1)
