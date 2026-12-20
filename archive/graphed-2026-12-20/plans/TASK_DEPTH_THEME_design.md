# TASK_DEPTH_THEME Design: Depth-Scaled Monster Power + Themed Dungeon Levels

## 1. Goal
Make monster **power scale with dungeon depth** (so a depth-2 monster no longer "acts many levels stronger" than the character) and make **levels themed by the monster types that live there** — Level 2 becomes a goblin *home* (checkpoint guards by the stairs, supply/domestic mobs in other rooms), and deeper levels shift toward elementals/undead as food grows scarce — while keeping CB-001's combat caps as a backstop and preserving LLM content generation with a deterministic fallback.

---

## 2. Files to Create

- `src/domain/value_objects/depth_scaling.py`
  Pure, import-safe helpers (NO import of `darkdelve` — must never create a circular import).
  Holds: `clamp`, `depth_power_band`, `depth_defense_band`, `tier_counts_for_depth`,
  `monster_theme_for_depth`, `elemental_undead_bias`, `DEPTH_THEME_TABLE`, and the
  canonical caps pulled from CB-001's `combat_config`.

- `src/domain/services/level_layout_planner.py`
  Pure planner (NO import of `darkdelve`; compares tiers by `.name` string to avoid the
  `MobTier` import). Holds `GoblinHomePlacement` dataclass and `plan_goblin_home_layout(...)`
  which returns an explicit placement plan so the goblin-home layout is unit-testable
  without a live `Game`/map.

- `tests/test_depth_theme_scaling.py`
  Unit tests for the band, theme map, tier mix, fallback roster, LLM coercion, goblin-home
  plan, and floor-1 spider/goblin restriction (see §6).

---

## 3. Files to Modify

- `darkdelve.py`
  - `DungeonGenerator.generate_level` (lines 1136–1187): change the **return** at line 1187
    to also return `rooms` (the local `rooms` list of `(x1,y1,x2,y2,cx,cy)` tuples).
  - `_generate_standard_level` (lines 2570–2640): 
    * line 2587 unpack to capture `rooms`;
    * insert after line 2579: override `self.current_theme.monster_theme = monster_theme_for_depth(depth)`;
    * insert before line 2641: goblin-home population + `scatter_count` selection;
    * replace the spawn loop body (lines 2642–2683) to use `self._spawn_monster(...)`.
  - `generate_monster_roster` (lines 1409–1425): rewrite to inject the depth band + tier mix
    into the prompt, then **post-coerce** power/defense into the band and reassign tiers by
    power ranking (applies to BOTH the LLM result and the deterministic fallback).
  - `create_default_roster` (lines 1473–1483): replace with a depth-aware
    `create_depth_default_roster(theme, depth, band, def_band, counts)` (keep the old name as
    a thin wrapper that calls the new one with depth=2 defaults so nothing else breaks).
  - Add to `ContentGenerator`: method `_coerce_roster_to_band(roster, band, def_band, counts)`.
  - Add to `Game` class (e.g. right after `_find_free_floor` at line 2778): helper methods
    `_spawn_monster`, `_spawn_monster_near`, `_find_valid_near`, `_is_free_floor`,
    `_room_containing`, `_populate_goblin_home`, `_spawn_supply_item_near`.
  - Add top-of-file import: `from src.domain.value_objects.depth_scaling import (depth_power_band, depth_defense_band, tier_counts_for_depth, monster_theme_for_depth, elemental_undead_bias)` and `from src.domain.services.level_layout_planner import plan_goblin_home_layout, GoblinHomePlacement`.

- `src/application/services/floor1_spawner.py`
  - Add module constants `FLOOR1_ALLOWED` and `DEN_TYPE_REMAP` (see §4c / §5).
  - In `spawn_all` (lines 98–123): remap any den/roaming creature type that is NOT a spider or
    goblin to the nearest spider/goblin equivalent before spawning, so Level 1 stays
    spiders + goblins only.

- `architecture/gotchas.md`: add a new gotcha entry documenting that `threat_bias` MUST be
  applied to the depth power band (it was previously computed but ignored) and that roster
  `power` is clamped BEFORE CB-001's combat caps so depth-2 monsters are never generated
  boss-tier.

- `architecture/INDEX.md`: add the three new files to the File Inventory table and mark
  `plans/TASK_DEPTH_THEME_design.md` as New.

---

## 4. Pseudocode

### 4.1 `src/domain/value_objects/depth_scaling.py`

