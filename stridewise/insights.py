"""Turn analysis results into ranked callouts, a last-24h check, and a scorecard with actions."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import daniels as D
from .sleep import hhmm
from .units import KM_PER_MI


@dataclass
class Item:
    title: str
    body: str
    level: str  # good | info | warning | serious | critical
    weight: float = 0.0  # ranking
    action: str = ""


@dataclass
class ScoreRow:
    area: str
    metric: str
    value: str
    trend: str
    level: str  # good | warning | serious
    why: str
    action: str


@dataclass
class Insights:
    callouts: list[Item] = field(default_factory=list)
    last24: list[Item] = field(default_factory=list)
    score: list[ScoreRow] = field(default_factory=list)
    quality: list[tuple[str, str, str, str]] = field(default_factory=list)  # (what, value, level, why)


def _pct_change(a: float | None, b: float | None) -> float | None:
    if a is None or b is None or pd.isna(a) or pd.isna(b) or b == 0:
        return None
    return (a - b) / abs(b)


def _arrow(delta: float | None, good_if_up: bool = True, fmt: str = "{:+.1f}") -> str:
    if delta is None or pd.isna(delta):
        return "–"
    s = fmt.format(delta)
    arrow = "▲" if delta > 0 else "▼" if delta < 0 else "■"
    return f"{arrow} {s}"


def build(ctx) -> Insights:  # ctx: report.Context
    """All callouts, last-24-hour notes, scorecard rows and data-confidence rows for the report."""
    ins = Insights()
    _health_status(ctx, ins)
    _readiness(ctx, ins)
    _today_session(ctx, ins)
    _last_24h(ctx, ins)
    _checkin(ctx, ins)
    _load_ramp(ctx, ins)
    _hrv_trend(ctx, ins)
    _last_week(ctx, ins)
    _scorecard(ctx, ins)
    _data_confidence(ctx, ins)
    _highlights(ctx, ins)
    return ins


def _health_status(ctx, ins: Insights) -> None:
    """Health status: the sick indicator in plain words."""
    sk = ctx.sick
    lvl = {"healthy": "good", "watch": "warning", "possible": "serious", "likely": "critical"}[sk.status_key]
    top = [x for x in sk.drivers if x["contribution"] > 0][:3]
    if top and lvl == "good":
        why = ("Within your normal range overall. Slightly off: " + "; ".join(
            f"{x['label']} {x['value']:.0f}{x['unit']} (normal {x['baseline']:.0f})" for x in top[:2] if x["value"] is not None) + ".")
    elif top:
        why = "; ".join(f"{x['label']} {x['value']:.0f}{x['unit']} vs your normal {x['baseline']:.0f}{x['unit']}"
                        for x in top if x["value"] is not None)
    else:
        why = "Overnight heart rate, HRV, breathing rate and blood oxygen are all within your normal range."
    ins.callouts.append(Item(f"Health: {sk.status_label}", why, lvl,
                             weight=100 if lvl != "good" else 5))
    if bool(sk.table.loc[sk.today, "hard_yesterday"]) and lvl != "good":
        ins.callouts[-1].body += " (Some of this is normal after yesterday's hard session, so heart signals count for half.)"


def _readiness(ctx, ins: Insights) -> None:
    """Readiness score and its weakest part."""
    r = ctx.ready
    rl = "good" if r.score >= 70 else "warning" if r.score >= 50 else "serious"
    weakest = min(r.parts.items(), key=lambda kv: kv[1][0]) if r.parts else None
    ins.callouts.append(Item(f"Readiness {r.score}/100: {r.label}",
                             f"Weakest factor: {weakest[0]}, {weakest[1][1]}." if weakest else "",
                             rl, weight=60 if rl != "good" else 10))


def _today_session(ctx, ins: Insights) -> None:
    """What today's plan says (or how today's run went)."""
    today = ctx.today
    tdy = next((x for x in ctx.week.days if x.day == today.date()), None)
    if tdy and tdy.state == "done":
        nxt = next((x for x in ctx.week.days if x.day > today.date() and x.state == "planned"), None)
        ins.callouts.append(Item(f"Today ({tdy.dow}): {tdy.title} done ✓",
                                 "; ".join(a.split(": ", 1)[-1] for a in tdy.actual) + "."
                                 + (f" Next: {nxt.dow}, {nxt.title}." if nxt else ""), "good", weight=50))
    elif tdy:
        ins.callouts.append(Item(f"Today ({tdy.dow}): {tdy.title}", " ".join(tdy.detail[:2]), "info", weight=50))


def _last_24h(ctx, ins: Insights) -> None:
    """Last night's sleep, HRV and resting HR; yesterday's runs, strength, steps, food, weight."""
    d, today = ctx.daily, ctx.today
    p: D.Paces = ctx.paces
    u = ctx.units
    e_rng = f"{u.pace(p.e_fast)}–{u.pace(p.e_slow)}/{u.dist}"
    last_night = ctx.sleep.last
    if last_night.get("sleep_score") is not None:
        ss = last_night["sleep_score"]
        avg = ctx.sleep.avg14.get("sleep_score")
        lv = "good" if ss >= 80 else "warning" if ss >= 65 else "serious"
        need = last_night.get("sleep_need_h")
        ins.last24.append(Item(
            f"Sleep {ss:.0f} ({'+' if avg and ss >= avg else ''}{(ss - avg):.0f} vs 14-day avg)" if avg else f"Sleep {ss:.0f}",
            f"{last_night['sleep_h']:.1f} h asleep ({hhmm(last_night['bedtime_h'])} → {hhmm(last_night['waketime_h'])}); "
            f"deep {last_night['deep_h']:.1f} h, REM {last_night['rem_h']:.1f} h"
            + (f"; Garmin estimated need {need:.1f} h." if need else "."), lv))
    hrv, lo = _at(d, "hrv", today), _at(d, "hrv_bal_low", today)
    if hrv:
        ins.last24.append(Item(f"HRV {hrv:.0f} ms",
                               f"Balanced range {lo:.0f}–{_at(d, 'hrv_bal_high', today):.0f} ms; 7-day avg {_at(d, 'hrv_week', today):.0f}."
                               if lo else "", "good" if lo and hrv >= lo else "warning"))
    rhr = _at(d, "rhr", today) or _at(d, "rhr", today - pd.Timedelta(days=1))
    if rhr:
        base = d["rhr"].loc[:today].tail(30).median()
        ins.last24.append(Item(f"Resting HR {rhr:.0f} bpm", f"30-day median {base:.0f} bpm.",
                               "good" if rhr <= base + 2 else "warning" if rhr <= base + 5 else "serious"))
    yday = today - pd.Timedelta(days=1)
    yr = ctx.runs[ctx.runs["date"].isin([yday, today])].sort_values("start", ascending=False)
    for _, run in yr.iterrows():
        z_tot = sum(run.get(f"z_{z}", 0) for z in ("E", "M", "T", "10K", "I", "R")) or 1
        hard_share = 1 - run.get("z_E", 0) / z_tot
        msg = (f"{u.distance(run['distance_km']):.1f} {u.dist} in {run['duration_min']:.0f} min at {u.pace(run['pace_s_km'])}/{u.dist}, "
               f"avg HR {run['avg_hr'] or 0:.0f}. Daniels zones: "
               + ", ".join(f"{z} {run.get(f'z_{z}', 0):.0f}′" for z in ("E", "M", "T", "10K", "I", "R") if run.get(f"z_{z}", 0) >= 1)
               + f". {run['points']:.0f} Daniels points.")
        lv = "good"
        if run["session"] == "E – too fast":
            lv = "warning"
            msg += (f" This was meant to be easy, but {hard_share:.0%} of it was at M pace or faster. "
                    f"Your E pace is {e_rng}. Keeping easy days easy leaves you fresh for the hard sessions.")
        when = "Today's" if run["date"] == today else "Yesterday's"
        ins.last24.append(Item(f"{when} run → {run['session']}", msg, lv))
    ya = ctx.acts[(ctx.acts["date"] == yday) & (ctx.acts["kind"] == "strength")]
    if not ya.empty:
        ins.last24.append(Item("Strength logged yesterday", f"{ya['duration_min'].sum():.0f} min. Strength work helps you keep muscle, especially while losing weight.", "good"))
    steps = _at(d, "steps", yday)
    if steps:
        ins.last24.append(Item(f"{steps:,.0f} steps yesterday", "", "good" if steps >= 8000 else "warning"))
    if _at(d, "food_logged", yday):
        kin, prot = _at(d, "kcal_in", yday), _at(d, "protein_g", yday)
        b = ctx.body
        lv = "good" if (prot or 0) >= b.protein_g[0] * 0.9 else "warning"
        ins.last24.append(Item(f"Nutrition logged: {kin:.0f} kcal, {prot:.0f} g protein",
                               f"Target ≈ {b.kcal_target:.0f} kcal and {b.protein_g[0]}–{b.protein_g[1]} g protein."
                               if b.kcal_target else "", lv))
    else:
        ins.last24.append(Item("No food logged yesterday",
                               "Log at least 5 days a week and the calorie target is based on your own data, not Garmin's estimate.", "warning"))
    wt = _at(d, "weight_lb", today) or _at(d, "weight_lb", yday)
    if wt:
        ins.last24.append(Item(f"Weight {u.weight(wt):.1f} {u.wt}",
                               f"Trend {u.weight(ctx.body.trend_lb):.1f} {u.wt} (daily scale noise is ±{'2 lb' if u.imperial else '1 kg'}).",
                               "info"))
    else:
        ins.last24.append(Item("No weigh-in today", "Weigh yourself at the same time each morning, after the bathroom and before eating.",
                               "warning"))


def _checkin(ctx, ins: Insights) -> None:
    """How the athlete says they feel, and the after-illness easy period."""
    sj = ctx.subj
    if sj.today and not sj.from_yesterday:
        c = sj.today
        bits = []
        if c.rpe is not None:
            bits.append(f"yesterday's effort {c.rpe}/10")
        if c.legs is not None:
            bits.append(f"legs {c.legs}/5 sore")
        if c.energy is not None:
            bits.append(f"energy {c.energy}/5")
        if c.stress is not None:
            bits.append(f"stress {c.stress}/5")
        if c.sick != "none":
            bits.append("head cold" if c.sick == "above" else "chest/fever/body symptoms")
        w = sj.wellness
        lv = "serious" if c.sick == "below" else "warning" if c.sick == "above" or (w is not None and w < 50) else "good"
        ins.last24.insert(0, Item(f"Your check-in{f': feeling {w:.0f}/100' if w is not None else ''}",
                                  ", ".join(bits) + (f'. Note: "{c.note}"' if c.note else "."), lv))
        if c.legs is not None and c.legs >= 4:
            ins.callouts.append(Item("Legs are sore", f"You rated soreness {c.legs}/5. Keep today at E pace and skip strides; "
                                     "if a group workout is on, run it in the easy group.", "warning", 45))
    else:
        ins.callouts.append(Item("No check-in today",
                                 "The check-in takes 30 seconds and tells the plan how you feel. A mild cold often doesn't "
                                 "show in watch data, so this is how the report finds out.", "info", 12))
    if sj.easy_until:
        ins.callouts.append(Item(f"Back from illness: easy running until {sj.easy_until:%a %b %d}",
                                 "One easy day per day you were sick. Quality sessions on the plan are swapped for E runs and "
                                 "the weekly target is trimmed 25%. If symptoms come back, rest.", "warning", 70))


def _load_ramp(ctx, ins: Insights) -> None:
    """Acute:chronic training-load warning."""
    acwr = _acwr(ctx)
    if acwr is not None and pd.notna(acwr) and acwr > 1.3:
        if ctx.returning:
            ins.callouts.append(Item(f"Training load ramping fast (acute:chronic {acwr:.2f})",
                                     "Your break lowered the 28-day baseline, and you also lost some conditioning during it. "
                                     "The plan caps each week at +30%. Keep group runs at an easy, chatty pace until the "
                                     "ratio is back under 1.3.", "warning", 55))
        else:
            ins.callouts.append(Item(f"Load spike: acute:chronic {acwr:.2f}",
                                     "Your last 7 days are well above what you're used to. Injury risk rises above 1.3, "
                                     "and sharply above 1.5. Make the next 2–3 runs easy and shorter.",
                                     "serious" if acwr > 1.5 else "warning", 65 if acwr > 1.5 else 50))


def _hrv_trend(ctx, ins: Insights) -> None:
    """Several nights of HRV below normal."""
    ht = ctx.hrv7
    if ht and ht["days_below"] >= 3:
        ins.callouts.append(Item(f"HRV below normal for {ht['days_below']} days",
                                 f"7-day average {ht['avg7']:.0f} ms vs your normal {ht['lo']:.0f}–{ht['hi']:.0f}. A drop that "
                                 "lasts several days usually means training, poor sleep, illness or other stress is "
                                 "building up. Swap the next hard session for an easy run and prioritise sleep.", "warning", 55))


def _last_week(ctx, ins: Insights) -> None:
    """Last week's plan vs actual."""
    u = ctx.units
    if ctx.review:
        lw = ctx.review[-1]
        if not lw.context and lw.verdict == "short":
            ins.callouts.append(Item(f"Last week: {u.distance(lw.actual_km):.0f} of {u.distance(lw.target_km):.0f} {u.dist} ({lw.compliance:.0%})",
                                     f"{lw.runs_done} of {lw.runs_target} runs. This week's target stays the same instead of going "
                                     f"up. Don't try to make up the missed {u.dist_long}.", "warning", 32))
        elif not lw.context and lw.verdict == "over" and lw.compliance > 1.3:
            ins.callouts.append(Item(f"Last week: {u.distance(lw.actual_km):.0f} {u.dist} vs {u.distance(lw.target_km):.0f} planned (+{lw.compliance - 1:.0%})",
                                     "Daniels recommends raising training stress gradually, so stay at this week's target "
                                     "before adding more.", "warning", 30))


