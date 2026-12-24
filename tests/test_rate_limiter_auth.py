from __future__ import annotations

from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time

import httpx
import pytest

import datalens_sdk as dl
from datalens_sdk.auth import _ExpiringToken


@pytest.fixture(autouse=True)
def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 0.0

    def sleep(delay: float) -> None:
        nonlocal now
        assert delay > 0
        now += delay

    monkeypatch.setattr(time, "perf_counter", lambda: now)
    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(time, "sleep", sleep)


def _client(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    auth: dl.AuthProviderProtocol | None = None,
    limiter: dl.RateLimiter | None = None,
    policy: dl.RetryPolicy | None = None,
) -> dl.DataLensClientYC:
    return dl.DataLensClientYC(
        auth=auth,
        transport=httpx.MockTransport(handler),
        rate_limiter=limiter or dl.RateLimiter(max_rps=8),
        transient_retry_policy=policy,
    )


def test_retry_refreshes_iam_token_after_long_cooldown() -> None:
    sends: list[tuple[float, str]] = []
    tokens = iter([_ExpiringToken("old", expires_at=65), _ExpiringToken("fresh", expires_at=3600)])

    class Auth(dl.YCIAMAuthProvider):
        def _fetch_token(self) -> _ExpiringToken:
            return next(tokens)

    def handle(request: httpx.Request) -> httpx.Response:
        sends.append((time.time(), request.headers["authorization"]))
        if len(sends) == 1:
            return httpx.Response(429, headers={"Retry-After": "70"})
        return httpx.Response(200, json={"editable": True, "permissions": {}, "pendingPermissions": {}})

    with _client(handle, auth=Auth(org_id="test")) as client:
        client.permissions.entry_acl.get(entry_id="entry-1")

    assert sends == [(0, "Bearer old"), (70, "Bearer fresh")]


