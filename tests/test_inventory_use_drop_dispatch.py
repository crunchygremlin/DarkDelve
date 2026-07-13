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
drops it, and that the D/U handlers sit at the correct indentation (siblings of the
RETURN elif, NOT nested inside the `if self.player` block).
"""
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


def leading_spaces(line):
    return len(line) - len(line.lstrip(" "))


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

    # ---- STATIC INDENTATION CHECK: lock the fix in place ----
    def test_d_and_u_handlers_at_correct_indentation(self):
        with open(DARKDELVE_PATH) as f:
            lines = f.readlines()
        # 1-based line numbers (post-fix positions)
        l_return = lines[3480]   # 3481: elif event.sym in (RETURN, KP_ENTER)
        l_ifplayer = lines[3481]  # 3482: if self.player and self.player.inventory
        l_drop = lines[3491]      # 3492: elif event.sym == tcod.event.KeySym.D
        l_use = lines[3508]       # 3509: elif event.sym == tcod.event.KeySym.U

        ind_return = leading_spaces(l_return)
        ind_ifplayer = leading_spaces(l_ifplayer)
        ind_drop = leading_spaces(l_drop)
        ind_use = leading_spaces(l_use)

        # D/U must be siblings of the RETURN elif (same indent), and must NOT be
        # nested inside the inner `if self.player...` block (which is deeper).
        self.assertEqual(ind_drop, ind_return,
                         "KeySym.D handler must be a sibling of the RETURN elif")
        self.assertEqual(ind_use, ind_return,
                         "KeySym.U handler must be a sibling of the RETURN elif")
        self.assertLess(ind_drop, ind_ifplayer,
                        "KeySym.D handler must NOT be nested in the `if self.player` block")
        self.assertLess(ind_use, ind_ifplayer,
                        "KeySym.U handler must NOT be nested in the `if self.player` block")


if __name__ == "__main__":
    unittest.main()