def _scorecard(ctx, ins: Insights) -> None:
    """The scorecard rows: where you're strong and what to improve. Row order is kept within each level."""
    _score_training(ctx, ins)
    _score_recovery(ctx, ins)
    _score_consistency(ctx, ins)
    _score_body(ctx, ins)


def _score_training(ctx, ins: Insights) -> None:
    """Fitness, volume, training balance, long run, threshold work, efficiency, cadence."""
    today = ctx.today
    p: D.Paces = ctx.paces
    u = ctx.units
    e_rng = f"{u.pace(p.e_fast)}–{u.pace(p.e_slow)}/{u.dist}"
    done_wk, l4, p4 = _recent_weeks(ctx)
    sc = ins.score
    vt = ctx.vdot_trend
    if not vt.empty:
        now_v = vt["smooth"].iloc[-1]
        prev_v = vt["smooth"].iloc[-5] if len(vt) >= 5 else np.nan
        dv = now_v - prev_v if pd.notna(prev_v) else None
        sc.append(ScoreRow("Fitness", "Effective VDOT (HR-based)", f"{now_v:.1f}", _arrow(dv),
                           "good" if dv is not None and dv >= 0 else "warning",
                           "Your aerobic fitness, estimated from pace and heart rate on every run. Daniels sets "
                           "training paces from it.",
                           "It rises with steady training: 4–5 runs a week, one T session, the rest easy. Expect about +1 VDOT every 4–6 weeks."))

    if len(l4):
        mpw = (l4["run_km"] / u.km_per_dist).mean()
        mpw_prev = (p4["run_km"] / u.km_per_dist).mean() if len(p4) else np.nan
        step = round(u.distance(KM_PER_MI), 1)
        rpw = l4["runs"].mean()
        tgt_runs = ctx.cfg["schedule"].get("run_days_target", 4)
        sc.append(ScoreRow("Endurance", f"Weekly {'mileage' if u.imperial else 'distance'} (4-wk avg)", f"{mpw:.1f} {u.dist} · {rpw:.1f} runs/wk",
                           _arrow(mpw - mpw_prev if pd.notna(mpw_prev) else None, fmt="{:+.1f} " + u.dist),
                           "good" if rpw >= tgt_runs - 0.25 else "warning",
                           "Weekly volume does more for distance-running endurance than anything else.",
                           f"Hit {tgt_runs} runs every week before adding distance. Then, every 3–4 weeks, add {step:g} {u.dist} per run "
                           f"(Daniels). Target this week: {u.distance(ctx.week.target_km):.0f} {u.dist}."))

        nr = ctx.runs[(ctx.runs["date"] > today - pd.Timedelta(days=28)) & (ctx.runs["session"] != "Race")]
        zt = nr[[f"z_{z}" for z in ("E", "M", "T", "10K", "I", "R")]].sum()
        e_share = zt["z_E"] / max(zt.sum(), 1)
        sc.append(ScoreRow("Training balance", "Share of running time at E pace", f"{e_share:.0%}", "–",
                           "good" if e_share >= 0.75 else "warning" if e_share >= 0.6 else "serious",
                           "Daniels and most endurance research put about 80% of running time at easy effort. Too much "
                           "medium-hard running is a common reason recreational runners stop improving.",
                           f"Run easy days at {e_rng}, even if it feels slow. If you run with a group, treat one session "
                           "as the workout and keep the others at an easy, chatty pace."))

        long_d = u.distance(done_wk["long_km"].tail(2).max())
        tgt_long_d = u.distance(ctx.week.long_min * 60 / ((p.e_fast + p.e_slow) / 2))
        sc.append(ScoreRow("Endurance", "Longest run (last 2 wks)", f"{long_d:.1f} {u.dist}", "–",
                           "good" if long_d >= 0.85 * tgt_long_d else "warning",
                           "Long runs build the capillaries, fuel stores and durability you need for distance races.",
                           f"Build your long run toward ~{tgt_long_d:.0f} {u.dist} ({ctx.week.long_min:.0f} min) at E pace, "
                           f"adding no more than about {'a mile' if u.imperial else '1.5 km'} at a time."))

        q_min = l4[["z_T", "z_10K"]].sum().sum() / 4
        sc.append(ScoreRow("Speed", "Threshold time per week", f"{q_min:.0f} min", "–",
                           "good" if q_min >= 15 else "warning",
                           "Threshold running raises the pace you can hold for about an hour, which matters for every race from 10K to the marathon.",
                           f"One weekly T session: 3–5 × {"1 mi" if u.imperial else "1.6 km"} at {u.pace(p.t)}/{u.dist} with 1 min rest, or a 20 min tempo."))

    eff = ctx.efficiency
    if len(eff) >= 6:
        e_now, e_prev = eff["smooth"].iloc[-1], eff["smooth"].iloc[-5]
        ch = _pct_change(e_now, e_prev)
        sc.append(ScoreRow("Fitness", "Aerobic efficiency (easy-run speed per heartbeat)", f"{e_now:.2f}",
                           _arrow(ch * 100 if ch is not None else None, fmt="{:+.1f}%"),
                           "good" if ch is not None and ch >= 0 else "warning",
                           "Running faster at the same heart rate means your aerobic fitness is improving.",
                           "It improves with easy mileage and long runs. Running easy days faster won't help."))

    runs4 = ctx.runs[ctx.runs["date"] > today - pd.Timedelta(days=28)]
    cad = runs4["cadence"].dropna()
    if len(cad):
        c = cad.median()
        sc.append(ScoreRow("Form", "Cadence (median, 4 wk)", f"{c:.0f} spm", "–",
                           "good" if c >= 170 else "warning",
                           "Higher cadence (shorter, quicker steps) usually reduces overstriding and impact load.",
                           "Add 6–8 strides after two easy runs a week. On one easy run, try 5 spm more with a "
                           "metronome. There's no need to aim for 180."))


