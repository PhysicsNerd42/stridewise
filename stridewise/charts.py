"""Plotly charts for the report. Each function takes the report Context and returns a Figure.

Figures are serialised into the page and drawn by static/report.js after layout.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from . import breathing, health, sleep
from . import daniels as D
from .theme import RAMP, STATUS, C

ZONES = ["E", "M", "T", "10K", "I", "R"]

def _base_layout(fig: go.Figure, title: str, height: int = 280, yt: str = "", days: int | None = 90,
                 legend: bool = False) -> go.Figure:
    fig.update_layout(
        title=dict(text=title, x=0.01, xanchor="left", y=0.98, yanchor="top", font=dict(size=13, weight=600)),
        barcornerradius=3, hoverlabel=dict(font_size=12),
        height=height + (24 if legend else 0), margin=dict(l=48, r=12, t=64 if legend else 40, b=36),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Inter, system-ui, sans-serif", size=12),
        hovermode="x unified", showlegend=legend,
        legend=dict(orientation="h", y=1.0, yanchor="bottom", x=0, xanchor="left", title_text="", font=dict(size=11)),
    )
    fig.update_yaxes(title_text=yt, zeroline=False, showline=False, gridwidth=1, griddash="dot", title_font_size=11)
    fig.update_xaxes(showgrid=False, showline=True, linewidth=1, ticks="")
    if days:
        fig.update_xaxes(rangeselector=dict(
            buttons=[dict(count=30, label="30d", step="day", stepmode="backward"),
                     dict(count=90, label="90d", step="day", stepmode="backward"),
                     dict(count=6, label="6m", step="month", stepmode="backward"),
                     dict(step="all", label="All")],
            x=0, y=-0.28, yanchor="top", font=dict(size=11)))
        fig.update_layout(margin=dict(b=64, t=64 if legend else 40))
    return fig


def _init_range(fig: go.Figure, end: pd.Timestamp, days: int) -> go.Figure:
    fig.update_xaxes(range=[end - pd.Timedelta(days=days), end + pd.Timedelta(days=1)])
    return fig


def chart_sick(ctx) -> go.Figure:
    t = ctx.sick.table["score"].dropna()
    th = health.THRESHOLDS
    colors = [STATUS["critical"] if v >= th["likely"] else STATUS["serious"] if v >= th["possible"]
              else STATUS["warning"] if v >= th["watch"] else STATUS["good"] for v in t]
    fig = go.Figure(go.Bar(x=t.index, y=t.values, marker_color=colors, marker_line_width=0,
                           hovertemplate="%{x|%a %b %d}: strain score %{y:.1f}<extra></extra>"))
    for lbl, y in th.items():
        fig.add_hline(y=y, line_dash="dot", line_width=1, line_color="#8a8984",
                      annotation_text=lbl, annotation_position="top left", annotation_font_size=10)
    _base_layout(fig, "Illness / strain score (higher = further from your normal)", 260)
    return _init_range(fig, ctx.today, 90)


def chart_line(ctx, col: str, title: str, unit: str, color: str, base: bool = True,
               band: tuple[str, str] | None = None, days: int = 90, smooth: int | None = 7) -> go.Figure:
    s = ctx.daily[col].dropna()
    fig = go.Figure()
    if band and band[0] in ctx.daily:
        lo, hi = ctx.daily[band[0]].dropna(), ctx.daily[band[1]].dropna()
        fig.add_trace(go.Scatter(x=hi.index, y=hi.values, line=dict(width=0), hoverinfo="skip", showlegend=False))
        fig.add_trace(go.Scatter(x=lo.index, y=lo.values, line=dict(width=0), fill="tonexty",
                                 fillcolor="rgba(12,163,12,0.12)", name="Balanced range", hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=s.index, y=s.values, mode="markers", marker=dict(size=6, color=color, opacity=0.55),
                             name="Daily", hovertemplate=f"%{{y:.0f}} {unit}<extra>Daily</extra>"))
    if smooth:
        sm = s.rolling(smooth, min_periods=3).mean()
        fig.add_trace(go.Scatter(x=sm.index, y=sm.values, mode="lines", line=dict(width=2.5, color=color, shape="spline", smoothing=0.6),
                                 name=f"{smooth}-day avg", hovertemplate=f"%{{y:.1f}} {unit}<extra>{smooth}-day avg</extra>"))
    if base and f"base_{col}" in ctx.sick.table:
        b = ctx.sick.table[f"base_{col}"].dropna()
        fig.add_trace(go.Scatter(x=b.index, y=b.values, mode="lines", line=dict(width=1.5, color="#8a8984", dash="dash"),
                                 name="Your baseline", hovertemplate=f"%{{y:.1f}} {unit}<extra>Baseline</extra>"))
    _base_layout(fig, title, 260, unit, legend=True)
    return _init_range(fig, ctx.today, days)


def chart_sleep_stages(ctx) -> go.Figure:
    d = ctx.daily.dropna(subset=["sleep_h"]).tail(400)
    fig = go.Figure()
    for col, name, color in (("deep_h", "Deep", C["blue"]), ("rem_h", "REM", C["violet"]),
                             ("light_h", "Light", "#86b6ef"), ("awake_h", "Awake", C["orange"])):
        fig.add_trace(go.Bar(x=d.index, y=d[col], name=name, marker_color=color, marker_line_width=0,
                             hovertemplate=f"{name} %{{y:.1f}} h<extra></extra>"))
    if "sleep_need_h" in d:
        n = d["sleep_need_h"].dropna()
        fig.add_trace(go.Scatter(x=n.index, y=n.values, mode="lines", line=dict(width=2, color="#c3c2b7", dash="dot"),
                                 name="Sleep need", hovertemplate="Need %{y:.1f} h<extra></extra>"))
    fig.update_layout(barmode="stack", bargap=0.15)
    _base_layout(fig, "Sleep stages (hours)", 300, "h", legend=True)
    return _init_range(fig, ctx.today, 30)


def chart_spo2_night(ctx) -> go.Figure:
    br = ctx.breath
    s = br.last_hourly
    fig = go.Figure()
    if len(s):
        cols = [STATUS["warning"] if v <= breathing.LOW_HOURLY else C["aqua"] for v in s.values]
        fig.add_trace(go.Scatter(x=s.index, y=s.values, mode="lines+markers", line=dict(width=2, color=C["aqua"]),
                                 marker=dict(size=9, color=cols, line=dict(width=2, color="#1a1a19")),
                                 hovertemplate="%{x|%I:%M %p}: %{y:.0f}%<extra>Hourly avg</extra>"))
        low = br.nights.loc[br.last_night, "spo2_low"]
        if pd.notna(low):
            fig.add_hline(y=low, line_dash="dot", line_width=1, line_color="#8a8984",
                          annotation_text=f"single lowest reading {low:.0f}%", annotation_position="bottom left",
                          annotation_font_size=10)
        fig.add_hline(y=breathing.LOW_HOURLY, line_dash="dash", line_width=1, line_color=STATUS["warning"],
                      annotation_text=f"{breathing.LOW_HOURLY:.0f}%: sustained low", annotation_position="top left",
                      annotation_font_size=10)
        lo = min(float(s.min()), float(low) if pd.notna(low) else 100, breathing.LOW_HOURLY) - 2
        fig.update_yaxes(range=[lo, 100.5], ticksuffix="%")
        fig.update_xaxes(tickformat="%I %p")
        title = f"Blood oxygen hour by hour · night of {br.last_night - pd.Timedelta(days=1):%b %d}"
    else:
        title = "Blood oxygen hour by hour (no hourly data yet)"
    return _base_layout(fig, title, 260, "", days=None)


def chart_spo2_trend(ctx) -> go.Figure:
    n = ctx.breath.nights
    fig = go.Figure()
    if not n.empty:
        av, hm = n["spo2_avg"].dropna(), n["hr_min"].dropna()
        fig.add_trace(go.Scatter(x=av.index, y=av.values, mode="lines", line=dict(width=2, color=C["aqua"]),
                                 name="Night average", hovertemplate="%{y:.0f}%<extra>Night average</extra>"))
        fig.add_trace(go.Scatter(x=hm.index, y=hm.values, mode="markers", marker=dict(size=8, color=C["blue"], opacity=0.8),
                                 name="Lowest hourly avg", hovertemplate="%{y:.0f}%<extra>Lowest hourly avg</extra>"))
        for sev, name, col, sym in ((1, "Garmin flag: low", STATUS["warning"], "triangle-down"),
                                    (2, "Garmin flag: moderate", STATUS["serious"], "triangle-down"),
                                    (3, "Garmin flag: high", STATUS["critical"], "x")):
            f = n[n["flag"] == sev]
            if len(f):
                fig.add_trace(go.Scatter(x=f.index, y=[100.5] * len(f), mode="markers", name=name,
                                         marker=dict(size=9, color=col, symbol=sym),
                                         hovertemplate=f"{name}<extra></extra>"))
        fig.add_hline(y=breathing.LOW_HOURLY, line_dash="dash", line_width=1, line_color=STATUS["warning"])
        fig.update_yaxes(ticksuffix="%", range=[min(85, float(hm.min()) - 1) if len(hm) else 85, 101.5])
    _base_layout(fig, "Overnight blood oxygen and Garmin breathing flags", 260, "", legend=True)
    return _init_range(fig, ctx.today, 90)


def chart_bedtime(ctx) -> go.Figure:
    d = ctx.daily.dropna(subset=["bedtime_h"])
    bt = (d["bedtime_h"] - 12) % 24 + 12  # 18..36 scale so midnight isn't a wrap
    wt = d["waketime_h"].where(d["waketime_h"] > 12, d["waketime_h"] + 24)
    lab = lambda h: sleep.hhmm(h % 24)  # noqa: E731
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=d.index, y=bt, mode="markers", marker=dict(size=7, color=C["violet"]), name="Bedtime",
                             text=[lab(h) for h in bt], hovertemplate="Bed %{text}<extra></extra>"))
    fig.add_trace(go.Scatter(x=d.index, y=wt, mode="markers", marker=dict(size=7, color=C["yellow"]), name="Wake",
                             text=[lab(h) for h in wt], hovertemplate="Wake %{text}<extra></extra>"))
    ticks = list(range(20, 34, 2))
    fig.update_yaxes(tickvals=ticks, ticktext=[lab(t) for t in ticks], autorange="reversed")
    _base_layout(fig, "Bed and wake times", 280, legend=True)
    return _init_range(fig, ctx.today, 60)


def chart_weekly_volume(ctx) -> go.Figure:
    wk, u = ctx.weekly, ctx.units
    fig = go.Figure(go.Bar(x=wk.index, y=wk["run_km"] / u.km_per_dist, marker_color=C["blue"], marker_line_width=0,
                           name=u.dist_long.capitalize(), customdata=np.c_[wk["runs"], wk["long_km"] / u.km_per_dist],
                           hovertemplate=f"Week ending %{{x|%b %d}}: %{{y:.1f}} {u.dist} · %{{customdata[0]:.0f}} runs · "
                                         f"long %{{customdata[1]:.1f}} {u.dist}<extra></extra>"))
    fig.add_hline(y=u.distance(ctx.week.target_km), line_dash="dot", line_color="#8a8984", line_width=1,
                  annotation_text="this week's target", annotation_font_size=10, annotation_position="top left")
    _base_layout(fig, f"Weekly running {u.dist_long}", 280, u.dist)
    return _init_range(fig, ctx.today, 180)


def chart_zones(ctx) -> go.Figure:
    wk = ctx.weekly
    fig = go.Figure()
    for z, color in zip(ZONES, RAMP, strict=True):
        fig.add_trace(go.Bar(x=wk.index, y=wk[f"z_{z}"], name=z, marker_color=color, marker_line_width=0,
                             hovertemplate=f"{z}: %{{y:.0f}} min<extra></extra>"))
    fig.update_layout(barmode="stack", bargap=0.2)
    _base_layout(fig, "Weekly minutes by Daniels intensity (E easy → R speed)", 300, "min", legend=True)
    return _init_range(fig, ctx.today, 180)


def chart_vdot(ctx) -> go.Figure:
    v = ctx.vdot_trend
    r = ctx.runs.dropna(subset=["vdot_hr"])
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=r["date"], y=r["vdot_hr"], mode="markers", marker=dict(size=6, color=C["blue"], opacity=0.35),
                             name="Per run", text=r["name"], hovertemplate="%{text}: %{y:.1f}<extra></extra>"))
    fig.add_trace(go.Scatter(x=v.index, y=v["smooth"], mode="lines", line=dict(width=2.5, color=C["blue"]),
                             name="4-week trend", hovertemplate="Trend %{y:.1f}<extra></extra>"))
    e = ctx.runs.dropna(subset=["vdot_race"])
    if not e.empty:
        fig.add_trace(go.Scatter(x=e["date"], y=e["vdot_race"], mode="markers",
                                 marker=dict(size=11, color=C["orange"], symbol="diamond", line=dict(width=2, color="white")),
                                 name="Race VDOT", text=[f"{n} ({D.fmt_time(t)})" for n, t in zip(e["name"], e["elapsed_min"], strict=False)],
                                 hovertemplate="%{text}: VDOT %{y:.1f}<extra>race</extra>"))
    _base_layout(fig, "VDOT (Daniels fitness score)", 300, "VDOT", legend=True)
    return _init_range(fig, ctx.today, 365)


def chart_eff(ctx) -> go.Figure:
    e = ctx.efficiency
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=e.index, y=e["eff"], mode="markers", marker=dict(size=7, color=C["aqua"]), name="Weekly",
                             hovertemplate="%{y:.2f}<extra>weekly median</extra>"))
    fig.add_trace(go.Scatter(x=e.index, y=e["smooth"], mode="lines", line=dict(width=2, color=C["aqua"]), name="Trend",
                             hovertemplate="%{y:.2f}<extra>trend</extra>"))
    _base_layout(fig, "Aerobic efficiency on easy runs (meters/min per beat above resting HR)", 260, "")
    return _init_range(fig, ctx.today, 365)


def chart_decouple(ctx) -> go.Figure:
    dc = ctx.decouple
    fig = go.Figure()
    if len(dc):
        col = [STATUS["good"] if v <= 5 else STATUS["warning"] if v <= 8 else STATUS["serious"] for v in dc["decouple_pct"]]
        fig.add_trace(go.Scatter(x=dc["date"], y=dc["decouple_pct"], mode="markers",
                                 marker=dict(size=[max(6, min(16, m / 8)) for m in dc["duration_min"]], color=col),
                                 customdata=np.c_[dc["duration_min"]], text=dc["name"],
                                 hovertemplate="%{x|%b %d} · %{customdata[0]:.0f} min: drift %{y:.1f}%<extra></extra>"))
    fig.add_hrect(y0=-100, y1=5, fillcolor="rgba(12,163,12,0.08)", line_width=0)
    fig.add_hline(y=5, line_dash="dot", line_width=1, line_color="#8a8984", annotation_text="5% (good)",
                  annotation_font_size=10, annotation_position="top left")
    _base_layout(fig, "Heart-rate drift on steady runs ≥45 min (lower = better endurance; dot size = duration)", 260, "%")
    fig.update_yaxes(range=[min(-5, float(dc["decouple_pct"].min()) - 1) if len(dc) else -5,
                            max(12, float(dc["decouple_pct"].max()) + 1) if len(dc) else 12])
    return _init_range(fig, ctx.today, 365)


def chart_load(ctx) -> go.Figure:
    lt = ctx.loads
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=lt.index, y=lt["chronic"], mode="lines", line=dict(width=2, color="#8a8984"),
                             name="Chronic (28-day avg/wk)", hovertemplate="%{y:.0f}<extra>chronic</extra>"))
    fig.add_trace(go.Scatter(x=lt.index, y=lt["acute"], mode="lines", line=dict(width=2, color=C["orange"]),
                             name="Acute (last 7 days)", hovertemplate="%{y:.0f}<extra>acute</extra>",
                             fill="tozeroy", fillgradient=dict(type="vertical", colorscale=[[0, "rgba(235,104,52,0)"], [1, "rgba(235,104,52,.28)"]])))
    _base_layout(fig, "Training load: last 7 days vs. what you're used to", 260, "load", legend=True)
    return _init_range(fig, ctx.today, 120)


def chart_weight(ctx) -> go.Figure:
    b, u = ctx.body, ctx.units
    t = b.trend
    fig = go.Figure()
    w = t["weight_lb"].dropna().map(u.weight)
    fig.add_trace(go.Scatter(x=w.index, y=w.values, mode="markers", marker=dict(size=6, color=C["blue"], opacity=0.45),
                             name="Weigh-ins", hovertemplate=f"%{{y:.1f}} {u.wt}<extra>scale</extra>"))
    tr = t["trend_lb"].dropna().map(u.weight)
    fig.add_trace(go.Scatter(x=tr.index, y=tr.values, mode="lines", line=dict(width=2.5, color=C["blue"]),
                             name="Trend", hovertemplate=f"%{{y:.1f}} {u.wt}<extra>trend</extra>"))
    has_goal = bool((ctx.cfg.get("goals") or {}).get("weight"))
    if has_goal and b.trend_lb and b.trend_lb > b.goal_lb and b.target_rate > 0:
        end = ctx.today + pd.Timedelta(weeks=(b.trend_lb - b.goal_lb) / b.target_rate)
        fig.add_trace(go.Scatter(x=[tr.index[-1], end], y=[u.weight(b.trend_lb), u.weight(b.goal_lb)], mode="lines",
                                 line=dict(width=2, color=C["aqua"], dash="dash"),
                                 name=f"{round(u.weight(b.target_rate), 2):g} {u.wt}/wk path",
                                 hovertemplate=f"%{{x|%b %d}}: %{{y:.1f}} {u.wt}<extra>plan</extra>"))
    if has_goal:
        fig.add_hline(y=u.weight(b.goal_lb), line_dash="dot", line_color=STATUS["good"], line_width=1,
                      annotation_text=f"goal {u.weight(b.goal_lb):.0f} {u.wt}", annotation_font_size=10,
                      annotation_position="bottom right")
    _base_layout(fig, "Weight", 300, u.wt, legend=True)
    fig.update_xaxes(range=[ctx.today - pd.Timedelta(days=180), ctx.today + pd.Timedelta(days=150)])
    return fig


def chart_nutrition(ctx) -> tuple[go.Figure, go.Figure]:
    d = ctx.daily
    kin = d["kcal_in"].where(d["food_logged"].fillna(False).astype(bool)) if "kcal_in" in d else pd.Series(dtype=float)
    f1 = go.Figure(go.Bar(x=kin.index, y=kin.values, marker_color=C["orange"], marker_line_width=0, name="Logged intake",
                          hovertemplate="%{y:.0f} kcal<extra>logged</extra>"))
    if ctx.body.kcal_target:
        f1.add_hline(y=ctx.body.kcal_target, line_dash="dot", line_color="#8a8984", line_width=1,
                     annotation_text=f"target ≈ {ctx.body.kcal_target:.0f}", annotation_font_size=10,
                     annotation_position="top left")
    avg = kin.rolling(7, min_periods=3).mean()  # weekly average of logged days: daily logs are noisy
    f1.add_trace(go.Scatter(x=avg.index, y=avg.values, mode="lines", line=dict(width=2, color="#c3c2b7"),
                            name="7-day avg (logged days)", hovertemplate="%{y:.0f} kcal<extra>7-day avg</extra>"))
    _base_layout(f1, "Calories logged (gaps = not logged; line = 7-day average)", 260, "kcal")
    _init_range(f1, ctx.today, 60)
    pr = d["protein_g"] if "protein_g" in d else pd.Series(dtype=float)
    f2 = go.Figure(go.Bar(x=pr.index, y=pr.values, marker_color=C["aqua"], marker_line_width=0, name="Protein",
                          hovertemplate="%{y:.0f} g<extra>protein</extra>"))
    lo, hi = ctx.body.protein_g
    f2.add_hrect(y0=lo, y1=hi, fillcolor="rgba(12,163,12,0.12)", line_width=0)
    f2.add_annotation(text=f"target {lo}–{hi} g", xref="paper", x=0, y=hi, yanchor="bottom", showarrow=False,
                      font=dict(size=10))
    _base_layout(f2, "Protein logged", 260, "g")
    _init_range(f2, ctx.today, 60)
    return f1, f2


def chart_strength(ctx) -> go.Figure:
    wk = ctx.weekly
    fig = go.Figure(go.Bar(x=wk.index, y=wk["strength"], marker_color=C["violet"], marker_line_width=0,
                           hovertemplate="Week ending %{x|%b %d}: %{y:.0f} sessions<extra></extra>"))
    fig.add_hline(y=ctx.cfg["schedule"].get("strength_days_target", 3), line_dash="dot", line_color="#8a8984",
                  annotation_text="target", annotation_font_size=10, annotation_position="top left")
    _base_layout(fig, "Strength sessions per week", 240, "")
    return _init_range(fig, ctx.today, 180)
