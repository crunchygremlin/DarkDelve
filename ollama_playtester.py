"""Subprocess playtester that drives DarkDelve with an Ollama player agent."""

from __future__ import annotations

import argparse
import json
import os
import select
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import yaml

from playtest.instruction_bus import DEFAULT_INSTRUCTION_PATH, InstructionBus
from player_agent import PlayerAgent, PlayerDecision, utc_now


PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "playtest" / "playtest_config.yaml"
DEFAULT_TELEMETRY_PATH = PROJECT_ROOT / "playtest" / "playtest_telemetry.json"
FRAME_CLEAR = "\033[H\033[2J"
FRAME_END = "\033[0m"
ANSI_RE = __import__("re").compile(r"\033\[[0-?]*[ -/]*[@-~]")


@dataclass(slots=True)
class PlaytestConfig:
    """Runtime configuration for the Ollama-driven playtester."""

    game_command: List[str] = field(
        default_factory=lambda: [sys.executable, str(PROJECT_ROOT / "darkdelve.py")]
    )
    endpoint: str = "https://openrouter.ai/api/v1"
    model: str = "nvidia/nemotron-3-super-120b-a12b:free"
    persona: str = "Default"
    testing_persona: str = ""
    temperature: float = 0.7
    top_p: float = 0.9
    num_predict: int = 512
    timeout: float = 30.0
    retries: int = 2
    api_key: Optional[str] = None
    api_key_file: Optional[str] = "api_key.txt"
    max_turns: Optional[int] = None
    max_duration_seconds: int = 600  # Maximum session duration (default 10 minutes)
    max_consecutive_failures: int = 10  # Maximum consecutive Ollama failures before shutdown
    telemetry_path: Path = DEFAULT_TELEMETRY_PATH
    instruction_path: Path = DEFAULT_INSTRUCTION_PATH

    @classmethod
    def from_dict(cls, data: Optional[Mapping[str, Any]]) -> "PlaytestConfig":
        """Build configuration from YAML data."""

        if not data:
            return cls()
        game_command = data.get("game_command", data.get("gameCommand"))
        telemetry_path = data.get("telemetry_path", data.get("telemetryPath"))
        instruction_path = data.get("instruction_path", data.get("instructionPath"))
        kwargs: Dict[str, Any] = {}
        if game_command:
            kwargs["game_command"] = [str(part) for part in game_command]
        if telemetry_path:
            kwargs["telemetry_path"] = resolve_path(telemetry_path)
        if instruction_path:
            kwargs["instruction_path"] = resolve_path(instruction_path)
        allowed = {
            "endpoint",
            "model",
            "persona",
            "testing_persona",
            "temperature",
            "top_p",
            "num_predict",
            "timeout",
            "retries",
            "api_key",
            "api_key_file",
            "max_turns",
            "max_duration_seconds",
            "max_consecutive_failures",
        }
        for key, value in data.items():
            if key in allowed and value is not None:
                kwargs[key] = value
        return cls(**kwargs)

    def to_agent_config(self) -> Dict[str, Any]:
        """Return the subset used by :class:`player_agent.OllamaConfig`."""

        config = {
            "endpoint": self.endpoint,
            "model": self.model,
            "temperature": self.temperature,
            "top_p": self.top_p,
            "num_predict": self.num_predict,
            "timeout": self.timeout,
            "retries": self.retries,
        }
        if self.api_key is not None:
            config["api_key"] = self.api_key
        if self.api_key_file:
            path = Path(self.api_key_file)
            if not path.is_absolute():
                path = PROJECT_ROOT / path
            config["api_key_file"] = str(path)
        return config


@dataclass(slots=True)
class ConsoleFrame:
    """One ANSI-cleared console frame scraped from game stdout."""

    frame: str
    rows: Tuple[str, ...]
    stats: Dict[str, Any]


