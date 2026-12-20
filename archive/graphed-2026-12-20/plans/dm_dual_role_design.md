# The DM Plays Both Sides — dual-role Dungeon Master

**Status:** concept captured. The levers in §3 exist. The per-floor plan and its
deterministic validator (strategy, tone, local goal) are **built**; the purse, the
crystal economy and the strength gate in §5–§9 are **designed here, not built**.
Companion: [`plans/entity_story_design.md`](entity_story_design.md) (trapped entity,
theme, clues, endgame).
Story layer — the Guardian, why the delver comes alone, the swappable story
module: [`plans/prisoner_guardian_design.md`](prisoner_guardian_design.md).

## 0. The idea

One local-LLM Dungeon Master runs the whole dungeon, and it speaks for two parties
at once:

- **The Prison** — the dungeon itself. It is the thing holding the entity, and it
  does not want a rescuer to reach the bottom.
- **The Prisoner** — the entity at depth 26. It *does* want a player to arrive, but
  only one that can actually beat what guards it. A weak rescuer is just another
  corpse in its memory. So the prisoner wants the player to become **strong**, not
  to have an easy walk.

Both parties are the same model, both have finite resources, and both obey the same
rules. The LLM **proposes**; deterministic code **disposes**. That is the whole
design: a fair-minded DM that plays both sides without cheating for either.

The two parties now have a named source of power: the **Prison** is the Guardian's
denial budget, and the **Prisoner** is what it contains. A siphon moves power from
denial into containment, so the "−1 pressure" cost in §7 is derived from one
guardian ledger rather than set by hand — see
[`plans/prisoner_guardian_design.md`](prisoner_guardian_design.md) §2.

## 1. The stance: it expects you to die

This is the part that makes the rest work, and it is not the usual patron fantasy.

The prisoner is not a quest-giver investing in a champion. It has watched
candidates arrive and die — the memory already persists across runs. Its default
prediction for any new player is **death**, and it is usually right. What it does
with that expectation:

- It **bets small**. Aid is a wager on a long shot, never a plan. No hoarding,
  no saving up for one big rescue.
- It **bet on candidates, not on need**. It is not a healer answering a cry for
  help; it backs the player who keeps descending and keeps killing, because that
  player is the only kind that has ever gotten close.
- It **spends on growth, not safety**. Carrying a weak player to depth 26 just
  moves the corpse one floor down.
- It is **wrong most of the time**, and the memory records that. Mood drifting
  cynical → desperate → hopeful is the entity's own read on the odds, not a
  goodwill meter.

Consequence for the mechanics: the player can never earn enough help to make the
dungeon easy, because the creature giving it does not believe in that outcome. Aid
is a nudge on the odds, priced so that it can never replace the player's own
progress.

## 2. Why the tension is the point

- The prisoner spends on **growth** (a better drop, a rest, a warning), not on
  safety. Carrying a weak player safely to depth 26 produces a death at 26.
- The prison spends on **pressure** (an extra body, an elite, a tighter room) and
  never on instant death.
- The player should feel two intelligences pulling: the walls get meaner, and
  something in them keeps leaving you things.
- **Aid is funded by the player's own risk.** The prisoner cannot conjure help; it
  only gets to spend what it can steal from the prison (§7). That is what stops the
  DM from becoming a difficulty slider with a sad voice.

## 3. What exists today (verified)

