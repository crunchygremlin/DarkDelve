"""LLM-backed content generation with deterministic fallbacks."""

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from src.domain.entities.core_entities import (
    Item,
    LevelTheme,
    MobRoster,
    MobTemplate,
)
from src.domain.value_objects.core_types import ItemType, MobTier
from src.domain.value_objects.depth_scaling import (
    VALID_MONSTER_THEMES,
    clamp,
    depth_defense_band,
    depth_power_band,
    tier_counts_for_depth,
)
from src.domain.value_objects.design_checks import (
    ALLOWED_HAZARDS,
    ALLOWED_LOOT_THEMES,
    ALLOWED_TILE_SETS,
    check_theme,
)
from src.domain.value_objects.theme_dials import theme_tone_block
from src.application.services.procedural_item_generator import ProceduralItemGenerator
from src.infrastructure.content_cache import ContentCache


def _coerce_int(value, default=0) -> int:
    """
    Robustly coerce a value to int for LLM-generated content.

    Handles cached JSON where numeric fields arrive as strings:
      - None / "" / non-numeric strings -> default (0)
      - Strips noise: '+', ' lbs', ' gold', commas, whitespace
        e.g. "+3" -> 3, "2 lbs" -> 2, "5000 gold" -> 5000, "5,000" -> 5000
      - Float-ish strings floor to int: "2.5" -> 2
      - Dice expressions (e.g. "1d8 + 4 slashing", "d12+3") cannot be parsed
        and therefore return default (0) -- they are NOT plain bonuses.

    Args:
        value: Value to convert (None, int, float, or str)
        default: Value to return when conversion is impossible

    Returns:
        Integer value or default
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if not s:
            return default
        # Strip common noise words/characters before parsing
        for noise in (",", "+", "lbs", "lb", "gold"):
            s = s.replace(noise, "")
        s = s.strip()
        if not s:
            return default
        try:
            return int(s)
        except ValueError:
            try:
                return int(float(s))
            except ValueError:
                return default
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


def _coerce_item_int(value, default=0) -> int:
    """Coerce an LLM item number, including dice like 'd10+2' or '2d6+4'.

    The item prompt asks for whole numbers, but a local model still writes dice
    and units. Dice become their average so a damage/defense value is not lost.
    """
    if isinstance(value, str):
        s = value.strip().lower()
        m = re.fullmatch(r"(\d*)d(\d+)\s*(?:\+\s*(\d+))?", s)
        if m:
            count = int(m.group(1) or 1)
            sides = int(m.group(2))
            bonus = int(m.group(3) or 0)
            return round(count * (sides + 1) / 2) + bonus
        cleaned = s
        for unit in ("coins", "coin", "gold", "gp", "lbs", "lb", "oz"):
            cleaned = cleaned.replace(unit, "")
        cleaned = cleaned.strip()
        if cleaned:
            value = cleaned
    return _coerce_int(value, default)


def _normalize_special_effect(raw_special, item_type, raw_strength):
    """
    Normalize an LLM item `special` field into a (keyword, strength) pair that
    Item.effect can render as a valid 'keyword+value' string.

    LLM free-text like "Restores 4d6 + 4 hit points when consumed." must be
    converted (e.g. to ("heal", 18)) so the effect is actually applied when the
    item is used. Without this, food/consumables are consumed for zero benefit.

    Returns:
        (str|None, int): (effect_keyword, strength). (None, 0) means no effect.
    """
    # Already in 'keyword+int' form -> return unchanged
    if isinstance(raw_special, str) and "+" in raw_special:
        parts = raw_special.split("+", 1)
        kw = parts[0].strip().lower()
        try:
            val = int(parts[1].strip())
            return (kw, val)
        except (ValueError, IndexError):
            pass  # fall through to free-text parsing

    text = (raw_special or "").strip()
    if not text:
        # Empty special: food always nourishes when eaten
        if item_type == ItemType.FOOD:
            return ("nutrition", _coerce_int(raw_strength) or 300)
        return (None, 0)

    keyword = _detect_effect_keyword(text)
    # Food is always consumed for nutrition regardless of free-text wording
    if item_type == ItemType.FOOD:
        keyword = "nutrition"
    if keyword is None:
        return (None, 0)

    defaults = {
        "heal": 20, "nutrition": 300, "learn_spell": 1,
        "turn_undead": 3, "spell_power": 3,
    }
    strength = _extract_effect_strength(text, defaults.get(keyword, 0))
    rs = _coerce_int(raw_strength, None)
    if rs:
        strength = rs
    return (keyword, strength)


def _detect_effect_keyword(text: str):
    """Map a free-text effect description to a known effect keyword."""
    lower = text.lower()
    if "turn undead" in lower:
        return "turn_undead"
    if "spell_power" in lower:
        return "spell_power"
    if "learn" in lower or "spell" in lower or "scroll" in lower:
        return "learn_spell"
    if ("heal" in lower or "restore" in lower or "hit point" in lower
            or "health" in lower):
        return "heal"
    if ("nutrition" in lower or "hunger" in lower or "nourish" in lower
            or "sati" in lower or "food" in lower or "eat" in lower):
        return "nutrition"
    return None


def _extract_effect_strength(text: str, default: int) -> int:
    """Extract an integer strength from free text, evaluating dice averages."""
    # Dice expression: NdM [+ B]  e.g. "4d6 + 4" -> round(4*3.5)+4 = 18
    m = re.search(r'(\d+)\s*[dD]\s*(\d+)(?:\s*\+\s*(\d+))?', text)
    if m:
        count = int(m.group(1))
        sides = int(m.group(2))
        bonus = int(m.group(3)) if m.group(3) else 0
        avg = round(count * (sides + 1) / 2) + bonus
        return avg
    # Otherwise the largest integer mentioned
    nums = re.findall(r'\d+', text)
    if nums:
        return max(int(n) for n in nums)
    return default


def _clean_choice(value: Any, allowed, default: str) -> str:
    """Keep one allowed option; a pipe-joined option list is rejected."""
    if isinstance(value, str):
        text = value.strip().lower()
        if text in allowed:
            return text
    return default


def _tier_power_ranges(counts: Dict[str, int], band: Tuple[int, int]) -> Dict[str, Tuple[int, int]]:
    """Split the depth power band into ordered per-tier ranges.

    The top tier keeps the top of the band. When the band has enough values,
    each higher tier gets two values and the lowest tier takes the remainder
    (depth 2 band [9,17]: minion 9-11, soldier 12-13, elite 14-15, boss 16-17).
    """
    lo, hi = int(band[0]), int(band[1])
    tiers = [t for t in ("minion", "soldier", "elite", "boss") if counts.get(t, 0) > 0]
    if not tiers:
        return {}
    span = max(1, hi - lo + 1)
    n = len(tiers)
    if span >= n:
        sizes = [1] * n
        if span >= 2 * n:
            sizes = [2] * n
        sizes[0] = span - sum(sizes[1:])
        ranges = {}
        cur = lo
        for tier, size in zip(tiers, sizes):
            ranges[tier] = (cur, min(hi, cur + size - 1))
            cur += size
        return ranges
    # Narrow band (near the cap): spread single values across the tiers.
    return {
        tier: (min(hi, lo + (i * (span - 1)) // max(1, n - 1)),
               min(hi, lo + (i * (span - 1)) // max(1, n - 1)))
        for i, tier in enumerate(tiers)
    }


def _dial_int(dial_values: Any, key: str) -> int:
    """Read one dial integer from a dial_values mapping."""
    if not isinstance(dial_values, dict):
        return 0
    try:
        return int(dial_values.get(key, 0) or 0)
    except (TypeError, ValueError):
        return 0


def _clamp_hazards_for_dials(hazards: List[str], dial_values: Any) -> List[str]:
    """Drop hazards that break the tone dials; keep one safe hazard if needed.

    Clean floors (grit < 0) drop lava and darkness; good floors (alignment > 0)
    drop gas. When a clamp removes the only hazard, keep "traps" so the floor
    still has a hazard source (mosan: p_my15c36j_b8dd5c).
    """
    grit = _dial_int(dial_values, "grit")
    alignment = _dial_int(dial_values, "alignment")
    banned = set()
    if grit < 0:
        banned.update(("lava", "darkness"))
    if alignment > 0:
        banned.add("gas")
    if not banned:
        return hazards
    kept = [h for h in hazards if h not in banned]
    if hazards and not kept:
        kept = ["traps"]
    return kept


class ContentGenerator:
    def __init__(self, ollama: Any, cache: ContentCache, config: dict):
        self.ollama = ollama
        self.cache = cache
        self.config = config
        self.llm_config = config['llm']
        self.item_generator = ProceduralItemGenerator()
        # Grounded check of the raw LLM theme reply before clamping.
        self.last_theme_check: Optional[Dict[str, Any]] = None

    def _generate_cached(self, key: str, prompt: str, parser) -> Any:
        if self.llm_config.get('cache_enabled', True):
            cached = self.cache.get(key, prompt)
            if cached:
                try:
                    return parser(json.loads(cached))
                except:
                    pass

        result = self.ollama.generate_json(
            prompt,
            temperature=self.llm_config.get('temperature', 0.7),
            top_p=self.llm_config.get('top_p', 0.9),
            num_predict=self.llm_config.get('num_predict', 1024),
            timeout=self.llm_config.get('timeout', 30)
        )

        if result and self.llm_config.get('cache_enabled', True):
            self.cache.set(key, prompt, json.dumps(result), self.llm_config.get('model', 'unknown'))

        if result:
            return parser(result)
        return None

    @staticmethod
    def _tone_rules(dial_values: Any) -> str:
        """Turn the dial values into hard limits on the generated text."""
        if not isinstance(dial_values, dict):
            return ""
        grit = int(dial_values.get("grit", 0) or 0)
        alignment = int(dial_values.get("alignment", 0) or 0)
        genre = str(dial_values.get("genre", "") or "")
        rules = []
        banned = ["dark", "decay", "rot", "corpse", "bones", "blood", "filth", "mold"]
        if grit < 0:
            rules.append("BANNED WORDS: " + ", ".join(banned) +
                         ". Show swept stone, clean air, good light, sound stone.")
        elif grit > 0:
            rules.append("REQUIRED DETAIL: blood, rot, filth or old wounds must appear "
                         "in the description and in one tone marker.")
        if alignment > 0:
            rules.append("Show care, repair or hope: a tended grave, a mended wall, a "
                         "kind or fair inhabitant.")
        elif alignment < 0:
            rules.append("Show cruelty: a punishment that outlives the victim, a "
                         "broken promise, a ruler who is obeyed from fear.")
        if genre:
            rules.append(f"GENRE: {genre}. Use this genre's props and words; name the "
                         f"genre's signature object in one tone marker.")
        return "\n".join(rules)

    @staticmethod
    def _theme_choice_rules(dial_values: Any) -> str:
        """Prompt rules for hazard and tile choices that follow the dials."""
        grit = _dial_int(dial_values, "grit")
        alignment = _dial_int(dial_values, "alignment")
        rules = []
        if grit < 0:
            rules.append("HAZARDS: do not choose lava or darkness.")
        if alignment > 0:
            rules.append("HAZARDS: do not choose gas.")
        if grit < 0 and alignment > 0:
            rules.append(
                "BRIGHT AREA (override the dark dungeon theme): choose tile_set temple "
                "or garden, not ruins, crypt, cave, fungal, crystal or abyssal. Show a "
                "clear fountain, a gazebo, a wandering trader, and a priest in a temple "
                "who heals and blesses."
            )
        return "\n".join(rules)

    def generate_level_theme(self, depth: int, branch: str = "main", entity_theme: str = "",
                             entity_mood: str = "", dials: str = "",
                             dial_values: Any = None) -> LevelTheme:
        # The DM's story theme, mood and the player's tone dials must reach this
        # prompt, or the level is themed by depth alone (mosan: n_my14mq8_1ff4fc).
        intent_block = ""
        if entity_theme or entity_mood:
            intent_block += (f"DUNGEON THEME: {entity_theme or '(unset)'}\n"
                             f"DUNGEON MOOD: {entity_mood or '(unset)'}\n")
        if dials:
            intent_block += f"{dials}\n"
        # shared theme/mood/tone block across prompts (mosan: p_my15bf3r_6ca48d)
        # grep inserted symbol after edit to avoid duplicates (mosan: p_my2zslcb_f990a3)
        tone_line = theme_tone_block(entity_theme, entity_mood, dials or "")
        if tone_line:
            intent_block += f"{tone_line}\n"
        style_rule = (
            "STYLE RULE: every line must show the tone, not name it. Name three "
            "concrete things the player sees or smells that could only belong to "
            "this tone. Put them in \"tone_markers\". Do not reuse the words in the "
            "tone line as your only evidence.\n"
            + self._tone_rules(dial_values)
            + "\n"
            if dials else ""
        )
        choice_rules = self._theme_choice_rules(dial_values)
        bright_dials = (_dial_int(dial_values, "grit") < 0
                        and _dial_int(dial_values, "alignment") > 0)
        if bright_dials:
            match_line = ("Match the name, description and hazards to the TONE DIALS "
                          "(bright, clean, good), which override the dark dungeon theme.")
            fit_line = ("Choose tile_set temple or garden for this bright area; do not "
                        "default to crypt, ruins, cave, fungal, crystal or abyssal.")
        else:
            match_line = "Match the name, description and hazards to this theme, mood and tone."
            fit_line = ("Choose tile_set, monster_theme and loot_theme to fit the dungeon "
                        "theme; do not default to crypt.")
        # The JSON example must not hardcode allowed values: a local 7B model
        # copies them (crypt 21/21, martial loot 21/21 across temperatures
        # 0.0-1.3). Placeholders plus an always-on rule keep the choice with
        # the theme.
        prompt = f"""Generate a roguelike level theme for depth {depth} in the {branch} branch.
{intent_block}{match_line}
{fit_line}
The level name must be new, not a copy of the dungeon theme.
{style_rule}{choice_rules}
Pick ONE value for each field below (do not copy the list of options):
- tile_set: one of cave, ruins, crypt, fungal, crystal, abyssal, temple, garden
- monster_theme: one of goblin, undead, demon, beast, elemental, abyssal
- loot_theme: one of martial, arcane, divine, primal
- hazards: zero or more of traps, lava, gas, darkness
Return JSON:
        {{
          "name": "theme name",
          "description": "atmospheric description",
          "tone_markers": ["three concrete images of the tone"],
          "tile_set": "<one allowed tile_set word>",
          "room_types": ["standard", "vault"],
          "monster_theme": "<one allowed monster_theme word>",
          "loot_theme": "<one allowed loot_theme word>",
          "hazards": ["traps"],
          "boss": {{"name": "", "abilities": []}}
        }}"""
        captured: Dict[str, Any] = {}

        def parse(data):
            data = data if isinstance(data, dict) else {}
            description = data.get("description", "") or ""
            markers = [str(m) for m in (data.get("tone_markers") or []) if str(m).strip()][:3]
            if markers:
                # The tone must be visible in the message the player reads.
                description = f"{description.rstrip()} {', '.join(markers)}.".strip()
            raw_hazards = data.get("hazards", [])
            if not isinstance(raw_hazards, (list, tuple)):
                raw_hazards = []
            theme = LevelTheme(
                name=data.get("name", f"Level {depth}"),
                difficulty=min(10, depth + 1),
                description=description,
                room_count=5 + depth,
                trap_density=min(1.0, depth * 0.05),
                treasure_density=max(0.1, 1.0 - depth * 0.05),
                ambient_description=data.get("ambient", ""),
                tile_set=str(data.get("tile_set", "stone") or ""),
                monster_theme=str(data.get("monster_theme", "goblin") or ""),
                loot_theme=str(data.get("loot_theme", "martial") or ""),
                hazards=[str(h) for h in raw_hazards],
                boss=data.get("boss", {})
            )
            # Grounded check on the raw reply, before the engine clamp below.
            captured["check"] = check_theme(theme)
            # Engine clamp (mosan: p_my3lxzpl_b45845): reject option lists and
            # unknown values so a bad string never reaches the game. An invalid
            # monster_theme becomes '' and _resolve_monster_theme picks the
            # depth default for the floor.
            theme.tile_set = _clean_choice(theme.tile_set, ALLOWED_TILE_SETS, "stone")
            theme.loot_theme = _clean_choice(theme.loot_theme, ALLOWED_LOOT_THEMES, "martial")
            theme.monster_theme = _clean_choice(theme.monster_theme, VALID_MONSTER_THEMES, "")
            theme.hazards = [h.strip().lower() for h in theme.hazards
                             if h.strip().lower() in ALLOWED_HAZARDS]
            theme.hazards = _clamp_hazards_for_dials(theme.hazards, dial_values)
            return theme

        cache_key = f"level_{depth}_{branch}_{hash((entity_theme, entity_mood, dials)) & 0xffffffff}"
        # The dial values shape the prompt (tone rules) as well as the dial line.
        result = self._generate_cached(cache_key, prompt, parse)
        if result:
            self.last_theme_check = captured.get("check")
            return result

        # Fallback
        fallback = LevelTheme(
            name=f"Level {depth}",
            difficulty=min(10, depth + 1),
            description="A mysterious dungeon level.",
            room_count=5 + depth,
            trap_density=min(1.0, depth * 0.05),
            treasure_density=max(0.1, 1.0 - depth * 0.05),
            ambient_description="The air grows colder as you descend.",
            tile_set="stone",
            monster_theme="goblin",
            loot_theme="martial",
            hazards=["traps"],
            boss={"name": "Boss", "abilities": []}
        )
        self.last_theme_check = check_theme(fallback)
        return fallback

    def generate_monster_roster(self, theme: str, depth: int, pressure: float = 1.0) -> MobRoster:
        max_depth = self.config['dungeon']['max_depth']
        band = depth_power_band(depth, max_depth, pressure)
        def_band = depth_defense_band(depth, max_depth, pressure)
        counts = tier_counts_for_depth(depth)
        total = sum(counts.values())
        tier_mix_str = ", ".join(f"{counts[t]} {t}" for t in ("minion", "soldier", "elite", "boss"))
        tier_ranges = _tier_power_ranges(counts, band)
        slot_lines = []
        slot_idx = 1
        for tier in ("minion", "soldier", "elite", "boss"):
            slot_count = counts.get(tier, 0)
            if slot_count <= 0:
                continue
            low, high = tier_ranges[tier]
            choices = ", ".join(str(v) for v in range(low, high + 1))
            if tier != "boss":
                choices += f" ({high + 1} is FORBIDDEN)"
            for _ in range(slot_count):
                slot_lines.append(
                    f"slot {slot_idx}: {tier}, power MUST be one of: {choices}")
                slot_idx += 1
        top_tier = "boss" if counts.get("boss", 0) else "elite"

        # Slot table with per-tier power ranges inside the depth band. Direct
        # interrogation: this raised roster compliance from 1/5 to 4/4, while a
        # slot table without the per-tier ranges pushed bosses to power 18-25.
        prompt = f"""Create exactly {total} monsters for a {theme} level at depth {depth}.
