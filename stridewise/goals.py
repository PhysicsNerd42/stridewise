"""The Goals page: turns settings into form values, and a submitted form into validated settings.

Kept apart from web.py so the rules (what's allowed, how the schedule is built from the
day-by-day choices, unit conversion) can be tested without a web server.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from zoneinfo import ZoneInfo

from .units import Units, from_settings

DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
DOW_LONG = dict(zip(DOW, ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"], strict=True))
DISTANCES = {"5K": 5.0, "10K": 10.0, "Half Marathon": 21.0975, "Marathon": 42.195}
ROLES = [("rest", "Rest"), ("easy", "Own run"), ("long", "Long run"), ("group", "Group run")]
STRENGTH = [("", "–"), ("A", "A legs"), ("B", "B upper/core"), ("C", "C power")]


def day_role(dow: str, sch: dict) -> str:
    if dow in (sch.get("group_days") or []):
        return "group"
    return (sch.get("own_run_days") or {}).get(dow, "rest")


def form_values(s: dict) -> dict:
    """What the Goals template needs to show the current settings."""
    goals = s.get("goals") or {}
    race = goals.get("race") or {}
    sch = s.get("schedule") or {}
    km = float(race.get("distance_km") or 21.0975)
    u = from_settings(s)
    return {
        "u": u, "units": u.system, "race": race, "goals": goals, "sch": sch, "s": s,
        "distance": next((k for k, v in DISTANCES.items() if abs(v - km) < 0.01), "custom"), "km": km,
        "distance_options": [(k, k) for k in DISTANCES] + [("custom", "Custom")], "roles": ROLES, "strength_options": STRENGTH, "dow_long": DOW_LONG,
        "days": [{"dow": d, "role": day_role(d, sch), "strength": (sch.get("strength_days") or {}).get(d, "")} for d in DOW],
        "has_group": bool(sch.get("group_days")),
        "own_easy": [(d, DOW_LONG[d]) for d, k in (sch.get("own_run_days") or {}).items() if k == "easy"],
        "daily_time": (s.get("sync") or {}).get("daily_time") or "06:30",
    }


def _num(v, cast=float):
    v = (v or "").strip()
    return cast(v) if v else None


def apply_form(s: dict, f) -> dict:
    """A copy of settings `s` updated from form `f`. Raises ValueError with a readable message."""
    s = deepcopy(s)
    goals = s.setdefault("goals", {})
    race = goals.setdefault("race", {})
    race["name"] = f.get("race_name", "").strip() or "Goal race"
    race["distance_km"] = DISTANCES.get(f.get("race_distance", "Half Marathon")) or _num(f.get("race_km")) or 21.0975
    race["date"] = f.get("race_date") or None
    goals["base_phase_end"] = f.get("base_phase_end") or None

    # Weights are typed in the unit the page was showing; store them in the newly chosen unit.
    before = Units(f.get("units_before") or s.get("units") or "metric")
    after = Units(f.get("units") if f.get("units") in ("metric", "imperial") else before.system)
    s["units"] = after.system

    def convert(v):
        return None if v is None else round(after.weight(before.to_lb(v)), 2)

    goals["weight"] = convert(_num(f.get("weight")))
    goals["weight_loss_per_week"] = convert(_num(f.get("weight_rate"))) or 0.0

    has_group = bool(f.get("has_group"))
    roles = {d: f.get(f"role_{d}", "rest") for d in DOW}
    if not has_group:  # no group runs: a day left on "Group run" becomes an own easy run
        roles = {d: "easy" if r == "group" else r for d, r in roles.items()}
    longs = [d for d, r in roles.items() if r == "long"]
    if len(longs) > 1:
        raise ValueError("Choose at most one long-run day.")
    sch = s.setdefault("schedule", {})
    sch["group_days"] = [d for d in DOW if roles[d] == "group"]
    own = {d: "long" for d in longs}  # long run first, so it's never trimmed
    own.update({d: "easy" for d in DOW if roles[d] == "easy"})
    sch["own_run_days"] = own
    sch["run_days_target"] = len(own) + len(sch["group_days"])
    if sch["run_days_target"] == 0:
        raise ValueError("Pick at least one running day.")
    sch["run_days_goal"] = max(_num(f.get("run_days_goal"), int) or sch["run_days_target"], sch["run_days_target"])
    q = f.get("quality_day") or None
    sch["quality_day"] = q if own.get(q) == "easy" else next((d for d, k in own.items() if k == "easy"), None)
    sch["strength_days"] = {d: f.get(f"strength_{d}") for d in DOW if f.get(f"strength_{d}") in ("A", "B", "C")}
    sch["strength_days_target"] = len(sch["strength_days"])

    s["vdot_override"] = _num(f.get("vdot_override"))
    s["timezone"] = f.get("timezone", "").strip()
    if s["timezone"]:
        try:
            ZoneInfo(s["timezone"])
        except Exception:
            raise ValueError(f"Unknown time zone {s['timezone']!r}. Use a name like America/New_York.") from None
    t = f.get("daily_time", "06:30").strip()
    try:
        datetime.strptime(t, "%H:%M")
    except ValueError:
        raise ValueError("Daily sync time must look like 06:30.") from None
    s.setdefault("sync", {})["daily_time"] = t
    return s

