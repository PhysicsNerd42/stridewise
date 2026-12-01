"""Lock the Daniels calibration (book's VDOT 51 worked example and race table)."""

import pytest

from stridewise import daniels as D

MI = 1.609344


def per_mile(sec_per_km: float) -> float:
    return sec_per_km * MI


def test_vdot51_training_paces_match_book():
    p = D.paces(51)
    assert per_mile(p.t) == pytest.approx(6 * 60 + 44, abs=2)   # T 6:44/mi
    assert per_mile(p.m) == pytest.approx(7 * 60 + 9, abs=2)    # M 7:09/mi
    assert per_mile(p.i) == pytest.approx(6 * 60 + 12, abs=3)   # I 6:12/mi
    assert p.e_fast < p.e_slow                                  # E is a range, fast end first
    assert p.r < p.i < p.t < p.m < p.e_fast                     # zones in order


def test_race_table_vdot51():
    assert D.race_time(51, 5000) == pytest.approx(19 + 36 / 60, abs=0.1)


def test_vdot_round_trip():
    for v in (35, 40, 45, 51, 60):
        for dist in (5000, 10000, 21097.5):
            assert D.vdot_from_race(dist, D.race_time(v, dist)) == pytest.approx(v, abs=0.1)