@dataclass(slots=True)
class PlaytestResult:
    """Summary returned after a playtester run."""

    status: str
    returncode: Optional[int]
    turns: int
    telemetry_entries: List[Dict[str, Any]] = field(default_factory=list)
    final_frame: Optional[ConsoleFrame] = None
    stderr_tail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """Serialize the result for CLI output."""

        return {
            "status": self.status,
            "returncode": self.returncode,
            "turns": self.turns,
            "stderr_tail": self.stderr_tail,
            "final_frame": self.final_frame.frame if self.final_frame else None,
            "telemetry_entries": self.telemetry_entries,
        }


class ConsoleFrameParser:
    """Parse DarkDelve console frames and extract visible stats."""

    def parse_frames(self, buffer: str) -> tuple[List[ConsoleFrame], str]:
        """Return complete frames and the remaining partial stdout buffer."""

        if FRAME_CLEAR not in buffer:
            return [], buffer
        parts = buffer.split(FRAME_CLEAR)
        frames: List[ConsoleFrame] = []
        remaining = parts[0]
        for part in parts[1:]:
            if FRAME_END not in part:
                remaining = FRAME_CLEAR + part
                break
            frame_text, after = part.split(FRAME_END, 1)
            frame_text = strip_ansi(frame_text).rstrip("\n")
            rows = tuple(strip_ansi(line).rstrip() for line in frame_text.splitlines())
            frames.append(
                ConsoleFrame(
                    frame="\n".join(rows),
                    rows=rows,
                    stats=extract_stats(frame_text),
                )
            )
            remaining = after.lstrip("\n")
        return frames, remaining

    def parse_latest(self, buffer: str) -> tuple[Optional[ConsoleFrame], str]:
        """Parse all available frames and return only the latest complete frame."""

        frames, remaining = self.parse_frames(buffer)
        return (frames[-1] if frames else None), remaining


class TelemetryStore:
    """Append JSON telemetry entries to ``playtest/playtest_telemetry.json``.

    Uses line-delimited JSON (one JSON object per line) so entries can be
    appended without reading the entire file back into memory.  A rolling
    cap (``max_entries``) keeps the file from growing without bound.
    """

    @staticmethod
    def append(path: Path, entry: Mapping[str, Any], max_entries: int = 500) -> None:
        """Append one entry as a line-delimited JSON line.

        When the file exceeds ``max_entries`` lines the oldest entries are
        trimmed so memory and disk stay bounded.
        """

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        # Append the new entry as a single JSON line
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(entry), sort_keys=True) + "\n")

        # Trim if over the cap: rewrite only when necessary
        if path.exists():
            lines = path.read_text(encoding="utf-8").splitlines()
            if len(lines) > max_entries:
                kept = lines[-max_entries:]
                tmp_path = path.with_name(f".{path.name}.tmp")
                tmp_path.write_text("\n".join(kept) + "\n", encoding="utf-8")
                tmp_path.replace(path)


