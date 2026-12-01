"""What's driving your sleep score: personal correlations + qualifier breakdown."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

QUAL_RANK = {"EXCELLENT": 4, "GOOD": 3, "FAIR": 2, "POOR": 1}
QUAL_LABEL = {"sq_duration": "Duration", "sq_deep": "Deep sleep", "sq_rem": "REM sleep",
              "sq_light": "Light sleep", "sq_stress": "Stress during sleep", "sq_awake": "Awakenings",
              "sq_restless": "Restlessness"}

ADVICE = {
    "sq_duration": "Get into bed 30–45 min earlier. Work backwards from your wake time to an 8 h sleep opportunity.",
    "sq_deep": "Deep sleep suffers from late hard workouts, alcohol and a warm room. After an evening workout, eat "
               "dinner early, cool the bedroom to 18–20 °C (65–68 °F), and leave 2+ hours between the run and bed.",
    "sq_rem": "REM is concentrated late in the night. Short nights and alcohol cut it first. Keep a consistent wake time.",
    "sq_stress": "High overnight stress means your body hasn't wound down. Try a 10 min wind-down "
                 "(no screens, slow breathing at about 6 breaths/min), no caffeine after noon, and no alcohol within 3 h of bed.",
    "sq_awake": "Frequent awakenings: limit fluids in the last hour, keep the room dark and cool, and avoid "
                "alcohol, which fragments the second half of the night.",
    "sq_restless": "Restlessness often follows late intense exercise or big late meals. Try a lighter dinner and "
                   "gentle mobility before bed.",
}


@dataclass
class SleepResult:
    last: dict
    avg14: dict
    weak: list[tuple[str, str, str]]           # (label, qualifier, advice)
    drivers: list[dict] = field(default_factory=list)
    bedtime_sd_min: float | None = None
    bedtime_median: float | None = None
    debt_7d_h: float | None = None


def _hhmm(h: float | None) -> str:
    if h is None or pd.isna(h):
        return "–"
    h = h % 24
    hh, mm = int(h), int(round((h % 1) * 60)) % 60
    ampm = "am" if hh < 12 else "pm"
    return f"{(hh % 12) or 12}:{mm:02d} {ampm}"


def analyze(daily: pd.DataFrame, acts: pd.DataFrame, today: pd.Timestamp) -> SleepResult:
    d = daily.loc[:today].copy()
    s = d.dropna(subset=["sleep_score"])
    last_row = s.iloc[-1] if not s.empty else pd.Series(dtype=float)
    last = {k: last_row.get(k) for k in ("sleep_score", "sleep_h", "deep_h", "rem_h", "light_h", "awake_h",
                                         "awake_count", "sleep_stress", "bedtime_h", "waketime_h",
                                         "sleep_need_h", "sleep_feedback")}
    last["date"] = s.index[-1] if not s.empty else None
    tail = s.tail(14)
    avg14 = {k: tail[k].mean() for k in ("sleep_score", "sleep_h", "deep_h", "rem_h", "awake_h", "sleep_stress")
             if k in tail}

    # weakest sub-scores, judged over the last 14 nights (one bad night is noise)
    weak = []
    for col, label in QUAL_LABEL.items():
        if col not in tail:
            continue
        ranks = tail[col].map(QUAL_RANK).dropna()
        if len(ranks) >= 5 and ranks.mean() < 2.6:
            share = (ranks <= 2).mean()
            weak.append((label, f"fair/poor on {share:.0%} of the last 14 nights", ADVICE[col]))
    weak.sort(key=lambda x: x[1], reverse=True)

    # bedtime: hours after noon so 11pm and 1am are comparable
    bt = (s["bedtime_h"] - 12) % 24
    bt_recent = bt.tail(14)
    bedtime_sd = float(bt_recent.std() * 60) if len(bt_recent) >= 5 else None
    bedtime_med = float((bt.tail(30).median() + 12) % 24) if len(bt) else None

    # candidate drivers over the last 120 nights
    window = s.tail(120).copy()
    window["bt"] = (window["bedtime_h"] - 12) % 24
    prev = pd.DataFrame(index=window.index)  # attributes of the day *before* the night (sleep is keyed to wake date)
    prev_day = window.index - pd.Timedelta(days=1)
    prev["stress"] = daily["stress_avg"].reindex(prev_day).values
    prev["steps"] = daily["steps"].reindex(prev_day).values
    late_hard, late_any, load = [], [], []
    for night, bed_h in zip(window.index, window["bedtime_h"], strict=False):
        day = night - pd.Timedelta(days=1)
        a = acts[acts["date"] == day]
        if a.empty or pd.isna(bed_h):
            late_any.append(False)
            late_hard.append(False)
            load.append(0)
            continue
        bed = day + pd.Timedelta(hours=bed_h if bed_h > 12 else bed_h + 24)
        gap_h = (bed - a["end"]).dt.total_seconds() / 3600
        ev = a[(gap_h < 3.5) & (gap_h > -1)]
        late_any.append(not ev.empty)
        late_hard.append(bool(((ev["te_aer"].fillna(0) >= 3) | (ev["load"].fillna(0) >= 100)).any()))
        load.append(float(a["load"].fillna(0).sum()))
    prev["late_any"], prev["late_hard"], prev["load"] = late_any, late_hard, load

    drivers = []

    def compare(name: str, mask: pd.Series, advice: str, min_n: int = 6):
        mask = mask.fillna(False).astype(bool)
        a, b = window.loc[mask, "sleep_score"], window.loc[~mask, "sleep_score"]
        if len(a) >= min_n and len(b) >= min_n:
            diff = float(a.mean() - b.mean())
            pooled = np.sqrt((a.var() + b.var()) / 2) or 1
            hrv_a = window.loc[mask, "hrv"].mean() if "hrv" in window else np.nan
            hrv_b = window.loc[~mask, "hrv"].mean() if "hrv" in window else np.nan
            drivers.append(dict(factor=name, n=int(len(a)), diff=diff, effect=diff / pooled,
                                hrv_diff=float(hrv_a - hrv_b) if pd.notna(hrv_a) and pd.notna(hrv_b) else None,
                                advice=advice))

    med_bt = window["bt"].median()
    compare("Hard workout within 3.5 h of bed", prev["late_hard"],
            "If evening workouts are fixed, protect sleep after them: eat a carb + protein dinner soon after, have a cool shower, "
            "and keep the same bedtime. Expect a slightly lower score on those nights.")
    compare("Any workout within 3.5 h of bed", prev["late_any"] & ~prev["late_hard"],
            "Easy evening sessions matter less. Run your own easy runs in the morning when you can.")
    compare(f"Bedtime 45+ min later than usual ({_hhmm(med_bt + 12)})", window["bt"] > med_bt + 0.75,
            "Late nights cost you the most. Set a 'screens off' alarm 45 min before your usual bedtime.")
    compare("High-stress day (top 25%)", prev["stress"] > np.nanpercentile(prev["stress"].dropna(), 75)
            if prev["stress"].notna().sum() > 10 else pd.Series(False, index=window.index),
            "On stressful days, plan a deliberate wind-down: a walk after dinner, a 5-min breathing session, and no work email in bed.")
    compare("Big training-load day (top 25%)", prev["load"] > np.nanpercentile(prev["load"], 75)
            if (prev["load"] > 0).sum() > 10 else pd.Series(False, index=window.index),
            "Hard days need more sleep. Go to bed 30 min earlier after hard sessions and long runs.")
    compare("Weekend night (Fri/Sat)", pd.Series(window.index.day_of_week.isin([5, 6]), index=window.index),
            "Keep weekend wake time within 1 h of weekdays to avoid 'social jet lag'.")
    compare("Low-movement day (<6k steps)", prev["steps"] < 6000,
            "Even on rest days, a 20–30 min walk helps sleep pressure build.")
    drivers.sort(key=lambda x: x["diff"])  # most negative (harmful) first

    need = d["sleep_need_h"].tail(7) if "sleep_need_h" in d else None
    target = need.mean() if need is not None and need.notna().any() else 8.0
    debt = float((target - d["sleep_h"].tail(7)).clip(lower=0).sum()) if d["sleep_h"].tail(7).notna().any() else None
    return SleepResult(last, avg14, weak, drivers, bedtime_sd, bedtime_med, debt)


hhmm = _hhmm