| Lever | Where | Current behaviour |
|---|---|---|
| Run theme + mood | `set_run_theme`, `update_mood` (`entity_memory.py`) | LLM sets theme/mood once per run; mood is deterministic by depth: cynical < 0.6, desperate ≥ 0.6, hopeful ≥ 0.85; `hostile` forces `insane_hostile`, `freed` forces `serene` |
| Theme injection | `game.py:393-394`, `build_evolution_prompt:680` | theme/mood go into level prompts and the evolution prompt |
| Clues | `generate_clue_directives:591`, `game.py:533-564` | ≤3 per floor, ≤80 chars; notes become a `?` entity with `is_clue`/`note_text`, murals fill `clue_murals`, barks attach to a mob. Persisted and telemetered — but **nothing reads them back** (see below). |
| Pressure | `game.py:413` → `generate_monster_roster` → `depth_power_band` | `threat_bias = 1 + 0.25·(depth/max_depth)·(1.5 if hostile else 1)` is computed and passed, but it **cannot change anything** (see below). |
| Band caps | `depth_scaling.py:19-33` | bands clamp at `POWER_CAP=40`, `DEFENSE_CAP=30` |
| Difficulty number | removed | The 0.8–1.3 multiplier was never wired and has been removed. `FloorRecord` now records the floor and feeds the next plan as context only; the engine still owns every number. |
| Deterministic difficulty service | `dynamic_difficulty_service.py` | 0.5–2.0 spawn/health/damage/DV/AV/attack modifiers from 50% of player stats; floor-1 spawner/generator accept it (default no-change) |
| Level generation | `_generate_standard_level:387` | one pass per floor entry: theme → `DungeonGenerator.generate_level` (returns `rooms`) → roster → scatter spawns → 10 scattered items → clues → Warden gate at 26 |
| Room handles | `dungeon_generator.py:60` | `rooms` is a list of `(x1, y1, x2, y2, cx, cy)`; `rooms[0]` is the entrance, `rooms[-1]` holds the down stairs |
| Warden | `FINAL_CHALLENGE` | frozen: depth 26, 500 HP, power 30, defense 20; unchanged until killed |
| Run flags | `self.state.flags` (`game.py:521,660,684`) | a `set`; the Warden precedent for "this already happened, don't respawn it" |
| Endgame | `endgame_service.py` | leave → `hostile`; free → `freed`/`serene`; memory persists across runs |

So the *voice* and the *theme* are built. The **economy**, the **crystal events**,
the **per-floor negotiation** and the **"are you strong enough?" question** are not.

### Verified gaps in the levers

Both of the levers a crystal would pay into are inert today. Checked against code,
not assumed:

- **Pressure is a no-op.** `threat_bias` reaches `depth_power_band` only as
  `band_max = min(band_max, int(POWER_CAP * max(1.0, bias)))`. Since `band_max` can
  never exceed `POWER_CAP`, multiplying the cap by anything ≥ 1.0 leaves the clamp
  unchanged. Measured at depths 1/2/5/10/20/26 with bias 1.0, 1.1, 1.375, 1.5 and
  2.5: **identical bands in every case** (e.g. depth 10 is always `P(33, 40) D(16, 22)`).
  `generate_monster_roster`'s prompt never mentions the bias either, and its cache
  key `monsters_{theme}_{depth}` ignores it. `hostile` therefore changes nothing
  about monster strength.
- **Clues are write-only.** `_spawn_clue` creates the entities and attributes, but no
  code path reads `note_text`, `bark_text` or `clue_murals`; `_shown_murals` is
  initialised at `game.py:120` and never consumed. The display loop described in
  `plans/entity_story_design.md:352-366` was never implemented. A note is a `?` on
  the floor that says nothing when you step on it.
- **The band never models this game's player.** `depth_power_band` assumes
  `PLAYER_BASE_POWER = 10`, but the Warrior starts at power 5 and only gains +2 per
  level, so even the floor-2 band (9–17) starts above a fresh character. This is the
  other half of the balance problem `plans/balance_pass_1.md` measured.

Consequence for this design: a crystal that "pays the existing levers" would pay
into two no-ops. Making the levers real is a prerequisite, not a nice-to-have — and
it is cheap (a display hook, and a bias that raises the *floor* or the band before
the cap bites).

## 4. What's missing

1. No budget. Clues are capped per floor but never cost anything, so the prisoner
   can keep helping forever and the prison never wins the argument.
2. No income. Even a budget would be handed out by formula — free help in a
   costume — unless something in the dungeon actually funds it.
3. No per-floor decision. `hostile` is a binary that only raises `threat_bias`;
   nothing deliberately eases a struggling player.
4. No strength gate. Nothing compares the player's condition to the Warden's fixed
   stats, so the entity cannot distinguish "climbing well" from "arriving to die".
   (The story now gives this a motive: the Prisoner's only way out is a delver who
   can kill the Guardian, so "not yet strong enough" is its own fear.)
