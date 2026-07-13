"""Tests for FinalChallengeSpec value object."""

import pytest
from src.domain.value_objects.final_challenge import FINAL_CHALLENGE


def test_final_challenge_immutable_and_flag():
    """FINAL_CHALLENGE should be immutable with correct depth and save_flag."""
    assert FINAL_CHALLENGE.depth == 26
    assert FINAL_CHALLENGE.save_flag == "defeated_abyss_final"
    with pytest.raises(Exception):
        FINAL_CHALLENGE.hp = 999  # frozen dataclass