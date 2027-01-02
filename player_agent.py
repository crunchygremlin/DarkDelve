"""Local Ollama player agent for DarkDelve playtesting.

The module owns the prompt contract between the console playtester and Ollama.
Every request to ``/api/generate`` includes ``format: "json"`` and the response is
validated against the playtester action schema before anything is injected into
the game process.
"""

from __future__ import annotations

import ast
import json
import re
import sys
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence

import requests


VALID_ACTIONS = ("w", "a", "s", "d", "e", "i", "m", "up", "down", "enter", "escape", ">", "<", ",")
RESPONSE_FIELDS = ("macro_goal", "reasoning", "action", "telemetry_notes")
DEFAULT_ENDPOINT = "http://localhost:11434"
DEFAULT_MODEL = "qwen2.5:7b-instruct"
SAFE_FALLBACK_ACTION = "e"


def utc_now() -> str:
    """Return an ISO-8601 UTC timestamp for telemetry records."""

    return datetime.now(timezone.utc).isoformat()


SURVIVE_EXPLORE_BASELINE = """
DarkDelve Ollama Player AI: Survive & Explore.

You are controlling a traditional roguelike character through the console.

Your main goal is to go down as many dungeon levels as possible.
Deeper levels are harder. You can become stronger by killing monsters and by taking their loot.
Use this goal in every persona. Your persona decides how you try to reach this goal.

How to play:
- Move into unexplored spaces. Prefer floor tiles (.) you have not stepped on before.
- If you see '>' (stairs down), move toward it and press '>' when you stand on it.
- If you see a monster and you can fight, move into it to attack (or move away if weak).
- If you see loot (letters/items), move to it and press ',' to pick it up.
- Do NOT wait ('e') unless there is no safe move or you must wait for an enemy.
- Pick one move direction (w/a/s/d) that goes to a floor tile or toward '>'.

Allowed actions:
- w = move up or attack upward
- a = move left or attack left
- s = move down or attack down
- d = move right or attack right
- e = wait one turn (use only when no good move)
- i = open or close inventory
- m = open the menu (pause)
- , = pick up item/loot on the ground
- up = move menu selection up
- down = move menu selection down
- enter = confirm menu selection
- escape = close menu / cancel
- > = go down the stairs (stand on > first)
- < = go up the stairs (stand on < first)

Map symbols:
- @ = you
- > = stairs down to the next level (stand on it, then press >)
- < = stairs up
- g, s, x and other letters = monsters or NPCs
- . = floor (safe to walk)
- # = wall (blocked)
- % = unknown or feature

Entities you can see right now are shown in the frame. Look for > to go deeper.

Never output multiple actions. Never output control characters. Do not ask for
clarification; choose the safest useful action from the current frame.
""".strip()


RESPONSE_SCHEMA_INSTRUCTIONS = """
Return one JSON object and nothing else. The object must match this schema:

{
  "macro_goal": "string",
  "reasoning": "string",
  "action": "w|a|s|d|e|i|m|up|down|enter|escape|>|<|,",
  "telemetry_notes": "string"
}

If you are unsure, set ``action`` to ``e`` for a safe wait action and explain the
uncertainty in ``telemetry_notes``.
""".strip()


@dataclass(slots=True)
class OllamaConfig:
    """Configuration for Ollama ``/api/generate`` calls."""

    endpoint: str = DEFAULT_ENDPOINT
    model: str = DEFAULT_MODEL
    temperature: float = 0.7
    top_p: float = 0.9
    num_ctx: int = 4096
    num_predict: int = 512
    timeout: float = 30.0
    retries: int = 2
    safe_action: str = SAFE_FALLBACK_ACTION
    api_key: Optional[str] = None
    api_key_file: Optional[str] = None

    def __post_init__(self) -> None:
        self.endpoint = self.endpoint.rstrip("/")
        if self.api_key is None and self.api_key_file:
            try:
                with open(self.api_key_file, "r", encoding="utf-8") as handle:
                    for line in handle:
                        line = line.strip()
                        if line and not line.startswith("#"):
                            self.api_key = line
                            break
            except OSError:
                self.api_key = None
        if self.api_key is not None:
            self.api_key = self.api_key.strip() or None
        self.temperature = float(self.temperature)
        self.top_p = float(self.top_p)
        self.num_predict = int(self.num_predict)
        self.num_ctx = int(self.num_ctx)
        self.timeout = float(self.timeout)
        self.retries = int(self.retries)
        if self.safe_action not in VALID_ACTIONS:
            self.safe_action = SAFE_FALLBACK_ACTION

    @classmethod
    def from_dict(cls, data: Optional[Mapping[str, Any]]) -> "OllamaConfig":
        """Build config from a mapping, ignoring unrelated keys."""

        if not data:
            return cls()
        allowed = {
            "endpoint",
            "model",
            "temperature",
            "top_p",
            "num_ctx",
            "num_predict",
            "timeout",
            "retries",
            "safe_action",
            "api_key",
            "api_key_file",
        }
        return cls(**{key: value for key, value in data.items() if key in allowed})

    def generate_url(self) -> str:
        """Return the Ollama generate endpoint."""

        if self.endpoint.endswith("/api/generate"):
            return self.endpoint
        # For OpenRouter API, the endpoint is already the full API URL
        # OpenRouter uses /api/v1/chat/completions for chat completions
        # Don't append /api/generate as OpenRouter uses a different format
        if "openrouter.ai" in self.endpoint:
            # OpenRouter uses chat completions endpoint
            return self.endpoint.rstrip("/") + "/chat/completions"
        # For standard Ollama, append /api/generate
        return self.endpoint.rstrip("/") + "/api/generate"

    @property
    def is_openrouter(self) -> bool:
        """Check if the endpoint is OpenRouter."""

        return "openrouter.ai" in self.endpoint


