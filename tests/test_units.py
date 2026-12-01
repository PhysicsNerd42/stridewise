import pytest

from stridewise.units import Units


def test_imperial_and_metric_distance():
    assert Units("imperial").distance(16.09344) == pytest.approx(10.0)
    assert Units("metric").distance(10.0) == 10.0


def test_pace_in_both_units():
    # 5:00 per km is 8:03 per mile
    assert Units("metric").pace(300) == "5:00" and Units("metric").pace_alt(300) == "8:03"
    assert Units("imperial").pace(300) == "8:03" and Units("imperial").pace_alt(300) == "5:00"


def test_weight_round_trip():
    kg = Units("metric")
    assert kg.weight(kg.to_lb(80)) == pytest.approx(80)
    assert kg.to_lb(1) == pytest.approx(2.20462, abs=1e-5)
