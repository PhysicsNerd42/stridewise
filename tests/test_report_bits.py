"""Snapshot diffs, projection, and an end-to-end build on demo data."""

import pandas as pd
import pytest

from stridewise import training
from stridewise.report import diff_snapshots


def test_diff_only_meaningful_changes():
    prev = {"status": "healthy", "readiness": 60, "hrv7": 45.0, "weight": 187.1, "rhr": 58.0}
    now = {"status": "watch", "readiness": 62, "hrv7": 49.0, "weight": 186.5, "rhr": 61.0}
    d = {label: (a, b, direction) for label, a, b, direction in diff_snapshots(prev, now)}
    assert "Readiness" not in d                     # +2 is noise
    assert d["Health"][:2] == ("healthy", "watch")
    assert d["HRV 7-day"][2] == "up"                # higher HRV is good
    assert d["Weight trend"][2] == "up"             # losing weight is good (the goal)
    assert d["Resting HR"][2] == "down"             # higher RHR is bad


def test_projection_anchors_to_last_race():
    runs = pd.DataFrame({"date": pd.to_datetime(["2026-09-01", "2026-10-01"]), "vdot_race": [None, 40.0],
                         "distance_km": [8.0, 10.0], "name": ["easy", "10K"]})
    trend = pd.DataFrame({"smooth": [44.0, 45.0, 46.0]},
                         index=pd.to_datetime(["2026-10-04", "2026-10-25", "2026-11-08"]))
    p = training.projection(runs, trend, pd.Timestamp("2026-11-10"))
    assert p["race_vdot"] == 40.0
    assert p["vdot"] == pytest.approx(42.0)  # trend +2 since the race week, offset -4
    assert p["change"] == pytest.approx(2.0)


def test_full_build_on_demo_data(tmp_path):
    """End to end: build the report and static site from demo data, in a fresh process with its own data folder."""
    import os
    import subprocess
    import sys

    env = {**os.environ, "STRIDEWISE_DATA_DIR": str(tmp_path / "data")}
    subprocess.run([sys.executable, "-m", "stridewise", "demo", "--site", str(tmp_path / "site")],
                   env=env, check=True, capture_output=True, timeout=600)
    for page in (tmp_path / "data" / "reports" / "latest.html", tmp_path / "site" / "index.html"):
        html = page.read_text(encoding="utf-8")
        assert "Plan vs actual" in html and "Data confidence" in html
        assert ">nan<" not in html and ">None<" not in html
