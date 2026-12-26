"""Engine knobs exposed to the DM LLM as strategy levers.

The model sees each knob's current value and allowed range. Any value it
proposes is clamped by the engine, and unknown names are dropped, so a floor
plan can never push a knob outside its bounds or leak into global config.
(mosan: p_mxwe83yx_d93bf4)

Graph: knob nodes are exported by mcp/export-content.py (mosan: p_my3klxq8_37e158);
knob override clamps are the rule:knob_overrides_clamp node (mosan: p_my3klxpz_55e448).
"""

from dataclasses import dataclass
from typing import Any, Dict, Mapping

__all__ = [
    "KNOBS",
    "KnobSpec",
    "current_knob_values",
    "format_knobs_for_prompt",
    "validate_knob_overrides",
]


@dataclass(frozen=True)
class KnobSpec:
    name: str
    section: str
    key: str
    kind: str  # "int" or "float"
    minimum: float
    maximum: float
    default: Any
    description: str


KNOBS: Dict[str, KnobSpec] = {
    "guarded_resource_room_chance": KnobSpec(
        "guarded_resource_room_chance", "dungeon", "guarded_resource_room_chance",
        "float", 0.0, 1.0, 0.35,
        "Chance per floor of a guarded cache room with provisions and loot.",
    ),
    "guarded_resource_room_guards": KnobSpec(
        "guarded_resource_room_guards", "dungeon", "guarded_resource_room_guards",
        "int", 0, 4, 2,
        "Number of guards in a guarded cache room.",
    ),
    "guarded_resource_room_items": KnobSpec(
        "guarded_resource_room_items", "dungeon", "guarded_resource_room_items",
        "int", 0, 6, 3,
        "Number of loot items in a guarded cache room.",
    ),
    "adventurer_chance": KnobSpec(
        "adventurer_chance", "encounters", "adventurer_chance",
        "float", 0.0, 1.0, 0.25,
        "Chance per floor of a fleeing adventurer chase encounter.",
    ),
    "adventurer_chasers": KnobSpec(
        "adventurer_chasers", "encounters", "adventurer_chasers",
        "int", 0, 4, 2,
        "Number of monsters chasing the fleeing adventurer.",
    ),
    "adventurer_rescue_turns": KnobSpec(
        "adventurer_rescue_turns", "encounters", "adventurer_rescue_turns",
        "int", 5, 40, 15,
        "Turns before an unchased adventurer escapes and offers to trade.",
    ),
    "adventurer_stay_price": KnobSpec(
        "adventurer_stay_price", "encounters", "adventurer_stay_price",
        "int", 0, 200, 50,
        "Gold price for a saved adventurer to stay and fight.",
    ),
    "level_drift_rate": KnobSpec(
        "level_drift_rate", "gameplay", "level_drift_rate",
        "float", 0.0, 0.5, 0.05,
        "New creatures added to a revisited floor per turn spent away.",
    ),
    "level_drift_max_new": KnobSpec(
        "level_drift_max_new", "gameplay", "level_drift_max_new",
        "int", 0, 12, 6,
        "Maximum new creatures added to a revisited floor.",
    ),
    "level_drift_elite_turns": KnobSpec(
        "level_drift_elite_turns", "gameplay", "level_drift_elite_turns",
        "int", 25, 400, 100,
        "Turns away before tougher roster creatures can join a revisited floor.",
    ),
    "early_depth_scatter_scale": KnobSpec(
        "early_depth_scatter_scale", "dungeon", "early_depth_scatter_scale",
        "float", 0.25, 2.0, 0.75,
        "Spawn count multiplier on the first early_depth_max floors.",
    ),
}


def _as_value(spec: KnobSpec, raw: Any) -> Any:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = float(spec.default)
    value = max(float(spec.minimum), min(float(spec.maximum), value))
    if spec.kind == "int":
        return int(round(value))
    return round(value, 3)


def current_knob_values(config: Mapping[str, Any]) -> Dict[str, Any]:
    """Read the current value of every exposed knob from the game config."""
    values: Dict[str, Any] = {}
    for name, spec in KNOBS.items():
        section = (config or {}).get(spec.section, {}) or {}
        values[name] = _as_value(spec, section.get(spec.key, spec.default))
    return values


def format_knobs_for_prompt(config: Mapping[str, Any]) -> str:
    """One prompt line per knob: name, current value, range and meaning."""
    values = current_knob_values(config)
    lines = []
    for name, spec in KNOBS.items():
        lines.append(
            f"- {name} = {values[name]} "
            f"(range {spec.minimum:g}..{spec.maximum:g}): {spec.description}"
        )
    return "\n".join(lines)


def validate_knob_overrides(raw: Any) -> Dict[str, Any]:
    """Whitelist and clamp a model's proposed knob changes."""
    if not isinstance(raw, Mapping):
        return {}
    out: Dict[str, Any] = {}
    for name, value in raw.items():
        spec = KNOBS.get(name)
        if spec is None or isinstance(value, bool):
            continue
        if not isinstance(value, (int, float)):
            continue
        out[name] = _as_value(spec, value)
    return out
