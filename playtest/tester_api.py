#!/usr/bin/env python3
"""HTTP playtest API for DarkDelve.

Exposes one in-process game as a small JSON API so an external agent (a coding
model with tool calls, a script, a CI job) can play the game one turn at a time
and choose the scenario it wants to test.

    GET    /health                       server and active-session state
    GET    /scenario-schema              allowed scenario keys and actions
    POST   /sessions                     start a scenario, first observation
    GET    /sessions/<id>                current observation
    GET    /sessions/<id>/telemetry      per-turn history
    POST   /sessions/<id>/actions        apply one action
    DELETE /sessions/<id>                close the session and free the game

Only one session runs at a time: the game keeps process-global configuration,
RNG state, and one Ollama client, so concurrent sessions would not be
independent.

Usage:
    python playtest/tester_api.py --host 127.0.0.1 --port 8765
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import threading
import uuid
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Mapping, Optional

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ollama_playtester import extract_stats  # noqa: E402

# Action vocabulary accepted by ``Game.process_action`` and used by the
# playtest agent. Includes inventory/use/equip for item-loop runs (mosan: p_mxw9rjz2_f5e508).
# deterministic playtest agent.
ACTIONS: tuple[str, ...] = (
    "w", "a", "s", "d", "e", "t", " ", ",", ">", "<",
    "m", "up", "down", "enter", "escape",
    "u", "equip", "inventory",
)
PLAYER_CLASSES: tuple[str, ...] = ("warrior", "mage", "rogue", "cleric")
SCENARIO_KEYS = (
    "seed", "player_class", "llm", "max_turns", "start_depth", "tourist", "dungeon"
)
DUNGEON_KEYS = ("width", "height", "max_rooms", "room_min_size", "room_max_size")
DEFAULT_SEED = 20260605

TERMINAL_STATUSES = {"died", "max_turns", "exit", "victory", "closed"}


class SessionFinished(RuntimeError):
    """Raised when an action is submitted to a finished session."""

    def __init__(self, status: str):
        super().__init__(f"session already finished with status {status!r}")
        self.status = status


@dataclass(slots=True)
class Scenario:
    """One reproducible playtest setup."""

    seed: int = DEFAULT_SEED
    player_class: str = "warrior"
    llm: bool = False
    max_turns: int = 500
    start_depth: int = 1
    tourist: bool = False
    width: int = 80
    height: int = 43
    max_rooms: int = 12
    room_min_size: int = 6
    room_max_size: int = 14

    @classmethod
    def from_dict(cls, data: Optional[Mapping[str, Any]]) -> "Scenario":
        """Validate a scenario request body."""

        if data is None:
            data = {}
        if not isinstance(data, Mapping):
            raise ValueError("scenario body must be a JSON object")

        unknown = sorted(set(data) - set(SCENARIO_KEYS))
        if unknown:
            raise ValueError(
                f"unknown scenario keys: {unknown}; allowed: {list(SCENARIO_KEYS)}"
            )

        dungeon = data.get("dungeon") or {}
        if not isinstance(dungeon, Mapping):
            raise ValueError("'dungeon' must be a JSON object")
        unknown_dungeon = sorted(set(dungeon) - set(DUNGEON_KEYS))
        if unknown_dungeon:
            raise ValueError(
                f"unknown dungeon keys: {unknown_dungeon}; allowed: {list(DUNGEON_KEYS)}"
            )

        seed = _as_int(data.get("seed", DEFAULT_SEED), "seed", 0, 2**32 - 1)
        player_class = str(data.get("player_class", "warrior")).strip().lower()
        if player_class not in PLAYER_CLASSES:
            raise ValueError(
                f"player_class must be one of {list(PLAYER_CLASSES)}, got {player_class!r}"
            )
        llm = data.get("llm", False)
        if not isinstance(llm, bool):
            raise ValueError("llm must be true or false")
        max_turns = _as_int(data.get("max_turns", 500), "max_turns", 1, 20000)
        start_depth = _as_int(data.get("start_depth", 1), "start_depth", 1, 50)
        tourist = data.get("tourist", False)
        if not isinstance(tourist, bool):
            raise ValueError("tourist must be true or false")

        width = _as_int(dungeon.get("width", 80), "dungeon.width", 20, 200)
        height = _as_int(dungeon.get("height", 43), "dungeon.height", 15, 120)
        max_rooms = _as_int(dungeon.get("max_rooms", 12), "dungeon.max_rooms", 1, 60)
        room_min_size = _as_int(
            dungeon.get("room_min_size", 6), "dungeon.room_min_size", 3, 30
        )
        room_max_size = _as_int(
            dungeon.get("room_max_size", 14), "dungeon.room_max_size", 3, 40
        )
        if room_max_size < room_min_size:
            raise ValueError("dungeon.room_max_size must be >= dungeon.room_min_size")

        return cls(
            seed=seed,
            player_class=player_class,
            llm=llm,
            max_turns=max_turns,
            start_depth=start_depth,
            tourist=tourist,
            width=width,
            height=height,
            max_rooms=max_rooms,
            room_min_size=room_min_size,
            room_max_size=room_max_size,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize the scenario for API responses."""

        return {
            "seed": self.seed,
            "player_class": self.player_class,
            "llm": self.llm,
            "max_turns": self.max_turns,
            "start_depth": self.start_depth,
            "tourist": self.tourist,
            "dungeon": {
                "width": self.width,
                "height": self.height,
                "max_rooms": self.max_rooms,
                "room_min_size": self.room_min_size,
                "room_max_size": self.room_max_size,
            },
        }


