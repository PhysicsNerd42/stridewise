"""Unit conversions and the metric / imperial display setting.

All calculations run in metric (km, seconds per km) except weight, which Garmin data is converted
to pounds once in metrics.py. Units only changes what's displayed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

KM_PER_MI = 1.609344
G_PER_LB = 453.59237
LB_PER_KG = 1000 / G_PER_LB


def fmt_pace(sec_per_km: float | None, per_mile: bool = True) -> str:
    """Format seconds per km as 'm:ss' per mile (default) or per km."""
    if sec_per_km is None or math.isnan(sec_per_km):
        return "–"
    s = sec_per_km * (KM_PER_MI if per_mile else 1)
    return f"{int(s // 60)}:{int(round(s % 60)) % 60:02d}"


@dataclass(frozen=True)
class Units:
    system: str = "imperial"   # "imperial" | "metric"

    @property
    def imperial(self) -> bool:
        return self.system == "imperial"

    # Distance
    @property
    def km_per_dist(self) -> float:
        return KM_PER_MI if self.imperial else 1.0

    @property
    def dist(self) -> str:
        return "mi" if self.imperial else "km"

    @property
    def dist_long(self) -> str:
        return "miles" if self.imperial else "kilometres"

    @property
    def alt_dist(self) -> str:
        return "km" if self.imperial else "mi"

    def distance(self, km: float) -> float:
        return km / self.km_per_dist

    # Pace (input: seconds per km)
    def pace(self, sec_per_km: float) -> str:
        return fmt_pace(sec_per_km, self.imperial)

    def pace_alt(self, sec_per_km: float) -> str:
        return fmt_pace(sec_per_km, not self.imperial)

    # Weight (input: pounds)
    @property
    def wt(self) -> str:
        return "lb" if self.imperial else "kg"

    def weight(self, lb: float) -> float:
        return lb if self.imperial else lb / LB_PER_KG

    def to_lb(self, value: float) -> float:
        """A weight entered in the chosen unit, as pounds (how goals are stored)."""
        return value if self.imperial else value * LB_PER_KG


def from_settings(cfg) -> Units:
    system = (cfg.get("units") if hasattr(cfg, "get") else None) or "imperial"
    return Units(system if system in ("imperial", "metric") else "imperial")
