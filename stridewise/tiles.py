"""Data for the dashboard tiles: what each tile says and how it's coloured.

Each function returns plain data (dicts and lists) plus SVG from svg.py. The layout lives in
templates/report/_tiles.html.
"""

from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from . import daniels as D
from . import health
from .svg import fuel_gauge, ring, spark_bars, spark_line
from .theme import ACCENT, MUTED, SIGNAL_COLOR, STATUS, ZONE_COLORS

# Health fuel gauge

# strain score -> tank level (%). Healthy (<2.5) stays above 60%; "possible" (>=4.5) is below half.
_SCORE_PTS = [(0.0, 100.0), (health.THRESHOLDS["watch"], 60.0), (health.THRESHOLDS["possible"], 40.0),
              (health.THRESHOLDS["likely"], 15.0), (10.0, 0.0)]
_STATUS_CAP = {"healthy": 100.0, "watch": 59.0, "possible": 39.0, "likely": 14.0}
DROP_WARN, DROP_BAD = 8.0, 20.0  # points lost since yesterday that turn the glow yellow / red


def tank_level(score: float | None, status_key: str = "healthy") -> float | None:
    """Map the illness/strain score onto a 0–100 'fuel' level (100 = full, nothing off normal)."""
    if score is None or pd.isna(score):
        return None
    xs, ys = zip(*_SCORE_PTS, strict=True)
    return float(min(np.interp(max(0.0, score), xs, ys), _STATUS_CAP.get(status_key, 100.0)))


def glow_level(now: float, prev: float | None) -> str:
    """Glow colour: red below half, yellow/red on a real drop since yesterday, otherwise green/yellow."""
    if now < 50:
        return "critical"
    drop = (prev - now) if prev is not None else 0.0
    if drop >= DROP_BAD:
        return "critical"
    if drop >= DROP_WARN:
        return "warning"
    return "good" if now >= 60 else "warning"


def health_card(ctx) -> dict:
    sk = ctx.sick
    sc = sk.table["score"]
    now = tank_level(sk.score, sk.status_key) or 0.0
    prev = tank_level(sc.get(sk.today - pd.Timedelta(days=1)))
    delta = "" if prev is None else (f"▲ {now - prev:.0f}" if now - prev > 0.5 else
                                     f"▼ {prev - now:.0f}" if now - prev < -0.5 else "≈ same")
    drv = sk.drivers[0] if sk.drivers else None
    have, total = ctx.coverage
    return {
        "glow": glow_level(now, prev), "gauge": fuel_gauge(now, prev), "now": f"{now:.0f}",
        "word": {"healthy": "Healthy", "watch": "Watch", "possible": "Possible illness", "likely": "Likely sick"}[sk.status_key],
        "prev": f"{prev:.0f}%" if prev is not None else "–", "delta": delta, "strain": f"{sk.score:.1f}",
        "top_signal": f'{drv["label"]} {drv["z"]:+.1f} SD' if drv and drv.get("contribution") else None,
        "low_data": f"{have}/{total}" if have < total - 2 else None,
    }


def readiness_card(ctx) -> dict:
    r = ctx.ready
    lv = level(r.score, 70, 50)
    parts = [{"name": name, "note": note, "width": f"{max(2, min(100, v)):.0f}", "color": STATUS[level(v, 70, 50)],
              "value": f"{v:.0f}"} for name, (v, note) in r.parts.items()]
    return {"level": lv, "ring": ring(r.score, lv), "parts": parts, "label": r.label}


def level(value: float, good: float, warn: float) -> str:
    """good at or above `good`, warning at or above `warn`, otherwise serious."""
    return "good" if value >= good else "warning" if value >= warn else "serious"


# KPI tiles


def kpi(label: str, value: str, sub: str, svg, lv: str | None = None, span: str = "", unit: str = "") -> dict:
    return {"label": label, "value": value, "unit": unit, "sub": sub, "svg": svg, "level": lv, "span": span}


