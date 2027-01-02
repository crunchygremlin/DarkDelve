"""Tests for the run's win condition and the endgame transition."""

from unittest.mock import Mock, patch

import pytest
import tcod

import darkdelve
from darkdelve import Game
from src.application.services.endgame_service import EndgameService
from src.domain.agents.dungeon_master_agent import DungeonMasterAgent
from src.domain.value_objects.entity_memory import EntityMemory
from src.domain.value_objects.final_challenge import FINAL_CHALLENGE


@pytest.fixture
def game(tmp_path, monkeypatch):
    monkeypatch.setattr("src.application.game_session.game.CACHE_PATH", tmp_path)
    monkeypatch.setattr(
        "src.application.game_session.game.HIGHSCORES_PATH", tmp_path / "highscores.json"
    )
    # victory()/game_over() pause for the player; tests must not.
    monkeypatch.setattr("src.application.game_session.game.time.sleep", lambda _s: None)
    monkeypatch.setitem(darkdelve.CONFIG["dungeon_master"], "enabled", False)
    with patch.object(darkdelve.EmbeddedOllama, "start", return_value=False):
        instance = Game()
        instance.initialize()
    yield instance
    instance.cleanup()


def test_objective_names_the_warden_and_depth(game):
    objective = game.objective_text()

    assert FINAL_CHALLENGE.name in objective
    assert str(FINAL_CHALLENGE.depth) in objective


def test_killing_the_warden_ends_the_run_in_victory(game):
    game._spawn_final_challenge()
    warden = game._final_challenge_entity
    assert warden is not None

    warden.hp = 0
    game._on_final_challenge_defeated()

    assert game.state.death_cause == "Victory"
    assert game.running is False
    assert FINAL_CHALLENGE.save_flag in game.state.flags
    assert any("VICTORY" in message for message in game.message_log)


@pytest.mark.parametrize(
    "choice, freed, hostile, ending, mood, ending_message",
    [
        ("A", False, True, "left", "insane_hostile", "You leave the entity bound"),
        ("B", True, False, "freed", "serene", "You free the entity"),
    ],
)
def test_both_endgame_choices_show_victory_and_persist_memory(
    game, tmp_path, choice, freed, hostile, ending, mood, ending_message
):
    memory_path = tmp_path / "entity_memory.json"
    agent = DungeonMasterAgent(Mock(), Mock(), Mock())
    agent._entity_memory_path = str(memory_path)
    agent._entity_memory = EntityMemory()
    game.dm_enabled = True
    game.dm_agent = agent
    game.endgame_choice = choice
    game._spawn_final_challenge()
    warden = game._final_challenge_entity
    assert warden is not None

    warden.hp = 0
    game._on_final_challenge_defeated()

    assert game.state.death_cause == "Victory"
    assert game.running is False
    assert any("VICTORY" in message for message in game.message_log)
    assert any(ending_message in message for message in game.message_log)
    disk = EntityMemory.load(str(memory_path))
    assert disk.final_challenge_beaten is True
    assert disk.freed is freed
    assert disk.hostile is hostile
    assert disk.last_run_ending == ending
    assert disk.mood == mood
    assert disk.runs_completed == 1


@pytest.mark.parametrize(
    "key, expected",
    [(tcod.event.KeySym.A, "A"), (tcod.event.KeySym.B, "B")],
)
def test_console_endgame_prompt_reads_choice_key(game, monkeypatch, key, expected):
    monkeypatch.setattr(game, "_uses_console_renderer", lambda: False)
    monkeypatch.setattr(
        game,
        "_wait_for_events",
        lambda: [
            tcod.event.KeyDown(
                scancode=tcod.event.Scancode.A if expected == "A" else tcod.event.Scancode.B,
                sym=key,
                mod=tcod.event.Modifier.NONE,
            )
        ],
    )

    choice = game._prompt_endgame_console(EndgameService.present_options())

    assert choice == expected


def test_leaving_at_the_entrance_is_not_a_victory(game):
    game.player.x, game.player.y = game.stair_up_pos

    game.use_stairs_up()

    assert game.running is False
    assert game.state.death_cause is None
    assert not any("VICTORY" in message for message in game.message_log)
    assert any("unfinished" in message for message in game.message_log)


def test_level_up_raises_power_as_well_as_health(game):
    player = game.player
    starting_power = player.power

    player.xp = player.xp_to_next
    game.check_level_up()

    assert player.level == 2
    assert player.power == starting_power + 2
    assert player.hp == player.max_hp


def test_api_reports_goal_and_victory_status(tmp_path, monkeypatch):
    from playtest.tester_api import PlaytestSession, Scenario

    monkeypatch.setattr("src.application.game_session.game.CACHE_PATH", tmp_path)
    monkeypatch.setattr(
        "src.application.game_session.game.HIGHSCORES_PATH", tmp_path / "highscores.json"
    )
    session = PlaytestSession(Scenario.from_dict({"seed": 4242, "max_turns": 5}))
    try:
        observation = session.observation()
        assert FINAL_CHALLENGE.name in observation["goal"]
        assert observation["victory"] is False

        session._game.state.death_cause = "Victory"
        session._game.running = False
        session._refresh_status()
        assert session.status == "victory"
    finally:
        session.close()
