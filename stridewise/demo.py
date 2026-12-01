"""Demo data: a made-up runner with a year of plausible Garmin data.

`python -m stridewise demo` fills an empty data folder with it and builds the report, so you can
see the dashboard (or take screenshots) without a Garmin account. Everything here is synthetic:
the payloads copy the shape of Garmin's API responses, never anyone's values.

The runner: getting fitter over the year (VDOT about 41 to 45), one week off with a cold in the
spring, a 10K race seven weeks ago, a half marathon ten weeks away, a weekly group run on
Thursdays, and a slow weight-loss goal.
"""

from __future__ import annotations

import io
import math
import random
import struct
import zipfile
from datetime import UTC, date, datetime, timedelta

from . import daniels as D
from .checkin import CheckIn
from .checkin import save as save_checkin
from .config import DB_PATH, FIT_DIR, ensure_dirs, save_settings
from .store import Store

DAYS = 365
TZ_OFFSET_H = 1          # the demo runner lives one hour ahead of UTC
HR_REST, HR_MAX, LTHR = 52, 188, 170
FIRST_ID = 10_000_000_000


def settings(today: date) -> dict:
    race_day = today + timedelta(days=70 + (6 - today.weekday()))  # a Sunday about ten weeks out
    return {
        "units": "metric",
        "timezone": "Europe/Berlin",
        "history_start": "auto",
        "vdot_override": None,
        "goals": {
            "weight": 72.0,
            "weight_loss_per_week": 0.25,
            "race": {"name": "City Half Marathon", "distance_km": 21.0975, "date": race_day.isoformat()},
            "base_phase_end": None,
        },
        "schedule": {
            "group_days": ["Thu"],
            "own_run_days": {"Sun": "long", "Tue": "easy", "Sat": "easy"},
            "quality_day": "Tue",
            "run_days_target": 4,
            "run_days_goal": 5,
            "strength_days_target": 2,
            "strength_days": {"Mon": "B", "Wed": "A"},
        },
        "equipment": ["bodyweight"],
        "sync": {"refresh_recent_days": 7, "download_activity_files": True, "request_pause_s": 1.0,
                 "daily_time": "06:30"},
    }


def build(today: date | None = None, seed: int = 42) -> None:
    """Write demo settings and data into the (empty) data folder."""
    today = today or date.today()
    if DB_PATH.exists():
        raise SystemExit(f"{DB_PATH} already exists. The demo only fills an empty data folder; "
                         "point STRIDEWISE_DATA_DIR at a new one.")
    ensure_dirs()
    cfg = settings(today)
    save_settings(cfg)
    with Store() as store:
        _Runner(store, today, cfg, random.Random(seed)).generate()


# The runner