def kpi_rows(ctx) -> dict:
    """The three KPI rows under the gauges: recovery, overnight signals, training & body."""
    d, t = ctx.daily, ctx.sick.today
    rec, trn = [], []

    h7 = ctx.hrv7
    roll = d["hrv"].loc[:t].rolling(7, min_periods=4).mean().tail(30)
    if h7:
        lv = "good" if h7["status"] == "normal" else "warning" if h7["status"] == "above" else "serious"
        rec.append(kpi("HRV · 7-day", f'{h7["avg7"]:.0f}',
                       f'normal {h7["lo"]:.0f}–{h7["hi"]:.0f}' + (f' · last night {h7["last"]:.0f}' if h7["last"] else ""),
                       spark_line(roll, "#1baf7a", "ms", band=(h7["lo"], h7["hi"])), lv, "30 days", unit="ms"))

    rhr = d["rhr"].loc[:t].tail(30)
    base = ctx.sick.table.get("base_rhr")
    b = float(base.get(t)) if base is not None and pd.notna(base.get(t)) else None
    if rhr.notna().any():
        last = rhr.dropna().iloc[-1]
        lv = None if b is None else "good" if last <= b + 2 else "warning" if last <= b + 5 else "serious"
        rec.append(kpi("Resting HR", f"{last:.0f}", f"your normal {b:.0f}" if b else "",
                       spark_line(rhr, "#e34948", "bpm", ref=b, ref_label=f"normal {b:.0f}" if b else ""),
                       lv, "30 days", unit="bpm"))

    ss = d["sleep_score"].loc[:t].tail(14)
    if ss.notna().any():
        cols = [STATUS["good"] if v >= 80 else STATUS["warning"] if v >= 60 else STATUS["serious"] if pd.notna(v) else MUTED
                for v in ss]
        last = ss.dropna().iloc[-1]
        hrs = d["sleep_h"].get(t)
        rec.append(kpi("Sleep score", f"{last:.0f}",
                       f"7-night avg {ss.tail(7).mean():.0f}" + (f" · {hrs:.1f} h last night" if pd.notna(hrs) else ""),
                       spark_bars(ss, cols), level(last, 80, 60), "14 nights"))

    bb = d["bb_max"].loc[:t].tail(14)
    if bb.notna().any():
        last = bb.dropna().iloc[-1]
        rec.append(kpi("Body Battery peak", f"{last:.0f}", f"7-day avg {bb.tail(7).mean():.0f}",
                       spark_bars(bb, "#008300"), level(last, 75, 50), "14 days"))

    # weekly distance: 8 completed weeks + this week so far
    u = ctx.units
    wk = ctx.weekly["run_km"] / u.km_per_dist
    ws = pd.Timestamp(ctx.week.week_start)
    done = wk[wk.index < ws].tail(8)
    r = ctx.runs
    this = float(r[(r["date"] >= ws) & (r["date"] <= ctx.today)]["distance_km"].sum() / u.km_per_dist)
    target = ctx.week.target_km / u.km_per_dist
    series = pd.concat([done, pd.Series([this], index=[ws + timedelta(days=6)])])
    cols = ["#5598e7"] * len(done) + [ACCENT]
    trn.append(kpi(f"{u.dist_long.capitalize()} this week", f"{this:.1f}",
                   f"{this / target:.0%} of target · last week {done.iloc[-1]:.1f}" if len(done) and target else "",
                   spark_bars(series, cols, u.dist, "{:.1f}", ref=target,
                              ref_label=f"this week's target {target:.0f} {u.dist}", label_fmt="week ending %b %d"),
                   None, "9 weeks", unit=f"/ {target:.0f} {u.dist}"))

    acwr = ctx.loads["acwr"].loc[:t].tail(60)
    if acwr.notna().any():
        last = acwr.dropna().iloc[-1]
        lv = "good" if 0.8 <= last <= 1.3 else "warning" if last < 0.8 or last <= 1.5 else "serious"
        trn.append(kpi("Load ramp", f"{last:.2f}", "acute : chronic · sweet spot 0.8–1.3",
                       spark_line(acwr, "#eb6834", "", "{:.2f}", band=(0.8, 1.3), in_band="#5fd35f", band_pad=2),
                       lv, "60 days"))

    bdy = ctx.body
    tr = bdy.trend["trend_lb"].loc[:t].dropna().tail(90) if "trend_lb" in bdy.trend else pd.Series(dtype=float)
    if bdy.trend_lb and len(tr) > 1:
        rate = f"{u.weight(bdy.rate_lb_wk):+.2f} {u.wt}/wk · " if bdy.rate_lb_wk is not None else ""
        losing = bdy.target_rate > 0
        lv = (None if bdy.rate_lb_wk is None else
              ("good" if -1.0 <= bdy.rate_lb_wk <= -0.2 else "warning") if losing else
              ("good" if abs(bdy.rate_lb_wk) <= 0.3 else "warning"))
        goal = (f"goal {u.weight(bdy.goal_lb):.0f}" + (f" by ~{bdy.eta:%b %Y}" if bdy.eta is not None else "")
                if losing else "holding steady")
        trn.append(kpi("Weight trend", f"{u.weight(bdy.trend_lb):.1f}", f"{rate}{goal}",
                       spark_line(tr.map(u.weight), "#2a78d6", u.wt, "{:.1f}"), lv, "90 days", unit=u.wt))

    vt = ctx.vdot_trend
    if "smooth" in vt and vt["smooth"].notna().sum() > 1:
        v = ctx.vdot["vdot"]
        trn.append(kpi("VDOT", f"{v:.1f}",
                       f"half ≈ {D.fmt_time(D.race_time(v, 21097.5))} · 10K ≈ {D.fmt_time(D.race_time(v, 10000))}",
                       spark_line(vt["smooth"].tail(26), "#6250d6", "", "{:.1f}"), None, "6 months"))
    return {"recovery": rec, "signals": signal_tiles(ctx, skip=("rhr", "hrv", "bb_max")), "training": trn}


