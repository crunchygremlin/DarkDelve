"""Final Challenge specification for the trapped entity's bottom guardian."""

from dataclasses import dataclass


@dataclass(frozen=True)
class FinalChallengeSpec:
    """Immutable specification for the final challenge at depth 26."""
    depth: int = 26
    branch: str = "abyss"
    kind: str = "guardian"          # guardian | trap | puzzle
    name: str = "The Warden of the Abyss"
    hp: int = 500
    power: int = 30
    defense: int = 20
    speed: int = 80
    abilities: tuple = ("war_cry", "whirlwind", "command")
    save_flag: str = "defeated_abyss_final"


FINAL_CHALLENGE = FinalChallengeSpec()   # DEFINED ONCE, immutable