def _as_int(value: Any, name: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}, got {value}")
    return value


class PlaytestSession:
    """One live game plus the turn history an external model inspects."""

    def __init__(self, scenario: Scenario, session_id: Optional[str] = None):
        self.scenario = scenario
        self.session_id = session_id or uuid.uuid4().hex[:12]
        self.turn = 0
        self.status = "running"
        self.history: list[dict[str, Any]] = []
        self.cleanup_error = ""
        self._frame = ""
        self._colors: list[str] = []
        self._stats: dict[str, Any] = {}
        self._previous_globals: dict[tuple[str, str], Any] = {}
        self._game = self._create_game()
        self._game.endgame_choice = "leave"
        self._capture()

    # ------------------------------------------------------------------ setup
    def _create_game(self) -> Any:
        import darkdelve

        config = darkdelve.CONFIG
        self._previous_globals = {
            ("game", "seed"): config["game"].get("seed"),
            ("dungeon_master", "enabled"): config["dungeon_master"].get("enabled"),
            ("dungeon", "width"): config["dungeon"].get("width"),
            ("dungeon", "height"): config["dungeon"].get("height"),
            ("dungeon", "max_rooms"): config["dungeon"].get("max_rooms"),
            ("dungeon", "room_min_size"): config["dungeon"].get("room_min_size"),
            ("dungeon", "room_max_size"): config["dungeon"].get("room_max_size"),
        }

        config["game"]["seed"] = self.scenario.seed
        config["dungeon"]["width"] = self.scenario.width
        config["dungeon"]["height"] = self.scenario.height
        config["dungeon"]["max_rooms"] = self.scenario.max_rooms
        config["dungeon"]["room_min_size"] = self.scenario.room_min_size
        config["dungeon"]["room_max_size"] = self.scenario.room_max_size
        config["dungeon_master"]["enabled"] = self.scenario.llm

        random.seed(self.scenario.seed)
        np.random.seed(self.scenario.seed)

        game = darkdelve.Game()
        game.state.player_class = self.scenario.player_class

        if self.scenario.llm:
            game.initialize()
        else:
            # Deterministic content and no local model: nothing touches the GPU.
            original_start = darkdelve.EmbeddedOllama.start

            def _no_server(_self: Any) -> bool:
                return False

            darkdelve.EmbeddedOllama.start = _no_server
            try:
                game.initialize()
            finally:
                darkdelve.EmbeddedOllama.start = original_start

        self._prepare_scenario(game)
        return game

    def _prepare_scenario(self, game: Any) -> None:
        """Descend to the requested floor and install tourist safety."""

        if self.scenario.start_depth > 1:
            for depth in range(2, self.scenario.start_depth + 1):
                game.generate_level(depth, "main")
            game.turn = 0
            game.state.turn = 0

        if self.scenario.tourist:
            original_attack = game.attack
            player = game.player

            def _attack_without_player_damage(
                attacker: Any,
                defender: Any,
                *args: Any,
                _original: Any = original_attack,
                _player: Any = player,
                **kwargs: Any,
            ) -> Any:
                # A tourist run is for reading the level, not for surviving it.
                if defender is _player:
                    return None
                return _original(attacker, defender, *args, **kwargs)

            game.attack = _attack_without_player_damage
            self._top_up_player(game)

    def _top_up_player(self, game: Any) -> None:
        player = getattr(game, "player", None)
        if player is None:
            return
        player.hp = player.max_hp
        player.nutrition = player.max_nutrition

    def _restore_globals(self) -> None:
        import darkdelve

        config = darkdelve.CONFIG
        for (section, key), value in self._previous_globals.items():
            config[section][key] = value
        self._previous_globals.clear()

    # ----------------------------------------------------------------- state
    def _capture(self) -> None:
        self._frame = self._game.render_frame_text()
        color_reader = getattr(self._game, "console_frame_colors", None)
        self._colors = list(color_reader()) if color_reader else []
        self._stats = extract_stats(self._frame)

    def _refresh_status(self) -> None:
        if self.status in TERMINAL_STATUSES:
            return
        player = getattr(self._game, "player", None)
        if player is None or not getattr(player, "is_alive", False):
            self.status = "died"
        elif self.turn >= self.scenario.max_turns:
            self.status = "max_turns"
        elif getattr(self._game.state, "death_cause", None) == "Victory":
            self.status = "victory"
        elif not getattr(self._game, "running", True):
            self.status = "exit"

    def observation(self) -> dict[str, Any]:
        """Return everything a driving model needs to choose the next action."""

        game = self._game
        state = game.state
        player = game.player
        inventory = getattr(getattr(player, "inventory", None), "items", None) or []

        ui = getattr(game, "ui", None)
        camera = {
            "x": int(getattr(ui, "camera_x", 0) or 0),
            "y": int(getattr(ui, "camera_y", 0) or 0),
        }
        player_x = getattr(player, "x", None)
        player_y = getattr(player, "y", None)
        player_screen = {
            "x": None if player_x is None else player_x - camera["x"],
            "y": None if player_y is None else player_y - camera["y"],
        }
        map_shape = getattr(getattr(game, "dungeon_map", None), "shape", None)
        map_size = (
            {"width": int(map_shape[0]), "height": int(map_shape[1])}
            if map_shape is not None
            else None
        )

        return {
            "session_id": self.session_id,
            "status": self.status,
            "turn": self.turn,
            "scenario": self.scenario.to_dict(),
            "depth": getattr(state, "depth", None),
            "branch": getattr(state, "branch", "main"),
            "goal": getattr(game, "objective_text", lambda: "")(),
            "victory": getattr(state, "death_cause", None) == "Victory",
            "kills": getattr(state, "kills", 0),
            "death_cause": getattr(state, "death_cause", None),
            "stats": dict(self._stats),
            "player": {
                "x": getattr(player, "x", None),
                "y": getattr(player, "y", None),
                "class": getattr(state, "player_class", self.scenario.player_class),
                "level": getattr(player, "level", None),
                "hp": getattr(player, "hp", None),
                "max_hp": getattr(player, "max_hp", None),
                "nutrition": getattr(player, "nutrition", None),
                "is_alive": bool(getattr(player, "is_alive", False)),
            },
            "inventory": [getattr(item, "name", str(item)) for item in inventory],
            "messages": list(getattr(game, "message_log", []))[-12:],
            "legal_actions": list(ACTIONS),
            "frame": self._frame,
            "frame_colors": self._colors,
            "camera": camera,
            "player_screen": player_screen,
            "map_size": map_size,
        }

    # ----------------------------------------------------------------- turns
    def act(self, action: str) -> dict[str, Any]:
        """Apply one action and return the resulting observation."""

        if self.status in TERMINAL_STATUSES:
            raise SessionFinished(self.status)

        normalized = (action or "").strip().lower()
        if normalized not in ACTIONS:
            raise ValueError(
                f"unsupported action {action!r}; legal actions: {list(ACTIONS)}"
            )

        self._game.main_loop(
            action=normalized,
            render_to_stdout=False,
            frame_text=self._frame,
        )
        if self.scenario.tourist:
            self._top_up_player(self._game)
        self.turn += 1
        self._capture()
        self._refresh_status()

        self.history.append(
            {
                "turn": self.turn,
                "action": normalized,
                "status": self.status,
                "depth": getattr(self._game.state, "depth", None),
                "player": {
                    "x": getattr(self._game.player, "x", None),
                    "y": getattr(self._game.player, "y", None),
                    "hp": getattr(self._game.player, "hp", None),
                },
                "stats": dict(self._stats),
            }
        )
        return self.observation()

    def telemetry(self, limit: int = 50) -> dict[str, Any]:
        """Return the per-turn history for this session."""

        limit = max(1, int(limit))
        return {
            "session_id": self.session_id,
            "status": self.status,
            "turns": self.turn,
            "entries": self.history[-limit:],
        }

    def close(self) -> None:
        """Free the game and restore global configuration."""

        if self.status == "closed":
            return
        self.status = "closed"
        try:
            self._game.cleanup()
        except Exception as exc:  # cleanup must never break the API response
            self.cleanup_error = str(exc)
        finally:
            self._restore_globals()


