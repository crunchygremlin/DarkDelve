# The Prisoner and the Guardian — story layer design

**Status:** mostly built. Steps 1–6 (story text pack, clue display, barks, codex,
the ledger/pressure repair, and stones) are implemented; step 7 (the strength gate)
remains design. §8 tracks which is which, and §9 lists the shipped tests.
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

## 5. Barks: the command channel

A bark is not story text with a mob attached. It is the **audible surface of the
order/report channel** that already exists in the agent layer: a leader tells its
underlings what to do, underlings tell the leader what they see, and the player
hears the exchange without being told what it means.

Two payoffs from one system: the mobs become genuinely coordinated, and the player
learns the language by watching what happens after a bark instead of reading a
tooltip.

### 5.1 What already exists (verified)

| Piece | State | Where |
|---|---|---|
| Order / report / alert messages with priority queues | **built** | `agent_communication.py` — `send_order`, `broadcast_order`, `request_orders`, `report_status`, `send_alert`; publishes `order_issued`, `orders_requested`, `status_reported`, `alert_sent` |
| Command chain registration | **built** | `register_chain(leader_id, subordinate_ids)` |
| Leader command on the string-topic bus | **built, hardcoded** | `SwarmTemplateService.issue_leader_command` publishes `"leader_command"`, but its only call site passes `command="guard"` |
| `CommanderOrder.shout` | **built, dead** | a string field never routed or displayed |
| `has_orders` behaviour condition | **built, never satisfied** | reads `entity_state["orders"]`, which the orchestrator always passes as `[]` |
| A squad actually obeying orders | **missing** | `CommanderAgent.get_order_for_subordinate` exists; nothing calls it |
| Audibility, vocabulary, player codex | **missing** | none of it exists |

The plumbing is mostly there; the *coordination* is a stub. The work is routing, an
audible surface, and a player-side codex — not a new AI.

### 5.2 Vocabulary (closed, so it can be learned)

Thirteen tokens, so a player can learn most of a tongue in one run. Payloads are
data, never prose.

**Orders — leader → every subordinate in earshot**

| Token | Meaning | Mechanical effect |
|---|---|---|
| `ka` | advance | move to contact |
| `tu` | take *that one* | all attack the bark's `target_id` |
| `sho` | hold | `HOLD_POSITION` |
| `ri` / `ra` | flank left / right | approach around the target |
| `nem` | regroup | return to the leader's tile |
| `ul` | withdraw | fall back toward `home_position` |

**Reports — subordinate → leader only**

| Token | Meaning | Mechanical effect |
|---|---|---|
| `tik` | contact, *that way* | leader learns the player's position for 2 turns |
| `hok` | wounded | leader may `nem` or `ul` |
| `dan` | target down | leader clears its focus target |
| `sos` | need help | leader prioritises the nearest ally |
| `kem` | way is clear | leader may `ka` |
| `nul` | nothing here | leader stops searching this room |

### 5.3 Routing

- A bark is heard by any entity within earshot (default 8 tiles) with a clear line.
  Reuse `PerceptionModifiers.hearing_range` / `ignore_walls_hearing` rather than
  inventing a second hearing model.
- One link per turn. `lieutenant → squad leader → squad` is two links, so a report
  arrives a turn late and that delay is legible in play.
- `BarkChannel.route()` returns the listeners; only listeners apply the payload. A
  dead link silences everything below it: kill the sergeant and the pack stops
  flanking. That is the player's counterplay and it belongs in the log.
- Reports expire after 2 turns; orders hold until replaced. A squad with no leader
  falls back to uncoordinated behaviour, which is already the default agent path.

### 5.4 The player's side: a codex, not a tooltip

The bark renders as an untranslated token — `«ka-tuk»` — until the player earns the
meaning:

- **Observation.** Each heard bark records `(token, role, action actually taken by
  the listeners within 2 turns)`.
- **Decode.** After **3 corroborated observations** of the same token→action pair,
  the token joins the per-run codex and renders as its meaning; one line announces
  it: `You think «ka-tuk» means: advance.`
- **Wrong is possible but rare.** A bark whose order was interrupted (listeners dead,
  path blocked) is not counted, so a coincidence can briefly mislead the player —
  fair, and memorable.
