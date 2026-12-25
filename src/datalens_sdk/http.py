from __future__ import annotations

from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import timezone
from email.utils import parsedate_to_datetime
from http import HTTPStatus
from itertools import count
import logging
import math
import random
import re
import ssl
import time
from typing import Literal, Protocol, cast, runtime_checkable

import httpx

from datalens_sdk.api_version import API_VERSION
from datalens_sdk.auth import _AuthProviderHTTPXAuth
from datalens_sdk.error_transformers import (
    DATALENS_ERROR_TRANSFORMER,
    ErrorTransformerProtocol,
)
from datalens_sdk.errors import (
    APIErrorContext,
    DataLensAPIError,
    DataLensConfigurationError,
    DataLensTransportError,
    _PollDeadlineExceeded,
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


def retry_after_seconds(value: str | None, *, allow_date: bool = True) -> float | None:
    """Return seconds until retry for a delay (including fractional seconds) or HTTP date."""
    if value is None:
        return None
    value = value.strip()
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        seconds = float(value)
        return seconds if math.isfinite(seconds) else None
    if not allow_date or not _HTTP_DATE.fullmatch(value):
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

    An optional `retry_deadline` on the `time.monotonic()` clock limits
    when a retry can start without shortening HTTP timeouts.

    With `respect_retry_after`, the server's delay on 429 and 503 takes
    precedence over local backoff, even above `max_backoff`. Lakehouse
    operation reads retain their local backoff as a minimum on 429.
    For local delays, `jitter="full"` samples uniformly from zero to the capped backoff.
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
    retry_deadline: float | None = None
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

    def can_start_retry_after(self, delay: float) -> bool:
        return self.retry_deadline is None or time.monotonic() + delay < self.retry_deadline

    def can_retry_error(self, error_code: int) -> bool:
        return error_code in self.retryable_status_codes


@dataclass(frozen=True, slots=True, kw_only=True)
class _RenderPolicy(RetryPolicy):
    """The API supplies the render deadline, including time spent in forwarding clients."""

    deadline: float
    minimum_wait: float
    reserve: float


@dataclass(frozen=True, slots=True)
class _Admission:
    deadline: float
    not_before: float = 0.0
    reserve: float = 0.0
    start_by: float | None = None

    @property
    def latest_start(self) -> float:
        return self.deadline if self.start_by is None else min(self.deadline, self.start_by)

    def allows(self, start: float) -> bool:
        return start < self.latest_start and self.deadline - start >= self.reserve


DEFAULT_RETRY_POLICY = RetryPolicy()
TRANSIENT_RETRY_POLICY = RetryPolicy(max_attempts=3)


@dataclass(frozen=True, slots=True)
class _PollPolicy(RetryPolicy):
    """Use transient retries with an independent polling deadline."""

    max_attempts: int = TRANSIENT_RETRY_POLICY.max_attempts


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


@dataclass(frozen=True, slots=True)
class HTTPConnection:
    """Borrowed HTTP resources for clients that need streaming access."""

    client: httpx.Client
    transport: httpx.BaseTransport | None
    error_transformer: ErrorTransformerProtocol
    send_stream: Callable[[httpx.Client, httpx.Request, float], httpx.Response]
    rate_limiter: RateLimiter | None = None


class _SlotUnavailable(TimeoutError):
    """The request could not get a dispatch slot within its budget."""


@dataclass(slots=True)
class _AttemptTiming:
    """Keep the server hint even if reading the response body fails."""

    url: str
    timeout: httpx.Timeout
    admission: _Admission
    render: bool = False
    provider_headers: httpx.Headers | None = field(default=None, repr=False)
    render_payload: object = field(default=None, repr=False)
    dispatched_at: float | None = None
    received_at: float = 0.0
    received_status: int | None = None
    retry_after: float | None = None
    retry_at: float | None = None

    def observe(self, response: httpx.Response) -> None:
        self.received_at = time.perf_counter()
        self.received_status = response.status_code
        self.retry_after = retry_after_seconds(response.headers.get("retry-after"))
        self.retry_at = None
        if self.retry_after is not None and response.status_code in (
            HTTPStatus.TOO_MANY_REQUESTS,
            HTTPStatus.SERVICE_UNAVAILABLE,
        ):
            self.retry_at = self.received_at + self.retry_after

    def retry_delay(self, policy: RetryPolicy, attempt: int, now: float, *, polling: bool) -> float:
        if policy.respect_retry_after and self.retry_at is not None:
            # A 429 can extend Lakehouse's local backoff but never shorten it.
            minimum = policy.backoff_before_attempt(attempt) if polling and self.received_status == 429 else 0.0
            return max(minimum, self.retry_at - now)
        return policy.backoff_before_attempt(attempt)


# Hooks can run for new requests yielded by HTTPX auth, including nested SDK calls.
# Scope state to the synchronous post, independently of request identity or URL.
_CURRENT_ATTEMPT: ContextVar[_AttemptTiming] = ContextVar("datalens_http_attempt")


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
        # A custom HTTPX auth flow can return a token exchange as the final
        # response. Only known single-request flows can confirm a render rejection.
        self._single_request_auth = auth is None or type(auth) in (_AuthProviderHTTPXAuth, httpx.Auth, httpx.BasicAuth)
        if rate_limiter is not None and not self._single_request_auth:
            raise DataLensConfigurationError("rate_limiter requires SDK header auth, HTTPX BasicAuth, or no auth")
        # For a paced request keep the provider's complete header set so a
        # refresh can replace it before dispatch without replaying user hooks.
        self._provider = (
            auth.provider if rate_limiter is not None and isinstance(auth, _AuthProviderHTTPXAuth) else None
        )
        self._rate_limiter = rate_limiter
        self._installation = installation
        self._transient_retry_policy = transient_retry_policy or TRANSIENT_RETRY_POLICY
        self._error_transformer = error_transformer
        self._client = httpx.Client(
            base_url=base_url,
            # Explicit no-op auth prevents HTTPX from inferring Basic auth from URL credentials.
            auth=auth if self._provider is None else httpx.Auth(),
            headers={
                "User-Agent": f"datalens-sdk/{sdk_version} ({installation})",
                "x-dl-api-version": api_version,
            },
            transport=transport,
            event_hooks=event_hooks,
        )
        self.connection = HTTPConnection(self._client, transport, error_transformer, self._send_stream, rate_limiter)
        self._client.event_hooks["request"].insert(0, self._prepare_request)
        self._client.event_hooks["request"].append(self._admit_request)
        # HTTPX runs response hooks after headers and before buffering the body.
        self._client.event_hooks["response"].insert(0, self._observe_response)

    def _apply_provider_headers(self, request: httpx.Request, timing: _AttemptTiming) -> None:
        if self._provider is None:
            return
        previous = timing.provider_headers
        if previous is not None and request.url != httpx.URL(timing.url):
            raise DataLensConfigurationError("Cannot refresh SDK credentials on a rewritten request URL")
        current = httpx.Headers(self._provider.get_headers())
        if previous is not None:
            if any(request.headers.get(key) != previous.get(key) for key in set(previous) | set(current)):
                raise DataLensConfigurationError("Cannot refresh SDK credentials after a hook changed provider headers")
            for key in previous:
                del request.headers[key]
        request.headers.update(current)
        timing.provider_headers = current

    def _prepare_request(self, request: httpx.Request) -> None:
        timing = _CURRENT_ATTEMPT.get()
        self._apply_provider_headers(request, timing)
        # A previous response may have been an intermediate auth challenge.
        timing.retry_at = None
        self._cap_timeout(request, timing.timeout)

    @staticmethod
    def _cap_timeout(request: httpx.Request, timeout: httpx.Timeout) -> None:
        # A rebuilt request can carry a different client's timeout defaults.
        limits = dict(request.extensions.get("timeout", {}))
        for phase, cap in timeout.as_dict().items():
            limit = limits.get(phase)
            if cap is not None and (limit is None or limit > cap):
                limits[phase] = cap
        request.extensions["timeout"] = limits

    def _admit_request(self, request: httpx.Request) -> None:
        timing = _CURRENT_ATTEMPT.get()
        limiter = self._rate_limiter
        if limiter is not None:
            remaining = limiter._acquire(timing.admission, lambda: self._apply_provider_headers(request, timing))
            if remaining is None:
                raise _SlotUnavailable
            self._cap_timeout(request, httpx.Timeout(remaining))
        else:
            now = time.perf_counter()
            if (timing.render or timing.admission.start_by is not None) and not timing.admission.allows(now):
                raise _SlotUnavailable
            if timing.render:
                self._cap_timeout(request, httpx.Timeout(timing.admission.deadline - now))
        timing.dispatched_at = time.perf_counter()

    def _observe_response(self, response: httpx.Response) -> None:
        timing = _CURRENT_ATTEMPT.get()
        timing.observe(response)
        if self._rate_limiter is None:
            return
        self._observe_quota(response, timing, response.status_code)
        # A user response hook can send another RPC or raise before post() returns.
        # Inspect only hinted render envelopes. Leave streaming Job bodies untouched.
        if (
            timing.render
            and response.status_code == HTTPStatus.OK
            and len(self._client.event_hooks["response"]) > 1
            and (timing.retry_after is not None or "RateLimit-Reset" in response.headers)
        ):
            response.read()
            try:
                timing.render_payload = response.json()
            except ValueError:
                # The normal decoder reports malformed JSON with the RPC metadata.
                return
            context = _screenshot_error_context(timing.render_payload)
            if context is not None and context.status_code == HTTPStatus.TOO_MANY_REQUESTS:
                self._observe_quota(response, timing, context.status_code)

    def _observe_quota(self, response: httpx.Response, timing: _AttemptTiming, status: int) -> None:
        if self._rate_limiter is not None:
            self._rate_limiter._observe(
                status_code=status,
                headers=response.headers,
                received_at=timing.received_at,
                retry_after=timing.retry_after,
            )

    def _send_stream(self, session: httpx.Client, request: httpx.Request, deadline: float) -> httpx.Response:
        # Run in the streaming worker so nested RPCs never inherit their parent's timing.
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        admission = _Admission(time.perf_counter() + remaining)
        timing = _AttemptTiming(str(request.url), httpx.Timeout(remaining), admission)
        response = self._send_attempt(timing, lambda: session.send(request, stream=True))
        if response is None:
            if timing.dispatched_at is None and time.monotonic() < deadline:
                raise _SlotUnavailable
            raise TimeoutError
        return response

    def _post_attempt(
        self,
        path: str,
        body: Mapping[str, object],
        timing: _AttemptTiming,
        previous: httpx.Response | httpx.TransportError | None,
        iteration: int,
    ) -> httpx.Response | None:
        def post() -> httpx.Response:
            if previous is not None:
                self._log_retry(previous, operation=self._operation(path), url=timing.url, attempt=iteration)
            return self._client.post(path, json=dict(body), timeout=timing.timeout)

        return self._send_attempt(timing, post)

    def _send_attempt(self, timing: _AttemptTiming, send: Callable[[], httpx.Response]) -> httpx.Response | None:
        limiter = self._rate_limiter
        if limiter is not None and not limiter._prepare(timing.admission):
            return None
        token = _CURRENT_ATTEMPT.set(timing)
        try:
            return send()
        except _SlotUnavailable:
            return None
        finally:
            _CURRENT_ATTEMPT.reset(token)
            if limiter is not None:
                limiter._release()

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

    @staticmethod
    def _timeout_for_remaining_budget(*, policy: RetryPolicy, remaining: float) -> httpx.Timeout:
        return httpx.Timeout(
            min(policy.request_timeout, remaining),
            connect=min(policy.connect_timeout, remaining),
        )

    def _log_retry(
        self, previous: httpx.Response | httpx.TransportError, *, operation: str, url: str, attempt: int
    ) -> None:
        if isinstance(previous, httpx.TransportError):
            LOGGER.warning(
                "Retrying DataLens request after transport error: installation=%s operation=%s method=POST "
                "url=%s iteration=%s next_iteration=%s error=%s",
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
                "status=%s request_id=%s iteration=%s next_iteration=%s",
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
    def _response_error(
        context: APIErrorContext, response: httpx.Response, timing: _AttemptTiming, *, attempts: int
    ) -> DataLensAPIError:
        context.request_url = timing.url
        context.request_id = response.headers.get("x-request-id")
        context.request_method = response.request.method
        context.attempts = attempts
        context.retry_after = timing.retry_after
        return DataLensAPIError(context)

    @classmethod
    def _api_error(cls, response: httpx.Response, timing: _AttemptTiming, *, attempts: int) -> DataLensAPIError:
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
            timing,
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

    def _accepted_response(
        self,
        response: httpx.Response,
        accept: ResponseAcceptancePredicate | None,
        timing: _AttemptTiming,
        operation: str,
        attempt: int,
    ) -> JSONResponse | None:
        # Some operations return a usable result with an HTTP error status.
        if accept is None or response.status_code < 400:
            return None
        try:
            payload: object = response.json() if response.content else None
        except ValueError:
            return None
        if not accept(response.status_code, payload):
            return None
        LOGGER.warning(
            "Accepting DataLens error response as API payload: installation=%s operation=%s method=POST url=%s "
            "status=%s request_id=%s attempt=%s",
            self._installation,
            operation,
            timing.url,
            response.status_code,
            response.headers.get("x-request-id"),
            attempt,
        )
        return self._json_response(response, payload, timing, attempts=attempt)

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
        poll = retry_policy if isinstance(retry_policy, _PollPolicy) else None
        if retry_policy is TRANSIENT_RETRY_POLICY or poll is not None:
            retry_policy = self._transient_retry_policy
        operation = self._operation(path)
        url = self._url(path)
        render = (
            retry_policy if isinstance(retry_policy, _RenderPolicy) and operation in _SCREENSHOT_OPERATIONS else None
        )
        deadline = render.deadline if render else time.perf_counter() + retry_policy.total_timeout
        last: httpx.Response | httpx.TransportError | None = None
        previous: _AttemptTiming | None = None
        envelope: DataLensAPIError | None = None
        attempts = 0

        for iteration in count(1):
            now = time.perf_counter()
            delay = 0.0
            start_by = poll.retry_deadline if poll else None
            if previous is not None:
                delay = previous.retry_delay(retry_policy, iteration, now, polling=poll is not None)
                cutoff = retry_policy.retry_deadline
                if cutoff is not None and (start_by is None or cutoff < start_by):
                    start_by = cutoff
            reserve = render.reserve if render and previous else 0.0
            # Convert the monotonic start cutoff to the RPC clock without capping HTTP phases.
            if start_by is not None:
                start_by = now + (start_by - time.monotonic())
            admission = _Admission(deadline, now + delay, reserve, start_by)
            remaining = retry_policy.total_timeout
            if self._rate_limiter is None and iteration > 1:
                if not admission.allows(admission.not_before):
                    break
                if delay > 0:
                    time.sleep(delay)
                now = time.perf_counter()
                if not admission.allows(now):
                    break
                remaining = deadline - now

            timeout = self._timeout_for_remaining_budget(policy=retry_policy, remaining=remaining)
            timing = _AttemptTiming(url, timeout, admission, render=render is not None)
            try:
                result: httpx.Response | httpx.TransportError | None = self._post_attempt(
                    path, body, timing, last, iteration
                )
            except DataLensTransportError as exc:
                if self._rate_limiter is None:
                    raise
                # A nested SDK call has its own admission and send count.
                raise DataLensTransportError(
                    method="POST",
                    url=url,
                    attempts=attempts + int(timing.dispatched_at is not None),
                    reason="An HTTPX callback failed during a nested SDK request",
                ) from exc
            except httpx.TransportError as exc:
                result = exc

            if result is None:
                if timing.dispatched_at is not None:
                    # An unpaced auth exchange already sent a request.
                    attempts += 1
                    last = None
                elif poll is not None and last is None and start_by is not None and start_by <= deadline:
                    # Only wait() has the latest snapshot. A refused retry keeps its original failure.
                    raise _PollDeadlineExceeded
                break
            attempts += int(timing.dispatched_at is not None) if self._rate_limiter is not None else 1
            last, previous, envelope = result, timing, None
            if isinstance(result, httpx.TransportError):
                if iteration >= retry_policy.max_attempts or not retry_policy.can_retry_transport_error(result):
                    break
                continue

            assert timing.dispatched_at is not None
            LOGGER.debug(
                "Received DataLens response: installation=%s operation=%s method=POST url=%s attempt=%s "
                "status=%s request_id=%s duration=%.3f",
                self._installation,
                operation,
                url,
                attempts,
                result.status_code,
                result.headers.get("x-request-id"),
                time.perf_counter() - timing.dispatched_at,
            )
            accepted = self._accepted_response(result, accept_response, timing, operation, attempts)
            if accepted is not None:
                return accepted
            if result.is_success:
                decoded = self._decode_response(result, timing, operation, attempts)
                if isinstance(decoded, JSONResponse):
                    return decoded
                envelope = decoded

            if render is not None:
                # Only this POST's response can authorize a resubmission. Hooks,
                # injected clients and error transformers can raise unrelated 429s.
                status = envelope.context.status_code if envelope else result.status_code
                if (
                    not self._single_request_auth
                    or timing.received_status != result.status_code
                    or status != HTTPStatus.TOO_MANY_REQUESTS
                    or timing.retry_after is None
                ):
                    break
                timing.retry_at = timing.received_at + max(render.minimum_wait, timing.retry_after)
            elif iteration >= retry_policy.max_attempts or not retry_policy.can_retry_error(result.status_code):
                break

        if isinstance(last, httpx.Response):
            assert previous is not None
            if envelope is not None:
                self._log_api_error(envelope, operation=operation)
                raise self._transform_api_error(envelope)
            # The default HTTPX exception message includes the signed wire URL.
            status_error = httpx.HTTPStatusError(
                f"HTTP {last.status_code} for {url}", request=last.request, response=last
            )
            api_error = self._api_error(last, previous, attempts=attempts)
            self._log_api_error(api_error, operation=operation)
            raise self._transform_api_error(api_error) from status_error

        reason = "Request deadline expired before dispatch" if last is None else str(last) or type(last).__name__
        LOGGER.error(
            "DataLens transport failed: installation=%s operation=%s method=POST url=%s attempts=%s message=%s",
            self._installation,
            operation,
            url,
            attempts,
            reason,
        )
        raise DataLensTransportError(method="POST", url=url, attempts=attempts, reason=reason) from last

    def _decode_response(
        self, response: httpx.Response, timing: _AttemptTiming, operation: str, attempt: int
    ) -> JSONResponse | DataLensAPIError:
        """Decode a buffered success, including screenshot failures inside HTTP 200."""
        payload = timing.render_payload
        try:
            if payload is None and response.content:
                payload = response.json()
        except ValueError as exc:
            invalid_error = translate_invalid_response_error(
                operation=operation,
                reason="response is not valid JSON",
                request_url=timing.url,
                request_id=response.headers.get("x-request-id"),
                attempts=attempt,
                response_status_code=response.status_code,
            )
            self._log_api_error(invalid_error, operation=operation)
            raise invalid_error from exc
        if response.status_code == HTTPStatus.OK and operation in _SCREENSHOT_OPERATIONS:
            context = _screenshot_error_context(payload)
            if context is not None:
                if timing.render_payload is None and context.status_code == HTTPStatus.TOO_MANY_REQUESTS:
                    self._observe_quota(response, timing, context.status_code)
                return self._response_error(context, response, timing, attempts=attempt)
        return self._json_response(response, payload, timing, attempts=attempt)

    @staticmethod
    def _json_response(
        response: httpx.Response, payload: object, timing: _AttemptTiming, *, attempts: int
    ) -> JSONResponse:
        return JSONResponse(
            payload=payload,
            request_url=timing.url,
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
