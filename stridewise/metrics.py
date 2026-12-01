"""Turn stored raw payloads into tidy pandas tables."""

from __future__ import annotations

import io
import logging
import zipfile
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .config import FIT_DIR
from .store import Store
from .units import G_PER_LB

log = logging.getLogger("stridewise.metrics")

RUN_TYPES = {"running", "treadmill_running", "trail_running", "track_running", "virtual_run"}
WALK_TYPES = {"walking", "hiking"}
STRENGTH_TYPES = {"strength_training", "hiit", "indoor_cardio", "mobility", "yoga", "pilates"}


def _g(d: Any, *path: str, default: Any = None) -> Any:
    for p in path:
        if not isinstance(d, dict):
            return default
        d = d.get(p)
    return default if d is None else d


def _local_hour(ms_local: int | None) -> float | None:
    """Garmin's *Local timestamps are local wall-clock encoded as if UTC."""
    if not ms_local:
        return None
    t = datetime.fromtimestamp(ms_local / 1000, UTC)
    return t.hour + t.minute / 60


# Daily wellness


def daily(store: Store) -> pd.DataFrame:
    rows: dict[str, dict[str, Any]] = {}

    def row(day: str) -> dict[str, Any]:
        return rows.setdefault(day, {"date": day})

    for day, d in store.all("daily_summary"):
        r = row(day)
        r.update(
            steps=_g(d, "movement", "steps", "value"),
            step_goal=_g(d, "movement", "steps", "goal"),
            floors=_g(d, "movement", "floorsAscended", "value"),
            rhr=_g(d, "heartRate", "restingValue"),
            hr_min=_g(d, "heartRate", "minValue"),
            kcal_total=_g(d, "calories", "burnedTotal"),
            kcal_active=_g(d, "calories", "burnedActive"),
            kcal_resting=_g(d, "calories", "burnedResting"),
            im_moderate=_g(d, "intensityMinutes", "moderate"),
            im_vigorous=_g(d, "intensityMinutes", "vigorous"),
            stress_avg=_g(d, "stress", "avgLevel"),
            stress_high_min=(_g(d, "stress", "highStressDurationInMillis", default=0) or 0) / 60000,
            stress_rest_min=(_g(d, "stress", "restDurationInMillis", default=0) or 0) / 60000,
            bb_max=_g(d, "bodyBattery", "maxValue"),
            bb_min=_g(d, "bodyBattery", "minValue"),
            bb_charged=_g(d, "bodyBattery", "chargedValue"),
            bb_drained=_g(d, "bodyBattery", "drainedValue"),
            resp_avg=_g(d, "respiration", "avgValue"),
            spo2_avg=_g(d, "pulseOx", "avgValue"),
            hydration_ml=_g(d, "hydration", "consumedInMl"),
            hydration_goal_ml=_g(d, "hydration", "goalInMl"),
        )

    for day, s in store.all("sleep_summary"):
        r = row(day)
        secs = s.get("sleepTimeSeconds") or 0
        r.update(
            sleep_score=_g(s, "sleepScores", "overall", "value"),
            sleep_h=secs / 3600 if secs else None,
            deep_h=(s.get("deepSleepSeconds") or 0) / 3600 if secs else None,
            rem_h=(s.get("remSleepSeconds") or 0) / 3600 if secs else None,
            light_h=(s.get("lightSleepSeconds") or 0) / 3600 if secs else None,
            awake_h=(s.get("awakeSleepSeconds") or 0) / 3600 if secs else None,
            awake_count=s.get("awakeCount"),
            sleep_stress=s.get("avgSleepStress"),
            sleep_hr=s.get("avgHeartRate"),
            sleep_resp=s.get("averageRespirationValue"),
            sleep_spo2=s.get("averageSpO2Value"),
            sleep_spo2_low=s.get("lowestSpO2Value"),
            bedtime_h=_local_hour(s.get("sleepStartTimestampLocal")),
            waketime_h=_local_hour(s.get("sleepEndTimestampLocal")),
            sleep_feedback=s.get("sleepScoreFeedback"),
            sleep_insight=s.get("sleepScoreInsight"),
            sq_duration=_g(s, "sleepScores", "totalDuration", "qualifierKey"),
            sq_stress=_g(s, "sleepScores", "stress", "qualifierKey"),
            sq_awake=_g(s, "sleepScores", "awakeCount", "qualifierKey"),
            sq_deep=_g(s, "sleepScores", "deepPercentage", "qualifierKey"),
            sq_rem=_g(s, "sleepScores", "remPercentage", "qualifierKey"),
            sq_light=_g(s, "sleepScores", "lightPercentage", "qualifierKey"),
            sq_restless=_g(s, "sleepScores", "restlessness", "qualifierKey"),
        )

    for day, s in store.all("sleep_detail"):
        if not isinstance(s, dict):
            continue
        need = s.get("sleepNeed")
        if isinstance(need, dict):
            row(day)["sleep_need_h"] = (need.get("actual") or 0) / 60 or None

    for day, h in store.all("hrv"):
        r = row(day)
        r.update(
            hrv=h.get("lastNightAvg"),
            hrv_week=h.get("weeklyAvg"),
            hrv_bal_low=_g(h, "baseline", "balancedLow"),
            hrv_bal_high=_g(h, "baseline", "balancedUpper"),
            hrv_status=h.get("status"),
        )

    for day, w in store.all("weight"):
        lw = w.get("latestWeight") or {}
        if lw.get("weight"):
            r = row(day)
            r["weight_lb"] = lw["weight"] / G_PER_LB
            r["body_fat_pct"] = lw.get("bodyFat")
            r["muscle_lb"] = (lw["muscleMass"] / G_PER_LB) if lw.get("muscleMass") else None

    for day, f in store.all("food_log"):
        if not isinstance(f, dict):
            continue
        c = f.get("dailyNutritionContent") or {}
        g = f.get("dailyNutritionGoals") or {}
        logged = bool(c.get("calories"))
        r = row(day)
        r.update(
            food_logged=logged,
            kcal_in=c.get("calories") if logged else None,
            protein_g=c.get("protein") if logged else None,
            carbs_g=c.get("carbs") if logged else None,
            fat_g=c.get("fat") if logged else None,
            kcal_goal=g.get("calories"),
            protein_goal_g=g.get("protein"),
            meals_logged=sum(1 for m in f.get("mealDetails") or [] if m.get("loggedFoods")),
        )

    df = pd.DataFrame(rows.values())
    if df.empty:
        return df
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()
    full = pd.date_range(df.index.min(), df.index.max(), freq="D")
    df = df.reindex(full)
    df.index.name = "date"
    return df