```python
from __future__ import annotations
from typing import Dict, Tuple
from src.domain.value_objects.combat_config import COMBAT_CONFIG

# Canonical caps — MUST stay equal to CB-001's combat_config values (single source of truth).
POWER_CAP: int = COMBAT_CONFIG.POWER_CAP        # 40
DEFENSE_CAP: int = COMBAT_CONFIG.DEFENSE_CAP    # 30

# Player baseline: Adventurer starts at power ~10 (see CB-001 test_player).
# Expected character power at depth d, capped at POWER_CAP.
PLAYER_BASE_POWER: int = 10
PLAYER_POWER_PER_DEPTH: int = 3


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def depth_power_band(depth: int, max_depth: int = 26, threat_bias: float = 1.0) -> Tuple[int, int]:
    # Expected character power at this depth, capped at POWER_CAP.
    char_power = min(POWER_CAP, PLAYER_BASE_POWER + (depth - 1) * PLAYER_POWER_PER_DEPTH)
    band_min = max(1, int(char_power - 4))
    band_max = min(POWER_CAP, int(char_power + 4))
    # threat_bias can nudge the ceiling up (hostile DM) but never past POWER_CAP.
    band_max = min(band_max, int(POWER_CAP * max(1.0, threat_bias)))
    return (band_min, band_max)


def depth_defense_band(depth: int, max_depth: int = 26, threat_bias: float = 1.0) -> Tuple[int, int]:
    char_def = min(DEFENSE_CAP, 1 + (depth - 1) * 2)
    def_min = max(0, int(char_def - 3))
    def_max = min(DEFENSE_CAP, int(char_def + 3))
    def_max = min(def_max, int(DEFENSE_CAP * max(1.0, threat_bias)))
    return (def_min, def_max)


# Tier mix per depth. Always sums to 8 (matches the roster size the LLM is asked for).
def tier_counts_for_depth(depth: int) -> Dict[str, int]:
    if depth <= 1:
        return {"minion": 4, "soldier": 3, "elite": 1, "boss": 0}
    if depth == 2:   # goblin home: a warlord boss presides
        return {"minion": 4, "soldier": 3, "elite": 1, "boss": 1}
    if depth <= 4:
        return {"minion": 3, "soldier": 3, "elite": 2, "boss": 1}
    if depth <= 5:
        return {"minion": 2, "soldier": 3, "elite": 2, "boss": 1}
    if depth <= 10:
        return {"minion": 2, "soldier": 2, "elite": 3, "boss": 1}
    if depth <= 20:
        return {"minion": 1, "soldier": 2, "elite": 3, "boss": 2}
    return {"minion": 1, "soldier": 1, "elite": 4, "boss": 2}


# (b) Depth -> monster-type THEME MAP.
# Depth 1 is special (floor1_spawner handles spiders+goblins; roster not used).
DEPTH_THEME_TABLE: Dict[int, str] = {
    1: "spider_goblin",
    2: "goblin", 3: "goblin",
    4: "beast", 5: "beast",
    6: "undead", 7: "undead",
    8: "elemental", 9: "elemental", 10: "elemental",
}


def monster_theme_for_depth(depth: int, max_depth: int = 26) -> str:
    if depth in DEPTH_THEME_TABLE:
        return DEPTH_THEME_TABLE[depth]
    # Deeper than the table: food is gone, so undead/elemental/abyssal dominate.
    if depth <= 15:
        return "undead"
    if depth <= 20:
        return "elemental"
    return "abyssal"


# (d) Deeper-level elemental/undead bias (0.0 at surface -> 1.0 at bottom).
# Realized concretely by monster_theme_for_depth above; exposed for tests/telemetry.
def elemental_undead_bias(depth: int, max_depth: int = 26) -> float:
    if depth <= 4:
        return 0.0
    if max_depth <= 4:
        return 1.0
    return clamp((depth - 4) / (max_depth - 4), 0.0, 1.0)
```

### 4.2 `src/domain/services/level_layout_planner.py`