5. No validator. The LLM's difficulty output is prose, not a checked plan.
6. No trade-off. Aid can't be spent on `safety` vs `growth`, so the "temper vs
   carry" tension doesn't exist in the mechanics.
7. Two levers are inert. Pressure is a no-op and clues are never displayed, so the
   crystal's payoff has nowhere to land until they are repaired.

## 5. Rules (the contract)

| # | Rule |
|---|---|
| R1 | The DM never writes player `hp`, stats, position, inventory, XP, or flags. It writes **generation inputs and display text** only. |
| R2 | The final challenge is immutable and only the player's own combat can end it. No DM-triggered win, no Warden softening. |
| R3 | Pressure is bounded: bands stay inside `POWER_CAP`/`DEFENSE_CAP`, `threat_bias ≤ 1.5`, and no floor may exceed the solvable limit in R5. |
| R4 | Aid is paid for. Every clue, item, rest or eased spawn subtracts from a finite purse (§6). No free help. |
| R5 | **Solvable floor:** a generated floor must be beatable at the player's current effective power — at most 3 simultaneous melee-capable monsters near the entrance, no elite above the depth band. |
| R6 | One plan per floor, applied before generation, recorded in telemetry and clamped by a deterministic validator. |
| R7 | The DM does not touch the dice, the RNG seed, or the player's input. It shapes the board, not the rolls. |
| R8 | If the LLM is unavailable, malformed, or violates R1–R7, the plan becomes **no change**. Silence is always legal. |
| R9 | **Crystals are budget, never stats.** Siphoning changes the purse, never the Warden's `hp`/`power`/`defense`, and never the player's. A player who takes every crystal must still win the same fight. |

## 6. The two purses

Both parties get points per floor; neither can bank indefinitely.

```
aid_points      = 2
                + 2 if pending_siphon > 0                      # §7, max 1 crystal/floor
                + 1 if player.power < depth band midpoint      # it bets on a desperate candidate
                + 1 if mood == hopeful
                - 1 if mood in (cynical, insane_hostile)
  clamp to [0, 4]; unspent does not carry over (no hoarding a rescue)

pressure_points = 2
                + 1 if player above band midpoint              # the prison respects a threat
                + 1 if hostile
                - 1 if pending_siphon > 0                      # it paid to defend that crystal
  clamp to [0, 4]; may not exceed the R5 limit
```

Spends (cost in points):

| Party | Spend | Cost | Effect |
|---|---|---|---|
| Prisoner | clue | 1 | note/mural/bark, existing channel |
| Prisoner | healing draught | 2 | one extra potion seeded on the floor |
| Prisoner | temper | 3 | +1 item rarity tier on one drop (growth, not safety) |
| Prisoner | rest | 4 | one shrine tile: heals 30% once |
| Prison | extra body | 1 | +1 spawn from the current roster |
| Prison | elite promotion | 2 | one spawn promoted one tier, still inside band |
| Prison | tighten | 3 | +10% monster HP on this floor |

The prisoner prefers `temper` and `rest`; the prison prefers `elite promotion`.
That preference is what makes the two voices feel different even when both are
"helping the floor happen".

**The hard ceiling is structural, not a number to tune.** No spend above 4 points
exists, so the largest single gift is one once-per-floor rest. Aid arrives only
*before* generation (R6), so it can never save a player mid-fight. Nothing on the
list grants power, a level, or a weapon above the depth band. Three independent
reasons a player cannot be carried through: the purse is small, the timing is
wrong, and the goods are modest.

## 7. Siphon crystals — where the purse comes from

The dungeon's power is the prison's. The prisoner cannot conjure help; it can only
**steal from the thing holding it**. A siphon crystal is a chunk of that reserve,
locked in a monster den, and taking it is the player's side of the bargain.

**The node.** At most one per floor, and not on every floor — default: depths
3, 6, 9, 12, 15, 18, 21, 24 (eight per run). Placed in the room whose centre is
farthest from the player's start, excluding the stair room. Two or three guards
from the current roster, one at the highest tier the band allows; the crystal sits
at the room centre and does not itself block. The tile is visible (`*`, cool
colour), so the den is readable from the doorway. Ambush is bad faith; a telegraphed
risk is a choice.

