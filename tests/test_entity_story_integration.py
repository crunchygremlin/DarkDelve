"""Integration test for Entity Story feature - exercises darkdelve.py path."""

import copy
import pytest
import sys
import os
import tempfile
from unittest.mock import Mock, patch, MagicMock

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from darkdelve import Game
from src.domain.value_objects.final_challenge import FINAL_CHALLENGE
from src.domain.value_objects.clue_directive import ClueDirective
from src.domain.agents.commander_agent import CommanderAgent
from src.domain.value_objects.entity_memory import EntityMemory


class TestEntityStoryIntegration:
    """Integration tests that exercise the darkdelve.py entity story path."""
    
    @pytest.fixture
    def game(self, tmp_path):
        """Create a Game instance with mocked dependencies."""
        # Create a temp entity memory file to avoid polluting shared cache
        temp_memory_path = str(tmp_path / "entity_memory.json")
        
        with patch('src.application.game_session.game.EmbeddedOllama') as mock_ollama, \
             patch('src.application.game_session.game.ContentCache'), \
             patch('src.application.game_session.game.create_renderer') as mock_renderer, \
             patch('src.application.game_session.game.UI'), \
             patch('src.application.game_session.game.InputHandler'), \
             patch('src.application.game_session.game.DungeonGenerator'), \
             patch('src.application.game_session.game.ContentGenerator'), \
             patch('src.application.game_session.game.AgentManager'), \
             patch('src.application.game_session.game.AgentTurnProcessor'), \
             patch('src.application.game_session.game.llm_worker_func'), \
             patch('src.application.game_session.game.OllamaService'), \
             patch('src.application.game_session.game.LevelDesignService'), \
             patch('src.application.game_session.game.DungeonMasterAgent') as mock_dm_agent_class, \
             patch('src.application.game_session.game.LLMLogger'), \
             patch('src.application.game_session.game.threading.Thread'):
            
            # Setup mocks
            mock_ollama_instance = Mock()
            mock_ollama_instance.start.return_value = True
            mock_ollama_instance.ensure_model.return_value = True
            mock_ollama.return_value = mock_ollama_instance
            
            mock_renderer_instance = Mock()
            mock_renderer_instance._context = Mock()
            mock_renderer.return_value = mock_renderer_instance
            
            # Create a real EntityMemory instance backed by temp file
            entity_memory = EntityMemory()
            entity_memory.theme = "A forgotten prison at the world's edge"
            entity_memory.mood = "cynical"
            entity_memory.hostile = False
            entity_memory.freed = False
            entity_memory.final_challenge_beaten = False
            entity_memory.runs_completed = 0
            # Wrap methods with Mock to track calls
            entity_memory.add_clue = Mock(wraps=entity_memory.add_clue)
            entity_memory.persist = Mock(wraps=entity_memory.persist)
            
            # Create a mock DM agent
            mock_dm_agent = Mock()
            mock_dm_agent.get_theme.return_value = entity_memory.theme
            mock_dm_agent.get_mood.return_value = entity_memory.mood
            mock_dm_agent.get_entity_memory.return_value = entity_memory
            mock_dm_agent.generate_clue_directives.return_value = [
                ClueDirective(kind="note", text="The walls whisper of a prisoner below", depth=2, target_mob=""),
                ClueDirective(kind="mural", text="A carving shows a giant chained to bedrock", depth=2, target_mob=""),
            ]
            mock_dm_agent._entity_memory_path = temp_memory_path
            mock_dm_agent_class.return_value = mock_dm_agent
            
            # Mock config - use temp path for entity memory
            import darkdelve
            original_config = copy.deepcopy(darkdelve.CONFIG)
            darkdelve.CONFIG['dungeon_master'] = {
                'enabled': True,
                'ollama_endpoint': 'http://localhost:11434',
                'entity_memory_path': temp_memory_path,
                'log_path': 'logs/llm_activity.json',
                'max_calls_per_turn': 5
            }
            darkdelve.CONFIG['dungeon']['max_depth'] = 26
            darkdelve.CONFIG['entity'] = {'clue_max_per_level': 3}
            
            game = Game()
            game.dm_enabled = True
            game.dm_agent = mock_dm_agent
            
            # Mock player
            game.player = Mock()
            game.player.is_alive = True
            game.player.x = 10
            game.player.y = 10
            game.player.speed = 100
            game.player.tick_effects = Mock()
            
            # Mock state
            game.state = Mock()
            game.state.flags = set()
            game.state.depth = 1
            game.state.branch = "main"
            game.state.turn = 0
            game.state.player_class = "martial"
            game.state.player_name = "TestPlayer"
            
            # Mock other components
            game.dungeon_map = Mock()
            game.dungeon_map.shape = (80, 50)
            # Make dungeon_map return False for floor tiles (so it's walkable)
            game.dungeon_map.__getitem__ = Mock(return_value=False)  # All floor
            
            game.entities = [game.player]
            game.energy_system = Mock()
            game.energy_system.add_entity = Mock()
            game.energy_system.tick_energy = Mock()
            game.energy_system.next_actor = Mock(return_value=None)
            
            game.fov_system = Mock()
            # compute() sets explored internally, so we need to mock it properly
            def mock_compute(dungeon_map, x, y):
                game.fov_system.explored = Mock()
                game.fov_system.explored.copy = Mock(return_value=Mock())
                return Mock()
            game.fov_system.compute = Mock(side_effect=mock_compute)
            game.fov_system.explored = Mock()
            game.fov_system.explored.copy = Mock(return_value=Mock())
            
            game.agent_manager = Mock()
            game.agent_manager.register_agent = Mock()
            game.agent_manager.get_agent_for_entity = Mock(return_value=None)
            
            game.turn_processor = Mock()
            game.turn_processor.process_actor_turn = Mock()
            
            game.content_generator = Mock()
            game.content_generator.generate_level_theme = Mock(return_value=Mock(
                name="Test Level",
                description="A test level",
                monster_theme="test",
                loot_theme="test",
                difficulty=1.0,
                room_count=5,
                trap_density=0.1,
                treasure_density=0.1,
                ambient_description="",
                tile_set="dungeon",
                hazards=[],
                boss=None
            ))
            game.content_generator.generate_monster_roster = Mock(return_value=Mock(
                mobs={"test": Mock(symbol='r', color=(255,0,0), name="Rat", hp=10, power=2, defense=1, speed=50, tier=Mock(value="minion"), is_commander=False)}
            ))
            game.content_generator.generate_items = Mock(return_value=[])
            
            game.dungeon_generator = Mock()
            game.dungeon_generator.generate_level = Mock(return_value=(
                game.dungeon_map, [], (10, 10), (20, 20), (5, 5), []
            ))
            
            game.save_system = Mock()
            game.save_system.delete = Mock()
            
            game.highscores = Mock()
            game.highscores.add = Mock()
            
            game.renderer = mock_renderer_instance
            game.ui = Mock()
            game.input_handler = Mock()
            game.combat_log = Mock()
            game.combat_log.new_turn = Mock()
            
            game.message_log = []
            game.add_message = Mock()
            
            game._find_free_floor = Mock(return_value=(15, 15))
            game.clue_murals = {}
            game._shown_murals = set()
            game._final_challenge_entity = None
            game._final_defeated = False
            game.stair_down_pos = (20, 20)
            game.stair_up_pos = (5, 5)
            
            try:
                yield game
            finally:
                # Game holds this shared config object, so restore it in place.
                darkdelve.CONFIG.clear()
                darkdelve.CONFIG.update(original_config)
    
    def test_place_clue_directives_method_exists(self, game):
        """Test that _place_clue_directives method exists and is callable."""
        assert hasattr(game, '_place_clue_directives')
        assert callable(getattr(game, '_place_clue_directives'))
    
    def test_spawn_final_challenge_method_exists(self, game):
        """Test that _spawn_final_challenge method exists and is callable."""
        assert hasattr(game, '_spawn_final_challenge')
        assert callable(getattr(game, '_spawn_final_challenge'))
    
    def test_on_final_challenge_defeated_method_exists(self, game):
        """Test that _on_final_challenge_defeated method exists and is callable."""
        assert hasattr(game, '_on_final_challenge_defeated')
        assert callable(getattr(game, '_on_final_challenge_defeated'))
    
    def test_place_clue_directives_runs_without_error(self, game):
        """Test that _place_clue_directives runs without raising AttributeError."""
        # This was the original crash: AttributeError: 'Game' object has no attribute '_place_clue_directives'
        game._place_clue_directives(2, "main")
        
        # Verify clues were placed
        assert len(game.entities) >= 1  # At least player + clues
        assert game.dm_agent.generate_clue_directives.called
        assert game.dm_agent.get_entity_memory().add_clue.called
    
    def test_spawn_final_challenge_at_depth_26(self, game):
        """Test that _spawn_final_challenge spawns the Warden at depth 26."""
        game.state.depth = 26
        game.state.branch = "abyss"
        game.state.flags = set()  # No defeated_abyss_final flag
        
        game._spawn_final_challenge()
        
        # Verify final challenge entity was created
        assert game._final_challenge_entity is not None
        assert game._final_challenge_entity.is_final_challenge is True
        assert game._final_challenge_entity.name == FINAL_CHALLENGE.name
        assert game._final_challenge_entity.hp == FINAL_CHALLENGE.hp
        assert game._final_challenge_entity.power == FINAL_CHALLENGE.power
        assert game._final_challenge_entity.defense == FINAL_CHALLENGE.defense
        
        # Verify agent was registered
        game.agent_manager.register_agent.assert_called()
        
        # Verify message was added
        game.add_message.assert_called()
    
    def test_spawn_final_challenge_skipped_if_flag_set(self, game):
        """Test that _spawn_final_challenge is skipped if save_flag is already set."""
        game.state.flags.add(FINAL_CHALLENGE.save_flag)
        game._spawn_final_challenge()
        
        # Should not spawn anything
        assert game._final_challenge_entity is None
    
    def test_on_final_challenge_defeated_sets_flag_and_triggers_endgame(self, game):
        """Test that _on_final_challenge_defeated sets flag and triggers endgame."""
        # Setup final challenge entity
        game._final_challenge_entity = Mock()
        game._final_challenge_entity.is_alive = False
        game._final_defeated = False
        
        with patch.object(game, '_trigger_endgame') as mock_trigger:
            game._on_final_challenge_defeated()
            
            # Verify flag was set
            assert FINAL_CHALLENGE.save_flag in game.state.flags
            assert game._final_defeated is True
            
            # Verify entity memory updated
            mem = game.dm_agent.get_entity_memory()
            assert mem.final_challenge_beaten is True
            mem.persist.assert_called()
            
            # Verify endgame was triggered
            mock_trigger.assert_called_once()
            
            # Verify message
            game.add_message.assert_called_with("The Warden falls. The way to the entity is open.")
    
    def test_generate_standard_level_calls_clue_directives(self, game):
        """Test that _generate_standard_level calls _place_clue_directives."""
        with patch.object(game, '_place_clue_directives') as mock_place_clues, \
             patch.object(game, '_spawn_final_challenge') as mock_spawn_final:
            
            game._generate_standard_level(2, "main")
            
            mock_place_clues.assert_called_once_with(2, "main", game.floor_plan)
    
    def test_generate_standard_level_calls_spawn_final_at_depth_26(self, game):
        """Test that _generate_standard_level calls _spawn_final_challenge at depth 26."""
        with patch.object(game, '_place_clue_directives'), \
             patch.object(game, '_spawn_final_challenge') as mock_spawn_final:
            
            game.state.flags = set()
            game._generate_standard_level(26, "abyss")
            
            mock_spawn_final.assert_called_once()
    
    def test_generate_standard_level_skips_final_if_flag_set(self, game):
        """Test that _generate_standard_level skips final challenge if flag is set."""
        with patch.object(game, '_place_clue_directives'), \
             patch.object(game, '_spawn_final_challenge') as mock_spawn_final:
            
            game.state.flags.add(FINAL_CHALLENGE.save_flag)
            game._generate_standard_level(26, "abyss")
            
            mock_spawn_final.assert_not_called()
    
    def test_telemetry_emitted_for_clues(self, game):
        """Test that EntityStoryTelemetry.emit_clue_placed is called for each clue."""
        with patch('src.domain.services.entity_story_telemetry.EntityStoryTelemetry.emit_clue_placed') as mock_emit:
            game._place_clue_directives(2, "main")
            
            # Should be called for each clue directive
            assert mock_emit.call_count == 2
            mock_emit.assert_any_call(2, "note", "The walls whisper of a prisoner below")
            mock_emit.assert_any_call(2, "mural", "A carving shows a giant chained to bedrock")
    
    def test_telemetry_emitted_for_mood_at_each_depth(self, game):
        """Test that EntityStoryTelemetry.emit_entity_mood is called at each depth."""
        with patch('src.domain.services.entity_story_telemetry.EntityStoryTelemetry.emit_entity_mood') as mock_emit:
            game._generate_standard_level(5, "main")
            
            mock_emit.assert_called_once_with(5, "cynical", "A forgotten prison at the world's edge")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])