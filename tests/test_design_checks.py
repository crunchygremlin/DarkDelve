"""Tests for grounded design checks on DM LLM output."""

import json

from src.domain.entities.core_entities import LevelTheme
from src.domain.services.llm_map_generator import build_map_schema, normalize_map_data
from src.domain.services.map_builder import MapBuilder
from src.domain.value_objects.design_checks import (
    check_floor_plan, check_map_data, check_theme, classify_map_error,
    map_validation_record, summarize_design_checks,
)


def test_floor_plan_check_reports_rule_issues():
    raw = {
        "strategy": "GAUNTLET",
        "tone": "x" * 90,
        "goal": "short",
        "knobs": {
            "adventurer_chance": 1.5,
            "guarded_resource_room_guards": 2,
            "no_such_knob": 3,
        },
    }
    check = check_floor_plan(raw)
    assert check["strategy"] == "gauntlet"
    assert check["strategy_valid"] is True
    assert check["tone_trimmed"] is True
    assert check["goal_trimmed"] is False
    assert check["knobs_proposed"] == 3
    assert check["knobs_accepted"] == 2
    assert check["knobs_clamped"] == 1
    assert check["knobs_dropped"] == 1


def test_floor_plan_check_unknown_strategy_falls_back():
    check = check_floor_plan({"strategy": "boss_rush", "knobs": "bad"})
    assert check["strategy_valid"] is False
    assert check["knobs_proposed"] == 0
    assert check["knobs_dropped"] == 0


def test_theme_check_flags_invalid_values():
    ok = LevelTheme(name="n", difficulty=2, description="d", room_count=6,
                    trap_density=0.1, treasure_density=0.9, ambient_description="")
    ok.tile_set = "crypt"
    ok.monster_theme = "goblin"
    ok.loot_theme = "martial"
    ok.hazards = ["traps", "darkness"]
    check = check_theme(ok)
    assert check["monster_theme_valid"] and check["tile_set_valid"]
    assert check["loot_theme_valid"] and check["invalid_hazards"] == []

    bad = LevelTheme(name="n", difficulty=2, description="d", room_count=6,
                     trap_density=0.1, treasure_density=0.9, ambient_description="")
    bad.tile_set = "neon"
    bad.monster_theme = "dragon"
    bad.loot_theme = "candy"
    bad.hazards = ["poison", "lava"]
    check = check_theme(bad)
    assert check["monster_theme_valid"] is False
    assert check["tile_set_valid"] is False
    assert check["loot_theme_valid"] is False
    assert check["invalid_hazards"] == ["poison"]


def test_map_prompt_example_obeys_room_count_rule():
    # The generated example must obey the prompt's 4-8 room rule at each size.
    for width, height in ((80, 43), (60, 40), (50, 30)):
        raw = json.loads(build_map_schema(width, height))
        data = normalize_map_data(raw)
        check = check_map_data(data, width, height)
        assert 4 <= len(data["rooms"]) <= 8
        assert check["violations"] == []
        validation = MapBuilder.from_map_data(data).validate_map()
        assert validation["valid"], validation["errors"]


def test_map_prompt_check_flags_bad_layout():
    data = {
        "width": 40, "height": 30,
        "rooms": [
            {"x": 1, "y": 1, "width": 8, "height": 6, "room_id": "a"},
            {"x": 5, "y": 3, "width": 8, "height": 6, "room_id": "b"},
        ],
        "corridors": [{"start": [9, 4], "end": [0, 0], "width": 1}],
        "stairs": [{"x": 35, "y": 25, "direction": "down"}],
        "entities": [{"x": 35, "y": 25, "type": "goblin"}],
    }
    check = check_map_data(data, 80, 43)
    assert "size_mismatch" in check["violations"]
    assert "rooms_out_of_range" in check["violations"]
    assert "rooms_overlap" in check["violations"]
    assert "corridors_not_centred" in check["violations"]
    assert "stairs_outside_rooms" in check["violations"]
    assert "entities_outside_rooms" in check["violations"]


