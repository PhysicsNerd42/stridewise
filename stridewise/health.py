"""Illness early-warning and daily readiness.

Sick indicator
--------------
Wearable studies of illness onset (e.g. Mishra et al., Nature Biomed Eng 2020; Radin et al.,
Lancet Digit Health 2020) show the most reliable early signs are a rise in resting / sleeping
heart rate, a rise in respiration rate during sleep, and a drop in HRV, often 1–3 days before
symptoms. We compare each night with *your own* robust baseline (median and MAD of days -35..-4,
so a developing illness doesn't contaminate its own baseline), weight each signal, and discount
the heart-based signals the morning after a hard workout (training produces similar shifts).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

# metric -> (direction that signals strain: +1 = higher is worse, weight, training-sensitive)
SIGNALS: dict[str, tuple[int, float, bool]] = {
    "sleep_resp": (+1, 1.3, False),
    "rhr": (+1, 1.0, True),
    "sleep_hr": (+1, 1.0, True),
    "hrv": (-1, 1.0, True),
    "sleep_stress": (+1, 0.6, True),
    "sleep_spo2": (-1, 0.5, False),
    "bb_max": (-1, 0.4, True),
}

LABELS = {
    "sleep_resp": "breathing rate during sleep",
    "rhr": "resting heart rate",
    "sleep_hr": "sleeping heart rate",
    "hrv": "overnight HRV",
    "sleep_stress": "stress during sleep",
    "sleep_spo2": "blood oxygen during sleep",
    "bb_max": "Body Battery recharge",
}

UNITS = {"sleep_resp": "brpm", "rhr": "bpm", "sleep_hr": "bpm", "hrv": "ms", "sleep_stress": "",
         "sleep_spo2": "%", "bb_max": ""}

# Calibrated on real data: the nights before a confirmed illness scored 5.8 to 10.2, while ~88% of ordinary
# days scored under 2.5.
THRESHOLDS = {"watch": 2.5, "possible": 4.5, "likely": 7.0}
STATUS_LEVELS = [  # (min score, key, label)
    (THRESHOLDS["likely"], "likely", "Likely sick or getting sick"),
    (THRESHOLDS["possible"], "possible", "Possible illness / heavy strain"),
    (THRESHOLDS["watch"], "watch", "Watch: body under extra strain"),
    (-1e9, "healthy", "Healthy"),
]


# Smallest believable day-to-day spread per metric. Garmin reports some of these as whole numbers
# (breathing rate, SpO2), which makes the measured spread unrealistically tiny.
MIN_SD = {"sleep_resp": 0.75, "rhr": 1.5, "sleep_hr": 2.0, "hrv": 4.0, "sleep_stress": 3.0,
          "sleep_spo2": 1.0, "bb_max": 8.0}


def robust_baseline(s: pd.Series, min_sd: float = 1.0, lo: int = 35, hi: int = 4) -> tuple[pd.Series, pd.Series]:
    """Rolling median and robust SD from days t-lo..t-hi."""
    shifted = s.shift(hi)
    win = lo - hi + 1
    med = shifted.rolling(win, min_periods=10).median()
    sd = shifted.rolling(win, min_periods=10).std()
    mad = (shifted - med).abs().rolling(win, min_periods=10).median() * 1.4826
    spread = pd.concat([mad, sd * 0.8], axis=1).max(axis=1)
    return med, spread.clip(lower=min_sd)


def hard_training_flag(daily: pd.DataFrame, acts: pd.DataFrame) -> pd.Series:
    """1.0 for mornings after a hard/long session (load ≥ 120 or aerobic TE ≥ 3.5 or ≥ 75 min run)."""
    flag = pd.Series(0.0, index=daily.index)
    if acts.empty:
        return flag
    hard = acts[(acts["load"].fillna(0) >= 120) | (acts["te_aer"].fillna(0) >= 3.5)
                | ((acts["kind"] == "run") & (acts["duration_min"] >= 75))]
    for d in hard["date"].unique():
        nxt = pd.Timestamp(d) + pd.Timedelta(days=1)
        if nxt in flag.index:
            flag[nxt] = 1.0
    return flag


@dataclass
class SickResult:
    table: pd.DataFrame  # per-day score + per-signal z
    today: pd.Timestamp
    score: float
    status_key: str
    status_label: str
    drivers: list[dict] = field(default_factory=list)
    trend: list[float] = field(default_factory=list)
    reported: str = "none"  # from the daily check-in (none | above | below)


def sick_indicator(daily: pd.DataFrame, acts: pd.DataFrame) -> SickResult:
    df = pd.DataFrame(index=daily.index)
    hard = hard_training_flag(daily, acts)
    contrib = pd.DataFrame(index=daily.index)
    for m, (direction, weight, train_sensitive) in SIGNALS.items():
        if m not in daily or daily[m].notna().sum() < 14:
            continue
        s = daily[m].astype(float)
        med, sd = robust_baseline(s, MIN_SD.get(m, 1.0))
        z = (s - med) / sd * direction
        df[f"z_{m}"] = z
        df[f"base_{m}"] = med
        c = (z - 0.5).clip(lower=0, upper=3) * weight
        if train_sensitive:
            c = c * (1 - 0.5 * hard)
        contrib[m] = c
    raw = contrib.sum(axis=1, min_count=1)
    # illness persists; a single odd night matters less than two in a row
    df["score_raw"] = raw
    df["score"] = 0.6 * raw + 0.4 * raw.shift(1).fillna(raw)
    df["hard_yesterday"] = hard

    valid = df["score"].dropna()
    today = valid.index.max() if not valid.empty else daily.index.max()
    score = float(df.loc[today, "score"]) if today in df.index and pd.notna(df.loc[today, "score"]) else 0.0
    key, label = next((k, lbl) for t, k, lbl in STATUS_LEVELS if score >= t)

    drivers = []
    for m in SIGNALS:
        zc = f"z_{m}"
        if zc in df and pd.notna(df.loc[today, zc]):
            z = float(df.loc[today, zc])
            drivers.append(dict(metric=m, label=LABELS[m], z=z,
                                value=_val(daily, m, today), baseline=float(df.loc[today, f"base_{m}"]),
                                unit=UNITS[m], contribution=float(contrib.loc[today, m])
                                if m in contrib else 0.0))
    drivers.sort(key=lambda d: -d["contribution"])
    return SickResult(df, today, score, key, label, drivers,
                      [float(x) for x in df["score"].tail(14).fillna(0)])


def apply_checkin(sick: SickResult, subj) -> SickResult:
    """Your own report outranks the sensors: mild colds often don't move overnight signals.

    Below the neck counts as 'likely' (no running); above the neck as at least 'watch' (easy only).
    """
    order = [k for _, k, _ in reversed(STATUS_LEVELS)]  # healthy, watch, possible, likely
    if subj is None or subj.sick == "none":
        return sick
    when = "yesterday" if subj.from_yesterday else "today"
    streak = f", day {subj.sick_streak}" if subj.sick_streak > 1 else ""
    if subj.sick == "below":
        key, label = "likely", f"Sick: you reported chest/fever/body symptoms {when}{streak}"
    else:
        key, label = "watch", f"Head cold reported {when}{streak}: easy running only"
    if order.index(key) > order.index(sick.status_key):
        sick.status_key, sick.status_label = key, label
    else:
        sick.status_label += f" (and you reported {'a head cold' if subj.sick == 'above' else 'symptoms'} {when})"
    sick.reported = subj.sick
    return sick


def signal_coverage(daily: pd.DataFrame, day: pd.Timestamp) -> tuple[int, int]:
    """How many of the sick-indicator signals were recorded last night (watch worn, etc.)."""
    have = sum(1 for m in SIGNALS if m in daily and day in daily.index and pd.notna(daily.loc[day, m]))
    return have, len(SIGNALS)


def _val(daily: pd.DataFrame, m: str, day: pd.Timestamp) -> float | None:
    v = daily.loc[day, m] if day in daily.index else None
    return None if v is None or pd.isna(v) else float(v)


# Training load


def load_table(daily: pd.DataFrame, acts: pd.DataFrame) -> pd.DataFrame:
    """Daily load (Garmin training load), acute 7d, chronic 28d, ACWR."""
    idx = daily.index
    load = acts.groupby("date")["load"].sum() if not acts.empty else pd.Series(dtype=float)
    lt = pd.DataFrame(index=idx)
    lt["load"] = load.reindex(idx).fillna(0)
    lt["acute"] = lt["load"].rolling(7, min_periods=1).sum()
    lt["chronic"] = lt["load"].rolling(28, min_periods=7).sum() / 4
    lt["acwr"] = lt["acute"] / lt["chronic"].replace(0, np.nan)
    return lt


# Readiness


@dataclass
class Readiness:
    score: int
    label: str
    parts: dict[str, tuple[float, str]]  # name -> (0..100, note)


def hrv_score(value: float, lo: float, hi: float) -> float:
    """0..100: 75 at the bottom of the balanced range, 100 at the top, 0 at 25% below it."""
    if value >= lo:
        return min(100.0, 75 + 25 * (value - lo) / max(hi - lo, 1))
    return max(0.0, 75 - 75 * (lo - value) / max(lo * 0.25, 1))


def hrv_trend(daily: pd.DataFrame, day: pd.Timestamp) -> dict | None:
    """7-day rolling HRV against your normal band (HRV-guided training, Plews/Kiviniemi).

    A single night is noisy (alcohol, a late meal, a bad night's sleep); the 7-day mean is what
    tracks real fatigue. Band = Garmin's balanced range, or mean ± 0.5 SD of the last 60 days.
    """
    if "hrv" not in daily:
        return None
    s = daily["hrv"].loc[:day]
    last7 = s.tail(7)
    if last7.notna().sum() < 4:
        return None
    avg7 = float(last7.mean())
    lo = daily.loc[day, "hrv_bal_low"] if "hrv_bal_low" in daily and day in daily.index else None
    hi = daily.loc[day, "hrv_bal_high"] if "hrv_bal_high" in daily and day in daily.index else None
    if lo is None or pd.isna(lo) or hi is None or pd.isna(hi):
        hist = s.tail(60).dropna()
        if len(hist) < 20:
            return None
        lo, hi = float(hist.mean() - 0.5 * hist.std()), float(hist.mean() + 0.5 * hist.std())
    roll = s.rolling(7, min_periods=4).mean()
    days_below = 0
    for v in reversed(roll.tail(14).tolist()):
        if pd.notna(v) and v < lo:
            days_below += 1
        else:
            break
    return dict(avg7=avg7, lo=float(lo), hi=float(hi), last=float(s.iloc[-1]) if pd.notna(s.iloc[-1]) else None,
                days_below=days_below, status="below" if avg7 < lo else "above" if avg7 > hi * 1.1 else "normal")


def readiness(daily: pd.DataFrame, loads: pd.DataFrame, sick: SickResult, returning: bool = False,
              wellness: float | None = None) -> Readiness:
    day = sick.today
    parts: dict[str, tuple[float, str]] = {}

    def at(col: str, d=day):
        return daily.loc[d, col] if col in daily and d in daily.index and pd.notna(daily.loc[d, col]) else None

    ht = hrv_trend(daily, day)
    if ht:
        s7 = hrv_score(ht["avg7"], ht["lo"], ht["hi"])
        note = f"7-day avg {ht['avg7']:.0f} ms (normal {ht['lo']:.0f}–{ht['hi']:.0f})"
        if ht["last"] is not None:
            s1 = hrv_score(ht["last"], ht["lo"], ht["hi"])
            s7 = 0.75 * s7 + 0.25 * s1  # the trend leads; last night only nudges it
            note += f", last night {ht['last']:.0f}"
        if ht["days_below"] >= 3:
            note += f"; below normal {ht['days_below']} days running"
        parts["HRV"] = (s7, note)

    if wellness is not None:
        parts["How you feel"] = (wellness, f"check-in {wellness:.0f}/100 (legs, energy, stress)")

    ss = at("sleep_score")
    if ss is not None:
        parts["Sleep"] = (float(ss), f"score {ss:.0f}")

    recent = daily["sleep_h"].loc[:day].tail(3)
    need = daily["sleep_need_h"].loc[:day].tail(3) if "sleep_need_h" in daily else None
    if recent.notna().sum() >= 2:
        target = need.mean() if need is not None and need.notna().any() else 8.0
        debt = (target - recent).clip(lower=0).sum()
        parts["Sleep debt (3 nights)"] = (max(0, 100 - debt * 25), f"{debt:.1f} h short of need")

    bb = at("bb_max")
    if bb is not None:
        parts["Body Battery"] = (float(bb), f"recharged to {bb:.0f}")

    acwr = loads.loc[day, "acwr"] if day in loads.index else None
    if acwr is not None and pd.notna(acwr):
        if acwr <= 1.3:
            s = 100 - max(0, (0.8 - acwr)) * 50
        else:
            s = max(0, 100 - (acwr - 1.3) * 200)
        note = f"acute:chronic {acwr:.2f} (sweet spot 0.8–1.3)"
        if returning:  # chronic load is artificially low right after a break
            s, note = max(s, 60.0), note + "; inflated by your recent break, so it counts less"
        parts["Training load"] = (s, note)

    weights = {"HRV": 0.3, "Sleep": 0.2, "Sleep debt (3 nights)": 0.15, "Body Battery": 0.15,
               "Training load": 0.2, "How you feel": 0.25}
    tot = sum(weights[k] for k in parts)
    score = int(round(sum(parts[k][0] * weights[k] for k in parts) / tot)) if tot else 50
    if sick.status_key in ("possible", "likely"):
        score = min(score, 35)
    elif sick.status_key == "watch":
        score = min(score, 60)
    label = ("Ready for quality" if score >= 70 else "Train as planned, keep it controlled" if score >= 50
             else "Go easy / recover")
    return Readiness(score, label, parts)
