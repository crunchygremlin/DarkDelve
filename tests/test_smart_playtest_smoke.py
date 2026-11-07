"""Smoke test for the deterministic playtest agent."""

from pathlib import Path
from unittest.mock import patch

import darkdelve
from playtest.instruction_bus import InstructionBus
from playtest.smart_playtest import ALLOWED_ACTIONS, SmartExplorationAgent
from src.infrastructure.services.mcp_integration import MCPPlaytester
from ollama_playtester import PlaytestConfig, TelemetryStore


def test_smart_agent_runs_200_turns_and_writes_telemetry(tmp_path, monkeypatch):
    monkeypatch.setattr(darkdelve, "CACHE_PATH", tmp_path)
    monkeypatch.setattr(darkdelve, "HIGHSCORES_PATH", tmp_path / "highscores.json")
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
