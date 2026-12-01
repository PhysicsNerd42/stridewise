"""Adaptive weekly plan built on Daniels' Running Formula.

Group runs (schedule.group_days, optional: a club, a running group, a friend's session) are inputs: they aren't prescribed. After each
one we classify it by time in Daniels zones and count it toward the week.

Your own runs (schedule.own_run_days) are what the plan prescribes:
  * The long run (Daniels L). In the race block it alternates:
    odd weeks a pure E long run, even weeks a long run with an M-pace finish. It stays pure E
    if the day before was hard.
  * Other own days: E + strides by default. In the race block, schedule.quality_day becomes the
    T session (Daniels Q2) unless the week already had threshold work. The day after the long
    run is a recovery run.

Phases: base (until goals.base_phase_end, or 12 weeks before the race; Daniels phase I–II:
E + strides, one L of 25–30% of weekly volume, light R), then the race block, race week, and
recovery (1 E day per 3 km). With no goal race set, the plan stays in base building.
Health status and readiness can downgrade any of today's sessions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd

from . import daniels as D
from .strength import SESSIONS
from .units import KM_PER_MI, Units, from_settings

DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
SESSION_TO_Q = {"T (threshold)": "T", "I (intervals)": "I", "R (speed)": "R",
                "M (marathon pace)": "M", "L (long)": "L", "Race": "Race"}
HARD = {"T", "I", "R", "M", "Race"}


@dataclass
class DayPlan:
    day: date
    dow: str
    state: str  # done | today | planned | missed
    title: str
    detail: list[str] = field(default_factory=list)
    actual: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)  # group / own / quality / easy / rest / strength / warn


@dataclass
class WeekPlan:
    phase: str
    phase_note: str
    week_start: date
    target_km: float
    long_min: float
    days: list[DayPlan]
    group_summary: list[str]
    notes: list[str]


RACE_BLOCK_WEEKS = 12


def race_info(cfg: dict) -> tuple[str, date, date] | None:
    """(race name, race date, end of base phase), or None when no goal race is set."""
    goals = cfg.get("goals") or {}
    race = goals.get("race") or {}
    if not race.get("date"):
        return None
    race_day = pd.Timestamp(race["date"]).date()
    base_end = (pd.Timestamp(goals["base_phase_end"]).date() if goals.get("base_phase_end")
                else race_day - timedelta(weeks=RACE_BLOCK_WEEKS))
    return race.get("name") or "Goal race", race_day, base_end


def phase_for(today: date, cfg: dict) -> tuple[str, str, int]:
    info = race_info(cfg)
    if info is None:
        return "base", "Base building (Daniels phase I–II). Set a goal race on the Goals page to start a race block", 0
    name, race, base_end = info
    if today <= base_end:
        weeks_left = (base_end - today).days // 7 + 1
        return "base", f"Base building (Daniels phase I–II): {weeks_left} wk until the {name} block", 0
    if today <= race:
        block_week = (today - base_end).days // 7 + 1
        to_race = (race - today).days
        if to_race <= 6:
            return "prerace", f"Race week: {name} on {race:%a %b %d}", block_week
        return "race", f"{name} block, week {block_week} ({to_race // 7} wk to race)", block_week
    return "recovery", "Post-race recovery (Daniels: 1 E day per 3 km raced), then pick the next goal", 0


def own_run_days(cfg: dict) -> dict[str, str]:
    sch = cfg["schedule"]
    own = dict(sch.get("own_run_days") or {"Sun": "long", "Wed": "easy", "Fri": "easy", "Tue": "easy"})
    n_own = max(int(sch.get("run_days_target", 4)) - len(sch.get("group_days") or []), 0)
    return dict(list(own.items())[:n_own])


def _last_break(runs: pd.DataFrame, today: date, min_gap: int = 6) -> tuple[date, date] | None:
    """Most recent gap of ≥ min_gap days without running in the last 12 weeks: (last run before, first run after)."""
    days = sorted({d.date() for d in runs["date"] if d.date() <= today})
    horizon = today - timedelta(weeks=12)
    for i in range(len(days) - 1, 0, -1):
        before, after = days[i - 1], days[i]
        if after < horizon:
            break
        if (after - before).days - 1 >= min_gap:
            return before, after
    return None


def week_target_km(wk: pd.DataFrame, today: date, cfg: dict, runs: pd.DataFrame | None = None) -> tuple[float, str]:
    """Weekly volume target.

    After a break (Daniels table 9.2): over a return period as long as the break, run the first
    half at 50% and the second half at 75% of pre-break load (breaks of 4–8 weeks: thirds at
    33/50/75%), then 100%. Otherwise hold volume 3–4 weeks, then add 1 mile (1.6 km) per run per week.
    Either way, cap any single week at +30% over the last full week, to keep ramps gentle.
    """
    u = from_settings(cfg)
    week_start = today - timedelta(days=today.weekday())
    done_weeks = wk[wk.index < pd.Timestamp(week_start)]
    last4 = done_weeks["run_km"].tail(4)
    if last4.empty:
        return 25.0, "default"
    nruns = int(cfg["schedule"].get("run_days_target", 4))
    last_full = float(done_weeks["run_km"].iloc[-1])
    cap = max(last_full * 1.3, last_full + D.next_mileage_step(nruns) / 2)

    brk = _last_break(runs, today) if runs is not None and not runs.empty else None
    if brk:
        last_before, first_after = brk
        gap = (first_after - last_before).days - 1
        pre = wk[(wk.index < pd.Timestamp(last_before) - timedelta(days=6))
                 & (wk.index >= pd.Timestamp(last_before) - timedelta(weeks=7))]["run_km"]
        prebreak = float(pre.median()) if len(pre) else float(last4.max())
        since = (today - first_after).days
        if gap <= 28:
            frac = 0.5 if since < gap / 2 else 0.75 if since < gap else 1.0
        else:
            period = min(gap, 56)
            frac = 0.33 if since < period / 3 else 0.5 if since < 2 * period / 3 else 0.75 if since < period else 1.0
        daniels = frac * prebreak
        target = min(daniels, cap)
        note = (f"returning from a {gap}-day break after {last_before:%b %d}; Daniels: {frac:.0%} of your "
                f"pre-break {u.distance(prebreak):.0f} {u.dist}/wk = {u.distance(daniels):.0f} {u.dist}")
        if target < daniels - 0.5:
            note += f", capped at +30% over last week ({u.distance(last_full):.0f} {u.dist}) → {u.distance(target):.0f} {u.dist}"
        return target, note

    base = float(last4.median())
    stable = len(last4) >= 3 and last4.tail(3).min() >= 0.9 * last4.tail(3).max() and last4.tail(3).min() > 0
    if stable:
        step = round(u.distance(KM_PER_MI), 1)
        return min(base + D.next_mileage_step(nruns), cap), (
            f"3+ steady weeks at ~{u.distance(base):.0f} {u.dist} → Daniels step: +{step:g} {u.dist} per run "
            f"(+{step * nruns:g} {u.dist})")
    return min(base, cap), f"holding ~{u.distance(base):.0f} {u.dist}/wk (Daniels: stay 3–4 weeks before stepping up)"


def describe(kind: str, p: D.Paces, weekly_km: float, long_min: float, e_min: int,
             u: Units = Units()) -> tuple[str, list[str]]:
    lim = D.session_limits(weekly_km)
    e = f"{u.pace(p.e_fast)}–{u.pace(p.e_slow)}/{u.dist}"
    if kind == "T":
        reps = max(2, min(5, int(lim["T_km"] / KM_PER_MI)))
        return "Threshold (T) run", [
            f"10–15 min E, then {reps} × {"1 mile" if u.imperial else "1.6 km"} at T {u.pace(p.t)}/{u.dist} with 1 min rest, then 10 min E.",
            "Or a steady 20 min tempo at T. 'Comfortably hard': you could hold it for about an hour in a race.",
            f"Daniels cap: T ≤ 10% of weekly volume (≈ {u.distance(lim['T_km']):.1f} {u.dist}).",
        ]
    if kind == "L":
        return "Long run (L)", [
            f"{long_min:.0f} min at E pace {e}. Fully conversational.",
            "Daniels cap: lesser of 25–30% of weekly volume or 150 min.",
        ]
    if kind == "LM":
        m_min = min(30, max(15, int(long_min * 0.25)))
        return "Long run with M finish", [
            f"{long_min - m_min:.0f} min E ({e}), then {m_min} min at M pace {u.pace(p.m)}/{u.dist}, then 5 min easy.",
            "If the M segment feels hard, cap it at 15 min. It should feel steady, not like a race.",
        ]
    if kind == "Lshort":
        return "Long run (shortened)", [
            f"{long_min * 0.85:.0f} min at E pace {e}. Shortened ~15% because recent sessions were hard.",
        ]
    if kind == "recovery":
        return "Recovery run or rest", [f"20–30 min very easy (slow end of {e}) or rest. Your legs are still recovering from the long run."]
    return "Easy run (E) + strides", [
        f"{e_min} min at E pace {e}, then 6–8 × 20 s strides (quick and relaxed, full recovery).",
    ]


def _group_note(prev_q: str | None, p: D.Paces, u: Units = Units()) -> list[str]:
    e = f"{u.pace(p.e_fast)}–{u.pace(p.e_slow)}/{u.dist}"
    base = [f"Workout? Hard reps ≈ T {u.pace(p.t)}/{u.dist} (I {u.pace(p.i)} for short reps), not all-out.",
            f"Social run? Keep it easy, {e}."]
    if prev_q:
        base.insert(0, f"Yesterday was a hard session ({prev_q}). If the group does a workout, run it controlled or join the easy group.")
    return base


@dataclass
class _Week:
    """Facts shared by every day's decision in build_week."""
    today: date
    u: Units
    p: D.Paces
    runs: pd.DataFrame
    acts: pd.DataFrame
    phase: str
    block_week: int
    group_days: set[str]
    own: dict[str, str]
    target_km: float
    long_min: float
    e_min: int
    week_qs: list[str]
    recovery_dow: str | None
    quality_dow: str

    def q_on(self, d: date) -> str | None:
        """Hard-session type actually run on day d (None if easy / no run)."""
        s = self.runs[self.runs["date"] == pd.Timestamp(d)]["session"]
        qs = [SESSION_TO_Q[x] for x in s if SESSION_TO_Q.get(x) in HARD]
        return qs[0] if qs else None

    def describe(self, kind: str) -> tuple[str, list[str]]:
        return describe(kind, self.p, self.target_km, self.long_min, self.e_min, self.u)


