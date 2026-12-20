"""Tests for DM context persistence and evolving level design."""

import pytest
import tempfile
import threading
import time
import json
import queue
from unittest.mock import Mock, MagicMock, patch
from typing import Dict, Any

from src.domain.agents.dungeon_master_agent import DungeonMasterAgent
from src.domain.value_objects.llm_logging import LLMLogger, LLMCallLog
from src.domain.value_objects.power_levels import PlayerProfile
from src.domain.services.level_design_service import LevelDesignService
from src.application.services.llm_worker import llm_worker_func


class TestDMContextPersistence:
    """Tests for dm_context accumulation across levels."""

    def _make_agent(self):
        ollama = Mock()
        level_design = Mock()
        with tempfile.TemporaryDirectory() as tmpdir:
            llm_logger = LLMLogger(log_dir=tmpdir)
        agent = DungeonMasterAgent(ollama, level_design, llm_logger)
        return agent

    def test_update_context_appends_level(self):
        """Test that update_context appends to level history."""
        agent = self._make_agent()
        record = {
            "depth": 1,
            "theme_name": "Goblin Warrens",
            "monster_theme": "goblin",
            "monsters_killed": 8,
            "total_monsters": 8,
            "turns_taken": 50,
            "damage_taken": 20,
            "close_calls": 0,
            "difficulty_rating": 3.0,
        }
        agent.update_context(record)
        assert len(agent._level_history) == 1
        assert agent._level_history[0]["depth"] == 1

    def test_update_context_bounds_history(self):
        """Test that level history is bounded to 10 entries."""
        agent = self._make_agent()
        for i in range(15):
            agent.update_context({"depth": i, "theme_name": f"Level {i}"})
        assert len(agent._level_history) == 10
        assert agent._level_history[-1]["depth"] == 14

    def test_update_context_empty_record(self):
        """Test that update_context handles empty record without error."""
        agent = self._make_agent()
        agent.update_context({})
        assert len(agent._level_history) == 1

    def test_level_history_initially_empty(self):
        """Test that _level_history is initialized as empty list."""
        agent = self._make_agent()
        assert agent._level_history == []


class TestEvolutionPrompt:
    """Tests for build_evolution_prompt."""

    def _make_agent(self):
        ollama = Mock()
        level_design = Mock()
        with tempfile.TemporaryDirectory() as tmpdir:
            llm_logger = LLMLogger(log_dir=tmpdir)
        return DungeonMasterAgent(ollama, level_design, llm_logger)

    def test_build_evolution_prompt_contains_previous_levels(self):
        """Test that prompt includes previous level summaries."""
        agent = self._make_agent()
        ctx = {
            "previous_levels": [
                {"depth": 1, "theme": "Goblin Warrens", "monster_theme": "goblin",
                 "monsters_killed": 8, "total_monsters": 8, "damage_taken": 5,
                 "close_calls": 0, "turns_taken": 30, "difficulty_rating": 3.0}
            ],
            "performance_summary": "Player dominated.",
            "difficulty_adjustment": 1.3,
            "narrative_continuity": "Previous levels: Goblin Warrens. Escalate.",
            "target_depth": 2,
        }
        prompt = agent.build_evolution_prompt(ctx, depth=2)
        assert "Goblin Warrens" in prompt
        assert "Player dominated" in prompt
        assert "1.3" in prompt
        assert "Escalate" in prompt
        assert "level 2" in prompt.lower()

    def test_build_evolution_prompt_no_previous(self):
        """Test prompt with no previous levels."""
        agent = self._make_agent()
        ctx = {
            "previous_levels": [],
            "performance_summary": "No previous level data.",
            "difficulty_adjustment": 1.0,
            "narrative_continuity": "First level -- no previous narrative.",
            "target_depth": 1,
        }
        prompt = agent.build_evolution_prompt(ctx, depth=1)
        assert "No previous level data" in prompt

    def test_build_evolution_prompt_difficulty_directions(self):
        """Test that difficulty adjustment maps to correct direction strings."""
        agent = self._make_agent()
        base_ctx = {
            "previous_levels": [],
            "performance_summary": "test",
            "narrative_continuity": "test",
            "target_depth": 2,
        }

        # Dominated -> significantly harder
        ctx = {**base_ctx, "difficulty_adjustment": 1.3}
        prompt = agent.build_evolution_prompt(ctx, 2)
        assert "significantly harder" in prompt

        # Struggled -> easier
        ctx = {**base_ctx, "difficulty_adjustment": 0.8}
        prompt = agent.build_evolution_prompt(ctx, 2)
        assert "easier" in prompt

        # Normal -> similar
        ctx = {**base_ctx, "difficulty_adjustment": 1.0}
        prompt = agent.build_evolution_prompt(ctx, 2)
        assert "similar difficulty" in prompt

        # Slight increase
        ctx = {**base_ctx, "difficulty_adjustment": 1.1}
        prompt = agent.build_evolution_prompt(ctx, 2)
        assert "slightly harder" in prompt


