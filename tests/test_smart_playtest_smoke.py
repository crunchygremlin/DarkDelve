"""Smoke test for the deterministic playtest agent."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

import darkdelve
from playtest.instruction_bus import InstructionBus
from playtest.smart_playtest import ALLOWED_ACTIONS, SmartExplorationAgent, _summary
from src.infrastructure.services.mcp_integration import MCPPlaytester
from ollama_playtester import PlaytestConfig, TelemetryStore


def test_smart_agent_runs_200_turns_and_writes_telemetry(tmp_path, monkeypatch):
    monkeypatch.setattr("src.application.game_session.game.CACHE_PATH", tmp_path)
    monkeypatch.setattr(
        "src.application.game_session.game.HIGHSCORES_PATH", tmp_path / "highscores.json"
    )
    monkeypatch.setitem(darkdelve.CONFIG["game"], "seed", 1234)
    monkeypatch.setitem(darkdelve.CONFIG["dungeon_master"], "enabled", False)

    with patch.object(darkdelve.EmbeddedOllama, "start", return_value=False):
        game = darkdelve.Game()
        game.initialize()

    agent = SmartExplorationAgent(game=game)
    telemetry_path = tmp_path / "smart.jsonl"
    config = PlaytestConfig(
        max_turns=200,
        telemetry_path=telemetry_path,
        instruction_path=tmp_path / "instructions.json",
    )
    result = MCPPlaytester(
        config=config,
        game=game,
        agent=agent,
        telemetry_store=TelemetryStore(),
        instruction_bus=InstructionBus(tmp_path / "instructions.json"),
        auto_initialize=False,
    ).run()

    assert result.turns > 0
    assert result.status in {"max_turns", "died", "crash", "max_depth", "exit"}
    assert telemetry_path.exists()
    assert len(result.telemetry_entries) >= result.turns

    turn_entries = [e for e in result.telemetry_entries if e.get("event_type") == "turn"]
    assert turn_entries, "expected at least one turn entry"
    assert all(e["action"] in ALLOWED_ACTIONS for e in turn_entries)
    assert all(e.get("macro_goal") for e in turn_entries)
    assert all(isinstance(e["player_position"]["x"], int) for e in turn_entries)
    assert all(isinstance(e["player_position"]["y"], int) for e in turn_entries)


def _retreat_game():
    player = SimpleNamespace(
        x=5, y=5, hp=10, max_hp=100, is_alive=True, blocks=True
    )
    enemy = SimpleNamespace(
        x=5, y=4, hp=5, is_alive=True, blocks=True, name="Goblin"
    )
    return SimpleNamespace(
        player=player,
        entities=[player, enemy],
        dungeon_map=np.zeros((11, 11), dtype=bool),
        state=SimpleNamespace(depth=1, branch="main", kills=0),
    )


def test_low_hp_retreat_commits_to_one_direction():
    agent = SmartExplorationAgent(game=_retreat_game(), seed=7)
    agent.last_action = "a"

    first = agent._retreat_action()
    assert first != "d", "must not immediately reverse into the enemy side"
    assert first in {"w", "s", "a"}

    agent.last_action = first
    second = agent._retreat_action()
    assert second == first
    assert agent.retreat_turns == 2


def test_summary_keeps_crash_status_and_error():
    game = SimpleNamespace(
        player=SimpleNamespace(is_alive=False, hp=0, max_hp=10, nutrition=0),
        state=SimpleNamespace(
            run_id="run", depth=1, branch="main", kills=0,
            death_cause="Killed by Goblin at depth 1",
        ),
    )
    result = SimpleNamespace(status="crash", turns=3, error_message="boom")
    agent = SimpleNamespace(max_depth=None, action_counts={})

    summary = _summary(game, result, 1, 0.1, agent)

    assert summary["status"] == "crash"
    assert summary["error_message"] == "boom"


def test_summary_maps_normal_death_to_died():
    game = SimpleNamespace(
        player=SimpleNamespace(is_alive=False, hp=0, max_hp=10, nutrition=0),
        state=SimpleNamespace(
            run_id="run", depth=1, branch="main", kills=0,
            death_cause="Killed by Goblin at depth 1",
        ),
    )
    result = SimpleNamespace(status="exit", turns=3, error_message="")
    agent = SimpleNamespace(max_depth=None, action_counts={})

    summary = _summary(game, result, 1, 0.1, agent)

    assert summary["status"] == "died"
    assert "error_message" not in summary
