"""Breathing & blood-oxygen screening from the watch's overnight data.

This is a screening view, not a sleep study. What the Personal API gives us per night:

- Garmin's own "breathing variations" flag (`breathingDisruptionSeverity`: NONE / LOW / MODERATE / HIGH),
- the night's average and single lowest SpO2 reading,
- hourly SpO2 averages (Garmin keeps these from Jul 2026 on; no minute-level readings are exposed),
- breathing-rate average / low / high.

Apnea is scored by counting brief 3–4% oxygen dips per hour (ODI). Hourly averages smooth those
dips away, so we can't compute an ODI. What hourly data *can* show is whether a low reading was
a one-off blip (lying on the arm, loose strap) or oxygen stayed low for hours.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .store import Store

SEVERITY = {"NONE": 0, "LOW": 1, "MODERATE": 2, "HIGH": 3}
SEVERITY_LABEL = {0: "none", 1: "low", 2: "moderate", 3: "high"}
LOW_HOURLY = 90.0      # an hourly *average* at or below this means oxygen stayed low, not a blip
SUSTAINED_HOURS = 2    # this many such hours in one night = a "sustained low" night
WINDOW = 30            # days in the "recent" window
PRIOR = 90             # days before that used as your normal


@dataclass
class BreathingResult:
    nights: pd.DataFrame  # per night: flag, spo2_avg, spo2_low, hr_min, low_hours, hours, resp, resp_low, sleep_score
    last_night: pd.Timestamp | None = None
    last_hourly: pd.Series = field(default_factory=lambda: pd.Series(dtype=float))  # local time -> hourly SpO2
    n30: int = 0                      # nights with a breathing flag value in the last 30 days
    flagged30: int = 0                # of those, nights flagged LOW or worse
    flag_rate_prior: float | None = None
    mod_high30: int = 0
    sustained30: int = 0
    sustained_rate_prior: float | None = None  # share of prior nights (with hourly data) that were sustained-low
    hourly_nights30: int = 0          # nights with hourly SpO2 in the last 30 days
    avg30: float | None = None
    avg_prior: float | None = None
    score_gap: float | None = None    # sleep score on flagged nights minus unflagged nights
    level: str = "info"
    headline: str = ""
    body: str = ""

    @property
    def flag_rate30(self) -> float | None:
        return self.flagged30 / self.n30 if self.n30 else None


def _hourly_points(store: Store) -> dict[int, float]:
    """All hourly SpO2 averages keyed by hour-start (GMT epoch ms). Later records overwrite earlier ones."""
    pts: dict[int, float] = {}
    for _, d in store.all("spo2"):
        if not isinstance(d, dict):
            continue
        for row in d.get("spO2HourlyAverages") or []:
            if isinstance(row, list) and len(row) >= 2 and row[0] and row[1]:
                pts[int(row[0])] = float(row[1])
    return pts


def nightly(store: Store) -> tuple[pd.DataFrame, dict[pd.Timestamp, pd.Series]]:
    """Per-night table plus each night's hourly SpO2 (local time index) inside the sleep window."""
    pts = _hourly_points(store)
    keys = sorted(pts)
    rows, hourly = [], {}
    for day, s in store.all("sleep_summary"):
        if not isinstance(s, dict):
            continue
        start, end = s.get("sleepStartTimestampGMT"), s.get("sleepEndTimestampGMT")
        sev = s.get("breathingDisruptionSeverity")
        r = {"date": pd.Timestamp(day), "flag": SEVERITY.get(sev) if sev else None,
             "spo2_avg": s.get("averageSpO2Value"), "spo2_low": s.get("lowestSpO2Value"),
             "resp": s.get("averageRespirationValue"), "resp_low": s.get("lowestRespirationValue"),
             "resp_high": s.get("highestRespirationValue"),
             "sleep_score": (s.get("sleepScores") or {}).get("overall", {}).get("value"),
             "hr_min": None, "low_hours": None, "hours": 0}
        if start and end and keys:
            offset = (s.get("sleepStartTimestampLocal") or start) - start
            # an hour counts toward the night when its midpoint falls inside the sleep window
            inside = [k for k in keys if start <= k + 1_800_000 <= end]
            if inside:
                ser = pd.Series({pd.Timestamp(k + offset, unit="ms"): pts[k] for k in inside}).sort_index()
                hourly[r["date"]] = ser
                r.update(hr_min=float(ser.min()), low_hours=int((ser <= LOW_HOURLY).sum()), hours=len(ser))
        rows.append(r)
    if not rows:
        return pd.DataFrame(), hourly
    df = pd.DataFrame(rows).set_index("date").sort_index()
    return df, hourly