class TestDesignEvolvedLevel:
    """Tests for design_evolved_level."""

    def _make_agent(self, mock_response=None, side_effect=None):
        ollama = Mock()
        if side_effect:
            ollama.generate.side_effect = side_effect
        else:
            ollama.generate.return_value = mock_response or json.dumps({
                "theme_name": "Crypt",
                "description": "A dark crypt.",
                "monster_theme": "undead",
                "monsters": [{"name": "skeleton", "symbol": "s", "tier": "minion",
                              "count": 4, "hp": 10, "power": 3, "defense": 1,
                              "speed": 60, "ai_type": "aggressive"}],
            })
        level_design = Mock()
        llm_logger = Mock()
        llm_logger.estimate_prompt_tokens.return_value = 100
        headroom_mock = Mock()
        headroom_mock.max_context_tokens = 4096
        headroom_mock.headroom_tokens = 3000
        llm_logger.check_headroom.return_value = headroom_mock
        return DungeonMasterAgent(ollama, level_design, llm_logger)

    def test_design_evolved_level_success(self):
        """Test successful evolved level design."""
        agent = self._make_agent()
        ctx = {
            "previous_levels": [],
            "performance_summary": "test",
            "difficulty_adjustment": 1.0,
            "narrative_continuity": "test",
            "target_depth": 2,
        }
        result = agent.design_evolved_level(ctx, 2)
        assert "theme_name" in result
        assert result["theme_name"] == "Crypt"

    def test_design_evolved_level_failure(self):
        """Test evolved level design with LLM failure."""
        agent = self._make_agent(side_effect=Exception("LLM error"))
        ctx = {"previous_levels": [], "performance_summary": "test",
               "difficulty_adjustment": 1.0, "narrative_continuity": "test",
               "target_depth": 2}
        result = agent.design_evolved_level(ctx, 2)
        assert result == {}

    def test_design_evolved_level_invalid_json(self):
        """Test evolved level design with unparseable response."""
        agent = self._make_agent(mock_response="not json at all")
        ctx = {"previous_levels": [], "performance_summary": "test",
               "difficulty_adjustment": 1.0, "narrative_continuity": "test",
               "target_depth": 2}
        result = agent.design_evolved_level(ctx, 2)
        assert result == {}


class TestFloorScorecard:
    """The floor record is measurement, not a difficulty multiplier."""

    def _make_game(self):
        from types import SimpleNamespace
        from darkdelve import Game

        game = object.__new__(Game)
        game.state = SimpleNamespace(depth=2, branch="main", stones_taken=2)
        game.turn = 60
        game.player = SimpleNamespace(hp=20, max_hp=30)
        game.current_theme = SimpleNamespace(
            name="Goblin Warrens", monster_theme="goblin")
        game.entities = [game.player]
        game.dm_context = game._new_dm_context()
        return game

    def test_damage_and_close_call_are_recorded_once(self):
        game = self._make_game()
        game._note_player_damage(10)
        game.player.hp = 5
        game._note_player_damage(5)
        assert game.dm_context["current_level_damage_taken"] == 15
        assert game.dm_context["current_level_close_calls"] == 1

    def test_record_uses_floor_counters(self):
        game = self._make_game()
        game.dm_context["current_level_kills"] = 5
        game.dm_context["current_level_damage_taken"] = 15
        game.dm_context["current_level_close_calls"] = 1
        game.dm_context["total_level_monsters"] = 8
        game.dm_context["current_level_start_turn"] = 10
        game._record_level_performance()
        record = game.dm_context["levels"][0]
        assert record["monsters_killed"] == 5
        assert record["damage_taken"] == 15
        assert record["turns_taken"] == 50
        assert record["stones_taken"] == 2

    def test_record_bounds_history_to_ten(self):
        game = self._make_game()
        game.dm_context["levels"] = [
            {"depth": i, "theme_name": f"Level {i}", "monster_theme": "goblin",
             "monsters_killed": 5, "total_monsters": 8, "turns_taken": 30,
             "damage_taken": 20, "max_hp": 30, "close_calls": 0,
             "stones_taken": 0}
            for i in range(10)
        ]
        game._record_level_performance()
        assert len(game.dm_context["levels"]) == 10
        assert game.dm_context["levels"][-1]["depth"] == 2

    def test_no_context_is_a_no_op(self):
        from darkdelve import Game

        game = object.__new__(Game)
        game.dm_context = None
        game._record_level_performance()
        game._note_player_damage(5)


