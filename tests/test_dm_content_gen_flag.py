"""Tests for the M2 DM content-generation flag (enable_content_generation). (mosan: p_my032ol3_5bb6df)"""

import os
import copy
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from darkdelve import Game, CONFIG


class TestDMContentGenFlag(unittest.TestCase):
    def _game(self):
        game = Game()
        # Avoid starting Ollama: set minimal state.
        game.config = copy.deepcopy(CONFIG)
        game.config.setdefault('dungeon', {})['max_depth'] = 26
        game.config.setdefault('dungeon_master', {})['enable_content_generation'] = False
        game.cache = MagicMock()
        game.cache.conn = MagicMock()
        game.llm_logger = MagicMock()
        game.dm_enabled = True
        game.dm_agent = MagicMock()
        game.dm_agent.ollama = MagicMock()
        return game

    def test_flag_off_returns_none(self):
        game = self._game()
        game.config['dungeon_master']['enable_content_generation'] = False
        self.assertIsNone(game._generate_llm_floor_content(2, 1.0))

    def test_flag_on_but_no_dm_returns_none(self):
        game = self._game()
        game.config['dungeon_master']['enable_content_generation'] = True
        game.dm_enabled = False
        self.assertIsNone(game._generate_llm_floor_content(2, 1.0))

    def test_flag_on_calls_service_and_clamps(self):
        game = self._game()
        game.config['dungeon_master']['enable_content_generation'] = True
        game.config['dungeon_master']['content_monsters_per_floor'] = 2
        game.config['dungeon_master']['content_items_per_floor'] = 2

        fake_result = {
            'items': [{'name': 'LLM Sword', 'type': 'weapon', 'value': 5}],
            'monsters': [{'name': 'LLM Goblin', 'tier': 'minion', 'hp': 50,
                          'power': 999, 'defense': 999, 'speed': 100,
                          'skills': [], 'ai_type': 'aggressive'}],
            'level_descriptions': [],
        }

        with patch('src.domain.services.content_generation_service.ContentGenerationService') as svc_cls:
            svc = svc_cls.return_value
            svc.generate_game_content.return_value = fake_result
            result = game._generate_llm_floor_content(2, 1.0)

        self.assertIsNotNone(result)
        m = result['monsters'][0]
        # power/defense clamped to depth-2 bands (not 999)
        self.assertLessEqual(m['power'], 40)
        self.assertLessEqual(m['defense'], 30)
        svc.generate_game_content.assert_called_once()


if __name__ == '__main__':
    unittest.main()
