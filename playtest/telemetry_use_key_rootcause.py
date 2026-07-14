#!/usr/bin/env python3
"""
DD-USE-001 root-cause harness (read-only; does NOT modify darkdelve.py).

Drives the REAL Game.show_inventory() key-dispatch loop with synthetic tcod
KeyDown events (no MCP server needed) to empirically test four hypotheses
about why pressing 'u' fails to eat food:

  H1: 'u' on the MAIN screen is unbound -> no-op.
  H2: Inside inventory, U works for hardcoded rations but FAILS for
      LLM-generated food (free-text special_effect, strength=0/None).
  H3: A "consumable"-typed item falls through to "not usable" (latent bug).
  H4: A runtime exception breaks the inventory loop silently.

Telemetry -> playtest/telemetry_use_key_rootcause.json
"""

import sys
import os
import json
import time
import traceback
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tcod
from darkdelve import Game, Item, ItemType


def key(sym):
    scancode = getattr(tcod.event.Scancode, sym.name, tcod.event.Scancode.ESCAPE)
    return tcod.event.KeyDown(scancode=scancode, sym=sym, mod=tcod.event.Modifier.NONE)


def scripted_queue(events):
    q = list(events)

    def _wait():
        if q:
            return [q.pop(0)]
        return [key(tcod.event.KeySym.ESCAPE)]

    return _wait


def boot():
    g = Game()
    g.initialize()
    g.render_inventory = lambda: None  # headless
    g.render_character = lambda: None
    return g


