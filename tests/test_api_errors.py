"""Garmin outages: token requests are retried, and the web page gets a short message."""

from types import SimpleNamespace

import pytest
import requests
from garmin_personal_api.errors import HttpError

from stridewise import api
from stridewise.jobs import Jobs


def http_error(status, body="<!DOCTYPE html> <html>Gateway time-out</html>"):
    return HttpError(status_code=status, method="POST", url="https://garmin.test/token", response_text=body)


@pytest.fixture
def make_api(monkeypatch):
    """Build an Api whose token service gives the listed results in turn."""
    sleeps = []

    def make(*results):
        left = list(results)

        class Auth:
            def __init__(self, **kw):
                pass

            def obtain_token(self, key, force_refresh=False):
                r = left.pop(0)
                if isinstance(r, Exception):
                    raise r
                return SimpleNamespace(access_token=r)

        monkeypatch.setattr(api, "PersonalApiAuthenticator", Auth)
        return api.Api()

    monkeypatch.setattr(api, "api_key", lambda: "key")
    monkeypatch.setattr(api, "GarminPersonalApiClient", lambda token: SimpleNamespace(token=token))
    monkeypatch.setattr(api.time, "sleep", sleeps.append)
    return make, sleeps


def test_token_retries_through_an_outage(make_api):
    make, sleeps = make_api
    a = make(http_error(504), http_error(429), requests.ConnectionError(), "tok")
    assert a.client.token == "tok"
    assert sleeps == [5, 10, 20]


def test_token_gives_up_after_five_tries(make_api):
    make, sleeps = make_api
    with pytest.raises(HttpError):
        make(*[http_error(504)] * 5)
    assert len(sleeps) == 4


def test_rejected_key_is_not_retried(make_api):
    make, sleeps = make_api
    with pytest.raises(HttpError):
        make(http_error(401))
    assert sleeps == []


@pytest.mark.parametrize("error, shown", [
    (http_error(504), "Sync failed: Garmin is unavailable (HTTP 504)"),
    (http_error(401, "bad key"), "Sync failed: Garmin rejected the request (HTTP 401)"),
    (RuntimeError("no key"), "Sync failed: no key"),
])
def test_job_error_is_short(error, shown):
    def work(kind, progress):
        raise error

    jobs = Jobs(work)
    jobs.start("sync")
    jobs.wait()
    assert jobs.status()["last_error"] == shown
