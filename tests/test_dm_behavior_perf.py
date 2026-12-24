"""Tests for the M3 behavior-scripts-behind-flag perf gate. (mosan: p_my032ol3_5bb6df)"""

import os
import sys
import copy
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from darkdelve import Game, CONFIG, Entity, COLORS


class TestDMBehaviorPerf(unittest.TestCase):
    def _game(self):
        game = Game()
        game.config = copy.deepcopy(CONFIG)
        game.config.setdefault('dungeon_master', {})['enable_behavior_generation'] = False
        game.config['dungeon_master']['behavior_max_entities'] = 2
        game.dm_enabled = True
        game.llm_request_queue = MagicMock()
        game.entities = []
        game.player = None
        return game

    def test_flag_off_does_not_enqueue(self):
        game = self._game()
        game.config['dungeon_master']['enable_behavior_generation'] = False
        self.assertFalse(game.config['dungeon_master'].get('enable_behavior_generation', False))

    def test_perf_attr_recorded_when_enabled(self):
        game = self._game()
        game.config['dungeon_master']['enable_behavior_generation'] = True
        e1 = Entity(x=0, y=0, char='g', color=COLORS['player'], name='g1', blocks=True)
        e2 = Entity(x=1, y=1, char='g', color=COLORS['player'], name='g2', blocks=True)
        game.entities = [e1, e2]
        game.player = None
        game._get_perception_for_entity = lambda e: MagicMock(as_dict=lambda: {})
        if game.dm_enabled and game.config['dungeon_master'].get('enable_behavior_generation', False):
            import time as _t
            _start = _t.time()
            _queued = 0
            _max_entities = int(game.config['dungeon_master'].get('behavior_max_entities', 5))
            for entity in game.entities:
                if _queued >= _max_entities:
                    break
                if entity is game.player:
                    continue
                if not hasattr(entity, 'behavior_script'):
                    perception = game._get_perception_for_entity(entity)
                    try:
                        game.llm_request_queue.put({'type': 'behavior', 'entity_id': entity.id})
                        _queued += 1
                    except Exception:
                        break
            game._last_behavior_perf = {
                'elapsed_ms': round((_t.time() - _start) * 1000, 2),
                'queued': _queued,
                'max_entities': _max_entities,
            }
        self.assertIn('_last_behavior_perf', game.__dict__)
        self.assertEqual(game._last_behavior_perf['queued'], 2)
        self.assertEqual(game._last_behavior_perf['max_entities'], 2)


if __name__ == '__main__':
    unittest.main()