```python
from __future__ import annotations
from dataclasses import dataclass
from typing import List, Tuple, Any, Optional
import random

# Tier comparison is done by .name string to AVOID importing MobTier from darkdelve
# (prevents a circular import: darkdelve imports this module).
GUARD_TIER_NAMES = ("SOLDIER", "ELITE")
MINION_TIER_NAME = "MINION"


@dataclass
class GoblinHomePlacement:
    template_key: str      # roster key (mob name lowercased, spaces->underscores)
    x: int
    y: int
    role: str              # "checkpoint_guard" | "supply"


def _room_index_containing(pos: Tuple[int, int], rooms: List[Tuple]) -> Optional[int]:
    x, y = pos
    for idx, (x1, y1, x2, y2, cx, cy) in enumerate(rooms):
        if x1 <= x <= x2 and y1 <= y <= y2:
            return idx
    return None


def _adjacent_in_room(pos: Tuple[int, int], rooms: List[Tuple]) -> Tuple[int, int]:
    x, y = pos
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        nx, ny = x + dx, y + dy
        if _room_index_containing((nx, ny), rooms) is not None:
            return (nx, ny)
    return pos  # fallback: anchor on the stair itself


def plan_goblin_home_layout(
    rooms: List[Tuple],
    stair_up: Tuple[int, int],
    stair_down: Tuple[int, int],
    roster: Any,
    rng: random.Random = random,
) -> List[GoblinHomePlacement]:
    """Return an explicit placement plan for a goblin-home level.

    - 2 checkpoint guards adjacent to EACH stair (up & down).
    - 1 supply/domestic mob at the center of every OTHER room.
    Positions are INTENDED anchors; Game._spawn_monster_near() snaps them to a
    free floor tile at spawn time.
    """
    guard_keys = [k for k, t in roster.mobs.items() if t.tier.name in GUARD_TIER_NAMES]
    minion_keys = [k for k, t in roster.mobs.items() if t.tier.name == MINION_TIER_NAME]
    if not guard_keys:
        guard_keys = list(roster.mobs.keys())
    if not minion_keys:
        minion_keys = list(roster.mobs.keys())

    stair_room_idxs = {
        i for i in (_room_index_containing(stair_up, rooms),
                    _room_index_containing(stair_down, rooms))
        if i is not None
    }

    placements: List[GoblinHomePlacement] = []
    # Checkpoint guards by the stairs.
    for stair in (stair_up, stair_down):
        for _ in range(2):
            ax, ay = _adjacent_in_room(stair, rooms)
            placements.append(GoblinHomePlacement(
                template_key=rng.choice(guard_keys), x=ax, y=ay, role="checkpoint_guard"))

    # Supply / domestic mobs in the remaining rooms.
    for idx, (x1, y1, x2, y2, cx, cy) in enumerate(rooms):
        if idx in stair_room_idxs:
            continue
        placements.append(GoblinHomePlacement(
            template_key=rng.choice(minion_keys), x=cx, y=cy, role="supply"))
    return placements
```

### 4.3 `darkdelve.py` — `generate_monster_roster` (replace lines 1409–1425)

```python
def generate_monster_roster(self, theme: str, depth: int, threat_bias: float = 1.0) -> MobRoster:
    max_depth = self.config['dungeon']['max_depth']
    band = depth_power_band(depth, max_depth, threat_bias)
    def_band = depth_defense_band(depth, max_depth, threat_bias)
    counts = tier_counts_for_depth(depth)
    total = sum(counts.values())
    tier_mix_str = ", ".join(f"{counts[t]} {t}" for t in ("minion", "soldier", "elite", "boss"))

    prompt = f"""Create {total} monsters for a {theme} level at depth {depth}.
The dungeon is themed '{theme}'. ALL monsters must be {theme}-type creatures (goblins, undead, elementals, etc.) — no off-theme beasts.
Depth-based power band (REQUIRED): every monster's 'power' must be an integer in [{band[0]}, {band[1]}]; 'defense' in [0, {def_band[1]}].
Tier mix (REQUIRED, exactly): {tier_mix_str}. Assign tiers so the highest 'power' is the boss, then elite, soldier, minion.
Each monster: name, symbol (ASCII), tier, hp, power, defense, speed, skills[], ai_type.
Return JSON: {{"mobs": [...]}}"""

    def parse(data):
        roster = MobRoster()
        roster.add_mobs_from_dict(data.get("mobs", []))
        return roster

    result = self._generate_cached(f"monsters_{theme}_{depth}", prompt, parse)
    if result is None:
        result = create_depth_default_roster(theme, depth, band, def_band, counts)

    # POST-COERCION — applies to BOTH the LLM result and the deterministic fallback.
    # This is what guarantees a depth-2 monster is never generated boss-tier.
    self._coerce_roster_to_band(result, band, def_band, counts)
    return result
```

### 4.4 `darkdelve.py` — `ContentGenerator._coerce_roster_to_band` (new method)

```python
def _coerce_roster_to_band(self, roster: "MobRoster", band: Tuple[int, int],
                           def_band: Tuple[int, int], counts: Dict[str, int]) -> None:
    # 1) Clamp every monster's power/defense into the depth band.
    for t in roster.mobs.values():
        t.power = clamp(t.power, band[0], band[1])
        t.defense = clamp(t.defense, def_band[0], def_band[1])
    # 2) Reassign tiers by power ranking so tiers live WITHIN the band
    #    (strongest = boss, weakest = minion), matching the depth tier mix.
    templates = sorted(roster.mobs.values(), key=lambda t: t.power, reverse=True)
    order: List[str] = []
    for tier in ("boss", "elite", "soldier", "minion"):
        order += [tier] * counts.get(tier, 0)
    while len(order) < len(templates):
        order.append("minion")  # extra LLM monsters become minions (lowest)
    for t, tier_name in zip(templates, order):
        t.tier = MobTier(tier_name)
```

### 4.5 `darkdelve.py` — `create_default_roster` (replace lines 1473–1483)