def build_week(today: date, cfg: dict, runs: pd.DataFrame, acts: pd.DataFrame, wk: pd.DataFrame,
               p: D.Paces, sick_key: str, ready_score: int, easy_until: date | None = None) -> WeekPlan:
    """This week, day by day: what happened on past days and what to do today and on the days left."""
    phase, note, block_week = phase_for(today, cfg)
    u = from_settings(cfg)
    sch = cfg["schedule"]
    own = own_run_days(cfg)
    week_start = today - timedelta(days=today.weekday())
    target_km, target_note = _this_weeks_target(wk, runs, acts, cfg, today, easy_until, u)
    e_spk = (p.e_fast + p.e_slow) / 2
    long_min = min(150.0, 0.28 * target_km * e_spk / 60)
    notes = [f"Weekly target ≈ {u.distance(target_km):.0f} {u.dist} ({target_note})."]

    done_km = float(runs[(runs["date"] >= pd.Timestamp(week_start)) & (runs["date"] <= pd.Timestamp(today))]["distance_km"].sum())
    remaining_own = [d for d in DOW[today.weekday():] if d in own]
    remaining_km = max(target_km - done_km, 0)
    long_dow = next((d for d, k in own.items() if k == "long"), None)
    w = _Week(today, u, p, runs, acts, phase, block_week, set(sch.get("group_days") or []), own, target_km, long_min,
              e_min=int(max(30, min(55, (remaining_km - long_min * 60 / e_spk) / max(len(remaining_own), 1) * e_spk / 60))),
              week_qs=[], recovery_dow=DOW[(DOW.index(long_dow) + 1) % 7] if long_dow else None,
              quality_dow=sch.get("quality_day") or "Wed")
    w.week_qs = [q for q in (w.q_on(week_start + timedelta(days=i)) for i in range(7)) if q]

    week_acts = acts[(acts["date"] >= pd.Timestamp(week_start)) & (acts["date"] <= pd.Timestamp(today))]
    strength_target = int(sch.get("strength_days_target", 3))
    strength_left = max(strength_target - int((week_acts["kind"] == "strength").sum()), 0)
    strength_days = dict(list((sch.get("strength_days") or {"Mon": "B", "Wed": "A", "Fri": "C"}).items())[:strength_target])

    days: list[DayPlan] = []
    planned_hard_prev: str | None = None
    for i in range(7):
        d, dow = week_start + timedelta(days=i), DOW[i]
        actual = _actual_lines(w, d)
        if d < today:
            day, planned_hard_prev = _past_day(w, d, dow, actual)
            days.append(day)
            continue
        prev_d = d - timedelta(days=1)
        prev_hard = w.q_on(prev_d) if prev_d < today else planned_hard_prev
        day = DayPlan(d, dow, "today" if d == today else "planned", "")
        day.title, day.detail, day.tags, hard_today = _session(w, d, dow, prev_hard)
        if strength_days.get(dow) and strength_left > 0 and "quality" not in day.tags:
            s = SESSIONS[strength_days[dow]]
            day.detail.append(f"{s['name']} (~{s['minutes']} min). See the Strength section.")
            day.tags.append("strength")
            strength_left -= 1
        if easy_until and d <= easy_until:
            _back_from_illness(day, easy_until, sick_key)
        if day.state == "today":
            _todays_health(day, sick_key, ready_score)
            if actual:
                day.state, day.detail = "done", [f"Planned: {day.title}"]
                day.title = "Group run" if dow in w.group_days else "Done today"
        day.actual = actual
        planned_hard_prev = hard_today
        days.append(day)

    group_summary = [f"{d.dow}: " + "; ".join(x.split("→")[-1].strip() for x in d.actual if "→" in x)
                     for d in days if "group" in d.tags and d.actual]
    notes += _progression_note(sch, w.group_days)
    return WeekPlan(phase, note, week_start, target_km, long_min, days, group_summary, notes)


