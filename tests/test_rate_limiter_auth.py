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


def test_write_reauthenticates_if_another_client_starts_a_cooldown_during_auth() -> None:
    limiter = dl.RateLimiter(max_rps=1)
    sends: list[tuple[float, str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sends.append((time.time(), request.headers["authorization"]))
        return httpx.Response(403)

    def reject(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "70"})

    class Auth(dl.NoAuthProvider):
        def get_headers(self) -> dict[str, str]:
            issued = time.time()
            if issued == 0:
                # Interleave a different RPC after issuing the token but before admission.
                with pytest.raises(dl.RateLimitError):
                    other.permissions.entry_acl.modify(entry_id="other", diff=dl.EntryPermissionsDiff())
            return {"Authorization": f"Bearer issued-at-{issued:.0f}", "x-dl-org-id": "test"}

    with (
        _client(reject, limiter=limiter) as other,
        _client(handle, auth=Auth(), limiter=limiter) as client,
        pytest.raises(dl.ForbiddenError) as error,
    ):
        client.permissions.entry_acl.modify(entry_id="entry-1", diff=dl.EntryPermissionsDiff())

    assert sends == [(70, "Bearer issued-at-70")]
    assert error.value.context.attempts == 1


def test_header_refresh_cannot_repeatedly_consume_its_own_slot() -> None:
    limiter = dl.RateLimiter(max_rps=1)
    sends: list[float] = []

    class Auth(dl.NoAuthProvider):
        def get_headers(self) -> dict[str, str]:
            other.permissions.entry_acl.get(entry_id="nested")
            return {}

    def handle(request: httpx.Request) -> httpx.Response:
        sends.append(time.time())
        return httpx.Response(200, json={"editable": True, "permissions": {}, "pendingPermissions": {}})

    with _client(handle, limiter=limiter) as other, _client(handle, limiter=limiter, auth=Auth()) as outer:
        with pytest.raises(dl.DataLensConfigurationError, match="same rate_limiter"):
            outer.permissions.entry_acl.get(entry_id="outer")
        assert sends == [0]
        assert other.permissions.entry_acl.get(entry_id="after").editable
    assert sends == [0, 1]


@pytest.mark.parametrize("reset", [None, "80"])
def test_nested_rpc_refreshes_credentials_without_replaying_request_hooks(reset: str | None) -> None:
    limiter = dl.RateLimiter(max_rps=1 / 70)
    tokens = iter([_ExpiringToken("old", expires_at=65), _ExpiringToken("fresh", expires_at=3600)])
    sends: list[tuple[str, float, str | None]] = []

    class Auth(dl.YCIAMAuthProvider):
        def _fetch_token(self) -> _ExpiringToken:
            return next(tokens)

    def handle(request: httpx.Request) -> httpx.Response:
        sends.append((request.url.path, time.time(), request.headers.get("authorization")))
        if request.url.path == "/rpc/preflight":
            headers = {"RateLimit-Remaining": "0", "RateLimit-Reset": reset} if reset else {}
            return httpx.Response(200, headers=headers, json={})
        return httpx.Response(403)

    def preflight(request: httpx.Request | httpx.Response) -> None:
        other.post_json("/rpc/preflight", {})

    with (
        dl.DataLensHTTPClient(
            installation="yacloud",
            sdk_version="test",
            base_url="https://datalens.test",
            transport=httpx.MockTransport(handle),
            rate_limiter=limiter,
        ) as other,
        dl.DataLensClientYC(
            auth=Auth(org_id="test"),
            transport=httpx.MockTransport(handle),
            rate_limiter=limiter,
            event_hooks={"request": [preflight]},
        ) as client,
        pytest.raises(dl.ForbiddenError),
    ):
        client.permissions.entry_acl.modify(entry_id="entry-1", diff=dl.EntryPermissionsDiff())

    assert sends == [("/rpc/preflight", 0, None), ("/rpc/modifyPermissions", 80 if reset else 70, "Bearer fresh")]


@pytest.mark.parametrize("change_auth", [False, True])
def test_refresh_replaces_the_provider_header_set_and_preserves_hook_headers(change_auth: bool) -> None:
    limiter = dl.RateLimiter(max_rps=1)
    sends: list[httpx.Headers] = []

    class Auth(dl.NoAuthProvider):
        def get_headers(self) -> dict[str, str]:
            return {"Authorization": "old"} if time.time() == 0 else {"X-Api-Key": "new"}

    def preflight(request: httpx.Request | httpx.Response) -> None:
        request.headers["x-hook"] = "keep"
        if change_auth:
            del request.headers["Authorization"]
        other.permissions.entry_acl.get(entry_id="nested")

    def handle(request: httpx.Request) -> httpx.Response:
        sends.append(request.headers)
        return httpx.Response(200, json={"editable": True, "permissions": {}, "pendingPermissions": {}})

    with (
        _client(handle, limiter=limiter) as other,
        dl.DataLensClientYC(
            auth=Auth(),
            transport=httpx.MockTransport(handle),
            rate_limiter=limiter,
            event_hooks={"request": [preflight]},
        ) as client,
    ):
        if change_auth:
            with pytest.raises(dl.DataLensConfigurationError, match="provider headers"):
                client.permissions.entry_acl.get(entry_id="outer")
            assert len(sends) == 1
        else:
            assert client.permissions.entry_acl.get(entry_id="outer").editable
            assert len(sends) == 2
            assert "authorization" not in sends[-1]
            assert sends[-1]["x-api-key"] == "new"
            assert sends[-1]["x-hook"] == "keep"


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


def test_digest_challenge_counts_the_rpc_sent_before_admission_fails() -> None:
    starts: list[float] = []

    def handle(request: httpx.Request) -> httpx.Response:
        starts.append(time.time())
        return httpx.Response(401, headers={"WWW-Authenticate": 'Digest realm="example", nonce="123", qop="auth"'})

    with (
        dl.DataLensHTTPClient(
            installation="enterprise",
            sdk_version="test",
            base_url="https://datalens.test",
            auth=httpx.DigestAuth("demo", "test"),
            transport=httpx.MockTransport(handle),
            rate_limiter=dl.RateLimiter(max_rps=1),
        ) as client,
        pytest.raises(dl.DataLensTransportError) as error,
    ):
        client.post_json("/rpc/getDashboard", {}, retry_policy=dl.RetryPolicy(total_timeout=0.5))

    assert starts == [0]
    assert error.value.attempts == 1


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


def test_digest_challenge_continues_without_restarting_the_first_send() -> None:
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
        rate_limiter=dl.RateLimiter(max_rps=1),
    ) as client:
        assert client.post_json_with_metadata("/rpc/getDashboard", {}).attempts == 2
    assert sends == [(0, False), (1, True)]