@dataclass(slots=True)
class PlayerDecision:
    """Validated decision returned by the player agent."""

    macro_goal: str
    reasoning: str
    action: str
    telemetry_notes: str
    raw_response: str = ""
    issues: List[str] = field(default_factory=list)
    fallback_used: bool = False
    timestamp: str = field(default_factory=utc_now)

    def to_history_entry(self) -> Dict[str, Any]:
        """Convert the decision to a compact five-turn history entry."""

        return {
            "timestamp": self.timestamp,
            "macro_goal": self.macro_goal,
            "action": self.action,
            "telemetry_notes": self.telemetry_notes,
            "fallback_used": self.fallback_used,
        }


class PlayerAgent:
    """Build prompts, call Ollama, and validate player decisions."""

    personas: Dict[str, str] = {
        "Default": (
            "You are a cautious survival-focused playtester. Prioritize staying "
            "alive, learning the map, and avoiding unnecessary risk."
        ),
        "Aggressive Stress-Tester": (
            "You are an aggressive stress-tester. Seek combat, risky exploration, "
            "and edge cases that may expose balance or crash bugs. Still avoid "
            "obviously suicidal actions when the frame gives no useful target."
        ),
        "Boundary Pushing Explorer": (
            "You are a boundary pushing explorer. Probe map edges, unusual item "
            "placements, stairs, inventory interactions, and repeated action "
            "patterns that could reveal boundary or state bugs."
        ),
    }

    def __init__(
        self,
        config: Optional[OllamaConfig | Mapping[str, Any]] = None,
        testing_persona: Optional[str] = None,
        persona_name: str = "Default",
    ) -> None:
        if isinstance(config, Mapping):
            config = OllamaConfig.from_dict(config)
        self.config = config or OllamaConfig()
        self.testing_persona = testing_persona or ""
        self.persona_name = persona_name or "Default"
        self.history: List[Dict[str, Any]] = []
        self.last_at_pos: Optional[tuple[int, int]] = None
        self.last_action: Optional[str] = None
        self.last_entity_positions: Dict[str, List[tuple[int, int]]] = {}

    def build_system_prompt(self) -> str:
        """Construct the system prompt with baseline, persona, and schema rules."""

        persona = self.personas.get(self.persona_name, self.persona_name)
        sections = [
            SURVIVE_EXPLORE_BASELINE,
            "Testing persona:",
            f"{self.persona_name}: {persona}",
        ]
        if self.testing_persona and self.testing_persona not in persona:
            sections.extend(
                [
                    "Additional testing persona modifier:",
                    self.testing_persona,
                ]
            )
        sections.append(RESPONSE_SCHEMA_INSTRUCTIONS)
        return "\n\n".join(section.strip() for section in sections if section.strip())

    def build_user_prompt(
        self,
        map_text: str,
        stats: Optional[Mapping[str, Any]] = None,
        history: Optional[Sequence[Mapping[str, Any]]] = None,
        instruction_text: Optional[str] = None,
    ) -> str:
        """Construct the per-turn user prompt from the current frame."""

        stats = stats or {}
        history = list(history or self.history)[-5:]
        # Strip HUD/status lines so the model only sees the map area.
        # HUD lines contain '>' in '>=Down' which confuses the model.
        stripped_map = strip_hud_lines(map_text or "")
        info_player, _info_stairs, _ = parse_mapinfo(map_text or "")
        current_pos = info_player if info_player is not None else find_player_pos(stripped_map or map_text or "")
        prev_pos = self.last_at_pos
        movement_note = ""
        if current_pos is not None and prev_pos is not None:
            if current_pos == prev_pos:
                movement_note = f"You did NOT move last turn (still at {current_pos}). Pick a different direction."
            else:
                movement_note = f"You moved from {prev_pos} to {current_pos} last turn."
        if current_pos is not None:
            self.last_at_pos = current_pos
        nav = navigation_hint(stripped_map or map_text or "", prev_pos)
        # Track entity (monster/item) positions between frames
        current_entities = find_entity_positions(stripped_map or map_text or "")
        entity_move_note = entity_movement_summary(current_entities, self.last_entity_positions, current_pos, prev_pos)
        self.last_entity_positions = current_entities
        sections = [
            "Current DarkDelve console frame (map only, HUD removed):",
            stripped_map or map_text or "<empty frame>",
            "Visible entities/symbols in this frame:",
            summarize_visible_entities(stripped_map or map_text or ""),
            "Navigation hint (computed from frame):",
            nav,
            "Position tracking:",
            (f"Current @ position: {current_pos}. " + movement_note) if current_pos else "@ not found in frame.",
            "Entity movement (monsters/items):\n" + entity_move_note,
            "Current stats:",
            self._format_stats(stats),
            "Recent 5-turn history:",
            self._format_history(history),
            "Goal reminder: move into unexplored floor tiles. Find '>' (stairs down), stand on it, then press '>' to go to the next deeper level. Kill monsters and take loot to get stronger. Do NOT wait unless blocked.",
            "Choose exactly one action from w, a, s, d, e, i, m, up, down, enter, escape, >, <, or ,.",
        ]
        if instruction_text:
            sections.insert(1, "Active playtest instructions:\n" + instruction_text)
        return "\n\n".join(section for section in sections if section)

    def build_payload(self, system_prompt: str, user_prompt: str) -> Dict[str, Any]:
        """Build the exact Ollama ``/api/generate`` payload."""

        return {
            "model": self.config.model,
            "prompt": user_prompt,
            "system": system_prompt,
            "stream": False,
            "format": "json",
            "temperature": self.config.temperature,
            "top_p": self.config.top_p,
            "num_ctx": self.config.num_ctx,
            "num_predict": self.config.num_predict,
        }

    def build_openrouter_payload(self, system_prompt: str, user_prompt: str) -> Dict[str, Any]:
        """Build the OpenRouter ``/chat/completions`` payload.

        OpenRouter uses the OpenAI-compatible chat completions format with a
        ``messages`` array instead of Ollama's ``prompt``/``system`` fields.
        """

        return {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "temperature": self.config.temperature,
            "top_p": self.config.top_p,
            "max_tokens": self.config.num_predict,
        }

    def request_ollama(self, system_prompt: str, user_prompt: str) -> str:
        """Call the LLM API and return the raw model response text.

        Supports both Ollama ``/api/generate`` and OpenRouter
        ``/chat/completions`` endpoints.  The correct payload format and
        response extraction path are chosen automatically based on the
        configured endpoint.

        Implements robust error handling with:
        - Retry logic with exponential backoff
        - JSON parsing error recovery
        - Fallback to safe action on persistent failures
        """

        use_openrouter = self.config.is_openrouter
        payload = (
            self.build_openrouter_payload(system_prompt, user_prompt)
            if use_openrouter
            else self.build_payload(system_prompt, user_prompt)
        )
        last_error: Optional[Exception] = None
        attempts = max(1, self.config.retries + 1)

        for attempt in range(attempts):
            try:
                headers = {}
                if self.config.api_key:
                    headers["Authorization"] = f"Bearer {self.config.api_key}"
                response = requests.post(
                    self.config.generate_url(),
                    json=payload,
                    timeout=self.config.timeout,
                    headers=headers or None,
                )
                response.raise_for_status()
                json_data = response.json()

                if use_openrouter:
                    # OpenRouter returns OpenAI-compatible chat completions:
                    # {"choices": [{"message": {"content": "..."}}]}
                    choices = json_data.get("choices", [])
                    if not choices:
                        raise RuntimeError("OpenRouter response has no choices")
                    message = choices[0].get("message", {})
                    # Reasoning models may put the answer in 'content' or 'reasoning'.
                    # Prefer content when it looks like JSON; else try reasoning.
                    content = message.get("content") or ""
                    reasoning = message.get("reasoning") or ""
                    content_s = str(content).strip()
                    reasoning_s = str(reasoning).strip()
                    if content_s.startswith("{") or content_s.startswith("```"):
                        raw_response = content_s
                    elif reasoning_s.startswith("{") or "{" in reasoning_s:
                        raw_response = reasoning_s
                    else:
                        raw_response = content_s or reasoning_s

                else:
                    # Ollama /api/generate returns {"response": "..."}
                    raw_response = str(json_data.get("response", "")).strip()

                if not raw_response:
                    raise RuntimeError(
                        "Empty response from OpenRouter API"
                        if use_openrouter
                        else "Empty response from Ollama API"
                    )

                return raw_response

            except json.JSONDecodeError as exc:
                last_error = exc
                try:
                    raw_text = response.text.strip()
                    if raw_text:
                        return raw_text
                except Exception:
                    pass
                if attempt >= attempts - 1:
                    break
                time.sleep(min(2.0, 0.5 * (attempt + 1)))

            except requests.exceptions.HTTPError as exc:
                last_error = exc
                status_code = (
                    getattr(exc.response, "status_code", None)
                    if hasattr(exc, "response")
                    else None
                )
                if status_code == 404:
                    raise RuntimeError(
                        f"API endpoint not found (404). "
                        f"Check endpoint URL: {self.config.generate_url()}. "
                        f"Original error: {last_error}"
                    )
                if attempt >= attempts - 1:
                    break
                time.sleep(min(2.0, 0.5 * (attempt + 1)))

            except requests.exceptions.Timeout:
                last_error = RuntimeError(
                    f"Request timed out after {self.config.timeout}s"
                )
                if attempt >= attempts - 1:
                    break
                time.sleep(min(2.0, 0.5 * (attempt + 1)))

            except requests.exceptions.RequestException as exc:
                last_error = exc
                if attempt >= attempts - 1:
                    break
                time.sleep(min(2.0, 0.5 * (attempt + 1)))

            except Exception as exc:  # pragma: no cover - defensive catch-all
                last_error = exc
                if attempt >= attempts - 1:
                    break
                time.sleep(min(2.0, 0.5 * (attempt + 1)))

        # Include full traceback with line numbers for debugging
        error_msg = f"LLM generate request failed after {attempts} attempts: {last_error}\n\nTraceback:\n{traceback.format_exc()}"
        print(error_msg, file=sys.stderr)
        raise RuntimeError(error_msg)

    def decide(
        self,
        map_text: str,
        stats: Optional[Mapping[str, Any]] = None,
        history: Optional[Sequence[Mapping[str, Any]]] = None,
        instruction_text: Optional[str] = None,
    ) -> PlayerDecision:
        """Request, parse, validate, and record one player decision."""
        try:
            active_history = list(history if history is not None else self.history)[-5:]
            system_prompt = self.build_system_prompt()
            user_prompt = self.build_user_prompt(
                map_text,
                stats,
                active_history,
                instruction_text=instruction_text,
            )
            prev_pos_before = self.last_at_pos
            raw_response = self.request_ollama(system_prompt, user_prompt)
            decision = self.parse_response(raw_response, active_history)
            # Auto-correct: if the model repeats a move that did not change position,
            # override to a different walkable direction so it keeps exploring.
            stripped = strip_hud_lines(map_text or "")
            info_player, info_stairs, _ = parse_mapinfo(map_text or "")
            current_pos = info_player if info_player is not None else find_player_pos(stripped or map_text or "")
            action = decision.action
            depth = None
            try:
                depth = int((stats or {}).get("depth")) if stats else None
            except (TypeError, ValueError):
                depth = None
            # Auto-guide: when stairs are known and far away, prefer the move that
            # reduces distance to stairs_down (helps small models stay on course).
            if (
                current_pos is not None
                and info_stairs is not None
                and current_pos != info_stairs
                and action in ("w", "a", "s", "d")
            ):
                dx = info_stairs[0] - current_pos[0]
                dy = info_stairs[1] - current_pos[1]
                dist = abs(dx) + abs(dy)
                if dist > 4:
                    if abs(dy) >= abs(dx):
                        guide = "s" if dy > 0 else "w"
                    else:
                        guide = "d" if dx > 0 else "a"
                    if guide != action:
                        # only override if the chosen move increases distance
                        nx, ny = current_pos
                        move_map = {"w": (0, -1), "s": (0, 1), "a": (-1, 0), "d": (1, 0)}
                        mx, my = move_map[action]
                        new_dist = abs((current_pos[0] + mx) - info_stairs[0]) + abs((current_pos[1] + my) - info_stairs[1])
                        if new_dist > dist:
                            decision.action = guide
                            decision.telemetry_notes = append_note(
                                decision.telemetry_notes,
                                f"auto-guided {action}->{guide} (toward stairs)",
                            )
                            decision.issues = list(decision.issues) + [f"auto-guided {action}->{guide}"]
            # Auto-correct: don't press '>' unless actually standing on stairs_down.
            if action == ">" and current_pos is not None and info_stairs is not None and current_pos != info_stairs:
                dx = info_stairs[0] - current_pos[0]
                dy = info_stairs[1] - current_pos[1]
                if abs(dy) >= abs(dx):
                    alt = "s" if dy > 0 else "w"
                else:
                    alt = "d" if dx > 0 else "a"
                decision.action = alt
                decision.telemetry_notes = append_note(
                    decision.telemetry_notes,
                    f"auto-corrected premature '>'->{alt} (not on stairs)",
                )
                decision.issues = list(decision.issues) + [f"auto-corrected premature '>'->{alt}"]
            # Auto-correct: don't press '<' at depth 1 (would exit the run).
            elif action == "<" and (depth is None or depth <= 1):
                if current_pos is not None and info_stairs is not None:
                    dx = info_stairs[0] - current_pos[0]
                    dy = info_stairs[1] - current_pos[1]
                    if abs(dy) >= abs(dx):
                        alt = "s" if dy > 0 else "w"
                    else:
                        alt = "d" if dx > 0 else "a"
                else:
                    alt = "s"
                decision.action = alt
                decision.telemetry_notes = append_note(
                    decision.telemetry_notes,
                    f"auto-corrected exit '<'->{alt}",
                )
                decision.issues = list(decision.issues) + [f"auto-corrected exit '<'->{alt}"]
            elif (
                action in ("w", "a", "s", "d")
                and prev_pos_before is not None
                and current_pos is not None
                and current_pos == prev_pos_before
                and self.last_action == action
            ):
                alt = _pick_walkable_direction(stripped or map_text or "", current_pos, exclude=action)
                if alt and alt != action:
                    decision.action = alt
                    decision.telemetry_notes = append_note(
                        decision.telemetry_notes,
                        f"auto-corrected stuck move {action}->{alt}",
                    )
                    decision.issues = list(decision.issues) + [f"auto-corrected stuck move {action}->{alt}"]
            self.last_action = decision.action
            self.record_turn(decision)
            return decision
        except Exception as e:
            # Include full traceback with line numbers for debugging
            error_msg = f"Error in PlayerAgent.decide: {str(e)}\n\nTraceback:\n{traceback.format_exc()}"
            print(error_msg, file=sys.stderr)
            raise

    def parse_response(
        self,
        raw_response: str,
        history: Optional[Sequence[Mapping[str, Any]]] = None,
    ) -> PlayerDecision:
        """Sanitize, validate, and normalize a model response."""
        try:
            del history  # Kept for API symmetry with decide().
            data, issues = self.sanitize_json_response(raw_response)
            normalized, validation_issues = self.validate_response(data)
            issues.extend(validation_issues)
            fallback_used = any(
                "fallback" in issue.lower() or "falling back" in issue.lower()
                for issue in issues
            )
            telemetry_notes = normalized["telemetry_notes"]
            if issues:
                telemetry_notes = append_note(telemetry_notes, "; ".join(issues))
            return PlayerDecision(
                macro_goal=normalized["macro_goal"],
                reasoning=normalized["reasoning"],
                action=normalized["action"],
                telemetry_notes=telemetry_notes,
                raw_response=raw_response,
                issues=issues,
                fallback_used=fallback_used,
            )
        except Exception as e:
            # Include full traceback with line numbers for debugging
            error_msg = f"Error in PlayerAgent.parse_response: {str(e)}\n\nTraceback:\n{traceback.format_exc()}"
            print(error_msg, file=sys.stderr)
            raise

    def sanitize_json_response(self, raw_response: str) -> tuple[Dict[str, Any], List[str]]:
        """Extract a JSON object where possible and report sanitization issues."""

        issues: List[str] = []
        text = (raw_response or "").strip()
        if not text:
            return {}, ["empty Ollama response"]

        fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.IGNORECASE | re.DOTALL)
        if fenced:
            text = fenced.group(1).strip()
            issues.append("stripped markdown JSON fence")

        try:
            parsed: Any = json.loads(text)
        except json.JSONDecodeError as exc:
            issues.append(f"json parse failed: {exc.msg}")
            extracted = self._extract_json_object(text)
            parsed = None
            if extracted:
                try:
                    parsed = json.loads(extracted)
                except json.JSONDecodeError:
                    parsed = None
            if parsed is None:
                try:
                    parsed = ast.literal_eval(text)
                except (SyntaxError, ValueError):
                    parsed = None
            if isinstance(parsed, str):
                try:
                    parsed = json.loads(parsed)
                except json.JSONDecodeError:
                    parsed = None

        if not isinstance(parsed, dict):
            issues.append("response was not a JSON object; using empty object")
            return {}, issues
        return parsed, issues

    def validate_response(self, data: Mapping[str, Any]) -> tuple[Dict[str, str], List[str]]:
        """Validate the expected response schema and fallback on invalid actions."""

        issues: List[str] = []
        normalized: Dict[str, str] = {}
        if not isinstance(data, Mapping):
            issues.append("response payload was not an object; using empty object")
            data = {}

        for field_name in RESPONSE_FIELDS:
            value = data.get(field_name)
            if value is None:
                issues.append(f"missing response field: {field_name}")
                value = ""
            if not isinstance(value, str):
                issues.append(
                    f"response field {field_name} was {type(value).__name__}; converted to string"
                )
                value = str(value)
            normalized[field_name] = value.strip()

        action = normalized["action"].lower()
        if action not in VALID_ACTIONS:
            issues.append(
                f"invalid action {normalized['action']!r}; falling back to "
                f"{self.config.safe_action}"
            )
            action = self.config.safe_action
        normalized["action"] = action
        return normalized, issues

    def record_turn(self, decision: PlayerDecision) -> None:
        """Append a decision to the five-turn history buffer."""

        self.history.append(decision.to_history_entry())
        self.history = self.history[-5:]

    def _format_stats(self, stats: Mapping[str, Any]) -> str:
        if not stats:
            return "<no stats extracted>"
        return "\n".join(f"- {key}: {value}" for key, value in sorted(stats.items()))

    def _format_history(self, history: Sequence[Mapping[str, Any]]) -> str:
        if not history:
            return "None"
        lines = []
        for index, entry in enumerate(history[-5:], start=1):
            action = entry.get("action", "?")
            goal = entry.get("macro_goal", "")
            notes = entry.get("telemetry_notes", "")
            fallback = " fallback" if entry.get("fallback_used") else ""
            lines.append(f"{index}. action={action}, macro_goal={goal}, notes={notes}{fallback}")
        return "\n".join(lines)

    def _extract_json_object(self, text: str) -> Optional[str]:
        start = text.find("{")
        if start == -1:
            return None
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return text[start : index + 1]
        return None


