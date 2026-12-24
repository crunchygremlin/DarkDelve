"""Smoke test for the new-changes playtest (seed 20260605).

Verifies the two fixes that shipped with the new-changes pass:
  * combat damage log carries the raw d10 roll (d10_roll + "[d10:" flavor text)
  * monster-vs-monster out-of-range attacks do not flood the general message log
"""
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

import darkdelve
from playtest.smart_playtest import SmartExplorationAgent
from src.infrastructure.services.mcp_integration import MCPPlaytester
from ollama_playtester import PlaytestConfig, TelemetryStore
from playtest.instruction_bus import InstructionBus


@pytest.mark.integration
def test_new_changes_smoke_seed_20260605(tmp_path, monkeypatch):
    monkeypatch.setattr("src.application.game_session.game.CACHE_PATH", tmp_path)
    monkeypatch.setattr(
        "src.application.game_session.game.HIGHSCORES_PATH", tmp_path / "highscores.json"
    )
    monkeypatch.setitem(darkdelve.CONFIG["game"], "seed", 20260605)
    monkeypatch.setitem(darkdelve.CONFIG["dungeon_master"], "enabled", False)

    with patch.object(darkdelve.EmbeddedOllama, "start", return_value=False):
        game = darkdelve.Game()
        game.initialize()

    agent = SmartExplorationAgent(game=game, max_depth=2, seed=20260605)
    telemetry_path = tmp_path / "smart.jsonl"
    config = PlaytestConfig(
        max_turns=120,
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

    # Combat damage log must carry the raw d10 roll.
    log = game.combat_damage_log
    assert len(log.entries) > 0, "expected combat events"
    d10_entries = [e for e in log.entries if "[d10:" in (e.flavor_text or "")]
    assert d10_entries, "no combat entry shows the raw d10 roll"
    assert all(hasattr(e, "d10_roll") for e in log.entries)

    # Monster-vs-monster out-of-range spam must not reach the general message log.
    player_name = getattr(game.state, "player_name", "Adventurer")
    oor_messages = [
        m for m in getattr(game, "message_log", [])
        if "is out of range to attack" in str(m)
    ]
    monster_vs_monster_oor = [
        m for m in oor_messages
        if "Adventurer" not in str(m)  # defender is not the player
        and not str(m).startswith(player_name)  # attacker is not the player
    ]
    # A monster attacking the player out of range is allowed; monster-vs-monster is not.
    for m in monster_vs_monster_oor:
        # attacker name is the token before "is out of range"
        attacker = str(m).split(" is out of range")[0].strip()
        assert attacker == player_name or "Adventurer" in str(m), (
            f"monster-vs-monster out-of-range leaked into message_log: {m}"
        )

    try:
        game.cleanup()
    except Exception:
        pass
