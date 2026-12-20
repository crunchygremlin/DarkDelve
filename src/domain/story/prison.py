"""The reference story: a Guardian holding a door shut, and what is behind it.

This module is the whole narrative cost of the layer. It is complete offline:
every theme, clue and overheard line is deterministic prose, so a machine with no
model still gets a dungeon with a voice.
"""

from src.domain.value_objects.story_module import StoneSpec, StoryModule

__all__ = ["PRISON"]


PRISON = StoryModule(
    id="prison",
    title="The Prisoner and the Guardian",
    premise=(
        "A guardian has held one cell shut for longer than the garrison can "
        "remember. It spends everything it has on the seal and almost nothing on "
        "the road down. The prisoner behind the door cannot act; it can only "
        "talk, and it bets on whoever is still walking."
    ),
    guardian_name="The Warden of the Abyss",
    guard_noun="the garrison",
    stone=StoneSpec(
        name="ward-stone",
        den_label="a guarded cell of the containment grid",
        claim_text=(
            "The ward-stone is cold and heavier than it looks. Somewhere above, "
            "a garrison looks up."
        ),
        forfeit_text=(
            "The den seals behind you. The ward-stone stays in its cell, and the "
            "garrison keeps the power you did not take."
        ),
    ),
    themes={
        "cynical": (
            "The garrison is thinner than it was, and the stone remembers better "
            "than they do."
        ),
        "hopeful": (
            "Down here hope is a leak: the seal thins, and the dark leans in to "
            "listen."
        ),
        "desperate": "The walls are warm. Nothing down here is dry.",
        "insane_hostile": (
            "The garrison no longer asks who you are. It asks what you are made of."
        ),
        "serene": (
            "The door stands open a crack, and the silence coming through it is "
            "not empty."
        ),
    },
    clue_bank={
        "early": [
            "Scratches by the door: nine names, eight struck through.",
            "A ration crate nailed to the floor. Someone planned to stay.",
            "A garrison boot, cut open. Teeth, not blades.",
            "The wardens mutter about 'the tenant'. They do not say who.",
            "Chalk marks count the days. The count starts over at twenty-six.",
        ],
        "mid": [
            "A mural: a figure holding a door shut with both arms.",
            "The men sleep facing the stairs. Nobody sleeps facing the dark.",
            "A list of posts, all crossed out but one: THE CELL.",
            "Goblin script beside a sealed grate: DO NOT ANSWER IT.",
            "The garrison's pay records stop at depth nine.",
        ],
        "deep": [
            "A warden's letter: 'It knows my mother's name.'",
            "The seal is warm here. The air tastes of copper and old breath.",
            "A cell door, bricked from this side. The bricks are newer than the wall.",
            "An empty armour stand. The plate is dented outward.",
            "A prayer scratched deep: 'Let it stay what it says it is.'",
        ],
        "cell": [
            "Everything the garrison owned is here, in one pile, folded.",
            "The Warden's post: a chair, worn through, facing a sealed door.",
            "The door says your name before you touch it.",
            "A ledger of every delver. The last line is still wet.",
        ],
    },
    overheard={
        "early": [
            "It's still down there.",
            "Then stop listening to it.",
        ],
        "mid": [
            "The seal's thinner on nine. Ask the sergeant.",
            "The sergeant's been on nine for a month.",
        ],
        "deep": [
            "It knew my name. I never gave it my name.",
            "You gave it your name when you walked in.",
        ],
        "cell": [
            "The Warden hasn't left the cell in years.",
            "The Warden is the cell.",
        ],
    },
    objective_text="Slay The Warden of the Abyss at depth 26.",
    death_text=(
        "*** YOU DIED *** The garrison carries what is left of you to the door "
        "and leaves it outside."
    ),
    victory_text=(
        "*** VICTORY! The Warden is slain — I felt it let go. You came back for "
        "me, and I will not forget it. ***"
    ),
)
