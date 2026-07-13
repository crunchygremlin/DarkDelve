# Task: Fix regression - inventory use (U) and drop (D) not working

## Symptom (user report)
After commit 0bd96f1, inventory "use" and "drop" no longer function.
Pressing U (use) or D (drop) in the inventory screen has no effect.

## Classification
Bug regression (CRITICAL for playability, localized to one method).

## Root Cause (Orchestrator pre-analysis - CONFIRMED via indentation read)
In Game.show_inventory() at darkdelve.py:3461, the key handlers for
DROP (D) and USE (U) are MIS-INDENTED. They are nested INSIDE the
`if self.player and self.player.inventory:` block, which is itself inside the
`elif event.sym in (RETURN, KP_ENTER):` branch (darkdelve.py:3481).

  elif event.sym in (RETURN, KP_ENTER):        # 3481 (20 spaces)
      if self.player and self.player.inventory:   # 3482 (24 spaces)
          ... equip/unequip ...
      elif event.sym == D:                        # 3492 (24 spaces - WRONG)
          # drop ...
      elif event.sym == U:                        # 3509 (24 spaces - WRONG)
          # use ...

Because D/U are elifs of the `if self.player...` (not siblings of the
event.sym elif chain), they are UNREACHABLE:
- Pressing D/U: outer `elif event.sym in (RETURN, KP_ENTER)` is False -> whole block skipped.
- Pressing RETURN: enters block, runs `if self.player...`; nested elifs only eval if that `if` is False (never, since event.sym is RETURN).

FIX: dedent the D and U blocks by 4 spaces so they align (20 spaces) with
the other `elif event.sym == ...` branches (UP/DOWN/RETURN).

## Note on origin
This indentation bug was NOT introduced by the _coerce_int change (that only
touched Item construction). It was present in the pre-existing uncommitted
darkdelve.py diff that commit 0bd96f1 included. The prior Play Tester only
verified combat coercion, so inventory use/drop were never exercised.

## Workflow (per user bug-fix instruction)
Orchestrator -> Play Tester (root cause/confirm) -> Orchestrator -> Debugger (fix + test) -> Orchestrator -> Play Tester (verify)