def _this_weeks_target(wk, runs, acts, cfg, today, easy_until, u) -> tuple[float, str]:
    """The Daniels target, held at last week's if last week fell short, trimmed after illness."""
    target_km, note = week_target_km(wk, today, cfg, runs)
    last = review(wk, runs, acts, cfg, today, weeks=1)
    if last:
        lw = last[-1]
        if not lw.context and lw.compliance < 0.8 and target_km > lw.target_km:
            target_km = lw.target_km
            note += (f"; held at last week's target because you ran {u.distance(lw.actual_km):.0f} of "
                     f"{u.distance(lw.target_km):.0f} {u.dist} ({lw.compliance:.0%}). Finish a full week before stepping up")
    if easy_until and easy_until >= today:
        target_km *= 0.75
        note += "; trimmed 25% while you come back from being sick"
    return target_km, note


def _actual_lines(w: _Week, d: date) -> list[str]:
    """What was recorded on day d, one line per activity."""
    out = []
    for _, a in w.acts[w.acts["date"] == pd.Timestamp(d)].iterrows():
        if a["kind"] == "run":
            rr = w.runs[w.runs["id"] == a["id"]]
            sess = rr["session"].iloc[0] if not rr.empty else "run"
            out.append(f"{a['name']}: {w.u.distance(a['distance_km']):.1f} {w.u.dist} @ {w.u.pace(a['pace_s_km'])}/{w.u.dist}, "
                       f"HR {a['avg_hr'] or 0:.0f} → {sess}")
        else:
            out.append(f"{a['name']}: {a['duration_min']:.0f} min {a['type'].replace('_', ' ')}")
    return out


