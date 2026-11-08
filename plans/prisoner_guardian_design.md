# The Prisoner and the Guardian — story layer design

**Status:** design. Nothing here is built. The text pack, the ledger and the
`StoryModule` interface are specified below; §8 gives the order to build them in.
Companion docs: [`plans/dm_dual_role_design.md`](plans/dm_dual_role_design.md)
(both-sides DM, purse, crystals, strength gate) and
[`plans/entity_story_design.md`](plans/entity_story_design.md) (what exists today).

## 1. The spine

Three parties, three ways to win, and they are not the same thing:

| Party | Wins when | Its tool |
|---|---|---|
| **The Guardian** (the Warden, depth 26) | you **leave** | the dungeon: denial, fatigue, walls |
| **The Prisoner** (depth 26 cell) | you **reach and kill the Guardian** | stolen power, information, flattery |
| **The Delver** (you) | the Guardian dies | your own stubbornness |

That gives the whole game one sentence: **the Guardian wins by making you turn
around, the Prisoner wins by making you stay, and you win by killing the one that
was holding the door shut.**

Note that the existing mechanics already encode two of these outcomes: leaving an
unfinished run at depth 1 is `status=exit`, and the endgame's `leave`/`free` choice
already sets `hostile`/`freed` on the entity. This design needs no new endgame
branch — it names what the existing flags mean.

## 2. The one budget

The Guardian is not a monster with a dungeon around it. The Guardian **is** the
containment, and it has one pool of power with two jobs:

```
TOTAL              = 100
containment_need   = 55 + 7 * stones_taken      # capped at 92
denial             = TOTAL - containment_need   # 45 → 8 over a full run
```

- **Containment** holds the Prisoner. It is not optional; if it lapses, the
  Prisoner is out.
- **Denial** is everything the player experiences as difficulty: guards, elites,
  ambushes, how tight the rooms are, how far the garrison wanders from its post.
  `denial` is the `threat_bias` the DM already tries to set, except it is now a
  real number with a real source.

The transfer, in one line: **a stone siphoned moves 7 points from denial into
containment.** The Prisoner gets the aid, the Guardian gets a weaker garrison, and
the player gets a quieter next floor. One integer produces all three, so the
fiction and the difficulty curve cannot drift apart.

Per-floor pressure, applied to the next floor only (generation is per-entry, so
mid-floor purchases cannot pay immediately — this is a code constraint, not a
choice):

```
pressure   = denial / 45                     # 1.0 at run start, 0.18 at the cap
power_shift = round((pressure - 1.0) * 5)    # 0 → -4
defense_shift = round((pressure - 1.0) * 4)  # 0 → -3
```

Bounded and legible: eight stones buy the player about **one tier of monster
power** at the bottom, and no more. Compare `POWER_CAP = 40`: the ceiling itself
never moves. That is the repair to the inert `threat_bias` — an additive shift to
the band centre **before** the cap clamp, instead of multiplying a cap that was
already the maximum.

### Why the final fight is still fixed (R9)

Containment is paid first, out of the pool. As `containment_need` climbs past what
the pool can spare, the Guardian covers the difference **out of its own substance**
— it is being eaten alive by its job, which is why the upper floors are decaying
and why the garrison is thin. The power it fights you with is the last reserve it
can never spend on containment, so it is always the same number. Siphoning makes
the dungeon weaker *except at the cell door*, and that asymmetry is the whole
reason farming stones cannot trivialise the ending.

## 3. Why nobody sends an army

This is the question the concept has to answer, and it should be answered in the
fiction and the mechanics at once:

1. **The door takes one.** It is a valve, not a gate. What crosses it leaves its
   name behind, and it does not open again for a crowd. One run, one delver.
2. **An army is the catastrophe, not the solution.** Mass intrusion forces the
   Guardian to choose between containing and killing — it has budget for one. Faced
   with a hundred men it kills, the seal goes unattended, and the Prisoner walks
   out. Everyone who understands the place knows this; it is why the road is closed
   and the story is not told.
3. **It is a prison, not a threat.** Nothing is raiding the villages. There is no
   levy to raise and no enemy to point at. The Crown's interest is that the door
   stays shut forever, which means a delver heading *down* is a criminal, not a
   hero.
4. **So it has to be personal.** Nobody is coming to help, and the people who know
   will try to stop you. The hook is the previous delver: the last name on the
   door, filed as closed. You are not here to save a kingdom. You are here because
   someone did not come back.

Consequence for the systems: **solo runs are load-bearing**, not a roguelike
convention. It is also why the Prisoner must bet on individuals — an institution is
the one thing that cannot help it.

## 4. Cast, in the voice of each

