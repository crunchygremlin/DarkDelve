# Task: Fix CRITICAL combat crash - to_hit_bonus is str

## Symptom
Game crashes at turn 280 during player attack on Bone Walker:
  TypeError: unsupported operand type(s) for +: 'int' and 'str'
  at darkdelve.py:1028  atk_total = d10 + reflex_atk + base + attacker.to_hit_bonus

## Classification
CRITICAL - game-breaking crash in combat system.

## Root-cause hypothesis (from Orchestrator pre-analysis)
- attacker.to_hit_bonus (player) is a property (darkdelve.py:817) returning
  inventory.get_to_hit_bonus() (darkdelve.py:659) -> weapon.to_hit_bonus.
- Weapon.to_hit_bonus is set from item_data.get("to_hit", 0) (darkdelve.py:1407)
  during LLM-generated/cached content creation. No int coercion is applied.
- Item is a dataclass (darkdelve.py:459) with to_hit_bonus: int = 0 but dataclasses
  do NOT enforce types at runtime, so a string from JSON/LLM content passes through.
- Same risk for damage_bonus, defense_bonus, weight, value (all item_data.get without coercion).

## Goal
Ensure all numeric Item fields (to_hit_bonus, damage_bonus, defense_bonus, weight, value,
effect_strength, encumbrance) are coerced to int on creation, so combat math never receives a str.

## Workflow (per user bug-fix instruction)
Orchestrator -> Play Tester (root cause) -> Orchestrator -> Debugger (fix) -> Orchestrator -> Play Tester (verify)
