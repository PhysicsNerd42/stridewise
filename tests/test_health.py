"""Sick indicator calibration, check-in override and HRV trend."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from stridewise import checkin, health


def test_thresholds_are_the_calibrated_values():
    # Calibrated on a confirmed illness in real data (see health.py). Change only with a new calibration.
    assert health.THRESHOLDS == {"watch": 2.5, "possible": 4.5, "likely": 7.0}


def _synthetic(days=60, spike_from=None):
    rng = np.random.default_rng(0)
    idx = pd.date_range("2026-01-01", periods=days, freq="D")
    d = pd.DataFrame(index=idx)
    d["sleep_resp"] = 14 + rng.normal(0, 0.4, days)
    d["rhr"] = 55 + rng.normal(0, 1, days)
    d["sleep_hr"] = 58 + rng.normal(0, 1.5, days)
    d["hrv"] = 50 + rng.normal(0, 3, days)
    if spike_from is not None:
        d.iloc[spike_from:, d.columns.get_loc("sleep_resp")] += 2.5
        d.iloc[spike_from:, d.columns.get_loc("rhr")] += 7
        d.iloc[spike_from:, d.columns.get_loc("sleep_hr")] += 9
        d.iloc[spike_from:, d.columns.get_loc("hrv")] -= 15
    acts = pd.DataFrame(columns=["date", "load", "te_aer", "kind", "duration_min"])
    return d, acts


def test_quiet_baseline_is_healthy():
    d, a = _synthetic()
    assert health.sick_indicator(d, a).status_key == "healthy"


def test_clear_illness_pattern_flags_likely():
    d, a = _synthetic(spike_from=57)
    r = health.sick_indicator(d, a)
    assert r.status_key == "likely"
    assert r.drivers[0]["contribution"] > 0



def _subj(sick, from_y=False):
    tbl = pd.DataFrame({"rpe": [None], "legs": [None], "energy": [None], "stress": [None],
                        "sick": [sick], "note": [""]}, index=pd.DatetimeIndex([pd.Timestamp("2026-03-01")]))
    day = date(2026, 3, 2) if from_y else date(2026, 3, 1)
    return checkin.interpret(tbl, day)


@pytest.mark.parametrize("sick,expected", [("none", "healthy"), ("above", "watch"), ("below", "likely")])
def test_checkin_overrides_sensors(sick, expected):
    d, a = _synthetic()
    r = health.apply_checkin(health.sick_indicator(d, a), _subj(sick))
    assert r.status_key == expected


def test_checkin_never_downgrades_sensor_warning():
    d, a = _synthetic(spike_from=57)
    r = health.apply_checkin(health.sick_indicator(d, a), _subj("above"))
    assert r.status_key == "likely"


def test_hrv_trend_uses_7_day_average():
    idx = pd.date_range("2026-01-01", periods=70, freq="D")
    d = pd.DataFrame({"hrv": [50.0] * 63 + [40.0] * 7}, index=idx)
    d["hrv_bal_low"], d["hrv_bal_high"] = 45.0, 58.0
    t = health.hrv_trend(d, idx[-1])
    assert t["avg7"] == pytest.approx(40)
    assert t["status"] == "below" and t["days_below"] >= 3
    # one bad night alone does not drag the 7-day average below normal
    d2 = pd.DataFrame({"hrv": [50.0] * 69 + [30.0]}, index=idx)
    d2["hrv_bal_low"], d2["hrv_bal_high"] = 45.0, 58.0
    assert health.hrv_trend(d2, idx[-1])["status"] == "normal"