SIGNAL_ORDER = ["sleep_spo2", "sleep_resp", "sleep_hr", "sleep_stress", "rhr", "hrv", "bb_max"]


def signal_tiles(ctx, skip: tuple[str, ...] = ()) -> list[dict]:
    """One tile per sick-indicator signal: last night vs your normal, with a 30-day sparkline."""
    t = ctx.sick.today
    out = []
    for x in sorted(ctx.sick.drivers, key=lambda x: SIGNAL_ORDER.index(x["metric"]) if x["metric"] in SIGNAL_ORDER else 99):
        m = x.get("metric")
        if x["value"] is None or m in skip:
            continue
        dv = x["value"] - x["baseline"]
        s = ctx.daily[m].loc[:t].tail(30) if m in ctx.daily else pd.Series(dtype=float)
        out.append(kpi(x["label"], f'{x["value"]:.0f}',
                       f'normal {x["baseline"]:.1f} · {dv:+.1f} ({abs(x["z"]):.1f} SD {"worse" if x["z"] > 0 else "better"})',
                       spark_line(s, SIGNAL_COLOR.get(m, ACCENT), x["unit"], ref=x["baseline"],
                                  ref_label=f'normal {x["baseline"]:.1f}'),
                       contribution_level(x["contribution"]), "30 days", unit=x["unit"]))
    return out


def contribution_level(c: float) -> str:
    return "good" if c == 0 else "warning" if c < 1.5 else "serious"


# Scorecard

SCORE_GROUPS = [("Recovery & sleep", ("Recovery", "Sleep"), "#1baf7a"),
                ("Volume & endurance", ("Endurance", "Consistency", "Training balance"), "#2a78d6"),
                ("Running fitness", ("Fitness", "Speed", "Form"), "#6250d6"),
                ("Body & strength", ("Body", "Strength"), "#eb6834")]