def strip_hud_lines(frame_text: str) -> str:
    """Remove HUD/status lines from a console frame, keeping only map rows.

    HUD lines (HP, WASD, [YOU], [ATK], [OBS]) are noise for the LLM and
    contain '>' in '>=Down' which the model confuses with stairs.
    """
    if not frame_text:
        return ""
    kept = []
    for line in frame_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if "STAIRS" in line:
            kept.append(line)
            continue
        if line.startswith("HP ") or line.startswith("WASD=") or line.startswith("["):
            continue
        if all(ch == " " for ch in line):
            continue
        kept.append(line)
    return "\n".join(kept)


def summarize_visible_entities(frame_text: str) -> str:
    """Return a short list of visible map symbols/entities from the frame."""
    if not frame_text:
        return "<no frame>"
    lines = frame_text.splitlines()
    # Collect symbols from map-like lines (skip status/control/log lines)
    symbols = {}
    legend = {
        "@": "you",
        ">": "stairs down (goal: stand on it, then press >)",
        "<": "stairs up",
        ".": "floor",
        "#": "wall",
        "%": "feature/unknown",
    }
    for line in lines:
        if line.startswith("HP ") or line.startswith("WASD=") or line.startswith("["):
            continue
        for ch in line:
            if ch in {" ", "\n", "\r", "\t"}:
                continue
            if ch not in symbols:
                symbols[ch] = 0
            symbols[ch] += 1
    if not symbols:
        return "<no visible entities>"
    parts = []
    # Put important ones first
    order = ["@", ">", "<"] + sorted([c for c in symbols.keys() if c not in {"@", ">", "<", ".", "#"}]) + [".", "#"]
    seen = set()
    for ch in order:
        if ch not in symbols or ch in seen:
            continue
        seen.add(ch)
        name = legend.get(ch, "monster/item/entity")
        parts.append(f"'{ch}' = {name} (count {symbols[ch]})")
    return "\n".join(parts)