def _score_recovery(ctx, ins: Insights) -> None:
    """Resting HR, HRV, sleep, bedtime consistency, load ramp."""
    d, today = ctx.daily, ctx.today
    ht = ctx.hrv7
    acwr = _acwr(ctx)
    sc = ins.score
    rhr_now, rhr_prev = d["rhr"].tail(14).mean(), d["rhr"].iloc[-60:-46].mean()
    sc.append(ScoreRow("Recovery", "Resting HR (14-day avg)", f"{rhr_now:.0f} bpm",
                       _arrow(rhr_now - rhr_prev if pd.notna(rhr_prev) else None),
                       "good" if pd.notna(rhr_prev) and rhr_now <= rhr_prev + 1 else "warning",
                       "Resting HR usually falls as fitness improves and rises with fatigue or illness.",
                       "Good sleep, truly easy easy days and fewer evening drinks lower it most."))

    if ht:
        prev7 = d["hrv"].loc[:today].iloc[-14:-7].mean()
        sc.append(ScoreRow("Recovery", "HRV (7-day avg vs your normal)", f"{ht['avg7']:.0f} ms (normal {ht['lo']:.0f}–{ht['hi']:.0f})",
                           _arrow(ht["avg7"] - prev7 if pd.notna(prev7) else None, fmt="{:+.0f} ms"),
                           "good" if ht["status"] != "below" else "serious" if ht["days_below"] >= 5 else "warning",
                           "Single nights jump around (alcohol, a late meal, a bad night), so the 7-day average is the "
                           "one to watch. Several days below your normal range means stress is building up.",
                           "If the 7-day average is below normal for 3 or more days, swap one hard session for an easy run and prioritise sleep."))

    s14 = ctx.sleep.avg14
    if s14.get("sleep_score"):
        sc.append(ScoreRow("Sleep", "Sleep score (14-day avg)", f"{s14['sleep_score']:.0f} · {s14['sleep_h']:.1f} h",
                           "–", "good" if s14["sleep_score"] >= 80 else "warning",
                           "Your body adapts to training while you sleep. Short sleep also makes you hungrier, which makes losing weight harder.",
                           ctx.sleep.weak[0][2] if ctx.sleep.weak else "Keep your current routine."))
    if ctx.sleep.bedtime_sd_min:
        sd = ctx.sleep.bedtime_sd_min
        sc.append(ScoreRow("Sleep", "Bedtime consistency (±, 14 nights)", f"±{sd:.0f} min", "–",
                           "good" if sd <= 45 else "warning",
                           "Irregular bedtimes disrupt your body clock and reduce deep sleep.",
                           f"Go to bed within 30 minutes of {hhmm(ctx.sleep.bedtime_median)}, weekends included."))

    if acwr is not None and pd.notna(acwr):
        sc.append(ScoreRow("Recovery", "Load ramp (last 7 days ÷ 28-day norm)", f"{acwr:.2f}", "–",
                           "good" if 0.8 <= acwr <= 1.3 else "serious" if acwr > 1.5 and not ctx.returning else "warning",
                           "Sudden jumps in training load, compared with what you're used to, are the most consistent "
                           "predictor of running injuries. 0.8–1.3 is the safe range.",
                           ("It's high partly because of your break. " if ctx.returning and acwr > 1.3 else "")
                           + "Add volume in steps (the plan caps each week at +30%), and keep group runs easy while it's high."))