class OllamaPlaytester:
    """Launch DarkDelve, scrape console frames, and inject Ollama actions."""

    def __init__(
        self,
        config: Optional[PlaytestConfig] = None,
        agent: Optional[PlayerAgent] = None,
        frame_parser: Optional[ConsoleFrameParser] = None,
        telemetry_store: Optional[TelemetryStore] = None,
        instruction_bus: Optional[InstructionBus] = None,
    ) -> None:
        self.config = config or PlaytestConfig()
        self.agent = agent or PlayerAgent(
            config=self.config.to_agent_config(),
            testing_persona=self.config.testing_persona,
            persona_name=self.config.persona,
        )
        self.frame_parser = frame_parser or ConsoleFrameParser()
        self.telemetry_store = telemetry_store or TelemetryStore()
        self.instruction_bus = instruction_bus or InstructionBus(self.config.instruction_path)

    def launch(self) -> subprocess.Popen[str]:
        """Start the game process with piped stdin, stdout, and stderr."""

        command = self.config.game_command or [sys.executable, str(PROJECT_ROOT / "darkdelve.py")]
        return subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            cwd=str(PROJECT_ROOT),
        )

    def run(self) -> PlaytestResult:
        """Run the playtest loop until exit, crash, error, or max turns."""

        process = self.launch()
        stdout_buffer = ""
        stderr_chunks: List[str] = []
        telemetry_entries: List[Dict[str, Any]] = []
        final_frame: Optional[ConsoleFrame] = None
        turn_number = 0
        status = "running"
        error_message = ""
        returncode: Optional[int] = None
        start_time = time.time()
        consecutive_failures = 0
        _max_in_memory = 200  # cap in-memory telemetry list

        try:
            last_decision: Optional[PlayerDecision] = None
            next_report_turn = 40
            while True:
                # Check session duration limit
                elapsed = time.time() - start_time
                if elapsed > self.config.max_duration_seconds:
                    status = "timeout"
                    error_message = f"Session exceeded {self.config.max_duration_seconds}s limit"
                    break
                    
                if self.config.max_turns is not None and turn_number >= self.config.max_turns:
                    status = "max_turns"
                    break
                if process.poll() is not None:
                    returncode = process.returncode
                    status = "exit" if returncode == 0 else "crash"
                    break

                chunk = process.stdout.read(1)
                if chunk:
                    stdout_buffer += chunk
                    frames, stdout_buffer = self.frame_parser.parse_frames(stdout_buffer)
                    if frames:
                        final_frame = frames[-1]
                        active_instructions = self.instruction_bus.get_prompt_text("player")
                        try:
                            decision = self.agent.decide(
                                final_frame.frame,
                                final_frame.stats,
                                history=self.agent.history,
                                instruction_text=active_instructions,
                            )
                            consecutive_failures = 0  # Reset on successful decision
                        except RuntimeError as e:
                            consecutive_failures += 1
                            if consecutive_failures >= self.config.max_consecutive_failures:
                                status = "error"
                                error_message = f"Exceeded {self.config.max_consecutive_failures} consecutive failures"
                                break
                            # Use fallback action
                            from player_agent import SAFE_FALLBACK_ACTION
                            decision = PlayerDecision(
                                macro_goal="Recovery",
                                reasoning=f"Ollama failure: {e}; using fallback",
                                action=SAFE_FALLBACK_ACTION,
                                telemetry_notes=str(e),
                            )
                        
                        self._write_action(process, decision.action)
                        turn_number += 1
                        last_decision = decision
                        entry = self._turn_entry(
                            turn_number,
                            final_frame,
                            decision,
                            self._tail_text(stderr_chunks),
                            active_instructions,
                        )
                        self.telemetry_store.append(self.config.telemetry_path, entry)
                        telemetry_entries.append(entry)
                        if turn_number >= next_report_turn:
                            report = self._status_report(turn_number, final_frame, last_decision)
                            telemetry_entries.append(report)
                            self.telemetry_store.append(self.config.telemetry_path, report)
                            next_report_turn += 40
                    continue

                if process.poll() is not None:
                    returncode = process.returncode
                    status = "exit" if returncode == 0 else "crash"
                    break
                stderr_chunk = self._read_available(process.stderr)
                if stderr_chunk:
                    stderr_chunks.append(stderr_chunk)
                time.sleep(0.01)
        except Exception as exc:  # pragma: no cover - defensive path for real runs
            status = "error"
            error_message = str(exc)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:  # pragma: no cover - rare cleanup
                    process.kill()
                    process.wait()

            remaining_stdout = self._drain_available(process.stdout)
            if remaining_stdout:
                stdout_buffer += remaining_stdout
                frames, stdout_buffer = self.frame_parser.parse_frames(stdout_buffer)
                if frames:
                    final_frame = frames[-1]
            remaining_stderr = self._drain_available(process.stderr)
            if remaining_stderr:
                stderr_chunks.append(remaining_stderr)
            stderr_tail = self._tail_text(stderr_chunks)

            if status in {"crash", "error"}:
                crash_entry = self._event_entry(
                    "crash",
                    status,
                    process.returncode if process.poll() is not None else None,
                    final_frame,
                    stderr_tail,
                    error_message,
                )
                self.telemetry_store.append(self.config.telemetry_path, crash_entry)
                telemetry_entries.append(crash_entry)

        # Final status report for the operator.
        report = self._status_report(turn_number, final_frame, last_decision)
        telemetry_entries.append(report)
        self.telemetry_store.append(self.config.telemetry_path, report)
        return PlaytestResult(
            status=status,
            returncode=returncode if returncode is not None else process.returncode,
            turns=turn_number,
            telemetry_entries=telemetry_entries,
            final_frame=final_frame,
            stderr_tail=stderr_tail if "stderr_tail" in locals() else self._tail_text(stderr_chunks),
        )

    def _write_action(self, process: subprocess.Popen[str], action: str) -> None:
        if process.stdin is None:
            raise RuntimeError("Game stdin is not available")
        process.stdin.write(action + "\n")
        process.stdin.flush()

    @staticmethod
    def _summarise_frame(frame: ConsoleFrame, max_rows: int = 10) -> str:
        """Return a compact summary of the frame for telemetry.

        Keeps map rows (rows that contain wall/floor/entity glyphs) plus the
        last few HUD lines, so the player symbol and stairs are visible in
        the log even when the map is at the top of the screen.
        """
        rows = [r for r in frame.rows if r.strip()]
        map_rows = [r for r in rows if any(c in r for c in "#.@><gsx") or "MAPINFO" in r]
        hud_rows = [r for r in rows if r.startswith("HP ") or r.startswith("WASD=") or r.startswith("[")]
        # Keep up to max_rows: prefer map rows, then append HUD
        selected = map_rows[:max_rows]
        if len(selected) < max_rows:
            selected = selected + hud_rows[: (max_rows - len(selected))]
        return "\n".join(selected)

    def _status_report(self, turn_number: int, frame: Optional[ConsoleFrame], last_decision: Optional[PlayerDecision]) -> Dict[str, Any]:
        """Build a periodic status report (every N moves)."""
        mapinfo = ""
        player = stairs = dist = None
        if frame:
            for line in frame.rows:
                if "MAPINFO" in line:
                    mapinfo = line.strip()
                    m = re_search(r"player=\((\d+),(\d+)\)\s+stairs_down=\((\d+),(\d+)\)", line)
                    if m:
                        px, py, sx, sy = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
                        player, stairs = (px, py), (sx, sy)
                        dist = abs(px - sx) + abs(py - sy)
                    break
        goal = (
            "Go down as many dungeon levels as possible. Get stronger by killing monsters "
            "and taking loot. Deeper levels are harder."
        )
        report = {
            "event_type": "status_report",
            "timestamp": utc_now(),
            "turn_number": turn_number,
            "goal": goal,
            "current_goal": (last_decision.macro_goal if last_decision else ""),
            "trying_to_do": (last_decision.reasoning if last_decision else ""),
            "player_position": player,
            "stairs_down": stairs,
            "distance_to_stairs_down": dist,
            "depth": (frame.stats.get("depth") if frame and frame.stats else None),
            "hp": (frame.stats.get("hp") if frame and frame.stats else None),
            "max_hp": (frame.stats.get("max_hp") if frame and frame.stats else None),
            "last_action": (last_decision.action if last_decision else ""),
            "mapinfo": mapinfo,
        }
        # Print to stderr so the operator can see it live.
        msg = (
            f"[STATUS turn={turn_number}] goal={goal} | current={report['current_goal']} | "
            f"trying={report['trying_to_do']} | pos={player} stairs_down={stairs} dist={dist} "
            f"depth={report['depth']} hp={report['hp']}/{report['max_hp']} last={report['last_action']}"
        )
        print(msg, file=sys.stderr, flush=True)
        return report

    def _turn_entry(
        self,
        turn_number: int,
        frame: ConsoleFrame,
        decision: PlayerDecision,
        stderr_tail: str,
        active_instructions: str,
    ) -> Dict[str, Any]:
        return {
            "event_type": "turn",
            "timestamp": utc_now(),
            "turn_number": turn_number,
            "stats": frame.stats,
            "action": decision.action,
            "macro_goal": decision.macro_goal,
            "reasoning": decision.reasoning,
            "telemetry_notes": decision.telemetry_notes,
            "issues": decision.issues,
            "fallback_used": decision.fallback_used,
            "history": list(self.agent.history[-3:]),
            "frame": self._summarise_frame(frame),
            "stderr_tail": stderr_tail,
            "active_instructions": active_instructions,
        }

    def _event_entry(
        self,
        event_type: str,
        status: str,
        returncode: Optional[int],
        frame: Optional[ConsoleFrame],
        stderr_tail: str,
        error_message: str = "",
    ) -> Dict[str, Any]:
        return {
            "event_type": event_type,
            "timestamp": utc_now(),
            "status": status,
            "returncode": returncode,
            "final_map": frame.frame if frame else "",
            "stderr_tail": stderr_tail,
            "error_message": error_message,
        }

    @staticmethod
    def _read_available(stream: Any) -> str:
        if stream is None or stream.closed:
            return ""
        ready, _, _ = select.select([stream], [], [], 0)
        if not ready:
            return ""
        return stream.read() or ""

    @staticmethod
    def _drain_available(stream: Any) -> str:
        chunks: List[str] = []
        while True:
            chunk = OllamaPlaytester._read_available(stream)
            if not chunk:
                break
            chunks.append(chunk)
        return "".join(chunks)

    @staticmethod
    def _tail_text(chunks: Sequence[str], max_chars: int = 4000) -> str:
        return "".join(chunks)[-max_chars:]


def strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences from console text."""

    return ANSI_RE.sub("", text)


def extract_stats(frame_text: str) -> Dict[str, Any]:
    """Extract DarkDelve status values from a console frame."""

    text = strip_ansi(frame_text)
    stats: Dict[str, Any] = {
        "hp": None,
        "max_hp": None,
        "ac": None,
        "level": None,
        "depth": None,
        "turn": None,
        "gold": None,
        "nutrition": None,
        "max_nutrition": None,
        "raw_status": "",
    }
    status_line = ""
    for line in text.splitlines():
        if " HP " in f" {line} " or line.startswith("HP "):
            status_line = line
            break
    if not status_line:
        return stats

    patterns = {
        "hp": r"HP\s*(\d+|\?)/(\d+|\?)",
        "ac": r"AC\s*(\d+|\?)",
        "level": r"Level\s*(\d+|\?)",
        "depth": r"Depth\s*(\d+|\?)",
        "turn": r"Turn\s*(\d+|\?)",
        "gold": r"Gold\s*(\d+|\?)",
        "nutrition": r"Nutrition\s*(\d+|\?)/(\d+|\?)",
    }
    for key, pattern in patterns.items():
        match = re_search(pattern, status_line)
        if match:
            if key in {"hp", "nutrition"}:
                stats[key] = to_optional_int(match.group(1))
                stats[f"max_{key}"] = to_optional_int(match.group(2))
            else:
                stats[key] = to_optional_int(match.group(1))
    stats["raw_status"] = status_line.strip()
    return stats


def re_search(pattern: str, text: str):
    """Small wrapper so tests can import the module without name conflicts."""

    return __import__("re").search(pattern, text)


def to_optional_int(value: str) -> Optional[int]:
    """Convert ``?`` or invalid text to ``None``."""

    if value in {"", "?", None}:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def resolve_path(value: str | os.PathLike[str]) -> Path:
    """Resolve relative playtest paths against the project root."""

    path = Path(value)
    if path.is_absolute():
        return path
    return PROJECT_ROOT / path


def load_config(path: str | os.PathLike[str] = DEFAULT_CONFIG_PATH) -> PlaytestConfig:
    """Load playtester configuration from YAML."""

    config_path = resolve_path(path) if not Path(path).is_absolute() else Path(path)
    if not config_path.exists():
        return PlaytestConfig()
    with config_path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    return PlaytestConfig.from_dict(data)


def apply_cli_overrides(config: PlaytestConfig, args: argparse.Namespace) -> PlaytestConfig:
    """Apply command-line overrides to a loaded config."""

    if args.endpoint:
        config.endpoint = args.endpoint
    if args.model:
        config.model = args.model
    if args.persona:
        config.persona = args.persona
    if args.testing_persona:
        config.testing_persona = args.testing_persona
    if args.max_turns is not None:
        config.max_turns = args.max_turns
    if args.telemetry:
        config.telemetry_path = resolve_path(args.telemetry)
    if args.instructions:
        config.instruction_path = resolve_path(args.instructions)
    if args.game_command:
        config.game_command = args.game_command
    return config


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    """Parse command-line arguments."""

    parser = argparse.ArgumentParser(description="Drive DarkDelve with an Ollama player AI.")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="YAML config path")
    parser.add_argument("--endpoint", help="Ollama base endpoint")
    parser.add_argument("--model", help="Ollama model name")
    parser.add_argument("--persona", choices=sorted(PlayerAgent.personas), help="Built-in persona")
    parser.add_argument("--testing-persona", help="Additional persona modifier string")
    parser.add_argument("--max-turns", type=int, help="Stop after this many player turns")
    parser.add_argument("--telemetry", help="Telemetry JSON path")
    parser.add_argument("--instructions", help="Instruction bus JSON path")
    parser.add_argument(
        "--game-command",
        nargs="+",
        help="Game command, e.g. python darkdelve.py",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point."""

    args = parse_args(argv)
    config = apply_cli_overrides(load_config(args.config), args)
    playtester = OllamaPlaytester(config)
    result = playtester.run()
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status in {"exit", "max_turns"} else 1


