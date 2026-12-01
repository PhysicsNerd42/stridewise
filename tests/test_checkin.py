"""Check-in storage, scoring and the return-to-run rule."""

from datetime import date, timedelta

import pytest

from stridewise import checkin
from stridewise.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    yield s
    s.close()


def test_save_and_load_round_trip(store):
    c = checkin.CheckIn(date(2026, 11, 11), rpe=6, legs=2, energy=4, stress=3, sick="above", note="sore throat")
    checkin.save(store, c)
    assert checkin.get(store, c.day) == c
    assert len(checkin.load(store)) == 1


def test_validation_rejects_out_of_range(store):
    with pytest.raises(ValueError):
        checkin.save(store, checkin.CheckIn(date(2026, 11, 11), legs=7))
    with pytest.raises(ValueError):
        checkin.save(store, checkin.CheckIn(date(2026, 11, 11), sick="flu"))


def test_wellness_score_bounds():
    assert checkin.wellness_score(checkin.CheckIn(date.today(), legs=1, energy=5, stress=1)) == 100
    assert checkin.wellness_score(checkin.CheckIn(date.today(), legs=5, energy=1, stress=5)) == 0
    assert checkin.wellness_score(checkin.CheckIn(date.today())) is None


def test_sick_carries_over_one_day_only(store):
    t = date(2026, 11, 11)
    checkin.save(store, checkin.CheckIn(t - timedelta(days=1), sick="above"))
    assert checkin.interpret(checkin.load(store), t).sick == "above"
    assert checkin.interpret(checkin.load(store), t + timedelta(days=1)).sick == "none"


def test_easy_days_equal_sick_days(store):
    t = date(2026, 11, 11)
    for i in (4, 3, 2):  # sick Nov 7–9
        checkin.save(store, checkin.CheckIn(t - timedelta(days=i), sick="below"))
    checkin.save(store, checkin.CheckIn(t - timedelta(days=1), sick="none"))
    s = checkin.interpret(checkin.load(store), t)
    assert s.sick == "none"
    assert s.easy_until == date(2026, 11, 12)  # 3 sick days, so easy through Nov 12
    assert checkin.interpret(checkin.load(store), date(2026, 11, 13)).easy_until is None
