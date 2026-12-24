"""Tone dials must reach the level-design prompts and stay clamped.

(mosan: n_my14mq8_1ff4fc)
"""
import pytest

from src.domain.value_objects.theme_dials import format_theme_dials, theme_dials


def _config(**dials):
    return {"dungeon_master": {"theme_dials": dials}}


def test_zero_dials_produce_no_prompt_line():
    assert format_theme_dials(_config()) == ""


def test_dials_are_clamped():
    d = theme_dials(_config(alignment=9, grit=-9))
    assert d["alignment"] == 2
    assert d["grit"] == -2


def test_bad_values_fall_back_to_neutral():
    d = theme_dials(_config(alignment="evil", grit=None))
    assert d["alignment"] == 0
    assert d["grit"] == 0


def test_genre_is_trimmed_and_capped():
    d = theme_dials(_config(genre="  " + "x" * 200))
    assert len(d["genre"]) == 60


def test_prompt_line_names_words_not_only_numbers():
    line = format_theme_dials(_config(alignment=-2, grit=2, genre="cosmic horror"))
    assert "evil" in line
    assert "gritty" in line
    assert "cosmic horror" in line


class _RecordingOllama:
    def __init__(self):
        self.prompts = []

    def generate(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return '{"strategy": "attrition", "tone": "grim", "goal": "find the vault"}'


def test_floor_plan_prompt_carries_the_dials():
    from src.domain.agents.dungeon_master_agent import DungeonMasterAgent

    agent = DungeonMasterAgent.__new__(DungeonMasterAgent)
    agent.ollama = _RecordingOllama()
    agent._entity_memory = type("Mem", (), {"theme": "the crypt wakes",
                                            "mood": "cynical", "hostile": False})()
    agent._floor_plan_cache = {}

    agent.design_floor_plan(depth=3, branch="main", pressure=1.0,
                            dials=format_theme_dials(_config(alignment=-2, grit=2)))

    prompt = agent.ollama.prompts[0]
    assert "TONE DIALS" in prompt
    assert "evil" in prompt
    assert "gritty" in prompt
