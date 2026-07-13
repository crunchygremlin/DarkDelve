#!/usr/bin/env python3
"""
Post-fix verification harness for the inventory USE (U) / DROP (D) regression.

This is a CORRECTED version of playtest/repro_inventory_use_drop.py. The original
repro was written to demonstrate the pre-fix bug and has inverted verdict logic
plus a flaw: it never clears the player's starting inventory, so the added potion
lands at a non-zero index while `inventory_selection` defaults to 0. The U/D keys
then act on a different item, producing a false "BUG_REPRODUCED".

This harness mirrors the regression test (tests/test_inventory_use_drop_dispatch.py):
it clears the inventory so the target item is at index 0 (the default selection),
then drives the REAL Game.show_inventory() dispatch with synthetic tcod KeyDown
events and asserts U consumes+heals and D removes+spawns on ground.

Telemetry -> playtest/playtest_telemetry.json
"""

import sys
import os
import json
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tcod
from darkdelve import Game, Item, ItemType


def key(sym):
    scancode = getattr(tcod.event.Scancode, sym.name, tcod.event.Scancode.ESCAPE)
    return tcod.event.KeyDown(scancode=scancode, sym=sym, mod=tcod.event.Modifier.NONE)


def make_scripted_queue(events):
    queue = list(events)

    def _wait_for_events():
        if queue:
            return [queue.pop(0)]
        return [key(tcod.event.KeySym.ESCAPE)]

    return _wait_for_events


def main():
    telemetry = {
        "test": "verify_inventory_use_drop_fixed",
        "started_at": time.time(),
        "boot_ok": False,
        "tests": {},
        "errors": [],
        "verdict": "UNKNOWN",
    }

    try:
        game = Game()
        game.initialize()
        game.render_inventory = lambda: None  # headless
        telemetry["boot_ok"] = True

        inv = game.player.inventory

        # ---- TEST A: U (use) dispatch via real show_inventory() ----
        inv.items.clear()  # ensure potion is at index 0 (default selection)
        potion = Item(id="potion_heal", name="Health Potion",
                      item_type=ItemType.POTION, special_effect="heal",
                      effect_strength=20)
        inv.add_item(potion)
        game.player.hp = 5
        hp_before = game.player.hp
        count_before = len(inv.items)

        game._wait_for_events = make_scripted_queue([key(tcod.event.KeySym.U)])
        game.show_inventory()

        u_ok = (potion not in inv.items) and (game.player.hp > hp_before)
        telemetry["tests"]["A_use_dispatch"] = {
            "item_in_inventory_after": potion in inv.items,
            "inventory_count_before": count_before,
            "inventory_count_after": len(inv.items),
            "hp_before": hp_before,
            "hp_after": game.player.hp,
            "verdict": "OK" if u_ok else "FAIL",
        }

        # ---- TEST B: D (drop) dispatch via real show_inventory() ----
        inv.items.clear()
        misc = Item(id="misc_coin", name="Gold Coin", item_type=ItemType.MISC)
        inv.add_item(misc)
        count_before_d = len(inv.items)

        game._wait_for_events = make_scripted_queue([key(tcod.event.KeySym.D)])
        game.show_inventory()

        dropped_on_ground = any(getattr(e, "item", None) is misc for e in game.entities)
        d_ok = (misc not in inv.items) and dropped_on_ground
        telemetry["tests"]["B_drop_dispatch"] = {
            "item_in_inventory_after": misc in inv.items,
            "inventory_count_before": count_before_d,
            "inventory_count_after": len(inv.items),
            "spawned_on_ground": dropped_on_ground,
            "verdict": "OK" if d_ok else "FAIL",
        }

        # ---- TEST C: RETURN (equip) still works (control) ----
        inv.items.clear()
        weapon = Item(id="sword_001", name="Iron Sword", item_type=ItemType.WEAPON)
        inv.add_item(weapon)
        game._wait_for_events = make_scripted_queue([key(tcod.event.KeySym.RETURN)])
        game.show_inventory()
        c_ok = weapon.equipped
        telemetry["tests"]["C_return_dispatch"] = {
            "weapon_equipped_after_return": weapon.equipped,
            "verdict": "RETURN_OK" if c_ok else "RETURN_FAIL",
        }

        # ---- Overall verdict ----
        a_ok = telemetry["tests"]["A_use_dispatch"]["verdict"] == "OK"
        b_ok = telemetry["tests"]["B_drop_dispatch"]["verdict"] == "OK"
        c_ok = telemetry["tests"]["C_return_dispatch"]["verdict"] == "RETURN_OK"
        telemetry["verdict"] = "PASS_FIX_VERIFIED" if (a_ok and b_ok and c_ok) else "FAIL"

    except Exception as e:  # noqa: BLE001
        import traceback
        telemetry["errors"].append(f"{type(e).__name__}: {e}")
        telemetry["errors"].append(traceback.format_exc())
        telemetry["verdict"] = "ERROR"

    telemetry["finished_at"] = time.time()
    out_path = Path("playtest/playtest_telemetry.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w") as f:
        json.dump(telemetry, f, indent=2)
    print(json.dumps(telemetry, indent=2))
    return telemetry["verdict"]


if __name__ == "__main__":
    verdict = main()
    sys.exit(0 if verdict == "PASS_FIX_VERIFIED" else 1)
