"""The demo's FIT writer must produce files the real reader understands."""

import random
from datetime import datetime

import pytest

from stridewise import demo, metrics

pytest.importorskip("fitdecode")


def test_fit_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(metrics, "FIT_DIR", tmp_path)
    stream = demo._stream([(600, 330.0), (300, 270.0)], drift=0.03, r=random.Random(1), vdot=45)
    demo._write_fit(tmp_path / "7.zip", 7, datetime(2026, 5, 1, 7, 0), stream)
    s = metrics.fit_stream("7")
    assert s is not None and len(s) == len(stream)
    assert s["hr"].iloc[-1] == stream[-1][2]
    assert s["speed"].iloc[0] == pytest.approx(stream[0][0], abs=0.001)
    assert s["dist"].iloc[-1] == pytest.approx(stream[-1][1], abs=0.01)
    assert (s["dt"].iloc[1:] == demo.STEP).all()


def test_fastest_split():
    stream = [(4.0, 4.0 * demo.STEP * (k + 1), 150) for k in range(400)]  # steady 4 m/s
    assert demo._fastest(stream, 1000) == pytest.approx(250, abs=demo.STEP)
