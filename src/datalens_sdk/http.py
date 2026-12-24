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


@dataclass(slots=True)
class _AttemptTiming:
    """Keep the server hint even if reading the response body fails."""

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
    ) -> None:
        self._installation = installation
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
        # HTTPX runs response hooks after headers and before buffering the body.
        self._client.event_hooks["response"].insert(0, self._observe_response)

    @staticmethod
    def _observe_response(response: httpx.Response) -> None:
        # HTTPX also runs hooks for independent requests yielded by an auth flow.
        timing = response.request.extensions.get("datalens.timing")
        if isinstance(timing, _AttemptTiming):
            timing.observe(response)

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

    def _timeout_before_attempt(
        self,
        *,
        policy: RetryPolicy,
        attempt: int,
        deadline: float,
        timing: _AttemptTiming,
    ) -> httpx.Timeout | None:
        now = time.perf_counter()
        delay = timing.retry_delay(policy, attempt, now)
        remaining = deadline - now
        if delay >= remaining:
            return None
        if delay > 0:
            time.sleep(delay)
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            return None
        return self._timeout_for_remaining_budget(policy=policy, remaining=remaining)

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
        url = self._url(path)
        deadline = time.perf_counter() + retry_policy.total_timeout
        attempt_timeout = self._timeout_for_remaining_budget(
            policy=retry_policy,
            remaining=retry_policy.total_timeout,
        )

        for attempt in range(1, retry_policy.max_attempts + 1):
            started = time.perf_counter()
            LOGGER.debug(
                "Sending DataLens request: installation=%s operation=%s method=POST url=%s attempt=%s",
                self._installation,
                operation,
                url,
                attempt,
            )
            timing = _AttemptTiming()
            try:
                response = self._client.post(
                    path, json=dict(body), timeout=attempt_timeout, extensions={"datalens.timing": timing}
                )
            except httpx.TransportError as exc:
                duration = time.perf_counter() - started
                next_timeout = None
                if retry_policy.can_retry_transport_error(exc) and attempt < retry_policy.max_attempts:
                    next_timeout = self._timeout_before_attempt(
                        policy=retry_policy,
                        attempt=attempt + 1,
                        deadline=deadline,
                        timing=timing,
                    )
                if next_timeout is not None:
                    LOGGER.warning(
                        "Retrying DataLens request after transport error: installation=%s operation=%s method=POST "
                        "url=%s attempt=%s next_attempt=%s duration=%.3f error=%s",
                        self._installation,
                        operation,
                        url,
                        attempt,
                        attempt + 1,
                        duration,
                        exc,
                    )
                    attempt_timeout = next_timeout
                    continue
                transport_error = DataLensTransportError(
                    method="POST",
                    url=url,
                    attempts=attempt,
                    reason=str(exc) or exc.__class__.__name__,
                )
                LOGGER.error(
                    "DataLens transport failed: installation=%s operation=%s method=POST url=%s attempts=%s message=%s",
                    self._installation,
                    operation,
                    url,
                    attempt,
                    transport_error.reason,
                )
                raise transport_error from exc

            duration = time.perf_counter() - started
            request_id = response.headers.get("x-request-id")
            LOGGER.debug(
                "Received DataLens response: installation=%s operation=%s method=POST url=%s attempt=%s "
                "status=%s request_id=%s duration=%.3f",
                self._installation,
                operation,
                _response_url(response),
                attempt,
                response.status_code,
                request_id,
                duration,
            )

            next_timeout = None
            if retry_policy.can_retry_error(response.status_code) and attempt < retry_policy.max_attempts:
                next_timeout = self._timeout_before_attempt(
                    policy=retry_policy,
                    attempt=attempt + 1,
                    deadline=deadline,
                    timing=timing,
                )
            if next_timeout is not None:
                LOGGER.warning(
                    "Retrying DataLens request after response: installation=%s operation=%s method=POST url=%s "
                    "status=%s request_id=%s attempt=%s next_attempt=%s",
                    self._installation,
                    operation,
                    _response_url(response),
                    response.status_code,
                    request_id,
                    attempt,
                    attempt + 1,
                )
                response.close()
                attempt_timeout = next_timeout
                continue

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
                    api_error = self._response_error(context, response, attempts=attempt)
                    self._log_api_error(api_error, operation=operation)
                    response.close()
                    raise self._transform_api_error(api_error)
            response.close()
            return self._json_response(response, payload, attempts=attempt)

        raise AssertionError("retry loop must return or raise")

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
