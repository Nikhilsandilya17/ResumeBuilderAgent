"""Retry policies (tenacity). Only transient failures are retried; ``ToolError`` never is."""

from __future__ import annotations

import errno
import logging
import ssl
from collections.abc import Awaitable, Callable
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from typing import TypeVar

import httpx
from tenacity import (
    AsyncRetrying,
    RetryCallState,
    RetryError,
    Retrying,
    retry_if_exception,
    stop_after_attempt,
    stop_before_delay,
    wait_exponential_jitter,
    wait_fixed,
)

from .config import RETRY_BUDGET_SECONDS, RETRY_INITIAL_WAIT, RETRY_MAX_WAIT, get_settings

logger = logging.getLogger(__name__)
T = TypeVar("T")

RETRYABLE_STATUS = frozenset({429, 502, 503, 504})
_TRANSIENT_ERRNOS = frozenset({errno.EAGAIN, errno.EWOULDBLOCK, errno.EBUSY, errno.EINTR, errno.ETIMEDOUT, errno.EIO})


class TransientHTTPError(Exception):
    """A response status worth retrying (429/502/503/504)."""

    def __init__(self, status: int, retry_after: float | None = None) -> None:
        super().__init__(f"HTTP {status}")
        self.status = status
        self.retry_after = retry_after


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


_backoff = wait_exponential_jitter(initial=RETRY_INITIAL_WAIT, max=RETRY_MAX_WAIT, jitter=RETRY_INITIAL_WAIT / 2)


def _http_wait(state: RetryCallState) -> float:
    exc = state.outcome.exception() if state.outcome else None
    if isinstance(exc, TransientHTTPError) and exc.retry_after is not None:
        return min(exc.retry_after, RETRY_MAX_WAIT)
    return _backoff(state)


def _log_retry(label: str, max_attempts: int) -> Callable[[RetryCallState], None]:
    def before_sleep(state: RetryCallState) -> None:
        exc = state.outcome.exception() if state.outcome else None
        wait = state.next_action.sleep if state.next_action else 0
        logger.warning(
            "%s: attempt %d/%d failed (%s); retrying in %.2fs",
            label, state.attempt_number, max_attempts, exc.__class__.__name__ + f": {exc}", wait,
        )

    return before_sleep


HTTP_RETRYABLE_EXCEPTIONS = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError, TransientHTTPError)


def is_tls_error(exc: BaseException) -> bool:
    """TLS/certificate failures surface as httpx.ConnectError but are not transient."""
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, ssl.SSLError) or "CERTIFICATE_VERIFY_FAILED" in str(seen):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


def _is_retryable_http(exc: BaseException) -> bool:
    return isinstance(exc, HTTP_RETRYABLE_EXCEPTIONS) and not is_tls_error(exc)


class RetriesExhausted(Exception):
    def __init__(self, last_exception: BaseException, attempts: int) -> None:
        super().__init__(str(last_exception))
        self.last_exception = last_exception
        self.attempts = attempts


async def run_http_with_retry(label: str, fn: Callable[[], Awaitable[T]]) -> tuple[T, int]:
    """Run ``fn`` with HTTP retry policy. Returns (result, attempts).

    Raises ``RetriesExhausted`` when transient failures persist; any other exception propagates
    immediately (no retry).
    """
    max_attempts = get_settings().max_retries
    retrying = AsyncRetrying(
        stop=stop_after_attempt(max_attempts) | stop_before_delay(RETRY_BUDGET_SECONDS),
        wait=_http_wait,
        retry=retry_if_exception(_is_retryable_http),
        before_sleep=_log_retry(label, max_attempts),
        reraise=False,
    )
    try:
        async for attempt in retrying:
            with attempt:
                result = await fn()
            outcome = attempt.retry_state.outcome
            if outcome is not None and not outcome.failed:
                return result, attempt.retry_state.attempt_number
    except RetryError as err:
        last = err.last_attempt
        raise RetriesExhausted(last.exception(), last.attempt_number) from None  # type: ignore[arg-type]
    raise AssertionError("unreachable")


def _is_transient_oserror(exc: BaseException) -> bool:
    return isinstance(exc, OSError) and exc.errno in _TRANSIENT_ERRNOS


def run_os_with_retry(label: str, fn: Callable[[], T]) -> tuple[T, int]:
    """Run a filesystem operation, retrying once on transient OSErrors. Returns (result, attempts)."""
    retrying = Retrying(
        stop=stop_after_attempt(2),
        wait=wait_fixed(0.2),
        retry=retry_if_exception(_is_transient_oserror),
        before_sleep=_log_retry(label, 2),
        reraise=False,
    )
    try:
        for attempt in retrying:
            with attempt:
                result = fn()
            outcome = attempt.retry_state.outcome
            if outcome is not None and not outcome.failed:
                return result, attempt.retry_state.attempt_number
    except RetryError as err:
        last = err.last_attempt
        raise RetriesExhausted(last.exception(), last.attempt_number) from None  # type: ignore[arg-type]
    raise AssertionError("unreachable")
