from __future__ import annotations

from collections.abc import Generator, Iterator, Mapping
from dataclasses import replace
import logging
import ssl
import traceback

import httpx
import pytest

from datalens_sdk import (
    DEFAULT_RETRY_POLICY,
    APIErrorContext,
    BadRequestError,
    ConflictError,
    DataLensClientYC,
    DataLensConfigurationError,
    DataLensHTTPClient,
    DataLensTransportError,
    ForbiddenError,
    LockedError,
    NotFoundError,
    RateLimitError,
    ResponseAcceptancePredicate,
    RetryPolicy,
    ServerError,
    StatusMapTransformer,
)
from datalens_sdk.api.connection import ConnectionAPI
from datalens_sdk.api.dataset import DatasetAPI
from datalens_sdk.http import TRANSIENT_RETRY_POLICY, retry_after_seconds


def test_retry_policy_validates_and_calculates_capped_backoff() -> None:
    policy = RetryPolicy(max_attempts=4, backoff_factor=0.25, max_backoff=0.4, jitter="none")

    assert RetryPolicy() == DEFAULT_RETRY_POLICY
    assert DEFAULT_RETRY_POLICY.max_attempts == 1
    assert DEFAULT_RETRY_POLICY.total_timeout == 100.0
    assert DEFAULT_RETRY_POLICY.request_timeout == 30.0
    assert DEFAULT_RETRY_POLICY.connect_timeout == 30.0
    assert [policy.backoff_before_attempt(attempt) for attempt in range(1, 5)] == [0.0, 0.25, 0.4, 0.4]
    assert policy.retryable_status_codes == frozenset({408, 429, 500, 502, 503, 504, 521})
    assert policy.can_retry_error(503)
    assert not policy.can_retry_error(505)
    with pytest.raises(ValueError, match="max_attempts"):
        RetryPolicy(max_attempts=0)
    with pytest.raises(ValueError, match="total_timeout"):
        RetryPolicy(total_timeout=0)
    with pytest.raises(ValueError, match="request_timeout"):
        RetryPolicy(request_timeout=0)
    with pytest.raises(ValueError, match="connect_timeout"):
        RetryPolicy(connect_timeout=0)
    with pytest.raises(ValueError, match="backoff_factor"):
        RetryPolicy(backoff_factor=-0.1)
    with pytest.raises(ValueError, match="max_backoff"):
        RetryPolicy(max_backoff=-0.1)
    with pytest.raises(ValueError, match="total_timeout"):
        RetryPolicy(total_timeout=float("nan"))
    with pytest.raises(ValueError, match="max_backoff"):
        RetryPolicy(max_backoff=float("inf"))
    with pytest.raises(ValueError, match="jitter"):
        RetryPolicy(jitter="other")  # type: ignore[arg-type]
    assert policy.backoff_before_attempt(2000) == 0.4


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504, 521])
def test_read_rpc_retries_transient_response_and_sets_canonical_headers(
    status: int,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    requests: list[httpx.Request] = []
    responses = [
        httpx.Response(status, json={"message": "temporarily unavailable"}),
        httpx.Response(200, json={"id": "dataset-1", "dataset": {}}),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return responses.pop(0)

    monkeypatch.setattr("datalens_sdk.http.time.sleep", lambda _: None)
    caplog.set_level(logging.DEBUG, logger="datalens_sdk.http")

    with DataLensHTTPClient(
        installation="yacloud",
        sdk_version="1.2.3",
        api_version="42",
        base_url="https://example.test",
        transport=httpx.MockTransport(handler),
    ) as http_client:
        payload = DatasetAPI(http_client).get("dataset-1")

    assert payload["id"] == "dataset-1"
    assert len(requests) == 2
    assert requests[0].headers["user-agent"] == "datalens-sdk/1.2.3 (yacloud)"
    assert requests[0].headers["x-dl-api-version"] == "42"
    assert "Retrying DataLens request after response" in caplog.text
    assert "operation=getDataset" in caplog.text


def test_client_override_applies_only_to_the_transient_policy_marker() -> None:
    def unavailable(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, headers={"Retry-After": "0"})

    with DataLensHTTPClient(
        installation="yacloud",
        sdk_version="test",
        base_url="https://test",
        transport=httpx.MockTransport(unavailable),
        transient_retry_policy=RetryPolicy(max_attempts=1),
    ) as client:
        with pytest.raises(ServerError) as marked:
            DatasetAPI(client).get("dataset-1")
        with pytest.raises(ServerError) as explicit:
            client.post_json(
                "/rpc/getDataset", {"datasetId": "dataset-1"}, retry_policy=replace(TRANSIENT_RETRY_POLICY)
            )

    assert marked.value.context.attempts == 1
    assert explicit.value.context.attempts == TRANSIENT_RETRY_POLICY.max_attempts


def test_request_hook_transport_error_propagates_unchanged_without_limiter() -> None:
    failure = DataLensTransportError(method="GET", url="https://auth.test/token", attempts=2, reason="timeout")

    def before_send(request: httpx.Request | httpx.Response) -> None:
        raise failure

    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="test",
            base_url="https://test",
            transport=httpx.MockTransport(lambda request: pytest.fail("unexpected RPC")),
            event_hooks={"request": [before_send]},
        ) as client,
        pytest.raises(DataLensTransportError) as raised,
    ):
        DatasetAPI(client).get("dataset-1")

    assert raised.value is failure


