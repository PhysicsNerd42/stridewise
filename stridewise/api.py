"""Thin wrapper around Garmin's official client: token caching, retries, pacing."""

from __future__ import annotations

import logging
import time
from typing import Any

import requests
from garmin_personal_api import GarminPersonalApiClient, PersonalApiAuthenticator
from garmin_personal_api.errors import HttpError

from .config import TOKEN_CACHE, api_key

log = logging.getLogger("stridewise.api")


class Api:
    def __init__(self, pause_s: float = 0.25) -> None:
        self.pause_s = pause_s
        self._key = api_key()
        self._auth = PersonalApiAuthenticator(bearer_token_cache_file=TOKEN_CACHE)
        self.client = GarminPersonalApiClient(self._token())
        self.calls = 0

    def close(self) -> None:
        self.client.close()
        self._auth.close()

    def _refresh(self) -> None:
        self.client.update_bearer_token(self._token(force_refresh=True))

    def _token(self, force_refresh: bool = False) -> str:
        """Get a bearer token, retrying when Garmin's token service is busy, down or unreachable."""
        delay = 5.0
        for attempt in range(5):
            try:
                return self._auth.obtain_token(self._key, force_refresh=force_refresh).access_token
            except (HttpError, requests.ConnectionError, requests.Timeout) as e:
                status = e.status_code if isinstance(e, HttpError) else None
                if attempt == 4 or (status is not None and status != 429 and status < 500):
                    raise
                log.warning("%s getting a token; retrying in %.0fs",
                            f"HTTP {status}" if status else type(e).__name__, delay)
                time.sleep(delay)
                delay *= 2
        raise AssertionError("unreachable")

    def call(self, fn_name: str, *args: Any, **kwargs: Any) -> Any:
        """Call a client method with retry on 401 (new token), 429 and 5xx (backoff)."""
        delay = 5.0
        for attempt in range(12):
            time.sleep(self.pause_s)
            self.calls += 1
            try:
                return getattr(self.client, fn_name)(*args, **kwargs)
            except HttpError as e:
                if e.status_code == 401 and attempt == 0:
                    log.info("401: refreshing bearer token")
                    self._refresh()
                    continue
                if e.status_code == 429:
                    # Slow down for the rest of the run, not just this call.
                    self.pause_s = min(max(self.pause_s * 2, 1.0), 10.0)
                    log.warning("HTTP 429 (rate limited); waiting %.0fs, pacing now %.1fs/call",
                                delay, self.pause_s)
                    time.sleep(delay)
                    delay = min(delay * 2, 300)
                    continue
                if e.status_code >= 500 and attempt < 5:
                    log.warning("HTTP %s on %s; retrying in %.0fs", e.status_code, fn_name, delay)
                    time.sleep(delay)
                    delay = min(delay * 2, 120)
                    continue
                raise
            except (requests.ConnectionError, requests.Timeout) as e:
                log.warning("%s on %s; retrying in %.0fs", type(e).__name__, fn_name, delay)
                time.sleep(delay)
                delay = min(delay * 2, 120)
        raise RuntimeError(f"Giving up on {fn_name}{args} after repeated failures")