def analyze(store: Store, today: pd.Timestamp) -> BreathingResult:
    df, hourly = nightly(store)
    if df.empty:
        return BreathingResult(df, headline="No sleep data yet.")
    df = df.loc[:today]
    res = BreathingResult(df)
    recent = df.loc[today - pd.Timedelta(days=WINDOW - 1):]
    prior = df.loc[today - pd.Timedelta(days=WINDOW + PRIOR - 1): today - pd.Timedelta(days=WINDOW)]

    f30, fpr = recent["flag"].dropna(), prior["flag"].dropna()
    res.n30, res.flagged30 = len(f30), int((f30 >= 1).sum())
    res.mod_high30 = int((f30 >= 2).sum())
    res.flag_rate_prior = float((fpr >= 1).mean()) if len(fpr) >= 20 else None
    res.hourly_nights30 = int((recent["hours"] > 0).sum())
    res.sustained30 = int((recent["low_hours"].fillna(0) >= SUSTAINED_HOURS).sum())
    ph = prior[prior["hours"] > 0]
    if len(ph) >= 20:
        res.sustained_rate_prior = float((ph["low_hours"] >= SUSTAINED_HOURS).mean())
    a30, apr = recent["spo2_avg"].dropna(), prior["spo2_avg"].dropna()
    res.avg30 = float(a30.mean()) if len(a30) >= 7 else None
    res.avg_prior = float(apr.mean()) if len(apr) >= 20 else None

    last120 = df.loc[today - pd.Timedelta(days=119):].dropna(subset=["flag", "sleep_score"])
    on, off = last120[last120["flag"] >= 1]["sleep_score"], last120[last120["flag"] == 0]["sleep_score"]
    if len(on) >= 6 and len(off) >= 6:
        res.score_gap = float(on.mean() - off.mean())

    with_hourly = [d for d in hourly if d <= today]
    if with_hourly:
        res.last_night = max(with_hourly)
        res.last_hourly = hourly[res.last_night]

    res.level, res.headline, res.body = verdict(res)
    return res


def verdict(r: BreathingResult) -> tuple[str, str, str]:
    """Screening verdict. Wording stays cautious on purpose: this can't diagnose or rule out apnea."""
    if not r.n30:
        return "info", "Not enough recent nights to screen", "Wear the watch to bed with Pulse Ox set to During Sleep."
    rate = r.flag_rate30 or 0
    reasons = []
    if r.mod_high30:
        reasons.append(f"{r.mod_high30} night{'s' if r.mod_high30 > 1 else ''} flagged moderate or high")
    if rate >= 0.5:
        reasons.append(f"breathing variations on {rate:.0%} of nights")
    sust_new = False
    if r.sustained30 >= SUSTAINED_HOURS:
        txt = f"{r.sustained30} of {r.hourly_nights30} nights with oxygen averaging ≤{LOW_HOURLY:.0f}% for {SUSTAINED_HOURS}+ hours"
        if r.sustained_rate_prior is not None and r.hourly_nights30:
            usual = r.sustained_rate_prior * r.hourly_nights30
            sust_new = r.sustained30 / r.hourly_nights30 > r.sustained_rate_prior + 0.15
            txt += (f", up from about {usual:.0f} in a usual month" if sust_new else
                    f", about your usual ({usual:.0f} in a typical month), so not a new change")
        reasons.append(txt)
    if r.avg30 is not None and r.avg30 < 93:
        reasons.append(f"average sleep SpO2 {r.avg30:.1f}%")
    doctor = ("Worth raising with your doctor, especially with snoring, gasping, unrefreshing sleep or daytime "
              "sleepiness. Only a sleep test can give a definite answer.")
    if r.mod_high30 >= 3 or (sust_new and r.sustained30 >= 5):
        return "serious", "Breathing pattern worth a doctor's look", "Last 30 days: " + "; ".join(reasons) + ". " + doctor
    if reasons:
        caveat = (" Wrist sensors often read 2–3 points low, so treat the oxygen numbers as approximate."
                  if r.sustained30 >= SUSTAINED_HOURS else "")
        return ("warning", "Some breathing signals to keep an eye on",
                "Last 30 days: " + "; ".join(reasons) + "." + caveat + " " + doctor)
    trend = ""
    if r.flag_rate_prior is not None and rate > r.flag_rate_prior + 0.15:
        trend = f" That's up from {r.flag_rate_prior:.0%} in the 90 days before, so watch the trend."
    hrs = (" Hourly oxygen never stayed low for hours." if r.hourly_nights30 else
           " (No hourly oxygen data in this window, so sustained lows can't be checked.)")
    return ("good", "No warning pattern in breathing or oxygen",
            f"Garmin flagged mild breathing variations on {r.flagged30} of {r.n30} recent nights and none were moderate "
            f"or high.{hrs}{trend} This is a screen and can't rule out sleep "
            "apnea. Symptoms such as loud snoring, gasping or daytime sleepiness matter more than the watch.")
