#!/usr/bin/env python3
"""Shared handling of YouTube API limits and temporary errors."""

import time
from typing import Any

from google.auth.exceptions import TransportError
from googleapiclient.errors import HttpError
from httplib2 import HttpLib2Error

# YouTube refused further searches after about 100 within 35 seconds, so callers
# send at most one search per second.
SEARCH_INTERVAL_SECONDS = 1.0
RATE_LIMIT_WAIT_SECONDS = 65
RATE_LIMIT_RETRIES = 2
TEMPORARY_ERROR_RETRIES = 3

QUOTA_REASONS = ("quotaExceeded", "rateLimitExceeded", "RateLimitExceeded", "dailyLimitExceeded")
# OSError covers timeouts and lost connections.
NETWORK_ERRORS = (OSError, HttpLib2Error, TransportError)


def is_quota_error(exc: Exception) -> bool:
    """Return True if YouTube refused a request because a quota or rate limit was reached."""
    return (
        isinstance(exc, HttpError)
        and exc.resp.status in (403, 429)
        and any(reason in str(exc) for reason in QUOTA_REASONS)
    )


def is_temporary_error(exc: Exception) -> bool:
    """Return True for network problems and errors on YouTube's side."""
    if isinstance(exc, HttpError):
        return exc.resp.status >= 500
    return isinstance(exc, NETWORK_ERRORS)


def execute_request(
    request, logger=None, retry_temporary: bool = True, interval_seconds: float = 0
) -> dict[str, Any]:
    """Run a YouTube API request, waiting and retrying where that can help.

    A per-minute limit is waited out; a used-up daily quota is raised at once. Pass
    retry_temporary=False for requests that must not run twice: after a lost
    connection, YouTube may already have carried out the first one.
    interval_seconds is waited before every attempt.
    """
    rate_limited = failed = 0
    while True:
        if interval_seconds > 0:
            time.sleep(interval_seconds)
        try:
            return request.execute()
        except (HttpError, *NETWORK_ERRORS) as exc:
            if is_quota_error(exc) and "per minute" in str(exc):
                if rate_limited == RATE_LIMIT_RETRIES:
                    raise
                rate_limited += 1
                wait, problem = RATE_LIMIT_WAIT_SECONDS, "Too many requests per minute"
            elif retry_temporary and is_temporary_error(exc):
                if failed == TEMPORARY_ERROR_RETRIES:
                    raise
                failed += 1
                wait, problem = 2**failed, f"Temporary YouTube or network error ({describe_error(exc)})"
            else:
                raise
        if logger:
            logger.warning("%s; trying again in %d seconds.", problem, wait)
        time.sleep(wait)


def describe_error(exc: Exception) -> str:
    """Return a short description without the request URL, which contains the API key."""
    if isinstance(exc, HttpError):
        details = exc.error_details
        reason = details[0].get("reason", "") if isinstance(details, list) and details else ""
        return f"HTTP {exc.resp.status} {reason or exc.reason}".strip()
    return f"{type(exc).__name__}: {exc}"