def test_auth_timeouts_are_capped_per_request_without_changing_shared_defaults() -> None:
    defaults = httpx.Timeout(30).as_dict()
    reads: list[float] = []

    class Auth(httpx.Auth):
        def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
            request.extensions["timeout"] = defaults
            yield request

    def handle(request: httpx.Request) -> httpx.Response:
        reads.append(request.extensions["timeout"]["read"])
        return httpx.Response(200, json={})

    with DataLensHTTPClient(
        installation="enterprise",
        sdk_version="test",
        base_url="https://test",
        auth=Auth(),
        transport=httpx.MockTransport(handle),
    ) as client:
        for budget in (1, 30):
            client.post_json("/rpc/example", {}, retry_policy=RetryPolicy(total_timeout=budget))

    assert reads == [1, 30]


@pytest.mark.parametrize("signed_path", [None, "/rpc/getDataset", "/proxy/rpc/getDataset"])
def test_auth_refresh_requests_are_independent_of_rpc_retry_timing(
    monkeypatch: pytest.MonkeyPatch, signed_path: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[str] = []
    sleeps: list[float] = []

    class RefreshAuth(httpx.Auth):
        def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
            extensions = request.extensions if signed_path else None
            yield httpx.Request("POST", "https://auth.test/token", extensions=extensions)
            if signed_path:
                url = request.url.copy_with(path=signed_path).copy_add_param("signature", "signed-query")
                request = httpx.Request(request.method, url, headers=request.headers, content=request.content)
                if signed_path.startswith("/proxy"):
                    request.extensions["timeout"] = {"read": 90.0, "connect": 1.0}
            yield request

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/token":
            return httpx.Response(200, headers={"Retry-After": "1000"})
        assert request.extensions["timeout"]["read"] == 30
        if signed_path and signed_path.startswith("/proxy"):
            assert request.extensions["timeout"]["connect"] == 1
        if len(calls) == 2:
            return httpx.Response(429, headers={"Retry-After": "3"})
        return httpx.Response(403, headers={"x-request-id": "denied"})

    caplog.set_level(logging.DEBUG, logger="datalens_sdk.http")
    monkeypatch.setattr("datalens_sdk.http.time.sleep", sleeps.append)
    monkeypatch.setattr("datalens_sdk.http.time.perf_counter", lambda: 0.0)
    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="test",
            base_url="https://example.test",
            auth=RefreshAuth(),
            transport=httpx.MockTransport(handle),
        ) as client,
        pytest.raises(ForbiddenError) as raised,
    ):
        DatasetAPI(client).get("dataset-1")

    assert calls == ["/token", signed_path or "/rpc/getDataset"] * 2
    assert sleeps == [3.0]
    assert raised.value.context.request_url == "https://example.test/rpc/getDataset"
    assert raised.value.context.request_id == "denied"
    assert raised.value.context.attempts == 2
    assert "signed-query" not in "".join(traceback.format_exception(raised.value))
    for record in caplog.records:
        if record.name.startswith("datalens_sdk."):
            assert "signed-query" not in record.getMessage()