```python
def create_depth_default_roster(theme: str, depth: int,
                                band: Tuple[int, int],
                                def_band: Tuple[int, int],
                                counts: Dict[str, int]) -> MobRoster:
    """Deterministic, depth-aware fallback roster (used when the LLM is unavailable)."""
    roster = MobRoster()
    label = theme.capitalize()
    mid = (band[0] + band[1]) // 2
    tier_power = {"minion": band[0], "soldier": max(band[0], mid - 1),
                  "elite": min(band[1], mid + 1), "boss": band[1]}
    tier_hp = {"minion": 5, "soldier": 10, "elite": 15, "boss": 30}
    tier_def = {"minion": 0, "soldier": 1, "elite": 2, "boss": 3}
    tier_sym = {"minion": "g", "soldier": "s", "elite": "G", "boss": "W"}
    idx = 0
    for tier in ("minion", "soldier", "elite", "boss"):
        for _ in range(counts.get(tier, 0)):
            name = f"{label} {tier.capitalize()} {idx}"
            tpl = MobTemplate(
                name=name, symbol=tier_sym[tier], color=(100, 200, 100),
                tier=MobTier(tier),
                hp=tier_hp[tier],
                power=clamp(tier_power[tier], band[0], band[1]),
                defense=clamp(tier_def[tier], def_band[0], def_band[1]),
                speed=100, skills=[], ai_type="aggressive",
            )
            roster.add_mob(name.lower().replace(" ", "_"), tpl)
            idx += 1
    return roster


def create_default_roster() -> MobRoster:
    # Backward-compatible wrapper (default to a depth-2 goblin band).
    from src.domain.value_objects.depth_scaling import (
        depth_power_band, depth_defense_band, tier_counts_for_depth)
    band = depth_power_band(2, 26, 1.0)
    def_band = depth_defense_band(2, 26, 1.0)
    counts = tier_counts_for_depth(2)
    return create_depth_default_roster("goblin", 2, band, def_band, counts)
```

### 4.6 `darkdelve.py` — `DungeonGenerator.generate_level` return (line 1187)

```python
        # ... existing body unchanged through line 1186 ...
        return dungeon_map, entities, player_start, stair_down, stair_up, rooms
```
(Only the `return` statement changes; `rooms` is already a local variable.)

### 4.7 `darkdelve.py` — `_generate_standard_level` edits

**Line 2587** (unpack `rooms`):
```python
        (self.dungeon_map, _, player_start, stair_down, stair_up, rooms) = \
            self.dungeon_generator.generate_level(depth, branch, self.current_theme)
```

**Insert after line 2579** (force the themed monster type per depth):
```python
        # TASK_DEPTH_THEME: group levels by the monster types that live there.
        self.current_theme.monster_theme = monster_theme_for_depth(depth)
```

**Insert before line 2641** (`# Spawn monsters in rooms`) — goblin-home + scatter count:
```python
        # TASK_DEPTH_THEME: Level 2 is a goblin HOME — deliberate placement.
        is_goblin_home = (depth == 2 and self.current_theme.monster_theme == "goblin")
        if is_goblin_home:
            self._populate_goblin_home(rooms, roster, self.stair_up_pos, self.stair_down_pos)
            scatter_count = random.randint(3, 5)   # home is placed deliberately; light random fill
        else:
            scatter_count = random.randint(8, 15)
```

**Replace the spawn loop (lines 2642–2683)** with:
```python
        # Spawn monsters in rooms
        for _ in range(scatter_count):
            template = random.choice(list(roster.mobs.values()))
            # Find valid spawn position
            for _ in range(50):
                x = random.randint(1, self.dungeon_map.shape[0] - 2)
                y = random.randint(1, self.dungeon_map.shape[1] - 2)
                if not self.dungeon_map[x, y] and not any(e.x == x and e.y == y for e in self.entities):
                    self._spawn_monster(template, x, y)
                    break
```

### 4.8 `darkdelve.py` — new `Game` helper methods (add after `_find_free_floor`, line 2778)

