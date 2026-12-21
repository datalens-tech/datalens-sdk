from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
import hashlib
from io import BytesIO
import json
import logging
from pathlib import Path
import tempfile
from threading import Event
import time
from typing import Any
from uuid import UUID
from zipfile import ZipFile

import httpx
import pytest

from datalens_sdk import (
    DataLensClientEnterprise,
    DataLensClientYC,
    DataLensError,
    DataLensJobTimeoutError,
    DataLensOperationTimeoutError,
    DataLensValidationError,
    EntryLocation,
    LakehouseJobCreate,
    LakehouseJobCreated,
    LakehouseJobCreationError,
    LakehouseOperation,
    StaticYCIAMAuthProvider,
)
from datalens_sdk.api import _job_files
from datalens_sdk.domain.specs.lakehouse_job import JobFileDeclarations
from datalens_sdk.errors import DataLensAPIError, InvalidResponseError
from datalens_sdk.http import DEFAULT_RETRY_POLICY, DataLensHTTPClient, ResponseAcceptancePredicate, RetryPolicy

_PARSE = "/rpc/parseLakehouseJobConfig"
_CREATE = "/rpc/createLakehouseJob"
_GET = "/rpc/getLakehouseOperation"
_TYPE = "type.googleapis.com/yandex.cloud.priv.lakehouse.platform.v1.jobs.FileUploadsRequired"
_PENDING = {"id": "op", "done": False, "metadata": {}}
_DONE = {"id": "op", "done": True, "metadata": {}, "response": {"id": "job"}}
_URL = "https://storage.example/file?signature=secret-value"
_AUTH = StaticYCIAMAuthProvider(token="cloud-token", org_id="org")


def _builder(client: DataLensClientYC, path: Path) -> LakehouseJobCreate:
    return client.create.lakehouse_job(
        config=path, name="Job", location=EntryLocation.collection("collection"), cloud_environment_id="environment"
    )


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "job.yaml"
    path.write_bytes(b"cmd: date\r\n")
    return path


def _required(uploads: object, status: int = 400) -> httpx.Response:
    details = [{"@type": "another"}, {"@type": _TYPE, "fileUploads": uploads}]
    return httpx.Response(status, json={"details": {"details": details}})


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> DataLensClientYC:
    return DataLensClientYC(auth=_AUTH, transport=httpx.MockTransport(handler))


def test_create_without_files_returns_bound_operation(config: Path) -> None:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.headers["authorization"] == "Bearer cloud-token"
        assert request.headers["x-dl-org-id"] == "org"
        assert "idempotency-key" not in request.headers
        return httpx.Response(200, json={_PARSE: {}, _CREATE: _PENDING, _GET: _DONE}[request.url.path])

    with _client(handle) as client:
        operation = _builder(client, config).description("analytics").build()
        assert isinstance(operation, LakehouseOperation)
        assert not operation.done
        assert operation.wait().response == {"id": "job"}
    assert [r.url.path for r in requests] == [_PARSE, _CREATE, _GET]
    assert json.loads(requests[0].content) == {"yamlConfig": "cmd: date\r\n"}
    payload = json.loads(requests[1].content)
    assert UUID(payload.pop("idempotencyKey")).version == 4
    assert payload == {
        "name": "Job",
        "description": "analytics",
        "cloudEnvironmentId": "environment",
        "collectionId": "collection",
        "yamlConfig": "cmd: date\r\n",
    }
    assert json.loads(requests[2].content) == {"operationId": "op"}


