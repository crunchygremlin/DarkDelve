#!/usr/bin/env python3
"""
Regression tests for DD-USE-001: LLM-generated food/consumables must actually
apply their effect when used.

Root cause: `ContentGenerator.generate_items()` stored the LLM `special` field
verbatim on the `Item` (free text like "Restores 4d6 + 4 hit points when
consumed.") with `effect_strength=0`. `Item.effect` then returned that raw text
instead of a "keyword+value" string, so `Player.use_item()` ->
`_apply_effect_from_string()` failed to parse it and applied NO effect -- while
still consuming the (food) item. Players saw "u doesn't work / can't eat food."

Fix: normalize LLM free-text `special` fields into "keyword+value" effect
strings in `generate_items()` via `_normalize_special_effect()`, plus a
defensive guard in `use_item()` that refuses to consume an item when its effect
string is non-empty but unparseable.
"""

import unittest
import json
import sys
import os

# Add the parent directory to the path to import darkdelve
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from darkdelve import (
    Entity, Item, Inventory, ItemType, ContentGenerator,
    _normalize_special_effect,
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


# LLM-style food item with free-text special and null strength (the bug case).
LLM_FOOD_JSON = json.dumps({
    "items": [
        {
            "name": "Food Ration of Strength",
            "type": "food",
            "special": "Restores 4d6 + 4 hit points when consumed.",
            "strength": None,
        }
    ]
})


class TestNormalizeSpecialEffect(unittest.TestCase):
    """Unit tests for the _normalize_special_effect normalization helper."""

    def test_free_text_heal(self):
        kw, strength = _normalize_special_effect(
            "Restores 4d6 + 4 hit points when consumed.", ItemType.POTION, None)
        self.assertEqual(kw, "heal")
        self.assertIsInstance(strength, int)
        self.assertGreater(strength, 0)

    def test_free_text_food(self):
        kw, strength = _normalize_special_effect(
            "A meal that restores 10 nutrition.", ItemType.FOOD, None)
        self.assertEqual(kw, "nutrition")
        self.assertGreater(strength, 0)

    def test_empty_special_on_food_defaults_to_nutrition(self):
        kw, strength = _normalize_special_effect(None, ItemType.FOOD, None)
        self.assertEqual(kw, "nutrition")
        self.assertGreater(strength, 0)  # default 300

    def test_already_formed_unchanged(self):
        kw, strength = _normalize_special_effect("heal+20", ItemType.POTION, None)
        self.assertEqual(kw, "heal")
        self.assertEqual(strength, 20)

    def test_dice_expression_averaged(self):
        # 4d6 + 4 -> round(4 * 3.5) + 4 = 18
        kw, strength = _normalize_special_effect(
            "Restores 4d6 + 4 hit points.", ItemType.POTION, None)
        self.assertEqual(kw, "heal")
        self.assertEqual(strength, 18)


class TestGenerateItemsEffectNormalization(unittest.TestCase):
    """Items built from cached LLM JSON must have a usable effect string."""

    def _generate(self, payload):
        config = {"llm": {"cache_enabled": True, "model": "test"}}
        gen = ContentGenerator(_FakeOllama(), _FakeCache(payload), config)
        return gen.generate_items("test")

    def test_llm_food_normalized_to_nutrition_effect(self):
        items = self._generate(LLM_FOOD_JSON)
        self.assertTrue(len(items) >= 1)
        food = items[0]
        self.assertEqual(food.item_type, ItemType.FOOD)
        # Free text must become a valid 'keyword+value' effect string.
        self.assertEqual(food.special_effect, "nutrition")
        self.assertGreater(food.effect_strength, 0)
        self.assertEqual(food.effect, f"nutrition+{food.effect_strength}")


class TestGenerateItemsTypeMapping(unittest.TestCase):
    """H3: non-enum LLM type strings must map to a sensible ItemType."""

    def _generate(self, payload):
        config = {"llm": {"cache_enabled": True, "model": "test"}}
        gen = ContentGenerator(_FakeOllama(), _FakeCache(payload), config)
        return gen.generate_items("test")

    def test_consumable_maps_to_potion(self):
        payload = json.dumps({
            "items": [{"name": "Elixir", "type": "consumable", "special": "heal+10"}]
        })
        items = self._generate(payload)
        self.assertEqual(items[0].item_type, ItemType.POTION)

    def test_food_type_still_food(self):
        payload = json.dumps({
            "items": [{"name": "Ration", "type": "food", "special": "nutrition+300"}]
        })
        items = self._generate(payload)
        self.assertEqual(items[0].item_type, ItemType.FOOD)


class TestUseItemAppliesEffect(unittest.TestCase):
    """End-to-end: using an LLM food item nourishes the player and is consumed."""

    def _make_player(self):
        return Entity(inventory=Inventory(max_weight=100))

    def test_llm_food_applies_nutrition_and_is_consumed(self):
        config = {"llm": {"cache_enabled": True, "model": "test"}}
        gen = ContentGenerator(_FakeOllama(), _FakeCache(LLM_FOOD_JSON), config)
        food = gen.generate_items("test")[0]

        player = self._make_player()
        start_nutrition = player.nutrition
        player.add_item(food)

        result = player.use_item(food)

        self.assertTrue(result)
        self.assertGreater(player.nutrition, start_nutrition)
        # Consumable food is removed after use.
        self.assertEqual(player.get_item_count(food.id), 0)

    def test_defensive_guard_unparseable_not_consumed(self):
        # An item whose effect string is non-empty but unparseable must NOT be
        # silently consumed; use_item returns False and the item remains.
        player = self._make_player()
        bad = Item(
            id="bad_potion", name="Mystery Brew", item_type=ItemType.POTION,
            symbol="!", special_effect="gobbledygook", effect_strength=0,
        )
        player.add_item(bad)

        result = player.use_item(bad)

        self.assertFalse(result)
        self.assertEqual(player.get_item_count(bad.id), 1)


if __name__ == "__main__":
    unittest.main()