@pytest.mark.parametrize(("phase", "change_auth"), [("auth", False), ("hook", False), ("hook", True)])
def test_late_cooldown_refreshes_provider_headers_without_replaying_hooks(phase: str, change_auth: bool) -> None:
    limiter = dl.RateLimiter(max_rps=1)
    sent, release = Event(), Event()
    auth_times: list[float] = []
    hook_times: list[float] = []
    sends: list[tuple[float, httpx.Headers]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sends.append((time.time(), request.headers))
        return httpx.Response(403)

    def reject(request: httpx.Request) -> httpx.Response:
        sent.set()
        assert release.wait(timeout=5)
        return httpx.Response(429, headers={"Retry-After": "70"})

    def finish_earlier_request() -> None:
        release.set()
        with pytest.raises(dl.RateLimitError):
            pending.result(timeout=5)

    class Auth(dl.NoAuthProvider):
        def get_headers(self) -> dict[str, str]:
            auth_times.append(time.time())
            if len(auth_times) == 1:
                if phase == "auth":
                    finish_earlier_request()
                return {"Authorization": "old"}
            return {"X-Api-Key": "new"}

    def on_request(request: httpx.Request | httpx.Response) -> None:
        hook_times.append(time.time())
        request.headers["x-hook"] = "keep"
        if change_auth:
            del request.headers["Authorization"]
        if phase == "hook":
            finish_earlier_request()

    with (
        _client(reject, limiter=limiter) as other,
        dl.DataLensClientYC(
            auth=Auth(),
            transport=httpx.MockTransport(handle),
            rate_limiter=limiter,
            event_hooks={"request": [on_request]},
        ) as client,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        pending = pool.submit(other.permissions.entry_acl.modify, entry_id="other", diff=dl.EntryPermissionsDiff())
        try:
            assert sent.wait(timeout=5)
            if change_auth:
                with pytest.raises(dl.DataLensConfigurationError, match="provider headers"):
                    client.permissions.entry_acl.modify(entry_id="entry-1", diff=dl.EntryPermissionsDiff())
                assert sends == []
            else:
                with pytest.raises(dl.ForbiddenError) as error:
                    client.permissions.entry_acl.modify(entry_id="entry-1", diff=dl.EntryPermissionsDiff())
                assert error.value.context.attempts == 1
                assert len(sends) == 1
                when, headers = sends[0]
                assert when == 71
                assert "authorization" not in headers
                assert headers["x-api-key"] == "new"
                assert headers["x-hook"] == "keep"
        finally:
            release.set()

    assert auth_times == [1, 71]
    assert hook_times == [1]


def test_extended_cooldown_exceeding_deadline_skips_credential_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    limiter = dl.RateLimiter(max_rps=1)
    auth_times: list[float] = []
    advance = time.sleep

    class Auth(dl.NoAuthProvider):
        def get_headers(self) -> dict[str, str]:
            auth_times.append(time.time())
            return {"Authorization": "original"}

    def on_request(request: httpx.Request | httpx.Response) -> None:
        limiter._observe(status_code=429, headers=httpx.Headers(), received_at=time.perf_counter(), retry_after=2)

    def extend_during_wait(delay: float) -> None:
        assert delay == 2
        advance(1)
        limiter._observe(status_code=429, headers=httpx.Headers(), received_at=time.perf_counter(), retry_after=10)
        advance(1)

    monkeypatch.setattr(time, "sleep", extend_during_wait)
    with (
        dl.DataLensClientYC(
            auth=Auth(),
            transport=httpx.MockTransport(lambda request: pytest.fail("unexpected RPC")),
            rate_limiter=limiter,
            transient_retry_policy=dl.RetryPolicy(total_timeout=5),
            event_hooks={"request": [on_request]},
        ) as client,
        pytest.raises(dl.DataLensTransportError) as error,
    ):
        client.permissions.entry_acl.get(entry_id="entry-1")

    assert error.value.attempts == 0
    assert auth_times == [0]
    assert time.time() == 2


@pytest.mark.parametrize("phase", ["auth", "request"])
def test_same_limiter_reentry_during_preparation_fails_before_either_send(phase: str) -> None:
    limiter = dl.RateLimiter(max_rps=1)
    sends: list[float] = []

    class Auth(dl.NoAuthProvider):
        def get_headers(self) -> dict[str, str]:
            if phase == "auth":
                other.permissions.entry_acl.get(entry_id="nested")
            return {}

    def on_request(request: httpx.Request | httpx.Response) -> None:
        if phase == "request":
            other.permissions.entry_acl.get(entry_id="nested")

    def handle(request: httpx.Request) -> httpx.Response:
        sends.append(time.time())
        return httpx.Response(200, json={"editable": True, "permissions": {}, "pendingPermissions": {}})

    with (
        _client(handle, limiter=limiter) as other,
        dl.DataLensClientYC(
            auth=Auth(),
            transport=httpx.MockTransport(handle),
            rate_limiter=limiter,
            event_hooks={"request": [on_request]},
        ) as outer,
    ):
        with pytest.raises(dl.DataLensConfigurationError, match="same rate_limiter"):
            outer.permissions.entry_acl.get(entry_id="outer")
        assert sends == []
        assert other.permissions.entry_acl.get(entry_id="after").editable
    assert sends == [0]


@pytest.mark.parametrize("phase", ["request", "response"])
def test_hook_can_use_an_independent_limiter_or_reuse_one_after_dispatch(phase: str) -> None:
    limiter = dl.RateLimiter(max_rps=1)
    sends: list[tuple[str, float]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sends.append((request.url.path, time.time()))
        return httpx.Response(200, json={"editable": True, "permissions": {}, "pendingPermissions": {}})

    def nested(request: httpx.Request | httpx.Response) -> None:
        other.post_json("/rpc/nested", {})

    with (
        dl.DataLensHTTPClient(
            installation="yacloud",
            sdk_version="test",
            base_url="https://datalens.test",
            transport=httpx.MockTransport(handle),
            rate_limiter=limiter if phase == "response" else dl.RateLimiter(max_rps=1),
        ) as other,
        dl.DataLensClientYC(
            auth=None,
            transport=httpx.MockTransport(handle),
            rate_limiter=limiter,
            event_hooks={phase: [nested]},
        ) as client,
    ):
        assert client.permissions.entry_acl.get(entry_id="outer").editable

    if phase == "request":
        assert sends == [("/rpc/nested", 0), ("/rpc/getPermissions", 0)]
    else:
        assert sends == [("/rpc/getPermissions", 0), ("/rpc/nested", 1)]


@pytest.mark.parametrize("custom_provider", [False, True])
def test_pacing_never_enables_basic_auth_from_url_credentials(custom_provider: bool) -> None:
    sends: list[tuple[bool, str | None]] = []

    class Auth(dl.NoAuthProvider):
        def get_headers(self) -> dict[str, str]:
            return {"X-Api-Key": "custom"}

    def handle(request: httpx.Request) -> httpx.Response:
        sends.append(("authorization" in request.headers, request.headers.get("x-api-key")))
        return httpx.Response(200, json={"editable": True, "permissions": {}, "pendingPermissions": {}})

    for limiter in (None, dl.RateLimiter(max_rps=1)):
        with dl.DataLensClientYC(
            auth=Auth() if custom_provider else None,
            base_url="https://demo:dummy@example.invalid",
            transport=httpx.MockTransport(handle),
            rate_limiter=limiter,
        ) as client:
            client.permissions.entry_acl.get(entry_id="entry-1")

    assert sends == [(False, "custom" if custom_provider else None)] * 2


def test_auth_timeout_does_not_discard_503_retry_deadline() -> None:
    starts: list[float] = []
    auth_times: list[float] = []

    class Auth(dl.NoAuthProvider):
        def get_headers(self) -> dict[str, str]:
            auth_times.append(time.time())
            if len(auth_times) == 2:
                raise httpx.ReadTimeout("token endpoint timeout")
            return {}

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(time.time())
        if len(starts) == 1:
            return httpx.Response(503, headers={"Retry-After": "20"})
        return httpx.Response(403)

    policy = dl.RetryPolicy(max_attempts=3, backoff_factor=0)
    with _client(handle, auth=Auth(), policy=policy) as client, pytest.raises(dl.ForbiddenError) as error:
        client.permissions.entry_acl.get(entry_id="entry-1")

    assert starts == [0, 20]
    assert auth_times == [0, 20, 20]
    assert error.value.context.attempts == 2


def test_auth_failures_observe_backoff_without_counting_rpc_sends() -> None:
    auth_times: list[float] = []

    class Auth(dl.NoAuthProvider):
        def get_headers(self) -> dict[str, str]:
            auth_times.append(time.time())
            raise httpx.ConnectError("token endpoint unavailable")

    policy = dl.RetryPolicy(max_attempts=3, backoff_factor=5, jitter="none")
    with (
        _client(lambda request: pytest.fail("unexpected RPC"), auth=Auth(), policy=policy) as client,
        pytest.raises(dl.DataLensTransportError) as error,
    ):
        client.permissions.entry_acl.get(entry_id="entry-1")

    assert auth_times == [0, 5, 15]
    assert error.value.attempts == 0
    assert error.value.reason == "token endpoint unavailable"


def test_limiter_preserves_explicit_basic_auth() -> None:
    sends: list[tuple[float, str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sends.append((time.time(), request.headers["authorization"].split()[0]))
        return httpx.Response(200, json={})

    with dl.DataLensHTTPClient(
        installation="enterprise",
        sdk_version="test",
        base_url="https://datalens.test",
        auth=httpx.BasicAuth("demo", "test"),
        transport=httpx.MockTransport(handle),
        rate_limiter=dl.RateLimiter(max_rps=1),
    ) as client:
        client.post_json("/rpc/getDashboard", {})
        client.post_json("/rpc/getDashboard", {})

    assert sends == [(0, "Basic"), (1, "Basic")]


def test_limiter_rejects_digest_auth_before_sending() -> None:
    with pytest.raises(dl.DataLensConfigurationError, match="auth"):
        dl.DataLensHTTPClient(
            installation="enterprise",
            sdk_version="test",
            base_url="https://datalens.test",
            auth=httpx.DigestAuth("demo", "test"),
            transport=httpx.MockTransport(lambda request: pytest.fail("unexpected request")),
            rate_limiter=dl.RateLimiter(max_rps=1),
        )


def test_limiter_rejects_untracked_custom_httpx_auth_before_sending() -> None:
    class SignedAuth(httpx.Auth):
        def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
            url = request.url.copy_with(path="/tenant" + request.url.path).copy_add_param("signature", "signed-query")
            yield httpx.Request(request.method, url, headers=request.headers, content=request.content)

    with pytest.raises(dl.DataLensConfigurationError, match="auth"):
        dl.DataLensHTTPClient(
            installation="enterprise",
            sdk_version="test",
            base_url="https://datalens.test",
            auth=SignedAuth(),
            transport=httpx.MockTransport(lambda request: pytest.fail("unexpected request")),
            rate_limiter=dl.RateLimiter(max_rps=1),
        )


def test_contenders_prepare_auth_and_request_hooks_once_per_send(monkeypatch: pytest.MonkeyPatch) -> None:
    limiter = dl.RateLimiter(max_rps=8)
    preparing = Event()
    waiting = Event()
    auth_times: list[float] = []
    hook_times: list[float] = []
    wait = limiter._condition.wait

    def observe_wait(timeout: float | None = None) -> bool:
        waiting.set()
        return wait(timeout)

    monkeypatch.setattr(limiter._condition, "wait", observe_wait)

    class Auth(dl.NoAuthProvider):
        def get_headers(self) -> dict[str, str]:
            auth_times.append(time.time())
            if len(auth_times) == 1:
                preparing.set()
                assert waiting.wait(timeout=5)
            return {}

    def on_request(request: httpx.Request | httpx.Response) -> None:
        hook_times.append(time.time())

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"editable": True, "permissions": {}, "pendingPermissions": {}})

    with (
        dl.DataLensClientYC(
            auth=Auth(),
            transport=httpx.MockTransport(handle),
            rate_limiter=limiter,
            event_hooks={"request": [on_request]},
        ) as client,
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        get = client.permissions.entry_acl.get
        first = pool.submit(get, entry_id="first")
        assert preparing.wait(timeout=5)
        second = pool.submit(get, entry_id="second")
        assert first.result(timeout=5).editable
        assert second.result(timeout=5).editable

    assert auth_times == hook_times == [0, 0.125]


def test_digest_challenge_still_works_without_a_limiter() -> None:
    sends: list[tuple[float, bool]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sends.append((time.time(), "authorization" in request.headers))
        if len(sends) == 1:
            return httpx.Response(401, headers={"WWW-Authenticate": 'Digest realm="example", nonce="123", qop="auth"'})
        return httpx.Response(200, json={})

    with dl.DataLensHTTPClient(
        installation="enterprise",
        sdk_version="test",
        base_url="https://datalens.test",
        auth=httpx.DigestAuth("demo", "test"),
        transport=httpx.MockTransport(handle),
    ) as client:
        assert client.post_json_with_metadata("/rpc/getDashboard", {}).attempts == 1
    assert sends == [(0, False), (0, True)]
