"""Deadlines, bounded reads and safe diagnostics for Lakehouse Job requests."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, wait
from contextlib import contextmanager, suppress
from contextvars import ContextVar, copy_context
from copy import copy
from dataclasses import dataclass, field
from functools import partial
import re
from threading import TIMEOUT_MAX, Thread
import time
from typing import TypeVar

import httpx

from datalens_sdk._lakehouse_job._deadline import remaining
from datalens_sdk.errors import translate_invalid_response_error
from datalens_sdk.http import HTTPConnection

_T = TypeVar("_T")
_job_credentials: ContextVar[set[str] | None] = ContextVar("job_credentials", default=None)


@contextmanager
def job_credential_scope() -> Iterator[None]:
    # The HTTP workers inherit this submission's set through copy_context().
    credentials: set[str] = set()
    previous = _job_credentials.set(credentials)
    try:
        yield
    finally:
        _job_credentials.reset(previous)
        credentials.clear()


def send_with_deadline(
    connection: HTTPConnection,
    request: httpx.Request,
    deadline: float,
) -> httpx.Response:
    # Borrow the session's pool, cookies and auth. Only the hook lists are
    # private to this send, so the final deadline check always runs last.
    session = copy(connection.client)
    hooks = connection.client.event_hooks
    session.event_hooks = {
        "request": [*hooks["request"], partial(_before_send, deadline)],
        "response": hooks["response"],
    }
    try:
        return connection.send_stream(session, request, deadline)
    finally:
        # A custom transport may set Authorization after the request hooks.
        _remember_credential(request)


def _before_send(deadline: float, request: httpx.Request) -> None:
    seconds = remaining(deadline)
    _remember_credential(request)
    limits = request.extensions.setdefault("timeout", httpx.Timeout(seconds).as_dict())
    for phase, value in limits.items():
        limits[phase] = seconds if value is None else min(seconds, value)


def _remember_credential(request: httpx.Request) -> None:
    credentials = _job_credentials.get()
    if credentials is not None and (credential := _credential(request)):
        credentials.add(credential)


def _credential(request: httpx.Request) -> str:
    authorization: str = request.headers.get("authorization", "")
    return authorization.split(" ", 1)[-1].strip()


def run_until(deadline: float, action: Callable[[], _T]) -> _T:
    """Bound blocking auth and I/O even when a transport ignores its per-phase timeout."""
    result = _start(deadline, action)
    while not result.done():
        wait([result], timeout=min(TIMEOUT_MAX, remaining(deadline)))
    remaining(deadline)
    return result.result()


def _start(
    deadline: float | None,
    action: Callable[[], _T],
    *,
    cleanup: Callable[[], None] | None = None,
) -> Future[_T]:
    result: Future[_T] = Future()

    def run() -> None:
        try:
            if deadline is not None:
                remaining(deadline)
            result.set_result(action())
        except BaseException as exc:
            result.set_exception(exc)
        finally:
            if cleanup is not None:
                cleanup()

    Thread(target=copy_context().run, args=(run,), daemon=True).start()
    return result


def close_response(response: httpx.Response) -> None:
    # Cleanup must not replace the HTTP status or an earlier read error.
    with suppress(httpx.TransportError, OSError):
        response.close()


@dataclass
class _ResponseProgress:
    # Headers wake the caller even when the stream never yields its first byte.
    headers: Future[httpx.Response] = field(default_factory=Future)
    expires: float = float("inf")
    extend_on_progress: bool = False

    def close(self) -> None:
        if self.headers.done():
            close_response(self.headers.result())

    def close_in_background(self) -> None:
        # Some transports block in close() until the stalled read finishes.
        if self.headers.done():
            _start(None, self.close)


@dataclass(frozen=True)
class ResponseLimits:
    deadline: float
    upload_challenge_max_bytes: int | None = None
    error_idle_timeout: float = 1.0

    def receive(
        self,
        send: Callable[[], httpx.Response],
        operation: str,
    ) -> httpx.Response:
        progress = _ResponseProgress()
        result = _start(self.deadline, lambda: self._read(send(), operation, progress), cleanup=progress.close)
        while True:
            timeout = min(TIMEOUT_MAX, self.deadline - time.monotonic())
            if result.done():
                return result.result()
            if timeout <= 0:
                progress.close_in_background()
                raise TimeoutError("Lakehouse Job deadline exceeded")
            if not progress.headers.done():
                wait([result, progress.headers], timeout=timeout, return_when=FIRST_COMPLETED)
            elif not self._wait_for_body(result, progress, timeout):
                progress.close_in_background()
                return self._response(progress.headers.result(), None, operation)

    def _read(
        self,
        response: httpx.Response,
        operation: str,
        progress: _ResponseProgress,
    ) -> httpx.Response:
        data = self._body(response, progress)
        # Publish a timely response before the worker releases the connection.
        remaining(self.deadline)
        return self._response(response, data, operation)

    def _body(
        self,
        response: httpx.Response,
        progress: _ResponseProgress,
    ) -> bytes | None:
        try:
            limit = self._body_limit(response, progress)
        finally:
            progress.headers.set_result(response)
        # If the caller timed out before headers arrived, never enter a blocking read.
        remaining(self.deadline)
        try:
            return self._collect(response, limit, progress)
        except (httpx.HTTPError, OSError):
            if response.is_success:
                raise
            # A missing error body must not turn a known 400 into a retry.
            remaining(self.deadline)
            return None

    def _body_limit(
        self,
        response: httpx.Response,
        progress: _ResponseProgress,
    ) -> int:
        if response.is_success:
            return 64 << 20
        response.request.extensions["timeout"]["read"] = min(self.error_idle_timeout, remaining(self.deadline))
        progress.expires = time.monotonic() + self.error_idle_timeout
        if response.status_code == 400 and self.upload_challenge_max_bytes is not None:
            progress.extend_on_progress = True
            return self.upload_challenge_max_bytes
        return 64 << 10

    def _collect(
        self,
        response: httpx.Response,
        limit: int,
        progress: _ResponseProgress,
    ) -> bytes | None:
        if _exceeds_limit(response, limit):
            return None
        data = bytearray()
        for chunk in _response_chunks(response):
            remaining(self.deadline)
            if len(data) + len(chunk) > limit or time.monotonic() >= progress.expires:
                return None
            if chunk:
                data.extend(chunk)
                # Only Create 400 can carry a large upload challenge. All other
                # errors have a fixed read budget so a slow 503 cannot starve retries.
                if progress.extend_on_progress:
                    progress.expires = time.monotonic() + self.error_idle_timeout
        return None if time.monotonic() >= progress.expires else bytes(data)

    @staticmethod
    def _response(
        response: httpx.Response,
        data: bytes | None,
        operation: str,
    ) -> httpx.Response:
        headers = _clean_headers(response)
        if data is None and response.is_success:
            raise translate_invalid_response_error(
                operation=operation,
                reason="response exceeds size limit",
                request_url=str(response.request.url),
                request_id=headers.get("x-request-id"),
                response_status_code=response.status_code,
            )
        return httpx.Response(response.status_code, headers=headers, content=data or b"", request=response.request)

    @staticmethod
    def _wait_for_body(
        result: Future[httpx.Response],
        progress: _ResponseProgress,
        timeout: float,
    ) -> bool:
        idle = progress.expires - time.monotonic()
        if idle <= 0:
            return False
        wait([result], timeout=min(timeout, idle))
        return True


def _exceeds_limit(response: httpx.Response, limit: int) -> bool:
    length = response.headers.get("content-length")
    if not length:
        return False
    return not length.isascii() or not length.isdecimal() or len(length) > 20 or int(length) > limit


def _response_chunks(response: httpx.Response) -> Iterator[bytes]:
    if response.is_stream_consumed or not isinstance(response.stream, httpx.SyncByteStream):
        return response.iter_bytes()
    # HTTPX closes its stream at EOF, before the decoder flushes. Give the
    # decoder a borrowed iterator so only the worker closes the real response.
    reader = httpx.Response(
        response.status_code,
        headers=response.headers,
        content=iter(response.stream),
        request=response.request,
    )
    return reader.iter_bytes()


def _clean_headers(response: httpx.Response) -> httpx.Headers:
    headers = httpx.Headers(response.headers)
    for key in ("content-encoding", "content-length", "transfer-encoding"):
        headers.pop(key, None)
    if "x-request-id" in headers and not safe_id(response, headers["x-request-id"]):
        del headers["x-request-id"]
    return headers


def safe_id(response: httpx.Response, value: object) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._:/-]{1,128}", value) and _safe(response, value):
        return value
    return None


def _safe(response: httpx.Response, value: str) -> bool:
    credentials = _job_credentials.get()
    if credentials is None:
        credentials = {_credential(response.request)}
    if any(credential and credential in value for credential in credentials):
        return False
    return not re.search(r"://|x-amz-|(?:signature|token)=|\b(?:bearer|oauth)\s", value, re.IGNORECASE)


def safe_message(response: httpx.Response, value: object) -> str:
    if isinstance(value, str):
        message = " ".join(value.split())
        if message and message.isprintable() and _safe(response, message):
            return message[:512] + ("…" if len(message) > 512 else "")
    return ""
