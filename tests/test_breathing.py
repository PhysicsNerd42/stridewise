import pandas as pd

from stridewise import breathing as B

H = 3_600_000
T0 = 1_795_405_200_000  # an hour boundary (GMT ms)


class FakeStore:
    def __init__(self, data):
        self.data = data

    def all(self, endpoint):
        return iter(self.data.get(endpoint, []))


def _sleep(day, start, end, sev="NONE", low=88, avg=95):
    return (day, {"sleepStartTimestampGMT": start, "sleepEndTimestampGMT": end,
                  "sleepStartTimestampLocal": start - 5 * H, "breathingDisruptionSeverity": sev,
                  "averageSpO2Value": avg, "lowestSpO2Value": low, "averageRespirationValue": 13,
                  "lowestRespirationValue": 8, "highestRespirationValue": 18,
                  "sleepScores": {"overall": {"value": 80}}})


def test_hourly_window_spans_two_calendar_records_and_uses_midpoints():
    # sleep starts 20 min before T0 and ends 7 h 50 min after; hourly points come from two calendar records
    start, end = T0 - 20 * 60_000, T0 + 7 * H + 50 * 60_000
    before = [[T0 - 2 * H, 99, 0], [T0 - H, 96, 0]]           # both hours end before (or mid-way before) sleep starts
    after = [[T0 + i * H, v, 0] for i, v in enumerate([95, 89, 88, 94, 95, 96, 95, 93, 97])]  # T0 to T0+8h
    st = FakeStore({"sleep_summary": [_sleep("2026-11-23", start, end)],
                    "spo2": [("2026-11-22", {"spO2HourlyAverages": before}),
                             ("2026-11-23", {"spO2HourlyAverages": after})]})
    df, hourly = B.nightly(st)
    s = hourly[pd.Timestamp("2026-11-23")]
    assert len(s) == 8                       # T0 to T0+7h; the hour before T0 and T0+8h fail the midpoint rule
    assert s.index[0] == pd.Timestamp(T0 - 5 * H, unit="ms")  # shifted to local time
    row = df.loc["2026-11-23"]
    assert row["hr_min"] == 88 and row["low_hours"] == 2 and row["flag"] == 0


def _result(**kw):
    r = B.BreathingResult(pd.DataFrame(), n30=30, flagged30=5, hourly_nights30=25)
    for k, v in kw.items():
        setattr(r, k, v)
    return r


def test_verdict_levels():
    assert B.verdict(_result())[0] == "good"
    assert B.verdict(_result(flagged30=16))[0] == "warning"          # flagged on most nights
    assert B.verdict(_result(mod_high30=1))[0] == "warning"
    assert B.verdict(_result(sustained30=2))[0] == "warning"
    assert B.verdict(_result(mod_high30=3))[0] == "serious"
    assert B.verdict(_result(n30=0))[0] == "info"


def test_good_verdict_never_claims_apnea_is_ruled_out():
    body = B.verdict(_result())[2]
    assert "can't rule out sleep apnea" in body
    assert "can't be checked" in B.verdict(_result(hourly_nights30=0))[2]


def test_sustained_lows_compare_against_your_own_history():
    usual = B.verdict(_result(sustained30=5, hourly_nights30=28, sustained_rate_prior=0.18))
    assert usual[0] == "warning" and "not a new change" in usual[2]
    new = B.verdict(_result(sustained30=12, hourly_nights30=28, sustained_rate_prior=0.18))
    assert new[0] == "serious" and "up from about 5" in new[2]