def _score_consistency(ctx, ins: Insights) -> None:
    """Plan completion, long-run heart-rate drift, race-calibrated VDOT."""
    today = ctx.today
    u = ctx.units
    sc = ins.score
    normal = [w for w in ctx.review if not w.context][-4:]
    if normal:
        done = sum(w.actual_km for w in normal) / max(sum(w.target_km for w in normal), 1)
        runs_ok = sum(w.runs_done >= w.runs_target for w in normal)
        sc.append(ScoreRow("Consistency", f"Plan completion (last {len(normal)} normal weeks)",
                           f"{done:.0%} of {u.dist_long} · {runs_ok}/{len(normal)} weeks with all runs", "–",
                           "good" if 0.85 <= done <= 1.15 and runs_ok >= len(normal) - 1 else "warning",
                           "Fitness comes from training steadily week after week. Running much more or much less than "
                           "planned both break Daniels' rule of raising stress gradually.",
                           f"Do each planned run at the planned effort, and don't make up missed {u.dist_long}."))

    dc = ctx.decouple
    if len(dc):
        recent = dc[dc["date"] > today - pd.Timedelta(days=42)]
        longest = (recent if len(recent) else dc).sort_values("duration_min").iloc[-1]
        v = longest["decouple_pct"]
        stale = not len(recent)
        sc.append(ScoreRow("Endurance", "Long-run heart-rate drift (Pa:HR)",
                           f"{v:.1f}% · {longest['duration_min']:.0f} min on {longest['date']:%b %d}", "–",
                           "warning" if stale or v > 5 else "good" if v >= -2 else "warning",
                           "Compares speed per heartbeat in the second half of a steady run with the first half. Under 5% "
                           "means your endurance covers that duration, which is a useful check between races.",
                           ("No steady run of 45+ min in 6 weeks. " if stale else "")
                           + ("Extend the long run at E pace; drink and fuel on runs over 75 min."
                              if v > 5 or stale else "Your endurance holds up at this duration. Extend the long run gradually.")))

    pj = ctx.proj
    if pj:
        sc.append(ScoreRow("Fitness", "Race-calibrated VDOT (since last race)",
                           f"{pj['vdot']:.1f} · half ≈ {D.fmt_time(pj['half_min'])}",
                           _arrow(pj["change"], fmt="{:+.1f}"),
                           "good" if pj["change"] >= -0.5 else "warning",
                           f"Your training trend, adjusted to match {pj['race_name'][:40]} ({pj['race_date']:%b %d}, VDOT "
                           f"{pj['race_vdot']:.1f}). It shows whether your fitness has changed since that race.",
                           "Race a 5K or 10K every 6–8 weeks. Daniels changes paces only after a race or 3–4 weeks "
                           "of clear evidence."))


