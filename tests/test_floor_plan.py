"""Tests for DM floor intent, its validator, and point-budgeted loot."""

import random

from src.application.services.content_generator import ContentGenerator
from src.application.services.procedural_item_generator import ProceduralItemGenerator
from src.domain.services.floor_plan_director import FloorPlanDirector
from src.domain.value_objects.core_types import ItemType
from src.domain.value_objects.floor_plan import (
    GOAL_MAX_CHARS, TONE_MAX_CHARS, FloorPlan, item_count_for_floor,
    scale_spawn_count, validate_floor_plan,
)
from src.domain.value_objects.strategy_knobs import (
    current_knob_values, format_knobs_for_prompt, validate_knob_overrides,
)
from src.domain.value_objects.item_points import (
    item_point_budget, item_power_points, rarity_for_points,
)


class FakeAgent:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def design_floor_plan(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class TestFloorPlanValidation:
    def test_unknown_strategy_becomes_standard(self):
        assert validate_floor_plan({"strategy": "summon_dragon"}).strategy == "standard"

    def test_non_mapping_becomes_standard(self):
        for raw in (None, [], "gauntlet", 7):
            assert validate_floor_plan(raw) == FloorPlan.standard()

    def test_text_is_cleaned_and_bounded(self):
        plan = validate_floor_plan({
            "strategy": "quiet",
            "tone": "  cold   stone  ",
            "goal": "x" * 500,
        })
        assert plan.tone == "cold stone"
        assert len(plan.goal) == GOAL_MAX_CHARS
        assert len(plan.tone) <= TONE_MAX_CHARS

    def test_long_goal_cuts_on_a_word_boundary(self):
        goal = "Beware the echoes of the forgotten gods who still count every " * 3
        plan = validate_floor_plan({"strategy": "quiet", "goal": goal})
        assert len(plan.goal) <= GOAL_MAX_CHARS
        assert plan.goal.endswith("\u2026")
        assert not plan.goal[:-1].endswith(" ")

    def test_wrong_text_types_are_dropped(self):
        plan = validate_floor_plan({"strategy": "gauntlet", "tone": 5, "goal": ["x"]})
        assert plan.tone == ""
        assert plan.goal == ""

    def test_strategy_is_case_folded(self):
        assert validate_floor_plan({"strategy": " TREASURE_BAIT "}).strategy == "treasure_bait"


class TestApplyingAPlan:
    def test_standard_is_no_change(self):
        plan = FloorPlan.standard()
        assert scale_spawn_count(10, 1.0, plan) == 10
        assert item_count_for_floor(10, plan) == 10

    def test_pressure_quiets_the_floor(self):
        plan = FloorPlan.standard()
        assert scale_spawn_count(10, 0.18, plan) < scale_spawn_count(10, 1.0, plan)

    def test_spawn_count_stays_bounded(self):
        plan = FloorPlan.standard()
        assert scale_spawn_count(0, 1.0, plan) == 3
        assert scale_spawn_count(60, 1.0, plan) == 18

    def test_treasure_bait_trades_bodies_for_loot(self):
        plan = validate_floor_plan({"strategy": "treasure_bait"})
        assert scale_spawn_count(10, 1.0, plan) < 10
        assert item_count_for_floor(10, plan) > 10

    def test_gauntlet_does_the_opposite(self):
        plan = validate_floor_plan({"strategy": "gauntlet"})
        assert scale_spawn_count(10, 1.0, plan) > 10
        assert item_count_for_floor(10, plan) < 10

    def test_item_count_stays_bounded(self):
        for strategy in ("treasure_bait", "gauntlet"):
            plan = FloorPlan(strategy=strategy)
            assert 4 <= item_count_for_floor(10, plan) <= 16


class TestFloorPlanDirector:
    def _plan(self, agent):
        return FloorPlanDirector(agent).plan(
            depth=6, branch="main", pressure=0.6,
            theme="cold stone", mood="cynical", stones_taken=3,
            player_power=22,
        )

    def test_accepts_valid_intent_and_passes_context(self):
        agent = FakeAgent({
            "strategy": "gauntlet",
            "tone": "tight corridors",
            "goal": "break the checkpoint",
        })
        plan = self._plan(agent)
        assert (plan.strategy, plan.tone, plan.goal) == (
            "gauntlet", "tight corridors", "break the checkpoint")
        assert agent.calls[0]["pressure"] == 0.6
        assert agent.calls[0]["stones_taken"] == 3

    def test_any_failure_is_no_change(self):
        for result in (Exception("model down"), None, {}, {"strategy": "nope"}):
            assert self._plan(FakeAgent(result)) == FloorPlan.standard()

    def test_last_floor_context_is_passed_through(self):
        agent = FakeAgent({"strategy": "quiet"})
        FloorPlanDirector(agent).plan(
            depth=2, branch="main", pressure=1.0,
            last_floor="Depth 1: 40 turns, 12 damage, 1 close call.",
        )
        assert agent.calls[0]["last_floor"].startswith("Depth 1:")

    def test_missing_agent_is_no_change(self):
        assert self._plan(None) == FloorPlan.standard()

    def test_knobs_text_is_passed_to_agent(self):
        agent = FakeAgent({"strategy": "quiet"})
        FloorPlanDirector(agent).plan(
            depth=2, branch="main", pressure=1.0,
            knobs="- adventurer_chance = 0.25 (range 0..1)",
        )
        assert "adventurer_chance" in agent.calls[0]["knobs"]


class TestStrategyKnobs:  # (mosan: p_mxwe83yx_d93bf4)
    def test_prompt_lists_current_values_and_ranges(self):
        cfg = {
            "dungeon": {"guarded_resource_room_chance": 0.35},
            "encounters": {"adventurer_chance": 0.25},
            "gameplay": {"level_drift_rate": 0.05},
        }
        text = format_knobs_for_prompt(cfg)
        assert "adventurer_chance = 0.25" in text
        assert "range 0..1" in text
        assert "guarded_resource_room_chance = 0.35" in text
        assert current_knob_values(cfg)["guarded_resource_room_chance"] == 0.35

    def test_overrides_are_whitelisted_and_clamped(self):
        raw = {
            "adventurer_chance": 5.0,
            "guarded_resource_room_guards": 99,
            "unknown_knob": 1,
            "level_drift_rate": "fast",
            "adventurer_chasers": True,
        }
        out = validate_knob_overrides(raw)
        assert out["adventurer_chance"] == 1.0
        assert out["guarded_resource_room_guards"] == 4
        assert "unknown_knob" not in out
        assert "level_drift_rate" not in out
        assert "adventurer_chasers" not in out

    def test_floor_plan_carries_validated_knobs(self):
        plan = validate_floor_plan({
            "strategy": "quiet",
            "knobs": {"adventurer_chance": 0.5, "nope": 3},
        })
        assert plan.knobs == {"adventurer_chance": 0.5}
        assert validate_floor_plan({"strategy": "quiet"}).knobs == {}

    def test_design_floor_plan_prompt_contains_knobs(self):
        from unittest.mock import Mock
        from src.domain.agents.dungeon_master_agent import DungeonMasterAgent
        from src.domain.value_objects.llm_logging import LLMLogger
        import tempfile

        ollama = Mock()
        ollama.generate.return_value = '{"strategy": "standard"}'
        with tempfile.TemporaryDirectory() as tmpdir:
            agent = DungeonMasterAgent(ollama, Mock(), LLMLogger(log_dir=tmpdir))
            agent._entity_memory_path = f"{tmpdir}/entity_memory.json"
            agent.design_floor_plan(
                depth=2, branch="main", pressure=1.0,
                knobs="- adventurer_chance = 0.25 (range 0..1): test",
            )
            prompt = ollama.generate.call_args[0][0]
        assert "GAME KNOBS" in prompt
        assert "adventurer_chance = 0.25" in prompt
        assert '"knobs"' in prompt
        assert "80 characters or fewer" in prompt
        assert "120 characters or fewer" in prompt
        assert "never write a" in prompt
        # M6: metrics recorded
        assert len(agent._floor_plan_metrics) == 1
        assert agent._floor_plan_metrics[0]['cached'] is False

    def test_design_floor_plan_prompt_contains_player_stats_and_history(self):
        from unittest.mock import Mock
        from src.domain.agents.dungeon_master_agent import DungeonMasterAgent
        from src.domain.value_objects.llm_logging import LLMLogger
        import tempfile

        ollama = Mock()
        ollama.generate.return_value = '{"strategy": "standard"}'
        with tempfile.TemporaryDirectory() as tmpdir:
            agent = DungeonMasterAgent(ollama, Mock(), LLMLogger(log_dir=tmpdir))
            agent._entity_memory_path = f"{tmpdir}/entity_memory.json"
            agent.design_floor_plan(
                depth=3, branch="main", pressure=1.0,
                player_stats="hp=20, power=12",
                level_history="floor1 | floor2",
            )
            prompt = ollama.generate.call_args[0][0]
        assert "PLAYER STATS: hp=20, power=12" in prompt
        assert "LEVEL HISTORY: floor1 | floor2" in prompt
        assert "DEPTH: 3" in prompt

    def test_design_floor_plan_caches_repeat_call(self):
        from unittest.mock import Mock
        from src.domain.agents.dungeon_master_agent import DungeonMasterAgent
        from src.domain.value_objects.llm_logging import LLMLogger
        import tempfile

        ollama = Mock()
        ollama.generate.return_value = '{"strategy": "standard"}'
        with tempfile.TemporaryDirectory() as tmpdir:
            agent = DungeonMasterAgent(ollama, Mock(), LLMLogger(log_dir=tmpdir))
            agent._entity_memory_path = f"{tmpdir}/entity_memory.json"
            agent.design_floor_plan(depth=2, branch="main", pressure=1.0)
            agent.design_floor_plan(depth=2, branch="main", pressure=1.0)
        assert ollama.generate.call_count == 1

    def test_plan_knob_override_beats_config_default(self):
        from types import SimpleNamespace
        from darkdelve import Game

        game = object.__new__(Game)
        game.floor_plan = FloorPlan(strategy="quiet", knobs={"adventurer_chance": 0.5})
        assert game._plan_knob("adventurer_chance", 0.25) == 0.5
        assert game._plan_knob("other", 0.25) == 0.25


class TestStrategyCadenceDefaults:
    def test_dm_is_strategy_only_and_normal_log_is_quiet(self):
        import darkdelve
        dm = darkdelve.CONFIG["dungeon_master"]
        assert dm["enable_behavior_generation"] is False
        assert dm["max_calls_per_turn"] == 1
        assert dm["enable_floor_plan"] is True
        assert dm["enable_run_theme"] is True
        assert darkdelve.CONFIG["gameplay"]["verbose"] is False


class TestItemPointBudget:
    def test_budget_grows_with_depth(self):
        assert item_point_budget(10)[1] > item_point_budget(1)[1]

    def test_pressure_shrinks_the_budget(self):
        assert item_point_budget(10, 0.2)[1] < item_point_budget(10, 1.0)[1]

    def test_budget_is_bounded_at_every_depth(self):
        for depth in range(1, 27):
            low, high = item_point_budget(depth, 1.0)
            assert 4 <= low < high <= 40

    def test_rarity_rises_with_the_spend(self):
        assert rarity_for_points(5, 20) == "common"
        assert rarity_for_points(20, 20) == "legendary"


class TestProceduralItems:
    def test_count_ids_and_budget(self):
        items = ProceduralItemGenerator(rng=random.Random(3)).generate(
            "martial", 12, depth=6, pressure=1.0)
        low, high = item_point_budget(6, 1.0)
        assert len(items) == 12
        assert len({item.id for item in items}) == 12
        for item in items:
            assert item.item_type in {
                ItemType.WEAPON, ItemType.ARMOR, ItemType.POTION,
                ItemType.SCROLL, ItemType.FOOD, ItemType.MISC,
            }
            assert item_power_points(item) <= high
            assert item_power_points(item) >= 0

    def test_deeper_floors_are_stronger_on_average(self):
        shallow = ProceduralItemGenerator(rng=random.Random(7)).generate(
            "martial", 40, depth=1, pressure=1.0)
        deep = ProceduralItemGenerator(rng=random.Random(7)).generate(
            "martial", 40, depth=10, pressure=1.0)
        assert sum(map(item_power_points, deep)) > sum(map(item_power_points, shallow))

    def test_pressure_weakens_loot(self):
        rich = ProceduralItemGenerator(rng=random.Random(7)).generate(
            "martial", 40, depth=10, pressure=1.0)
        thin = ProceduralItemGenerator(rng=random.Random(7)).generate(
            "martial", 40, depth=10, pressure=0.2)
        assert sum(map(item_power_points, rich)) > sum(map(item_power_points, thin))

    def test_content_generator_takes_the_point_buy_path(self):
        class NoLLM:
            def generate_json(self, *args, **kwargs):
                raise AssertionError("procedural loot must not call the model")

        generator = ContentGenerator(NoLLM(), object(), {"llm": {}})
        items = generator.generate_items("martial", 5, depth=3)
        assert len(items) == 5
        assert all(item.id.startswith("loot_3_") for item in items)