def find_entity_positions(frame_text: str) -> Dict[str, List[tuple[int, int]]]:
    """Return visible entity positions from map-like lines.

    Entities are letter glyphs (monsters/NPCs/items) other than '@'.
    Returns dict: glyph -> list of (x, y) positions in map coordinates.
    """
    out: Dict[str, List[tuple[int, int]]] = {}
    if not frame_text:
        return out
    map_lines = []
    for line in frame_text.splitlines():
        if line.startswith("HP ") or line.startswith("WASD=") or line.startswith("[") or line.startswith("DM "):
            continue
        if "STAIRS" in line:
            continue
        if any(c in line for c in "#.@><"):
            map_lines.append(line)
    for y, line in enumerate(map_lines):
        for x, ch in enumerate(line):
            if ch.isalpha() and ch != "@":
                out.setdefault(ch, []).append((x, y))
            elif ch in {"!", "?", ")", "(", "[", "]", "%", "$", "/", "*"}:
                out.setdefault(ch, []).append((x, y))
    return out


def entity_movement_summary(current: Dict[str, List[tuple[int, int]]],
                            previous: Dict[str, List[tuple[int, int]]],
                            player_pos: Optional[tuple[int, int]],
                            prev_player_pos: Optional[tuple[int, int]]) -> str:
    """Summarize entity positions and movement between two frames."""
    if not current and not previous:
        return "No monsters/items visible."
    lines = []
    # Current positions
    for ch in sorted(current.keys()):
        positions = current[ch]
        name = f"'{ch}'"
        for pos in positions:
            if player_pos:
                dx = pos[0] - player_pos[0]
                dy = pos[1] - player_pos[1]
                dist = abs(dx) + abs(dy)
                rel = f"offset dx={dx}, dy={dy}, distance={dist} from you"
            else:
                rel = f"at {pos}"
            # Movement vs previous frame (match by same glyph, nearest position)
            move = ""
            prev_positions = list(previous.get(ch, []))
            if prev_positions:
                # find nearest previous position
                best = min(prev_positions, key=lambda p: abs(p[0]-pos[0]) + abs(p[1]-pos[1]))
                ddx = pos[0] - best[0]
                ddy = pos[1] - best[1]
                if ddx == 0 and ddy == 0:
                    move = "; did not move since last frame"
                else:
                    dirs = []
                    if ddy < 0: dirs.append("up")
                    if ddy > 0: dirs.append("down")
                    if ddx < 0: dirs.append("left")
                    if ddx > 0: dirs.append("right")
                    dir_text = "-".join(dirs) if dirs else "moved"
                    # closer/farther relative to player
                    rel_player = ""
                    if player_pos and prev_player_pos:
                        prev_dist = abs(best[0] - prev_player_pos[0]) + abs(best[1] - prev_player_pos[1])
                        now_dist = abs(pos[0] - player_pos[0]) + abs(pos[1] - player_pos[1])
                        if now_dist < prev_dist:
                            rel_player = ", closer to you"
                        elif now_dist > prev_dist:
                            rel_player = ", farther from you"
                        else:
                            rel_player = ", same distance to you"
                    move = f"; moved {dir_text} (was {best}, now {pos}{rel_player})"
            else:
                # new entity (was not visible before)
                if previous:
                    move = "; newly visible (not seen last frame)"
            lines.append(f"- {name} {rel}{move}")
    # Entities that disappeared
    for ch in sorted(previous.keys()):
        prev_positions = previous.get(ch, [])
        cur_positions = current.get(ch, [])
        disappeared = len(prev_positions) - len(cur_positions)
        if disappeared > 0:
            lines.append(f"- '{ch}' {disappeared} no longer visible (moved out of view or died)")
    if not lines:
        return "No monsters/items visible."
    return "\n".join(lines)