SCORE_NAMES = {"serious": "priority", "warning": "needs work", "good": "going well"}
_RANK = {"serious": 0, "warning": 1, "good": 2}


def scorecard(score) -> dict:
    """Scorecard grouped by topic, worst group first; rows sorted worst first."""
    groups: dict[str, list] = {g: [] for g, _, _ in SCORE_GROUPS}
    other = []
    for s in score:
        g = next((g for g, areas, _ in SCORE_GROUPS if s.area in areas), None)
        (groups[g] if g else other).append(s)
    if other:
        groups["Other"] = other
    colors = {g: c for g, _, c in SCORE_GROUPS} | {"Other": MUTED}
    counts = [(k, n, SCORE_NAMES[k]) for k in ("serious", "warning", "good")
              if (n := sum(1 for s in score if s.level == k))]
    cards = []
    for g, rows in sorted(groups.items(), key=lambda kv: min((_RANK[s.level] for s in kv[1]), default=9)):
        if not rows:
            continue
        rows.sort(key=lambda s: _RANK[s.level])
        tally = " · ".join(f"{sum(1 for s in rows if s.level == k)} {SCORE_NAMES[k]}" for k in ("serious", "warning", "good")
                           if any(s.level == k for s in rows))
        cards.append({"name": g, "color": colors[g], "worst": rows[0].level, "tally": tally, "rows": rows})
    return {"counts": counts, "groups": cards}


# Lower sections


def pace_tiles(p, u) -> list[dict]:
    """Daniels training paces, in the chosen unit with the other unit underneath."""
    rows = [("E", "Easy / long", (p.e_fast, p.e_slow), "Most of your running. Builds heart, capillaries, durability."),
            ("M", "Marathon", (p.m,), "Steady; long-run finishes in the race block."),
            ("T", "Threshold", (p.t,), "Comfortably hard, ~1 h race effort. The distance-racing engine."),
            ("I", "Interval", (p.i,), "Hard 3–5 min reps that raise VO₂max.")]
    out = [{"zone": z, "name": name, "value": "–".join(u.pace(x) for x in xs), "unit": f"/{u.dist}",
            "alt": "–".join(u.pace_alt(x) for x in xs) + f" /{u.alt_dist}", "why": why, "color": c}
           for (z, name, xs, why), c in zip(rows, ZONE_COLORS, strict=False)]
    out.append({"zone": "R", "name": "Repetition", "value": f"{p.r * 0.4:.0f}", "unit": "s / 400 m",
                "alt": f"{p.r * 0.2:.0f} s / 200 m", "why": "Fast, relaxed, full recovery. Speed and economy.",
                "color": ZONE_COLORS[4]})
    return out


def meter(frac: float, lv: str) -> dict:
    return {"width": f"{max(2, min(100, frac * 100)):.0f}", "color": STATUS[lv]}


def body_tiles(ctx) -> list[dict]:
    b = ctx.body
    src = (f"est. burn {b.est_tdee_from_balance:,.0f} from intake vs. weight change" if b.est_tdee_from_balance
           else f"Garmin burn {b.tdee:,.0f}, discounted 8%" if b.tdee else "needs more data")
    out = [{"label": "Calorie target", "value": f"{b.kcal_target:,.0f}" if b.kcal_target else "–", "unit": "kcal/day",
            "sub": f"{src}, adjusted for your weight goal. More on hard days, less on rest days."}]
    lo, hi = b.protein_g
    avg = b.avg_protein_logged
    plv = None if not avg else "good" if avg >= lo else "warning" if avg >= lo * 0.8 else "serious"
    out.append({"label": "Protein target", "level": plv, "value": f"{lo}–{hi}", "unit": "g/day",
                "meter": meter(avg / hi, plv) if avg else None,
                "sub": (f"avg {avg:.0f} g on logged days · " if avg else "") + "30–40 g per meal, incl. within 2 h after training"})
    for label, n, tip in (("Weigh-ins", b.weigh_in_days_14, "Weigh daily; watch the trend, not the scale."),
                          ("Food logging", b.log_days_14, f"avg {b.avg_in_logged:,.0f} kcal on fully logged days"
                           if b.avg_in_logged else "Log to sharpen the calorie estimate.")):
        lv = level(n, 10, 5)
        out.append({"label": label, "level": lv, "value": str(n), "unit": "/ 14 days", "meter": meter(n / 14, lv), "sub": tip})
    return out


