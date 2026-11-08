"""Tests for the player's bark codex: observation, decoding, language gate."""

from src.domain.value_objects.bark import Bark
from src.domain.value_objects.bark_codex import BarkCodex


def test_codex_decodes_after_three():
    codex = BarkCodex(language=0.0)
    bark = Bark("L", "ka", "goblin")

    assert codex.hear(bark, "advance") is None
    assert codex.hear(bark, "advance") is None
    assert codex.render(bark) == "«ka»"

    assert codex.hear(bark, "advance") == "advance"
    assert codex.render(bark) == "advance"
    assert codex.pop_announcements() == ["You think «ka» means: advance."]


def test_interrupted_order_teaches_nothing():
    codex = BarkCodex(language=0.0)
    bark = Bark("L", "ka", "goblin")

    for _ in range(5):
        assert codex.hear(bark, None) is None

    assert codex.render(bark) == "«ka»"
    assert codex.pop_announcements() == []


def test_language_skill_bypasses_codex():
    words = BarkCodex(language=4.5)
    goblin = Bark("L", "ka", "goblin")
    assert words.render(goblin) == "advance"
    assert words.pop_announcements() == ["You think «ka» means: advance."]
    # Decoding by language is announced exactly once.
    assert words.render(goblin) == "advance"
    assert words.pop_announcements() == []


def test_low_language_reveals_category_only():
    codex = BarkCodex(language=3.0)

    assert codex.render(Bark("L", "ka", "goblin")) == "an order"
    assert codex.render(Bark("S", "tik", "goblin")) == "a report"


def test_another_tongue_is_still_noise():
    # Knowing goblin does not help with the Warden's servants.
    codex = BarkCodex(language=4.5)
    assert codex.render(Bark("L", "ka", "abyssal")) == "an order"
    assert codex.render(Bark("L", "ka", "draconic")) == "«ka»"


def test_decoded_token_is_per_tongue():
    codex = BarkCodex(language=0.0)
    for _ in range(3):
        codex.hear(Bark("L", "ka", "goblin"), "advance")

    assert codex.render(Bark("L", "ka", "goblin")) == "advance"
    assert codex.render(Bark("L", "ka", "undead")) == "«ka»"
