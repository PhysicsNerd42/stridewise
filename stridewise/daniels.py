"""Daniels' Running Formula math: VDOT, race equivalents, training paces, intensity points.

Uses the published Daniels–Gilbert oxygen-cost and drop-dead equations. Training-pace
fractions are calibrated against the worked VDOT-51 example in chapter 5 of the 4th
edition (M 4:27/km, T 4:11/km, I 3:51/km, R 86 s/400 m) and match it exactly.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .units import KM_PER_MI, fmt_pace  # noqa: F401  (fmt_pace re-exported for D.fmt_pace callers)

# Core equations


def vo2_cost(v_m_per_min: float) -> float:
    """Oxygen cost (ml/kg/min) of running at velocity v (m/min)."""
    return -4.60 + 0.182258 * v_m_per_min + 0.000104 * v_m_per_min**2


def pct_max(t_min: float) -> float:
    """Fraction of VO2max sustainable for a race lasting t minutes."""
    return 0.8 + 0.1894393 * math.exp(-0.012778 * t_min) + 0.2989558 * math.exp(-0.1932605 * t_min)


def velocity_at(vo2: float) -> float:
    """Inverse of vo2_cost: velocity (m/min) that costs `vo2`."""
    a, b, c = 0.000104, 0.182258, -4.60 - vo2
    return (-b + math.sqrt(b * b - 4 * a * c)) / (2 * a)


def vdot_from_race(distance_m: float, time_min: float) -> float:
    return vo2_cost(distance_m / time_min) / pct_max(time_min)


def race_time(vdot: float, distance_m: float) -> float:
    """Predicted race time in minutes for a distance at a given VDOT."""
    lo, hi = 1.0, 900.0
    for _ in range(80):
        t = (lo + hi) / 2
        if vdot_from_race(distance_m, t) > vdot:
            lo = t
        else:
            hi = t
    return (lo + hi) / 2


def vdot_from_hr(speed_m_per_min: float, avg_hr: float, hr_rest: float, hr_max: float) -> float | None:
    """Effective VDOT of a steady run from speed and heart rate (%HRR ≈ %VO2R, Swain 1997)."""
    if not (speed_m_per_min and avg_hr and hr_max > hr_rest):
        return None
    hrr = (avg_hr - hr_rest) / (hr_max - hr_rest)
    if not 0.55 <= hrr <= 0.98:  # too easy/hard for a stable estimate
        return None
    vo2_rest = 3.5
    vo2 = vo2_cost(speed_m_per_min)
    return vo2_rest + (vo2 - vo2_rest) / hrr


# Training paces

ZONE_FRACTION = {"E_lo": 0.62, "E_hi": 0.70, "T": 0.88, "I": 0.975, "R": 1.06}

# Daniels' intensity points per minute (fig. 4.5)
POINTS_PER_MIN = {"E": 0.2, "M": 0.4, "T": 0.6, "10K": 0.8, "I": 1.0, "R": 1.5}


@dataclass
class Paces:
    vdot: float
    e_fast: float  # sec per km
    e_slow: float
    m: float
    t: float
    i: float
    r: float

    def per_mile(self, sec_per_km: float) -> float:
        return sec_per_km * KM_PER_MI


def paces(vdot: float) -> Paces:
    def spk(frac: float) -> float:
        return 60_000 / velocity_at(frac * vdot)

    m_min = race_time(vdot, 42195)
    return Paces(
        vdot=vdot,
        e_fast=spk(ZONE_FRACTION["E_hi"]),
        e_slow=spk(ZONE_FRACTION["E_lo"]),
        m=m_min * 60 / 42.195,
        t=spk(ZONE_FRACTION["T"]),
        i=spk(ZONE_FRACTION["I"]),
        r=spk(ZONE_FRACTION["R"]),
    )


def zone_for_pace(sec_per_km: float, p: Paces) -> str:
    """Daniels zone for a pace, using midpoints between the zone paces as boundaries."""
    if sec_per_km <= 0 or math.isnan(sec_per_km):
        return "?"
    tenk = 60 * race_time(p.vdot, 10000) / 10
    bounds = [
        ("R", (p.r + p.i) / 2),
        ("I", (p.i + tenk) / 2),
        ("10K", (tenk + p.t) / 2),
        ("T", (p.t + p.m) / 2),
        ("M", (p.m + p.e_fast) / 2),
    ]
    for zone, limit in bounds:
        if sec_per_km <= limit:
            return zone
    return "E"


def zone_for_hr(hr: float, hr_max: float, hr_rest: float = 60.0) -> str:
    """Zone from heart-rate reserve (%HRR ≈ %VO2R), using Daniels' %VDOT bands:
    E ≤ 74%, M 75–84%, T ~85–88%, 10K ~90–94%, I ≥ 95%."""
    f = (hr - hr_rest) / max(hr_max - hr_rest, 1)
    if f >= 0.95:
        return "I"
    if f >= 0.90:
        return "10K"
    if f >= 0.845:
        return "T"
    if f >= 0.755:
        return "M"
    return "E"


def fmt_time(minutes: float) -> str:
    s = int(round(minutes * 60))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


# Volume rules (ch.4, ch.10, ch.15)


def session_limits(weekly_km: float) -> dict[str, float]:
    """Max single-session amounts per Daniels (km)."""
    return {
        "L_km": min(0.30 * weekly_km, 150),  # also capped at 150 min
        "L_min": 150,
        "T_km": 0.10 * weekly_km,
        "I_km": min(10.0, 0.08 * weekly_km),
        "R_km": min(8.0, 0.05 * weekly_km),
        "M_km": min(29.0, 0.20 * weekly_km),
    }


def next_mileage_step(runs_per_week: int) -> float:
    """Daniels: +1 mile per run per week, only every 3rd or 4th week."""
    return KM_PER_MI * runs_per_week
