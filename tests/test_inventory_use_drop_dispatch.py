"""
Regression test for the inventory USE (U) / DROP (D) key-dispatch bug.

This test drives the REAL Game.show_inventory() key-dispatch loop with synthetic
tcod.event.KeyDown events (mirroring the Play Tester harness
playtest/repro_inventory_use_drop.py). It does NOT bypass the dispatch via the
command layer -- that is exactly why the earlier regression slipped through.

Root cause (commit 0bd96f1): the D and U key handlers in show_inventory() were
mis-indented -- nested INSIDE the `elif event.sym in (RETURN, KP_ENTER):` branch's
inner `if self.player and self.player.inventory:` block -- so they were unreachable
from the top-level key chain. Pressing D/U did nothing; only RETURN (equip) worked.

This test asserts that pressing U consumes/uses the selected item and pressing D
drops it, and that the D/U handlers are structural siblings of the RETURN elif
(checked with the AST, not source line numbers).
"""
import ast
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tcod
import darkdelve
from darkdelve import Game, Item, ItemType


def key(sym):
    scancode = getattr(tcod.event.Scancode, sym.name, tcod.event.Scancode.ESCAPE)
    return tcod.event.KeyDown(scancode=scancode, sym=sym, mod=tcod.event.Modifier.NONE)


def make_scripted_queue(events):
    """Return a _wait_for_events replacement that yields one scripted event per
    call, then an ESCAPE to close the inventory."""
    queue = list(events)

    def _wait_for_events():
        if queue:
            return [queue.pop(0)]
        return [key(tcod.event.KeySym.ESCAPE)]

    return _wait_for_events


DARKDELVE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "darkdelve.py"
)


class TestInventoryUseDropDispatch(unittest.TestCase):
    """Drive the real show_inventory() dispatch with synthetic D/U key events."""

    def setUp(self):
        self.game = Game()
        self.game.initialize()
        # Headless: skip the actual inventory rendering.
        self.game.render_inventory = lambda: None

    # ---- TEST A: U (use) dispatch via real show_inventory() ----
    def test_use_key_dispatch_consumes_potion_and_heals(self):
        inv = self.game.player.inventory
        inv.items.clear()
        potion = Item(id="potion_heal", name="Health Potion",
                      item_type=ItemType.POTION, special_effect="heal",
                      effect_strength=20)
        inv.add_item(potion)
        self.game.player.hp = 5
        hp_before = self.game.player.hp

        self.game._wait_for_events = make_scripted_queue([key(tcod.event.KeySym.U)])
        self.game.show_inventory()

        # Potion must be consumed (removed from inventory) and player healed.
        self.assertNotIn(potion, inv.items, "U key should consume the potion")
        self.assertGreater(self.game.player.hp, hp_before,
                           "U key should apply the potion's heal effect")

    # ---- TEST B: D (drop) dispatch via real show_inventory() ----
    def test_drop_key_dispatch_removes_item_and_spawns_on_ground(self):
        inv = self.game.player.inventory
        inv.items.clear()
        misc = Item(id="misc_coin", name="Gold Coin", item_type=ItemType.MISC)
        inv.add_item(misc)

        self.game._wait_for_events = make_scripted_queue([key(tcod.event.KeySym.D)])
        self.game.show_inventory()

        # Item must be removed from inventory and dropped onto the ground.
        self.assertNotIn(misc, inv.items, "D key should remove the item from inventory")
        dropped = any(getattr(e, "item", None) is misc for e in self.game.entities)
        self.assertTrue(dropped, "D key should spawn the dropped item on the ground")

    # ---- TEST C: RETURN (equip) dispatch still works (control) ----
    def test_return_key_dispatch_equips_weapon(self):
        inv = self.game.player.inventory
        inv.items.clear()
        weapon = Item(id="sword_001", name="Iron Sword", item_type=ItemType.WEAPON)
        inv.add_item(weapon)

        self.game._wait_for_events = make_scripted_queue([key(tcod.event.KeySym.RETURN)])
        self.game.show_inventory()

        self.assertTrue(weapon.equipped, "RETURN key should equip the selected weapon")

    # ---- STRUCTURAL CHECK: D/U are siblings of the RETURN elif ----
    def test_d_and_u_handlers_are_top_level_siblings_of_return(self):
        with open(DARKDELVE_PATH) as f:
            tree = ast.parse(f.read())

        game_cls = next(
            node for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name == "Game"
        )
        show_inventory = next(
            node for node in game_cls.body
            if isinstance(node, ast.FunctionDef) and node.name == "show_inventory"
        )

        def keys_in(test):
            return {
                node.attr
                for node in ast.walk(test)
                if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == "KeySym"
            }

        def handler(key):
            matches = [
                node for node in ast.walk(show_inventory)
                if isinstance(node, ast.If) and key in keys_in(node.test)
            ]
            self.assertEqual(len(matches), 1, f"expected exactly one {key} handler")
            return matches[0]

        return_handler = handler("RETURN")
        for key in ("D", "U"):
            self.assertEqual(
                handler(key).col_offset,
                return_handler.col_offset,
                f"KeySym.{key} must be a sibling of the RETURN elif, not nested",
            )


if __name__ == "__main__":
    unittest.main()
