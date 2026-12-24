"""Contract tests for the Phase E generation-service extraction."""

import json

import darkdelve
from src.application.services.content_generator import (
    ContentGenerator,
    create_default_items,
    create_default_roster,
    create_depth_default_roster,
    _coerce_int,
    _detect_effect_keyword,
    _extract_effect_strength,
    _normalize_special_effect,
)
from src.application.services.dungeon_generator import DungeonGenerator
from src.infrastructure.content_cache import ContentCache


class _FakeCache:
    def __init__(self, cached=None):
        self.cached = cached
        self.set_calls = []

    def get(self, key, prompt):
        return self.cached

    def set(self, key, prompt, response, model):
        self.set_calls.append((key, prompt, response, model))


class _FakeOllama:
    def __init__(self, result=None):
        self.result = result
        self.calls = 0

    def generate_json(self, *args, **kwargs):
        self.calls += 1
        return self.result


def _config():
    return {
        "dungeon": {"max_depth": 26},
        "llm": {"cache_enabled": True, "model": "test-model"},
    }


def test_phase_e_services_are_reexported_by_identity():
    assert darkdelve.ContentCache is ContentCache
    assert darkdelve.DungeonGenerator is DungeonGenerator
    assert darkdelve.ContentGenerator is ContentGenerator
    assert darkdelve.create_default_items is create_default_items
    assert darkdelve.create_default_roster is create_default_roster
    assert darkdelve.create_depth_default_roster is create_depth_default_roster
    assert darkdelve._coerce_int is _coerce_int
    assert darkdelve._normalize_special_effect is _normalize_special_effect
    assert darkdelve._detect_effect_keyword is _detect_effect_keyword
    assert darkdelve._extract_effect_strength is _extract_effect_strength


def test_moved_services_live_in_their_expected_modules():
    assert ContentCache.__module__ == "src.infrastructure.content_cache"
    assert DungeonGenerator.__module__ == "src.application.services.dungeon_generator"
    assert ContentGenerator.__module__ == "src.application.services.content_generator"


def test_content_cache_prompt_hash_and_use_count(tmp_path):
    cache = ContentCache(tmp_path / "content.db")

    assert cache.get("level_1", "prompt") is None
    cache.set("level_1", "prompt", '{"name": "Cached"}', "test-model")

    assert cache.get("level_1", "prompt") == '{"name": "Cached"}'
    assert cache.get("level_1", "different prompt") is None
    assert cache.get("level_1", "prompt") == '{"name": "Cached"}'

    use_count = cache.conn.execute(
        "SELECT use_count FROM generations WHERE key=?", ("level_1",)
    ).fetchone()[0]
    assert use_count == 2


def test_content_generator_uses_cached_json_without_calling_llm():
    cache = _FakeCache(json.dumps({"name": "Cached Theme"}))
    ollama = _FakeOllama()
    generator = ContentGenerator(ollama, cache, _config())

    theme = generator.generate_level_theme(2)

    assert theme.name == "Cached Theme"
    assert ollama.calls == 0


def test_content_generator_caches_llm_result_and_uses_it_on_next_call():
    cache = _FakeCache()
    ollama = _FakeOllama({"name": "Fresh Theme"})
    generator = ContentGenerator(ollama, cache, _config())

    theme = generator.generate_level_theme(2)

    assert theme.name == "Fresh Theme"
    assert ollama.calls == 1
    assert len(cache.set_calls) == 1
    # The key carries the theme/mood/dial fingerprint so a different tone is a
    # different cache entry (mosan: n_my14mq8_1ff4fc).
    assert cache.set_calls[0][0].startswith("level_2_main")
    assert cache.set_calls[0][3] == "test-model"


def test_content_generator_falls_back_to_llm_when_cached_json_is_invalid():
    cache = _FakeCache("not json")
    ollama = _FakeOllama({"name": "Recovered Theme"})
    generator = ContentGenerator(ollama, cache, _config())

    theme = generator.generate_level_theme(2)

    assert theme.name == "Recovered Theme"
    assert ollama.calls == 1