def test_map_validation_record_outcomes():
    valid = normalize_map_data(json.loads(build_map_schema(60, 40)))
    accepted = map_validation_record(valid, 60, 40, 2, [], [], True, False)
    assert accepted["outcome"] == "accepted"
    repaired = map_validation_record(valid, 60, 40, 2,
                                     ["1 room(s) are unreachable from entrance"], [], False, True)
    assert repaired["outcome"] == "repaired"
    assert repaired["error_kinds"] == ["unreachable_rooms"]
    rejected = map_validation_record(valid, 60, 40, 2,
                                     ["Map has no rooms"], ["Map has no rooms"], False, True)
    assert rejected["outcome"] == "rejected"
    assert classify_map_error("Stair at (1, 2) is on a wall tile") == "stair_on_wall"


def test_summary_aggregates_checks():
    checks = [
        {"depth": 2, "kind": "floor_plan", "strategy_valid": True,
         "tone_trimmed": False, "goal_trimmed": False, "knobs_proposed": 2,
         "knobs_accepted": 2, "knobs_clamped": 1, "knobs_dropped": 0},
        {"depth": 2, "kind": "theme", "monster_theme_valid": True,
         "tile_set_valid": True, "loot_theme_valid": True, "invalid_hazards": []},
        {"depth": 2, "kind": "map", "outcome": "repaired", "error_kinds": ["unreachable_rooms"],
         "prompt_checks": {"violations": ["rooms_overlap"]}},
        {"depth": 2, "kind": "roster", "source": "llm", "power_clamped": 2,
         "defense_clamped": 0, "tiers_changed": 1},
        {"depth": 3, "kind": "theme", "monster_theme_valid": False,
         "tile_set_valid": False, "loot_theme_valid": True, "invalid_hazards": ["gas", "x"]},
        {"depth": 2, "kind": "floor_plan", "checked": False, "missing": True},
    ]
    summary = summarize_design_checks(checks)
    assert summary["floors_checked"] == 2
    assert summary["floor_plan"]["checked"] == 1
    assert summary["floor_plan"]["missing"] == 1
    assert summary["floor_plan"]["knobs_clamped"] == 1
    assert summary["theme"]["monster_theme_fallback"] == 1
    assert summary["theme"]["tile_set_invalid"] == 1
    assert summary["theme"]["invalid_hazards"] == 2
    assert summary["map"]["repaired"] == 1
    assert summary["map"]["error_kinds"]["unreachable_rooms"] == 1
    assert summary["map"]["prompt_violations"]["rooms_overlap"] == 1
    assert summary["roster"]["llm"] == 1
    assert summary["roster"]["tiers_changed"] == 1


class _FakeCache:
    def get(self, key, prompt):
        return None

    def set(self, key, prompt, value, model):
        pass


class _FakeThemeOllama:
    def __init__(self, data):
        self.data = data

    def generate_json(self, prompt, **kwargs):
        return dict(self.data)


def test_theme_clamp_rejects_option_lists_and_keeps_raw_check():
    from src.application.services.content_generator import ContentGenerator

    data = {
        "name": "Echo Hall",
        "description": "A hall.",
        "tone_markers": ["cold stone"],
        "tile_set": "crypt|ruins|abyssal",
        "monster_theme": "goblin|undead|demon|beast|elemental|abyssal",
        "loot_theme": "martial|arcane|divine|primal",
        "hazards": ["traps", "poison"],
    }
    gen = ContentGenerator(_FakeThemeOllama(data), _FakeCache(),
                           {"llm": {"cache_enabled": False}})
    theme = gen.generate_level_theme(2, "main")
    check = gen.last_theme_check
    # Raw values stay visible to the grounded check.
    assert check["tile_set_valid"] is False
    assert check["monster_theme_valid"] is False
    assert check["loot_theme_valid"] is False
    assert check["invalid_hazards"] == ["poison"]
    # The engine clamps to safe values before the theme reaches the game.
    assert theme.tile_set == "stone"
    assert theme.monster_theme == ""
    assert theme.loot_theme == "martial"
    assert theme.hazards == ["traps"]