The dungeon is themed '{theme}'. ALL monsters must be {theme}-type creatures - no off-theme creatures.
HARD POWER LIMIT: every 'power' integer MUST be inside [{band[0]}, {band[1]}]. Never write a power above {band[1]} or below {band[0]}. Every 'defense' integer MUST be inside [{def_band[0]}, {def_band[1]}].
Tier mix (REQUIRED, exactly): {tier_mix_str} ({total} total).
Use this slot table, one monster per slot, in order (tier, allowed power):
{chr(10).join(slot_lines)}
Put the slot's tier name (minion, soldier, elite or boss) as a string in each monster's 'tier' field.
Every monster must have a DIFFERENT name; never repeat a name from an earlier slot (examples: {theme.capitalize()} Scout, {theme.capitalize()} Archer, {theme.capitalize()} Brute, {theme.capitalize()} Warrior, {theme.capitalize()} Shaman, {theme.capitalize()} Berserker, {theme.capitalize()} Captain, {theme.capitalize()} King).
Keep every power inside the slot range above; the {top_tier} has the highest power. Never put a minion above {tier_ranges['minion'][1]}.
Check each slot before you answer: if its power is not between the two numbers shown for that slot, change the power to fit.
Each monster: name, symbol (ONE ASCII character: exactly one letter, g for minions, s for soldiers, e for the elite, B for the boss; never a word or two letters), tier, hp, power, defense, speed, skills[], ai_type.
Return JSON: {{"mobs": [{total} objects]}}"""

        def parse(data):
            roster = MobRoster()
            roster.add_mobs_from_dict(data.get("mobs", []))
            return roster

        result = self._generate_cached(f"monsters_{theme}_{depth}", prompt, parse)
        source = "llm" if result is not None else "fallback"
        if result is None:
            result = create_depth_default_roster(theme, depth, band, def_band, counts)

        # POST-COERCION — applies to BOTH the LLM result and the deterministic fallback.
        # This is what guarantees a depth-2 monster is never generated boss-tier.
        coerced = self._coerce_roster_to_band(result, band, def_band, counts)
        # Grounded design check data; read by the playtest harness, never by rules.
        self.last_roster_check = {
            "depth": depth, "theme": theme, "source": source, **coerced,
        }
        return result

    def _coerce_roster_to_band(self, roster: "MobRoster", band: Tuple[int, int],
                               def_band: Tuple[int, int], counts: Dict[str, int]) -> Dict[str, int]:
        power_clamped = 0
        defense_clamped = 0
        tiers_changed = 0
        # 1) Clamp every monster's power/defense into the depth band.
        for t in roster.mobs.values():
            new_power = clamp(t.power, band[0], band[1])
            if new_power != t.power:
                power_clamped += 1
            t.power = new_power
            new_defense = clamp(t.defense, def_band[0], def_band[1])
            if new_defense != t.defense:
                defense_clamped += 1
            t.defense = new_defense
        # 2) Reassign tiers by power ranking so tiers live WITHIN the band
        #    (strongest = boss, weakest = minion), matching the depth tier mix.
        templates = sorted(roster.mobs.values(), key=lambda t: t.power, reverse=True)
        order: List[str] = []
        for tier in ("boss", "elite", "soldier", "minion"):
            order += [tier] * counts.get(tier, 0)
        while len(order) < len(templates):
            order.append("minion")  # extra LLM monsters become minions (lowest)
        for t, tier_name in zip(templates, order):
            if t.tier != MobTier(tier_name):
                tiers_changed += 1
                t.tier = MobTier(tier_name)
        return {
            "power_clamped": power_clamped,
            "defense_clamped": defense_clamped,
            "tiers_changed": tiers_changed,
        }

    def _parse_fake(self, fake_mobs):
        # Test-only helper: mirrors the inner `parse` of generate_monster_roster.
        roster = MobRoster()
        roster.add_mobs_from_dict(fake_mobs)
        return roster

    def generate_items(self, theme: str, count: int = 15, *,
                       depth: Optional[int] = None, pressure: float = 1.0,
                       power_scale: float = 1.0) -> List[Item]:
        """Generate floor loot.

        With ``depth`` the items are built from the Fuzion-style point budget
        (depth and Guardian pressure set the budget). Without it the legacy
        LLM path remains for callers that do not know the floor.
        """
        if depth is not None:
            return self.item_generator.generate(
                theme, count, depth, pressure=pressure, power_scale=power_scale)

        prompt = f"""Generate {count} items for {theme} theme.
        Types: weapon, armor, potion, scroll, food, misc.
        Rarities: common, uncommon, rare, epic, legendary.
        Include: name, type, rarity, damage, defense, to_hit, weight, value, description, special, appearance.
        Return JSON: {{"items": [...]}}"""

        def parse(data):
            items = []
            for i, item_data in enumerate(data.get("items", [])):
                item_type_str = (item_data.get("type") or "misc").strip().lower()
                # H3: map non-enum LLM type strings to a sensible ItemType
                # instead of forcing MISC (e.g. "consumable" -> POTION).
                _type_fallback = {
                    "consumable": ItemType.POTION,
                    "potion": ItemType.POTION,
                    "food": ItemType.FOOD,
                }
                try:
                    item_type = ItemType(item_type_str)
                except ValueError:
                    item_type = _type_fallback.get(item_type_str, ItemType.MISC)

                symbol_map = {
                    ItemType.WEAPON: '/', ItemType.ARMOR: '[', ItemType.POTION: '!',
                    ItemType.SCROLL: '?', ItemType.FOOD: ',', ItemType.MISC: '*'
                }

                # Normalize LLM free-text `special` into a valid 'keyword+value'
                # effect string so the item actually applies its effect when used.
                special_effect, effect_strength = _normalize_special_effect(
                    item_data.get("special"), item_type, item_data.get("strength", 0)
                )
                item = Item(
                    id=f"{theme}_{item_data.get('name', f'item_{i}').lower().replace(' ', '_')}",
                    name=item_data.get("name", f"Item {i}"),
                    item_type=item_type,
                    symbol=item_data.get("symbol", symbol_map.get(item_type, '*')),
                    weight=_coerce_item_int(item_data.get("weight", 1), 1),
                    value=_coerce_item_int(item_data.get("value", 10), 10),
                    damage_bonus=_coerce_item_int(item_data.get("damage", 0)),
                    defense_bonus=_coerce_item_int(item_data.get("defense", 0)),
                    to_hit_bonus=_coerce_item_int(item_data.get("to_hit", 0)),
                    special_effect=special_effect,
                    effect_strength=effect_strength,
                    description=item_data.get("description", ""),
                    appearance=item_data.get("appearance", ""),
                )
                items.append(item)
            return items

        result = self._generate_cached(f"items_{theme}", prompt, parse)
        if result:
            return result

        # Fallback items
        return create_default_items(theme)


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
    band = depth_power_band(2, 26, 1.0)
    def_band = depth_defense_band(2, 26, 1.0)
    counts = tier_counts_for_depth(2)
    return create_depth_default_roster("goblin", 2, band, def_band, counts)


def create_default_items(theme: str) -> List[Item]:
    items = [
        Item("Iron Longsword", "iron_longsword", ItemType.WEAPON, "/", 5, 50, damage_bonus=3, to_hit_bonus=1, description="A reliable blade."),
        Item("Steel Dagger", "steel_dagger", ItemType.WEAPON, "/", 2, 30, damage_bonus=2, to_hit_bonus=2, description="Light and quick."),
        Item("Apprentice Staff", "apprentice_staff", ItemType.WEAPON, "/", 3, 40, damage_bonus=1, to_hit_bonus=0, special_effect="spell_power", effect_strength=2, description="Channels magic."),
        Item("Iron Mace", "iron_mace", ItemType.WEAPON, "/", 6, 45, damage_bonus=3, to_hit_bonus=0, description="Crushing force."),
        Item("Chain Mail", "chain_mail", ItemType.ARMOR, "[", 15, 60, defense_bonus=3, encumbrance=2, description="Interlinked rings."),
        Item("Leather Armor", "leather_armor", ItemType.ARMOR, "[", 8, 40, defense_bonus=2, encumbrance=1, description="Supple protection."),
        Item("Scale Mail", "scale_mail", ItemType.ARMOR, "[", 12, 55, defense_bonus=3, encumbrance=2, description="Overlapping scales."),
        Item("Robe", "robe", ItemType.ARMOR, "[", 3, 20, defense_bonus=1, encumbrance=0, description="Mage's garment."),
        Item("Wooden Shield", "wooden_shield", ItemType.ARMOR, "[", 5, 25, defense_bonus=2, encumbrance=1, description="Basic block."),
        Item("Holy Symbol", "holy_symbol", ItemType.MISC, "*", 1, 30, special_effect="turn_undead", effect_strength=2, description="Divine focus."),
        Item("Lockpicks (5)", "lockpicks_5", ItemType.MISC, "*", 1, 20, description="For opening locks."),
        Item("Ration (3)", "ration_3", ItemType.FOOD, ",", 2, 10, special_effect="nutrition", effect_strength=300, description="Travel food."),
        Item("Healing Potion", "healing_potion", ItemType.POTION, "!", 1, 50, special_effect="heal", effect_strength=20, description="Restores health."),
        Item("Spellbook: Fire", "spellbook_fire", ItemType.SCROLL, "?", 1, 100, special_effect="learn_spell", effect_strength=1, description="Teaches fireball."),
    ]
    return items