_SEV_COLOR = {0: MUTED, 1: STATUS["warning"], 2: STATUS["serious"], 3: STATUS["critical"]}


def breathing_tiles(br, today) -> list[dict] | None:
    """Breathing-variation flags, sleep SpO2, lowest hourly SpO2, breathing rate (30 nights). None = no data."""
    from .breathing import LOW_HOURLY, SEVERITY_LABEL
    n = br.nights
    if n.empty:
        return None
    last30 = n.reindex(pd.date_range(today - pd.Timedelta(days=29), today, freq="D"))
    out = []

    fl = last30["flag"]
    if fl.notna().any():
        cols = [_SEV_COLOR.get(int(v), MUTED) if pd.notna(v) else MUTED for v in fl]
        labels = [f"{SEVERITY_LABEL[int(v)]}" if pd.notna(v) else "no data" for v in fl]
        prior = f" · {br.flag_rate_prior:.0%} in the 90 days before" if br.flag_rate_prior is not None else ""
        lv = "serious" if br.mod_high30 >= 3 else "warning" if br.mod_high30 or (br.flag_rate30 or 0) >= 0.5 else "good"
        out.append(kpi("Breathing variations", f"{br.flagged30}", f"flagged by Garmin · {br.mod_high30} moderate/high{prior}",
                       spark_bars(fl, cols, labels=labels), lv, "30 nights", unit=f"/ {br.n30} nights"))

    av = last30["spo2_avg"]
    if av.notna().any():
        last = av.dropna().iloc[-1]
        ref = br.avg_prior
        out.append(kpi("Sleep SpO2 · average", f"{last:.0f}", f"30-night avg {br.avg30:.1f}%" if br.avg30 is not None else "",
                       spark_line(av, "#1baf7a", "%", ref=ref, ref_label=f"your prior 90-day avg {ref:.1f}%" if ref else ""),
                       level(last, 94, 92), "30 nights", unit="%"))

    hm = last30["hr_min"]
    if hm.notna().any():
        last_v = n["hr_min"].dropna().iloc[-1]
        last_d = n["hr_min"].dropna().index[-1]
        single = n.loc[last_d, "spo2_low"]
        out.append(kpi("Lowest hourly SpO2", f"{last_v:.0f}",
                       f"night of {last_d - pd.Timedelta(days=1):%b %d}"
                       + (f" · single-reading low {single:.0f}%" if pd.notna(single) else ""),
                       spark_line(hm, "#2a78d6", "%", ref=LOW_HOURLY, ref_label=f"{LOW_HOURLY:.0f}%: sustained-low line"),
                       "good" if last_v > LOW_HOURLY else "warning", "30 nights", unit="%"))

    rs = last30["resp"]
    if rs.notna().any():
        r = n.loc[rs.dropna().index[-1]]
        rng = (f'range {r["resp_low"]:.0f}–{r["resp_high"]:.0f} last night'
               if pd.notna(r["resp_low"]) and pd.notna(r["resp_high"]) else "")
        out.append(kpi("Breathing rate · sleep", f'{r["resp"]:.0f}', rng, spark_line(rs, "#6250d6", "brpm"),
                       None, "30 nights", unit="brpm"))
    return out
