"""Tests for the monster_theme roster keep/fallback logic (mosan: p_my15bf3i_1a4f65)."""

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from darkdelve import Game
from src.domain.value_objects.depth_scaling import (
    VALID_MONSTER_THEMES,
    monster_theme_for_depth,
)


class TestMonsterThemeRoster:
    def _game_with_theme(self, monster_theme):
        game = object.__new__(Game)
        game.current_theme = SimpleNamespace(monster_theme=monster_theme)
        return game

    def test_keeps_valid_llm_theme(self):
        # goblin is valid; at depth 6 (default undead) it must be kept.
        game = self._game_with_theme("goblin")
        game._resolve_monster_theme(6)
        assert game.current_theme.monster_theme == "goblin"

    def test_falls_back_for_off_list_value(self):
        # "dragon" is off-list; at depth 6 it falls back to undead.
        game = self._game_with_theme("dragon")
        game._resolve_monster_theme(6)
        assert game.current_theme.monster_theme == monster_theme_for_depth(6)
        assert game.current_theme.monster_theme == "undead"

    def test_falls_back_when_missing(self):
        game = self._game_with_theme("")
        game._resolve_monster_theme(2)
        assert game.current_theme.monster_theme == monster_theme_for_depth(2)
        assert game.current_theme.monster_theme == "goblin"

    def test_all_valid_themes_are_kept(self):
        for theme in VALID_MONSTER_THEMES:
            game = self._game_with_theme(theme)
            game._resolve_monster_theme(10)
            assert game.current_theme.monster_theme == theme


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