@pytest.mark.parametrize(
    "header",
    [None, "-1", "later", "nan", "inf", "1_000", "1 Jan 2050 00:00:00 nonsense", "Thu, 01 Jan 1970 00:00:24 GMT junk"],
)
def test_invalid_retry_after_is_ignored(header: str | None) -> None:
    assert retry_after_seconds(header) is None


@pytest.mark.parametrize(
    "header",
    ["Thu, 01 Jan 1970 00:00:24 GMT", "Thursday, 01-Jan-70 00:00:24 GMT", "Thu Jan  1 00:00:24 1970"],
)
def test_retry_after_accepts_http_dates(monkeypatch: pytest.MonkeyPatch, header: str) -> None:
    monkeypatch.setattr("datalens_sdk.http.time.time", lambda: 2.0)
    assert retry_after_seconds(header) == 22.0
    assert retry_after_seconds(header, allow_date=False) is None


@pytest.mark.parametrize(
    ("status", "retry_after", "body_delay", "interrupted"),
    [
        (429, "24", 3.0, False),
        (503, "Thu, 01 Jan 1970 00:00:24 GMT", 3.0, False),
        (429, "24", 23.0, False),
        (503, "24", 3.0, True),
    ],
)
def test_retry_after_includes_response_hooks_and_body_reads(
    monkeypatch: pytest.MonkeyPatch, status: int, retry_after: str, body_delay: float, interrupted: bool
) -> None:
    now = 0.0
    starts: list[float] = []

    def advance(seconds: float) -> None:
        nonlocal now
        now += seconds

    def on_response(response: httpx.Request | httpx.Response) -> None:
        if len(starts) == 1:
            advance(2.0)

    def body() -> Iterator[bytes]:
        advance(body_delay)
        if interrupted:
            raise httpx.ReadError("interrupted after headers")
        yield b"{}"

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(now)
        if len(starts) == 1:
            return httpx.Response(status, headers={"Retry-After": retry_after}, content=body())
        assert request.extensions["timeout"]["read"] == 27.0 - now
        return httpx.Response(200, json={})

    monkeypatch.setattr("datalens_sdk.http.time.perf_counter", lambda: now)
    # A wall-clock adjustment after the headers must not move an HTTP-date deadline.
    monkeypatch.setattr("datalens_sdk.http.time.time", lambda: 0.0)
    monkeypatch.setattr("datalens_sdk.http.time.sleep", advance)
    with DataLensHTTPClient(
        installation="yacloud",
        sdk_version="test",
        base_url="https://example.test",
        transport=httpx.MockTransport(handle),
        event_hooks={"response": [on_response]},
        transient_retry_policy=RetryPolicy(max_attempts=2, total_timeout=27, jitter="none"),
    ) as client:
        DatasetAPI(client).get("dataset-1")

    assert starts == [0.0, max(24.0, 2.0 + body_delay)]


def test_transient_errors_use_full_jitter_without_an_applicable_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    windows: list[tuple[float, float]] = []

    def sample(low: float, high: float) -> float:
        windows.append((low, high))
        return (low + high) / 2

    monkeypatch.setattr("datalens_sdk.http.time.sleep", sleeps.append)
    monkeypatch.setattr("datalens_sdk.http.random.uniform", sample)
    responses = [
        httpx.Response(429, headers={"Retry-After": "later"}),
        httpx.Response(500, headers={"Retry-After": "24"}),
        httpx.Response(200, json={}),
    ]
    with DataLensHTTPClient(
        installation="yacloud",
        sdk_version="test",
        base_url="https://example.test",
        transport=httpx.MockTransport(lambda request: responses.pop(0)),
    ) as client:
        DatasetAPI(client).get("dataset-1")

    assert windows == [(0, 1), (0, 2)]
    assert sleeps == [0.5, 1]


