# Future plan: preset attack types + DM-modified flavor text

Status: backlog / future. Not active. Created 2026-12-24.

## Idea

Monsters should have a preset list of attack types (claws, bite, headbutt, sword, wand, etc.). Each attack type has a base description. The DM then modifies what those attacks are described as, so the text stays on theme for the floor. Playtesters rate the result; their ratings feed back which descriptions work.

The same idea applies to corpse lines: preconfigured lines with modifiable parts, and the DM alters them to fit the floor (e.g., a swamp floor: "the monster falls into swamp ice", "the monster's blood steams in the cold").

Knobs the DM twists can alter the text. Later features build on this: water ruins scrolls, ice makes monsters slide. The LLM does not invent attacks from scratch each level; it edits preset text.

## Why

- Keeps per-attack latency at zero (pool pattern, like corpse lines).
- Gives playtesters a rating knob for DM text quality.
- Lets the DM contribute flavor without inventing mechanics.

## Milestones (future)

- m1: Define attack-type presets and base descriptions (data file).
- m2: DM modifies attack descriptions per floor (pool, opt-in).
- m3: DM modifies corpse lines per floor (already partly done via corpse_lines).
- m4: Playtester rating knob + record ratings.
- m5: Environment effects use the modified text (water ruins scrolls, ice slide).

## Open questions

- How does the d10 roll info get into the text?
- Where do attack types live (monster template, roster, or content db)?
- How to keep mechanical facts (damage, hit/miss) separate from flavor?
