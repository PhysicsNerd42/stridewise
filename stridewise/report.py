"""Build the daily report: gather the numbers (build_context), shape them for display (view),
and render templates/report/report.html to a static file in data/reports/.
"""

from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import plotly

from . import (
    body,
    breathing,
    charts,
    checkin,
    health,
    insights,
    metrics,
    narrative,
    plan,
    sleep,
    tiles,
    training,
)
from . import daniels as D
from .config import REPORTS_DIR, Settings
from .store import Store
from .strength import PRINCIPLES, SESSIONS
from .templating import STATIC_DIR, render_template
from .theme import C
from .units import Units, from_settings

log = logging.getLogger("stridewise.report")


@dataclass
class Context:
    cfg: Settings
    today: pd.Timestamp
    daily: pd.DataFrame
    acts: pd.DataFrame
    runs: pd.DataFrame
    vdot: dict
    paces: D.Paces
    weekly: pd.DataFrame
    sick: health.SickResult
    loads: pd.DataFrame
    ready: health.Readiness
    sleep: sleep.SleepResult
    body: body.BodyResult
    week: plan.WeekPlan
    vdot_trend: pd.DataFrame
    efficiency: pd.DataFrame
    fitness_age: dict | None
    hr: training.HrRef
    subj: checkin.Subjective
    review: list[plan.WeekReview]
    decouple: pd.DataFrame
    proj: dict | None
    hrv7: dict | None
    coverage: tuple[int, int]
    returning: bool
    breath: breathing.BreathingResult = None
    changes: list[tuple[str, str, str, str]] = None  # (label, before, now, up|down|''), set in build_report
    units: Units = Units()


def build_context(cfg: Settings) -> Context:
    u = from_settings(cfg)
    with Store() as store:
        daily = metrics.daily(store)
        acts = metrics.activities(store)
        hr = training.hr_reference(store, daily)
        override = cfg.get("vdot_override")
        runs, vdot_by_date = training.enrich_runs(acts, hr, override, store)
        today = pd.Timestamp(date.today())
        daily = daily.reindex(pd.date_range(daily.index.min(), max(today, daily.index.max()), freq="D"))
        vd = training.current_vdot(runs, today, override, u)
        p = D.paces(vd["vdot"])
        wk = training.weekly(acts, runs)
        subj = checkin.interpret(checkin.load(store), today.date())
        sick = health.apply_checkin(health.sick_indicator(daily, acts), subj)
        loads = health.load_table(daily, acts)
        brk = plan._last_break(runs, today.date()) if not runs.empty else None
        returning = bool(brk and (today.date() - brk[1]).days < 35)
        ready = health.readiness(daily, loads, sick, returning, subj.wellness)
        sl = sleep.analyze(daily, acts, today)
        bd = body.analyze(daily, cfg.raw)
        week = plan.build_week(today.date(), cfg.raw, runs, acts, wk, p, sick.status_key, ready.score,
                               subj.easy_until)
        fa_rows = list(store.all("fitness_age"))
        fa = fa_rows[-1][1] if fa_rows else None
        vt = training.vdot_trend(runs)
        return Context(cfg, today, daily, acts, runs, vd, p, wk, sick, loads, ready, sl, bd, week,
                       vt, training.efficiency(runs, hr), fa, hr, subj,
                       plan.review(wk, runs, acts, cfg.raw, today.date()),
                       training.decoupling(runs, store), training.projection(runs, vt, today),
                       health.hrv_trend(daily, sick.today), health.signal_coverage(daily, sick.today), returning,
                       breathing.analyze(store, today), units=u)


# Display data


def _today_card(ctx: Context) -> dict:
    tdy = next((x for x in ctx.week.days if x.day == ctx.today.date()), None)
    done = bool(tdy and tdy.state == "done" and tdy.actual)
    return {"done": done, "dow": tdy.dow if tdy else "",
            "title": f"{tdy.title} ✓" if done else (tdy.title if tdy else "–"),
            "note": ("Done: " + "; ".join(a.split(": ", 1)[-1] for a in tdy.actual)) if done else ctx.week.phase_note,
            "strip": [{"state": d.state, "title": d.title, "dow": d.dow[:2]} for d in ctx.week.days]}