def _past_day(w: _Week, d: date, dow: str, actual: list[str]) -> tuple[DayPlan, str | None]:
    """A day already over: done, missed, or rest. Also returns its hard-session type, if any."""
    is_run_day = dow in w.group_days or dow in w.own
    state = "done" if actual else ("missed" if is_run_day else "done")
    title = ("Group run" if dow in w.group_days else "Done") if actual else ("Rest" if not is_run_day else "No run logged")
    q = w.q_on(d)
    tags = (["group"] if dow in w.group_days else []) + (["quality"] if q else [])
    return DayPlan(d, dow, state, title, [], actual, tags), q


def _session(w: _Week, d: date, dow: str, prev_hard: str | None) -> tuple[str, list[str], list[str], str | None]:
    """(title, detail, tags, hard-session type) for a day still to come."""
    if dow in w.group_days:
        return "Group run (the group decides the session)", _group_note(prev_hard, w.p, w.u), ["group"], None
    if dow not in w.own:
        return "Rest / mobility", ["Rest, or a 20–30 min walk + 10 min mobility."], ["rest"], None
    if w.own[dow] == "long":
        return _long_run(w, d)
    if w.phase == "race" and dow == w.quality_dow and "T" not in w.week_qs and not (prev_hard and prev_hard in HARD):
        title, detail = w.describe("T")
        detail.append("No threshold work yet this week, so this is your T session. Keep tomorrow easy.")
        return title, detail, ["own", "quality"], "T"
    title, detail = w.describe("recovery" if dow == w.recovery_dow else "E")
    return title, detail, ["own", "easy"], None