class _Runner:
    def __init__(self, store: Store, today: date, cfg: dict, rng: random.Random) -> None:
        self.store, self.today, self.rng = store, today, rng
        self.start = today - timedelta(days=DAYS - 1)
        self.race_day = date.fromisoformat(cfg["goals"]["race"]["date"])
        self.block_start = self.race_day - timedelta(weeks=12)
        self.ill = (today - timedelta(days=158), today - timedelta(days=151))
        self.race_10k = today - timedelta(days=49 + (today.weekday() + 1) % 7)  # a Sunday
        self.next_id = FIRST_ID
        self.hrv_hist: list[float] = []

    # Shape of the year
    def progress(self, d: date) -> float:
        return (d - self.start).days / DAYS

    def vdot(self, d: date) -> float:
        v = 41 + 4 * self.progress(d) ** 0.8
        days_after_ill = (d - self.ill[1]).days
        return v - 1.2 * math.exp(-days_after_ill / 14) if days_after_ill > 0 else v

    def is_ill(self, d: date) -> bool:
        return self.ill[0] <= d <= self.ill[1]

    def volume(self, d: date) -> float:
        """Fraction of full training volume: builds over the year, every 4th week a cutback."""
        cut = 0.8 if (d - self.start).days // 7 % 4 == 3 else 1.0
        return (0.62 + 0.38 * self.progress(d)) * cut

    # One pass over every day
    def generate(self) -> None:
        r = self.rng
        weight = 79.0
        for i in range(DAYS):
            d = self.start + timedelta(days=i)
            acts = [] if d >= self.today or self.is_ill(d) else self.day_activities(d)
            prev_hard = getattr(self, "_hard", False)
            self._hard = any(a.get("_hard") for a in acts)
            late = any(a["_start_h"] >= 18 for a in acts)
            self.daily(d, acts, prev_hard, late)
            weight += -3.0 / DAYS + r.gauss(0, 0.05)
            if r.random() < 0.75:
                self.weigh(d, weight + r.gauss(0, 0.35))
            if r.random() < 0.6:
                self.food(d)
        self.store.put("hr_zones", "latest", [{
            "trainingMethod": "HR_RESERVE", "restingHeartRateUsed": HR_REST,
            "lactateThresholdHeartRateUsed": LTHR, "maxHeartRateUsed": HR_MAX, "sport": "DEFAULT"}])
        self.store.put("fitness_age", self.today.isoformat(), {
            "chronologicalAge": 38, "fitnessAge": 33.4, "achievableFitnessAge": 31.0, "previousFitnessAge": 33.9,
            "components": {"vigorousDaysAvg": {"value": 2.6, "targetValue": 3, "priority": 1},
                           "rhr": {"value": 53}, "bmi": {"value": 24.1, "targetValue": 23.0, "priority": 2}}})
        self.store.commit()
        save_checkin(self.store, CheckIn(self.today, rpe=4, legs=2, energy=4, stress=2))

    # Training
    def day_activities(self, d: date) -> list[dict]:
        r, dow = self.rng, d.weekday()
        p = D.paces(self.vdot(d) - 0.6)  # training paces come from the last race, a little behind fitness
        vol = self.volume(d)
        block = d >= self.block_start
        acts = []
        if d == self.race_10k:
            race_pace = D.race_time(self.vdot(d), 10_000) * 6  # sec per km
            segs = [(int(race_pace * 10), race_pace * 1.003)]
            acts.append(self.run(d, 9.0, "Riverside 10K", segs, race=True))
        elif dow == 1 and r.random() > 0.07:      # Tue: threshold in the race block, else easy
            if block:
                reps = 3 if vol < 0.9 else 4
                segs = [(900, p.e_slow)] + [(int(p.t * 1.6), p.t), (60, p.e_slow + 30)] * reps + [(600, p.e_slow)]
                acts.append(self.run(d, 6.5, "Threshold 1.6 km repeats", segs))
            else:
                acts.append(self.run(d, 6.5, "Easy run", [(int(60 * (35 + 15 * vol)), self.easy(p))]))
        elif dow == 3 and r.random() > 0.1:       # Thu: the group decides the session
            kind = (d - self.start).days // 7 % 3
            if kind == 0:
                segs = [(900, p.e_slow)] + [(int(p.i), p.i), (150, p.e_slow + 30)] * 5 + [(600, p.e_slow)]
                name = "Group run: 5 x 1 km"
            elif kind == 1:
                segs = [(900, p.e_slow), (1200, p.t), (600, p.e_slow)]
                name = "Group run: tempo"
            else:
                segs = [(60 * 50, self.easy(p))]
                name = "Group run: social"
            acts.append(self.run(d, 18.5, name, segs))
        elif dow == 5 and r.random() > 0.1:       # Sat: easy
            acts.append(self.run(d, 8.5, "Easy run", [(int(60 * (35 + 15 * vol)), self.easy(p))]))
        elif dow == 6 and r.random() > 0.05:      # Sun: long, with a marathon-pace finish every other week
            mins = 65 + 45 * vol
            if block and (d - self.start).days // 7 % 2 == 0:
                segs = [(int(60 * (mins - 25)), self.easy(p)), (1560, p.m)]
                name = "Long run with M finish"
            else:
                segs = [(int(60 * mins), self.easy(p))]
                name = "Long run"
            acts.append(self.run(d, 8.0, name, segs, drift=0.06 + 0.06 * (1 - self.progress(d))))
        if dow in (0, 2) and r.random() < 0.7:
            acts.append(self.strength(d))
        if dow in (0, 2, 4) and r.random() < 0.6:
            acts.append(self.walk(d))
        return acts

    def easy(self, p: D.Paces) -> float:
        return p.e_fast + (p.e_slow - p.e_fast) * self.rng.uniform(0.3, 0.8)

    def _new_id(self) -> int:
        self.next_id += self.rng.randint(1000, 90000)
        return self.next_id

    def _times(self, d: date, hour: float) -> tuple[datetime, dict]:
        local = datetime(d.year, d.month, d.day) + timedelta(hours=hour + self.rng.uniform(-0.3, 0.3))
        gmt = local - timedelta(hours=TZ_OFFSET_H)
        return local, {"startTimeLocal": f"{local:%Y-%m-%d %H:%M:%S}", "startTimeGMT": f"{gmt:%Y-%m-%d %H:%M:%S}"}

    def run(self, d: date, hour: float, name: str, segs: list[tuple[int, float]], race: bool = False,
            drift: float = 0.03) -> dict:
        r = self.rng
        aid = self._new_id()
        local, times = self._times(d, hour)
        stream = _stream(segs, drift, r, self.vdot(d))
        secs = len(stream) * STEP
        dist = stream[-1][1]
        hrs = [h for _, _, h in stream]
        hrr = [(h - HR_REST) / (HR_MAX - HR_REST) for h in hrs]
        zone_edges = (0.5, 0.6, 0.7, 0.8, 0.9)
        zones = {f"hrTimeInZone_{i + 1}": STEP * sum(1 for f in hrr if lo <= f < (zone_edges[i + 1] if i < 4 else 9))
                 for i, lo in enumerate(zone_edges)}
        hard = max(f for f in hrr) > 0.85
        te_aer = round(min(5.0, 2.0 + 2.6 * sum(hrr) / len(hrr) + secs / 7200), 1)
        a = {
            "activityId": aid, "activityName": name, **times,
            "activityType": {"typeKey": "running"},
            "eventType": {"typeKey": "race" if race else "uncategorized"},
            "distance": round(dist, 1), "duration": secs, "movingDuration": secs, "elapsedDuration": secs + 30,
            "averageSpeed": dist / secs, "avgGradeAdjustedSpeed": dist / secs * r.uniform(0.995, 1.01),
            "averageHR": round(sum(hrs) / len(hrs)), "maxHR": max(hrs),
            "averageRunningCadenceInStepsPerMinute": round(r.uniform(164, 172) + 8 * (1 if hard else 0)),
            "avgStrideLength": round(dist / secs * 60 / 168 * 100, 1),
            "elevationGain": round(r.uniform(20, 90) * dist / 10000),
            "calories": round(dist / 1000 * 70), "activityTrainingLoad": round(te_aer * 25 + (60 if hard else 0)),
            "aerobicTrainingEffect": te_aer, "anaerobicTrainingEffect": round(r.uniform(1.5, 2.8) if hard else 0.3, 1),
            "trainingEffectLabel": "LACTATE_THRESHOLD" if hard else "AEROBIC_BASE",
            "differenceBodyBattery": -round(secs / 300), **zones,
            **({"fastestSplit_1000": _fastest(stream, 1000), "fastestSplit_1609": _fastest(stream, 1609.344),
                "fastestSplit_5000": _fastest(stream, 5000)} if hard else {}),
        }
        self.store.put("activity", str(aid), a)
        _write_fit(FIT_DIR / f"{aid}.zip", aid, local - timedelta(hours=TZ_OFFSET_H), stream)
        return {**a, "_hard": hard, "_start_h": hour}

    def strength(self, d: date) -> dict:
        aid, mins = self._new_id(), self.rng.uniform(22, 35)
        _, times = self._times(d, 7.0)
        a = {"activityId": aid, "activityName": "Strength", **times, "activityType": {"typeKey": "strength_training"},
             "duration": mins * 60, "movingDuration": mins * 60, "elapsedDuration": mins * 60,
             "averageHR": 108, "maxHR": 140, "calories": round(mins * 6)}
        self.store.put("activity", str(aid), a)
        return {**a, "_start_h": 7.0}

    def walk(self, d: date) -> dict:
        aid, km = self._new_id(), self.rng.uniform(2.5, 5.0)
        _, times = self._times(d, 12.5)
        secs = km * 720
        a = {"activityId": aid, "activityName": "Walk", **times, "activityType": {"typeKey": "walking"},
             "distance": km * 1000, "duration": secs, "movingDuration": secs, "elapsedDuration": secs,
             "averageSpeed": km * 1000 / secs, "averageHR": 95, "maxHR": 112, "calories": round(km * 55)}
        self.store.put("activity", str(aid), a)
        return {**a, "_start_h": 12.5}

    # Health
    def daily(self, d: date, acts: list[dict], prev_hard: bool, late: bool) -> None:
        r, pr = self.rng, self.progress(d)
        ill = self.is_ill(d) or d == self.ill[0] - timedelta(days=1)
        key = d.isoformat()
        rhr = round(57 - 4 * pr + r.gauss(0, 1.1) + (1.5 if prev_hard else 0) + (7 if ill else 0))
        hrv = max(20, 46 + 9 * pr + r.gauss(0, 4) - (6 if prev_hard else 0) - (14 if ill else 0))
        self.hrv_hist.append(hrv)
        base = self.hrv_hist[-60:]
        mean = sum(base) / len(base)
        week = sum(self.hrv_hist[-7:]) / len(self.hrv_hist[-7:])
        low, high = round(mean * 0.9), round(mean * 1.12)
        status = "BALANCED" if low <= week <= high else "LOW" if week < low * 0.92 else "UNBALANCED"
        self.store.put("hrv", key, {"calendarDate": key, "lastNightAvg": round(hrv), "weeklyAvg": round(week),
                                    "baseline": {"balancedLow": low, "balancedUpper": high}, "status": status})

        resp = round(14.6 + r.gauss(0, 0.35) + (1.4 if ill else 0), 1)
        spo2 = round(95.5 + r.gauss(0, 0.8), 1)
        self.sleep(d, ill, late, rhr, resp, spo2)

        run_km = sum((a.get("distance") or 0) for a in acts) / 1000
        steps = round(r.uniform(5500, 10500) + run_km * 1300)
        active = sum(a.get("calories") or 0 for a in acts) + round(steps * 0.03)
        self.store.put("daily_summary", key, {
            "calendarDate": key,
            "movement": {"steps": {"value": steps, "goal": 9000}, "floorsAscended": {"value": r.randint(3, 14)}},
            "heartRate": {"restingValue": rhr, "minValue": rhr - 3},
            "calories": {"burnedTotal": 1750 + active, "burnedActive": active, "burnedResting": 1750},
            "intensityMinutes": {"moderate": r.randint(10, 40), "vigorous": round(sum(a.get("hrTimeInZone_4", 0) + a.get("hrTimeInZone_5", 0) for a in acts) / 60)},
            "stress": {"avgLevel": r.randint(22, 38) + (10 if ill else 0), "highStressDurationInMillis": r.randint(0, 50) * 60000,
                       "restDurationInMillis": r.randint(300, 520) * 60000},
            "bodyBattery": {"maxValue": max(30, min(100, round(88 - (25 if ill else 0) + r.gauss(0, 6)))),
                            "minValue": r.randint(8, 25), "chargedValue": r.randint(45, 75), "drainedValue": r.randint(50, 80)},
            "respiration": {"avgValue": resp}, "pulseOx": {"avgValue": spo2},
            "hydration": {"consumedInMl": r.randint(1200, 2600), "goalInMl": 2500},
        })

    def sleep(self, d: date, ill: bool, late: bool, rhr: int, resp: float, spo2: float) -> None:
        r, key = self.rng, d.isoformat()
        weekend = d.weekday() in (5, 6)
        bed = 22.9 + r.gauss(0, 0.45) + (0.7 if weekend else 0) + (0.4 if late else 0)
        hours = max(5.0, min(9.2, 7.3 + r.gauss(0, 0.55) - (0.3 if late else 0) + (0.3 if weekend else 0)))
        secs = round(hours * 3600)
        deep = r.uniform(0.13, 0.21) - (0.04 if late else 0)
        rem = r.uniform(0.18, 0.25)
        awake = r.uniform(0.02, 0.06) + (0.03 if ill else 0)
        score = round(max(35, min(96, 45 + 7 * hours - 25 * awake + 60 * (deep - 0.15) + r.gauss(0, 3) - (12 if ill else 0))))
        start_local = datetime(d.year, d.month, d.day) - timedelta(days=1) + timedelta(hours=bed)
        start_ms = int(start_local.replace(tzinfo=UTC).timestamp() * 1000)
        gmt_ms = start_ms - TZ_OFFSET_H * 3_600_000

        def q(x: float) -> str:
            return "EXCELLENT" if x >= 90 else "GOOD" if x >= 80 else "FAIR" if x >= 60 else "POOR"

        summary = {
            "calendarDate": key, "sleepTimeSeconds": secs,
            "sleepStartTimestampGMT": gmt_ms, "sleepEndTimestampGMT": gmt_ms + (secs + round(awake * secs)) * 1000,
            "sleepStartTimestampLocal": start_ms, "sleepEndTimestampLocal": start_ms + (secs + round(awake * secs)) * 1000,
            "deepSleepSeconds": round(deep * secs), "remSleepSeconds": round(rem * secs),
            "lightSleepSeconds": round((1 - deep - rem) * secs), "awakeSleepSeconds": round(awake * secs),
            "awakeCount": r.randint(0, 3) + (2 if ill else 0), "avgSleepStress": round(r.uniform(12, 22) + (12 if ill else 0), 1),
            "avgHeartRate": rhr + 4.0, "averageRespirationValue": resp,
            "lowestRespirationValue": resp - 2.5, "highestRespirationValue": resp + 3.5,
            "averageSpO2Value": spo2, "lowestSpO2Value": round(spo2 - r.uniform(3, 6)), "highestSpO2Value": 99,
            "breathingDisruptionSeverity": "LOW" if r.random() < 0.06 else "NONE",
            "sleepScoreFeedback": "POSITIVE_LONG_AND_DEEP" if score >= 80 else "NEGATIVE_SHORT",
            "sleepScoreInsight": "NONE",
            "sleepScores": {
                "overall": {"value": score, "qualifierKey": q(score)},
                "totalDuration": {"qualifierKey": q(100 - abs(8 - hours) * 15)},
                "stress": {"qualifierKey": q(95 - (25 if ill else 0) - r.uniform(0, 15))},
                "awakeCount": {"qualifierKey": q(100 - awake * 600)},
                "deepPercentage": {"qualifierKey": q(60 + deep * 200)},
                "remPercentage": {"qualifierKey": q(55 + rem * 160)},
                "lightPercentage": {"qualifierKey": "GOOD"},
                "restlessness": {"qualifierKey": q(92 - (20 if late else 0) - r.uniform(0, 15))},
            },
        }
        self.store.put("sleep_summary", key, summary)
        self.store.put("sleep_detail", key, {"calendarDate": key, "sleepNeed": {"actual": 480 + r.randint(-15, 25)}})
        hour0 = gmt_ms // 3_600_000 * 3_600_000
        hourly = [[hour0 + h * 3_600_000, round(spo2 + r.gauss(0, 1.0))] for h in range(int(hours) + 2)]
        self.store.put("spo2", key, {"calendarDate": key, "averageSpO2": spo2, "spO2HourlyAverages": hourly})

    def weigh(self, d: date, kg: float) -> None:
        key = d.isoformat()
        fat = 21 - 3 * self.progress(d) + self.rng.gauss(0, 0.4)
        self.store.put("weight", key, {"summaryDate": key, "latestWeight": {
            "weight": round(kg * 1000), "bodyFat": round(fat, 1), "muscleMass": round(kg * 1000 * 0.44)}})

    def food(self, d: date) -> None:
        r, key = self.rng, d.isoformat()
        kcal = round(r.uniform(1850, 2450))
        self.store.put("food_log", key, {
            "dailyNutritionContent": {"calories": kcal, "protein": round(r.uniform(105, 155)),
                                      "carbs": round(kcal * 0.45 / 4), "fat": round(kcal * 0.3 / 9)},
            "dailyNutritionGoals": {"calories": 2200, "protein": 140},
            "mealDetails": [{"loggedFoods": [1]} for _ in range(r.randint(2, 4))]})