def _score_body(ctx, ins: Insights) -> None:
    """Strength, weight, food logging, Garmin fitness age."""
    u = ctx.units
    done_wk, l4, p4 = _recent_weeks(ctx)
    sc = ins.score
    st = l4["strength"].mean() if len(l4) else 0
    tgt_st = ctx.cfg["schedule"].get("strength_days_target", 3)
    sc.append(ScoreRow("Strength", "Strength sessions / week (4-wk avg)", f"{st:.1f}", "–",
                       "good" if st >= tgt_st - 0.5 else "serious" if st < 1 else "warning",
                       "When you eat less than you burn, strength training helps your body keep muscle and lose fat "
                       "instead. It also lowers the risk of running injuries.",
                       f"{tgt_st} bodyweight sessions ("
                       + ", ".join(f"{v} {k}" for k, v in list(ctx.cfg["schedule"].get("strength_days", {}).items())[:tgt_st])
                       + "), 20–30 min each. See the Strength section."))

    b = ctx.body
    if b.trend_lb:
        rate = b.rate_lb_wk
        losing = b.target_rate > 0
        lv = (("good" if rate is not None and -0.8 <= rate <= -0.3 else "warning") if losing else
              ("good" if rate is not None and abs(rate) <= 0.3 else "warning"))
        sc.append(ScoreRow("Body", "Weight trend",
                           f"{u.weight(b.trend_lb):.1f} {u.wt} → goal {u.weight(b.goal_lb):.0f}" if losing
                           else f"{u.weight(b.trend_lb):.1f} {u.wt} (maintaining)",
                           f"{u.weight(rate):+.2f} {u.wt}/wk" if rate is not None else "–", lv,
                           f"Losing about {'0.5 lb' if u.imperial else '0.25 kg'} a week lets you keep muscle and train well. Losing faster usually costs both."
                           if losing else "Holding your weight steady leaves enough energy to recover from training.",
                           (f"On pace to reach {u.weight(b.goal_lb):.0f} {u.wt} around {b.eta:%b %Y}. " if b.eta is not None else "")
                           + (f"Weigh-ins: {b.weigh_in_days_14}/14 days. Weigh in daily for a reliable trend."
                              if b.weigh_in_days_14 < 10 else "Great weigh-in consistency.")))
        sc.append(ScoreRow("Body", "Food logging (last 14 days)", f"{b.log_days_14}/14 days",
                           "–", "good" if b.log_days_14 >= 10 else "warning",
                           "Regular logging lets the report work out your real calorie burn from your weight change.",
                           (f"Aim for ≈ {b.kcal_target:.0f} kcal/day and {b.protein_g[0]}–{b.protein_g[1]} g protein "
                            f"(1.8–2.2 g/kg of goal weight). Eat more carbohydrate on hard and long-run days.") if b.kcal_target else ""))

    fa = ctx.fitness_age
    if fa:
        sc.append(ScoreRow("Fitness", "Garmin fitness age", f"{fa['fitnessAge']:.1f} (actual {fa['chronologicalAge']})",
                           "–", "good" if fa["fitnessAge"] < fa["chronologicalAge"] else "warning",
                           "Garmin's score combining vigorous exercise minutes, resting HR and BMI.",
                           f"Achievable: {fa['achievableFitnessAge']:.1f}. Biggest lever: "
                           + ("BMI (the weight goal)" if fa.get("components", {}).get("bmi", {}).get("priority") == 1
                              else "more vigorous days per week")))