@pytest.mark.parametrize(("respect", "wait"), [(True, 24), (False, 5)])
def test_retry_after_respects_one_argument_backoff_overrides(
    monkeypatch: pytest.MonkeyPatch, respect: bool, wait: float
) -> None:
    class CustomPolicy(RetryPolicy):
        def backoff_before_attempt(self, attempt: int) -> float:
            return 5.0 * (attempt - 1)

    sleeps: list[float] = []
    monkeypatch.setattr("datalens_sdk.http.time.sleep", sleeps.append)
    monkeypatch.setattr("datalens_sdk.http.time.perf_counter", lambda: 0.0)
    responses = [httpx.Response(503, headers={"Retry-After": "24"}), httpx.Response(503), httpx.Response(200, json={})]
    with DataLensHTTPClient(
        installation="yacloud",
        sdk_version="test",
        base_url="https://example.test",
        transport=httpx.MockTransport(lambda request: responses.pop(0)),
        transient_retry_policy=CustomPolicy(max_attempts=3, respect_retry_after=respect),
    ) as client:
        DatasetAPI(client).get("dataset-1")
    assert sleeps == [wait, 10.0]


@pytest.mark.parametrize("header", ["100", "Thu, 01 Jan 1970 00:01:40 GMT"])
def test_retry_after_outside_the_budget_preserves_the_original_error(
    monkeypatch: pytest.MonkeyPatch, header: str
) -> None:
    now = 0.0

    def on_response(response: httpx.Request | httpx.Response) -> None:
        nonlocal now
        now += 5.0

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"Retry-After": header, "x-request-id": "limited"},
            json={"code": "ERR.RATE_LIMIT", "message": "slow down"},
        )

    monkeypatch.setattr("datalens_sdk.http.time.time", lambda: now)
    monkeypatch.setattr("datalens_sdk.http.time.perf_counter", lambda: now)
    monkeypatch.setattr("datalens_sdk.http.time.sleep", lambda delay: pytest.fail("unexpected sleep"))
    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="test",
            base_url="https://example.test",
            transport=httpx.MockTransport(handle),
            event_hooks={"response": [on_response]},
        ) as client,
        pytest.raises(RateLimitError) as raised,
    ):
        DatasetAPI(client).get("dataset-1")

    assert raised.value.context.attempts == 1
    assert raised.value.context.retry_after == 100
    assert raised.value.context.request_id == "limited"
    assert raised.value.context.code == "ERR.RATE_LIMIT"


@pytest.mark.parametrize(("status", "error"), [(503, ServerError), (429, RateLimitError)])
def test_mutating_rpc_is_not_retried_and_logs_no_request_body(
    caplog: pytest.LogCaptureFixture, status: int, error: type[Exception]
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status, headers={"Retry-After": "7"}, json={"message": "failed"})

    caplog.set_level(logging.DEBUG, logger="datalens_sdk.http")
    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="1.2.3",
            api_version="2",
            base_url="https://example.test",
            transport=httpx.MockTransport(handler),
        ) as http_client,
        pytest.raises(error, match="failed"),
    ):
        DatasetAPI(http_client).create({"secret": "must-not-be-logged"})

    assert len(requests) == 1
    assert requests[0].extensions["timeout"] == {
        "connect": 30.0,
        "read": 30.0,
        "write": 30.0,
        "pool": 30.0,
    }
    assert "must-not-be-logged" not in caplog.text
    assert "Retrying DataLens request" not in caplog.text