# Run streams and FIT files

STEP = 2  # seconds between samples


def _hr_for(speed_m_s: float, vdot: float) -> float:
    """Heart rate that makes Daniels' HR-based VDOT come out at `vdot` (inverse of D.vdot_from_hr)."""
    hrr = (D.vo2_cost(speed_m_s * 60) - 3.5) / (vdot - 3.5)
    return HR_REST + min(0.99, hrr) * (HR_MAX - HR_REST)


def _stream(segs: list[tuple[int, float]], drift: float, r: random.Random,
            vdot: float) -> list[tuple[float, float, int]]:
    """(speed m/s, cumulative distance m, heart rate) every STEP seconds."""
    total = sum(s for s, _ in segs)
    out, dist, hr, t = [], 0.0, float(HR_REST + 40), 0
    for secs, pace in segs:
        v = 1000 / pace
        for _ in range(0, secs, STEP):
            sp = v * (1 + r.gauss(0, 0.025))
            target = _hr_for(v, vdot) * (1 + drift * t / total)
            hr += (target - hr) * (1 - math.exp(-STEP / 25)) + r.gauss(0, 0.6)
            dist += sp * STEP
            out.append((sp, dist, round(min(hr, HR_MAX))))
            t += STEP
    return out


def _fastest(stream: list[tuple[float, float, int]], meters: float) -> float | None:
    """Fastest time over `meters` anywhere in the run, in seconds."""
    best, j = None, 0
    for i in range(len(stream)):
        while j < len(stream) and stream[j][1] - stream[i][1] < meters:
            j += 1
        if j == len(stream):
            break
        t = (j - i) * STEP
        best = t if best is None else min(best, t)
    return best


