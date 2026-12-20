"""The Guardian's one power pool: containment first, denial with the rest.

A stone siphoned out of the pool moves points from *denial* into *containment*.
The same integer therefore decides how hard the next floor is: full denial gives
the ordinary band, an almost-empty denial gives a measurably quieter floor. This
is a systems object (numbers only); the words live in the story module.
"""

from dataclasses import dataclass

__all__ = [
    "TOTAL",
    "BASE_CONTAINMENT",
    "CONTAINMENT_PER_STONE",
    "CONTAINMENT_CAP",
    "BASE_DENIAL",
    "DENIAL_FLOOR",
    "STONE_DEPTHS",
    "GuardianLedger",
    "should_place_stone",
    "power_shift_for_pressure",
    "defense_shift_for_pressure",
]

TOTAL = 100
BASE_CONTAINMENT = 55
CONTAINMENT_PER_STONE = 7
CONTAINMENT_CAP = 92

BASE_DENIAL = TOTAL - BASE_CONTAINMENT          # 45 at run start
DENIAL_FLOOR = TOTAL - CONTAINMENT_CAP          # 8 when containment is maxed

# One node every third floor, starting at 3. Eight nodes are exactly enough to
# reach the denial floor (8 * 7 = 56 containment points); the first floor
# teaches, 25 asks the question, and 26 is the Warden.
STONE_DEPTHS = (3, 6, 9, 12, 15, 18, 21, 24)


def should_place_stone(depth: int) -> bool:
    """Whether a standard run places a siphon node on this depth."""
    return depth in STONE_DEPTHS


def power_shift_for_pressure(pressure: float) -> int:
    """Additive shift to the monster power band centre (0 at pressure 1.0)."""
    return round((pressure - 1.0) * 5)


def defense_shift_for_pressure(pressure: float) -> int:
    """Additive shift to the monster defense band centre (0 at pressure 1.0)."""
    return round((pressure - 1.0) * 4)


@dataclass(frozen=True)
class GuardianLedger:
    """How the Guardian splits its pool between the seal and the garrison."""

    stones_taken: int = 0

    @property
    def containment_need(self) -> int:
        raw = BASE_CONTAINMENT + CONTAINMENT_PER_STONE * max(0, self.stones_taken)
        return min(CONTAINMENT_CAP, raw)

    @property
    def denial(self) -> int:
        return TOTAL - self.containment_need

    @property
    def pressure(self) -> float:
        """Denial relative to a fresh run: 1.0 at start, ~0.18 at the cap."""
        return self.denial / BASE_DENIAL

    @property
    def power_shift(self) -> int:
        return power_shift_for_pressure(self.pressure)

    @property
    def defense_shift(self) -> int:
        return defense_shift_for_pressure(self.pressure)