def _feel_card(ctx: Context) -> dict | None:
    sj = ctx.subj
    if not sj.today or sj.from_yesterday:
        return None
    w = sj.wellness
    sick = sj.today.sick
    return {"level": "serious" if sick == "below" else "warning" if sick == "above" or (w is not None and w < 50) else "good",
            "score": f"{w:.0f}" if w is not None else "–",
            "note": checkin.SICK_HELP[sick] if sick != "none" else "checked in today"}


def _review_rows(ctx: Context, u: Units) -> list[dict]:
    rows = []
    for w in ctx.review:
        ok = w.target_km and w.actual_km >= 0.8 * w.target_km
        rows.append({
            "week": f"{w.week_start:%b %d}", "target": f"{u.distance(w.target_km):.0f}",
            "actual": f"{u.distance(w.actual_km):.1f}",
            "meter": tiles.meter(w.actual_km / w.target_km if w.target_km else 0, "good" if ok else "warning"),
            "runs": f"{w.runs_done}/{w.runs_target}",
            "long": f"{u.distance(w.long_done_km):.1f} / {u.distance(w.long_target_km):.0f}",
            "strength": f"{w.strength_done}/{w.strength_target}",
            "ramp": f"{w.ramp - 1:+.0%}" if w.ramp else "–",
            "level": "info" if w.context else "good" if w.verdict == "on target" else "warning", "verdict": w.verdict,
        })
    return rows


def _schedule_notes(ctx: Context) -> tuple[str | None, str]:
    sch = ctx.cfg.get("schedule") or {}
    group_days = list(sch.get("group_days") or [])
    own_days = list(plan.own_run_days(ctx.cfg.raw))
    group_line = (f"Group runs so far this week, classified: {'; '.join(ctx.week.group_summary) or 'none yet this week'}."
                  if group_days else None)
    schedule_line = (
        (f"Group runs ({'/'.join(group_days)}) are whatever the group does; the plan doesn't prescribe them. "
         if group_days else "")
        + f"Your own runs ({'/'.join(own_days) or 'none set'}) are prescribed. The plan rebuilds every day from what you "
        "actually ran, so hard days never stack. Change the days on the Goals page.")
    return group_line, schedule_line


def _signal_rows(ctx: Context) -> list[dict]:
    rows = []
    for x in ctx.sick.drivers:
        has = x["value"] is not None
        rows.append({
            "label": x["label"], "value": f'{x["value"]:.0f} {x["unit"]}' if has else None,
            "baseline": f'{x["baseline"]:.1f}',
            "diff": f'{x["value"] - x["baseline"]:+.1f} {x["unit"]}' if has else None,
            "sd": f'({abs(x["z"]):.1f} SD {"worse" if x["z"] > 0 else "better"})' if has else None,
            "level": tiles.contribution_level(x["contribution"]),
            "status": "normal" if x["contribution"] == 0 else "off normal",
        })
    return rows


def _sleep_drivers(ctx: Context) -> list[dict]:
    return [{"factor": x["factor"], "diff": f'{x["diff"]:+.1f}',
             "hrv": f'{x["hrv_diff"]:+.1f} ms' if x["hrv_diff"] is not None else None,
             "n": x["n"], "advice": x["advice"] if x["diff"] <= -2 else None} for x in ctx.sleep.drivers]


def _breathing_gap(br) -> str:
    if br.score_gap is None:
        return ""
    if abs(br.score_gap) < 1:
        return "Flagged nights haven't cost you sleep score (within a point of unflagged nights, last 120 nights)."
    return f"Your sleep score averages {br.score_gap:+.0f} on flagged nights vs unflagged ones (last 120 nights)."


