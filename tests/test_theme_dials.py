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


class _ThemeOllama:
    def __init__(self, payload):
        self.payload = payload
        self.prompts = []

    def generate_json(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return dict(self.payload)


class _NoCache:
    def get(self, key, prompt):
        return None

    def set(self, key, prompt, response, model):
        pass


def _theme_payload(hazards, tile="temple"):
    return {
        "name": "Sunlit Hall",
        "description": "A bright hall.",
        "tone_markers": ["clear water"],
        "tile_set": tile,
        "room_types": ["standard"],
        "monster_theme": "goblin",
        "loot_theme": "divine",
        "hazards": list(hazards),
        "boss": {"name": "", "abilities": []},
    }


def _generate_theme(payload, **dials):
    from src.application.services.content_generator import ContentGenerator

    cfg = {"llm": {"cache_enabled": False}, "dungeon": {"max_depth": 26}}
    ollama = _ThemeOllama(payload)
    gen = ContentGenerator(ollama, _NoCache(), cfg)
    values = {
        "alignment": dials.get("alignment", 0),
        "grit": dials.get("grit", 0),
        "genre": dials.get("genre", ""),
    }
    theme = gen.generate_level_theme(
        2, "main", entity_theme="Echoes of Despair", entity_mood="cynical",
        dials=format_theme_dials(_config(**dials)), dial_values=values,
    )
    return gen, theme, ollama.prompts[-1]


# m14 bright tiles and hazard clamp proof (mosan: p_my15c36j_b8dd5c).
def test_clean_grit_drops_lava_and_darkness():
    gen, theme, _ = _generate_theme(
        _theme_payload(["traps", "lava", "darkness"]), grit=-2)
    assert theme.hazards == ["traps"]
    # The raw reply stays visible in the grounded design check.
    assert gen.last_theme_check["hazards"] == ["traps", "lava", "darkness"]


def test_gritty_grit_keeps_lava_and_darkness():
    _, theme, _ = _generate_theme(
        _theme_payload(["traps", "lava", "darkness"]), grit=2)
    assert theme.hazards == ["traps", "lava", "darkness"]


def test_good_alignment_drops_gas():
    _, theme, _ = _generate_theme(_theme_payload(["traps", "gas"]), alignment=2)
    assert theme.hazards == ["traps"]


def test_clean_clamp_keeps_one_hazard_source():
    _, theme, _ = _generate_theme(_theme_payload(["lava", "darkness"]), grit=-2)
    assert theme.hazards == ["traps"]


def test_clean_good_prompt_offers_bright_tiles_and_landmarks():
    _, theme, prompt = _generate_theme(
        _theme_payload(["traps"], tile="temple"), alignment=2, grit=-2)
    assert ("tile_set: one of cave, ruins, crypt, fungal, crystal, abyssal, "
            "temple, garden") in prompt
    assert "choose tile_set temple or garden" in prompt
    assert "clear fountain" in prompt
    assert "gazebo" in prompt
    assert "wandering trader" in prompt
    assert "priest in a temple" in prompt
    assert theme.tile_set == "temple"


def test_temple_and_garden_are_allowed_tile_sets():
    from src.domain.value_objects.design_checks import ALLOWED_TILE_SETS
    assert "temple" in ALLOWED_TILE_SETS
    assert "garden" in ALLOWED_TILE_SETS