def _long_run(w: _Week, d: date) -> tuple[str, list[str], list[str], str | None]:
    """Long run: M-pace finish on even race-block weeks, shortened or kept easy after hard days."""
    yday_hard = w.q_on(d - timedelta(days=1)) if d - timedelta(days=1) < w.today else None
    if w.phase == "race" and w.block_week % 2 == 0 and not yday_hard:
        k = "LM"
    elif yday_hard and len(w.week_qs) >= 2:
        k = "Lshort"
    elif w.phase in ("prerace", "recovery"):
        k = "E"
    else:
        k = "L"
    title, detail = w.describe(k)
    if yday_hard:
        detail.append(f"Yesterday's run was {yday_hard}-type, so keep today entirely at E (no pace work).")
    return title, detail, ["own", "quality" if k in ("L", "LM") else "easy"], "M" if k == "LM" else None


def _back_from_illness(day: DayPlan, easy_until: date, sick_key: str) -> None:
    """After illness: no pace work until easy_until (unless today is already a rest day for health)."""
    if "quality" in day.tags and not (day.state == "today" and sick_key in ("possible", "likely")):
        day.title = f"{day.title} → easy (back from illness)"
        day.detail.insert(0, f"Rule of thumb after illness: one easy day for each day you were sick, so no pace work "
                             f"until after {easy_until:%a %b %d}. Run this at E effort and stop if symptoms return.")
        day.tags = [t for t in day.tags if t != "quality"] + ["easy", "warn"]
    elif "group" in day.tags:
        day.detail.insert(0, f"Back from illness: run with the easy group (no hard reps) until after {easy_until:%a %b %d}.")
        day.tags.append("warn")


def _todays_health(day: DayPlan, sick_key: str, ready_score: int) -> None:
    """Downgrade today's session when overnight signals or readiness say so."""
    if sick_key in ("possible", "likely"):
        day.title = "Rest: health warning"
        day.detail = ["Overnight signals suggest your body is fighting something. Skip running, including any group run. "
                      "A 20–30 min walk is fine if you feel OK. Hydrate, sleep, and re-check tomorrow.",
                      "Daniels: when unsure between two sessions, choose the less stressful one."]
        day.tags = ["rest", "warn"]
    elif sick_key == "watch" or ready_score < 50:
        why = "Recovery signals are off your baseline" if sick_key == "watch" else f"Readiness is {ready_score}/100"
        if "quality" in day.tags:
            day.title = f"{day.title} → easy today"
            day.detail.insert(0, f"{why}. Run it at E effort and save the pace work for another day.")
            day.tags = [t for t in day.tags if t != "quality"] + ["warn"]
        elif "group" in day.tags:
            day.detail.insert(0, f"{why}. If the group does a workout today, sit in the easy group or skip the hard reps.")
            day.tags.append("warn")