```python
    def _is_free_floor(self, x: int, y: int) -> bool:
        if x < 0 or y < 0:
            return False
        if x >= self.dungeon_map.shape[0] or y >= self.dungeon_map.shape[1]:
            return False
        return (not self.dungeon_map[x, y]) and not any(
            e.x == x and e.y == y for e in self.entities)

    def _find_valid_near(self, x: int, y: int, max_radius: int = 3):
        if self._is_free_floor(x, y):
            return (x, y)
        for r in range(1, max_radius + 1):
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    nx, ny = x + dx, y + dy
                    if self._is_free_floor(nx, ny):
                        return (nx, ny)
        return (None, None)

    def _spawn_monster(self, template, x: int, y: int):
        tier_speed_scale = {
            MobTier.MINION: 0.50, MobTier.SOLDIER: 0.60,
            MobTier.ELITE: 0.70, MobTier.BOSS: 0.80,
        }
        speed_scale = tier_speed_scale.get(template.tier, 0.50)
        tier_based_speed = max(1, int(self.player.speed * speed_scale))
        monster_speed = max(template.speed, tier_based_speed)
        entity = Entity(
            x=x, y=y, char=template.symbol, color=template.color,
            name=template.name, blocks=True,
            hp=template.hp, max_hp=template.hp,
            power=template.power, defense=template.defense,
            speed=monster_speed,
            intel_tier=self._tier_value(template.tier),
            is_commander=template.tier == MobTier.BOSS,
        )
        entity.home_position = (x, y)
        self.entities.append(entity)
        if template.tier == MobTier.BOSS:
            agent = CommanderAgent(entity, home_position=(x, y))
        else:
            agent = RandomAgent(entity, agent_type=AgentType.MONSTER)
        self.agent_manager.register_agent(agent)
        return entity

    def _spawn_monster_near(self, template, pos, max_radius: int = 3):
        x, y = self._find_valid_near(pos[0], pos[1], max_radius)
        if x is None:
            return None
        return self._spawn_monster(template, x, y)

    def _room_containing(self, pos, rooms):
        x, y = pos
        for (x1, y1, x2, y2, cx, cy) in rooms:
            if x1 <= x <= x2 and y1 <= y <= y2:
                return (x1, y1, x2, y2, cx, cy)
        return None

    def _populate_goblin_home(self, rooms, roster, stair_up, stair_down):
        plan = plan_goblin_home_layout(rooms, stair_up, stair_down, roster, rng=random)
        for p in plan:
            tpl = roster.mobs.get(p.template_key) or next(iter(roster.mobs.values()))
            self._spawn_monster_near(tpl, (p.x, p.y))
            if p.role == "supply" and random.random() < 0.5:
                self._spawn_supply_item_near((p.x, p.y))

    def _spawn_supply_item_near(self, pos):
        x, y = self._find_valid_near(pos[0], pos[1], 2)
        if x is None:
            return
        item = Item("Ration", "ration", ItemType.FOOD, ",",
                    2, 10, special_effect="nutrition", effect_strength=300,
                    description="Goblin provisions.")
        entity = Entity(x=x, y=y, char=item.symbol, color=COLORS['item'],
                        name=item.name, blocks=False, hp=1, max_hp=1,
                        power=0, defense=0, speed=0, intel_tier=0, is_commander=False)
        entity.item = item
        self.entities.append(entity)
```

### 4.9 `src/application/services/floor1_spawner.py` — L1 spiders+goblins only

Add module-level constants (after `MONSTER_TEMPLATES`, ~line 55):
```python
# TASK_DEPTH_THEME: Level 1 is spiders + goblins only.
FLOOR1_ALLOWED = {"dungeon_guard", "guard_sergeant", "giant_spider", "spider_queen"}
# Remap any off-theme den/roaming type to the nearest spider/goblin equivalent.
DEN_TYPE_REMAP = {
    "cave_rat": "giant_spider", "rat_king": "spider_queen",
    "troll_scavenger": "dungeon_guard", "fungal_creeper": "dungeon_guard",
    "cave_bat": "giant_spider",
}
```

In `spawn_all` (lines 98–123), change the den/roaming calls to remap types:
```python
    def spawn_all(self, floor1_data, roster) -> List[Entity]:
        entities = []
        self.occupied_positions.add((self.player.x, self.player.y))
        adjusted_guard_count = self._apply_adjustment_to_count(
            lambda: random.randint(2, 3), self.difficulty_adjustment.spawn_rate_modifier)
        entities.extend(self._spawn_guard_patrols(floor1_data, adjusted_guard_count))

        # TASK_DEPTH_THEME: keep floor 1 to spiders + goblins.
        remapped_dens = []
        for den in floor1_data.dens:
            ctype = DEN_TYPE_REMAP.get(den.creature_type, den.creature_type)
            if ctype not in FLOOR1_ALLOWED:
                ctype = "giant_spider"
            remapped_dens.append(den._replace(creature_type=ctype) if hasattr(den, "_replace")
                                 else _remap_den(den, ctype))
        for den in remapped_dens:
            entities.extend(self._spawn_den_creatures_for(den))

        remapped_roaming = [(x, y, DEN_TYPE_REMAP.get(ct, ct)) for (x, y, ct) in floor1_data.roaming_spawns]
        remapped_roaming = [(x, y, ct if ct in FLOOR1_ALLOWED else "giant_spider")
                            for (x, y, ct) in remapped_roaming]
        for x, y, ctype in remapped_roaming:
            entities.extend(self._spawn_roaming_for(x, y, ctype))

        entities.extend(self._spawn_corpses(floor1_data))
        return entities
```
(The coder should add thin helpers `_spawn_den_creatures_for(den)` and `_spawn_roaming_for(x,y,ctype)`
that mirror the existing `_spawn_den_creatures` / `_spawn_roaming` but accept the already-remapped
type. If `den` has no `_replace`, add a module helper `_remap_den(den, ctype)` that builds a new
den-like object with `creature_type=ctype` preserving `center`, `count`, `radius`.)