class TestBackwardCompatibility:
    """Tests that DM-disabled mode still works."""

    def test_generate_level_without_dm(self):
        """Test that level generation works when DM is disabled."""
        pass

    def test_procedural_fallback_when_llm_unavailable(self):
        """Test that procedural generation is used when LLM fails."""
        pass


class TestLLMEvolvedRosterWorker:
    """Tests for evolved_roster request type in llm_worker."""

    def test_worker_processes_evolved_roster(self):
        """Test that worker handles evolved_roster request type."""
        request_queue = queue.Queue()
        response_queue = queue.Queue()
        with tempfile.TemporaryDirectory() as tmpdir:
            logger = LLMLogger(log_dir=tmpdir)

        dm_agent = Mock(spec=DungeonMasterAgent)
        dm_agent.design_evolved_level.return_value = {
            "theme_name": "Crypt",
            "monsters": [{"name": "skeleton", "tier": "minion", "count": 4}],
        }

        request_queue.put({
            'type': 'evolved_roster',
            'depth': 2,
            'theme': 'undead',
            'evolution_context': {
                'previous_levels': [],
                'performance_summary': 'test',
                'difficulty_adjustment': 1.0,
                'narrative_continuity': 'test',
                'target_depth': 2,
            },
            'turn_number': 1,
            'prompt_summary': 'evolved_roster',
        })
        request_queue.put(None)

        llm_worker_func(request_queue, response_queue, dm_agent, logger, 5)

        assert not response_queue.empty()
        response = response_queue.get_nowait()
        assert response['success'] is True
        dm_agent.design_evolved_level.assert_called_once()

    def test_worker_handles_evolved_roster_failure(self):
        """Test worker handles evolved_roster failure gracefully."""
        request_queue = queue.Queue()
        response_queue = queue.Queue()
        with tempfile.TemporaryDirectory() as tmpdir:
            logger = LLMLogger(log_dir=tmpdir)

        dm_agent = Mock(spec=DungeonMasterAgent)
        dm_agent.design_evolved_level.return_value = {}

        request_queue.put({
            'type': 'evolved_roster',
            'depth': 2,
            'theme': 'undead',
            'evolution_context': {},
            'turn_number': 1,
            'prompt_summary': 'evolved_roster',
        })
        request_queue.put(None)

        llm_worker_func(request_queue, response_queue, dm_agent, logger, 5)

        assert not response_queue.empty()
        response = response_queue.get_nowait()
        assert response['success'] is False


class TestBehaviorWithContextWorker:
    """Tests for behavior_with_context request type."""

    def test_worker_processes_behavior_with_context(self):
        """Test that worker handles behavior_with_context request type."""
        request_queue = queue.Queue()
        response_queue = queue.Queue()
        with tempfile.TemporaryDirectory() as tmpdir:
            logger = LLMLogger(log_dir=tmpdir)

        dm_agent = Mock(spec=DungeonMasterAgent)
        mock_script = Mock()
        mock_script.to_dict.return_value = {"script_id": "test"}
        dm_agent.generate_behavior_script.return_value = mock_script

        request_queue.put({
            'type': 'behavior_with_context',
            'entity_id': 'entity_1',
            'mob_type': 'goblin',
            'perception': {},
            'social_context': 'original context',
            'dm_narrative_context': 'The dungeon grows darker.',
            'valid_conditions': ['can_see_player'],
            'valid_actions': ['attack'],
            'turn_number': 1,
            'prompt_summary': 'behavior_ctx',
        })
        request_queue.put(None)

        llm_worker_func(request_queue, response_queue, dm_agent, logger, 5)

        assert not response_queue.empty()
        response = response_queue.get_nowait()
        assert response['success'] is True
        call_args = dm_agent.generate_behavior_script.call_args
        social_context_used = call_args.kwargs.get('social_context', '')
        assert 'DM Narrative' in social_context_used
        assert 'The dungeon grows darker.' in social_context_used
