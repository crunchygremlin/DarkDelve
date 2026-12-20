"""Tests for the Guardian's containment/denial ledger."""

from src.domain.value_objects.guardian_ledger import (
    BASE_DENIAL, DENIAL_FLOOR, TOTAL, GuardianLedger,
    defense_shift_for_pressure, power_shift_for_pressure,
)


def test_ledger_transfers_not_creates():
    for stones in range(0, 20):
        ledger = GuardianLedger(stones_taken=stones)
        assert ledger.containment_need + ledger.denial == TOTAL
        assert ledger.denial >= DENIAL_FLOOR


def test_pressure_starts_full_and_falls_to_the_floor():
    assert GuardianLedger(0).pressure == 1.0
    assert GuardianLedger(0).denial == BASE_DENIAL
    assert GuardianLedger(6).pressure < 0.2
    assert GuardianLedger(8).denial == DENIAL_FLOOR
    # Containment is capped, so extra stones cannot drain the garrison further.
    assert GuardianLedger(20).denial == DENIAL_FLOOR


def test_negative_stones_are_ignored():
    assert GuardianLedger(-3).pressure == 1.0


def test_shifts_are_bounded():
    assert power_shift_for_pressure(1.0) == 0
    assert defense_shift_for_pressure(1.0) == 0
    assert power_shift_for_pressure(0.18) == -4
    assert defense_shift_for_pressure(0.18) == -3
