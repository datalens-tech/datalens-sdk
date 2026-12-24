from __future__ import annotations

from collections.abc import Callable, Generator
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


def test_auth_rebuilt_rpc_uses_quota_but_token_exchange_does_not() -> None:
    calls: list[tuple[str, float]] = []

    class Auth(httpx.Auth):
        def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
            yield httpx.Request("POST", "https://auth.test/token", extensions=request.extensions)
            url = request.url.copy_add_param("signature", "signed-query")
            yield httpx.Request(request.method, url, headers=request.headers, content=request.content)

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, time.time()))
        if request.url.path == "/token":
            return httpx.Response(200, headers={"RateLimit-Remaining": "0", "RateLimit-Reset": "90"})
        if request.url.path == "/rpc/modifyPermissions":
            raise httpx.ReadTimeout("interrupted")
        return httpx.Response(200, json={})

    with dl.DataLensHTTPClient(
        installation="enterprise",
        sdk_version="test",
        base_url="https://datalens.test",
        auth=Auth(),
        transport=httpx.MockTransport(handle),
        rate_limiter=dl.RateLimiter(max_rps=1),
    ) as client:
        assert client.post_json_with_metadata("/rpc/getDashboard", {}).attempts == 1
        with pytest.raises(dl.DataLensTransportError) as error:
            client.post_json("/rpc/modifyPermissions", {})
    assert error.value.attempts == 1
    assert calls == [("/token", 0), ("/rpc/getDashboard", 0), ("/token", 1), ("/rpc/modifyPermissions", 1)]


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