if __name__ == "__main__":
    raise SystemExit(main())


# MCP Playtester - in-process driver
class MCPPlaytester:
    """In-process playtester driving Game via MCPToolkit + Game.process_action (no Ollama)."""

    def __init__(
        self,
        game,
        toolkit=None,
        agent=None,
        telemetry_store=None,
        instruction_bus=None,
        max_turns=200,
    ):
        """Initialize MCP playtester.
        
        Args:
            game: Game instance to drive
            toolkit: MCPToolkit instance (created if None)
            agent: MCPPlayerAgent instance (created if None)
            telemetry_store: TelemetryStore instance
            instruction_bus: InstructionBus instance
            max_turns: Maximum turns to run
        """
        self.game = game
        self.toolkit = toolkit
        self.agent = agent
        self.telemetry_store = telemetry_store or TelemetryStore()
        self.instruction_bus = instruction_bus
        self.max_turns = max_turns
        self.config_telemetry_path = "playtest/telemetry/playtest_telemetry.json"

    def run(self) -> PlaytestResult:
        """Run the playtest loop.
        
        Returns:
            PlaytestResult with outcome
        """
        turns = 0
        while turns < self.max_turns and not self.game.state.game_over:
            frame_text = self._render_frame()
            decision = self.agent.decide(frame_text, self._stats())
            self.game.process_action(decision.action)
            entry = self._turn_entry(turns, frame_text, decision)
            self.telemetry_store.append(self.config_telemetry_path, entry)
            turns += 1
        return PlaytestResult(
            status="done",
            returncode=0,
            turns=turns,
        )

    def _render_frame(self) -> str:
        """Render current game frame."""
        return self.game.render_frame_text()

    def _stats(self) -> Dict[str, Any]:
        """Get current stats."""
        return {
            "health": getattr(self.game.player, 'hp', 0),
            "turn": self.game.turn,
        }

    def _turn_entry(
        self,
        turn: int,
        frame_text: str,
        decision: PlayerDecision,
    ) -> Dict[str, Any]:
        """Create a turn telemetry entry."""
        return {
            "turn": turn,
            "frame": frame_text[:500] if frame_text else "",
            "action": decision.action,
            "reasoning": decision.reasoning,
            "timestamp": time.time(),
        }