def _pick_walkable_direction(frame_text: str, at: tuple[int, int], exclude: str) -> Optional[str]:
    """Pick a walkable direction from @ that is not `exclude`. Returns w/a/s/d or None."""
    if not frame_text or not at:
        return None
    lines = frame_text.splitlines()
    map_lines = []
    for line in lines:
        if line.startswith("HP ") or line.startswith("WASD=") or line.startswith("[") or line.startswith("DM "):
            continue
        if "STAIRS" in line:
            continue
        if any(c in line for c in "#.>@<"):
            map_lines.append(line)
    x, y = at
    checks = [("w", (0, -1)), ("s", (0, 1)), ("a", (-1, 0)), ("d", (1, 0))]
    options = []
    for name, (dx, dy) in checks:
        if name == exclude:
            continue
        ny, nx = y + dy, x + dx
        if 0 <= ny < len(map_lines) and 0 <= nx < len(map_lines[ny]):
            ch = map_lines[ny][nx]
            if ch in ".>,<,":
                options.append(name)
    if not options:
        return None
    return options[0]


def find_player_pos(frame_text: str) -> Optional[tuple[int, int]]:
    """Return (x, y) of '@' in map-like frame lines, or None."""
    if not frame_text:
        return None
    map_lines = []
    for line in frame_text.splitlines():
        if line.startswith("HP ") or line.startswith("WASD=") or line.startswith("[") or line.startswith("DM "):
            continue
        if "STAIRS" in line:
            continue
        if any(c in line for c in "#.@><"):
            map_lines.append(line)
    for y, line in enumerate(map_lines):
        for x, ch in enumerate(line):
            if ch == "@":
                return (x, y)
    return None


