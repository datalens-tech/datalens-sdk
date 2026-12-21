"""Deadlines, bounded reads and safe diagnostics for Lakehouse Job requests."""

from __future__ import annotations

from collections.abc import Callable, Generator
from concurrent.futures import FIRST_COMPLETED, Future, wait
from contextvars import copy_context
from dataclasses import dataclass, field
import re
from threading import TIMEOUT_MAX, Thread
import time
from typing import TypeVar

import httpx

from datalens_sdk.errors import translate_invalid_response_error

_T = TypeVar("_T")


def remaining(deadline: float) -> float:
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError("Request deadline exceeded")
    return seconds


def run_until(deadline: float, action: Callable[[], _T]) -> _T:
    """Bound blocking auth and I/O even when a transport ignores its per-phase timeout."""
    result = _start(deadline, action)
    while not result.done():
        wait([result], timeout=min(TIMEOUT_MAX, remaining(deadline)))
    remaining(deadline)
    return result.result()


def _start(deadline: float, action: Callable[[], _T]) -> Future[_T]:
    result: Future[_T] = Future()

    def run() -> None:
        try:
            remaining(deadline)
            result.set_result(action())
        except BaseException as exc:
            result.set_exception(exc)

    Thread(target=copy_context().run, args=(run,), daemon=True).start()
    return result


class DeadlineAuth(httpx.Auth):
    """Apply the remaining Job budget after auth without modifying shared HTTPX hooks."""

    def __init__(
        self,
        auth: httpx.Auth | None,
        deadline: float,
    ) -> None:
        self._auth = auth or httpx.Auth()
        self._deadline = deadline

    def sync_auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
        flow = self._auth.sync_auth_flow(request)
        try:
            outgoing = next(flow)
            while True:
                seconds = remaining(self._deadline)
                limits = outgoing.extensions.setdefault("timeout", httpx.Timeout(seconds).as_dict())
                for phase, value in limits.items():
                    limits[phase] = seconds if value is None else min(seconds, value)
                response = yield outgoing
                outgoing = flow.send(response)
        except StopIteration:
            return
        finally:
            flow.close()


@dataclass
class _ErrorBody:
    # Headers wake the caller even when the stream never yields its first byte.
    headers: Future[httpx.Response] = field(default_factory=Future)
    expires: float = float("inf")


@dataclass(frozen=True)
class ResponseLimits:
    deadline: float
    max_bad_request_bytes: int = 64 << 10
    error_idle_timeout: float = 1.0

    def receive(
        self,
        send: Callable[[], httpx.Response],
        operation: str,
    ) -> httpx.Response:
        progress = _ErrorBody()
        result = _start(self.deadline, lambda: self._read(send(), operation, progress))
        while not result.done():
            timeout = min(TIMEOUT_MAX, remaining(self.deadline))
            if not progress.headers.done():
                wait([result, progress.headers], timeout=timeout, return_when=FIRST_COMPLETED)
                continue
            idle = progress.expires - time.monotonic()
            if idle <= 0:
                response = progress.headers.result()
                response.close()
                return self._response(response, None, operation)
            wait([result], timeout=min(timeout, idle))
        remaining(self.deadline)
        return result.result()

    def _read(
        self,
        response: httpx.Response,
        operation: str,
        progress: _ErrorBody,
    ) -> httpx.Response:
        try:
            data = self._body(response, progress)
        finally:
            response.close()
        return self._response(response, data, operation)

    @staticmethod
    def _response(
        response: httpx.Response,
        data: bytes | None,
        operation: str,
    ) -> httpx.Response:
        headers = httpx.Headers(response.headers)
        for key in ("content-encoding", "content-length", "transfer-encoding"):
            headers.pop(key, None)
        if "x-request-id" in headers and not safe_id(response, headers["x-request-id"]):
            del headers["x-request-id"]
        if data is None and response.is_success:
            raise translate_invalid_response_error(
                operation=operation,
                reason="response exceeds size limit",
                request_url=str(response.request.url),
                request_id=headers.get("x-request-id"),
                response_status_code=response.status_code,
            )
        return httpx.Response(response.status_code, headers=headers, content=data or b"", request=response.request)

    def _body(
        self,
        response: httpx.Response,
        progress: _ErrorBody,
    ) -> bytes | None:
        if response.is_success:
            return self._collect(response, 64 << 20, progress)
        # Once the status is known, a missing error body must not turn a 400 into a retry.
        limit = self.max_bad_request_bytes if response.status_code == 400 else 64 << 10
        response.request.extensions["timeout"]["read"] = min(self.error_idle_timeout, remaining(self.deadline))
        progress.expires = time.monotonic() + self.error_idle_timeout
        progress.headers.set_result(response)
        try:
            return self._collect(response, limit, progress)
        except (httpx.HTTPError, OSError):
            remaining(self.deadline)
            return None

    def _collect(
        self,
        response: httpx.Response,
        limit: int,
        progress: _ErrorBody,
    ) -> bytes | None:
        length = response.headers.get("content-length")
        if length and (not length.isascii() or not length.isdecimal() or len(length) > 20 or int(length) > limit):
            return None
        data = bytearray()
        for chunk in response.iter_bytes():
            remaining(self.deadline)
            if len(data) + len(chunk) > limit or time.monotonic() >= progress.expires:
                return None
            if chunk:
                data.extend(chunk)
                if not response.is_success:
                    progress.expires = time.monotonic() + self.error_idle_timeout
        return None if time.monotonic() >= progress.expires else bytes(data)


def safe_id(response: httpx.Response, value: object) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._:/-]{1,128}", value) and _safe(response, value):
        return value
    return None


def _safe(response: httpx.Response, value: str) -> bool:
    auth = response.request.headers.get("authorization", "")
    credential = auth.split(" ", 1)[-1]
    return not (credential and credential in value) and not re.search(
        r"://|x-amz-|(?:signature|token)=|\b(?:bearer|oauth)\s", value, re.IGNORECASE
    )


def safe_message(response: httpx.Response, value: object) -> str:
    if isinstance(value, str):
        message = " ".join(value.split())
        if message and message.isprintable() and _safe(response, message):
            return message[:512] + ("…" if len(message) > 512 else "")
    return "Request failed"
