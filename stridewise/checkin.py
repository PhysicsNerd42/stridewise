"""Daily subjective check-in: how you feel, which the watch can't measure.

Wellness questionnaires (effort, soreness, energy, stress, illness) are standard practice in
endurance coaching because they often move before HRV and heart rate do, and they're the only
signal for mild illness without fever. Illness uses the common 'neck check':

* above: symptoms only above the neck (runny nose, sore throat, sneezing): easy running is OK.
* below: chest congestion, cough from the chest, fever, body aches, upset stomach: don't run.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta

import pandas as pd

SICK_CHOICES = ("none", "above", "below")
SICK_HELP = {
    "none": "no symptoms",
    "above": "above the neck only (runny nose, sore throat, sneezing)",
    "below": "below the neck (chest, cough, fever, body aches, stomach)",
}
FIELDS = {  # name -> (question, lo, hi, lo label, hi label)
    "rpe": ("Yesterday's hardest session effort", 1, 10, "very easy", "max effort; blank if rest day"),
    "legs": ("Leg soreness", 1, 5, "fresh", "very sore"),
    "energy": ("Energy", 1, 5, "drained", "great"),
    "stress": ("Life stress", 1, 5, "calm", "very stressed"),
}


@dataclass
class CheckIn:
    day: date
    rpe: int | None = None
    legs: int | None = None
    energy: int | None = None
    stress: int | None = None
    sick: str = "none"
    note: str = ""

    def validate(self) -> None:
        for name, (_, lo, hi, *_rest) in FIELDS.items():
            v = getattr(self, name)
            if v is not None and not lo <= v <= hi:
                raise ValueError(f"{name} must be between {lo} and {hi}, got {v}")
        if self.sick not in SICK_CHOICES:
            raise ValueError(f"sick must be one of {SICK_CHOICES}, got {self.sick!r}")


def save(store, c: CheckIn) -> None:
    c.validate()
    store.conn.execute(
        "INSERT OR REPLACE INTO checkins VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (c.day.isoformat(), c.rpe, c.legs, c.energy, c.stress, c.sick, c.note,
         datetime.now(UTC).isoformat()),
    )
    store.commit()


def load(store) -> pd.DataFrame:
    df = pd.read_sql_query("SELECT * FROM checkins ORDER BY day", store.conn)
    if df.empty:
        return pd.DataFrame(columns=["rpe", "legs", "energy", "stress", "sick", "note"],
                            index=pd.DatetimeIndex([], name="day"))
    df["day"] = pd.to_datetime(df["day"])
    return df.set_index("day").drop(columns=["logged_at"])


def get(store, day: date) -> CheckIn | None:
    row = store.conn.execute("SELECT day, rpe, legs, energy, stress, sick, note FROM checkins WHERE day = ?",
                             (day.isoformat(),)).fetchone()
    if not row:
        return None
    return CheckIn(date.fromisoformat(row[0]), *row[1:6], row[6] or "")


# Interpretation


@dataclass
class Subjective:
    """What the report uses from check-ins."""
    today: CheckIn | None          # today's check-in (or yesterday's, if today has none)
    from_yesterday: bool
    wellness: float | None         # 0..100, from legs/energy/stress
    sick: str                      # none | above | below (carries over 1 day)
    sick_streak: int               # consecutive days logged sick, ending today/yesterday
    easy_until: date | None        # return-to-run: as many easy days as days you were sick
    days_logged_7: int
    table: pd.DataFrame

    def as_facts(self) -> dict | None:
        if not self.today:
            return None
        d = {k: v for k, v in asdict(self.today).items() if v not in (None, "")}
        d["day"] = str(d["day"])
        d["from_yesterday"] = self.from_yesterday
        d["wellness_0_100"] = None if self.wellness is None else round(self.wellness)
        return d


def wellness_score(c: CheckIn) -> float | None:
    """0..100. Each answer is scaled 0..1 (1 = good) and averaged."""
    parts = []
    if c.legs is not None:
        parts.append((5 - c.legs) / 4)
    if c.energy is not None:
        parts.append((c.energy - 1) / 4)
    if c.stress is not None:
        parts.append((5 - c.stress) / 4)
    return 100 * sum(parts) / len(parts) if parts else None


def interpret(table: pd.DataFrame, today: date) -> Subjective:
    def row_at(d: date) -> CheckIn | None:
        ts = pd.Timestamp(d)
        if ts not in table.index:
            return None
        r = table.loc[ts]
        def iv(x):
            return None if pd.isna(x) else int(x)
        return CheckIn(d, iv(r["rpe"]), iv(r["legs"]), iv(r["energy"]), iv(r["stress"]),
                       r["sick"] or "none", r["note"] or "")

    c = row_at(today)
    from_y = False
    if c is None:
        c = row_at(today - timedelta(days=1))
        from_y = c is not None
    # a sick report holds for one day; a fresh check-in replaces it
    sick = c.sick if c else "none"
    streak = 0
    d = c.day if c else today
    while (r := row_at(d)) is not None and r.sick != "none":
        streak += 1
        d -= timedelta(days=1)
    easy_until = None
    if sick == "none":
        # most recent sick spell in the last 3 weeks that has ended
        sick_days = sorted(d.date() for d, v in table["sick"].items()
                           if v not in (None, "none") and today - timedelta(days=21) <= d.date() < today)
        if sick_days:
            last = sick_days[-1]
            n, d = 0, last
            while d in sick_days:
                n, d = n + 1, d - timedelta(days=1)
            if last + timedelta(days=n) >= today:
                easy_until = last + timedelta(days=n)
    last7 = table[(table.index > pd.Timestamp(today - timedelta(days=7))) & (table.index <= pd.Timestamp(today))]
    w = wellness_score(c) if c and not from_y else None
    return Subjective(c, from_y, w, sick, streak, easy_until, len(last7), table)


# Command line


def _ask_int(q: str, lo: int, hi: int, lo_l: str, hi_l: str, current: int | None) -> int | None:
    cur = f" [{current}]" if current is not None else ""
    while True:
        s = input(f"{q} ({lo}={lo_l} … {hi}={hi_l}){cur}: ").strip()
        if not s:
            return current
        if s.lower() in ("-", "skip", "none"):
            return None
        try:
            v = int(s)
            if lo <= v <= hi:
                return v
        except ValueError:
            pass
        print(f"  Enter a whole number {lo}–{hi}, or leave blank.")


def interactive(existing: CheckIn | None, day: date) -> CheckIn:
    print(f"Check-in for {day:%a %b %d}. Leave blank to keep/skip, '-' to clear.")
    c = existing or CheckIn(day)
    for name, (q, lo, hi, lo_l, hi_l) in FIELDS.items():
        setattr(c, name, _ask_int(q, lo, hi, lo_l, hi_l, getattr(c, name)))
    print("Illness (neck check):")
    for i, k in enumerate(SICK_CHOICES):
        print(f"  {i} = {k}: {SICK_HELP[k]}")
    while True:
        s = input(f"Sick? [{SICK_CHOICES.index(c.sick)}]: ").strip()
        if not s:
            break
        if s in ("0", "1", "2"):
            c.sick = SICK_CHOICES[int(s)]
            break
        if s in SICK_CHOICES:
            c.sick = s
            break
        print("  Enter 0, 1 or 2.")
    note = input(f"Note (optional){' [' + c.note + ']' if c.note else ''}: ").strip()
    if note:
        c.note = note
    return c


def summary(c: CheckIn) -> str:
    bits = [f"{c.day:%a %b %d}"]
    for name in FIELDS:
        v = getattr(c, name)
        if v is not None:
            bits.append(f"{name} {v}")
    bits.append(f"sick: {c.sick}")
    if c.note:
        bits.append(f'"{c.note}"')
    return " · ".join(bits)
