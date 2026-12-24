"""Tests for the HTTP playtest API.

(mosan: p_mxwe83zk_44a7c7) smoke test coverage tracked here.
"""

import json
import threading
import urllib.error
import urllib.request

import pytest

from playtest.tester_api import (
    ACTIONS,
    PlaytestSession,
    Scenario,
    SessionFinished,
    create_server,
)


def _isolate(monkeypatch, tmp_path):
    monkeypatch.setattr("src.application.game_session.game.CACHE_PATH", tmp_path)
    monkeypatch.setattr(
        "src.application.game_session.game.HIGHSCORES_PATH", tmp_path / "highscores.json"
    )


def _session(tmp_path, monkeypatch, **scenario):
    _isolate(monkeypatch, tmp_path)
    params = {"seed": 4242, "max_turns": 5, "player_class": "warrior"}
    params.update(scenario)
    return PlaytestSession(Scenario.from_dict(params))


def test_scenario_defaults_and_normalizes():
    scenario = Scenario.from_dict({"seed": 7, "player_class": "Rogue", "max_turns": 3})

    assert scenario.seed == 7
    assert scenario.player_class == "rogue"
    assert scenario.max_turns == 3
    assert scenario.llm is False
    assert scenario.to_dict()["dungeon"]["width"] == 80


def test_scenario_rejects_bad_input():
    with pytest.raises(ValueError, match="player_class"):
        Scenario.from_dict({"player_class": "bard"})
    with pytest.raises(ValueError, match="unknown scenario keys"):
        Scenario.from_dict({"turbo": True})
    with pytest.raises(ValueError, match="room_max_size"):
        Scenario.from_dict({"dungeon": {"room_min_size": 20, "room_max_size": 5}})
    with pytest.raises(ValueError, match="max_turns"):
        Scenario.from_dict({"max_turns": 0})


def test_session_observes_and_steps(tmp_path, monkeypatch):
    session = _session(tmp_path, monkeypatch)
    try:
        first = session.observation()
        assert first["session_id"]
        assert first["status"] == "running"
        assert first["player"]["class"] == "warrior"
        assert first["player"]["hp"] > 0
        assert first["frame"]
        assert first["legal_actions"] == list(ACTIONS)
        assert isinstance(first["inventory"], list)
        assert first["depth"] == 1

        stepped = session.act("e")
        assert stepped["turn"] == 1
        assert session.history[0]["action"] == "e"
        assert session.telemetry(limit=5)["turns"] == 1
    finally:
        session.close()


def test_session_rejects_unknown_action(tmp_path, monkeypatch):
    session = _session(tmp_path, monkeypatch)
    try:
        with pytest.raises(ValueError, match="unsupported action"):
            session.act("z")
        assert session.turn == 0
    finally:
        session.close()


def test_session_stops_at_turn_cap(tmp_path, monkeypatch):
    session = _session(tmp_path, monkeypatch, max_turns=2)
    try:
        session.act("e")
        finished = session.act("e")
        assert finished["status"] == "max_turns"
        with pytest.raises(SessionFinished):
            session.act("e")
    finally:
        session.close()


def test_http_round_trip(tmp_path, monkeypatch):
    _isolate(monkeypatch, tmp_path)
    httpd = create_server("127.0.0.1", 0)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"

    def call(path, payload=None, method="GET"):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            base + path,
            data=data,
            headers={"Content-Type": "application/json"},
            method=method,
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)

    try:
        schema = call("/scenario-schema")
        assert "warrior" in schema["scenario"]["player_class"]["choices"]

        created = call("/sessions", {"seed": 11, "max_turns": 4}, "POST")
        session_id = created["session_id"]
        assert created["status"] == "running"

        stepped = call(
            f"/sessions/{session_id}/actions", {"action": "e"}, "POST"
        )
        assert stepped["turn"] == 1

        telemetry = call(f"/sessions/{session_id}/telemetry?limit=1")
        assert telemetry["entries"][-1]["turn"] == 1

        closed = call(f"/sessions/{session_id}", method="DELETE")
        assert closed["status"] == "closed"

        with pytest.raises(urllib.error.HTTPError) as excinfo:
            call(f"/sessions/{session_id}")
        assert excinfo.value.code == 404
    finally:
        httpd.shutdown()
        httpd.server_close()
        httpd.app.close_current()


def test_observation_exposes_colour_and_camera(tmp_path, monkeypatch):
    session = _session(tmp_path, monkeypatch)
    try:
        observed = session.observation()
        rows = observed["frame"].split("\n")
        colors = observed["frame_colors"]

        assert len(colors) == len(rows)
        assert all(len(row) == 6 * len(text) for row, text in zip(colors, rows))
        assert all(set(row) <= set("0123456789abcdef") for row in colors)
        assert len({row[:6] for row in colors}) > 1

        camera = observed["camera"]
        screen = observed["player_screen"]
        assert screen["x"] == observed["player"]["x"] - camera["x"]
        assert screen["y"] == observed["player"]["y"] - camera["y"]
        assert 0 <= screen["x"] < len(rows[0])
        assert 0 <= screen["y"] < len(rows)
    finally:
        session.close()


def test_scenario_accepts_start_depth_and_tourist():
    scenario = Scenario.from_dict({"start_depth": 3, "tourist": True})

    assert scenario.start_depth == 3
    assert scenario.tourist is True
    assert scenario.to_dict()["start_depth"] == 3
    assert scenario.to_dict()["tourist"] is True

    with pytest.raises(ValueError, match="start_depth"):
        Scenario.from_dict({"start_depth": 0})
    with pytest.raises(ValueError, match="tourist"):
        Scenario.from_dict({"tourist": "yes"})


def test_session_starts_at_requested_depth_and_survives_as_tourist(tmp_path, monkeypatch):
    session = _session(tmp_path, monkeypatch, start_depth=3, tourist=True, max_turns=8)
    try:
        first = session.observation()
        assert first["depth"] == 3
        assert first["turn"] == 0

        for _ in range(6):
            observed = session.act("e")
            assert observed["status"] == "running"
            assert observed["player"]["hp"] == observed["player"]["max_hp"]
    finally:
        session.close()