def _recent_weeks(ctx):
    """Finished weeks before this one, the last 4 of them, and the 4 before those."""
    done_wk = ctx.weekly[ctx.weekly.index < pd.Timestamp(ctx.week.week_start)]
    return done_wk, done_wk.tail(4), done_wk.iloc[-8:-4]


def _data_confidence(ctx, ins: Insights) -> None:
    """How much data each part of the report rests on."""
    d, today = ctx.daily, ctx.today
    q = ins.quality
    have, total = ctx.coverage
    q.append(("Overnight signals last night", f"{have}/{total}", "good" if have >= total - 1 else "warning" if have >= 3 else "serious",
              "Health and readiness depend on last night's data. Wear the watch to bed, fitted snugly."))
    for col, label, need, why in (("sleep_score", "Nights with sleep data", 6, "Sleep and readiness"),
                                  ("hrv", "Nights with HRV", 5, "The 7-day HRV trend needs at least 4")):
        n = int(d[col].loc[:today].tail(7).notna().sum()) if col in d else 0
        q.append((f"{label} (7 days)", f"{n}/7", "good" if n >= need else "warning", why))
    q.append(("Weigh-ins (14 days)", f"{ctx.body.weigh_in_days_14}/14", "good" if ctx.body.weigh_in_days_14 >= 10 else "warning",
              "Used for the weight trend and goal date. With fewer than 10, the trend lags."))
    q.append(("Food logged (14 days)", f"{ctx.body.log_days_14}/14", "good" if ctx.body.log_days_14 >= 10 else "warning",
              "With 14 or more fully logged days, the calorie target uses your intake and weight change; otherwise it uses Garmin's burn estimate."))
    q.append(("Check-ins (7 days)", f"{ctx.subj.days_logged_7}/7", "good" if ctx.subj.days_logged_7 >= 5 else "warning",
              "Used for the how-you-feel score and the illness override."))
    runs6 = ctx.runs[ctx.runs["date"] > today - pd.Timedelta(days=42)]
    fit_share = (runs6["zone_method"] == "pace").mean() if len(runs6) and "zone_method" in runs6 else 0
    q.append(("Runs with full GPS/HR detail (6 wk)", f"{fit_share:.0%}", "good" if fit_share >= 0.8 else "warning",
              "Zone minutes and heart-rate drift need the second-by-second activity file."))

    br = getattr(ctx, "breath", None)
    if br is not None:
        q.append(("Nights with hourly SpO2 (30 days)", f"{br.hourly_nights30}/30",
                  "good" if br.hourly_nights30 >= 20 else "warning" if br.hourly_nights30 else "serious",
                  "The breathing panel uses these to tell sustained low oxygen from one-off sensor errors. "
                  "Set Pulse Ox on the watch to During Sleep or All Day."))
        # a stable, long-standing pattern stays in the Sleep panel instead of topping the report every day
        is_new = br.mod_high30 or (br.flag_rate30 or 0) >= 0.5 or (
            br.sustained_rate_prior is not None and br.hourly_nights30
            and br.sustained30 / br.hourly_nights30 > br.sustained_rate_prior + 0.15)
        if br.level == "serious" or (br.level == "warning" and is_new):
            ins.callouts.append(Item(br.headline, br.body, br.level, weight=38 if br.level == "serious" else 28))


