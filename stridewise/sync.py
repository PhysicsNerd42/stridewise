"""Download Garmin data into the local store.

First run back-fills everything from `history_start` (auto-detected). Later runs are
incremental: they re-pull the last `refresh_recent_days` days (Garmin finalizes sleep,
HRV and food logs late) and anything not yet stored.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from typing import Any

from .api import Api
from .config import FIT_DIR, Settings, ensure_dirs
from .store import Store

log = logging.getLogger("stridewise.sync")

CHUNK_DAYS = 28  # smallest documented range limit (steps/stress); safe for all range endpoints


def _items(key: str, date_field: str) -> Callable[[Any], Iterable[tuple[str, Any]]]:
    def split(resp: Any) -> Iterable[tuple[str, Any]]:
        rows = resp.get(key, []) if isinstance(resp, dict) else (resp or [])
        for row in rows or []:
            if isinstance(row, dict) and row.get(date_field):
                yield str(row[date_field])[:10], row

    return split


def _list(date_field: str) -> Callable[[Any], Iterable[tuple[str, Any]]]:
    return _items("", date_field)


# store name -> (client method, response splitter into (date, row))
RANGE_ENDPOINTS: dict[str, tuple[str, Callable[[Any], Iterable[tuple[str, Any]]]]] = {
    "daily_summary": ("get_daily_summaries", _items("data", "calendarDate")),
    "sleep_summary": ("get_daily_sleep_summaries", _list("calendarDate")),
    "hrv": ("get_daily_hrv_summaries", _items("hrvSummaries", "calendarDate")),
    "stress": ("get_daily_stress", _list("calendarDate")),
    "steps": ("get_daily_steps", _list("calendarDate")),
    "hydration": ("get_daily_hydration", _list("calendarDate")),
    "body_battery": ("get_daily_body_battery", _list("date")),
    "weight": ("get_weight_measurements", _items("dailyWeightSummaries", "summaryDate")),
}

# Per-day endpoints worth having for every day (store name -> client method).
DAILY_ENDPOINTS = {
    "food_log": "get_daily_food_logs",
    "sleep_detail": "get_daily_sleep",
    "spo2": "get_daily_spo2",  # hourly SpO2 averages (Garmin keeps these from Jul 2026 on)
}

FIT_TYPES = {"running", "treadmill_running", "trail_running", "track_running", "walking",
             "hiking", "strength_training", "hiit"}


def _daterange(start: date, end: date, step: int = 1) -> Iterable[date]:
    d = start
    while d <= end:
        yield d
        d += timedelta(days=step)


# The steps of a sync, in order, as shown in the web page's progress line.
STEPS = ["Finding where your history starts", "Profile and heart-rate zones", "Daily health summaries",
         "Sleep, blood oxygen and food logs", "Fitness age", "Activity list", "Activity files"]

Progress = Callable[[dict[str, Any]], None]


class Syncer:
    def __init__(self, settings: Settings, store: Store, api: Api, progress: Progress | None = None) -> None:
        self.s = settings
        self.store = store
        self.api = api
        self.today = date.today()
        self.refresh_days = int(settings.get("sync", {}).get("refresh_recent_days", 7))
        self._progress = progress

    def report(self, step: int, done: int = 0, total: int = 0) -> None:
        """Tell the caller where the sync is: step (1-based) of len(STEPS), and done/total within it."""
        if self._progress:
            self._progress({"step": step, "steps": len(STEPS), "label": STEPS[step - 1],
                            "done": done, "total": total})

    # History start
    def history_start(self) -> date:
        cfg = self.s.get("history_start", "auto")
        if cfg and cfg != "auto":
            return date.fromisoformat(str(cfg))
        cached = self.store.get_state("history_start")
        if cached:
            return date.fromisoformat(cached)
        self.report(1)
        # Walk back in 28-day chunks until three consecutive chunks come back empty
        # (long ranges return HTTP 500 in practice despite the documented 1-year limit).
        earliest = None
        end = self.today
        empty = 0
        for _ in range(26 * 10):
            start = end - timedelta(days=CHUNK_DAYS - 1)
            resp = self.api.call("get_daily_summaries", start, end)
            dates = [d["calendarDate"] for d in (resp or {}).get("data", [])]
            if dates:
                earliest, empty = min(dates), 0
            else:
                empty += 1
                if empty >= 3:
                    break
            end = start - timedelta(days=1)
        first = date.fromisoformat(earliest) if earliest else self.today - timedelta(days=30)
        self.store.set_state("history_start", first.isoformat())
        log.info("History starts %s", first)
        return first

    # Range endpoints
    def sync_ranges(self, start: date, full: bool) -> None:
        plan = []
        for name, (method, split) in RANGE_ENDPOINTS.items():
            through = self.store.get_state(f"range_through:{name}")
            s = start
            if through and not full:
                s = max(start, date.fromisoformat(through) - timedelta(days=self.refresh_days))
            plan.append((name, method, split, s, list(_daterange(s, self.today, CHUNK_DAYS))))
        total, done = sum(len(chunks) for *_, chunks in plan), 0
        for name, method, split, s, chunks in plan:
            n = 0
            for chunk_start in chunks:
                self.report(3, done, total)
                done += 1
                chunk_end = min(chunk_start + timedelta(days=CHUNK_DAYS - 1), self.today)
                resp = self.api.call(method, chunk_start, chunk_end)
                for day, row in split(resp):
                    self.store.put(name, day, row)
                    n += 1
            self.store.set_state(f"range_through:{name}", self.today.isoformat())
            self.store.commit()
            log.info("%-14s %4d day records (%s → %s)", name, n, s, self.today)

    # Per-day endpoints
    def sync_daily(self, start: date, full: bool) -> None:
        recent_cutoff = self.today - timedelta(days=self.refresh_days)
        plan = []
        for name, method in DAILY_ENDPOINTS.items():
            have = self.store.keys(name)
            plan.append((name, method, [d for d in _daterange(start, self.today)
                                        if full or d.isoformat() not in have or d >= recent_cutoff]))
        total, done = sum(len(todo) for *_, todo in plan), 0
        for name, method, todo in plan:
            for i, d in enumerate(todo, 1):
                self.report(4, done, total)
                done += 1
                self.store.put(name, d.isoformat(), self.api.call(method, d))
                if i % 50 == 0:
                    self.store.commit()
                    log.info("%-14s %d/%d", name, i, len(todo))
            self.store.commit()
            log.info("%-14s %4d days fetched", name, len(todo))

    def sync_fitness_age(self, start: date) -> None:
        have = self.store.keys("fitness_age")
        days = [d for d in _daterange(start, self.today, 7) if d.isoformat() not in have]
        days.append(self.today)
        for i, d in enumerate(days):
            self.report(5, i, len(days))
            self.store.put("fitness_age", d.isoformat(), self.api.call("get_fitness_age", d))
        self.store.commit()
        log.info("fitness_age    %4d samples", len(days))

    def sync_singletons(self, start: date) -> None:
        self.report(2)
        self.store.put("profile", "latest", self.api.call("get_user_profile_settings"))
        self.store.put("hr_zones", "latest", self.api.call("get_heart_rate_zones"))
        self.store.put("weight_goal", "latest",
                       self.api.call("get_effective_weight_goals", start, self.today))
        self.store.commit()

    # Activities
    def sync_activities(self, full: bool) -> list[str]:
        have = self.store.keys("activity")
        new_ids: list[str] = []
        start = 0
        recent_cutoff = (self.today - timedelta(days=self.refresh_days)).isoformat()
        while True:
            self.report(6, start)  # no total: Garmin doesn't say how many activities there are
            page = self.api.call("search_activities", start=start, limit=100)
            if not page:
                break
            stop = False
            for a in page:
                aid = str(a["activityId"])
                if aid not in have:
                    new_ids.append(aid)
                elif not full and a["startTimeLocal"][:10] < recent_cutoff:
                    stop = True
                self.store.put("activity", aid, a)
            self.store.commit()
            if stop:
                break
            start += len(page)
        log.info("activities     %4d new", len(new_ids))

        details = self.store.keys("activity_detail")
        missing = [k for k in self.store.keys("activity") if k not in details]
        for i, aid in enumerate(missing):
            self.report(6, i, len(missing))
            self.store.put("activity_detail", aid, self.api.call("get_activity", aid))
        self.store.commit()

        if self.s.get("sync", {}).get("download_activity_files", True):
            self.sync_fit_files()
        return new_ids

    def sync_fit_files(self) -> None:
        n = 0
        todo = [aid for aid, a in self.store.all("activity")
                if a.get("activityType", {}).get("typeKey") in FIT_TYPES and not (FIT_DIR / f"{aid}.zip").exists()]
        for i, aid in enumerate(todo):
            self.report(7, i, len(todo))
            path = FIT_DIR / f"{aid}.zip"
            try:
                path.write_bytes(self.api.call("download_activity", aid))
                n += 1
            except Exception as e:  # a missing original file shouldn't stop the sync
                log.warning("FIT download failed for %s: %s", aid, e)
        log.info("fit files      %4d downloaded", n)

    # Entry
    def run(self, full: bool = False) -> dict[str, Any]:
        ensure_dirs()
        start = self.history_start()
        log.info("Syncing %s → %s (%s)", start, self.today, "full" if full else "incremental")
        self.sync_singletons(start)
        self.sync_ranges(start, full)
        self.sync_daily(start, full)
        self.sync_fitness_age(start)
        new = self.sync_activities(full)
        self.store.set_state("last_sync", self.today.isoformat())
        self.store.commit()
        return {"start": start.isoformat(), "new_activities": len(new), "api_calls": self.api.calls,
                "counts": self.store.counts()}
