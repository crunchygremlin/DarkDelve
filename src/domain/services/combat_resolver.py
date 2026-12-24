"""Canonical runtime combat resolver used by the game loop.

This is the monolith's combat path, not the modular ``CombatService`` path.
It deliberately preserves the legacy ``power // 2`` attack and damage terms;
see ``docs/game-systems.md`` for the documented drift with ``combat_factors``.
"""

import random

from src.domain.value_objects.combat_config import COMBAT_CONFIG
from src.domain.value_objects.core_types import CombatEvent, HitResult
from src.domain.value_objects.damage_caps import clamp_monster_damage, clamp_player_damage
from src.shared.utils.dice import parse_dice


class CombatResolver:
    # Natural 1/10 outcomes are surfaced in CombatEvent.__str__ (mosan: p_mxw9rk09_88eda6).
    @staticmethod
    def resolve_attack(attacker, defender, weapon_dice="1d6", max_range=1) -> CombatEvent:
        # Range guard: melee attacks only work at adjacent distance
        distance = abs(attacker.x - defender.x) + abs(attacker.y - defender.y)
        if distance > max_range:
            return CombatEvent(turn=0, attacker_name=attacker.name, defender_name=defender.name,
                             to_hit_bonus=attacker.to_hit_bonus,
                             target_ac=defender.defense_value, target_dv=defender.defense_value,
                             d20_roll=0, d10_roll=0,
                             total_roll=0,
                             result=HitResult.MISS, damage=0, out_of_range=True)

        d10 = random.randint(1, COMBAT_CONFIG.DIE_SIDES)
        # Defensive reflex (mirrors the legacy monolith attack path)
        stats = getattr(attacker, 'stats', None)
        if stats is None:
            reflex_atk = 0
        elif hasattr(stats, 'get_modifier'):
            reflex_atk = stats.get_modifier('dexterity')
        else:
            reflex_atk = (stats.get('dex', 10) - 10) // 2
        base = attacker.power // 2
        atk_total = d10 + reflex_atk + base + attacker.to_hit_bonus
        dv = defender.defense_value
        if d10 == COMBAT_CONFIG.DIE_SIDES:
            result = HitResult.CRITICAL
        elif d10 == 1:
            result = HitResult.CRITICAL_FAIL
        elif atk_total >= dv:
            result = HitResult.HIT
        else:
            result = HitResult.MISS
        damage = 0
        if result in (HitResult.HIT, HitResult.CRITICAL):
            num, size, mod = parse_dice(weapon_dice)
            damage = sum(random.randint(1, size) for _ in range(num)) + mod + (attacker.power // 2) + attacker.damage_bonus
            if result == HitResult.CRITICAL:
                damage *= 2
            av = defender.armor_value
            if result == HitResult.CRITICAL and COMBAT_CONFIG.CRIT_IGNORES_AV:
                av = 0
            damage = max(COMBAT_CONFIG.MIN_DMG, damage - av)
            if hasattr(defender, 'max_hp') and defender.max_hp > 0:
                defender_is_player = getattr(defender, 'inventory', None) is not None and hasattr(defender, 'xp')
                attacker_is_player = getattr(attacker, 'inventory', None) is not None and hasattr(attacker, 'xp')
                if defender_is_player:
                    damage = clamp_monster_damage(damage, defender.max_hp)
                elif attacker_is_player:
                    damage = clamp_player_damage(damage, defender.max_hp)
        return CombatEvent(turn=0, attacker_name=attacker.name, defender_name=defender.name,
                         to_hit_bonus=attacker.to_hit_bonus,
                         target_ac=dv, target_dv=dv,
                         d20_roll=d10, d10_roll=d10,
                         total_roll=atk_total, result=result, damage=damage)