def _run_rows(ctx: Context, u: Units) -> tuple[list[dict], list[dict]]:
    recent = ctx.runs.sort_values("start", ascending=False).head(12)
    runs = [{"date": f"{x['start']:%a %b %d}", "name": x["name"], "dist": f"{u.distance(x['distance_km']):.1f}",
             "pace": u.pace(x["pace_s_km"]), "hr": f"{x['avg_hr'] or 0:.0f}", "session": x["session"],
             "points": f"{x['points']:.0f}", "vdot": f"{x['vdot_hr']:.1f}" if pd.notna(x["vdot_hr"]) else None}
            for _, x in recent.iterrows()]
    races = [{"date": f"{x['start']:%b %d, %Y}", "name": x["name"], "dist": f"{u.distance(x['distance_km']):.1f}",
              "time": D.fmt_time(x["elapsed_min"]), "pace": u.pace(x["elapsed_min"] * 60 / x["distance_km"]),
              "hr": f"{x['avg_hr'] or 0:.0f}", "vdot": f"{x['vdot_race']:.1f}"}
             for _, x in ctx.runs[ctx.runs["session"] == "Race"].sort_values("start", ascending=False).iterrows()]
    return runs, races


def _note_blocks(note: str | None) -> list[tuple[str, object]]:
    """Split the plain-text note into paragraphs and bullet lists for the template."""
    if not note:
        return []
    out: list[tuple[str, object]] = []
    for line in note.replace("**", "").splitlines():
        line = line.strip()
        if line.startswith(("- ", "* ")):
            if not out or out[-1][0] != "ul":
                out.append(("ul", []))
            out[-1][1].append(line[2:])
        elif line:
            out.append(("p", line))
    return out


def _charts(ctx: Context) -> tuple[dict, str]:
    """Chart placeholders by name, and the JSON for all figures (drawn by report.js)."""
    nut_kcal, nut_prot = charts.chart_nutrition(ctx)
    figs = {
        "sick": charts.chart_sick(ctx),
        "rhr": charts.chart_line(ctx, "rhr", "Resting heart rate", "bpm", C["red"]),
        "hrv": charts.chart_line(ctx, "hrv", "Overnight HRV", "ms", C["aqua"], base=False, band=("hrv_bal_low", "hrv_bal_high")),
        "resp": charts.chart_line(ctx, "sleep_resp", "Breathing rate during sleep", "brpm", C["violet"]),
        "shr": charts.chart_line(ctx, "sleep_hr", "Average heart rate during sleep", "bpm", C["orange"]),
        "score": charts.chart_line(ctx, "sleep_score", "Sleep score", "", C["blue"], base=False),
        "stages": charts.chart_sleep_stages(ctx),
        "bed": charts.chart_bedtime(ctx),
        "spo2n": charts.chart_spo2_night(ctx),
        "spo2t": charts.chart_spo2_trend(ctx),
        "vol": charts.chart_weekly_volume(ctx),
        "zones": charts.chart_zones(ctx),
        "vdot": charts.chart_vdot(ctx),
        "eff": charts.chart_eff(ctx),
        "load": charts.chart_load(ctx),
        "weight": charts.chart_weight(ctx),
        "kcal": nut_kcal,
        "prot": nut_prot,
        "strength": charts.chart_strength(ctx),
        "decouple": charts.chart_decouple(ctx),
        "bb": charts.chart_line(ctx, "bb_max", "Body Battery peak (morning recharge)", "", C["green"]),
    }
    slots = {k: {"id": f"c-{k}", "height": int(f.layout.height or 280)} for k, f in figs.items()}
    js = ",".join(f'"c-{k}":{f.to_json()}' for k, f in figs.items())
    return slots, "{" + js + "}"