def main():
    telemetry = {
        "task": "DD-USE-001",
        "started_at": time.time(),
        "boot_ok": False,
        "tests": {},
        "errors": [],
        "verdict": "UNKNOWN",
    }
    try:
        g = boot()
        telemetry["boot_ok"] = True
        inv = g.player.inventory

        # ------------------------------------------------------------------
        # H1: 'u' on the MAIN game screen (not in inventory) is unbound.
        # ------------------------------------------------------------------
        inv.items.clear()
        ration = Item("ration_3", "Ration (3)", ItemType.FOOD, ",", 2, 10,
                      special_effect="nutrition", effect_strength=300)
        inv.add_item(ration)
        nutr_before = getattr(g.player, "nutrition", None)
        inv_before = len(inv.items)
        u_event = key(tcod.event.KeySym.U)
        ret = g.input_handler.handle_event(
            u_event, g.player, g.dungeon_map, g.entities, g.state, g)
        telemetry["tests"]["H1_main_screen_u"] = {
            "handle_event_returned": ret,
            "inventory_count_before": inv_before,
            "inventory_count_after": len(inv.items),
            "item_still_present": ration in inv.items,
            "nutrition_before": nutr_before,
            "nutrition_after": getattr(g.player, "nutrition", None),
            "verdict": "CONFIRMED_NOOP" if (ret is False and ration in inv.items) else "UNEXPECTED",
        }
        inv.remove_item(ration.id)

        # ------------------------------------------------------------------
        # CONTROL: hardcoded Ration (ItemType.FOOD, nutrition+300) via U.
        # Lower nutrition first so a correctly-applied effect is observable.
        # ------------------------------------------------------------------
        inv.items.clear()
        g.player.nutrition = 100
        ration = Item("ration_3", "Ration (3)", ItemType.FOOD, ",", 2, 10,
                      special_effect="nutrition", effect_strength=300)
        inv.add_item(ration)
        nutr_before = getattr(g.player, "nutrition", 0)
        g._wait_for_events = scripted_queue([key(tcod.event.KeySym.U)])
        g.show_inventory()
        telemetry["tests"]["control_hardcoded_ration"] = {
            "effect_string": ration.effect,
            "nutrition_before": nutr_before,
            "nutrition_after": getattr(g.player, "nutrition", 0),
            "item_removed": ration not in inv.items,
            "messages": list(g.message_log)[-3:],
            "verdict": "OK" if (ration not in inv.items and getattr(g.player, "nutrition", 0) > nutr_before) else "FAIL",
        }
        inv.remove_item(ration.id)

        # ------------------------------------------------------------------
        # H2: LLM-generated food (free-text special_effect, strength=0).
        # Replicates exactly what generate_items() builds from cache/content.db
        # for "Food Ration of Strength" (type=food, special=free text, strength=None).
        # ------------------------------------------------------------------
        inv.items.clear()
        g.player.nutrition = 100
        llm_food = Item(
            id="food_ration_strength",
            name="Food Ration of Strength",
            item_type=ItemType.FOOD,
            symbol=",",
            weight=1,
            value=10,
            special_effect="Restores 4d6 + 4 hit points when consumed.",
            effect_strength=0,  # _coerce_int(None) -> 0
        )
        inv.add_item(llm_food)
        nutr_before = getattr(g.player, "nutrition", 0)
        hp_before = getattr(g.player, "hp", 0)
        effect_str = llm_food.effect  # what use_item will actually receive
        g._wait_for_events = scripted_queue([key(tcod.event.KeySym.U)])
        g.show_inventory()
        telemetry["tests"]["H2_llm_food_freetext"] = {
            "item_type": llm_food.item_type.name,
            "special_effect": llm_food.special_effect,
            "effect_strength": llm_food.effect_strength,
            "computed_effect_string": effect_str,
            "nutrition_before": nutr_before,
            "nutrition_after": getattr(g.player, "nutrition", 0),
            "hp_before": hp_before,
            "hp_after": getattr(g.player, "hp", 0),
            "item_removed": llm_food not in inv.items,
            "messages": list(g.message_log)[-3:],
            "verdict": "BUG_REPRODUCED" if (llm_food not in inv.items
                                            and getattr(g.player, "nutrition", 0) == nutr_before
                                            and getattr(g.player, "hp", 0) == hp_before) else "OK",
        }
        inv.remove_item(llm_food.id)

        # ------------------------------------------------------------------
        # H2b: LLM food with special_effect=None (LLM omitted the field).
        # ------------------------------------------------------------------
        inv.items.clear()
        g.player.nutrition = 100
        llm_food2 = Item(
            id="food_no_special",
            name="Mystery Meal",
            item_type=ItemType.FOOD,
            symbol=",",
            weight=1,
            value=10,
            special_effect=None,
            effect_strength=0,
        )
        inv.add_item(llm_food2)
        nutr_before = getattr(g.player, "nutrition", 0)
        effect_str2 = llm_food2.effect
        g._wait_for_events = scripted_queue([key(tcod.event.KeySym.U)])
        g.show_inventory()
        telemetry["tests"]["H2b_llm_food_no_special"] = {
            "computed_effect_string": effect_str2,
            "nutrition_before": nutr_before,
            "nutrition_after": getattr(g.player, "nutrition", 0),
            "item_removed": llm_food2 not in inv.items,
            "verdict": "BUG_REPRODUCED" if (llm_food2 not in inv.items
                                            and getattr(g.player, "nutrition", 0) == nutr_before) else "OK",
        }
        inv.remove_item(llm_food2.id)

        # ------------------------------------------------------------------
        # H3 (latent): item typed "consumable" -> ItemType("consumable") raises
        # ValueError -> fallback to MISC -> U says "not usable" and item kept.
        # ------------------------------------------------------------------
        inv.items.clear()
        consumable_item = Item(
            id="cons_1", name="Mystery Consumable", item_type=ItemType.MISC,
            symbol="*", special_effect="nutrition", effect_strength=300)
        inv.add_item(consumable_item)
        before = len(inv.items)
        g._wait_for_events = scripted_queue([key(tcod.event.KeySym.U)])
        g.show_inventory()
        telemetry["tests"]["H3_consumable_misc"] = {
            "item_type": consumable_item.item_type.name,
            "item_still_present": consumable_item in inv.items,
            "inventory_before": before,
            "inventory_after": len(inv.items),
            "messages": list(g.message_log)[-3:],
            "verdict": "LATENT_BUG" if consumable_item in inv.items else "OK",
        }
        inv.remove_item(consumable_item.id)

        # ------------------------------------------------------------------
        # Overall verdict
        # ------------------------------------------------------------------
        h1 = telemetry["tests"]["H1_main_screen_u"]["verdict"] == "CONFIRMED_NOOP"
        ctrl = telemetry["tests"]["control_hardcoded_ration"]["verdict"] == "OK"
        h2 = telemetry["tests"]["H2_llm_food_freetext"]["verdict"] == "BUG_REPRODUCED"
        h2b = telemetry["tests"]["H2b_llm_food_no_special"]["verdict"] == "BUG_REPRODUCED"
        h3 = telemetry["tests"]["H3_consumable_misc"]["verdict"] == "LATENT_BUG"
        telemetry["verdict"] = {
            "H1_main_screen_u_unbound": h1,
            "control_hardcoded_ration_works": ctrl,
            "H2_llm_food_consumed_but_no_effect": h2,
            "H2b_llm_food_no_special_consumed_no_effect": h2b,
            "H3_consumable_falls_to_not_usable": h3,
            "CONFIRMED_ROOT_CAUSE": "H2" if (ctrl and h2) else "NONE",
        }

    except Exception as e:  # noqa: BLE001
        telemetry["errors"].append(f"{type(e).__name__}: {e}")
        telemetry["errors"].append(traceback.format_exc())
        telemetry["verdict"] = "ERROR"

    telemetry["finished_at"] = time.time()
    out = Path("playtest/telemetry_use_key_rootcause.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w") as f:
        json.dump(telemetry, f, indent=2)
    print(json.dumps(telemetry, indent=2))
    return telemetry["verdict"]


if __name__ == "__main__":
    main()
