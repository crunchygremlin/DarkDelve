"""Turn the DM's floor intent into a validated :class:`FloorPlan`.

One call per floor, before the floor is generated. Any failure — no agent,
malformed JSON, an unknown strategy — produces the no-change plan.
Strategy knobs passed to the DM are validated here (mosan: p_mxwe83yx_d93bf4).
"""

from typing import Any

from src.domain.value_objects.floor_plan import FloorPlan, validate_floor_plan

__all__ = ["FloorPlanDirector"]


class FloorPlanDirector:
    """Ask the DM what this floor is for, then hand the answer to the engine."""

    def __init__(self, agent: Any):
        self.agent = agent

    def plan(self, *, depth: int, branch: str, pressure: float,
             theme: str = "", mood: str = "", stones_taken: int = 0,
             player_power: int = 0, last_floor: str = "",
             knobs: str = "") -> FloorPlan:
        if self.agent is None:
            return FloorPlan.standard()
        try:
            raw = self.agent.design_floor_plan(
                depth=depth,
                branch=branch,
                pressure=pressure,
                theme=theme,
                mood=mood,
                stones_taken=stones_taken,
                player_power=player_power,
                last_floor=last_floor,
                knobs=knobs,
            )
        except Exception:
            raw = None
        return validate_floor_plan(raw)