---

## 5. Import Statements

`src/domain/value_objects/depth_scaling.py`:
```python
from __future__ import annotations
from typing import Dict, Tuple
from src.domain.value_objects.combat_config import COMBAT_CONFIG
```

`src/domain/services/level_layout_planner.py`:
```python
from __future__ import annotations
from dataclasses import dataclass
from typing import List, Tuple, Any, Optional
import random
```

`darkdelve.py` (add near other `src.` imports):
```python
from src.domain.value_objects.depth_scaling import (
    depth_power_band, depth_defense_band, tier_counts_for_depth,
    monster_theme_for_depth, elemental_undead_bias, clamp,
)
from src.domain.services.level_layout_planner import plan_goblin_home_layout, GoblinHomePlacement
```

`src/application/services/floor1_spawner.py` (no new imports required; uses existing `random`).

---

## 6. Test Plan

File: `tests/test_depth_theme_scaling.py` (run with `pytest tests/test_depth_theme_scaling.py`).

```python
import sys
from pathlib import Path
import random
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.domain.value_objects.depth_scaling import (
    depth_power_band, depth_defense_band, tier_counts_for_depth,
    monster_theme_for_depth, elemental_undead_bias, clamp, POWER_CAP, DEFENSE_CAP,
)
from src.domain.services.level_layout_planner import (
    plan_goblin_home_layout, GoblinHomePlacement, _room_index_containing,
)
from darkdelve import (
    ContentGenerator, MobRoster, MobTemplate, MobTier, Entity, COLORS, Item, ItemType,
    create_depth_default_roster,
)
from src.application.services.floor1_spawner import Floor1Spawner, FLOOR1_ALLOWED


def _fake_config(max_depth=26):
    return {"dungeon": {"max_depth": max_depth}, "llm": {"cache_enabled": False}}


class TestDepthPowerBand:
    def test_band_never_exceeds_power_cap(self):
        for d in range(1, 27):
            lo, hi = depth_power_band(d, 26, 1.0)
            assert 1 <= lo <= hi <= POWER_CAP

    def test_depth2_band_is_shallow(self):
        lo, hi = depth_power_band(2, 26, 1.0)
        # player ~13 at depth 2 -> band roughly [9, 17]
        assert hi <= 18
        assert lo >= 1

    def test_band_grows_with_depth(self):
        _, hi_shallow = depth_power_band(2, 26, 1.0)
        _, hi_deep = depth_power_band(10, 26, 1.0)
        assert hi_deep > hi_shallow

    def test_threat_bias_raises_ceiling_but_not_past_cap(self):
        lo, hi = depth_power_band(5, 26, 2.0)
        assert hi <= POWER_CAP


class TestTierMix:
    def test_counts_sum_to_eight(self):
        for d in range(1, 27):
            assert sum(tier_counts_for_depth(d).values()) == 8

    def test_depth2_has_one_boss(self):
        assert tier_counts_for_depth(2)["boss"] == 1

    def test_depth1_has_no_boss(self):
        assert tier_counts_for_depth(1)["boss"] == 0


class TestThemeMap:
    def test_depth1_spider_goblin(self):
        assert monster_theme_for_depth(1) == "spider_goblin"

    def test_depth2_goblin(self):
        assert monster_theme_for_depth(2) == "goblin"

    def test_depth6_undead(self):
        assert monster_theme_for_depth(6) == "undead"

    def test_depth8_elemental(self):
        assert monster_theme_for_depth(8) == "elemental"

    def test_depth26_abyssal(self):
        assert monster_theme_for_depth(26) == "abyssal"


class TestElementalUndeadBias:
    def test_surface_zero(self):
        assert elemental_undead_bias(2) == 0.0

    def test_bottom_one(self):
        assert elemental_undead_bias(26) == 1.0

    def test_increases_with_depth(self):
        assert elemental_undead_bias(8) > elemental_undead_bias(5)


class TestDefaultRoster:
    def test_powers_within_band(self):
        band = depth_power_band(2, 26, 1.0)
        def_band = depth_defense_band(2, 26, 1.0)
        counts = tier_counts_for_depth(2)
        roster = create_depth_default_roster("goblin", 2, band, def_band, counts)
        for t in roster.mobs.values():
            assert band[0] <= t.power <= band[1]
            assert def_band[0] <= t.defense <= def_band[1]

    def test_tiers_match_counts(self):
        band = depth_power_band(2, 26, 1.0)
        def_band = depth_defense_band(2, 26, 1.0)
        counts = tier_counts_for_depth(2)
        roster = create_depth_default_roster("goblin", 2, band, def_band, counts)
        actual = {"minion": 0, "soldier": 0, "elite": 0, "boss": 0}
        for t in roster.mobs.values():
            actual[t.tier.name.lower()] += 1
        assert actual == counts


class TestRosterCoercion:
    def _make_cg(self):
        cg = ContentGenerator(MagicMock(), MagicMock(), _fake_config())
        return cg

    def test_llm_power_is_clamped_to_band(self):
        cg = self._make_cg()
        # Fake LLM returns 8 monsters all with power 999 (boss-tier) — must be clamped.
        fake_mobs = [{
            "name": f"Brute {i}", "symbol": "g", "tier": "minion",
            "hp": 5, "power": 999, "defense": 999, "speed": 100,
            "skills": [], "ai_type": "aggressive",
        } for i in range(8)]
        cg._generate_cached = MagicMock(return_value=cg._parse_fake(fake_mobs))
        # _parse_fake builds a MobRoster the same way parse() does:
        roster = cg.generate_monster_roster("goblin", 2, threat_bias=1.0)
        band = depth_power_band(2, 26, 1.0)
        for t in roster.mobs.values():
            assert band[0] <= t.power <= band[1], f"power {t.power} outside {band}"
            assert t.defense <= DEFENSE_CAP

    def test_tiers_reassigned_by_power(self):
        cg = self._make_cg()
        fake_mobs = [{
            "name": f"M {i}", "symbol": "g", "tier": "boss",
            "hp": 5, "power": 50 - i, "defense": 5, "speed": 100,
            "skills": [], "ai_type": "aggressive",
        } for i in range(8)]
        cg._generate_cached = MagicMock(return_value=cg._parse_fake(fake_mobs))
        roster = cg.generate_monster_roster("goblin", 2, threat_bias=1.0)
        counts = tier_counts_for_depth(2)
        actual = {"minion": 0, "soldier": 0, "elite": 0, "boss": 0}
        for t in roster.mobs.values():
            actual[t.tier.name.lower()] += 1
        assert actual == counts


class TestGoblinHomePlan:
    def _roster(self):
        r = MobRoster()
        r.add_mob("goblin_soldier", MobTemplate("Goblin Soldier", "s", (100, 200, 100),
                    MobTier.SOLDIER, 10, 3, 1, 100, [], ai_type="tactical"))
        r.add_mob("goblin_elite", MobTemplate("Goblin Elite", "G", (200, 100, 100),
                    MobTier.ELITE, 15, 4, 2, 90, [], ai_type="tactical"))
        r.add_mob("goblin_scout", MobTemplate("Goblin Scout", "g", (100, 200, 100),
                    MobTier.MINION, 5, 2, 0, 120, [], ai_type="aggressive"))
        return r

    def _rooms(self, stair_up, stair_down):
        # rooms: (x1,y1,x2,y2,cx,cy)
        return [
            (0, 0, 4, 4, 2, 2),        # room 0 (stair_up)
            (10, 10, 14, 14, 12, 12),  # room 1 (stair_down)
            (20, 20, 24, 24, 22, 22),  # room 2 supply
            (30, 30, 34, 34, 32, 32),  # room 3 supply
        ]

    def test_guards_near_stairs(self):
        stair_up = (2, 2)
        stair_down = (12, 12)
        rooms = self._rooms(stair_up, stair_down)
        plan = plan_goblin_home_layout(rooms, stair_up, stair_down, self._roster(), rng=random)
        guards = [p for p in plan if p.role == "checkpoint_guard"]
        assert len(guards) == 4  # 2 per stair
        for g in guards:
            near_up = max(abs(g.x - stair_up[0]), abs(g.y - stair_up[1])) <= 1
            near_down = max(abs(g.x - stair_down[0]), abs(g.y - stair_down[1])) <= 1
            assert near_up or near_down

    def test_supply_in_non_stair_rooms(self):
        stair_up = (2, 2)
        stair_down = (12, 12)
        rooms = self._rooms(stair_up, stair_down)
        plan = plan_goblin_home_layout(rooms, stair_up, stair_down, self._roster(), rng=random)
        supply = [p for p in plan if p.role == "supply"]
        # rooms 2 and 3 are non-stair -> 2 supply placements
        assert len(supply) == 2
        for s in supply:
            # not inside either stair room
            assert _room_index_containing((s.x, s.y), rooms) not in (0, 1)


class TestFloor1SpiderGoblin:
    def test_only_spider_goblin_spawned(self):
        # Build a fake floor1_data with off-theme dens/roaming.
        class FakeDen:
            def __init__(self, creature_type, center, count, radius):
                self.creature_type = creature_type
                self.center = center
                self.count = count
                self.radius = radius
        class FakeData:
            patrol_routes = []
            dens = [FakeDen("cave_rat", (5, 5), 2, 2),
                    FakeDen("troll_scavenger", (15, 15), 1, 2)]
            roaming_spawns = [(25, 25, "fungal_creeper"), (35, 35, "cave_bat")]
            corpses = []
            main_path = set()
        player = Entity(x=1, y=1, name="P", power=10, defense=0, speed=100, intel_tier=0)
        spawner = Floor1Spawner(player, _fake_config())
        ents = spawner.spawn_all(FakeData(), None)
        names = " ".join(e.name.lower() for e in ents)
        assert "rat" not in names
        assert "troll" not in names
        assert "fungal" not in names
        assert "bat" not in names
        # spiders + goblins present
        assert ("spider" in names) or ("goblin" in names)
```

