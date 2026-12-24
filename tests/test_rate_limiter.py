from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time

import httpx
import pytest

import datalens_sdk as dl


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def sleep(self, delay: float) -> None:
        assert delay > 0
        self.now += delay


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(time, "perf_counter", lambda: clock.now)
    monkeypatch.setattr(time, "sleep", clock.sleep)
    return clock


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> dl.DataLensHTTPClient:
    return dl.DataLensHTTPClient(
        installation="yacloud",
        sdk_version="test",
        base_url="https://datalens.test",
        transport=httpx.MockTransport(handler),
        rate_limiter=dl.RateLimiter(max_rps=8),
    )


@pytest.mark.parametrize("rate", [0.0, -1.0, float("inf"), float("nan")])
def test_rate_limiter_rejects_invalid_rates(rate: float) -> None:
    with pytest.raises(ValueError, match="max_rps"):
        dl.RateLimiter(max_rps=rate)


def test_rate_limiter_cannot_be_combined_with_an_injected_client() -> None:
    with (
        _client(lambda request: pytest.fail("unexpected request")) as client,
        pytest.raises(dl.DataLensConfigurationError, match="rate_limiter"),
    ):
        dl.DataLensClientYC(http_client=client, rate_limiter=dl.RateLimiter(max_rps=8))


@pytest.mark.parametrize("enabled", [False, True])
def test_permission_writes_share_the_read_retry_quota_without_being_replayed(clock: Clock, enabled: bool) -> None:
    calls: list[tuple[str, float]] = []
    responses = [
        httpx.Response(503),
        httpx.Response(200, json={"editable": False, "permissions": {}, "pendingPermissions": {}}),
        httpx.Response(429, headers={"Retry-After": "24"}),
        httpx.Response(200, json={"editable": True, "permissions": {}, "pendingPermissions": {}}),
    ]

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, clock.now))
        return responses.pop(0)

    with dl.DataLensClientYC(
        auth=None,
        transport=httpx.MockTransport(handle),
        transient_retry_policy=dl.RetryPolicy(max_attempts=2, backoff_factor=0),
        rate_limiter=dl.RateLimiter(max_rps=8) if enabled else None,
    ) as client:
        acl = client.permissions.entry_acl
        assert acl.get(entry_id="entry-1").editable is False
        with pytest.raises(dl.RateLimitError):
            acl.modify(entry_id="entry-1", diff=dl.EntryPermissionsDiff())
        assert acl.get(entry_id="entry-1").editable is True

    assert calls == [
        ("/rpc/getPermissions", 0.0),
        ("/rpc/getPermissions", 0.125 if enabled else 0.0),
        ("/rpc/modifyPermissions", 0.250 if enabled else 0.0),
        ("/rpc/getPermissions", 24.250 if enabled else 0.0),
    ]


@pytest.mark.parametrize(("retry_after", "reset", "delay"), [("24", "2", 24.0), ("2", "12", 12.0)])
def test_retry_and_shared_cooldown_overlap_and_spacing_resumes(
    clock: Clock, retry_after: str, reset: str, delay: float
) -> None:
    starts: list[float] = []

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(clock.now)
        if len(starts) == 1:
            return httpx.Response(429, headers={"Retry-After": retry_after, "RateLimit-Reset": reset})
        return httpx.Response(200, json={})

    policy = dl.RetryPolicy(max_attempts=2, respect_retry_after=True)
    with _client(handle) as client:
        client.post_json("/rpc/getDashboard", {}, retry_policy=policy)
        client.post_json("/rpc/getPermissions", {})

    assert starts == [0.0, delay, delay + 0.125]


@pytest.mark.parametrize(("retry_after", "reset"), [("24", "2"), ("22", "24")])
def test_slow_response_hook_does_not_restart_the_shared_wait(clock: Clock, retry_after: str, reset: str) -> None:
    starts: list[float] = []

    def on_response(response: httpx.Request | httpx.Response) -> None:
        if len(starts) == 1:
            clock.sleep(5.0)

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(clock.now)
        if len(starts) == 1:
            return httpx.Response(429, headers={"Retry-After": retry_after, "RateLimit-Reset": reset})
        assert request.extensions["timeout"]["read"] == 3.0
        return httpx.Response(200, json={})

    with dl.DataLensHTTPClient(
        installation="yacloud",
        sdk_version="test",
        base_url="https://datalens.test",
        transport=httpx.MockTransport(handle),
        event_hooks={"response": [on_response]},
        rate_limiter=dl.RateLimiter(max_rps=8),
    ) as client:
        client.post_json("/rpc/getDashboard", {}, retry_policy=dl.RetryPolicy(max_attempts=2, total_timeout=27))

    assert starts == [0.0, 24.0]


