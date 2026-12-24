from __future__ import annotations

from collections.abc import Callable, Generator, Mapping
from dataclasses import dataclass, field, replace
from datetime import timezone
from email.utils import parsedate_to_datetime
from http import HTTPStatus
import logging
import math
import random
import re
import ssl
import time
from typing import Literal, Protocol, cast, runtime_checkable

import httpx

from datalens_sdk.api_version import API_VERSION
from datalens_sdk.error_transformers import (
    DATALENS_ERROR_TRANSFORMER,
    ErrorTransformerProtocol,
)
from datalens_sdk.errors import (
    APIErrorContext,
    DataLensAPIError,
    DataLensTransportError,
    translate_invalid_response_error,
)
from datalens_sdk.rate_limiter import RateLimiter

LOGGER = logging.getLogger(__name__)

HTTPEventHook = Callable[[httpx.Request | httpx.Response], object]
HTTPEventHooks = Mapping[str, list[HTTPEventHook]]
ResponseAcceptancePredicate = Callable[[int, object | None], bool]

_DEFAULT_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset(
    {
        HTTPStatus.REQUEST_TIMEOUT,
        HTTPStatus.TOO_MANY_REQUESTS,
        HTTPStatus.INTERNAL_SERVER_ERROR,
        HTTPStatus.BAD_GATEWAY,
        HTTPStatus.SERVICE_UNAVAILABLE,
        HTTPStatus.GATEWAY_TIMEOUT,
        521,
    }
)
MIN_SCREENSHOT_ATTEMPT_TIMEOUT = 1.0
_SCREENSHOT_OPERATIONS = frozenset({"getChartScreenshot", "getDashScreenshot"})


def _dict_with_string_keys(value: object) -> dict[str, object]:
    if not isinstance(value, Mapping):
        return {}
    return {key: item for key, item in value.items() if isinstance(key, str)}


def _api_error_details(value: object) -> dict[str, object] | list[object] | None:
    if isinstance(value, Mapping):
        return _dict_with_string_keys(value) or None
    if isinstance(value, list):
        return list(value) or None
    return None


def _screenshot_error_context(payload: object) -> APIErrorContext | None:
    if not isinstance(payload, Mapping) or isinstance(payload.get("data"), str):
        return None
    status = payload.get("status")
    code = payload.get("code")
    message = payload.get("message")
    if not isinstance(status, (int, float)) or isinstance(status, bool):
        return None
    if isinstance(status, float) and not status.is_integer():
        return None
    if not isinstance(code, str) or not isinstance(message, str):
        return None
    return APIErrorContext(
        status_code=int(status),
        code=code,
        message=message,
        details=_api_error_details(payload.get("details")),
    )


# Accept all three HTTP-date forms. The email parser alone also accepts unknown
# zones and trailing text, which could turn a malformed hint into a long pause.
_DAY = r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)"
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
_CLOCK = r"\d\d:\d\d:\d\d"
_HTTP_DATE = re.compile(
    rf"{_DAY}, \d\d {_MONTH} \d{{4}} {_CLOCK} GMT"
    rf"|(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), \d\d-{_MONTH}-\d\d {_CLOCK} GMT"
    rf"|{_DAY} {_MONTH} [ \d]\d {_CLOCK} \d{{4}}",
    re.ASCII,
)