def parse_mapinfo(frame_text: str) -> tuple[Optional[tuple[int, int]], Optional[tuple[int, int]], Optional[tuple[int, int]]]:
    """Parse the MAPINFO line exposing world coordinates (player, stairs down, stairs up)."""
    if not frame_text:
        return None, None, None
    m = re.search(r"MAPINFO\s+player=\((\d+),(\d+)\)(?:.*?stairs_down=\((\d+),(\d+)\))?(?:.*?stairs_up=\((\d+),(\d+)\))?", frame_text)
    if not m:
        return None, None, None
    player = (int(m.group(1)), int(m.group(2))) if m.group(1) is not None else None
    stairs_down = (int(m.group(3)), int(m.group(4))) if m.group(3) is not None else None
    stairs_up = (int(m.group(5)), int(m.group(6))) if m.group(5) is not None else None
    return player, stairs_down, stairs_up


def navigation_hint(frame_text: str, last_at: Optional[tuple[int, int]] = None) -> str:
    """Return a simple movement hint based on visible @, >, and nearby floor tiles."""
    if not frame_text:
        return "No frame."
    lines = frame_text.splitlines()
    info_player, info_stairs_down, info_stairs_up = parse_mapinfo(frame_text)
    # use only map-like lines (contain wall/floor chars)
    map_lines = []
    for line in lines:
        if line.startswith("HP ") or line.startswith("WASD=") or line.startswith("[") or line.startswith("DM "):
            continue
        if any(c in line for c in "#.>@<"):
            map_lines.append(line)
    if not map_lines:
        map_lines = lines
    # find positions
    at = None
    stairs = None
    for y, line in enumerate(map_lines):
        for x, ch in enumerate(line):
            if ch == "@":
                at = (x, y)
            if ch == ">":
                stairs = (x, y)
    world_coords = info_player is not None or info_stairs_down is not None
    # Prefer MAPINFO world coords (consistent space) when available.
    if info_player is not None:
        at = info_player
    if info_stairs_down is not None:
        stairs = info_stairs_down
    hints = []
    # Check if the stair indicator line is present
    if any("STAIRS" in l for l in lines):
        hints.append("STAIR INDICATOR: you are standing on stairs. Press '>' to descend.")
    # Movement tracking
    if last_at is not None and at is not None:
        if at == last_at:
            hints.append(f"You have NOT moved (still at {at}). Try a different direction.")
        else:
            hints.append(f"You moved from {last_at} to {at}.")
    if at and stairs:
        dx = stairs[0] - at[0]
        dy = stairs[1] - at[1]
        if dx == 0 and dy == 0:
            return "You are standing on '>' stairs down. Press '>' to descend."
        dirs = []
        if dy < 0: dirs.append("w (up)")
        if dy > 0: dirs.append("s (down)")
        if dx < 0: dirs.append("a (left)")
        if dx > 0: dirs.append("d (right)")
        hints.append(f"Stairs '>' visible at offset dx={dx}, dy={dy} from you. Move: {', '.join(dirs)}.")
    elif stairs and not at:
        hints.append("Stairs '>' are visible but '@' not found in frame; move toward '>'.")
    elif at and not stairs:
        # suggest exploring: pick a direction with floor space
        if world_coords:
            hints.append(f"No stairs_down coords known. Current position {at}. Explore: try w/a/s/d toward unexplored floor.")
        else:
            x, y = at
            options = []
            checks = [("w",(0,-1)),("s",(0,1)),("a",(-1,0)),("d",(1,0))]
            for name,(dx,dy) in checks:
                ny,nx = y+dy, x+dx
                if 0 <= ny < len(map_lines) and 0 <= nx < len(map_lines[ny]):
                    ch = map_lines[ny][nx]
                    if ch in ".>,<,":  # walkable
                        options.append(f"{name} -> '{ch}'")
            if options:
                if last_at is not None and at == last_at and len(options) > 1:
                    hints.append("Stuck (did not move). Walkable moves: " + ", ".join(options) + ". Try a DIFFERENT direction.")
                else:
                    hints.append("No stairs visible. Walkable moves from @: " + ", ".join(options) + ". Explore unexplored floor.")
            else:
                hints.append("No stairs visible and no obvious walkable move from @.")
    else:
        hints.append("No '@' or '>' visible in frame.")
    return " ".join(hints)