def test_short_budgets_leave_shared_pause_and_original_error_intact(clock: Clock) -> None:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(429, headers={"Retry-After": "2", "RateLimit-Reset": "12", "x-request-id": "r1"})
        return httpx.Response(200, json={})

    policy = dl.RetryPolicy(max_attempts=2, total_timeout=5, respect_retry_after=True)
    with _client(handle) as client:
        with pytest.raises(dl.RateLimitError) as rejected:
            client.post_json("/rpc/getDashboard", {}, retry_policy=policy)
        assert rejected.value.context.attempts == 1
        assert rejected.value.context.request_id == "r1"
        assert rejected.value.context.retry_after == 2.0
        with pytest.raises(dl.DataLensTransportError) as skipped:
            client.post_json("/rpc/getDashboard", {}, retry_policy=policy)
        assert skipped.value.attempts == 0
        assert len(requests) == 1
        assert clock.now == 0.0
        client.post_json("/rpc/getDashboard", {}, retry_policy=dl.RetryPolicy(total_timeout=15))

    assert clock.now == 12.0
    assert len(requests) == 2
    assert requests[1].extensions["timeout"] == {"connect": 3.0, "read": 3.0, "write": 3.0, "pool": 3.0}


def test_transport_retries_also_consume_slots(clock: Clock) -> None:
    starts: list[float] = []

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(clock.now)
        raise httpx.ReadTimeout("interrupted", request=request)

    policy = dl.RetryPolicy(max_attempts=3, total_timeout=0.25, backoff_factor=0)
    with _client(handle) as client, pytest.raises(dl.DataLensTransportError) as raised:
        client.post_json("/rpc/getDashboard", {}, retry_policy=policy)

    assert starts == [0.0, 0.125]
    assert raised.value.attempts == 2
    assert raised.value.reason == "interrupted"


@pytest.mark.parametrize("late_quota", [False, True])
def test_late_response_accounts_for_other_threads_and_cannot_shorten_a_pause(clock: Clock, late_quota: bool) -> None:
    starts: list[float] = []
    first_started = Event()
    release_first = Event()

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(clock.now)
        if len(starts) == 1:
            first_started.set()
            assert release_first.wait(timeout=5)
            if late_quota:
                return httpx.Response(200, headers={"RateLimit-Remaining": "1", "RateLimit-Reset": "24"}, json={})
            return httpx.Response(429, headers={"Retry-After": "2"})
        if len(starts) == 2 and not late_quota:
            return httpx.Response(429, headers={"Retry-After": "24"})
        return httpx.Response(200, json={})

    with _client(handle) as client, ThreadPoolExecutor(max_workers=1) as pool:

        def post() -> None:
            if late_quota:
                client.post_json("/rpc/getDashboard", {})
            else:
                with pytest.raises(dl.RateLimitError):
                    client.post_json("/rpc/getDashboard", {})

        pending = pool.submit(post)
        try:
            assert first_started.wait(timeout=5)
            post()
        finally:
            release_first.set()
        pending.result(timeout=5)
        client.post_json("/rpc/getDashboard", {})

    assert starts == [0.0, 0.125, 24.125]


@pytest.mark.parametrize(
    ("remaining", "reset", "third_start"), [("1", "12", 12.0), ("?", "12", 0.25), ("0", "?", 0.25)]
)
def test_local_starts_decrement_a_known_remaining_quota(
    clock: Clock, remaining: str, reset: str, third_start: float
) -> None:
    starts: list[float] = []

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(clock.now)
        headers = {"RateLimit-Remaining": remaining, "RateLimit-Reset": reset} if len(starts) == 1 else {}
        return httpx.Response(200, headers=headers, json={})

    with _client(handle) as client:
        for _ in range(3):
            client.post_json("/rpc/getDashboard", {})

    assert starts == [0.0, 0.125, third_start]


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("reset", [4.5, 12.0])
def test_screenshot_rejection_survives_a_longer_shared_pause(
    clock: Clock, monkeypatch: pytest.MonkeyPatch, wrapped: bool, reset: float
) -> None:
    monkeypatch.setattr(time, "monotonic", lambda: clock.now)
    starts: list[float] = []

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(clock.now)
        if request.url.path == "/rpc/getDashScreenshot":
            return httpx.Response(
                200 if wrapped else 429,
                headers={"Retry-After": "2", "RateLimit-Reset": str(reset), "x-request-id": "render"},
                json={"status": 429, "code": "ERR.RATE_LIMIT", "message": "slow down"},
            )
        return httpx.Response(200, json={"entry": {"entryId": "dash-1", "key": "/Reports/Sales", "data": {}}})

    with dl.DataLensClientYC(
        auth=None, transport=httpx.MockTransport(handle), rate_limiter=dl.RateLimiter(max_rps=8)
    ) as client:
        dashboard = client.get.dashboard(by_id="dash-1")
        with pytest.raises(dl.RateLimitError) as error:
            dashboard.screenshot(timeout=5)
        assert error.value.context.request_id == "render"
        assert error.value.context.retry_after == 2
        client.get.dashboard(by_id="dash-1")

    assert starts == [0.0, 0.125, 0.125 + reset]


