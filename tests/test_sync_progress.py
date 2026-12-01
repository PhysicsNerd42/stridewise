"""A first sync reports every step, in order, with counts the web page can show as a percentage."""

from datetime import date, timedelta

from stridewise import sync
from stridewise.jobs import Jobs
from stridewise.store import Store


class FakeApi:
    calls = 0

    def call(self, method, *args, **kw):
        self.calls += 1
        if method == "get_daily_summaries":
            _start, end = args
            return {"data": [{"calendarDate": end.isoformat()}]} if end > date.today() - timedelta(days=60) else {}
        if method == "search_activities":
            return [{"activityId": 1, "startTimeLocal": date.today().isoformat() + " 07:00:00",
                     "activityType": {"typeKey": "running"}}] if kw.get("start") == 0 else []
        if method == "download_activity":
            return b"zip"
        return {}


def test_first_sync_reports_each_step(tmp_path, monkeypatch):
    monkeypatch.setattr(sync, "FIT_DIR", tmp_path)
    monkeypatch.setattr(sync, "ensure_dirs", lambda: None)
    seen = []
    with Store(tmp_path / "t.db") as store:
        sync.Syncer({}, store, FakeApi(), seen.append).run()
    assert [p["step"] for p in seen] == sorted(p["step"] for p in seen)  # never goes backwards
    assert {p["step"] for p in seen} == set(range(1, len(sync.STEPS) + 1))
    for p in seen:
        assert p["label"] == sync.STEPS[p["step"] - 1]
        assert not p["total"] or 0 <= p["done"] < p["total"]
    days = [p for p in seen if p["step"] == 4]
    assert days[-1]["done"] == days[-1]["total"] - 1  # the last update is the last day


def test_jobs_expose_progress_while_running():
    import threading

    go = threading.Event()

    def work(kind, progress):
        progress({"label": "Daily health summaries", "step": 3, "steps": 7, "done": 5, "total": 10})
        go.wait(5)

    jobs = Jobs(work)
    jobs.start("sync")
    for _ in range(100):
        if jobs.status()["progress"]:
            break
        threading.Event().wait(0.01)
    assert jobs.status()["progress"]["done"] == 5
    go.set()
    jobs.wait()
    assert jobs.status()["progress"] is None
