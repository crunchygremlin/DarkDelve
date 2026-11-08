"""Contract tests for the Phase F Game/session extraction."""

import darkdelve
from src.application.game_session.game import Game
from src.application.game_session.game_state import GameState
from src.application.game_session.systems import IdentificationSystem, SurvivalSystem
from src.application.services.commander_llm import (
    enqueue_commander_prompt,
    get_llm_metrics,
    interpret_commander_action,
    llm_metrics,
    llm_request_queue,
    llm_response_queue,
    local_llm_worker,
    process_llm_responses,
    validate_llm_response,
)
from src.infrastructure.configuration.game_config import CONFIG
from src.infrastructure.configuration.paths import (
    ASSETS_PATH,
    CACHE_PATH,
    CONFIG_PATH,
    HIGHSCORES_PATH,
    SAVES_PATH,
    VENDOR_PATH,
)
from src.infrastructure.external.embedded_ollama import EmbeddedOllama
from src.infrastructure.persistence.game_save import SaveSystem
from src.infrastructure.persistence.run_highscores import HighScores
from src.presentation.input_handler import InputHandler
from src.presentation.theme import COLORS, ROGUELIKE_SYMBOLS, get_symbol
from src.presentation.ui import UI


def test_phase_f_runtime_is_reexported_by_identity():
    assert darkdelve.Game is Game
    assert darkdelve.GameState is GameState
    assert darkdelve.IdentificationSystem is IdentificationSystem
    assert darkdelve.SurvivalSystem is SurvivalSystem
    assert darkdelve.EmbeddedOllama is EmbeddedOllama
    assert darkdelve.SaveSystem is SaveSystem
    assert darkdelve.HighScores is HighScores
    assert darkdelve.UI is UI
    assert darkdelve.InputHandler is InputHandler
    assert darkdelve.COLORS is COLORS
    assert darkdelve.ROGUELIKE_SYMBOLS is ROGUELIKE_SYMBOLS
    assert darkdelve.get_symbol is get_symbol
    assert darkdelve.CONFIG is CONFIG
    assert darkdelve.CACHE_PATH is CACHE_PATH
    assert darkdelve.HIGHSCORES_PATH is HIGHSCORES_PATH


def test_phase_f_legacy_llm_helpers_are_reexported_by_identity():
    assert darkdelve.interpret_commander_action is interpret_commander_action
    assert darkdelve.validate_llm_response is validate_llm_response
    assert darkdelve.local_llm_worker is local_llm_worker
    assert darkdelve.enqueue_commander_prompt is enqueue_commander_prompt
    assert darkdelve.process_llm_responses is process_llm_responses
    assert darkdelve.get_llm_metrics is get_llm_metrics
    assert darkdelve.llm_metrics is llm_metrics
    assert darkdelve.llm_request_queue is llm_request_queue
    assert darkdelve.llm_response_queue is llm_response_queue


def test_game_and_runtime_classes_live_in_their_expected_modules():
    assert Game.__module__ == "src.application.game_session.game"
    assert GameState.__module__ == "src.application.game_session.game_state"
    assert IdentificationSystem.__module__ == "src.application.game_session.systems"
    assert SurvivalSystem.__module__ == "src.application.game_session.systems"
    assert EmbeddedOllama.__module__ == "src.infrastructure.external.embedded_ollama"
    assert SaveSystem.__module__ == "src.infrastructure.persistence.game_save"
    assert HighScores.__module__ == "src.infrastructure.persistence.run_highscores"
    assert UI.__module__ == "src.presentation.ui"
    assert InputHandler.__module__ == "src.presentation.input_handler"


def test_game_constructs_with_extracted_runtime_systems():
    game = Game()

    assert game.state.__class__ is GameState
    assert game.identification.__class__ is IdentificationSystem
    assert game.survival.__class__ is SurvivalSystem
    assert game.save_system.__class__ is SaveSystem
    assert game.highscores.__class__ is HighScores
    assert game.dungeon_generator.__class__ is darkdelve.DungeonGenerator
    assert game.agent_manager is not None
    assert game.player is None
    assert game.dungeon_map is None
    assert game.running is True


def test_facade_still_exposes_entry_point_paths():
    assert str(CONFIG_PATH).endswith("config/game.yaml")
    assert str(ASSETS_PATH).endswith("assets")
    assert str(VENDOR_PATH).endswith("vendor")
    assert str(SAVES_PATH).endswith("saves")