def test_waiter_checks_for_a_new_cooldown_before_sending(clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    starts: list[float] = []
    first_started = Event()
    waiting = Event()
    resume = Event()

    def sleep(delay: float) -> None:
        if not waiting.is_set():
            waiting.set()
            assert resume.wait(timeout=5)
        clock.sleep(delay)

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(clock.now)
        if len(starts) == 1:
            first_started.set()
            assert waiting.wait(timeout=5)
            return httpx.Response(429, headers={"Retry-After": "24"})
        return httpx.Response(200, json={})

    monkeypatch.setattr(time, "sleep", sleep)
    with _client(handle) as client, ThreadPoolExecutor(max_workers=2) as pool:
        initial = pool.submit(client.post_json, "/rpc/getDashboard", {})
        assert first_started.wait(timeout=5)
        later = pool.submit(client.post_json, "/rpc/getPermissions", {})
        try:
            with pytest.raises(dl.RateLimitError):
                initial.result(timeout=5)
        finally:
            resume.set()
        later.result(timeout=5)

    assert starts == [0.0, 24.0]


def test_slow_auth_cannot_bunch_up_sends(clock: Clock) -> None:
    starts: list[float] = []

    class SlowAuth(dl.NoAuthProvider):
        def get_headers(self) -> dict[str, str]:
            clock.now = max(clock.now, 5.0)
            return {}

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(clock.now)
        return httpx.Response(200, json={"entry": {"entryId": "dash-1", "key": "/Reports/Sales", "data": {}}})

    with dl.DataLensClientYC(
        auth=SlowAuth(), transport=httpx.MockTransport(handle), rate_limiter=dl.RateLimiter(max_rps=8)
    ) as client:
        for _ in range(2):
            client.get.dashboard(by_id="dash-1")

    assert starts == [5.0, 5.125]


def test_limiter_can_be_shared_explicitly_across_clients(clock: Clock) -> None:
    starts: list[float] = []
    limiter = dl.RateLimiter(max_rps=1)

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(clock.now)
        if len(starts) == 1:
            return httpx.Response(200, headers={"RateLimit-Remaining": "0", "RateLimit-Reset": "12"}, json={})
        return httpx.Response(200, json={})

    def client(rate_limiter: dl.RateLimiter) -> dl.DataLensHTTPClient:
        return dl.DataLensHTTPClient(
            installation="yacloud",
            sdk_version="test",
            base_url="https://datalens.test",
            transport=httpx.MockTransport(handle),
            rate_limiter=rate_limiter,
        )

    with client(limiter) as first, client(limiter) as second, client(dl.RateLimiter(max_rps=1)) as independent:
        first.post_json("/rpc/getDashboard", {})
        independent.post_json("/rpc/getDashboard", {})
        second.post_json("/rpc/getDashboard", {})
        first.post_json("/rpc/getDashboard", {})

    assert starts == [0, 0, 12, 13]


@pytest.mark.parametrize("first_finishes_early", [False, True])
def test_quota_covers_earlier_sends_that_reach_the_server_later(clock: Clock, first_finishes_early: bool) -> None:
    starts: list[float] = []
    first_started = Event()
    release_first = Event()
    first_done = Event()

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(clock.now)
        if len(starts) == 1:
            first_started.set()
            assert release_first.wait(timeout=5)
        elif len(starts) == 2:
            # The server processed the second send first. The first can consume
            # the last slot even if its response arrives before these headers.
            headers = {"RateLimit-Remaining": "1", "RateLimit-Reset": "12"}
            if first_finishes_early:
                release_first.set()
                assert first_done.wait(timeout=5)
            return httpx.Response(200, headers=headers, json={})
        return httpx.Response(200, json={})

    with _client(handle) as client, ThreadPoolExecutor(max_workers=1) as pool:

        def first() -> None:
            client.post_json("/rpc/getDashboard", {})
            first_done.set()

        pending = pool.submit(first)
        try:
            assert first_started.wait(timeout=5)
            client.post_json("/rpc/getDashboard", {})
            with pytest.raises(dl.DataLensTransportError) as skipped:
                client.post_json("/rpc/getDashboard", {}, retry_policy=dl.RetryPolicy(total_timeout=1))
            assert skipped.value.attempts == 0
        finally:
            release_first.set()
        pending.result(timeout=5)
        client.post_json("/rpc/getDashboard", {})

    assert starts == [0, 0.125, 12.125]


@pytest.mark.parametrize("transport_error", [False, True])
def test_finished_sends_do_not_reduce_a_subsequent_quota(clock: Clock, transport_error: bool) -> None:
    starts: list[float] = []

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(clock.now)
        if len(starts) == 1:
            if transport_error:
                raise httpx.ReadTimeout("interrupted", request=request)
            return httpx.Response(429)
        headers = {"RateLimit-Remaining": "1", "RateLimit-Reset": "12"} if len(starts) == 2 else {}
        return httpx.Response(200, headers=headers, json={})

    with _client(handle) as client:
        with pytest.raises(dl.DataLensTransportError if transport_error else dl.RateLimitError):
            client.post_json("/rpc/getDashboard", {})
        for _ in range(3):
            client.post_json("/rpc/getDashboard", {})

    assert starts == [0, 0.125, 0.25, 12.125]


@pytest.mark.parametrize("headers", [{"Retry-After": "2", "RateLimit-Reset": "3.8"}, {"Retry-After": "3.8"}])
def test_slow_hook_after_screenshot_wait_cannot_use_the_render_reserve(
    clock: Clock, monkeypatch: pytest.MonkeyPatch, headers: dict[str, str]
) -> None:
    monkeypatch.setattr(time, "monotonic", lambda: clock.now)
    renders: list[float] = []

    def slow_hook(request: httpx.Request | httpx.Response) -> None:
        if renders:
            clock.sleep(0.6)

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rpc/getDashScreenshot":
            renders.append(clock.now)
            return httpx.Response(429, headers={**headers, "x-request-id": "render"})
        return httpx.Response(200, json={"entry": {"entryId": "dash-1", "key": "/Reports/Sales", "data": {}}})

    with dl.DataLensClientYC(
        auth=None,
        transport=httpx.MockTransport(handle),
        event_hooks={"request": [slow_hook]},
        rate_limiter=dl.RateLimiter(max_rps=8),
    ) as client:
        dashboard = client.get.dashboard(by_id="dash-1")
        with pytest.raises(dl.RateLimitError) as error:
            dashboard.screenshot(timeout=5)
    assert error.value.context.request_id == "render"
    assert renders == [0.125]


def test_expired_admission_does_not_spend_the_last_quota_slot(clock: Clock) -> None:
    starts: list[float] = []
    hooks = 0

    def expire(request: httpx.Request | httpx.Response) -> None:
        nonlocal hooks
        hooks += 1
        if hooks == 2:
            clock.sleep(1)

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(clock.now)
        return httpx.Response(200, headers={"RateLimit-Remaining": "1", "RateLimit-Reset": "60"}, json={})

    with dl.DataLensHTTPClient(
        installation="enterprise",
        sdk_version="test",
        base_url="https://datalens.test",
        transport=httpx.MockTransport(handle),
        event_hooks={"request": [expire]},
        rate_limiter=dl.RateLimiter(max_rps=8),
    ) as client:
        policy = dl.RetryPolicy(total_timeout=1)
        client.post_json("/rpc/getDashboard", {})
        with pytest.raises(dl.DataLensTransportError) as skipped:
            client.post_json("/rpc/getDashboard", {}, retry_policy=policy)
        assert skipped.value.attempts == 0
        client.post_json("/rpc/getDashboard", {}, retry_policy=policy)
    assert starts == [0, 1.125]


def test_immediate_screenshot_allows_an_explicit_subsecond_timeout(clock: Clock) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rpc/getDashScreenshot":
            assert request.extensions["timeout"]["read"] == 0.5
            return httpx.Response(200, json={"data": "YQ=="})
        return httpx.Response(200, json={"entry": {"entryId": "dash-1", "key": "/Reports/Sales", "data": {}}})

    with dl.DataLensClientYC(
        auth=None, transport=httpx.MockTransport(handle), rate_limiter=dl.RateLimiter(max_rps=8)
    ) as client:
        dashboard = client.get.dashboard(by_id="dash-1")
        clock.sleep(1)
        assert dashboard.screenshot(timeout=0.5).image == b"a"