@pytest.mark.parametrize(
    ("total_timeout", "expected_connect_timeout", "expected_request_timeout"),
    [(100.0, 5.0, 20.0), (7.0, 5.0, 7.0), (3.0, 3.0, 3.0)],
)
def test_retry_policy_applies_distinct_request_and_connect_timeouts(
    total_timeout: float, expected_connect_timeout: float, expected_request_timeout: float
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={})

    with DataLensHTTPClient(
        installation="yacloud",
        sdk_version="1.2.3",
        api_version="2",
        base_url="https://example.test",
        transport=httpx.MockTransport(handler),
    ) as http_client:
        http_client.post_json(
            "/rpc/getConnection",
            {},
            retry_policy=RetryPolicy(total_timeout=total_timeout, request_timeout=20.0, connect_timeout=5.0),
        )

    assert requests[0].extensions["timeout"] == {
        "connect": expected_connect_timeout,
        "read": expected_request_timeout,
        "write": expected_request_timeout,
        "pool": expected_request_timeout,
    }


def test_retry_attempt_timeouts_are_capped_by_remaining_total_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 0.0
    requests: list[httpx.Request] = []

    def perf_counter() -> float:
        return now

    def sleep(delay: float) -> None:
        nonlocal now
        now += delay

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal now
        requests.append(request)
        if len(requests) == 1:
            now += 75.0
            return httpx.Response(503, json={"message": "temporarily unavailable"})
        return httpx.Response(200, json={})

    monkeypatch.setattr("datalens_sdk.http.time.perf_counter", perf_counter)
    monkeypatch.setattr("datalens_sdk.http.time.sleep", sleep)

    with DataLensHTTPClient(
        installation="yacloud",
        sdk_version="1.2.3",
        api_version="2",
        base_url="https://example.test",
        transport=httpx.MockTransport(handler),
    ) as http_client:
        http_client.post_json(
            "/rpc/getConnection",
            {},
            retry_policy=RetryPolicy(max_attempts=2, backoff_factor=0.1, jitter="none"),
        )

    assert len(requests) == 2
    assert requests[0].extensions["timeout"] == {
        "connect": 30.0,
        "read": 30.0,
        "write": 30.0,
        "pool": 30.0,
    }
    assert requests[1].extensions["timeout"] == pytest.approx(
        {
            "connect": 24.9,
            "read": 24.9,
            "write": 24.9,
            "pool": 24.9,
        }
    )


def test_exhausted_total_timeout_prevents_another_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 0.0
    requests: list[httpx.Request] = []

    def perf_counter() -> float:
        return now

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal now
        requests.append(request)
        now = 100.0
        return httpx.Response(503, json={"message": "temporarily unavailable"})

    monkeypatch.setattr("datalens_sdk.http.time.perf_counter", perf_counter)

    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="1.2.3",
            api_version="2",
            base_url="https://example.test",
            transport=httpx.MockTransport(handler),
        ) as http_client,
        pytest.raises(ServerError) as exc_info,
    ):
        http_client.post_json(
            "/rpc/getConnection",
            {},
            retry_policy=RetryPolicy(max_attempts=2),
        )

    assert len(requests) == 1
    assert exc_info.value.context.attempts == 1


def test_conflict_status_is_not_retried_even_for_read_rpc() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            423,
            json={"code": "ERR.LOCKED", "message": "locked"},
            headers={"x-request-id": "request-423"},
        )

    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="1.2.3",
            api_version="2",
            base_url="https://example.test",
            transport=httpx.MockTransport(handler),
        ) as http_client,
        pytest.raises(LockedError) as exc_info,
    ):
        DatasetAPI(http_client).get("dataset-1")

    assert len(requests) == 1
    assert exc_info.value.context.request_method == "POST"
    assert exc_info.value.context.request_id == "request-423"
    assert exc_info.value.context.attempts == 1
    assert "request=POST https://example.test/rpc/getDataset" in str(exc_info.value)