_FIT_EPOCH = datetime(1989, 12, 31, tzinfo=UTC)
_CRC = [0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
        0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400]


def _crc(data: bytes, crc: int = 0) -> int:
    for b in data:
        for nib in (b & 0xF, b >> 4):
            tmp = _CRC[crc & 0xF]
            crc = (crc >> 4) & 0x0FFF
            crc ^= tmp ^ _CRC[nib]
    return crc


def _write_fit(path, aid: int, start_utc: datetime, stream: list[tuple[float, float, int]]) -> None:
    """A minimal FIT activity file: file_id plus one record per sample (time, distance, speed, HR)."""
    t0 = int((start_utc.replace(tzinfo=UTC) - _FIT_EPOCH).total_seconds())
    body = bytearray()
    # definition 0 = file_id(0): type enum, manufacturer uint16, time_created uint32
    body += struct.pack("<BBBHB", 0x40, 0, 0, 0, 3) + bytes([0, 1, 0x00, 1, 2, 0x84, 4, 4, 0x86])
    body += struct.pack("<BBHI", 0x00, 4, 255, t0)
    # definition 1 = record(20): timestamp, distance (cm), enhanced_speed (mm/s), heart_rate
    body += struct.pack("<BBBHB", 0x41, 0, 0, 20, 4) + bytes([253, 4, 0x86, 5, 4, 0x86, 73, 4, 0x86, 3, 1, 0x02])
    for k, (sp, dist, hr) in enumerate(stream):
        body += struct.pack("<BIIIB", 0x01, t0 + k * STEP, round(dist * 100), round(sp * 1000), hr)
    header = struct.pack("<BBHI4s", 14, 0x20, 2132, len(body), b".FIT")
    header += struct.pack("<H", _crc(header))
    data = header + bytes(body)
    data += struct.pack("<H", _crc(data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{aid}_ACTIVITY.fit", data)
    path.write_bytes(buf.getvalue())