- **Language.** `SkillSet.language` already exists (`INT + CHA`, computed in
  `player_profile_service.py`) and nothing read it. `BarkCodex` takes it as a 0–10
  rating — `(INT + CHA) / 5`, so a 10/10 delver is exactly 4.0 — and uses it as a
  shortcut gated per tongue (`TONGUE_DIFFICULTY`, keyed off
  `LevelTheme.monster_theme`: goblin 4.0 / beast 4.0 / demon 5.0 / undead 5.0 /
  elemental 6.0 / abyssal 7.0). At or above the tongue's difficulty the words
  translate immediately; 2.0–4.0 reveals only the *category* ("an order", "a
  report"); below that, tokens only. Knowing goblin does not help with the Warden's
  servants.
- Codex state belongs to the run, not the disk. Cross-run retention is a later option.

### 5.5 Fairness rules

| # | Rule |
|---|---|
| B1 | A bark carries only what its speaker perceived (report) or decided (order). No bark reveals the player's position to an entity that could not see it. |
| B2 | No bark, no coordination. Removing a speaker removes exactly what that speaker enabled — never a hidden stat. |
| B3 | The codex decodes from observation or a language check only. The game never explains a token the player has not earned. |

### 5.6 Where the story rides

The garrison's lines are **payload-free barks**: same channel, same token renderer,
no order attached. They are how the player learns the garrison is losing faith
without anyone stopping to explain it.

| Depth | Overheard |
|---|---|
| 1–5 | "It's still down there." / "Then stop listening to it." |
| 6–10 | "The seal's thinner on nine. Ask the sergeant." / "The sergeant's been on nine for a month." |
| 11–15 | "It knew my name. I never gave it my name." / "You gave it your name when you walked in." |
| 16–20 | "How much longer do we hold this?" / "Until it stops asking that." |
| 21–25 | "The Warden hasn't left the cell in years." / "The Warden *is* the cell." |

These lines live in the story module (`overheard`); the thirteen tokens and the
routing do not, because they are mechanics. Same split as §6: stories own words,
systems own numbers.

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
    overheard: Dict[str, List[str]]      # depth band -> payload-free garrison lines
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

Reference module contents to author: 4 themes, ~6 clues per band, 5 overheard
lines, 3 stone strings, 3 outcome strings. Roughly 50 lines of prose — the entire story
cost of the layer.

## 7. Where each piece lands

| Concern | Owner | File |
|---|---|---|
| Story text, banks, names | `StoryModule` (`prison`) | `src/domain/value_objects/story_module.py`, `src/domain/story/prisoner.py` |
| Guardian pool, denial → pressure | `GuardianLedger` | `src/domain/value_objects/guardian_ledger.py` |
| Band shift from pressure | `depth_scaling.depth_power_band` (repair) | `src/domain/value_objects/depth_scaling.py` |
| Stone placement + claim | `_place_stone_den`, `pickup_item` branch | `src/application/game_session/game.py` |
| Bark vocabulary + routing + audibility | `Bark`, `BarkKind`, `BarkChannel` | `src/domain/value_objects/bark.py`, `src/domain/services/bark_channel.py` |
| Player codex + tongue check | `BarkCodex` | `src/domain/value_objects/bark_codex.py` |
| Bark rendering in the log | `_show_barks` | `src/application/game_session/game.py` |
| Ledger persistence across floors | `GameState` (`stones_taken`, `containment`) | `state.flags` + a field |
| Telemetry | `emit_stone_claimed`, `emit_bark_heard`, `emit_bark_decoded` | `src/domain/services/entity_story_telemetry.py` |
| Outcome text | `objective_text`, `victory`, `game_over` | `game.py` |

## 8. Build order (smallest first)

Each step is shippable and independently testable. Do not start a step before the
one above it passes.

1. **Story text pack** — `StoryModule` + `prison`, with `objective_text`, victory
   and death strings read from it. No new mechanics; the game simply gains its voice
   and stops depending on the model for it. **Built** —
   `src/domain/value_objects/story_module.py`, `src/domain/story/prison.py`,
   `Game.objective_text/victory/game_over`.
2. **Clue display** — notes, murals and the existing clue barks rendered. Small and
   self-contained; it makes the inert clue lever real. **Built** —
   `Game._reveal_clues`, `Game.pickup_item`, and the story-bank fallback in
   `Game._place_clue_directives`.
3. **Barks** — routing, earshot, the token renderer, and squads that obey. This is
   the largest step and the only one that changes combat; keep it out of the story
   work so neither blocks the other. **Built** — `src/domain/value_objects/bark.py`,
   `src/domain/services/bark_channel.py`, `Game._run_barks/_take_bark_turn`.
4. **Codex and language** — empirical decoding plus the `SkillSet.language` gate.
   **Built** — `src/domain/value_objects/bark_codex.py`.

Steps 1–6 are implemented; 7 is not.
5. **The ledger** — `GuardianLedger`, and `threat_bias` replaced by `pressure` in the
   band calculation. Floors get measurably easier as containment rises, and the test
   proves bands differ at pressure 1.0 vs 0.2 where `char_power < POWER_CAP`.
   **Built** — `src/domain/value_objects/guardian_ledger.py`, pressure shift in
   `depth_scaling.depth_power_band` / `depth_defense_band`.
6. **Stones** — den placement (guarded, telegraphed, scaled to the player), the claim,
   and the ledger write. Depths 3, 6, 9, 12, 15, 18, 21 and 24 (eight per run); the
   claim writes `stones_taken` and a per-depth flag so re-climbing cannot mint a
   second (the stairs-up path regenerates the floor). A node is a **one-pass
   offer**: leaving the floor without claiming it writes `siphon_forfeit_depth_N`,
   so a stone cannot be banked by skipping it and collecting on the return climb.
   **Built** — `Game._place_stone_den`, `Game._claim_stone`,
   `Game._close_stone_den`, `tests/test_stones.py`.
7. **Strength gate** — the Prisoner's "are you strong enough?" question at depth 25,
   gated on `stones_taken` (commitment) rather than purse balance.

Steps 1–2 are text, 3–4 are combat, 5–7 are the economy; none of the three groups
depends on the others shipping first.

Explicitly out of scope: choice endings, the Prisoner as a fightable entity, a second
real module, any change to the Warden's stats.

## 9. Tests

- `test_story_module_is_story_blind` — swapping the stub module changes only strings;
  a fixed seed produces the same floor, same roster, same outcome.
- `test_prison_module_has_all_banks` — every mood has a theme, every band has ≥4
  clues and ≥2 overheard lines; no field exceeds the 80-char clue cap.
- `test_no_llm_still_produces_story` — with `ollama.generate` raising, a floor still
  gets one clue and one overheard line from the banks.
- `test_ledger_transfers_not_creates` — `containment + denial == TOTAL` for any
  number of stones; `denial` never falls below 8.
- `test_pressure_changes_bands_below_cap` — `pressure=1.0` vs `0.2` differ at depth
  10; both stay inside `POWER_CAP`.
- `test_stones_never_touch_the_warden` — the Warden's `hp`/`power`/`defense` are
  identical with 0 and 8 stones.
- `test_reclimbing_does_not_mint_stones` — `use_stairs_up` then back down yields one
  stone for that depth, not two.
- `test_bark_requires_earshot` — a leader and a subordinate 12 tiles apart with a
  wall between do not communicate; 6 tiles with a clear line do.
- `test_report_reaches_leader_next_turn` — a scout's `tik` gives the leader the
  player's position only on the following turn, and it expires after 2.
- `test_killing_the_leader_silences_the_squad` — after the leader dies, underlings
  receive no orders and fall back to uncoordinated behaviour.
- `test_codex_decodes_after_three` — two observations leave the token unknown; the
  third renders the meaning and writes exactly one log line.
- `test_language_skill_bypasses_codex` — `language = 4.5` on the matching tongue
  translates immediately; 3.0 reveals category only; a different tongue reveals
  nothing.
- `test_bark_never_leaks_unseen_player` — a report from a subordinate that cannot
  see the player is rejected (B1).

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

The original spec described a bark as "a creature's mutter" — one mob, one line, a
story clue. The intent was a **combat command channel**: orders down, reports up, a
chain of command, a player who decodes the vocabulary by observation, and a
`language` skill that shortcuts it. That intent was never written down, and the
shipped code implements neither reading (`bark_text` is a display string; the order
queues are built but never consumed). §5 above is its first written specification.
