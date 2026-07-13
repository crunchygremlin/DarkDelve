#!/usr/bin/env python3
"""
Regression test for CRITICAL crash: LLM-generated item data cached as strings
reached combat math and crashed with
`TypeError: unsupported operand type(s) for +: 'int' and 'str'`.

Root cause: `ContentGenerator.generate_items()` built `Item` objects directly
from cached JSON with NO type coercion, and the `Item` dataclass did not
enforce int types at runtime. Numeric fields (`weight`, `value`, `damage`,
`defense`, `to_hit`, `strength`) could be strings like "+3", "2 lbs",
"5000 gold", "1d8 + 4 slashing", "", or None.

Fix: module-level `_coerce_int()` robustly coerces these to int at item
construction time, guaranteeing combat math never receives a str.
"""

import unittest
import json
import sys
import os

# Add the parent directory to the path to import darkdelve
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from darkdelve import (
    Entity, Item, Inventory, CombatResolver, CombatEvent,
    ItemType, EquipmentSlot, ContentGenerator, _coerce_int,
)


# ---------------------------------------------------------------------------
# Fake collaborators so we can drive generate_items() deterministically
# without touching the network or the real on-disk cache.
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


# Representative LLM-style item JSON (numeric fields stored as strings).
LLM_ITEM_JSON = json.dumps({
    "items": [
        {
            "name": "Cursed Blade",
            "type": "weapon",
            "weight": "2 lbs",
            "value": "5000 gold",
            "damage": "1d8 + 4 slashing",   # DICE EXPRESSION, not a bonus int
            "defense": "",                  # empty string
            "to_hit": "+3",                 # noisy string
            "strength": None,               # null
            "special": "none",
            "description": "A blade of misfortune."
        }
    ]
})


class TestCoerceIntHelper(unittest.TestCase):
    """Unit tests for the _coerce_int coercion helper."""

    def test_plain_int_passthrough(self):
        self.assertEqual(_coerce_int(15), 15)

    def test_none_returns_default(self):
        self.assertEqual(_coerce_int(None), 0)
        self.assertEqual(_coerce_int(None, 5), 5)

    def test_empty_string_returns_default(self):
        self.assertEqual(_coerce_int(""), 0)
        self.assertEqual(_coerce_int("   ", 7), 7)

    def test_plus_noise_stripped(self):
        self.assertEqual(_coerce_int("+3"), 3)
        self.assertEqual(_coerce_int("+4"), 4)

    def test_weight_noise_stripped(self):
        self.assertEqual(_coerce_int("2 lbs"), 2)
        self.assertEqual(_coerce_int("3.5"), 3)  # float floors to int

    def test_value_noise_stripped(self):
        self.assertEqual(_coerce_int("5000 gold"), 5000)
        self.assertEqual(_coerce_int("5,000"), 5000)  # commas stripped

    def test_dice_expression_returns_default(self):
        # Dice expressions are NOT plain bonuses -> coerce to 0 (default)
        self.assertEqual(_coerce_int("1d8 + 4 slashing"), 0)
        self.assertEqual(_coerce_int("d12+3"), 0)

    def test_non_numeric_string_returns_default(self):
        self.assertEqual(_coerce_int("abc"), 0)

    def test_result_is_always_int(self):
        for v in ["+3", "2 lbs", "5000 gold", "", None, "1d8 + 4 slashing", 15, 2.5]:
            self.assertIsInstance(_coerce_int(v), int)


class TestGenerateItemsCoercion(unittest.TestCase):
    """Items built from cached LLM JSON must have int numeric fields."""

    def _generate(self):
        config = {"llm": {"cache_enabled": True, "model": "test"}}
        gen = ContentGenerator(_FakeOllama(), _FakeCache(LLM_ITEM_JSON), config)
        return gen.generate_items("cursed")

    def test_all_numeric_fields_are_int(self):
        items = self._generate()
        self.assertTrue(len(items) >= 1)
        item = items[0]
        for field in ("to_hit_bonus", "damage_bonus", "defense_bonus",
                      "weight", "value", "effect_strength"):
            with self.subTest(field=field):
                self.assertIsInstance(getattr(item, field), int,
                                      f"{field} should be int, got {type(getattr(item, field))}")

    def test_dice_damage_becomes_zero_not_garbage(self):
        items = self._generate()
        # "1d8 + 4 slashing" is a dice expression -> damage_bonus must be 0
        self.assertEqual(items[0].damage_bonus, 0)

    def test_noise_values_coerced_correctly(self):
        item = self._generate()[0]
        self.assertEqual(item.to_hit_bonus, 3)    # "+3"
        self.assertEqual(item.weight, 2)          # "2 lbs"
        self.assertEqual(item.value, 5000)        # "5000 gold"
        self.assertEqual(item.defense_bonus, 0)   # ""
        self.assertEqual(item.effect_strength, 0) # None


class TestResolveAttackWithStringItems(unittest.TestCase):
    """Combat math must not crash when items came from LLM string data."""

    def _make_attacker_with_llm_item(self):
        config = {"llm": {"cache_enabled": True, "model": "test"}}
        gen = ContentGenerator(_FakeOllama(), _FakeCache(LLM_ITEM_JSON), config)
        items = gen.generate_items("cursed")
        weapon = items[0]

        attacker = Entity(
            x=5, y=5, char="@", name="Hero", blocks=True,
            hp=20, max_hp=20, power=10, defense=5, speed=100,
            inventory=Inventory(max_weight=100),
        )
        attacker.inventory.add_item(weapon)
        attacker.inventory.equip(weapon.id, EquipmentSlot.MAIN_HAND)
        return attacker, weapon

    def test_resolve_attack_returns_valid_event_no_crash(self):
        attacker, _ = self._make_attacker_with_llm_item()
        defender = Entity(
            x=6, y=5, char="g", name="Goblin", blocks=True,
            hp=10, max_hp=10, power=3, defense=1, speed=50,
            inventory=Inventory(max_weight=100),
        )
        # This previously raised TypeError: unsupported operand type(s)
        # for +: 'int' and 'str' at darkdelve.py:1028 / 1041.
        event = CombatResolver.resolve_attack(attacker, defender, weapon_dice="1d6")
        self.assertIsInstance(event, CombatEvent)
        self.assertIsInstance(event.total_roll, int)
        self.assertIsInstance(event.damage, int)
        self.assertIsInstance(attacker.to_hit_bonus, int)
        self.assertIsInstance(attacker.damage_bonus, int)


if __name__ == "__main__":
    unittest.main()
