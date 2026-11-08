"""Tests for the story layer: banks, story-blindness, module-owned text."""

from dataclasses import fields, replace
from typing import get_origin

from darkdelve import Game
from src.domain.story.prison import PRISON
from src.domain.value_objects.story_module import BANDS, StoneSpec, StoryModule

STUB = replace(
    PRISON,
    id="vault",
    title="The Vault",
    objective_text="Crack the vault's inner door.",
    death_text="*** YOU DIED *** The vault keeps its change.",
    victory_text="*** VICTORY! The vault is open. ***",
)


def test_prison_module_has_all_banks():
    assert set(PRISON.themes) == {
        "cynical", "hopeful", "desperate", "insane_hostile", "serene",
    }
    for band in BANDS:
        assert len(PRISON.clue_bank[band]) >= 4, band
        assert len(PRISON.overheard[band]) >= 2, band
        for clue in PRISON.clue_bank[band]:
            assert len(clue) <= 80, clue


def test_bands_escalate_without_knowing_max_depth():
    assert PRISON.band_for_depth(1) == "early"
    assert PRISON.band_for_depth(9) == "mid"
    assert PRISON.band_for_depth(18) == "deep"
    assert PRISON.band_for_depth(26) == "cell"
    assert PRISON.clues_for_depth(26) != PRISON.clues_for_depth(1)


def test_story_module_is_story_blind():
    """No field may carry a number that systems could read as mechanics."""
    for field in fields(StoryModule):
        assert field.type not in (int, float, bool), field.name
        assert field.type in (str, StoneSpec) or get_origin(field.type) is dict, field.name


def test_game_reads_its_objective_from_the_module():
    class _WithPrison:
        story = PRISON

    class _WithStub:
        story = STUB

    assert Game.objective_text(_WithPrison()) == PRISON.objective_text
    assert Game.objective_text(_WithStub()) == STUB.objective_text


def test_outcome_text_is_module_owned():
    assert "VICTORY" in PRISON.victory_text
    assert "YOU DIED" in PRISON.death_text
    assert PRISON.objective_text == "Slay The Warden of the Abyss at depth 26."