# Activities


def activities(store: Store) -> pd.DataFrame:
    rows = []
    for aid, a in store.all("activity"):
        t = _g(a, "activityType", "typeKey", default="other")
        dist_km = (a.get("distance") or 0) / 1000
        dur_min = (a.get("movingDuration") or a.get("duration") or 0) / 60
        speed = a.get("averageSpeed") or 0
        gap = a.get("avgGradeAdjustedSpeed") or speed
        rows.append(
            dict(
                id=aid,
                start=pd.Timestamp(a["startTimeLocal"]),
                name=a.get("activityName"),
                type=t,
                kind=("run" if t in RUN_TYPES else "walk" if t in WALK_TYPES
                      else "strength" if t in STRENGTH_TYPES else "other"),
                distance_km=dist_km,
                duration_min=dur_min,
                elapsed_min=(a.get("elapsedDuration") or 0) / 60,
                pace_s_km=(1000 / speed) if speed else np.nan,
                gap_s_km=(1000 / gap) if gap else np.nan,
                avg_hr=a.get("averageHR"),
                max_hr=a.get("maxHR"),
                cadence=a.get("averageRunningCadenceInStepsPerMinute"),
                stride_m=(a.get("avgStrideLength") or 0) / 100 or None,
                gct_ms=a.get("avgGroundContactTime"),
                vert_osc_cm=a.get("avgVerticalOscillation"),
                power=a.get("avgPower"),
                elev_gain=a.get("elevationGain"),
                load=a.get("activityTrainingLoad"),
                te_aer=a.get("aerobicTrainingEffect"),
                te_ana=a.get("anaerobicTrainingEffect"),
                te_label=a.get("trainingEffectLabel"),
                calories=a.get("calories"),
                bb_delta=a.get("differenceBodyBattery"),
                **{f"hrz{i}_min": (a.get(f"hrTimeInZone_{i}") or 0) / 60 for i in range(1, 6)},
                best_1k_s=a.get("fastestSplit_1000"),
                best_mile_s=a.get("fastestSplit_1609"),
                best_5k_s=a.get("fastestSplit_5000"),
                is_pr=a.get("isPR") or a.get("pr"),
                is_race=_g(a, "eventType", "typeKey") == "race",
                treadmill=t == "treadmill_running",
            )
        )
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["date"] = df["start"].dt.normalize()
    df["end"] = df["start"] + pd.to_timedelta(df["elapsed_min"], unit="m")
    return df.sort_values("start").reset_index(drop=True)


# FIT streams (per-second speed / HR)


def fit_stream(activity_id: str) -> pd.DataFrame | None:
    """Per-record time series from the original FIT file, or None if unavailable."""
    path = FIT_DIR / f"{activity_id}.zip"
    if not path.exists():
        return None
    try:
        import fitdecode

        with zipfile.ZipFile(path) as z:
            name = next((n for n in z.namelist() if n.lower().endswith(".fit")), None)
            if not name:
                return None
            raw = z.read(name)
        recs = []
        with fitdecode.FitReader(io.BytesIO(raw)) as fr:
            for frame in fr:
                if frame.frame_type == fitdecode.FIT_FRAME_DATA and frame.name == "record":
                    def val(field: str) -> Any:
                        return frame.get_value(field) if frame.has_field(field) else None

                    recs.append(
                        dict(
                            ts=val("timestamp"),
                            speed=val("enhanced_speed") or val("speed"),
                            hr=val("heart_rate"),
                            dist=val("distance"),
                            alt=val("enhanced_altitude") or val("altitude"),
                            cad=val("cadence"),
                        )
                    )
        s = pd.DataFrame(recs).dropna(subset=["ts"])
        if s.empty:
            return None
        s["ts"] = pd.to_datetime(s["ts"], utc=True)
        s = s.set_index("ts").sort_index()
        s = s[~s.index.duplicated()]
        s["dt"] = s.index.to_series().diff().dt.total_seconds().clip(upper=10).fillna(1)
        return s
    except Exception as e:  # corrupt/unsupported file
        log.debug("FIT parse failed for %s: %s", activity_id, e)
        return None


def tz(settings) -> ZoneInfo:
    return ZoneInfo(settings.get("timezone", "UTC"))
