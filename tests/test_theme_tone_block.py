"""Shared tone line must appear in level-theme, floor-plan and map prompts
for one config (mosan: p_my15bf3r_6ca48d)."""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.domain.value_objects.theme_dials import format_theme_dials, theme_tone_block


def _config(**dials):
    return {"dungeon_master": {"theme_dials": dials}}


class _RecordingOllama:
    def __init__(self):
        self.prompts = []

    def generate(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return '{"strategy": "attrition", "tone": "grim", "goal": "find the vault"}'

    def generate_json(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return {
            "name": "Test Level",
            "description": "A test level.",
            "tone_markers": ["stone", "dust", "light"],
            "tile_set": "cave",
            "room_types": ["standard"],
            "monster_theme": "goblin",
            "loot_theme": "martial",
            "hazards": [],
            "boss": {"name": "", "abilities": []},
        }


def test_theme_tone_block_is_shared():
    cfg = _config(alignment=1, grit=-1, genre="grimdark fantasy")
    dials = format_theme_dials(cfg)
    line = theme_tone_block("the crypt wakes", "cynical", dials)
    assert "the crypt wakes" in line
    assert "cynical" in line
    assert "TONE DIALS" in line
    assert "grimdark fantasy" in line

    # level-theme prompt
    from src.application.services.content_generator import ContentGenerator
    from src.infrastructure.content_cache import ContentCache

    ollama = _RecordingOllama()
    import tempfile, pathlib
    gen = ContentGenerator(ollama, ContentCache(pathlib.Path(tempfile.mkdtemp()) / "c.db"), {"llm": {"cache_enabled": False}})
    gen.generate_level_theme(3, "main", entity_theme="the crypt wakes",
                             entity_mood="cynical", dials=dials,
                             dial_values={"alignment": 1, "grit": -1, "genre": "grimdark fantasy"})
    level_prompt = ollama.prompts[-1]
    assert line in level_prompt

    # floor-plan prompt
    from src.domain.agents.dungeon_master_agent import DungeonMasterAgent

    agent = DungeonMasterAgent.__new__(DungeonMasterAgent)
    agent.ollama = _RecordingOllama()
    agent._entity_memory = type("Mem", (), {"theme": "the crypt wakes",
                                            "mood": "cynical", "hostile": False})()
    agent._floor_plan_cache = {}
    agent.design_floor_plan(depth=3, branch="main", pressure=1.0,
                            theme="the crypt wakes", mood="cynical", dials=dials)
    floor_prompt = agent.ollama.prompts[0]
    assert line in floor_prompt

    # map prompt
    from src.domain.services.llm_map_generator import LLMMapGenerator

    map_gen = LLMMapGenerator.__new__(LLMMapGenerator)
    map_prompt = map_gen.build_map_prompt("a test map", 60, 40, 3,
                                          theme="the crypt wakes", mood="cynical",
                                          dials=dials)
    assert line in map_prompt


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