@pytest.mark.parametrize("status", [501, 505])
def test_unlisted_server_status_is_not_retried_for_read_rpc(status: int) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status, json={"message": "HTTP version not supported"})

    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="1.2.3",
            api_version="2",
            base_url="https://example.test",
            transport=httpx.MockTransport(handler),
        ) as http_client,
        pytest.raises(ServerError, match="HTTP version not supported"),
    ):
        DatasetAPI(http_client).get("dataset-1")

    assert len(requests) == 1


@pytest.mark.parametrize("base_url", ["https://example.test", "https://example.test/prefix"])
def test_transport_errors_retry_then_raise_typed_context(
    base_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        raise httpx.ConnectError("network down", request=request)

    sleeps: list[float] = []
    monkeypatch.setattr("datalens_sdk.http.random.uniform", lambda low, high: high)
    monkeypatch.setattr("datalens_sdk.http.time.sleep", sleeps.append)
    caplog.set_level(logging.WARNING, logger="datalens_sdk.http")

    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="1.2.3",
            api_version="2",
            base_url=base_url,
            transport=httpx.MockTransport(handler),
        ) as http_client,
        pytest.raises(DataLensTransportError) as exc_info,
    ):
        DatasetAPI(http_client).get("dataset-1")

    assert len(requests) == 3
    assert sleeps == [1.0, 2.0]
    assert exc_info.value.method == "POST"
    expected_url = f"{base_url}/rpc/getDataset"
    assert exc_info.value.url == expected_url
    assert [str(request.url) for request in requests] == [expected_url] * 3
    assert f"url={expected_url}" in caplog.text
    assert exc_info.value.attempts == 3
    assert exc_info.value.reason == "network down"
    assert caplog.text.count("Retrying DataLens request after transport error") == 2
    assert "DataLens transport failed" in caplog.text


@pytest.mark.parametrize(
    ("error", "attempts"),
    [
        (httpx.ReadTimeout, 3),
        (httpx.ReadError, 3),
        (httpx.RemoteProtocolError, 3),
        (httpx.LocalProtocolError, 1),
        (httpx.UnsupportedProtocol, 1),
        (httpx.ProxyError, 1),
    ],
)
def test_only_transient_transport_errors_are_retried(error: type[httpx.TransportError], attempts: int) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise error("failed", request=request)

    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="test",
            base_url="https://example.test",
            transport=httpx.MockTransport(handle),
            transient_retry_policy=RetryPolicy(max_attempts=3, backoff_factor=0),
        ) as client,
        pytest.raises(DataLensTransportError) as raised,
    ):
        DatasetAPI(client).get("dataset-1")

    assert raised.value.attempts == attempts
    assert isinstance(raised.value.__cause__, error)


def test_certificate_verification_failure_is_not_transient() -> None:
    cause = OSError("TLS handshake failed")
    cause.__cause__ = ssl.SSLCertVerificationError("expired")
    error = httpx.ConnectError("connection failed")
    error.__cause__ = cause
    assert not RetryPolicy(max_attempts=3).can_retry_transport_error(error)


_RETRY_BAD_REQUEST = RetryPolicy(max_attempts=2, retryable_status_codes=frozenset({400}), backoff_factor=0)


def test_dataset_http_400_with_component_errors_is_accepted_before_retry(
    caplog: pytest.LogCaptureFixture,
) -> None:
    component_errors = {"items": [{"code": "ERR.DATASET.SOURCE", "message": "source failed"}]}
    responses = [httpx.Response(400, json={"dataset": {"component_errors": component_errors}}), httpx.Response(403)]
    caplog.set_level(logging.WARNING, logger="datalens_sdk.http")

    with DataLensHTTPClient(
        installation="yacloud",
        sdk_version="1.2.3",
        api_version="2",
        base_url="https://example.test",
        transport=httpx.MockTransport(lambda request: responses.pop(0)),
        transient_retry_policy=_RETRY_BAD_REQUEST,
    ) as http_client:
        payload = DatasetAPI(http_client).get("dataset-1")

    assert payload == {"dataset": {"component_errors": component_errors}}
    assert len(responses) == 1
    assert caplog.text.count("Accepting DataLens error response as API payload") == 1
    assert "DataLens dataset component errors" not in caplog.text