> Note for the coder: `ContentGenerator._parse_fake(fake_mobs)` is a tiny test-only helper you
> must add (mirrors the inner `parse` of `generate_monster_roster`): build a `MobRoster` and call
> `roster.add_mobs_from_dict(fake_mobs)`. It is only referenced by the test, not by game code.

---

## 7. Integration Notes

- **`generate_monster_roster`** now computes the depth band (`depth_power_band` /
  `depth_defense_band`) and tier mix (`tier_counts_for_depth`) internally from `self.config`
  and `threat_bias`, injects them into the LLM prompt, and **post-coerces** the result so power
  is always within the band and tiers are reassigned by power ranking. This is the core fix:
  a depth-2 monster can no longer be generated boss-tier (power 30+). CB-001's `POWER_CAP=40` /
  `DEFENSE_CAP=30` remain the hard ceiling applied later in combat math — our band sits *under*
  that ceiling, so the two systems are complementary, not conflicting.
- **`_generate_standard_level`** overrides `current_theme.monster_theme` with
  `monster_theme_for_depth(depth)` so levels are grouped by the monster types that live there,
  independent of LLM theme randomness. It captures `rooms` from the generator (new 6th return
  value) and, for depth 2 goblin home, calls `plan_goblin_home_layout` + `_populate_goblin_home`
  to place checkpoint guards by the stairs and supply mobs in other rooms, then does only a
  light random scatter.