class PlaytestApp:
    """Session bookkeeping shared by the HTTP handlers."""

    def __init__(self) -> None:
        self.session: Optional[PlaytestSession] = None
        self._lock = threading.Lock()

    def create(self, payload: Optional[Mapping[str, Any]]) -> tuple[int, dict[str, Any]]:
        with self._lock:
            if self.session is not None and self.session.status not in TERMINAL_STATUSES:
                return 409, {
                    "error": "a playtest session is already running; "
                             "DELETE it before starting another",
                    "session_id": self.session.session_id,
                }
            if self.session is not None:
                self.session.close()
                self.session = None
            scenario = Scenario.from_dict(payload)
            self.session = PlaytestSession(scenario)
            return 201, self.session.observation()

    def _require(self, session_id: str) -> PlaytestSession:
        if self.session is None or self.session.session_id != session_id:
            raise KeyError(f"unknown session {session_id!r}")
        return self.session

    def observe(self, session_id: str) -> dict[str, Any]:
        return self._require(session_id).observation()

    def act(self, session_id: str, action: str) -> dict[str, Any]:
        with self._lock:
            return self._require(session_id).act(action)

    def telemetry(self, session_id: str, limit: int = 50) -> dict[str, Any]:
        return self._require(session_id).telemetry(limit)

    def close(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            session = self._require(session_id)
            session.close()
            self.session = None
            return {"session_id": session.session_id, "status": session.status}

    def close_current(self) -> None:
        with self._lock:
            if self.session is not None:
                self.session.close()
                self.session = None


def scenario_schema() -> dict[str, Any]:
    """Describe the request shape so a model can author scenarios itself."""

    return {
        "actions": list(ACTIONS),
        "scenario": {
            "seed": {"type": "integer", "default": DEFAULT_SEED, "min": 0, "max": 2**32 - 1},
            "player_class": {
                "type": "string",
                "choices": list(PLAYER_CLASSES),
                "default": "warrior",
            },
            "llm": {
                "type": "boolean",
                "default": False,
                "note": "enable local Ollama content and Dungeon Master generation",
            },
            "max_turns": {"type": "integer", "default": 500, "min": 1, "max": 20000},
            "start_depth": {
                "type": "integer",
                "default": 1,
                "min": 1,
                "max": 50,
                "note": "begin on this floor instead of the entrance",
            },
            "tourist": {
                "type": "boolean",
                "default": False,
                "note": "the player takes no damage and never starves; for reading levels",
            },
            "dungeon": {
                "width": {"type": "integer", "default": 80, "min": 20, "max": 200},
                "height": {"type": "integer", "default": 43, "min": 15, "max": 120},
                "max_rooms": {"type": "integer", "default": 12, "min": 1, "max": 60},
                "room_min_size": {"type": "integer", "default": 6, "min": 3, "max": 30},
                "room_max_size": {"type": "integer", "default": 14, "min": 3, "max": 40},
            },
        },
        "observation": {
            "frame": "text frame, one character per console cell",
            "frame_colors": "one row per frame row, six hex characters (rrggbb) per cell",
            "camera": "world position of the frame's top-left map cell",
            "player_screen": "player position inside the frame",
            "map_size": "dungeon dimensions in world cells",
        },
        "endpoints": {
            "GET /health": "server and active-session state",
            "GET /scenario-schema": "this document",
            "POST /sessions": "start a scenario and return the first observation",
            "GET /sessions/<id>": "current observation",
            "GET /sessions/<id>/telemetry?limit=50": "per-turn history",
            "POST /sessions/<id>/actions": '{"action": "<legal action>"}',
            "DELETE /sessions/<id>": "close the session and free the game",
        },
    }


class PlaytestRequestHandler(BaseHTTPRequestHandler):
    """JSON routing for the playtest API."""

    server: "PlaytestHTTPServer"
    protocol_version = "HTTP/1.1"

    def _send(self, status: int, payload: Mapping[str, Any]) -> None:
        body = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> Any:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"invalid JSON body: {exc}") from exc

    def _route(self) -> list[str]:
        path = self.path.split("?", 1)[0].strip("/")
        return path.split("/") if path else []

    def _query(self, name: str, default: int) -> int:
        if "?" not in self.path:
            return default
        from urllib.parse import parse_qs

        values = parse_qs(self.path.split("?", 1)[1]).get(name)
        if not values:
            return default
        try:
            return int(values[0])
        except ValueError:
            return default

    def _handle(self, method: str) -> None:
        app = self.server.app
        parts = self._route()
        try:
            if method == "GET" and parts == ["health"]:
                session = app.session
                self._send(200, {
                    "status": "ok",
                    "active_session": session.session_id if session else None,
                    "session_status": session.status if session else None,
                    "turns": session.turn if session else 0,
                })
            elif method == "GET" and parts == ["scenario-schema"]:
                self._send(200, scenario_schema())
            elif method == "POST" and parts == ["sessions"]:
                code, payload = app.create(self._read_body())
                self._send(code, payload)
            elif len(parts) == 2 and parts[0] == "sessions" and method == "GET":
                self._send(200, app.observe(parts[1]))
            elif len(parts) == 2 and parts[0] == "sessions" and method == "DELETE":
                self._send(200, app.close(parts[1]))
            elif (
                len(parts) == 3
                and parts[0] == "sessions"
                and parts[2] == "telemetry"
                and method == "GET"
            ):
                self._send(200, app.telemetry(parts[1], self._query("limit", 50)))
            elif (
                len(parts) == 3
                and parts[0] == "sessions"
                and parts[2] == "actions"
                and method == "POST"
            ):
                body = self._read_body()
                action = body if isinstance(body, str) else (body or {}).get("action", "")
                self._send(200, app.act(parts[1], action))
            elif parts == ["sessions"] and method == "GET":
                if app.session is None:
                    raise KeyError("no session")
                self._send(200, app.session.observation())
            else:
                self._send(404, {"error": f"no route for {method} /{'/'.join(parts)}"})
        except ValueError as exc:
            self._send(400, {"error": str(exc)})
        except SessionFinished as exc:
            self._send(409, {"error": str(exc), "status": exc.status})
        except KeyError as exc:
            self._send(404, {"error": str(exc.args[0] if exc.args else exc)})
        except Exception as exc:  # surface failures to the driving model
            self._send(500, {"error": f"{type(exc).__name__}: {exc}"})

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._handle("GET")

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._handle("POST")

    def do_DELETE(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._handle("DELETE")

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write(f"[playtest-api] {fmt % args}\n")


class PlaytestHTTPServer(HTTPServer):
    """Single-threaded HTTP server: game turns must not interleave."""

    allow_reuse_address = True
    app: PlaytestApp


def create_server(host: str = "127.0.0.1", port: int = 8765) -> PlaytestHTTPServer:
    """Bind a playtest API server (``port=0`` picks a free port)."""

    httpd = PlaytestHTTPServer((host, port), PlaytestRequestHandler)
    httpd.app = PlaytestApp()
    return httpd


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Serve DarkDelve as a playtest API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)

    httpd = create_server(args.host, args.port)
    print(
        f"DarkDelve playtest API on http://{args.host}:{httpd.server_address[1]}",
        flush=True,
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("shutting down", file=sys.stderr)
    finally:
        httpd.app.close_current()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
