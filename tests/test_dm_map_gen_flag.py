"""Tests for M5 optional LLM map generation flag. (mosan: p_my032ol3_5bb6df)"""

import os
import copy
import sys
import unittest
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from darkdelve import Game, CONFIG


class TestDMMapGenFlag(unittest.TestCase):
    def _game(self):
        game = Game()
        game.config = copy.deepcopy(CONFIG)
        game.config.setdefault('dungeon_master', {})['enable_map_generation'] = False
        game.dm_enabled = False
        game.dm_agent = None
        game.current_theme = MagicMock()
        game.current_theme.name = "Test"
        game.dungeon_generator = MagicMock()
        game.dungeon_generator.generate_level.return_value = ('map', None, (1, 1), (2, 2), (1, 1), [])
        return game

    def test_flag_off_uses_procedural(self):
        game = self._game()
        game.config['dungeon_master']['enable_map_generation'] = False
        res = game._generate_dungeon_map(1, 'main')
        game.dungeon_generator.generate_level.assert_called_once()
        self.assertEqual(res[0], 'map')

    def test_flag_on_but_no_dm_uses_procedural(self):
        game = self._game()
        game.config['dungeon_master']['enable_map_generation'] = True
        game.dm_enabled = False
        res = game._generate_dungeon_map(1, 'main')
        game.dungeon_generator.generate_level.assert_called_once()
        self.assertEqual(res[0], 'map')


if __name__ == '__main__':
    unittest.main()
