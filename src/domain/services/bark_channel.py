"""Bark routing: who hears an order, who obeys it, and what a dead link costs.

Audibility reuses the perception model mobs already have (``hearing_range``,
``noise_sensitivity``, ``ignore_walls_hearing``); nothing here invents a second
hearing system. Orders run down the chain and hold until replaced; reports run
up it with a one-turn delay and expire.
"""

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from src.domain.value_objects.bark import Bark, BarkKind

__all__ = ["BarkChannel", "line_clear", "DEFAULT_EARSHOT", "REPORT_LIFETIME"]

DEFAULT_EARSHOT = 8
# A delivered report stays useful for this many turns.
REPORT_LIFETIME = 2


def line_clear(x0: int, y0: int, x1: int, y1: int, dungeon_map) -> bool:
    """True when no wall sits between the two tiles (walls block sound)."""
    if dungeon_map is None:
        return True
    dx, dy = abs(x1 - x0), abs(y1 - y0)
    step_x = 1 if x0 < x1 else -1
    step_y = 1 if y0 < y1 else -1
    err = dx - dy
    x, y = x0, y0
    while (x, y) != (x1, y1):
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x += step_x
        if e2 < dx:
            err += dx
            y += step_y
        if (x, y) == (x1, y1):
            break
        try:
            if bool(dungeon_map[x, y]):
                return False
        except (IndexError, TypeError, ValueError):
            return False
    return True


@dataclass(frozen=True)
class _Fact:
    """A report the leader is acting on, and when it goes stale."""

    bark: Bark
    expires_turn: int