**The Guardian** — old, tired, and not lying to you. It barely speaks. Its voice is
the dungeon: guards that patrol rather than hunt, doors that are heavier than they
need to be, floors that are *discouraging* rather than murderous. It is not trying
to kill you; it is trying to make you leave. It has been doing this long enough that
the garrison has started to doubt the post.

**The Prisoner** — charming, patient, and withholding. It cannot act; it can only
talk and steal. It never says what it is, only what the Guardian did to it. Its
clues are self-serving and true, in the way a defence brief is true. It has watched
candidates arrive and die, so it bets small and it bets on commitment.

**The Delver** — one person with a name the door took, a reason, and the ability to
walk back up the stairs at any moment. That last part is the Guardian's whole
strategy.

The tension is not good versus evil. It is **"go home" versus "one more floor"**,
and both voices belong to something old that has been alone for a very long time.

## 5. Barks: the delivery channel

The shipped spec calls a bark "a creature's mutter" — one mob, one line, attached by
`_spawn_clue` (`game.py:556-563`). The intended design, and the one specified here,
is **intermob communication**: two of the Guardian's servants talking to each other,
overheard. It is better than notes and murals on every axis that matters:

- it needs **no player action** to trigger (the notes are currently inert because
  nothing reads `note_text`; see `plans/dm_dual_role_design.md` §3);
- it is **ambient**, so it can characterise a floor without stopping the game;
- it **dramatises the split** instead of explaining it;
- failure mode is graceful: no mob of the right type in earshot, no bark, no crash.

Placement: a bark pair is scheduled onto two mobs that share a room, drawn from the
module's `bark_pairs` for this depth band. When both are in FOV and within earshot,
print line one, then line two on the following turn. Mark both shown.

Reference pairs (the whole story can be told with these and nothing else):

| Depth | First speaker | Second speaker |
|---|---|---|
| 1–5 | "It's still down there." | "Then stop listening to it." |
| 6–10 | "The seal's thinner on nine. Ask the sergeant." | "The sergeant's been on nine for a month." |
| 11–15 | "It knew my name. I never gave it my name." | "You gave it your name when you walked in." |
| 16–20 | "How much longer do we hold this?" | "Until it stops asking that." |
| 21–25 | "The Warden hasn't left the cell in years." | "The Warden *is* the cell." |

## 6. The story module (swappability)

The systems must never know the word "prisoner". Everything narrative lives behind
one frozen object; everything mechanical stays story-blind.

**Rule: stories own words, systems own numbers.** A `StoryModule` may not contain a
value that combat or generation reads as a number. If a swap changes difficulty,
the swap is invalid — and that is a test, not a convention (`test_story_module_is_story_blind`).

```python
# src/domain/value_objects/story_module.py
@dataclass(frozen=True)
class StoneSpec:
    name: str                 # "ward-stone"
    den_label: str            # "a guarded cell of the containment grid"
    claim_text: str           # what the player reads on pickup

@dataclass(frozen=True)
class StoryModule:
    id: str                   # "prison"
    title: str
    premise: str              # one line; the LLM's contract for what it may say
    guardian_name: str        # "The Warden of the Abyss"
    guard_noun: str           # "the garrison"
    stone: StoneSpec
    # text banks — all deterministic, all usable with no model available
    themes: Dict[str, str]            # mood -> one-line dungeon theme
    clue_bank: Dict[str, List[str]]   # depth band -> clues ("early"|"mid"|"deep"|"cell")
    bark_pairs: Dict[str, List[Tuple[str, str]]]
    objective_text: str               # "Slay the Warden of the Abyss at depth 26."
    death_text: str
    victory_text: str
```

Bands are the four named in `clue_bank` above; they exist so the module can escalate
without knowing `max_depth`.

**Why the text banks matter more than the LLM:** `generate_clue_directives` returns
`[]` on any exception, and `generate_level_theme` falls back to "A mysterious dungeon
level." A machine with no Ollama therefore currently gets **zero story**. The banks
make the reference module complete offline; the LLM becomes an enhancer (variant
wordings, per-run theme), not the only source. The LLM prompt gets `premise` plus the
existing R1–R9 contract, and may not invent aid, numbers, or roles.