def append_note(base: str, note: str) -> str:
    """Append a telemetry note without duplicating identical text."""

    if not note:
        return base
    if not base:
        return note
    if note in base:
        return base
    return f"{base}; {note}"


# MCP Player Agent - decides via MCPToolkit, no LLM
SAFE_FALLBACK_ACTION = "e"  # Wait action

VALID_ACTIONS = ("w", "a", "s", "d", "e", "i", "m", "up", "down", "enter", "escape", ">", "<", ",")


class MCPPlayerAgent(PlayerAgent):
    """Decides player actions via MCPToolkit state reads (no Ollama/LLM)."""

    def __init__(
        self,
        toolkit=None,
        game=None,
        safe_action: str = "e",
    ):
        """Initialize MCP player agent.
        
        Args:
            toolkit: MCPToolkit instance for game state inspection
            game: Game instance for in-process playtesting
            safe_action: Default safe action to use
        """
        super().__init__()
        self.toolkit = toolkit
        self.game = game
        self.safe_action = safe_action
        self.history = []

    def decide(
        self,
        map_text="",
        stats=None,
        history=None,
        instruction_text=None,
    ) -> PlayerDecision:
        """Decide player action via MCP toolkit.
        
        Args:
            map_text: Current map view (unused)
            stats: Current stats (unused)
            history: Action history (unused)
            instruction_text: Instructions (unused)
            
        Returns:
            PlayerDecision with action
        """
        # Inspect world via MCP toolkit (no LLM)
        if self.toolkit:
            ents = self.toolkit.list_entities()
        else:
            ents = []
        
        # Deterministic safe policy
        action = self._safe_policy(ents)
        
        decision = PlayerDecision(
            macro_goal="MCP auto-play",
            reasoning="MCP toolkit policy",
            action=action,
            telemetry_notes="no-LLM",
        )
        self.record_turn(decision)
        return decision

    def _safe_policy(self, entities) -> str:
        """Simple safe policy - return safe action by default."""
        return self.safe_action