class BarkChannel:
    """Command chains, earshot routing, and the intel leaders act on."""

    def __init__(self, earshot: int = DEFAULT_EARSHOT):
        self.earshot = earshot
        self.turn = 0
        self._chains: Dict[str, List[str]] = {}
        self._leader_of: Dict[str, str] = {}
        self._orders: Dict[str, Bark] = {}
        self._last_order: Dict[str, Bark] = {}
        self._pending: List[Tuple[str, Bark, int]] = []
        self._facts: Dict[str, _Fact] = {}

    # -- chain of command ------------------------------------------------
    def register_chain(self, leader_id: str, subordinate_ids: Iterable[str]) -> None:
        """Register leader -> subordinates; one link per turn by construction."""
        members = [sub for sub in subordinate_ids if sub != leader_id]
        self._chains[leader_id] = members
        for sub_id in members:
            self._leader_of[sub_id] = leader_id

    def leader_ids(self) -> List[str]:
        return list(self._chains)

    def squad_of(self, leader_id: str) -> List[str]:
        return list(self._chains.get(leader_id, []))

    def silence(self, leader_id: str) -> None:
        """Remove a leader: everything below it stops receiving orders."""
        for sub_id in self._chains.pop(leader_id, []):
            if self._leader_of.get(sub_id) == leader_id:
                self._leader_of.pop(sub_id, None)
            self._last_order.pop(sub_id, None)
        self._orders.pop(leader_id, None)
        self._facts.pop(leader_id, None)
        self._pending = [p for p in self._pending if p[0] != leader_id]

    def prune(self, alive_ids: Iterable[str]) -> None:
        """Drop dead speakers and dead listeners from every chain."""
        alive = set(alive_ids)
        for leader_id in [lid for lid in self._chains if lid not in alive]:
            self.silence(leader_id)
        for sub_id in [sid for sid in self._leader_of if sid not in alive]:
            self._leader_of.pop(sub_id, None)
            self._last_order.pop(sub_id, None)
        self._pending = [
            p for p in self._pending if p[0] in alive and p[1].speaker_id in alive
        ]
        self._facts = {lid: fact for lid, fact in self._facts.items() if lid in alive}

    # -- audibility ------------------------------------------------------
    def in_earshot(self, speaker, listener, dungeon_map) -> bool:
        """Whether ``listener`` hears ``speaker``: range, then walls."""
        if speaker is None or listener is None:
            return False
        try:
            distance = max(
                abs(speaker.x - listener.x), abs(speaker.y - listener.y)
            )
        except (AttributeError, TypeError):
            return False
        if distance > self._hearing_range(listener):
            return False
        if self._hears_through_walls(listener):
            return True
        return line_clear(speaker.x, speaker.y, listener.x, listener.y, dungeon_map)

    def route(self, bark: Bark, entities, dungeon_map) -> List[str]:
        """Return the ids of living entities that hear this bark."""
        speaker = None
        for entity in entities:
            if getattr(entity, "id", None) == bark.speaker_id:
                speaker = entity
                break
        if speaker is None:
            return []
        listeners = []
        for entity in entities:
            if getattr(entity, "id", None) == bark.speaker_id:
                continue
            if not getattr(entity, "is_alive", True):
                continue
            if self.in_earshot(speaker, entity, dungeon_map):
                listeners.append(entity.id)
        return listeners

    def _hearing_range(self, listener) -> float:
        modifiers = self._modifiers(listener)
        if modifiers is None:
            return float(self.earshot)
        range_ = float(getattr(modifiers, "hearing_range", self.earshot))
        sensitivity = float(getattr(modifiers, "noise_sensitivity", 1.0))
        return range_ * sensitivity

    def _hears_through_walls(self, listener) -> bool:
        modifiers = self._modifiers(listener)
        return bool(getattr(modifiers, "ignore_walls_hearing", False))

    @staticmethod
    def _modifiers(listener):
        getter = getattr(listener, "get_component", None)
        if not callable(getter):
            return None
        try:
            component = getter("perception")
        except Exception:
            return None
        return getattr(component, "modifiers", None)

    # -- orders down -----------------------------------------------------
    def issue_order(self, bark: Bark, listeners: Iterable[str]) -> List[str]:
        """Apply an order to the listeners that belong to the speaker's squad.

        Listeners outside the chain still hear the bark (the player learns the
        language that way) but they do not obey it.
        """
        if bark.kind is not BarkKind.ORDER:
            raise ValueError("issue_order expects an order bark")
        self._orders[bark.speaker_id] = bark
        applied = []
        for sub_id in listeners:
            if self._leader_of.get(sub_id) != bark.speaker_id:
                continue
            self._last_order[sub_id] = bark
            applied.append(sub_id)
        return applied

    def order_for(self, subordinate_id: str) -> Optional[Bark]:
        """The order this subordinate is currently under, if it heard one."""
        return self._last_order.get(subordinate_id)

    def last_order_of(self, leader_id: str) -> Optional[Bark]:
        """The last order this leader barked (orders hold until replaced)."""
        return self._orders.get(leader_id)

    # -- reports up ------------------------------------------------------
    def report(self, bark: Bark, leader_id: str, *, speaker_can_see: bool) -> bool:
        """Queue a report for delivery next turn.

        B1: a report may carry only what its speaker perceived, so a contact
        report from a subordinate that cannot see the player is rejected.
        """
        if bark.kind is not BarkKind.REPORT:
            raise ValueError("report expects a report bark")
        if self._leader_of.get(bark.speaker_id) != leader_id:
            return False
        if bark.action == "contact" and not speaker_can_see:
            return False
        self._pending.append((leader_id, bark, self.turn + 1))
        return True

    def fact_for(self, leader_id: str) -> Optional[Bark]:
        """The report this leader is acting on, if any is still fresh."""
        fact = self._facts.get(leader_id)
        return fact.bark if fact is not None else None

    def tick(self) -> None:
        """Advance a turn: deliver due reports, then expire stale ones."""
        self.turn += 1
        due = [p for p in self._pending if p[2] <= self.turn]
        self._pending = [p for p in self._pending if p[2] > self.turn]
        for leader_id, bark, _deliver_turn in due:
            self._facts[leader_id] = _Fact(bark, self.turn + REPORT_LIFETIME)
        self._facts = {
            leader_id: fact
            for leader_id, fact in self._facts.items()
            if fact.expires_turn > self.turn
        }