def test_validate_dataset_http_400_error_envelope_is_unwrapped_and_logs_component_errors_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    component_errors = {
        "items": [
            {
                "type": "field",
                "id": "field-1",
                "errors": [
                    {
                        "code": "ERR.DS_API.FORMULA.UNKNOWN_FIELD_IN_FORMULA",
                        "message": "Unknown field found in formula: missing",
                    }
                ],
            }
        ]
    }
    validate_payload = {
        "savedId": "dataset-1",
        "revId": "dataset-1",
        "dataset": {
            "description": "Dataset with an invalid field",
            "component_errors": component_errors,
        },
    }
    responses = [
        httpx.Response(
            400,
            json={
                "code": "ERR.DS_API.VALIDATION.ERROR",
                "message": "Validation finished with errors.",
                "details": {"data": validate_payload},
            },
        ),
        httpx.Response(403),
    ]
    caplog.set_level(logging.WARNING, logger="datalens_sdk.http")

    with DataLensHTTPClient(
        installation="yacloud",
        sdk_version="1.2.3",
        api_version="2",
        base_url="https://example.test",
        transport=httpx.MockTransport(lambda request: responses.pop(0)),
        transient_retry_policy=_RETRY_BAD_REQUEST,
    ) as http_client:
        payload = DatasetAPI(http_client).validate({"datasetId": "dataset-1"})

    assert payload == validate_payload
    assert len(responses) == 1
    assert caplog.text.count("Accepting DataLens error response as API payload") == 1
    assert caplog.text.count("DataLens dataset component errors") == 1
    assert "operation=validateDataset" in caplog.text
    assert "ERR.DS_API.FORMULA.UNKNOWN_FIELD_IN_FORMULA" in caplog.text


def test_validate_dataset_http_400_without_component_errors_honors_retry_policy() -> None:
    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="1.2.3",
            api_version="2",
            base_url="https://example.test",
            transient_retry_policy=_RETRY_BAD_REQUEST,
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    400,
                    json={
                        "code": "ERR.DS_API.VALIDATION.ERROR",
                        "message": "Validation failed without a usable dataset.",
                        "details": {"data": {"dataset": {}}},
                    },
                )
            ),
        ) as http_client,
        pytest.raises(BadRequestError, match="Validation failed without a usable dataset") as raised,
    ):
        DatasetAPI(http_client).validate({"datasetId": "dataset-1"})

    assert raised.value.context.attempts == 2


def test_dataset_http_400_without_component_errors_still_raises() -> None:
    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="1.2.3",
            api_version="2",
            base_url="https://example.test",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(400, json={"dataset": {}, "message": "invalid dataset"})
            ),
        ) as http_client,
        pytest.raises(BadRequestError, match="invalid dataset"),
    ):
        DatasetAPI(http_client).get("dataset-1")


def test_unique_violation_http_400_raises_conflict_with_original_context() -> None:
    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="1.2.3",
            api_version="2",
            base_url="https://example.test",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    400,
                    json={
                        "code": "ERR.US.DB.UNIQUE_VIOLATION",
                        "message": "duplicate entry",
                        "details": {"entryId": "dataset-1"},
                    },
                    headers={"x-request-id": "request-unique"},
                )
            ),
        ) as http_client,
        pytest.raises(ConflictError) as exc_info,
    ):
        DatasetAPI(http_client).create({"name": "Sales"})

    assert exc_info.value.context.status_code == 400
    assert exc_info.value.context.code == "ERR.US.DB.UNIQUE_VIOLATION"
    assert exc_info.value.context.details == {"entryId": "dataset-1"}
    assert exc_info.value.context.request_url == "https://example.test/rpc/createDataset"
    assert exc_info.value.context.request_id == "request-unique"
    assert exc_info.value.context.request_method == "POST"
    assert exc_info.value.context.attempts == 1


