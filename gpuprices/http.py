"""Polite HTTP client: conditional requests, Retry-After, exponential backoff.

Uses only the standard library so the fetcher has no install step.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

USER_AGENT = "gpu-price-terminal/0.1 (personal, non-commercial; low-frequency)"
TIMEOUT_S = 30


class RateLimited(Exception):
    def __init__(self, retry_after_s: float | None):
        super().__init__(f"rate limited (retry after {retry_after_s}s)")
        self.retry_after_s = retry_after_s


class NotModified(Exception):
    """Server says the content hasn't changed since our cached copy."""


@dataclass
class Response:
    status: int
    body: bytes
    etag: str | None
    last_modified: str | None

    def json(self):
        return json.loads(self.body)

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


def _retry_after(headers) -> float | None:
    val = headers.get("Retry-After") if headers else None
    if not val:
        return None
    try:
        return float(val)
    except ValueError:
        return None  # HTTP-date form; caller falls back to its own backoff


def request(
    url: str,
    *,
    method: str = "GET",
    headers: dict | None = None,
    body: dict | None = None,
    etag: str | None = None,
    last_modified: str | None = None,
) -> Response:
    """One request. Never retries by itself: the scheduler owns retry timing."""
    h = {"User-Agent": USER_AGENT, "Accept": "application/json, text/html;q=0.9"}
    if headers:
        h.update(headers)
    if etag:
        h["If-None-Match"] = etag
    if last_modified:
        h["If-Modified-Since"] = last_modified
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return Response(r.status, r.read(), r.headers.get("ETag"), r.headers.get("Last-Modified"))
    except urllib.error.HTTPError as e:
        if e.code == 304:
            raise NotModified() from None
        if e.code in (429, 503):
            raise RateLimited(_retry_after(e.headers)) from None
        raise


def backoff_seconds(fail_count: int, retry_after: float | None = None) -> float:
    """1, 2, 4, 8 ... minutes, capped at 1 hour; honor Retry-After if larger."""
    base = min(60 * (2 ** max(fail_count - 1, 0)), 3600)
    return max(base, retry_after or 0)


def sleep_jitter(seconds: float) -> None:
    time.sleep(seconds)
