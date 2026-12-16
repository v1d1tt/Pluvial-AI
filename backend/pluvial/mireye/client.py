"""Thin REST client for Mireye's fetch/quote/batch endpoints.

Every fetch reserves its locations in the monthly LookupLedger before the
request is sent (see pluvial.mireye.lookups). That check lives here, in the
one class that sends fetches, so no caller (address run, chat, region
search, bulk profiler, reprofile) can skip it.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from pluvial.mireye.lookups import LookupLedger

BASE_URL = "https://api.mireye.com"
BATCH_MAX_LOCATIONS = 25
RATE_LIMIT_PER_MINUTE = 20  # Free-plan ceiling
FREE_LOOKUPS_EXHAUSTED = "free_lookups_exhausted"


class MireyeError(RuntimeError):
    pass


class FreeLookupsExhausted(MireyeError):
    """Mireye refused: this month's free lookups are used up."""

    def __init__(self) -> None:
        super().__init__(
            "Mireye refused the fetch: this month's free lookups are used up "
            f"({FREE_LOOKUPS_EXHAUSTED}). They reset on the 1st (UTC)."
        )


@dataclass
class MireyeAccount:
    label: str
    api_key: str


class MireyeClient:
    """One client per Mireye account. `ledger` defaults to the Postgres
    ledger from DATABASE_URL; tests pass their own."""

    def __init__(
        self, account: MireyeAccount, base_url: str = BASE_URL, timeout: float = 30.0,
        ledger: LookupLedger | None = None,
    ):
        self.account = account
        self.ledger = ledger if ledger is not None else LookupLedger()
        self._client = httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {account.api_key}"},
            timeout=timeout,
        )
        self._request_timestamps: list[float] = []

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "MireyeClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _respect_rate_limit(self) -> None:
        now = time.monotonic()
        self._request_timestamps = [t for t in self._request_timestamps if now - t < 60]
        if len(self._request_timestamps) >= RATE_LIMIT_PER_MINUTE:
            sleep_for = 60 - (now - self._request_timestamps[0]) + 0.1
            time.sleep(max(sleep_for, 0))
        self._request_timestamps.append(time.monotonic())

    def _post(self, path: str, json_body: dict[str, Any], headers: dict[str, str] | None = None) -> dict[str, Any]:
        max_attempts = 30
        for attempt in range(max_attempts):
            self._respect_rate_limit()
            try:
                r = self._client.post(path, json=json_body, headers=headers)
            except httpx.TransportError as e:
                # TransportError, not just TimeoutException. Batch fetches are
                # computed asynchronously and a large chunk can be polled for
                # several minutes, which is long enough for a connection to be
                # dropped mid-flight — an SSL EOF killed a live regional
                # search after it had already scored a full level. Every
                # transport failure here is on a request that is safe to
                # repeat: fetches carry an idempotency key and quotes are free.
                print(
                    f"[mireye] {type(e).__name__} on {path} "
                    f"(attempt {attempt + 1}/{max_attempts}), retrying: {e}",
                    flush=True,
                )
                time.sleep(5)
                continue
            if r.status_code >= 400 and FREE_LOOKUPS_EXHAUSTED in r.text:
                raise FreeLookupsExhausted()
            if r.status_code == 422:
                raise MireyeError(f"validation error on {path}: {r.text}")
            if r.status_code == 429:
                retry_after = float(r.headers.get("retry-after", 5))
                print(f"[mireye] 429 on {path} (attempt {attempt + 1}/{max_attempts}), sleeping {retry_after}s", flush=True)
                time.sleep(retry_after)
                continue
            if r.status_code == 409 and "still being computed" in r.text:
                print(f"[mireye] batch still computing on {path} (attempt {attempt + 1}/{max_attempts})", flush=True)
                time.sleep(10)
                continue
            if r.status_code >= 500:
                print(f"[mireye] {r.status_code} on {path} (attempt {attempt + 1}/{max_attempts}), retrying", flush=True)
                time.sleep(10)
                continue
            r.raise_for_status()
            return r.json()
        raise MireyeError(f"still not resolved on {path} after {max_attempts} retries")

    def quote(self, fields: list[str], locations: int = 1) -> dict[str, Any]:
        return self._post("/v1/fetch/quote", {"fields": fields, "locations": locations})

    def fetch_one(self, fields: list[str], lat: float, lng: float, purpose: str = "fetch") -> dict[str, Any]:
        self.ledger.reserve(1, purpose)
        return self._post("/v1/fetch", {"fields": fields, "lat": lat, "lng": lng})

    def fetch_batch(
        self, fields: list[str], locations: list[tuple[float, float]], idempotency_key: str | None = None,
        purpose: str = "fetch",
    ) -> dict[str, Any]:
        if len(locations) > BATCH_MAX_LOCATIONS:
            raise ValueError(f"batch max is {BATCH_MAX_LOCATIONS} locations, got {len(locations)}")
        self.ledger.reserve(len(locations), purpose)
        body = {
            "fields": fields,
            "locations": [{"lat": lat, "lng": lng} for lat, lng in locations],
        }
        headers = {"Idempotency-Key": idempotency_key or str(uuid.uuid4())}
        return self._post("/v1/fetch/batch", body, headers=headers)


def chunk_locations(
    locations: list[tuple[int, float, float]], size: int = BATCH_MAX_LOCATIONS
) -> list[list[tuple[int, float, float]]]:
    """locations: list of (segment_id, lat, lng). Splits into <=size chunks."""
    return [locations[i : i + size] for i in range(0, len(locations), size)]
