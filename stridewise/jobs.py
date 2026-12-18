"""Background work for the web server: one sync or rebuild at a time, plus the daily schedule."""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .config import garmin_key_present, load_settings

log = logging.getLogger("stridewise.jobs")


def run_sync(settings, full: bool = False, progress=None) -> dict:
    """Download new data from Garmin into the local database. Returns a short summary."""
    if not garmin_key_present():
        raise RuntimeError("GARMIN_API_KEY isn't set. Add it to .env (and restart the container if you use Docker).")
    from .api import Api
    from .store import Store
    from .sync import Syncer

    api = Api(pause_s=(settings.get("sync") or {}).get("request_pause_s", 0.25))
    try:
        with Store() as store:
            return Syncer(settings, store, api, progress).run(full=full)
    finally:
        api.close()


def sync_and_build(kind: str, progress=lambda p: None) -> None:
    """kind 'sync': download from Garmin, then rebuild. kind 'rebuild': rebuild the report only.

    `progress` receives dicts like {"label": ..., "step": 3, "steps": 7, "done": 40, "total": 98}.
    """
    from .report import build_report

    settings = load_settings()
    if kind == "sync":
        run_sync(settings, progress=progress)
    progress({"label": "Building the report"})
    build_report(settings, use_ai=True)


def error_text(e: BaseException) -> str:
    from garmin_personal_api.errors import HttpError

    if not isinstance(e, HttpError):
        return str(e)
    if e.status_code >= 500:
        return f"Garmin is unavailable (HTTP {e.status_code})"
    return f"Garmin rejected the request (HTTP {e.status_code})"


class Jobs:
    """Runs one job at a time in a background thread and remembers how the last one went."""

    def __init__(self, work=sync_and_build) -> None:
        self.work = work
        self.lock = threading.Lock()
        self.running: str | None = None
        self.started: datetime | None = None
        self.last_ok: datetime | None = None
        self.last_error: str | None = None
        self.progress: dict | None = None

    def start(self, kind: str) -> bool:
        """Start a job unless one is already running. Returns whether it started."""
        if not self.lock.acquire(blocking=False):
            return False
        self.running, self.started, self.progress = kind, datetime.now(), None
        threading.Thread(target=self._run, args=(kind,), daemon=True).start()
        return True

    def _run(self, kind: str) -> None:
        try:
            self.work(kind, self._set_progress)
            self.last_ok, self.last_error = datetime.now(), None
        except BaseException as e:  # SystemExit from config, API errors, anything: report it, keep serving
            log.exception("%s failed", kind)
            self.last_error = f"{kind.capitalize()} failed: {error_text(e)}"
        finally:
            self.running, self.progress = None, None
            self.lock.release()

    def _set_progress(self, p: dict) -> None:
        self.progress = p

    def wait(self, timeout: float = 600) -> None:
        """Block until the current job finishes (used by tests)."""
        end = time.monotonic() + timeout
        while self.running and time.monotonic() < end:
            time.sleep(0.1)

    def status(self) -> dict:
        return {"running": self.running, "started": self.started and self.started.isoformat(timespec="seconds"),
                "last_ok": self.last_ok and self.last_ok.isoformat(timespec="seconds"), "last_error": self.last_error,
                "progress": self.progress}


def run_daily(jobs: Jobs) -> None:
    """Forever: start a sync once a day, at sync.daily_time in the configured time zone."""
    last_day: date | None = None
    while True:
        try:
            s = load_settings()
            now = datetime.now(ZoneInfo(s.get("timezone") or "UTC"))
            hh, mm = (int(x) for x in str((s.get("sync") or {}).get("daily_time") or "06:30").split(":"))
            if last_day != now.date() and (now.hour, now.minute) >= (hh, mm) and garmin_key_present():
                if jobs.start("sync"):
                    last_day = now.date()
        except Exception:
            log.exception("scheduler tick failed")
        time.sleep(60)