def retry_after_seconds(value: str | None) -> float | None:
    """Return seconds until retry for a delay (including fractional seconds) or HTTP date."""
    if value is None:
        return None
    value = value.strip()
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        seconds = float(value)
        return seconds if math.isfinite(seconds) else None
    if not _HTTP_DATE.fullmatch(value):
        return None
    try:
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, when.timestamp() - time.time())
    except (ValueError, TypeError, OverflowError, OSError):
        return None


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Retry and HTTP timeout settings selected by an API operation.

    All timeouts are in seconds. `connect_timeout` limits connection
    establishment, and `request_timeout` limits each read, write, and wait
    for a connection from the pool.

    `total_timeout` caps those phase limits to the remaining retry budget
    at the start of each attempt and governs retry admission, including
    backoff. An attempt in progress can finish after the budget expires.
    HTTPX applies read and write limits per chunk.

    With `respect_retry_after`, the server's delay on 429 and 503 takes
    precedence over local backoff, even above `max_backoff`. Otherwise
    `jitter="full"` samples uniformly from zero to the capped backoff.
    """

    total_timeout: float = 100.0
    request_timeout: float = 30.0
    connect_timeout: float = 30.0
    max_attempts: int = 1
    backoff_factor: float = 1.0
    max_backoff: float = 10.0
    retryable_status_codes: frozenset[int] = field(default_factory=lambda: _DEFAULT_RETRYABLE_STATUS_CODES)
    retry_transport_errors: bool = True
    respect_retry_after: bool = True
    jitter: Literal["none", "full"] = "full"

    def __post_init__(self) -> None:
        for name in ("total_timeout", "request_timeout", "connect_timeout"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if isinstance(self.max_attempts, bool) or not isinstance(self.max_attempts, int) or self.max_attempts < 1:
            raise ValueError("max_attempts must be a positive integer")
        for name in ("backoff_factor", "max_backoff"):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        if self.jitter not in ("none", "full"):
            raise ValueError("jitter must be 'none' or 'full'")

    def backoff_before_attempt(self, attempt: int) -> float:
        """Return the local delay before a one-based retry attempt."""
        if attempt <= 1:
            return 0.0
        try:
            delay = min(math.ldexp(self.backoff_factor, attempt - 2), self.max_backoff)
        except OverflowError:
            delay = self.max_backoff
        return random.uniform(0.0, delay) if self.jitter == "full" else delay

    def can_retry_transport_error(self, error: httpx.TransportError) -> bool:
        if not self.retry_transport_errors or not isinstance(
            error, (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)
        ):
            return False
        # HTTPX wraps certificate verification failures in ConnectError via httpcore.
        cause = error.__cause__
        seen: set[int] = set()
        while cause is not None and id(cause) not in seen:
            if isinstance(cause, ssl.SSLCertVerificationError):
                return False
            seen.add(id(cause))
            cause = cause.__cause__
        return True

    def can_retry_error(self, error_code: int) -> bool:
        return error_code in self.retryable_status_codes


DEFAULT_RETRY_POLICY = RetryPolicy()
TRANSIENT_RETRY_POLICY = RetryPolicy(max_attempts=3)


@dataclass(frozen=True, slots=True)
class JSONResponse:
    payload: object
    request_url: str | None = None
    request_id: str | None = None
    attempts: int = 1
    response_status_code: int | None = None


class HTTPClientProtocol(Protocol):
    """JSON methods required by injected transports.

    An injected transport can also implement
    `DataLensHTTPClient.post_json_with_metadata` to supply optional HTTP
    response details for permission diagnostics.
    """

    def post_json(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: RetryPolicy = DEFAULT_RETRY_POLICY,
        accept_response: ResponseAcceptancePredicate | None = None,
    ) -> object | None: ...

    def post_json_object(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: RetryPolicy = DEFAULT_RETRY_POLICY,
        accept_response: ResponseAcceptancePredicate | None = None,
    ) -> dict[str, object]: ...


@runtime_checkable
class _JSONResponseClient(Protocol):
    def post_json_with_metadata(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: RetryPolicy,
        prefer_object: bool,
    ) -> JSONResponse: ...


def _legacy_json_response(
    client: HTTPClientProtocol,
    path: str,
    body: Mapping[str, object],
    *,
    retry_policy: RetryPolicy,
    prefer_object: bool,
) -> JSONResponse:
    post = client.post_json_object if prefer_object else client.post_json
    return JSONResponse(payload=post(path, body, retry_policy=retry_policy))


class _SlotUnavailable(Exception):
    """The final request hook could not claim a slot immediately."""


class _AdmissionTimeout(DataLensTransportError):
    """The limiter could not admit the next attempt within the RPC budget."""


@dataclass(slots=True)
class _AttemptTiming:
    """Keep the server hint even if reading the response body fails."""

    deadline: float
    not_before: float
    reserve: float
    sends: int = 0
    sequence: int = 0
    received_at: float = 0.0
    original_url: httpx.URL | None = None
    retry_after: float | None = None
    retry_at: float | None = None

    def observe(self, response: httpx.Response) -> None:
        self.received_at = time.perf_counter()
        self.retry_after = retry_after_seconds(response.headers.get("retry-after"))
        self.retry_at = None
        if self.retry_after is not None and response.status_code in (
            HTTPStatus.TOO_MANY_REQUESTS,
            HTTPStatus.SERVICE_UNAVAILABLE,
        ):
            self.retry_at = self.received_at + self.retry_after

    def retry_delay(self, policy: RetryPolicy, attempt: int, now: float) -> float:
        if policy.respect_retry_after and self.retry_at is not None:
            return max(0.0, self.retry_at - now)
        return policy.backoff_before_attempt(attempt)


class _RPCAuth(httpx.Auth):
    """Keep RPC timing on requests rebuilt by custom synchronous auth flows."""

    def __init__(self, auth: httpx.Auth) -> None:
        self._auth = auth

    def sync_auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
        timing: _AttemptTiming = request.extensions["datalens.timing"]
        timing.original_url = request.url
        timeout = request.extensions["timeout"]
        flow = self._auth.sync_auth_flow(request)
        try:
            outgoing = next(flow)
            while True:
                # Signing can rebuild the RPC with additional query parameters.
                if outgoing is request or (
                    outgoing.method == request.method
                    and outgoing.url.copy_with(query=None, fragment=None)
                    == request.url.copy_with(query=None, fragment=None)
                ):
                    outgoing.extensions["datalens.timing"] = timing
                    outgoing.extensions.setdefault("timeout", timeout)
                else:
                    # Token exchanges may copy the original request's extensions.
                    outgoing.extensions.pop("datalens.timing", None)
                response = yield outgoing
                try:
                    outgoing = flow.send(response)
                except StopIteration:
                    break
        finally:
            flow.close()


def _response_url(response: httpx.Response) -> str:
    """Keep query parameters added by authentication out of SDK diagnostics."""
    timing = response.request.extensions.get("datalens.timing")
    if isinstance(timing, _AttemptTiming) and timing.original_url is not None:
        return str(timing.original_url)
    return str(response.request.url)


class DataLensHTTPClient:
    """Thin synchronous transport shared by the DataLens API namespaces."""

    def __init__(
        self,
        *,
        installation: str,
        sdk_version: str,
        api_version: str = API_VERSION,
        base_url: str,
        auth: httpx.Auth | None = None,
        transport: httpx.BaseTransport | None = None,
        event_hooks: HTTPEventHooks | None = None,
        error_transformer: ErrorTransformerProtocol = DATALENS_ERROR_TRANSFORMER,
        transient_retry_policy: RetryPolicy | None = None,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        self._installation = installation
        self._rate_limiter = rate_limiter
        self._transient_retry_policy = transient_retry_policy or TRANSIENT_RETRY_POLICY
        self._error_transformer = error_transformer
        self._client = httpx.Client(
            base_url=base_url,
            auth=_RPCAuth(auth) if isinstance(auth, httpx.Auth) else auth,
            headers={
                "User-Agent": f"datalens-sdk/{sdk_version} ({installation})",
                "x-dl-api-version": api_version,
            },
            transport=transport,
            event_hooks=event_hooks,
        )
        if rate_limiter is not None:
            # Pace after authentication and caller hooks, immediately before dispatch.
            self._client.event_hooks["request"].append(self._admit_request)
        # HTTPX runs response hooks after headers and before buffering the body.
        self._client.event_hooks["response"].insert(0, self._observe_response)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> DataLensHTTPClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: object | None,
    ) -> None:
        self.close()

    def _url(self, path: str) -> str:
        return str(self._client.build_request("POST", path).url)

    @staticmethod
    def _operation(path: str) -> str:
        return path.removeprefix("/rpc/")

    def _admit_request(self, request: httpx.Request) -> None:
        assert self._rate_limiter is not None
        timing = request.extensions.get("datalens.timing")
        if not isinstance(timing, _AttemptTiming):
            return
        while (sequence := self._rate_limiter._try_acquire(deadline=timing.deadline)) is None:
            # Restart an unsent request with fresh credentials. Once HTTPX has sent
            # a challenge request, we must continue the same auth flow or stop.
            if not timing.sends or not self._rate_limiter._wait(
                deadline=timing.deadline, not_before=timing.not_before, reserve=timing.reserve
            ):
                raise _SlotUnavailable
        timing.sequence = sequence
        remaining = timing.deadline - time.perf_counter()
        if remaining <= 0:
            raise _SlotUnavailable
        timing.sends += 1
        for phase, limit in request.extensions["timeout"].items():
            request.extensions["timeout"][phase] = min(limit, remaining) if limit is not None else remaining

    def _observe_response(self, response: httpx.Response) -> None:
        # HTTPX also runs hooks for independent requests yielded by an auth flow.
        timing = response.request.extensions.get("datalens.timing")
        if not isinstance(timing, _AttemptTiming):
            return
        timing.observe(response)
        if self._rate_limiter is not None:
            self._rate_limiter._observe(
                sequence=timing.sequence,
                status_code=response.status_code,
                headers=response.headers,
                received_at=timing.received_at,
                retry_at=timing.retry_at,
            )

    def _post_attempt(
        self, path: str, body: Mapping[str, object], *, timeout: httpx.Timeout, timing: _AttemptTiming
    ) -> httpx.Response | None:
        limiter = self._rate_limiter
        # Resolve both waits before authentication. Another caller can claim the
        # slot during auth, so the final hook must still check it under the lock.
        while limiter is None or limiter._wait(
            deadline=timing.deadline, not_before=timing.not_before, reserve=timing.reserve
        ):
            try:
                return self._client.post(path, json=dict(body), timeout=timeout, extensions={"datalens.timing": timing})
            except _SlotUnavailable:
                if timing.sends:
                    break
            finally:
                # The response hook normally releases tracking, but a failed
                # transport can exit without receiving any response headers.
                if limiter is not None and timing.sequence:
                    limiter._finish(timing.sequence)
        return None

    def _send_with_retries(
        self, path: str, body: Mapping[str, object], *, policy: RetryPolicy, operation: str, url: str
    ) -> tuple[httpx.Response, int]:
        budget = policy.total_timeout
        reserve = 0.0
        if self._rate_limiter is not None and operation in _SCREENSHOT_OPERATIONS:
            # Keep the connection allowance out of the render queue budget.
            budget = min(budget, policy.request_timeout)
            reserve = MIN_SCREENSHOT_ATTEMPT_TIMEOUT
        deadline = time.perf_counter() + budget
        attempts = 0
        timing: _AttemptTiming | None = None
        last: httpx.Response | httpx.TransportError | None = None

        # Bound authentication failures even when they never reach the RPC transport.
        for iteration in range(1, policy.max_attempts + 1):
            now = time.perf_counter()
            delay = timing.retry_delay(policy, iteration, now) if timing is not None else 0.0
            if iteration > 1 and delay >= deadline - now:
                break
            timing = _AttemptTiming(deadline, now + delay, reserve)
            remaining = budget
            if self._rate_limiter is None and attempts:
                if delay > 0:
                    time.sleep(delay)
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    break
            timeout = httpx.Timeout(
                min(policy.request_timeout, remaining), connect=min(policy.connect_timeout, remaining)
            )
            started = time.perf_counter()
            LOGGER.debug(
                "Sending DataLens request: installation=%s operation=%s method=POST url=%s attempt=%s",
                self._installation,
                operation,
                url,
                attempts + 1,
            )
            try:
                result: httpx.Response | httpx.TransportError | None = self._post_attempt(
                    path, body, timeout=timeout, timing=timing
                )
            except httpx.TransportError as exc:
                result = exc

            if result is None:
                if timing.sends:
                    # An interrupted authentication challenge already sent this RPC.
                    attempts += timing.sends
                    last = None
                break
            attempts += timing.sends if self._rate_limiter is not None else 1
            if last is not None:
                self._log_retry(last, operation=operation, url=url, attempt=iteration)
            last = result
            if isinstance(result, httpx.TransportError):
                if not policy.can_retry_transport_error(result):
                    break
                continue

            LOGGER.debug(
                "Received DataLens response: installation=%s operation=%s method=POST url=%s attempt=%s "
                "status=%s request_id=%s duration=%.3f",
                self._installation,
                operation,
                _response_url(result),
                attempts,
                result.status_code,
                result.headers.get("x-request-id"),
                time.perf_counter() - started,
            )
            if not policy.can_retry_error(result.status_code):
                break
            # HTTPX buffers non-streaming responses. Keep the error body if admission fails.
            result.close()

        if isinstance(last, httpx.Response):
            return last, attempts
        reason = "Rate limiter wait exceeds the request budget" if last is None else str(last) or type(last).__name__
        LOGGER.error(
            "DataLens transport failed: installation=%s operation=%s method=POST url=%s attempts=%s message=%s",
            self._installation,
            operation,
            url,
            attempts,
            reason,
        )
        error_type = _AdmissionTimeout if last is None else DataLensTransportError
        raise error_type(method="POST", url=url, attempts=attempts, reason=reason) from last

    def _log_retry(
        self, previous: httpx.Response | httpx.TransportError, *, operation: str, url: str, attempt: int
    ) -> None:
        if isinstance(previous, httpx.TransportError):
            LOGGER.warning(
                "Retrying DataLens request after transport error: installation=%s operation=%s method=POST "
                "url=%s attempt=%s next_attempt=%s error=%s",
                self._installation,
                operation,
                url,
                attempt - 1,
                attempt,
                previous,
            )
        else:
            LOGGER.warning(
                "Retrying DataLens request after response: installation=%s operation=%s method=POST url=%s "
                "status=%s request_id=%s attempt=%s next_attempt=%s",
                self._installation,
                operation,
                url,
                previous.status_code,
                previous.headers.get("x-request-id"),
                attempt - 1,
                attempt,
            )

    def _log_api_error(self, error: DataLensAPIError, *, operation: str) -> None:
        context = error.context
        LOGGER.error(
            "DataLens request failed: installation=%s operation=%s method=%s url=%s status=%s code=%s "
            "request_id=%s attempts=%s message=%s details=%r",
            self._installation,
            operation,
            context.request_method or "POST",
            context.request_url,
            context.status_code,
            context.code,
            context.request_id,
            context.attempts,
            context.message,
            context.details,
        )

    @staticmethod
    def _response_error(context: APIErrorContext, response: httpx.Response, *, attempts: int) -> DataLensAPIError:
        context.request_url = _response_url(response)
        context.request_id = response.headers.get("x-request-id")
        context.request_method = response.request.method
        context.attempts = attempts
        timing = response.request.extensions.get("datalens.timing")
        if isinstance(timing, _AttemptTiming):
            context.retry_after = timing.retry_after
            if timing.retry_after is not None:
                context.retry_after_received_at = timing.received_at
        else:
            context.retry_after = retry_after_seconds(response.headers.get("retry-after"))
        return DataLensAPIError(context)

    @classmethod
    def _api_error(cls, exc: httpx.HTTPStatusError, *, attempts: int) -> DataLensAPIError:
        response = exc.response
        payload: dict[str, object] = {}
        try:
            raw: object = response.json()
            payload = _dict_with_string_keys(raw)
        except ValueError:
            payload = {}

        code = payload.get("code")
        message = payload.get("message") or payload.get("error") or response.text or "Request failed"
        details = _api_error_details(payload.get("details"))
        return cls._response_error(
            APIErrorContext(
                status_code=response.status_code,
                code=str(code) if code is not None else None,
                message=str(message),
                details=details,
            ),
            response,
            attempts=attempts,
        )

    def _transform_api_error(
        self,
        error: DataLensAPIError,
    ) -> Exception:
        transformed = self._error_transformer.transform(error)
        if transformed is not None:
            return transformed
        return error

    def post_json(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: RetryPolicy = DEFAULT_RETRY_POLICY,
        accept_response: ResponseAcceptancePredicate | None = None,
    ) -> object | None:
        return self._post_json_response(path, body, retry_policy=retry_policy, accept_response=accept_response).payload

    def post_json_with_metadata(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: RetryPolicy = DEFAULT_RETRY_POLICY,
        prefer_object: bool = False,
    ) -> JSONResponse:
        """Return JSON and available HTTP metadata, honoring legacy method overrides.

        When `prefer_object` is set, preserve overrides of the object method
        as well as overrides of the raw method.
        """
        if getattr(self.post_json, "__func__", None) is not DataLensHTTPClient.post_json or (
            prefer_object
            and getattr(self.post_json_object, "__func__", None) is not DataLensHTTPClient.post_json_object
        ):
            return _legacy_json_response(self, path, body, retry_policy=retry_policy, prefer_object=prefer_object)
        return self._post_json_response(path, body, retry_policy=retry_policy)

    def _post_json_response(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: RetryPolicy,
        accept_response: ResponseAcceptancePredicate | None = None,
    ) -> JSONResponse:
        # Only RPCs explicitly marked by the API layer opt into the client override.
        # An equal, separately supplied policy still belongs to the caller.
        if retry_policy is TRANSIENT_RETRY_POLICY:
            retry_policy = self._transient_retry_policy
        operation = self._operation(path)
        response, attempt = self._send_with_retries(
            path, body, policy=retry_policy, operation=operation, url=self._url(path)
        )
        request_id = response.headers.get("x-request-id")
        if response.status_code >= 400 and accept_response is not None:
            candidate_payload: object | None = None
            candidate_is_decoded = not response.content
            if response.content:
                try:
                    candidate_payload = response.json()
                except ValueError:
                    candidate_is_decoded = False
                else:
                    candidate_is_decoded = True
            if candidate_is_decoded and accept_response(response.status_code, candidate_payload):
                LOGGER.warning(
                    "Accepting DataLens error response as API payload: installation=%s operation=%s "
                    "method=POST url=%s status=%s request_id=%s attempt=%s",
                    self._installation,
                    operation,
                    _response_url(response),
                    response.status_code,
                    request_id,
                    attempt,
                )
                response.close()
                return self._json_response(response, candidate_payload, attempts=attempt)

        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            api_error = self._api_error(exc, attempts=attempt)
            self._log_api_error(api_error, operation=operation)
            response.close()
            raise self._transform_api_error(api_error) from exc

        if not response.content:
            response.close()
            return self._json_response(response, None, attempts=attempt)
        try:
            payload: object = response.json()
        except ValueError as exc:
            invalid_error = translate_invalid_response_error(
                operation=operation,
                reason="response is not valid JSON",
                request_url=_response_url(response),
                request_id=request_id,
                attempts=attempt,
                response_status_code=response.status_code,
            )
            self._log_api_error(invalid_error, operation=operation)
            response.close()
            raise invalid_error from exc
        if response.status_code == HTTPStatus.OK and operation in _SCREENSHOT_OPERATIONS:
            context = _screenshot_error_context(payload)
            if context is not None:
                timing = response.request.extensions.get("datalens.timing")
                if (
                    self._rate_limiter is not None
                    and context.status_code == HTTPStatus.TOO_MANY_REQUESTS
                    and isinstance(timing, _AttemptTiming)
                ):
                    self._rate_limiter._observe(
                        sequence=timing.sequence,
                        status_code=context.status_code,
                        headers=response.headers,
                        received_at=timing.received_at,
                        retry_at=timing.received_at + (timing.retry_after or 0.0),
                    )
                api_error = self._response_error(context, response, attempts=attempt)
                self._log_api_error(api_error, operation=operation)
                response.close()
                raise self._transform_api_error(api_error)
        response.close()
        return self._json_response(response, payload, attempts=attempt)

    @staticmethod
    def _json_response(response: httpx.Response, payload: object, *, attempts: int) -> JSONResponse:
        return JSONResponse(
            payload=payload,
            request_url=_response_url(response),
            request_id=response.headers.get("x-request-id"),
            attempts=attempts,
            response_status_code=response.status_code,
        )

    def post_json_object(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: RetryPolicy = DEFAULT_RETRY_POLICY,
        accept_response: ResponseAcceptancePredicate | None = None,
    ) -> dict[str, object]:
        payload = self.post_json(
            path,
            body,
            retry_policy=retry_policy,
            accept_response=accept_response,
        )
        if payload is None:
            return {}
        if not isinstance(payload, Mapping):
            invalid_error = translate_invalid_response_error(
                operation=self._operation(path),
                reason="response root is not an object",
            )
            self._log_api_error(invalid_error, operation=self._operation(path))
            raise invalid_error
        return cast(dict[str, object], dict(payload))


def post_json_response(
    client: HTTPClientProtocol,
    path: str,
    body: Mapping[str, object],
    *,
    retry_policy: RetryPolicy,
    expect_object: bool = True,
) -> JSONResponse:
    """Use optional response metadata or fall back to the existing transport protocol."""
    if isinstance(client, _JSONResponseClient):
        response = client.post_json_with_metadata(path, body, retry_policy=retry_policy, prefer_object=expect_object)
    else:
        response = _legacy_json_response(client, path, body, retry_policy=retry_policy, prefer_object=expect_object)

    if not expect_object:
        return response
    if response.payload is None:
        return replace(response, payload={})
    if not isinstance(response.payload, Mapping):
        operation = path.removeprefix("/rpc/")
        error = translate_invalid_response_error(
            operation=operation,
            reason="response root is not an object",
            request_url=response.request_url,
            request_id=response.request_id,
            attempts=response.attempts,
            response_status_code=response.response_status_code,
        )
        LOGGER.error(
            "Invalid DataLens response: operation=%s response_status=%s error=%s",
            operation,
            response.response_status_code,
            error,
        )
        raise error
    return response