**Proof of swappability, cheaply:** ship exactly one module (`prison`) and a
**test-only** stub module (e.g. "the vault", a debt collector's strongroom) with the
same shape. A test swaps the stub in, generates a floor, and asserts the systems
behave identically while only the strings change. That proves the abstraction
without building a second story.

Reference module contents to author: 4 themes, ~6 clues per band, 5 bark pairs,
3 stone strings, 3 outcome strings. Roughly 50 lines of prose — the entire story
cost of the layer.

## 7. Where each piece lands

| Concern | Owner | File |
|---|---|---|
| Story text, banks, names | `StoryModule` (`prison`) | `src/domain/value_objects/story_module.py`, `src/domain/story/prisoner.py` |
| Guardian pool, denial → pressure | `GuardianLedger` | `src/domain/value_objects/guardian_ledger.py` |
| Band shift from pressure | `depth_scaling.depth_power_band` (repair) | `src/domain/value_objects/depth_scaling.py` |
| Stone placement + claim | `_place_stone_den`, `pickup_item` branch | `src/application/game_session/game.py` |
| Bark pair scheduling + display | `_place_barks`, `_show_clues` | `src/application/game_session/game.py` |
| Ledger persistence across floors | `GameState` (`stones_taken`, `containment`) | `state.flags` + a field |
| Telemetry | `emit_stone_claimed`, `emit_bark_heard` | `src/domain/services/entity_story_telemetry.py` |
| Outcome text | `objective_text`, `victory`, `game_over` | `game.py` |

## 8. Build order (smallest first)

Each step is shippable and independently testable. Do not start a step before the
one above it passes.

1. **Story text pack** — `StoryModule` + `prison`, with `objective_text`, victory
   and death strings read from it. No new mechanics; the game simply gains its voice
   and stops depending on the model for it.
2. **Delivery** — the clue display hook plus bark pairs. This is the prerequisite the
   dual-role doc already flagged: until text is rendered, every later step pays into
   silence.
3. **The ledger** — `GuardianLedger`, and `threat_bias` replaced by `pressure` in the
   band calculation. Floors get measurably easier as containment rises, and the test
   proves bands differ at pressure 1.0 vs 0.2 where `char_power < POWER_CAP`.
4. **Stones** — den placement (guarded, telegraphed, scaled to the player), the claim,
   and the ledger write. One per floor, recorded in `stones_taken` so re-climbing
   cannot mint a second (the stairs-up path regenerates the floor).
5. **Strength gate** — the Prisoner's "are you strong enough?" question at depth 25,
   gated on `stones_taken` (commitment) rather than purse balance.

Explicitly out of scope: choice endings, the Prisoner as a fightable entity, a second
real module, any change to the Warden's stats.

## 9. Tests

- `test_story_module_is_story_blind` — swapping the stub module changes only strings;
  a fixed seed produces the same floor, same roster, same outcome.
- `test_prison_module_has_all_banks` — every mood has a theme, every band has ≥4
  clues and ≥2 bark pairs; no field exceeds the 80-char clue cap.
- `test_no_llm_still_produces_story` — with `ollama.generate` raising, a floor still
  gets one clue and one bark pair from the banks.
- `test_ledger_transfers_not_creates` — `containment + denial == TOTAL` for any
  number of stones; `denial` never falls below 8.
- `test_pressure_changes_bands_below_cap` — `pressure=1.0` vs `0.2` differ at depth
  10; both stay inside `POWER_CAP`.
- `test_stones_never_touch_the_warden` — the Warden's `hp`/`power`/`defense` are
  identical with 0 and 8 stones.
- `test_reclimbing_does_not_mint_stones` — `use_stairs_up` then back down yields one
  stone for that depth, not two.
- `test_bark_pair_requires_two_listeners` — with one mob in earshot, no bark; with
  two, both lines print once and never again.

## 10. Open questions

1. **Does the player ever learn the Prisoner is not innocent?** The barks hint at it.
   A single line at the cell door would settle it, but it also tells the player they
   were used — good for a second run, bad for a first impression.
2. **Can the Prisoner be refused?** If stones can be ignored, the story is optional
   and that is arguably correct: the Guardian's win condition is you leaving, and a
   player who ignores the entity entirely is playing the Guardian's game knowingly.
3. **Who speaks the victory line?** If the Prisoner does, the ending is its
   testimonial. If the game does, it is a trophy. The former is better and costs one
   string.
4. **Is the Guardian's name "the Warden" or is the Warden its rank?** The code and
   `FINAL_CHALLENGE.name` already say Warden; keeping it avoids churn in saves and
   telemetry, and lets the garrison call it "the Warden" as a job title.

## 11. Documentation map

| Question | Where |
|---|---|
| How does the DM work today, and which levers are inert? | [`docs/game-systems.md`](docs/game-systems.md) + `dm_dual_role_design.md` §3 |
| What is the purse, the crystal economy, the strength gate? | [`plans/dm_dual_role_design.md`](plans/dm_dual_role_design.md) §6–§9 |
| What is the story, why is the delver alone, how is it swapped? | this document |
| What was originally specified for the entity, theme, clues, endgame? | [`plans/entity_story_design.md`](plans/entity_story_design.md) |

Not previously documented anywhere: that barks were meant to be **intermob
communication**. The original spec describes a single mob muttering a line; §5 above
replaces that reading.
