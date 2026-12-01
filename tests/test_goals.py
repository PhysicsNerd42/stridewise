import pytest

from stridewise import goals

BASE = {"race_name": "Test Half", "race_distance": "Half Marathon", "race_date": "2027-03-14",
        "units": "metric", "units_before": "metric", "weight_rate": "0.25", "run_days_goal": "5",
        "daily_time": "06:30", "has_group": "1",
        "role_Sun": "long", "role_Tue": "group", "role_Thu": "easy", "role_Mon": "easy"}


def apply(start=None, **over):
    return goals.apply_form(start or {}, {**BASE, **over})


def test_schedule_from_day_roles():
    s = apply(quality_day="Thu", strength_Mon="B")
    sch = s["schedule"]
    assert sch["group_days"] == ["Tue"]
    assert list(sch["own_run_days"]) == ["Sun", "Mon", "Thu"]  # long run first so it's never trimmed
    assert sch["run_days_target"] == 4
    assert sch["quality_day"] == "Thu"
    assert sch["strength_days"] == {"Mon": "B"} and sch["strength_days_target"] == 1


def test_without_group_runs_group_days_become_own_runs():
    sch = apply(has_group="")["schedule"]
    assert sch["group_days"] == []
    assert sch["own_run_days"]["Tue"] == "easy"


def test_quality_day_must_be_an_own_easy_day():
    assert apply(quality_day="Tue")["schedule"]["quality_day"] == "Mon"


def test_blank_weight_means_no_goal():
    assert apply(weight="")["goals"]["weight"] is None


def test_switching_units_converts_the_weight_goal():
    s = apply(weight="80", weight_rate="0.25", units="imperial", units_before="metric")
    assert s["units"] == "imperial"
    assert s["goals"]["weight"] == pytest.approx(176.37, abs=0.01)
    assert s["goals"]["weight_loss_per_week"] == pytest.approx(0.55, abs=0.01)


def test_form_does_not_modify_the_settings_it_was_given():
    start = {"schedule": {"group_days": ["Sat"]}}
    apply(start)
    assert start == {"schedule": {"group_days": ["Sat"]}}


@pytest.mark.parametrize("over, msg", [
    ({"role_Wed": "long"}, "at most one long"),
    ({"role_Sun": "rest", "role_Tue": "rest", "role_Thu": "rest", "role_Mon": "rest"}, "at least one"),
    ({"timezone": "Mars/Olympus"}, "Unknown time zone"),
    ({"daily_time": "7am"}, "06:30"),
])
def test_bad_input_is_rejected(over, msg):
    with pytest.raises(ValueError, match=msg):
        apply(**over)
