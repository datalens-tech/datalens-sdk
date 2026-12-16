from __future__ import annotations

from collections.abc import Callable
import hashlib
from io import BytesIO
import json
import logging
from pathlib import Path
import tempfile
from typing import Any
from uuid import UUID
from zipfile import ZipFile

import httpx
import pytest

from datalens_sdk import (
    DataLensClientEnterprise,
    DataLensClientYC,
    DataLensError,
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
from datalens_sdk.errors import DataLensAPIError, InvalidResponseError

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
    monkeypatch.setattr("datalens_sdk.http.time.sleep", sleeps.append)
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
        _job_files.prepare_files(config.parent, {"localModules": ["."]}, float("inf")),
    ):
        pytest.fail("unexpected module")
    assert not list(config.parent.glob("datalens-job-*"))


def test_stable_module_archives_and_relative_symlink_resolution(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = config.parent
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    (root / "script.py").write_bytes(b"print(1)")
    declarations = {"localModules": ["script.py", "."]}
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
    with _job_files.prepare_files(root, {"inputFiles": ["link/../script.py"]}, float("inf")) as files:
        assert next(iter(files.by_hash.values())).file.read_bytes() == b"nested"


def test_file_limits_count_only_distinct_content(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_job_files, "_MAX_TOTAL", 2)
    monkeypatch.setattr(_job_files, "_MAX_FILE", 2)
    root = config.parent
    (root / "a").write_bytes(b"ab")
    (root / "b").write_bytes(b"ab")
    declarations = {"inputFiles": ["a", "b"]}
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
def test_wait_failure_reports_operation(config: Path, poll: httpx.Response) -> None:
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
    monkeypatch.setattr("datalens_sdk.http.time.sleep", delays.append)
    statuses = iter([429, 500, 502, 503, 599, 200])

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _GET:
            assert json.loads(request.content) == {"operationId": "op"}
            return httpx.Response(next(statuses), json=_DONE)
        return httpx.Response(200, json={} if request.url.path == _PARSE else _PENDING)

    with _client(handle) as client:
        assert _builder(client, config).build_and_wait() == LakehouseJobCreated("job", "op")
    assert delays == [1, 2, 4, 8, 10]


def test_short_timeout_caps_poll_attempts(config: Path) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert 0 < request.extensions["timeout"]["read"] <= 0.5
        if request.url.path == _GET:
            return httpx.Response(503)
        return httpx.Response(200, json={} if request.url.path == _PARSE else _PENDING)

    with _client(handle) as client, pytest.raises(DataLensOperationTimeoutError) as error:
        _builder(client, config).build_and_wait(timeout=0.5)
    assert error.value.operation_id == "op"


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
    monkeypatch.setattr("datalens_sdk.http._MAX_JOB_UPLOAD_RESPONSE", 20)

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
