"""Floor-level intent chosen by the DM and validated by the engine.

The model sets a *strategy*, a *tone*, and a local *goal*. Every number that
reaches the dungeon (spawn counts, loot counts, item power) comes from the
strategy table and the apply helpers below, never from the model.

Validation and apply limits are mirrored as rule nodes in the graph
(mosan: p_my3klxpz_55e448).
"""

from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from src.domain.value_objects.strategy_knobs import validate_knob_overrides

__all__ = [
    "DEFAULT_STRATEGY",
    "GOAL_MAX_CHARS",
    "FloorPlan",
    "FloorStrategy",
    "ITEM_MAX",
    "ITEM_MIN",
    "SPAWN_MAX",
    "SPAWN_MIN",
    "STRATEGIES",
    "TONE_MAX_CHARS",
    "item_count_for_floor",
    "scale_spawn_count",
    "validate_floor_plan",
]

DEFAULT_STRATEGY = "standard"
TONE_MAX_CHARS = 80
GOAL_MAX_CHARS = 120

SPAWN_MIN, SPAWN_MAX = 3, 18
ITEM_MIN, ITEM_MAX = 4, 16


@dataclass(frozen=True)
class FloorStrategy:
    """A named way to assemble a floor from the existing building blocks."""

    name: str
    spawn_delta: int
    item_delta: int
    item_power_scale: float
    clue_count: int
    description: str


STRATEGIES: Dict[str, FloorStrategy] = {
    "standard": FloorStrategy(
        name="standard",
        spawn_delta=0,
        item_delta=0,
        item_power_scale=1.0,
        clue_count=3,
        description="The floor as the depth bands would build it: no extra pressure, no extra loot.",
    ),
    "gauntlet": FloorStrategy(
        name="gauntlet",
        spawn_delta=4,
        item_delta=-2,
        item_power_scale=0.95,
        clue_count=2,
        description="A floor that fights back: more bodies, thinner loot, few explanations.",
    ),
    "den_heavy": FloorStrategy(
        name="den_heavy",
        spawn_delta=2,
        item_delta=2,
        item_power_scale=1.0,
        clue_count=3,
        description="A crowded floor: more creatures and the supplies that keep them here.",
    ),
    "treasure_bait": FloorStrategy(
        name="treasure_bait",
        spawn_delta=-3,
        item_delta=4,
        item_power_scale=1.15,
        clue_count=3,
        description="A quiet floor with too much on the tables: fewer guards, better loot.",
    ),
    "quiet": FloorStrategy(
        name="quiet",
        spawn_delta=-5,
        item_delta=1,
        item_power_scale=0.9,
        clue_count=4,
        description="A drained floor: few creatures, more traces, weaker finds.",
    ),
}


@dataclass(frozen=True)
class FloorPlan:
    """Intent for one floor, before that floor exists."""

    strategy: str = DEFAULT_STRATEGY
    tone: str = ""
    goal: str = ""
    knobs: Dict[str, Any] = field(default_factory=dict)  # DM per-floor knob overrides (mosan: p_mxwe83yx_d93bf4)

    @property
    def config(self) -> FloorStrategy:
        return STRATEGIES.get(self.strategy, STRATEGIES[DEFAULT_STRATEGY])

    @property
    def is_standard(self) -> bool:
        return self.strategy == DEFAULT_STRATEGY

    @classmethod
    def standard(cls) -> "FloorPlan":
        return cls()


def _clean_text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split())
    if len(text) <= limit:
        return text
    # Cut on a word boundary: "Beware the echoes of" beats "Beware the ech".
    cut = text[:max(1, limit - 1)].rsplit(" ", 1)[0]
    return cut.rstrip(" ,.;:") + "\u2026"


def validate_floor_plan(raw: Any) -> FloorPlan:
    """Whitelist the model's intent. Anything unrecognised is the no-change plan."""
    if not isinstance(raw, dict):
        return FloorPlan.standard()

    strategy = raw.get("strategy")
    if not isinstance(strategy, str):
        strategy = DEFAULT_STRATEGY
    strategy = strategy.strip().lower()
    if strategy not in STRATEGIES:
        strategy = DEFAULT_STRATEGY

    return FloorPlan(
        strategy=strategy,
        tone=_clean_text(raw.get("tone"), TONE_MAX_CHARS),
        goal=_clean_text(raw.get("goal"), GOAL_MAX_CHARS),
        knobs=validate_knob_overrides(raw.get("knobs")),
    )


def scale_spawn_count(base: int, pressure: float, plan: FloorPlan,
                      low: int = SPAWN_MIN, high: int = SPAWN_MAX) -> int:
    """Scale a base scatter count by pressure, then apply the plan's delta.

    Pressure is the Guardian's remaining denial: at 1.0 the base count is
    unchanged, and a nearly drained garrison leaves a quieter floor. The plan
    never raises the result above ``high``, so a strategy cannot flood a floor.
    """
    base = max(0, int(base))
    pressure = max(0.0, min(1.0, float(pressure)))
    scaled = round(base * (0.7 + 0.3 * pressure))
    return max(low, min(high, scaled + plan.config.spawn_delta))


def item_count_for_floor(base: int, plan: FloorPlan,
                         low: int = ITEM_MIN, high: int = ITEM_MAX) -> int:
    """Apply a strategy's loot delta to the floor's base item count."""
    return max(low, min(high, max(0, int(base)) + plan.config.item_delta))