def test_validation_error_preserves_array_details() -> None:
    details: list[object] = [
        {
            "code": "invalid_type",
            "expected": "string",
            "path": ["data", "sources", "updates", 0, "field", "avatar_id"],
        }
    ]
    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="1.2.3",
            api_version="3",
            base_url="https://example.test",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    400,
                    json={
                        "code": "VALIDATION_ERROR",
                        "message": "Invalid params",
                        "details": details,
                    },
                )
            ),
        ) as http_client,
        pytest.raises(BadRequestError) as exc_info,
    ):
        ConnectionAPI(http_client).get("connection-1")

    assert exc_info.value.context.details == details


def test_non_dataset_http_400_still_raises() -> None:
    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="1.2.3",
            api_version="2",
            base_url="https://example.test",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    400,
                    json={"dataset": {"component_errors": {"items": []}}, "message": "bad connection"},
                )
            ),
        ) as http_client,
        pytest.raises(BadRequestError, match="bad connection"),
    ):
        ConnectionAPI(http_client).get("connection-1")


class _ClientLevelError(Exception):
    def __init__(self, context: APIErrorContext) -> None:
        self.context = context
        super().__init__(context.message)


def test_http_client_uses_its_error_transformer() -> None:
    client_transformer = StatusMapTransformer(status_map={404: _ClientLevelError})

    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="1.2.3",
            api_version="2",
            base_url="https://example.test",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    404,
                    json={"code": "ERR.NOT_FOUND", "message": "missing"},
                )
            ),
            error_transformer=client_transformer,
        ) as http_client,
        pytest.raises(_ClientLevelError) as exc_info,
    ):
        http_client.post_json_object("/rpc/getConnection", {})

    assert exc_info.value.context.code == "ERR.NOT_FOUND"


def test_high_level_client_uses_sdk_error_transformer() -> None:
    with (
        DataLensClientYC(
            auth=None,
            base_url="https://example.test",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    404,
                    json={"code": "ERR.NOT_FOUND", "message": "missing"},
                )
            ),
        ) as client,
        pytest.raises(NotFoundError),
    ):
        client.get.connection(by_id="missing")


class _InjectedHTTPClient:
    def __init__(self) -> None:
        self.closed = False
        self.paths: list[str] = []

    def post_json(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: RetryPolicy = DEFAULT_RETRY_POLICY,
        accept_response: ResponseAcceptancePredicate | None = None,
    ) -> object | None:
        self.paths.append(path)
        return self.post_json_object(
            path,
            body,
            retry_policy=retry_policy,
            accept_response=accept_response,
        )

    def post_json_object(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: RetryPolicy = DEFAULT_RETRY_POLICY,
        accept_response: ResponseAcceptancePredicate | None = None,
    ) -> dict[str, object]:
        self.paths.append(path)
        return {"id": "connection-1", "type": "postgres", "name": "Postgres"}

    def close(self) -> None:
        self.closed = True


class _ClosingTransport(httpx.BaseTransport):
    def __init__(self) -> None:
        self.closed = False

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    def close(self) -> None:
        self.closed = True


def test_sdk_client_injection_is_caller_owned_and_construction_options_are_exclusive() -> None:
    injected = _InjectedHTTPClient()

    with DataLensClientYC(http_client=injected) as client:
        connection = client.get.connection(by_id="connection-1")

    assert connection.id == "connection-1"
    assert injected.paths == ["/rpc/getConnection"]
    assert injected.closed is False

    with pytest.raises(DataLensConfigurationError, match="http_client cannot be combined"):
        DataLensClientYC(http_client=injected, auth=None)


def test_sdk_client_closes_automatically_created_transport() -> None:
    transport = _ClosingTransport()

    with DataLensClientYC(auth=None, transport=transport):
        pass

    assert transport.closed is True