def view(ctx: Context, ins: insights.Insights, note: str | None) -> dict:
    """Everything the report template shows, already formatted."""
    u, b, br = ctx.units, ctx.body, ctx.breath
    group_line, schedule_line = _schedule_notes(ctx)
    runs, races = _run_rows(ctx, u)
    chart_slots, figs_json = _charts(ctx)
    v = ctx.vdot
    return {
        "ctx": ctx, "u": u, "ins": ins,
        "last_sync": max(ctx.daily.dropna(subset=["steps"]).index) if "steps" in ctx.daily else ctx.today,
        "generated": datetime.now(),
        "health": tiles.health_card(ctx), "ready": tiles.readiness_card(ctx), "kpis": tiles.kpi_rows(ctx),
        "today": _today_card(ctx), "feel": _feel_card(ctx), "note": _note_blocks(note),
        "review": _review_rows(ctx, u), "group_line": group_line, "schedule_line": schedule_line,
        "score": tiles.scorecard(ins.score), "signals": _signal_rows(ctx), "sleep_drivers": _sleep_drivers(ctx),
        "breath_tiles": tiles.breathing_tiles(br, ctx.today), "breath_gap": _breathing_gap(br),
        "paces": tiles.pace_tiles(ctx.paces, u),
        "vdot": {"value": f"{v['vdot']:.1f}", "source": v["source"], "hr": f"{v['hr']:.1f}" if v["hr"] else "–",
                 "effort": f"{v['effort']:.1f}" if v["effort"] else "–"},
        "race_equivalents": [{"name": name, "now": D.fmt_time(D.race_time(v["vdot"], m)),
                              "plus3": D.fmt_time(D.race_time(v["vdot"] + 3, m))}
                             for name, m in (("5K", 5000), ("10K", 10000), ("Half marathon", 21097.5), ("Marathon", 42195))],
        "proj": ctx.proj and {**ctx.proj, "half": D.fmt_time(ctx.proj["half_min"])},
        "races": races, "runs": runs,
        "weight_intro": (f"Targets for losing {round(u.weight(b.target_rate), 2):g} {u.wt}/week while keeping muscle."
                         if b.target_rate > 0 else
                         "Targets for holding your weight steady. Set a weight goal on the Goals page to change this."),
        "body_tiles": tiles.body_tiles(ctx), "principles": PRINCIPLES, "sessions": SESSIONS.values(),
        "charts": chart_slots, "figs_json": figs_json,
    }


def render(ctx: Context, ins: insights.Insights, note: str | None, static_site: bool = False) -> str:
    return render_template("report/report.html", assets="assets/", static_site=static_site, **view(ctx, ins, note))


# Facts for the coach's note

def facts(ctx: Context, ins: insights.Insights) -> dict:
    p, u = ctx.paces, ctx.units
    return {
        "date": f"{ctx.today:%A %Y-%m-%d}",
        "phase": ctx.week.phase_note,
        "health_status": ctx.sick.status_key, "health_label": ctx.sick.status_label,
        "health_drivers": [{k: (round(v, 1) if isinstance(v, float) else v) for k, v in x.items() if k != "metric"}
                           for x in ctx.sick.drivers[:4]],
        "readiness": ctx.ready.score, "readiness_parts": {k: v[1] for k, v in ctx.ready.parts.items()},
        "today_plan": next(({"title": d.title, "state": d.state, "completed": d.actual, "detail": d.detail}
                            for d in ctx.week.days if d.day == ctx.today.date()), None),
        "vdot": ctx.vdot["vdot"], "vdot_source": ctx.vdot["source"],
        "units": u.system,
        f"paces_per_{u.dist}": {"E": f"{u.pace(p.e_fast)}-{u.pace(p.e_slow)}", "M": u.pace(p.m),
                                "T": u.pace(p.t), "I": u.pace(p.i)},
        "last_24h": [f"{i.title}: {i.body}" for i in ins.last24],
        "scorecard": [{"metric": r.metric, "value": r.value, "trend": r.trend, "level": r.level} for r in ins.score],
        "sleep_weak_points": [w[0] + " " + w[1] for w in ctx.sleep.weak],
        "weight": {f"trend_{u.wt}": round(u.weight(ctx.body.trend_lb or 0), 1),
                   f"rate_{u.wt}_per_wk": round(u.weight(ctx.body.rate_lb_wk), 2) if ctx.body.rate_lb_wk is not None else None,
                   f"goal_{u.wt}": round(u.weight(ctx.body.goal_lb), 1), "kcal_target": round(ctx.body.kcal_target or 0)},
        f"week_target_{u.dist}": round(u.distance(ctx.week.target_km), 1),
        "checkin": ctx.subj.as_facts(),
        "easy_until_after_illness": str(ctx.subj.easy_until) if ctx.subj.easy_until else None,
        "hrv_7day": {k: (round(v, 1) if isinstance(v, float) else v) for k, v in ctx.hrv7.items()} if ctx.hrv7 else None,
        "load_ramp_acwr": _round(ctx.loads["acwr"].get(ctx.sick.today)),
        "returning_from_break": ctx.returning,
        "last_week": ({f"target_{u.dist}": round(u.distance(ctx.review[-1].target_km), 1),
                       f"actual_{u.dist}": round(u.distance(ctx.review[-1].actual_km), 1),
                       "runs": f"{ctx.review[-1].runs_done}/{ctx.review[-1].runs_target}", "verdict": ctx.review[-1].verdict}
                      if ctx.review else None),
        "race_calibrated_vdot": {"vdot": ctx.proj["vdot"], "change_since_race": ctx.proj["change"]} if ctx.proj else None,
        "changes_since_yesterday": [f"{a}: {b} → {c}" for a, b, c, _ in (ctx.changes or [])],
        "breathing_screen": ({"level": ctx.breath.level, "summary": ctx.breath.headline,
                              "note": "Wrist screening only; never say apnea is present or absent."}
                             if ctx.breath else None),
    }