**The claim.** Kill or slip past the guards, then walk onto the crystal. It is not
an inventory item and cannot be carried, sold or dropped: touching it sets
`siphoned_depths.add(depth)` and `pending_siphon += 1`, emits telemetry, and plays
one line of the entity's voice. The player never sees a number.

**The payout.** A floor's plan is built *before* the floor exists, so a crystal
claimed on floor N can only be spent on floor N+1. Narratively that is free
("something is waiting for you below that wasn't there before"); mechanically it
forbids a mid-floor rescue. The next plan consumes `pending_siphon` — paid once,
even if that plan fails validation.

**The price.** Taking a crystal costs the prison a pressure point on the next floor
and it remembers: the floor after a siphon is one notch *less* aggressive, because
the guards were the pressure it had already bought. This is the whole point of
making it a transfer rather than a bonus — one object, two ledgers, a rivalry
instead of a shop.

**Why it stays bounded.** One crystal per floor; a `siphoned_depths` ledger (the
same trick as the Warden's `save_flag`) means a re-climb cannot mint a second one —
which matters because `use_stairs_up` regenerates the floor. And the purse clamps
at 4 regardless, so a siphon buys the *frequency* of help, never its size.

**Why it doesn't spiral.** Dens are the fight a weak player cannot win, so a
desperate player skips them and loses only the bonus, not the safety net (base 2
plus the under-band point remain). Meanwhile the guards scale with the player: an
under-band player finds two minions, an over-band player finds the elite. The
prison pays for that defence in advance and R5 caps it, so the den is never
out-of-band. The reward is help, not healing, so taking a den at 30% HP still has
to survive the floor it was taken on.

**The class, not the object.** A crystal is one instance of a **purse event**: any
world object that, when claimed, moves a point between the ledgers. Others that fit
without new machinery: a dead candidate's pack (+1 clue only — the prisoner's last
failure, cheap and sad), a sealed ward the player can break to *hand the prison* a
pressure point, a shrine the entity cannot reach. Build one, name the class, leave
the rest for later.

## 8. Per-floor loop

1. **Read the condition** — hp%, consumables, power/defense vs `depth_power_band`,
   depth, deaths this run, close calls, `pending_siphon`, memory summary.
2. **One LLM call** returning JSON:
   `{"prisoner": {"intent": "...", "spends": ["temper", "clue"]},
     "prison": {"intent": "...", "spends": ["tighten"]}, "narration": "..."}`
   One call, both voices — not two agents.
3. **Validate deterministically** — whitelist the spends, subtract from the purses,
   clamp bands, enforce R5 and R9, reject anything naming player stats/flags (R1),
   consume `pending_siphon`.
4. **Apply** during `_generate_standard_level` (roster band, spawn count, loot bias,
   seeded item, shrine, clues). The crystal node is placed here too, and its guards
   count against the floor's spawn budget.
5. **Record** telemetry (`plan`, `aid_spent`, `pressure`, `gate`, `siphoned`) and
   fold the floor into `EntityMemory`.
6. **Fall back** to the no-change plan on any failure.

The LLM is doing what it is good at — reading a messy situation and choosing a
*qualitative* move — and Python is doing what it is good at — arithmetic, caps and
refusals.

## 9. The strength gate

The prisoner's real question is not "is the player alive?" but "can the player win?"

```
effective_power = player.power + equipment.damage_bonus + to_hit_bonus + level
ready_for_warden = effective_power >= 24 and player.max_hp >= 45 and armor_value >= 4
```

Checked on entry to each floor from depth 20:

- **Under the gate, budget > 0** → spend on `temper`/`rest`, and one clue says so in
  the entity's voice ("the thing below does not tire").
- **Under the gate at depth 25, with ≥3 crystals siphoned this run** → offer a
  **trial** (an optional arena room worth a guaranteed rare item). This is the
  prisoner's one big bet, and it is unlocked by a history of risk, not by a purse
  balance — it is the only moment the entity stops expecting the player to die.
  The player may always walk past it; the entity can warn, never gate.
- **At or over the gate** → the prison gets the +1 pressure point for respecting a
  real threat.

This is the mechanical form of "I need you strong enough to beat me".

## 10. What the player sees

