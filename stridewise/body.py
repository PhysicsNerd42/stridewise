"""Weight trend, goal projection, energy and protein targets."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .units import LB_PER_KG, from_settings

KCAL_PER_LB = 3500


@dataclass
class BodyResult:
    trend: pd.DataFrame            # weight_lb, trend_lb
    latest_lb: float | None
    trend_lb: float | None
    rate_lb_wk: float | None       # negative = losing
    goal_lb: float
    target_rate: float
    eta: pd.Timestamp | None
    weigh_in_days_14: int
    tdee: float | None
    kcal_target: float | None
    protein_g: tuple[int, int]
    log_days_14: int
    avg_in_logged: float | None
    avg_protein_logged: float | None
    garmin_kcal_goal: float | None
    garmin_protein_goal: float | None
    est_tdee_from_balance: float | None
    notes: list[str] = field(default_factory=list)


def analyze(daily: pd.DataFrame, cfg: dict) -> BodyResult:
    goals = cfg.get("goals") or {}
    u = from_settings(cfg)
    w = daily["weight_lb"] if "weight_lb" in daily else pd.Series(dtype=float)
    # Goals are stored in the display unit; everything here works in pounds.
    # No weight goal set: aim to maintain the current trend (rate 0).
    has_goal = bool(goals.get("weight"))
    goal = u.to_lb(float(goals["weight"])) if has_goal else float(w.dropna().iloc[-1]) if w.notna().any() else 0.0
    rate_target = u.to_lb(float(goals.get("weight_loss_per_week") or 0.0)) if has_goal else 0.0
    trend = pd.DataFrame({"weight_lb": w})
    # Hacker's-Diet style exponentially smoothed trend over logged days, forward-filled
    logged = w.dropna()
    if logged.empty:
        return BodyResult(trend, None, None, None, goal, rate_target, None, 0, None, None, (0, 0), 0,
                          None, None, None, None, None, ["No weight entries yet."])
    ewm = logged.ewm(halflife=pd.Timedelta(days=7), times=logged.index).mean()
    trend["trend_lb"] = ewm.reindex(trend.index).interpolate(limit_area="inside").ffill()
    last = trend["trend_lb"].dropna()
    recent = last[last.index > last.index.max() - pd.Timedelta(days=28)]
    rate = None
    if len(recent) >= 10:
        x = (recent.index - recent.index[0]).days.values
        rate = float(np.polyfit(x, recent.values, 1)[0] * 7)
    t_now = float(last.iloc[-1])
    eta = None
    if t_now > goal:
        use_rate = rate if rate and rate < -0.05 else -rate_target
        eta = last.index[-1] + pd.Timedelta(weeks=(t_now - goal) / -use_rate)
    weigh_ins = int(w.tail(14).notna().sum())

    # energy: Garmin's total burn (BMR + active). Its active estimate runs high for many people,
    # so we cross-check with logged intake vs. trend change when logging is consistent.
    burn = daily["kcal_total"].tail(28).dropna() if "kcal_total" in daily else pd.Series(dtype=float)
    tdee = float(burn.mean()) if len(burn) >= 7 else None
    est_balance = None
    if "kcal_in" in daily and rate is not None:
        intake = daily["kcal_in"].tail(28)
        full_days = intake[(intake > 1200)]
        if len(full_days) >= 14:
            est_balance = float(full_days.mean() - rate * KCAL_PER_LB / 7)
    base_tdee = est_balance or (tdee * 0.92 if tdee else None)  # shave Garmin's typical overestimate
    kcal_target = base_tdee - rate_target * KCAL_PER_LB / 7 if base_tdee else None

    goal_kg = goal / LB_PER_KG
    protein = (int(round(1.8 * goal_kg / 5) * 5), int(round(2.2 * goal_kg / 5) * 5))

    log_days = int(daily["food_logged"].tail(14).fillna(False).astype(bool).sum()) if "food_logged" in daily else 0
    logged_in = daily.loc[daily.get("food_logged", pd.Series(False, index=daily.index)).fillna(False).astype(bool)]
    li = logged_in.tail(28)
    full = li[li["kcal_in"] > 1200] if "kcal_in" in li else li
    notes = []
    g_kcal = daily["kcal_goal"].dropna().iloc[-1] if "kcal_goal" in daily and daily["kcal_goal"].notna().any() else None
    g_prot = daily["protein_goal_g"].dropna().iloc[-1] if "protein_goal_g" in daily and daily["protein_goal_g"].notna().any() else None
    if g_kcal and kcal_target and g_kcal < kcal_target - 300:
        notes.append(f"Your Garmin calorie goal ({g_kcal:.0f} kcal) is about {kcal_target - g_kcal:.0f} kcal below what "
                     f"{round(u.weight(rate_target), 2):g} {u.wt}/week needs. Eating that little while training most days makes it much more "
                     f"likely you lose muscle and run worse.")
    return BodyResult(
        trend=trend, latest_lb=float(logged.iloc[-1]), trend_lb=t_now, rate_lb_wk=rate, goal_lb=goal,
        target_rate=rate_target, eta=eta, weigh_in_days_14=weigh_ins, tdee=tdee, kcal_target=kcal_target,
        protein_g=protein, log_days_14=log_days,
        avg_in_logged=float(full["kcal_in"].mean()) if len(full) else None,
        avg_protein_logged=float(full["protein_g"].mean()) if len(full) else None,
        garmin_kcal_goal=g_kcal, garmin_protein_goal=g_prot, est_tdee_from_balance=est_balance, notes=notes,
    )