def _round(x, n: int = 2):
    return None if x is None or pd.isna(x) else round(float(x), n)



# Snapshots & history

# key -> (label, kind, format, min change worth showing, +1 if higher is better / -1 if lower / 0 neutral)
# Snapshots are stored in pounds and miles (kind "wt" / "dist") and converted for display.
SNAP = {
    "status": ("Health", "", "{}", None, 0),
    "readiness": ("Readiness", "", "{:.0f}", 5, +1),
    "strain": ("Strain score", "", "{:.1f}", 1.0, -1),
    "hrv7": ("HRV 7-day", "", "{:.0f} ms", 2, +1),
    "rhr": ("Resting HR", "", "{:.0f}", 2, -1),
    "sleep": ("Sleep score", "", "{:.0f}", 8, +1),
    "weight": ("Weight trend", "wt", "{:.1f}", 0.3, -1),
    "vdot": ("VDOT", "", "{:.1f}", 0.3, +1),
    "target_mi": ("Week target", "dist", "{:.0f}", 1, 0),
}


def snapshot(ctx: Context) -> dict:
    d, t = ctx.daily, ctx.sick.today

    def at(col):
        v = d[col].get(t) if col in d else None
        return None if v is None or pd.isna(v) else float(v)

    return {"status": ctx.sick.status_key, "readiness": ctx.ready.score, "strain": round(ctx.sick.score, 2),
            "hrv7": ctx.hrv7["avg7"] if ctx.hrv7 else None, "rhr": at("rhr"), "sleep": at("sleep_score"),
            "weight": ctx.body.trend_lb, "vdot": ctx.vdot["vdot"], "target_mi": ctx.week.target_km / Units().km_per_dist}


def diff_snapshots(prev: dict, now: dict, u: Units = Units()) -> list[tuple[str, str, str, str]]:
    conv = {"wt": (u.weight, f" {u.wt}"), "dist": (lambda mi: u.distance(mi * Units().km_per_dist), f" {u.dist}"),
            "": (lambda x: x, "")}
    out = []
    for k, (label, kind, fmt, thresh, better) in SNAP.items():
        a, b = prev.get(k), now.get(k)
        if a is None or b is None:
            continue
        if thresh is None:
            if a != b:
                out.append((label, str(a), str(b), ""))
            continue
        if abs(b - a) >= thresh:
            f, suffix = conv[kind]
            good = (b > a) == (better > 0)
            out.append((label, fmt.format(f(a)) + suffix, fmt.format(f(b)) + suffix,
                        "" if better == 0 else "up" if good else "down"))
    return out