def test_upload_snapshots_and_retry_identical_create(
    config: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    root = config.parent
    (root / "pkg").mkdir()
    (root / "pkg/z.py").write_bytes(b"z")
    (root / "pkg/a.py").write_bytes(b"a")
    (root / "pkg/.hidden").write_bytes(b"hidden")
    (root / "ready.ZIP").write_bytes(b"already zipped")
    for name in ("source", "duplicate"):
        (root / name).write_bytes(b"original")
    creates: list[bytes] = []
    uploaded: list[bytes] = []
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    caplog.set_level(logging.INFO)

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(
                200,
                json={
                    "inputFiles": [
                        {"path": "source", "aliases": ["a", "b"]},
                        {"path": "source"},
                        {"path": "duplicate"},
                    ],
                    "localModules": [{"path": "pkg"}, {"path": "ready.ZIP"}],
                },
            )
        if request.url.path == _CREATE:
            creates.append(request.content)
            if len(creates) == 1:
                raise httpx.ReadError("reset")
            if len(creates) == 2:
                (root / "source").write_bytes(b"changed")
                (root / "pkg/a.py").unlink()
                metadata = json.loads(request.content)["filesMetadata"]
                return _required(
                    [
                        {
                            "sha256": metadata[group][0]["sha256"].upper(),
                            "presignedUrl": _URL,
                            "requiredHeaders": {"x-amz-meta-key": "signed", "Host": "signed.example"},
                        }
                        for group in ("inputFiles", "localModules")
                    ]
                )
            if len(creates) == 3:
                return httpx.Response(429)
            return httpx.Response(200, json=_DONE)
        assert request.method == "PUT"
        assert str(request.url) == _URL
        assert not {"authorization", "cookie", "x-dl-org-id", "x-dl-api-version", "transfer-encoding"}.intersection(
            request.headers
        )
        assert request.headers["host"] == "signed.example"
        assert request.headers["x-amz-meta-key"] == "signed"
        assert int(request.headers["content-length"]) == len(request.content)
        uploaded.append(request.content)
        return httpx.Response(204)

    with _client(handle) as client:
        assert _builder(client, config).build_and_wait() == LakehouseJobCreated("job", "op")
    assert sleeps == [1, 1]
    assert len(creates) == 4
    assert len(set(creates)) == 1
    assert "secret-value" not in caplog.text
    payload = json.loads(creates[0])
    assert "description" not in payload
    assert len(uploaded) == 2
    assert uploaded[0] == b"original"
    assert payload["filesMetadata"] == {
        "inputFiles": [_metadata(name, uploaded[0]) for name in ("source", "duplicate")],
        "localModules": [_metadata("pkg", uploaded[1]), _metadata("ready.ZIP", b"already zipped")],
    }
    with ZipFile(BytesIO(uploaded[1])) as archive:
        assert archive.namelist() == ["pkg/.hidden", "pkg/a.py", "pkg/z.py"]
        assert archive.read("pkg/a.py") == b"a"


def _metadata(name: str, data: bytes) -> dict[str, str]:
    return {"path": name, "sizeBytes": str(len(data)), "sha256": hashlib.sha256(data).hexdigest()}


@pytest.mark.parametrize("data", [b"", b" \t\n", b"\xff", b"x" * 32769])
def test_invalid_config_does_not_send_requests(config: Path, data: bytes) -> None:
    config.write_bytes(data)
    with _client(lambda _: pytest.fail("unexpected request")) as client, pytest.raises(DataLensValidationError):
        _builder(client, config).build()


@pytest.mark.parametrize("field", ["name", "config", "cloud_environment_id", "location"])
def test_validate_before_io(field: str) -> None:
    args: dict[str, Any] = {
        "config": "file",
        "name": "Job",
        "cloud_environment_id": "cloud",
        "location": EntryLocation.collection("id"),
    }
    args[field] = EntryLocation.workbook("book") if field == "location" else "  "
    with _client(lambda _: pytest.fail("unexpected request")) as client, pytest.raises(DataLensValidationError):
        client.create.lakehouse_job(**args)


def test_job_creation_is_cloud_only() -> None:
    with DataLensClientEnterprise(auth=None, base_url="https://enterprise.example") as client:
        assert not hasattr(client.create, "lakehouse_job")


@pytest.mark.parametrize("name", ["../outside", "/absolute", "missing", ".", "escape", "inside/link", ""])
def test_reject_unsafe_or_missing_inputs(config: Path, name: str) -> None:
    root = config.parent
    (root / "inside").mkdir()
    (root / "escape").symlink_to(root.parent)
    (root / "inside/link").symlink_to(root.parent)

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == _PARSE
        return httpx.Response(200, json={"inputFiles": [{"path": name}]})

    with _client(handle) as client, pytest.raises(DataLensValidationError):
        _builder(client, config).build()


def test_symlinks_in_modules_fail_and_snapshots_are_cleaned(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(config.parent))
    (config.parent / "link").symlink_to(config)
    with (
        pytest.raises(DataLensValidationError, match="Symlink"),
        _job_files.prepare_files(config.parent, JobFileDeclarations(modules=(".",)), float("inf")),
    ):
        pytest.fail("unexpected module")
    assert not list(config.parent.glob("datalens-job-*"))


def test_stable_module_archives_and_relative_symlink_resolution(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = config.parent
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    (root / "script.py").write_bytes(b"print(1)")
    declarations = JobFileDeclarations(modules=("script.py", "."))
    with _job_files.prepare_files(root, declarations, float("inf")) as first:
        single, package = first.by_hash.values()
        with ZipFile(single.file) as archive:
            assert archive.namelist() == ["script.py"]
        with ZipFile(package.file) as archive:
            assert archive.namelist() == ["job.yaml", "script.py"]
    assert not single.file.exists()
    monkeypatch.chdir(root)
    with _job_files.prepare_files(Path(), declarations, float("inf")) as second:
        assert first.metadata == second.metadata
    (root / "dir/child").mkdir(parents=True)
    (root / "dir/script.py").write_bytes(b"nested")
    (root / "link").symlink_to("dir/child")
    with _job_files.prepare_files(root, JobFileDeclarations(inputs=("link/../script.py",)), float("inf")) as files:
        assert next(iter(files.by_hash.values())).file.read_bytes() == b"nested"


def test_file_limits_count_only_distinct_content(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_job_files, "_MAX_TOTAL", 2)
    monkeypatch.setattr(_job_files, "_MAX_FILE", 2)
    root = config.parent
    (root / "a").write_bytes(b"ab")
    (root / "b").write_bytes(b"ab")
    declarations = JobFileDeclarations(inputs=("a", "b"))
    with _job_files.prepare_files(root, declarations, float("inf")) as files:
        assert files.size == 2
        assert len(files.by_hash) == 1
    for data, match in [(b"c", "10 GiB"), (b"abc", "5 GiB")]:
        (root / "b").write_bytes(data)
        with (
            pytest.raises(DataLensValidationError, match=match),
            _job_files.prepare_files(root, declarations, float("inf")),
        ):
            pytest.fail("size limit ignored")


@pytest.mark.parametrize(
    "change",
    [
        {"sha256": "unknown"},
        {"presignedUrl": "http://example/file"},
        {"presignedUrl": "https://user@host/file"},
        {"presignedUrl": "https://host/file#secret"},
        {"requiredHeaders": {"Content-Length": "3"}},
        {"requiredHeaders": {"Transfer-Encoding": "chunked"}},
        {"requiredHeaders": {"invalid": 2}},
    ],
)
def test_invalid_instructions_never_upload(config: Path, change: dict[str, object]) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={"inputFiles": [{"path": "job.yaml"}]})
        assert request.url.path == _CREATE
        return _required([{"sha256": hashlib.sha256(config.read_bytes()).hexdigest(), "presignedUrl": _URL, **change}])

    with _client(handle) as client, pytest.raises(InvalidResponseError) as error:
        _builder(client, config).build()
    assert "secret-value" not in str(error.value)


@pytest.mark.parametrize("status", [302, 403, 204, 0])
def test_upload_failure_no_redirect_or_second_upload(config: Path, status: int) -> None:
    (config.parent / "empty").touch()
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == _PARSE:
            return httpx.Response(200, json={"inputFiles": [{"path": "empty"}]})
        if request.url.path == _CREATE:
            return _required([{"sha256": hashlib.sha256(b"").hexdigest(), "presignedUrl": _URL}])
        assert request.headers["content-length"] == "0"
        assert request.content == b""
        if status == 0:
            raise httpx.ConnectError(_URL)
        return httpx.Response(status, headers={"location": "https://another.example"})

    with _client(handle) as client, pytest.raises(DataLensError) as error:
        _builder(client, config).build()
    assert calls == [_PARSE, _CREATE, "/file"] + ([_CREATE] if status == 204 else [])
    assert "secret-value" not in str(error.value)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(400, json={"code": "INVALID_ARGUMENT", "details": {"details": [{"@type": "other"}]}}),
        _required([], status=412),
        _required([]),
        httpx.Response(200, json={"details": {"details": [{"@type": _TYPE}]}}),
        httpx.Response(200, json={**_DONE, "id": " "}),
        httpx.Response(200, json={**_DONE, "response": {}}),
    ],
)
def test_bad_create_response(config: Path, response: httpx.Response) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={}) if request.url.path == _PARSE else response

    with _client(handle) as client, pytest.raises(DataLensAPIError) as error:
        _builder(client, config).build_and_wait()
    if response.status_code == 412 or response.json().get("code") == "INVALID_ARGUMENT":
        assert error.value.context.status_code == response.status_code
    else:
        assert isinstance(error.value, InvalidResponseError)