Clues, mood, floor texture, and a crystal in a guarded room — never a number that
reveals the machinery:

- the same floor can be easy with a helpful note and hard with an extra guard;
- a hostile entity's floors are tighter and its clues turn bitter;
- a freed entity's floors go quiet and stop offering things;
- a floor after a siphon is slightly calmer, and the entity sounds pleased with
  itself for about one line.

## 11. Implementation map (when we build it)

| Piece | File | Note |
|---|---|---|
| **lever repair (prerequisite)** | `game.py` + `depth_scaling.py` | render notes on step, murals when adjacent, barks on sight; make `threat_bias` move the band ceiling at depths where `char_power < POWER_CAP` |
| `FloorPlan`, `Spend`, `Purse` | `src/domain/value_objects/floor_plan.py` | pure dataclasses, no I/O |
| `DMFloorDirector` | `src/domain/services/dm_floor_director.py` | build prompt, call agent, validate, return `FloorPlan` |
| validator | same file | whitelist + arithmetic + R5/R9 check; unit-testable without the LLM |
| crystal node | `game.py` `_generate_standard_level` + `_place_siphon_den` | room choice from `rooms`, guards via `_spawn_monster_near`, tile via `Entity(blocks=False)` |
| claim | `Game.pickup_item` | branch on `is_crystal` before the inventory path: set `state.flags`-style ledger, `pending_siphon += 1` |
| ledger | `GameState` | `siphoned_depths: set[int]`, `pending_siphon: int`; default empty/zero, so old saves load |
| wiring | `game.py` `_generate_standard_level` | plan before `generate_monster_roster`, apply to roster/loot/clues |
| telemetry | `entity_story_telemetry.py` | `floor_plan`, `aid_spent`, `pressure_applied`, `gate_warning`, `crystal_claimed` |
| tests | `tests/test_dm_floor_director.py`, `tests/test_siphon_crystal.py` | see §12 |

## 12. Tests

- validator rejects an unknown spend and returns the no-change plan
- purse never goes negative; unspent points do not carry over
- hostile mood cannot exceed `threat_bias` 1.5 or the band caps
- floor with 4 melee monsters adjacent to the entrance is rejected (R5)
- LLM failure / malformed JSON / spend of `"set_player_hp"` → no change (R1, R8)
- gate warning is deterministic at 23 vs 24 effective power
- Warden stats are byte-identical before and after any plan, and after every crystal
  in a run (R9)
- crystal pays exactly one plan and `pending_siphon` is consumed even when that plan
  fails validation
- re-climbing a floor yields no second crystal (`siphoned_depths`)
- purse clamps at 4 with a siphon; pressure never drops below 0
- a run that skips every den still gets base aid every floor
- an under-band player's den has ≤3 guards and none above the band
- `threat_bias` 1.0 vs 1.5 produce different band ceilings at a depth where
  `char_power < POWER_CAP` (they are identical today)
- a note is readable when stepped on, a mural when adjacent, a bark when its mob is
  in FOV (none of these display today)

## 13. Non-goals

- No second LLM, no remote model, no per-monster DM calls.
- No difficulty fudging in combat (no hidden roll adjustment).
- No DM-driven death or resurrection.
- No player-visible currency, price list or purse meter.
- No replacement of `DynamicDifficultyService`; the director feeds it, not the
  reverse.

## 14. Open questions

1. Should aid bank across floors for one big rescue at 25, or stay per-floor?
   (Design leans per-floor: hoarding makes the mid-game flat, and the prisoner
   does not believe in a big rescue.)
2. Is the target "player reaches 26 at all" or "player reaches 26 ready"? The gate
   assumes the latter — that is what makes the prisoner's help feel conditional.
3. Should the prison ever *help* (a trap that blocks a monster) to protect its
   prison from a player who is clearly too strong? That would be a third voice.
4. Can the crystal be taken without the fight — a sleeping guard, a bribe, a
   consumable — or is commitment the point? (Design leans: one den per floor may
   offer a shortcut, but never all of them.)
5. Does the prisoner's memory record *how* candidates died (depth, cause), so it
   can size the next bet by "my last three died at 7"? That is the strongest use of
   cross-run memory, and it makes "it expects you to die" measurable.