def _highlights(ctx, ins: Insights) -> None:
    """Top scorecard items, race and weight progress, and nutrition notes as callouts."""
    u, b, sc = ctx.units, ctx.body, ins.score
    # surface the top problems from the scorecard
    for row in sorted(sc, key=lambda r: {"serious": 0, "warning": 1, "good": 2}[r.level])[:3]:
        if row.level != "good":
            ins.callouts.append(Item(f"Improve: {row.metric}", f"{row.value}. {row.action}", row.level,
                                     weight=40 if row.level == "serious" else 30))
    races = ctx.runs[ctx.runs["session"] == "Race"].copy()
    if len(races) >= 2:
        last = races.iloc[-1]
        same = races[(races["distance_km"].sub(last["distance_km"]).abs() < 0.3) & (races["id"] != last["id"])]
        if len(same):
            prev = same.iloc[-1]
            dt = (last["elapsed_min"] - prev["elapsed_min"])
            ins.callouts.append(Item(
                f"Progress: {u.distance(last['distance_km']):.1f} {u.dist} race {D.fmt_time(prev['elapsed_min'])} → {D.fmt_time(last['elapsed_min'])}",
                f"{abs(dt):.0f} min {'faster' if dt < 0 else 'slower'} than {prev['date']:%b %Y}. VDOT "
                f"{prev['vdot_race']:.1f} → {last['vdot_race']:.1f}. Training paces in this report come from this race.",
                "good" if dt < 0 else "info", 25))
    tr = b.trend["trend_lb"].dropna() if b.trend_lb else pd.Series(dtype=float)
    if len(tr) > 60:
        peak_day = tr.idxmax()
        lost = tr.max() - tr.iloc[-1]
        if lost >= 3 and b.target_rate > 0:
            to_go = f"{u.weight(b.trend_lb - b.goal_lb):.0f} {u.wt} to go." if b.trend_lb > b.goal_lb else "Goal reached."
            ins.callouts.append(Item(f"Progress: down {u.weight(lost):.0f} {u.wt} since {peak_day:%b %Y}",
                                     f"Trend {u.weight(tr.max()):.0f} → {u.weight(tr.iloc[-1]):.0f} {u.wt}. {to_go} "
                                     "It has crept up slightly in the last few weeks. Restart daily weigh-ins and "
                                     f"logging to get back to about {round(u.weight(b.target_rate), 2):g} {u.wt}/week." if (b.rate_lb_wk or 0) > 0 else
                                     f"Trend {u.weight(tr.max()):.0f} → {u.weight(tr.iloc[-1]):.0f} {u.wt}. {to_go}",
                                     "good", 24))
    goods = [r for r in sc if r.level == "good"]
    if goods:
        g = goods[0]
        ins.callouts.append(Item(f"Doing well: {g.metric}", f"{g.value} {g.trend if g.trend != '–' else ''}".strip(), "good", 20))
    for n in b.notes:
        ins.callouts.append(Item("Calorie goal check", n, "warning", 35))
    ins.callouts.sort(key=lambda x: -x.weight)




def _acwr(ctx) -> float | None:
    """Today's acute:chronic load ratio (last 7 days ÷ 28-day norm)."""
    return ctx.loads["acwr"].get(ctx.sick.today) if ctx.sick.today in ctx.loads.index else None


def _at(d: pd.DataFrame, col: str, day) -> float | None:
    if col not in d or day not in d.index:
        return None
    v = d.loc[day, col]
    return None if pd.isna(v) else v