@pytest.mark.parametrize(
    "poll",
    [
        httpx.Response(403, json={"message": "forbidden"}),
        httpx.Response(200, json={**_DONE, "id": "another"}),
        httpx.Response(200, json={**_PENDING, "done": True, "error": {"code": 13, "message": "cloud-token"}}),
    ],
)
def test_wait_failure_reports_operation(
    config: Path,
    poll: httpx.Response,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "sleep", lambda _: None)

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _GET:
            return poll
        return httpx.Response(200, json={} if request.url.path == _PARSE else _PENDING)

    with _client(handle) as client, pytest.raises(LakehouseJobCreationError) as error:
        _builder(client, config).build_and_wait()
    assert error.value.operation_id == "op"
    assert "cloud-token" not in str(error.value)


def test_poll_timeout_identifies_operation(config: Path) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={} if request.url.path == _PARSE else _PENDING)

    with _client(handle) as client, pytest.raises(DataLensOperationTimeoutError) as error:
        _builder(client, config).build_and_wait(timeout=0.1)
    assert error.value.operation_id == "op"


def test_wait_retries_transient_failures_with_backoff(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    delays: list[float] = []
    monkeypatch.setattr(time, "sleep", delays.append)
    statuses = iter([429, 500, 502, 503, 599, 200, 200])

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _GET:
            assert json.loads(request.content) == {"operationId": "op"}
            status = next(statuses)
            return httpx.Response(status, json=_PENDING if len(delays) == 6 else _DONE)
        return httpx.Response(200, json={} if request.url.path == _PARSE else _PENDING)

    with _client(handle) as client:
        assert _builder(client, config).build_and_wait() == LakehouseJobCreated("job", "op")
    assert delays == [1, 2, 4, 8, 10, 10, 1]


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 0.0

    def advance(seconds: float) -> None:
        nonlocal now
        now += seconds

    monkeypatch.setattr(time, "monotonic", lambda: now)
    monkeypatch.setattr(time, "sleep", advance)


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize(("timeout", "expected"), [(0.5, []), (1.5, [1.0]), (4.0, [1.0, 3.0])])
def test_short_timeout_caps_poll_attempts(
    config: Path,
    timeout: float,
    expected: list[float],
) -> None:
    polls = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert 0 < request.extensions["timeout"]["read"] <= timeout - time.monotonic()
        if request.url.path == _GET:
            polls.append(time.monotonic())
            return httpx.Response(503)
        return httpx.Response(200, json={} if request.url.path == _PARSE else _PENDING)

    with _client(handle) as client, pytest.raises(DataLensOperationTimeoutError) as error:
        _builder(client, config).build_and_wait(timeout=timeout)
    assert error.value.operation_id == "op"
    assert polls == expected
    assert time.monotonic() == timeout


def test_timed_out_operation_can_be_refreshed(config: Path) -> None:
    finished = False

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _GET and finished:
            return httpx.Response(200, json=_DONE)
        return httpx.Response(200, json={} if request.url.path == _PARSE else _PENDING)

    with _client(handle) as client:
        with pytest.raises(DataLensOperationTimeoutError) as error:
            _builder(client, config).build_and_wait(timeout=0.1)
        finished = True
        assert error.value.last_operation.refresh().done


def test_wrong_status_never_logs_signed_urls(config: Path, caplog: pytest.LogCaptureFixture) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        return _required([{"presignedUrl": _URL}], status=412)

    with _client(handle) as client, pytest.raises(DataLensAPIError) as error:
        _builder(client, config).build()
    assert error.value.context.status_code == 412
    assert "secret-value" not in str(error.value)
    assert "secret-value" not in caplog.text


def test_oversized_upload_challenge_keeps_http_error(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("datalens_sdk.lakehouse_job_http._MAX_JOB_UPLOAD_RESPONSE", 20)

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        response = _required([{"presignedUrl": _URL}])
        response.headers["x-request-id"] = "request-1"
        return response

    with _client(handle) as client, pytest.raises(DataLensAPIError) as error:
        _builder(client, config).build()
    assert error.value.context.status_code == 400
    assert error.value.context.request_id == "request-1"


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("status", [429, 503, None])
def test_create_retries_until_deadline(config: Path, status: int | None) -> None:
    attempts: list[float] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        attempts.append(time.monotonic())
        if status is None:
            raise httpx.ReadError("reset")
        return httpx.Response(status)

    with _client(handle) as client, pytest.raises(DataLensJobTimeoutError):
        _builder(client, config).build(timeout=2)
    assert attempts == [0, 1]
    assert time.monotonic() == 2


@pytest.mark.usefixtures("clock")
def test_last_pending_operation_survives_timeout(config: Path) -> None:
    polls = iter(
        [
            httpx.Response(200, json={**_PENDING, "metadata": {"step": 2}}),
            httpx.Response(503),
            httpx.Response(200, json=_DONE),
        ]
    )

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _GET:
            return next(polls)
        return httpx.Response(200, json={} if request.url.path == _PARSE else _PENDING)

    with _client(handle) as client:
        with pytest.raises(DataLensOperationTimeoutError) as error:
            _builder(client, config).build_and_wait(timeout=3)
        assert error.value.last_operation.metadata == {"step": 2}
        assert error.value.last_operation.refresh().done


def test_slow_auth_cannot_send_after_deadline(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    release = Event()
    finished = Event()
    calls = []

    def headers(_: StaticYCIAMAuthProvider) -> dict[str, str]:
        release.wait(5)
        finished.set()
        return {}

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={})

    monkeypatch.setattr(StaticYCIAMAuthProvider, "get_headers", headers)
    with _client(handle) as client:
        try:
            with pytest.raises(DataLensJobTimeoutError):
                _builder(client, config).build(timeout=0.1)
            assert not finished.is_set()
        finally:
            release.set()
        assert finished.wait(2)
    assert not calls


@pytest.mark.parametrize("uploads", [[], "invalid", [{"sha256": "abc"}]])
@pytest.mark.parametrize("body_id", [None, "body-id", "bad id"])
def test_malformed_upload_instructions_keep_http_context(
    config: Path,
    uploads: object,
    body_id: str | None,
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        return httpx.Response(
            400, headers={"x-request-id": "header-id"}, json={**_required(uploads).json(), "requestId": body_id}
        )

    with _client(handle) as client, pytest.raises(InvalidResponseError) as error:
        _builder(client, config).build()
    assert error.value.context.response_status_code == 400
    assert error.value.context.request_id == ("body-id" if body_id == "body-id" else "header-id")
    assert error.value.context.request_method == "POST"


@pytest.mark.parametrize("path", [_PARSE, _CREATE, _GET])
@pytest.mark.parametrize("message", [_URL, "cloud-token", "invalid\x00message"])
@pytest.mark.usefixtures("clock")
def test_sensitive_errors_are_sanitized(
    config: Path,
    caplog: pytest.LogCaptureFixture,
    path: str,
    message: str,
) -> None:
    caplog.set_level(logging.DEBUG)

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path != path:
            return httpx.Response(200, json={} if request.url.path == _PARSE else _PENDING)
        payload = {"message": message, "requestId": _URL, "code": "cloud-token", "details": {"presignedUrl": _URL}}
        content = json.dumps(payload).replace("presignedUrl", r"presigned\u0055rl")
        return httpx.Response(403, content=content, headers={"x-request-id": "cloud-token"})

    with _client(handle) as client, pytest.raises(DataLensError) as error:
        _builder(client, config).build_and_wait()
    failure = error.value.__cause__ if path == _GET else error.value
    assert isinstance(failure, DataLensAPIError)
    assert failure.context.details is None
    assert failure.context.request_id is None
    assert failure.context.code is None
    for secret in ("secret-value", "cloud-token", "invalid\x00message"):
        assert secret not in str(failure)
        assert secret not in caplog.text


class _Stream(httpx.SyncByteStream):
    def __init__(self, chunks: Iterator[bytes]) -> None:
        self.chunks = chunks
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        return self.chunks

    def close(self) -> None:
        self.closed = True


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("case", ["large", "length", "idle", "interrupted", "progress"])
def test_upload_response_stream_limits(
    config: Path,
    case: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("datalens_sdk.lakehouse_job_http._MAX_JOB_UPLOAD_RESPONSE", 32)
    calls = []

    def chunks() -> Iterator[bytes]:
        if case == "length":
            pytest.fail("oversized Content-Length should prevent reading the body")
        if case == "progress":
            for part in (b'{"message":', b'"a   b"}'):
                time.sleep(0.75)
                yield part
            return
        yield b"x" * 16
        if case == "interrupted":
            raise httpx.ReadTimeout("stalled")
        if case == "idle":
            time.sleep(1.1)
            yield b"x"
        else:
            yield b"x" * 17
        pytest.fail("response limit should stop the stream")

    stream = _Stream(chunks())

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        headers = {"x-request-id": "req"}
        if case == "length":
            headers["content-length"] = "33"
        return httpx.Response(400, headers=headers, stream=stream)

    with _client(handle) as client, pytest.raises(DataLensAPIError) as error:
        _builder(client, config).build()
    assert stream.closed
    assert calls == [_PARSE, _CREATE]
    assert error.value.context.status_code == 400
    assert error.value.context.request_id == "req"
    if case == "progress":
        assert error.value.context.message == "a b"


@pytest.mark.parametrize("group", ["inputFiles", "localModules"])
def test_parent_replaced_after_resolution(
    config: Path,
    monkeypatch: pytest.MonkeyPatch,
    group: str,
) -> None:
    base = config.parent / "jobs"
    source = base / "src"
    source.mkdir(parents=True)
    (source / "script.py").write_text("original")
    (config.parent / "script.py").write_text("outside")
    yaml = base / "job.yaml"
    yaml.write_bytes(config.read_bytes())
    resolve = _job_files._resolve

    def swap(root: Path, name: str) -> Path:
        path = resolve(root, name)
        source.rename(base / "saved")
        source.symlink_to(config.parent)
        return path

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == _PARSE
        return httpx.Response(200, json={group: [{"path": "src/script.py" if group == "inputFiles" else "src"}]})

    monkeypatch.setattr(_job_files, "_resolve", swap)
    with _client(handle) as client, pytest.raises(DataLensValidationError):
        _builder(client, yaml).build()


def test_stalled_error_body_keeps_status_even_if_transport_ignores_timeout(config: Path) -> None:
    released = Event()
    calls = []

    def chunks() -> Iterator[bytes]:
        yield b"{"
        released.wait(5)
        yield b"}"

    stream = _Stream(chunks())

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        return httpx.Response(400, headers={"x-request-id": "interrupted"}, stream=stream)

    try:
        with _client(handle) as client, pytest.raises(DataLensAPIError) as error:
            _builder(client, config).build(timeout=2.5)
        assert error.value.context.status_code == 400
        assert error.value.context.request_id == "interrupted"
        assert calls == [_PARSE, _CREATE]
        assert stream.closed
    finally:
        released.set()


@pytest.mark.usefixtures("clock")
def test_job_rpcs_share_the_session_and_signed_put_skips_hooks(config: Path) -> None:
    requests: list[httpx.Request] = []
    observed: list[str] = []
    digest = hashlib.sha256(config.read_bytes()).hexdigest()
    challenge = _required([{"sha256": digest, "presignedUrl": _URL}])
    creates = iter([challenge, httpx.Response(200, json=_PENDING)])

    def hook(event: httpx.Request | httpx.Response) -> None:
        assert isinstance(event, httpx.Request)
        observed.append(event.url.path)
        event.headers["x-private"] = "sdk"

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "PUT":
            assert not {"x-private", "authorization", "cookie", "x-dl-api-version"}.intersection(request.headers)
            return httpx.Response(204)
        assert request.url.host == "storage.example"
        assert request.headers["authorization"] == "Bearer cloud-token"
        assert request.headers["x-private"] == "sdk"
        assert "x-dl-api-version" in request.headers
        if request.url.path == _PARSE:
            return httpx.Response(
                200, json={"inputFiles": [{"path": "job.yaml"}]}, headers={"set-cookie": "session=hidden; Path=/"}
            )
        assert request.headers["cookie"] == "session=hidden"
        return next(creates) if request.url.path == _CREATE else httpx.Response(200, json=_DONE)

    with DataLensClientYC(
        auth=_AUTH,
        base_url="https://storage.example",
        transport=httpx.MockTransport(handler),
        event_hooks={"request": [hook]},
    ) as client:
        assert _builder(client, config).build_and_wait().job_id == "job"
        assert client.get.lakehouse_operation(by_id="op").done
    assert observed == [_PARSE, _CREATE, _CREATE, _GET, _GET]
    assert [r.method for r in requests] == ["POST", "POST", "PUT", "POST", "POST", "POST"]


def test_job_does_not_close_injected_session_or_change_normal_rpc_errors(config: Path) -> None:
    class Transport(httpx.MockTransport):
        closed = 0

        def close(self) -> None:
            self.closed += 1

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        return httpx.Response(403, json={"message": "denied", "details": {"role": "viewer"}})

    transport = Transport(handler)
    with DataLensHTTPClient(
        installation="yacloud",
        sdk_version="test",
        base_url="https://example.test",
        transport=transport,
    ) as shared:
        with DataLensClientYC(http_client=shared) as client, pytest.raises(DataLensAPIError) as job:
            _builder(client, config).build()
        assert job.value.context.details is None
        assert transport.closed == 0
        with pytest.raises(DataLensAPIError) as other:
            shared.post_json(_GET, {"operationId": "op"})
        assert other.value.context.details == {"role": "viewer"}
    assert transport.closed == 1


@pytest.mark.usefixtures("clock")
def test_job_supports_custom_json_client_and_uploads(config: Path) -> None:
    calls: list[str] = []
    digest = hashlib.sha256(config.read_bytes()).hexdigest()

    class Injected:
        def post_json(
            self,
            path: str,
            body: Mapping[str, object],
            *,
            retry_policy: RetryPolicy = DEFAULT_RETRY_POLICY,
            accept_response: ResponseAcceptancePredicate | None = None,
        ) -> dict[str, object]:
            calls.append(path)
            assert retry_policy.max_attempts == 1
            if path == _PARSE:
                return {"inputFiles": [{"path": "job.yaml"}]}
            if path == _GET:
                assert body == {"operationId": "op"}
                return dict(_DONE)
            if calls.count(_CREATE) == 1:
                raw: dict[str, object] = _required([{"sha256": digest, "presignedUrl": _URL}]).json()
                assert accept_response is not None
                assert accept_response(400, raw)
                return raw
            return dict(_PENDING)

        post_json_object = post_json

        def put_presigned(
            self,
            url: str,
            *,
            headers: Mapping[str, str],
            content: Iterable[bytes],
            timeout: float,
        ) -> int:
            calls.append("PUT")
            assert url == _URL
            assert b"".join(content) == config.read_bytes()
            assert headers == {"content-length": str(config.stat().st_size)}
            return 204

    with DataLensClientYC(http_client=Injected()) as client:
        assert _builder(client, config).build_and_wait().job_id == "job"
    assert calls == [_PARSE, _CREATE, "PUT", _CREATE, _GET]


@pytest.mark.usefixtures("clock")
def test_job_retries_before_applying_custom_error_transformer(config: Path) -> None:
    failures: list[DataLensAPIError] = []
    statuses = iter([503, 403])

    class Transformer:
        def transform(self, exception: DataLensAPIError) -> Exception:
            failures.append(exception)
            return DataLensError("transformed")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        return httpx.Response(next(statuses), json={"message": _URL, "requestId": "request-2"})

    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="test",
            base_url="https://example.test",
            transport=httpx.MockTransport(handler),
            error_transformer=Transformer(),
        ) as shared,
        DataLensClientYC(http_client=shared) as client,
        pytest.raises(DataLensError, match="transformed"),
    ):
        _builder(client, config).build()
    assert len(failures) == 1
    assert failures[0].context.attempts == 2
    assert failures[0].context.status_code == 403
    assert failures[0].context.request_id == "request-2"
    assert "secret-value" not in str(failures[0])