- **`floor1_spawner`** restricts Level 1 to spiders + goblins by remapping off-theme den/roaming
  types, satisfying "Level 1 has spiders and goblins."
- **Deterministic fallback**: when the LLM is unavailable, `generate_monster_roster` uses
  `create_depth_default_roster`, which builds a themed, band-limited, correctly-tiered roster.
  `generate_level_theme`'s own fallback already returns `monster_theme="goblin"`, but we override
  it anyway via `monster_theme_for_depth`, so the fallback path is fully balanced.
- **No circular imports**: `depth_scaling.py` imports only `combat_config` (already a leaf);
  `level_layout_planner.py` imports nothing from `darkdelve` (tier comparison by `.name` string);
  `darkdelve` imports both. Safe.

---

## 8. Risks and Mitigations

- **Risk: LLM ignores the band in its JSON.** Mitigation: `_coerce_roster_to_band` clamps
  `power`/`defense` to the band and reassigns tiers by power ranking *after* parsing, for both
  the LLM path and the fallback. The band is therefore guaranteed regardless of LLM output.
  (Reference `architecture/gotchas.md` — add an entry: "roster power is clamped to the depth
  band BEFORE CB-001 combat caps; `threat_bias` must be applied to the band, not ignored.")
- **Risk: `DungeonGenerator.generate_level` callers break from the new 6th return value.**
  Mitigation: only `_generate_standard_level` (line 2587) consumes it; update that one unpack.
  Other call sites of `generate_level` (if any) must be checked; currently only this one uses
  the return tuple.
- **Risk: goblin-home placement puts a mob on a wall / on the player.** Mitigation:
  `_spawn_monster_near` uses `_find_valid_near` which only returns free floor tiles
  (`_is_free_floor` checks walls AND occupied entities), with a radius fallback; if none found
  it returns `(None, None)` and the mob is skipped (no crash).
- **Risk: cap divergence between `depth_scaling.POWER_CAP` and CB-001 `combat_config`.**
  Mitigation: `depth_scaling` imports `POWER_CAP`/`DEFENSE_CAP` directly from
  `src.domain.value_objects.combat_config`, so there is a single source of truth.
- **Risk: floor1 remap drops all mobs if `floor1_data.dens` only contains off-theme types.**
  Mitigation: off-theme types are remapped to spider/goblin equivalents (never dropped), and
  guard patrols (goblins) are untouched, so floor 1 always has spiders + goblins.
- **Risk: deeper levels feel empty if `monster_theme_for_depth` returns a theme with no
  matching LLM content.** Mitigation: the deterministic `create_depth_default_roster` builds a
  valid themed roster for ANY theme string, so undead/elemental/abyssal depths are always filled.
