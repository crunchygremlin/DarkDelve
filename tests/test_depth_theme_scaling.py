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
from src.domain.entities.core_entities import coerce_mob_tier, safe_ascii_symbol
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

    def test_pressure_lowers_band_below_cap(self):
        lo, hi = depth_power_band(10, 26, 1.0)
        lo_low, hi_low = depth_power_band(10, 26, 0.2)
        assert hi_low < hi
        assert lo_low < lo
        assert 1 <= lo_low <= hi_low <= POWER_CAP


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


class TestThemePromptChoices:
    def test_theme_prompt_uses_placeholders_and_choice_rule(self):
        cg = ContentGenerator(MagicMock(), MagicMock(), _fake_config())
        captured = {}

        def fake_cached(key, prompt, parse):
            captured["prompt"] = prompt
            return None

        cg._generate_cached = MagicMock(side_effect=fake_cached)
        cg.generate_level_theme(2, "main", entity_theme="Echoes of Despair",
                                entity_mood="cynical")
        prompt = captured["prompt"]
        # The JSON example must not hardcode allowed values; the 7B model
        # copies them (crypt 21/21, martial loot 21/21 across temperatures
        # 0.0-1.3).
        assert '"tile_set": "crypt"' not in prompt
        assert '"tile_set": "<one allowed tile_set word>"' in prompt
        assert '"monster_theme": "<one allowed monster_theme word>"' in prompt
        assert '"loot_theme": "<one allowed loot_theme word>"' in prompt
        assert "do not default to crypt" in prompt.lower()
        assert "level name must be new" in prompt.lower()
        assert "tile_set: one of cave, ruins, crypt, fungal, crystal, abyssal, temple, garden" in prompt


class TestRosterCoercion:
    def _make_cg(self):
        cg = ContentGenerator(MagicMock(), MagicMock(), _fake_config())
        return cg

    def test_roster_prompt_has_slot_table_and_tier_ranges(self):
        cg = self._make_cg()
        captured = {}

        def fake_cached(key, prompt, parse):
            captured["prompt"] = prompt
            return None

        cg._generate_cached = MagicMock(side_effect=fake_cached)
        cg.generate_monster_roster("goblin", 2, pressure=1.0)
        prompt = captured["prompt"]
        assert "HARD POWER LIMIT" in prompt
        assert "slot 1: minion, power MUST be one of: 9, 10, 11 (12 is FORBIDDEN)" in prompt
        assert "slot 4: soldier, power MUST be one of: 12, 13 (14 is FORBIDDEN)" in prompt
        assert "slot 7: elite, power MUST be one of: 14, 15 (16 is FORBIDDEN)" in prompt
        assert "slot 8: boss, power MUST be one of: 16, 17" in prompt
        assert "ONE ASCII character" in prompt
        assert "DIFFERENT name" in prompt
        assert "never repeat a name" in prompt
        assert "Never put a minion above" in prompt
        assert "if its power is not between the two numbers shown" in prompt

    def test_numeric_and_word_tiers_map_to_mob_tier(self):
        assert coerce_mob_tier(1) == MobTier.MINION
        assert coerce_mob_tier("2") == MobTier.SOLDIER
        assert coerce_mob_tier(3) == MobTier.ELITE
        assert coerce_mob_tier(4) == MobTier.BOSS
        assert coerce_mob_tier(5) == MobTier.BOSS
        assert coerce_mob_tier("elite") == MobTier.ELITE
        assert coerce_mob_tier("not-a-tier") == MobTier.MINION

    def test_safe_ascii_symbol_falls_back_for_emoji(self):
        assert safe_ascii_symbol("g") == "g"
        assert safe_ascii_symbol("Goblin", "m") == "G"
        assert safe_ascii_symbol("🤖", "m") == "m"
        assert safe_ascii_symbol("🧟‍♂️", "m") == "m"
        assert safe_ascii_symbol("", "m") == "m"

    def test_roster_numeric_tier_and_emoji_symbol(self):
        roster = MobRoster()
        roster.add_mobs_from_dict([
            {"name": "Bot", "symbol": "🤖", "tier": 4,
             "hp": 10, "power": 16, "defense": 3, "speed": 100},
        ])
        mob = next(iter(roster.mobs.values()))
        assert mob.tier == MobTier.BOSS
        assert mob.symbol == "?"

    def test_duplicate_mob_names_keep_all_monsters(self):
        roster = MobRoster()
        roster.add_mobs_from_dict([
            {"name": "Goblin Scout", "symbol": "g", "tier": "minion",
             "hp": 5, "power": 9, "defense": 1, "speed": 100},
            {"name": "Goblin Scout", "symbol": "g", "tier": "minion",
             "hp": 5, "power": 10, "defense": 1, "speed": 100},
        ])
        assert len(roster.mobs) == 2
        assert set(roster.mobs) == {"goblin_scout", "goblin_scout_2"}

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
        roster = cg.generate_monster_roster("goblin", 2, pressure=1.0)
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
        roster = cg.generate_monster_roster("goblin", 2, pressure=1.0)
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
