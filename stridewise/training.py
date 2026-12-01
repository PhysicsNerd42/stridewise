"""Running analysis: VDOT over time, Daniels zone time per run, session types, weekly volume."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import daniels as D
from .metrics import fit_stream
from .units import KM_PER_MI, Units

log = logging.getLogger("stridewise.training")

QUALITY_ZONES = ("M", "T", "10K", "I", "R")


@dataclass
class HrRef:
    rest: float
    max: float
    lthr: float | None


def hr_reference(store, daily: pd.DataFrame) -> HrRef:
    zones = store.get("hr_zones", "latest") or []
    z = zones[0] if zones else {}
    rest = z.get("restingHeartRateUsed") or (daily["rhr"].tail(28).median() if "rhr" in daily else 60)
    return HrRef(rest=float(rest), max=float(z.get("maxHeartRateUsed") or 190),
                 lthr=z.get("lactateThresholdHeartRateUsed"))


# VDOT estimation


def estimate_vdot(runs: pd.DataFrame, hr: HrRef) -> pd.DataFrame:
    """Per-run VDOT estimates.

    * vdot_hr: effective VDOT from speed (grade-adjusted) and heart rate. Good for trend.
    * vdot_effort: from the fastest 1 mile / 5K splits inside the run, only meaningful when the
      split was run hard (avg HR of the run ≥ 88% HRmax or the split clearly a hard effort).
    """
    out = runs.copy()
    v = 60_000 / out["gap_s_km"]  # m/min
    out["vdot_hr"] = [
        D.vdot_from_hr(sp, h, hr.rest, hr.max) if (not tm and d >= 20) else None
        for sp, h, tm, d in zip(v, out["avg_hr"], out["treadmill"], out["duration_min"], strict=False)
    ]
    effort = []
    for _, r in out.iterrows():
        best = None
        hard = (r["max_hr"] or 0) >= 0.92 * hr.max or (r["te_aer"] or 0) >= 3.8 or (r["te_ana"] or 0) >= 2.5
        if hard and not r["treadmill"]:
            for dist, col in ((5000, "best_5k_s"), (1609.344, "best_mile_s")):
                t = r[col]
                if t and t > 0:
                    vd = D.vdot_from_race(dist, t / 60)
                    best = max(best or 0, vd)
        effort.append(best)
    out["vdot_effort"] = effort
    out["vdot_race"] = [
        D.vdot_from_race(dk * 1000, em) if race and dk >= 3 and em > 0 else None
        for race, dk, em in zip(out["is_race"], out["distance_km"], out["elapsed_min"], strict=False)
    ]
    return out


def current_vdot(runs: pd.DataFrame, asof: pd.Timestamp, override: float | None = None, u: Units = Units()) -> dict:
    if override:
        return dict(vdot=float(override), source="your override on the Goals page", hr=None, effort=None, race=None)
    last6 = runs[(runs["date"] > asof - pd.Timedelta(days=42)) & (runs["date"] <= asof)]
    hr_vals = last6["vdot_hr"].dropna()
    hr_v = float(hr_vals.quantile(0.6)) if len(hr_vals) >= 3 else None
    last90 = runs[(runs["date"] > asof - pd.Timedelta(days=90)) & (runs["date"] <= asof)]
    eff = last90["vdot_effort"].dropna()
    eff_v = float(eff.max()) if len(eff) else None
    # Daniels ch.5: a recent race is the best measure of current VDOT. Use the best race in the
    # last 60 days (or the most recent within 120), shorter races preferred over a marathon.
    races = runs[(runs["date"] > asof - pd.Timedelta(days=120)) & (runs["date"] <= asof)].dropna(subset=["vdot_race"])
    if len(races):
        recent = races[races["date"] > asof - pd.Timedelta(days=60)]
        pick = recent.loc[recent["vdot_race"].idxmax()] if len(recent) else races.iloc[-1]
        return dict(vdot=round(float(pick["vdot_race"]), 1),
                    source=f"race: {pick['name']} ({pick['date']:%b %d}, {u.distance(pick['distance_km']):.1f} {u.dist} "
                           f"in {D.fmt_time(pick['elapsed_min'])})",
                    hr=hr_v, effort=eff_v, race=float(pick["vdot_race"]))
    if eff_v and hr_v:
        vd, src = (eff_v, "best recent hard effort") if eff_v >= hr_v - 1 else ((eff_v + hr_v) / 2, "blend of hard efforts and HR-based estimate")
    elif eff_v:
        vd, src = eff_v, "best recent hard effort"
    elif hr_v:
        vd, src = hr_v, "heart-rate based estimate"
    else:
        vd, src = 35.0, "default (not enough data)"
    return dict(vdot=round(vd, 1), source=src, hr=hr_v, effort=eff_v, race=None)


def vdot_trend(runs: pd.DataFrame) -> pd.DataFrame:
    """Weekly effective VDOT (HR-based, 60th percentile): the 'am I getting fitter' line."""
    r = runs.dropna(subset=["vdot_hr"]).set_index("date")["vdot_hr"]
    if r.empty:
        return pd.DataFrame(columns=["vdot"])
    w = r.resample("W-SUN").quantile(0.6).to_frame("vdot")
    w["smooth"] = w["vdot"].rolling(4, min_periods=1).mean()
    return w


# Zones per run


def zone_minutes(runs: pd.DataFrame, vdot_by_date, hr: HrRef, store=None) -> pd.DataFrame:
    """Minutes in each Daniels zone for every run (pace-based from FIT; HR fallback).

    Results are cached in the store per (activity, VDOT rounded to 0.5) because FIT parsing is slow.
    """
    rows = []
    cache = dict(store.all("zones_cache")) if store is not None else {}
    for _, r in runs.iterrows():
        vd = round(vdot_by_date(r["date"]) * 2) / 2
        key = f"v2:{r['id']}:{vd:.1f}:{hr.max:.0f}:{hr.rest:.0f}"
        if key in cache:
            rows.append(cache[key])
            continue
        p = D.paces(vd)
        mins = dict.fromkeys(("E", "M", "T", "10K", "I", "R"), 0.0)
        s = fit_stream(r["id"])
        method = "pace"
        if s is not None and "speed" in s and s["speed"].notna().sum() > 60 and not r["treadmill"]:
            sp = s["speed"].rolling(15, min_periods=1, center=True).mean()  # smooth GPS noise
            pace = 1000 / sp.replace(0, np.nan)
            moving = sp > 1.4  # > ~19 min/mi: ignore standing / walking breaks
            pz = pace[moving].map(lambda x: D.zone_for_pace(x, p))
            if "hr" in s and s["hr"].notna().sum() > 60:
                # The E/M line is where a slightly-off VDOT matters most: if heart rate (lagged ~30 s)
                # says easy, call it easy.
                hz = s["hr"].shift(-30).ffill()[moving].map(
                    lambda x: D.zone_for_hr(x, hr.max, hr.rest) if pd.notna(x) else "?")
                pz = pz.where(~((pz == "M") & (hz == "E")), "E")
            for z, sec in s.loc[moving, "dt"].groupby(pz).sum().items():
                if z in mins:
                    mins[z] += sec / 60
        elif s is not None and "hr" in s and s["hr"].notna().sum() > 60:
            method = "hr"
            for z, sec in s["dt"].groupby(s["hr"].map(lambda x: D.zone_for_hr(x, hr.max, hr.rest) if pd.notna(x) else "?")).sum().items():
                if z in mins:
                    mins[z] += sec / 60
        else:
            method = "summary"
            z = D.zone_for_pace(r["pace_s_km"], p) if not r["treadmill"] else D.zone_for_hr(r["avg_hr"] or 0, hr.max, hr.rest)
            mins[z if z in mins else "E"] += r["duration_min"]
        pts = sum(mins[z] * D.POINTS_PER_MIN[z] for z in mins)
        row = dict(id=r["id"], zone_method=method, points=pts, **{f"z_{k}": v for k, v in mins.items()})
        rows.append(row)
        if store is not None:
            store.put("zones_cache", key, row)
    if store is not None:
        store.commit()
    return pd.DataFrame(rows)


def classify(r: pd.Series, weekly_km: float) -> str:
    """Session type in Daniels terms from zone minutes and duration."""
    if r.get("is_race"):
        return "Race"
    q = {z: r.get(f"z_{z}", 0) for z in ("M", "T", "10K", "I", "R")}
    total = r["duration_min"] or 1
    if q["R"] >= 3 and q["R"] >= q["I"]:
        return "R (speed)"
    if q["I"] + q["10K"] >= 8:
        return "I (intervals)"
    if q["T"] + q["10K"] >= 10:
        return "T (threshold)"
    if q["M"] >= 20:
        return "M (marathon pace)"
    if r["duration_min"] >= 75 or (weekly_km and r["distance_km"] >= 0.25 * weekly_km and r["duration_min"] >= 50):
        return "L (long)"
    if (q["M"] + q["T"] + q["10K"] + q["I"]) / total > 0.25:
        return "E – too fast"
    return "E (easy)"


def enrich_runs(acts: pd.DataFrame, hr: HrRef, override_vdot: float | None = None,
                store=None) -> tuple[pd.DataFrame, callable]:
    runs = acts[acts["kind"] == "run"].copy()
    if runs.empty:
        return runs, lambda d: 35.0
    runs = estimate_vdot(runs, hr)

    cache: dict = {}

    def vdot_by_date(d) -> float:
        d = pd.Timestamp(d).normalize()
        if d not in cache:
            cache[d] = current_vdot(runs, d, override_vdot)["vdot"]
        return cache[d]

    z = zone_minutes(runs, vdot_by_date, hr, store)
    runs = runs.merge(z, on="id", how="left")
    weekly = runs.set_index("date")["distance_km"].rolling("28D").sum() / 4
    runs["weekly_km_4wk"] = weekly.values
    runs["session"] = [classify(r, w) for (_, r), w in zip(runs.iterrows(), runs["weekly_km_4wk"], strict=False)]
    runs["dow"] = runs["date"].dt.day_name().str[:3]
    return runs, vdot_by_date


# Weekly summaries


def weekly(acts: pd.DataFrame, runs: pd.DataFrame) -> pd.DataFrame:
    wk = pd.DataFrame()
    if runs.empty:
        return wk
    r = runs.set_index("date")
    wk["run_km"] = r["distance_km"].resample("W-SUN").sum()
    wk["run_mi"] = wk["run_km"] / KM_PER_MI
    wk["runs"] = r["distance_km"].resample("W-SUN").count()
    wk["run_min"] = r["duration_min"].resample("W-SUN").sum()
    wk["long_km"] = r["distance_km"].resample("W-SUN").max()
    wk["points"] = r["points"].resample("W-SUN").sum()
    for z in ("E", "M", "T", "10K", "I", "R"):
        wk[f"z_{z}"] = r[f"z_{z}"].resample("W-SUN").sum()
    a = acts.set_index("date")
    wk["strength"] = (a["kind"] == "strength").resample("W-SUN").sum().reindex(wk.index).fillna(0)
    wk["walk_km"] = a.loc[a["kind"] == "walk", "distance_km"].resample("W-SUN").sum().reindex(wk.index).fillna(0)
    zsum = wk[[f"z_{z}" for z in ("E", "M", "T", "10K", "I", "R")]].sum(axis=1).replace(0, np.nan)
    wk["easy_share"] = wk["z_E"] / zsum
    return wk


def efficiency(runs: pd.DataFrame, hr: HrRef) -> pd.DataFrame:
    """Aerobic efficiency on easy runs: speed per heartbeat above rest (higher = fitter)."""
    e = runs[(runs["session"].str.startswith("E")) & (~runs["treadmill"]) & (runs["duration_min"] >= 20)].copy()
    if e.empty:
        return pd.DataFrame(columns=["eff"])
    e["eff"] = (60_000 / e["gap_s_km"]) / (e["avg_hr"] - hr.rest)
    w = e.set_index("date")["eff"].resample("W-SUN").median().to_frame("eff")
    w["smooth"] = w["eff"].rolling(4, min_periods=1).mean()
    return w


# Durability and projection


def decoupling(runs: pd.DataFrame, store=None, min_minutes: float = 45) -> pd.DataFrame:
    """Aerobic decoupling (Pa:HR) on steady easy/long runs.

    Efficiency (speed ÷ heart rate) in the first half of the run vs the second half, after a
    10-minute warm-up. Under ~5% means your aerobic endurance covers that duration; above ~8%
    means heart rate drifted up a lot (fitness, heat, dehydration or under-fuelling).
    """
    cols = ["id", "date", "name", "duration_min", "decouple_pct"]
    if runs.empty:
        return pd.DataFrame(columns=cols)
    cand = runs[(~runs["treadmill"]) & (runs["duration_min"] >= min_minutes)
                & (runs["session"].str.startswith(("E", "L")))]
    cache = dict(store.all("decouple_cache")) if store is not None else {}
    rows = []
    for _, r in cand.iterrows():
        key = f"v1:{r['id']}"
        if key in cache:
            val = cache[key]
        else:
            val = _decouple_one(r["id"])
            if store is not None:
                store.put("decouple_cache", key, val)
        if val is not None:
            rows.append(dict(id=r["id"], date=r["date"], name=r["name"], duration_min=r["duration_min"],
                             decouple_pct=val))
    if store is not None:
        store.commit()
    return pd.DataFrame(rows, columns=cols)


def _decouple_one(activity_id) -> float | None:
    s = fit_stream(activity_id)
    if s is None or "speed" not in s or "hr" not in s:
        return None
    s = s.dropna(subset=["speed", "hr"])
    s = s[(s["speed"] > 1.4) & (s["hr"] > 80)]  # moving, plausible HR
    t = s["dt"].cumsum()
    s = s[t > 600]  # drop the warm-up
    if s["dt"].sum() < 30 * 60:
        return None
    t = s["dt"].cumsum()
    half = t.iloc[-1] / 2
    a, b = s[t <= half], s[t > half]

    def ef(x):
        return float((x["speed"] * x["dt"]).sum() / (x["hr"] * x["dt"]).sum())

    e1, e2 = ef(a), ef(b)
    return round((e1 - e2) / e1 * 100, 2) if e1 > 0 else None


def projection(runs: pd.DataFrame, trend: pd.DataFrame, asof: pd.Timestamp) -> dict | None:
    """Race-calibrated fitness between races.

    The HR-based VDOT reads systematically high or low for each person, so we anchor it to your
    most recent race: offset = race VDOT − training trend that week. Today's projection is
    the current trend + that offset. It answers 'has fitness moved since the race?'.
    """
    if trend.empty or "smooth" not in trend:
        return None
    races = runs.dropna(subset=["vdot_race"])
    races = races[(races["date"] <= asof) & (races["date"] > asof - pd.Timedelta(days=365))
                  & (races["distance_km"] < 30)]  # marathons understate VDOT for most runners
    if races.empty:
        return None
    race = races.iloc[-1]
    tr = trend["smooth"].dropna()
    at_race = tr[tr.index >= race["date"]]
    if at_race.empty:
        return None
    offset = float(race["vdot_race"]) - float(at_race.iloc[0])
    now = float(tr.iloc[-1]) + offset
    return dict(vdot=round(now, 1), race_vdot=float(race["vdot_race"]), race_name=race["name"],
                race_date=race["date"], change=round(now - float(race["vdot_race"]), 1),
                half_min=D.race_time(now, 21097.5), weeks_since=int((asof - race["date"]).days // 7))