def _progression_note(sch: dict, group_days: set[str]) -> list[str]:
    """Suggest the next run day once the current schedule is below the runs-per-week goal."""
    nown = int(sch.get("run_days_target", 4))
    if nown >= int(sch.get("run_days_goal", 5)):
        return []
    nxt = list(sch.get("own_run_days", {}).keys())[max(nown - len(group_days), 0):][:1]
    if not nxt:
        return []
    return [f"Progression: once {nown} runs/week feel routine for 3 weeks, add an easy run on {nxt[0]} "
            f"(set runs per week to {nown + 1} on the Goals page)."]


# Plan vs actual


@dataclass
class WeekReview:
    week_start: date
    target_km: float
    actual_km: float
    runs_target: int
    runs_done: int
    long_target_km: float
    long_done_km: float
    strength_target: int
    strength_done: int
    hard_sessions: int
    ramp: float | None         # actual vs previous week's actual (1.10 = +10%)
    context: str = ""          # race | recovery | taper | ""

    @property
    def compliance(self) -> float:
        return self.actual_km / self.target_km if self.target_km else 1.0

    @property
    def verdict(self) -> str:
        if self.context == "race":
            return "race week"
        if self.context == "recovery":
            return "post-race recovery"
        if self.context == "taper":
            return "taper"
        c = self.compliance
        if c < 0.8:
            return "short"
        if c > 1.15:
            return "over"
        return "on target"


def review(wk: pd.DataFrame, runs: pd.DataFrame, acts: pd.DataFrame, cfg: dict, today: date,
           weeks: int = 6) -> list[WeekReview]:
    """What each finished week asked for vs what you did.

    Each week's target is recomputed from the data available at the start of that week, the
    same way the live plan does it, so the comparison is fair.
    """
    if wk.empty or runs.empty:
        return []
    sch = cfg["schedule"]
    this_monday = today - timedelta(days=today.weekday())
    races = runs[runs["session"] == "Race"]
    out = []
    for i in range(weeks, 0, -1):
        ws = this_monday - timedelta(weeks=i)
        we = ws + timedelta(days=6)
        prior = wk[wk.index < pd.Timestamp(ws)]
        if prior.empty:
            continue
        target, _ = week_target_km(wk, ws, cfg, runs)
        r = runs[(runs["date"] >= pd.Timestamp(ws)) & (runs["date"] <= pd.Timestamp(we))]
        a = acts[(acts["date"] >= pd.Timestamp(ws)) & (acts["date"] <= pd.Timestamp(we))]
        actual = float(r["distance_km"].sum())
        prev = runs[(runs["date"] >= pd.Timestamp(ws - timedelta(weeks=1))) & (runs["date"] < pd.Timestamp(ws))]
        prev_km = float(prev["distance_km"].sum())
        hard = int(sum(1 for x in r["session"] if SESSION_TO_Q.get(x) in HARD))
        ctx = "race" if (r["session"] == "Race").any() else ""
        # Daniels: one easy day per 3 km raced, so a marathon means ~2 weeks of recovery
        for _, rc in races[races["date"] < pd.Timestamp(ws)].iterrows():
            if rc["distance_km"] >= 15 and pd.Timestamp(ws) <= rc["date"] + pd.Timedelta(days=rc["distance_km"] / 3):
                ctx = ctx or "recovery"
        for _, rc in races[races["date"] > pd.Timestamp(we)].iterrows():
            if rc["distance_km"] >= 30 and rc["date"] <= pd.Timestamp(we) + pd.Timedelta(days=14):
                ctx = ctx or "taper"
        out.append(WeekReview(
            ws, target, actual, int(sch.get("run_days_target", 4)), int(r["date"].nunique()),
            0.28 * target, float(r["distance_km"].max()) if len(r) else 0.0,
            int(sch.get("strength_days_target", 3)), int((a["kind"] == "strength").sum()), hard,
            actual / prev_km if prev_km > 0 else None, ctx))
    return out
