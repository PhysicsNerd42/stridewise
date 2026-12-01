from datetime import date

from stridewise import plan


def cfg(race_date=None, base_end=None):
    return {"goals": {"race": {"name": "Spring 10K", "date": race_date}, "base_phase_end": base_end}}


def test_no_race_stays_in_base():
    phase, note, _ = plan.phase_for(date(2027, 1, 10), cfg())
    assert phase == "base"
    assert "Goals page" in note


def test_race_block_defaults_to_12_weeks_out():
    race = "2027-04-04"
    assert plan.phase_for(date(2027, 1, 3), cfg(race))[0] == "base"     # 13 weeks out
    phase, note, week = plan.phase_for(date(2027, 1, 12), cfg(race))   # inside the 12-week block
    assert phase == "race" and week == 1 and "Spring 10K block" in note
    assert plan.phase_for(date(2027, 4, 1), cfg(race))[0] == "prerace"
    assert plan.phase_for(date(2027, 4, 10), cfg(race))[0] == "recovery"


def test_explicit_base_phase_end_wins():
    phase, _, _ = plan.phase_for(date(2027, 2, 1), cfg("2027-04-04", "2027-02-15"))
    assert phase == "base"