def save_snapshot(day: pd.Timestamp, snap: dict, u: Units) -> list[tuple[str, str, str, str]]:
    with Store() as store:
        row = store.conn.execute("SELECT payload FROM snapshots WHERE day < ? ORDER BY day DESC LIMIT 1",
                                 (f"{day:%Y-%m-%d}",)).fetchone()
        store.conn.execute("INSERT OR REPLACE INTO snapshots VALUES (?, ?)",
                           (f"{day:%Y-%m-%d}", json.dumps(snap, default=float)))
    return diff_snapshots(json.loads(row[0]), snap, u) if row else []


STATUS_LEVEL = {"healthy": "good", "watch": "warning", "possible": "serious", "likely": "critical"}


def write_index(u: Units) -> Path:
    with Store() as store:
        snaps = {d: json.loads(pl) for d, pl in store.conn.execute("SELECT day, payload FROM snapshots")}

    def g(sn, k, fmt, conv=lambda x: x):
        v = sn.get(k)
        return fmt.format(conv(v)) if v is not None else "–"

    rows = []
    for f in sorted(REPORTS_DIR.glob("20??-??-??.html"), reverse=True):
        sn = snaps.get(f.stem, {})
        rows.append({"href": f"/reports/{f.name}", "date": f"{pd.Timestamp(f.stem):%a %b %d, %Y}",
                     "level": STATUS_LEVEL.get(sn.get("status"), "info"), "status": sn.get("status", "–"),
                     "readiness": g(sn, "readiness", "{:.0f}"), "hrv": g(sn, "hrv7", "{:.0f}"),
                     "sleep": g(sn, "sleep", "{:.0f}"), "weight": g(sn, "weight", "{:.1f}", u.weight),
                     "vdot": g(sn, "vdot", "{:.1f}")})
    out = REPORTS_DIR / "index.html"
    out.write_text(render_template("history.html", assets="assets/", rows=rows, u=u), encoding="utf-8")
    return out


def copy_assets(assets: Path | None = None) -> None:
    """Put the stylesheet, scripts and Plotly next to the reports, so a report file also opens on its own."""
    assets = assets or REPORTS_DIR / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    for name in ("style.css", "report.js", "app.js", "favicon.svg", "favicon.ico", "apple-touch-icon.png"):
        shutil.copy(STATIC_DIR / name, assets / name)
    js = assets / "plotly.min.js"
    if not js.exists():
        shutil.copy(Path(plotly.__file__).parent / "package_data" / "plotly.min.js", js)


def build_report(settings: Settings, use_ai: bool = True) -> Path:
    ctx = build_context(settings)
    ctx.changes = save_snapshot(ctx.today, snapshot(ctx), ctx.units)
    ins = insights.build(ctx)
    note = narrative.write(facts(ctx, ins)) if use_ai else None
    copy_assets()
    html_text = render(ctx, ins, note)
    (REPORTS_DIR / f"{ctx.today:%Y-%m-%d}.html").write_text(html_text, encoding="utf-8")
    (REPORTS_DIR / "latest.html").write_text(html_text, encoding="utf-8")
    write_index(ctx.units)
    return REPORTS_DIR / "latest.html"


def export_site(settings: Settings, out: Path) -> Path:
    """Today's report as a self-contained static site (index.html + assets/), e.g. for GitHub Pages.

    Without the web server there's no Refresh, Check in or Goals, so those are left out.
    """
    ctx = build_context(settings)
    ctx.changes = save_snapshot(ctx.today, snapshot(ctx), ctx.units)
    ins = insights.build(ctx)
    out.mkdir(parents=True, exist_ok=True)
    copy_assets(out / "assets")
    (out / "index.html").write_text(render(ctx, ins, None, static_site=True), encoding="utf-8")
    return out / "index.html"
