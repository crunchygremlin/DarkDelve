#!/usr/bin/env python3
"""
DD-USE-001 VERIFICATION harness (read-only; does NOT modify darkdelve.py).

Empirically verifies the Debugger's food/consumable use fix end-to-end by
driving the REAL Game.show_inventory() key-dispatch loop with synthetic tcod
KeyDown events (same headless pattern as playtest/telemetry_use_key_rootcause.py).

For each case we open inventory, select the item, press U, and record:
  - item removed?  - nutrition/hp changed?  - message?  - use_item return?

Cases:
  1. LLM FOOD free-text  -> normalized nutrition+18, nutrition +18, removed
  2. LLM POTION free-text -> normalized heal+<int>, hp +, removed
  3. Hardcoded Ration (nutrition+300) -> regression, nutrition +300, removed
  4. Defensive guard: special="!!!garbage###" -> use_item False, item KEPT
  5. H3: item dict type="consumable" -> ItemType.POTION (not MISC, no crash)

Telemetry -> playtest/telemetry_use_key_verify.json
"""

import sys
import os
import json
import time
import traceback
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tcod
from darkdelve import Game, Item, ItemType, ContentGenerator, Entity, Inventory


# ---------------------------------------------------------------------------
# Fake collaborators so we can drive generate_items() deterministically
# (mirrors tests/test_item_use_food.py) without network or on-disk cache.
# ---------------------------------------------------------------------------
class _FakeCache:
    def __init__(self, payload):
        self.payload = payload

    def get(self, key, prompt):
        return self.payload

    def set(self, key, prompt, value, model):
        pass


class _FakeOllama:
    def generate_json(self, *args, **kwargs):
        return None


def make_generator(payload):
    config = {"llm": {"cache_enabled": True, "model": "test"}}
    return ContentGenerator(_FakeOllama(), _FakeCache(payload), config)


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


def drive_U(g, item):
    """Open inventory, select item (index 0), press U. Returns messages."""
    g.player.inventory.items.clear()
    g.player.inventory.add_item(item)
    g._wait_for_events = scripted_queue([key(tcod.event.KeySym.U)])
    g.show_inventory()
    return list(g.message_log)[-3:]


def main():
    telemetry = {
        "task": "DD-USE-001-VERIFY",
        "started_at": time.time(),
        "boot_ok": False,
        "cases": {},
        "errors": [],
        "verdict": "UNKNOWN",
    }
    try:
        g = boot()
        telemetry["boot_ok"] = True
        inv = g.player.inventory

        # ------------------------------------------------------------------
        # CASE 1: LLM-style FOOD free text via generate_items() path.
        # ------------------------------------------------------------------
        inv.items.clear()
        g.player.nutrition = 100
        gen = make_generator(json.dumps({
            "items": [{
                "name": "Food Ration of Strength",
                "type": "food",
                "special": "Restores 4d6 + 4 hit points when consumed.",
                "strength": None,
            }]
        }))
        food = gen.generate_items("test")[0]
        nutr_before = g.player.nutrition
        msgs = drive_U(g, food)
        nutr_after = g.player.nutrition
        telemetry["cases"]["case_1_llm_food"] = {
            "item_type": food.item_type.name,
            "special_effect": food.special_effect,
            "effect_strength": food.effect_strength,
            "computed_effect": food.effect,
            "nutrition_before": nutr_before,
            "nutrition_after": nutr_after,
            "nutrition_delta": nutr_after - nutr_before,
            "item_removed": food not in inv.items,
            "messages": msgs,
            "verdict": "PASS" if (food not in inv.items
                                  and nutr_after - nutr_before == 18) else "FAIL",
        }

        # ------------------------------------------------------------------
        # CASE 2: LLM-style POTION free text via generate_items() path.
        # ------------------------------------------------------------------
        inv.items.clear()
        g.player.hp = 5
        gen2 = make_generator(json.dumps({
            "items": [{
                "name": "Healing Brew",
                "type": "potion",
                "special": "Restores 3d8 hit points.",
                "strength": None,
            }]
        }))
        potion = gen2.generate_items("test")[0]
        hp_before = g.player.hp
        msgs = drive_U(g, potion)
        hp_after = g.player.hp
        telemetry["cases"]["case_2_llm_potion"] = {
            "item_type": potion.item_type.name,
            "special_effect": potion.special_effect,
            "effect_strength": potion.effect_strength,
            "computed_effect": potion.effect,
            "hp_before": hp_before,
            "hp_after": hp_after,
            "hp_delta": hp_after - hp_before,
            "item_removed": potion not in inv.items,
            "messages": msgs,
            "verdict": "PASS" if (potion not in inv.items
                                  and hp_after > hp_before) else "FAIL",
        }

        # ------------------------------------------------------------------
        # CASE 3: Hardcoded Ration (nutrition+300) regression check.
        # ------------------------------------------------------------------
        inv.items.clear()
        g.player.nutrition = 100
        ration = Item("ration_3", "Ration (3)", ItemType.FOOD, ",", 2, 10,
                      special_effect="nutrition", effect_strength=300)
        nutr_before = g.player.nutrition
        msgs = drive_U(g, ration)
        nutr_after = g.player.nutrition
        telemetry["cases"]["case_3_hardcoded_ration"] = {
            "computed_effect": ration.effect,
            "nutrition_before": nutr_before,
            "nutrition_after": nutr_after,
            "nutrition_delta": nutr_after - nutr_before,
            "item_removed": ration not in inv.items,
            "messages": msgs,
            "verdict": "PASS" if (ration not in inv.items
                                  and nutr_after - nutr_before == 300) else "FAIL",
        }

        # ------------------------------------------------------------------
        # CASE 4: Defensive guard - non-empty unparseable effect.
        # ------------------------------------------------------------------
        inv.items.clear()
        g.player.nutrition = 100
        g.player.hp = 5
        bad = Item("bad_potion", "Mystery Brew", ItemType.POTION, "!",
                   special_effect="!!!garbage###", effect_strength=0)
        nutr_before = g.player.nutrition
        hp_before = g.player.hp
        msgs = drive_U(g, bad)  # player-facing: should say "Cannot use ..."
        nutr_after = g.player.nutrition
        hp_after = g.player.hp
        # Capture the boolean return of use_item explicitly (item still present).
        direct_return = g.player.use_item(bad)
        telemetry["cases"]["case_4_defensive_guard"] = {
            "computed_effect": bad.effect,
            "use_item_return": direct_return,
            "nutrition_before": nutr_before,
            "nutrition_after": nutr_after,
            "hp_before": hp_before,
            "hp_after": hp_after,
            "item_removed": bad not in inv.items,
            "item_kept": bad in inv.items,
            "messages": msgs,
            "verdict": "PASS" if (direct_return is False
                                  and bad in inv.items
                                  and nutr_after == nutr_before
                                  and hp_after == hp_before) else "FAIL",
        }

        # ------------------------------------------------------------------
        # CASE 5: H3 type mapping - dict type="consumable" -> POTION.
        # ------------------------------------------------------------------
        inv.items.clear()
        g.player.hp = 5
        gen5 = make_generator(json.dumps({
            "items": [{
                "name": "Elixir",
                "type": "consumable",
                "special": "heal+10",
            }]
        }))
        cons = gen5.generate_items("test")[0]
        hp_before = g.player.hp
        msgs = drive_U(g, cons)  # also confirm it is usable (heal)
        hp_after = g.player.hp
        telemetry["cases"]["case_5_consumable_type"] = {
            "item_type": cons.item_type.name,
            "special_effect": cons.special_effect,
            "effect_strength": cons.effect_strength,
            "computed_effect": cons.effect,
            "hp_before": hp_before,
            "hp_after": hp_after,
            "item_removed": cons not in inv.items,
            "messages": msgs,
            "verdict": "PASS" if (cons.item_type == ItemType.POTION
                                  and cons not in inv.items
                                  and hp_after > hp_before) else "FAIL",
        }

        # ------------------------------------------------------------------
        # Overall verdict
        # ------------------------------------------------------------------
        results = {k: v["verdict"] for k, v in telemetry["cases"].items()}
        all_pass = all(v == "PASS" for v in results.values())
        telemetry["verdict"] = "PASS" if all_pass else "FAIL"
        telemetry["case_verdicts"] = results

    except Exception as e:  # noqa: BLE001
        telemetry["errors"].append(f"{type(e).__name__}: {e}")
        telemetry["errors"].append(traceback.format_exc())
        telemetry["verdict"] = "ERROR"

    telemetry["finished_at"] = time.time()
    out = Path("playtest/telemetry_use_key_verify.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w") as f:
        json.dump(telemetry, f, indent=2)
    print(json.dumps(telemetry, indent=2))
    return telemetry["verdict"]


if __name__ == "__main__":
    main()
