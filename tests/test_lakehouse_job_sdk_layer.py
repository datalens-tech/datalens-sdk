from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import Future
from contextlib import contextmanager
import hashlib
from io import BytesIO
import json
import logging
from pathlib import Path
import sys
import tempfile
from threading import Event
import time
from typing import IO, Any
from unittest.mock import Mock, patch
from uuid import UUID
from zipfile import ZipFile

import httpx
import pytest

from datalens_sdk import (
    DataLensClientEnterprise,
    DataLensClientYC,
    DataLensConfigurationError,
    DataLensError,
    DataLensJobTimeoutError,
    DataLensOperationTimeoutError,
    DataLensValidationError,
    EntryLocation,
    LakehouseJob,
    LakehouseJobCreate,
    LakehouseJobCreated,
    LakehouseJobCreationError,
    LakehouseJobFile,
    LakehouseOperation,
    LakehouseOperationError,
    LakehouseTimestamp,
    StaticYCIAMAuthProvider,
)
from datalens_sdk._lakehouse_job import _files, _http_limits, _paths
from datalens_sdk._lakehouse_job._http import JobRPC
from datalens_sdk.client import YCGetNamespace, YCListNamespace
from datalens_sdk.domain.specs.lakehouse_job import JobFileDeclarations
from datalens_sdk.errors import DataLensAPIError, DataLensTransportError, ForbiddenError, InvalidResponseError
from datalens_sdk.http import DEFAULT_RETRY_POLICY, DataLensHTTPClient, ResponseAcceptancePredicate, RetryPolicy

_PARSE = "/rpc/parseLakehouseJobConfig"
_CREATE = "/rpc/createLakehouseJob"
_GET = "/rpc/getLakehouseOperation"
_TYPE = "type.googleapis.com/yandex.cloud.priv.lakehouse.platform.v1.jobs.FileUploadsRequired"
_PENDING = {"id": "op", "done": False, "metadata": {}}
_DONE = {"id": "op", "done": True, "metadata": {}, "response": {"id": "job"}}
_URL = "https://storage.example/file?signature=secret-value"
_AUTH = StaticYCIAMAuthProvider(token="cloud-token", org_id="org")


def _builder(client: DataLensClientYC, path: str | Path) -> LakehouseJobCreate:
    return client.create.lakehouse_job(
        config=path, name="Job", location=EntryLocation.collection("collection"), cloud_environment_id="environment"
    )


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "job.yaml"
    path.write_bytes(b"cmd: date\r\n")
    return path


def _upload_instruction(data: bytes) -> dict[str, str]:
    return {"sha256": hashlib.sha256(data).hexdigest(), "presignedUrl": _URL}


def _required(uploads: object, status: int = 400) -> httpx.Response:
    details = [{"@type": "another"}, {"@type": _TYPE, "fileUploads": uploads}]
    return httpx.Response(status, json={"details": {"details": details}})


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> DataLensClientYC:
    return DataLensClientYC(auth=_AUTH, transport=httpx.MockTransport(handler))


def _pending_response(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={_PARSE: {}, _CREATE: _PENDING, _GET: _PENDING}[request.url.path])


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
        assert [r.url.path for r in requests] == [_PARSE, _CREATE]
        assert LakehouseJobCreated.from_operation(operation.wait()) == LakehouseJobCreated("job", "op")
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


class _UploadScenario:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.creates: list[bytes] = []
        self.uploaded: list[bytes] = []
        (root / "pkg").mkdir()
        for path, data in [
            ("pkg/z.py", b"z"),
            ("pkg/a.py", b"a"),
            ("pkg/.hidden", b"hidden"),
            ("ready.ZIP", b"already zipped"),
            ("source", b"original"),
            ("duplicate", b"original"),
        ]:
            (root / path).write_bytes(data)

    def handle(self, request: httpx.Request) -> httpx.Response:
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
            return self.create(request.content)
        return self.upload(request)

    def create(self, content: bytes) -> httpx.Response:
        self.creates.append(content)
        if len(self.creates) == 1:
            raise httpx.ReadError("reset")
        if len(self.creates) == 2:
            (self.root / "source").write_bytes(b"changed")
            (self.root / "pkg/a.py").unlink()
            return self.challenge(json.loads(content)["filesMetadata"])
        if len(self.creates) == 3:
            return httpx.Response(429)
        return httpx.Response(200, json=_DONE)

    @staticmethod
    def challenge(metadata: dict[str, list[dict[str, str]]]) -> httpx.Response:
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

    def upload(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "PUT"
        assert str(request.url) == _URL
        assert not {"authorization", "cookie", "x-dl-org-id", "x-dl-api-version", "transfer-encoding"}.intersection(
            request.headers
        )
        assert request.headers["host"] == "signed.example"
        assert request.headers["x-amz-meta-key"] == "signed"
        assert int(request.headers["content-length"]) == len(request.content)
        self.uploaded.append(request.content)
        return httpx.Response(204)


def _create_job(client: DataLensClientYC, config: Path) -> LakehouseJobCreated:
    operation = _builder(client, config).build()
    return LakehouseJobCreated.from_operation(operation.wait())


@pytest.fixture
def uploads(config: Path, monkeypatch: pytest.MonkeyPatch) -> _UploadScenario:
    scenario = _UploadScenario(config.parent)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    with _client(scenario.handle) as client:
        assert _create_job(client, config) == LakehouseJobCreated("job", "op")
    return scenario


def test_retries_reuse_create_before_and_after_upload(
    config: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    scenario = _UploadScenario(config.parent)
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    caplog.set_level(logging.INFO)
    with _client(scenario.handle) as client:
        _builder(client, config).build()
    assert sleeps == [1, 1]
    assert len(scenario.creates) == 4
    assert len(set(scenario.creates)) == 1
    assert "secret-value" not in caplog.text


def test_upload_preserves_snapshots_and_deduplicates_content(uploads: _UploadScenario) -> None:
    payload = json.loads(uploads.creates[0])
    assert "description" not in payload
    source, module = uploads.uploaded
    assert source == b"original"
    assert payload["filesMetadata"] == {
        "inputFiles": [_metadata(name, source) for name in ("source", "duplicate")],
        "localModules": [_metadata("pkg", module), _metadata("ready.ZIP", b"already zipped")],
    }


def test_module_zip_includes_hidden_files_in_stable_order(uploads: _UploadScenario) -> None:
    with ZipFile(BytesIO(uploads.uploaded[1])) as archive:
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


def test_lakehouse_jobs_are_cloud_only() -> None:
    with DataLensClientEnterprise(auth=None, base_url="https://enterprise.example") as client:
        assert not hasattr(client.create, "lakehouse_job")
        assert not hasattr(client.get, "lakehouse_job")
        assert not hasattr(client.list, "lakehouse_jobs")


@pytest.mark.parametrize("name", ["../outside", "/absolute", "missing", ".", "escape", "inside/link", ""])
def test_reject_unsafe_or_missing_inputs(config: Path, name: str) -> None:
    root = config.parent
    (root / "inside").mkdir()
    if name in {"escape", "inside/link"}:
        (root / name).symlink_to(root.parent, target_is_directory=True)

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == _PARSE
        return httpx.Response(200, json={"inputFiles": [{"path": name}]})

    with _client(handle) as client, pytest.raises(DataLensValidationError):
        _builder(client, config).build()


@pytest.mark.parametrize("suffix", ["/", "/."])
def test_directory_suffix_requires_directory(config: Path, suffix: str) -> None:
    name = config.name + suffix
    for declaration in (JobFileDeclarations(inputs=(name,)), JobFileDeclarations(modules=(name,))):
        with pytest.raises(DataLensValidationError), _files.prepare_files(config.parent, declaration, float("inf")):
            pytest.fail("accepted a regular file as a directory")
    (config.parent / "pkg").mkdir()
    modules = JobFileDeclarations(modules=("pkg" + suffix,))
    with _files.prepare_files(config.parent, modules, float("inf")) as files:
        assert len(files.metadata.modules) == 1


@pytest.mark.parametrize("suffix", ["/", "/."])
def test_config_rejects_directory_suffix(config: Path, suffix: str) -> None:
    with _client(lambda _: pytest.fail("unexpected request")) as client, pytest.raises(DataLensValidationError):
        _builder(client, str(config) + suffix).build()


def test_null_declarations_are_empty(config: Path) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={"inputFiles": None, "localModules": None})
        assert "filesMetadata" not in json.loads(request.content)
        return httpx.Response(200, json=_DONE)

    with _client(handle) as client:
        assert _create_job(client, config).job_id == "job"


@pytest.mark.parametrize("headers", [None, {"Content-Length": "3", "content-length": "3"}])
def test_upload_sends_one_content_length(config: Path, headers: dict[str, str] | None) -> None:
    config.write_bytes(b"abc")
    instruction = {**_upload_instruction(config.read_bytes()), "requiredHeaders": headers}
    replies = iter([_required([instruction]), httpx.Response(200, json=_DONE)])
    uploads = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={"inputFiles": [{"path": config.name}], "localModules": None})
        if request.url.path == _CREATE:
            return next(replies)
        assert request.headers.get_list("content-length") == ["3"]
        uploads.append(request.read())
        return httpx.Response(200)

    with _client(handle) as client:
        assert _create_job(client, config).job_id == "job"
    assert uploads == [config.read_bytes()]


def test_symlinks_in_modules_fail_and_snapshots_are_cleaned(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(config.parent))
    (config.parent / "link").symlink_to(config)
    with (
        pytest.raises(DataLensValidationError, match="Symlink"),
        _files.prepare_files(config.parent, JobFileDeclarations(modules=(".",)), float("inf")),
    ):
        pytest.fail("unexpected module")
    assert not list(config.parent.glob("datalens-job-*"))


def test_stable_module_archives(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = config.parent
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    (root / "script.py").write_bytes(b"print(1)")
    declarations = JobFileDeclarations(modules=("script.py", "."))
    with _files.prepare_files(root, declarations, float("inf")) as first:
        single, package = first.by_hash.values()
        with ZipFile(single.file) as archive:
            assert archive.namelist() == ["script.py"]
        with ZipFile(package.file) as archive:
            assert archive.namelist() == ["job.yaml", "script.py"]
    assert not single.file.exists()
    monkeypatch.chdir(root)
    with _files.prepare_files(Path(), declarations, float("inf")) as second:
        assert first.metadata == second.metadata


@pytest.mark.skipif(sys.platform == "win32", reason="Unix symlink traversal through ..")
def test_relative_symlink_resolution(config: Path) -> None:
    root = config.parent
    (root / "dir/child").mkdir(parents=True)
    (root / "dir/script.py").write_bytes(b"nested")
    (root / "link").symlink_to("dir/child")
    with _files.prepare_files(root, JobFileDeclarations(inputs=("link/../script.py",)), float("inf")) as files:
        assert next(iter(files.by_hash.values())).file.read_bytes() == b"nested"


@pytest.mark.parametrize("name", ["job.yaml/../job.yaml", "absolute", "indirect", "loop", "outside", "via-file"])
def test_invalid_path_components(config: Path, name: str) -> None:
    root = config.parent
    (root / "absolute").symlink_to(config)
    (root / "indirect").symlink_to("absolute")
    (root / "loop").symlink_to("loop")
    (root / "outside").symlink_to(f"../{root.name}/job.yaml")
    (root / "via-file").symlink_to("job.yaml/../job.yaml")
    with (
        pytest.raises(DataLensValidationError),
        _files.prepare_files(root, JobFileDeclarations(inputs=(name,)), float("inf")),
    ):
        pytest.fail("accepted invalid path")


def test_relative_symlink_chain_within_yaml_directory(config: Path) -> None:
    root = config.parent
    (root / "sub").mkdir()
    (root / "sub/link").symlink_to("../job.yaml")
    (root / "alias").symlink_to("sub/link")
    declarations = JobFileDeclarations(inputs=("alias",))
    with _files.prepare_files(root, declarations, float("inf")) as files:
        assert files.metadata.inputs[0].path == "alias"
        assert next(iter(files.by_hash.values())).file.read_bytes() == config.read_bytes()


@pytest.mark.parametrize("name", [".zip", ".ZIP", "module.Zip"])
def test_zip_module_is_not_repacked(config: Path, name: str) -> None:
    module = config.parent / name
    with ZipFile(module, "w") as archive:
        archive.writestr("script.py", "print(1)")
    declarations = JobFileDeclarations(modules=(name,))
    with _files.prepare_files(config.parent, declarations, float("inf")) as files:
        assert next(iter(files.by_hash.values())).file.read_bytes() == module.read_bytes()


def test_file_limits_count_only_distinct_content(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_files, "_MAX_TOTAL", 2)
    monkeypatch.setattr(_files, "_MAX_FILE", 2)
    root = config.parent
    (root / "a").write_bytes(b"ab")
    (root / "b").write_bytes(b"ab")
    declarations = JobFileDeclarations(inputs=("a", "b"))
    with _files.prepare_files(root, declarations, float("inf")) as files:
        assert files.size == 2
        assert len(files.by_hash) == 1
    for data, match in [(b"c", "10 GiB"), (b"abc", "5 GiB")]:
        (root / "b").write_bytes(data)
        with (
            pytest.raises(DataLensValidationError, match=match),
            _files.prepare_files(root, declarations, float("inf")),
        ):
            pytest.fail("size limit ignored")


@pytest.mark.parametrize(
    "change",
    [
        {"sha256": "unknown"},
        {"presignedUrl": "http://example/file"},
        {"presignedUrl": "https://user@host/file"},
        {"presignedUrl": "https://host/file#secret"},
        {"requiredHeaders": {"Content-Length": "4"}},
        {"requiredHeaders": {"Content-Length": "4", "content-length": "3"}},
        {"requiredHeaders": {"Content-Length": "3", "content-length": "4"}},
        {"requiredHeaders": {"Transfer-Encoding": "chunked"}},
        {"requiredHeaders": {"invalid": 2}},
    ],
)
def test_invalid_instructions_never_upload(config: Path, change: dict[str, object]) -> None:
    config.write_bytes(b"abc")

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={"inputFiles": [{"path": "job.yaml"}]})
        assert request.url.path == _CREATE
        return _required([{**_upload_instruction(config.read_bytes()), **change}])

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
            return _required([_upload_instruction(b"")])
        assert request.headers["content-length"] == "0"
        assert request.content == b""
        if status == 0:
            raise httpx.ConnectError(_URL)
        return httpx.Response(status, headers={"location": "https://another.example"})

    with _client(handle) as client, pytest.raises(DataLensError) as error:
        _builder(client, config).build()
    assert calls == [_PARSE, _CREATE, "/file"] + ([_CREATE] if status == 204 else [])
    if status != 204:
        assert "'empty'" in str(error.value)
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
        _create_job(client, config)
    if response.status_code == 412 or response.json().get("code") == "INVALID_ARGUMENT":
        assert error.value.context.status_code == response.status_code
    else:
        assert isinstance(error.value, InvalidResponseError)


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("poll", [True, False])
def test_null_operation_fields_allow_job_creation(config: Path, poll: bool) -> None:
    done = {**_DONE, "error": None}
    pending = {**_PENDING, "response": None, "error": None}

    def handle(request: httpx.Request) -> httpx.Response:
        replies = {_PARSE: {}, _CREATE: pending if poll else done, _GET: done}
        return httpx.Response(200, json=replies[request.url.path])

    with _client(handle) as client:
        assert _create_job(client, config) == LakehouseJobCreated("job", "op")


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("rpc", [_CREATE, _GET])
def test_null_error_details_keep_job_failure(config: Path, rpc: str) -> None:
    failure = {"code": 13, "message": "storage failed", "details": None}
    failed = {**_PENDING, "done": True, "error": failure}

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == rpc:
            return httpx.Response(200, json=failed)
        return _pending_response(request)

    with _client(handle) as client:
        completed = _builder(client, config).build().wait()
    with pytest.raises(LakehouseJobCreationError) as error:
        LakehouseJobCreated.from_operation(completed)
    assert error.value.operation_id == "op"
    assert error.value.operation.error == LakehouseOperationError(code=13, message="storage failed")
    assert error.value.operation.raw == failed


def test_null_operation_fields_preserve_raw_on_refresh(config: Path) -> None:
    pending = {**_PENDING, "response": None}
    done = {**_DONE, "error": None}

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={_PARSE: {}, _CREATE: pending, _GET: done}[request.url.path])

    with _client(handle) as client:
        operation = _builder(client, config).build()
        assert operation.raw == pending
        assert operation.refresh().raw == done


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize(
    ("rpc", "invalid"),
    [
        (_CREATE, {"id": "op", "done": False}),
        (_CREATE, {**_PENDING, "done": True, "error": {"message": "cloud-token"}}),
        (_CREATE, {**_DONE, "response": {}}),
        (_GET, {**_DONE, "response": {}}),
    ],
)
def test_invalid_operation_keeps_known_id(
    config: Path,
    rpc: str,
    invalid: dict[str, object],
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == rpc:
            return httpx.Response(200, json=invalid)
        return _pending_response(request)

    with _client(handle) as client, pytest.raises(InvalidResponseError) as error:
        _create_job(client, config)
    assert error.value.operation_id == "op"
    assert "cloud-token" not in str(error.value)


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(403, json={"message": "forbidden"}), DataLensAPIError),
        (httpx.Response(200, json={**_DONE, "id": "another"}), InvalidResponseError),
    ],
)
def test_poll_failure_leaves_operation_available(
    config: Path,
    response: httpx.Response,
    error: type[Exception],
) -> None:
    replies = iter([response, httpx.Response(200, json=_DONE)])

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _GET:
            assert json.loads(request.content) == {"operationId": "op"}
            return next(replies)
        return _pending_response(request)

    with _client(handle) as client:
        operation = _builder(client, config).build()
        with pytest.raises(error):
            operation.wait()
        assert operation.id == "op"
        assert operation.refresh().done


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 0.0

    def advance(seconds: float) -> None:
        nonlocal now
        now += seconds

    monkeypatch.setattr(time, "monotonic", lambda: now)
    monkeypatch.setattr(time, "sleep", advance)
    monkeypatch.setattr(time, "perf_counter", lambda: now)
    monkeypatch.setattr(time, "time", lambda: now)


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("result", ["pending", "success", "failure"])
@pytest.mark.parametrize("delay", ["wakeup", "decode"])
def test_deadline_after_read_keeps_latest_operation(
    config: Path,
    result: str,
    delay: str,
) -> None:
    latest = _operation_response(result)

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _CREATE:
            return httpx.Response(200, json=latest)
        assert request.url.path == _PARSE
        return httpx.Response(200, json={})

    with _client(handle) as client, _delay_after_read(delay):
        operation = _builder(client, config).build(timeout=2)
    assert operation.raw == latest


def _operation_response(result: str) -> dict[str, object]:
    if result == "success":
        return _DONE
    if result == "failure":
        return {**_PENDING, "done": True, "error": {"code": 13, "message": "storage failed"}}
    return {**_PENDING, "metadata": {"step": 2}}


@contextmanager
def _delay_after_read(delay: str) -> Iterator[None]:
    start = _http_limits._start
    decode = json.loads
    target_ready = False

    def delayed_caller(
        deadline: float | None,
        action: Callable[[], httpx.Response],
        *,
        cleanup: Callable[[], None] | None = None,
    ) -> Future[httpx.Response]:
        nonlocal target_ready
        result = start(deadline, action, cleanup=cleanup)
        # Advance the clock only after the worker has published the complete response.
        target_ready = result.result(timeout=2).request.url.path == _CREATE
        if target_ready and delay == "wakeup":
            time.sleep(2)
        return result

    def slow_decode(data: str, **kwargs: Any) -> Any:
        if target_ready and delay == "decode":
            time.sleep(2)
        return decode(data, **kwargs)

    with patch.object(_http_limits, "_start", delayed_caller), patch.object(json, "loads", slow_decode):
        yield


@pytest.mark.usefixtures("clock")
def test_deadline_before_end_of_stream_rejects_late_create(config: Path) -> None:
    def chunks() -> Iterator[bytes]:
        yield json.dumps(_DONE).encode()
        time.sleep(3)

    stream = _Stream(chunks())

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        assert request.url.path == _CREATE
        return httpx.Response(200, stream=stream)

    with _client(handle) as client, pytest.raises(DataLensJobTimeoutError):
        _builder(client, config).build(timeout=2)
    assert stream.closed.wait(1)


def test_timed_out_operation_can_be_refreshed(config: Path) -> None:
    finished = False

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _GET and finished:
            return httpx.Response(200, json=_DONE)
        return _pending_response(request)

    with _client(handle) as client:
        with pytest.raises(DataLensOperationTimeoutError) as error:
            _builder(client, config).build().wait(timeout=0.1)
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


@pytest.mark.parametrize("limit", [0, 20])
def test_oversized_upload_challenge_keeps_http_error(
    config: Path,
    monkeypatch: pytest.MonkeyPatch,
    limit: int,
) -> None:
    monkeypatch.setattr(JobRPC.CREATE, "upload_challenge_max_bytes", limit)

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        response = _required([_upload_instruction(config.read_bytes())])
        response.headers["x-request-id"] = "request-1"
        return response

    with _client(handle) as client, pytest.raises(DataLensAPIError) as error:
        _builder(client, config).build()
    assert error.value.context.status_code == 400
    assert error.value.context.request_id == "request-1"


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize(("rpc", "backoff"), [(_CREATE, 1.0), (_GET, 0.1)])
@pytest.mark.parametrize("header", ["30", "Thu, 01 Jan 1970 00:00:30 GMT", "0", "invalid", "-1", "inf"])
def test_rate_limit_respects_retry_after(
    config: Path,
    rpc: str,
    backoff: float,
    header: str,
) -> None:
    attempts = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path != rpc:
            return _pending_response(request)
        attempts.append(time.monotonic())
        if len(attempts) == 1:
            return httpx.Response(429, headers={"Retry-After": header}, json={})
        return httpx.Response(200, json=_DONE)

    with _client(handle) as client:
        operation = _builder(client, config).build(timeout=60)
        assert operation.wait(timeout=60).done
    assert attempts == [0, 30 if header == "30" or header.endswith("GMT") else backoff]


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("rpc", [_CREATE, _GET])
@pytest.mark.parametrize("delay", [5, 30])
def test_rate_limit_stops_when_retry_cannot_fit(
    config: Path,
    rpc: str,
    delay: int,
) -> None:
    attempts = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path != rpc:
            return _pending_response(request)
        attempts.append(time.monotonic())
        return httpx.Response(429, headers={"Retry-After": str(delay)}, json={})

    with _client(handle) as client, pytest.raises(DataLensAPIError) as error:
        _builder(client, config).build(timeout=5).wait(timeout=5)
    assert error.value.context.status_code == 429
    assert error.value.context.retry_after == delay
    assert attempts == [0]
    assert time.monotonic() == 0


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
def test_create_does_not_retry_local_auth_io_errors(config: Path) -> None:
    headers = [*_auth_headers("parse-key"), FileNotFoundError("missing credentials")]
    with (
        patch.object(StaticYCIAMAuthProvider, "get_headers", side_effect=headers) as auth,
        _client(_pending_response) as client,
        pytest.raises(FileNotFoundError),
    ):
        _builder(client, config).build(timeout=6)
    assert auth.call_count == 2


@pytest.mark.usefixtures("clock")
def test_last_pending_operation_survives_timeout(config: Path) -> None:
    polls = iter(
        [
            httpx.Response(200, json={**_PENDING, "metadata": {"step": 2}}),
            httpx.Response(200, json=_DONE),
        ]
    )

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _GET:
            return next(polls)
        return _pending_response(request)

    with _client(handle) as client:
        with pytest.raises(DataLensOperationTimeoutError) as error:
            _builder(client, config).build().wait(timeout=1)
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


@pytest.mark.parametrize("path", [_PARSE, _CREATE])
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
            return _pending_response(request)
        payload = {"message": message, "requestId": _URL, "code": "cloud-token", "details": {"presignedUrl": _URL}}
        content = json.dumps(payload).replace("presignedUrl", r"presigned\u0055rl")
        return httpx.Response(403, content=content, headers={"x-request-id": "cloud-token"})

    with _client(handle) as client, pytest.raises(DataLensError) as error:
        _builder(client, config).build()
    failure = error.value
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
        self.closed = Event()

    def __iter__(self) -> Iterator[bytes]:
        return self.chunks

    def close(self) -> None:
        self.closed.set()


@pytest.mark.usefixtures("clock")
def test_completed_operation_does_not_wait_for_stream_close(config: Path) -> None:
    closing = Event()
    release = Event()

    class SlowCloseStream(_Stream):
        def close(self) -> None:
            closing.set()
            time.sleep(3)
            release.wait(5)
            super().close()

    stream = SlowCloseStream(iter([json.dumps(_DONE).encode()]))

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _CREATE:
            return httpx.Response(200, stream=stream)
        return _pending_response(request)

    with _client(handle) as client:
        try:
            operation = _builder(client, config).build(timeout=2)
            assert LakehouseJobCreated.from_operation(operation) == LakehouseJobCreated("job", "op")
            assert closing.wait(1)
            assert not stream.closed.is_set()
        finally:
            release.set()
    assert stream.closed.wait(1)


class _FailingCloseStream(_Stream):
    def close(self) -> None:
        super().close()
        raise httpx.CloseError("connection already closed")


@pytest.mark.usefixtures("clock")
def test_oversized_400_is_not_retried_on_close_error(config: Path) -> None:
    stream = _FailingCloseStream(_response_chunks("length"))
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        assert calls == [_PARSE, _CREATE]
        headers = {"content-length": str((16 << 20) + 1), "x-request-id": "req"}
        return httpx.Response(400, headers=headers, stream=stream)

    with _client(handle) as client, pytest.raises(DataLensAPIError) as error:
        _builder(client, config).build()
    assert stream.closed.wait(1)
    assert error.value.context.status_code == 400
    assert error.value.context.request_id == "req"


@pytest.mark.usefixtures("clock")
def test_close_errors_preserve_upload_challenge_put_and_operation(config: Path) -> None:
    challenge = _required([_upload_instruction(config.read_bytes())])
    replies = iter([(400, challenge.content), (204, b""), (200, json.dumps(_DONE).encode())])
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={"inputFiles": [{"path": config.name}]})
        calls.append((request.method, request.url.path))
        status, content = next(replies)
        return httpx.Response(status, stream=_FailingCloseStream(iter([content])))

    with _client(handle) as client:
        assert _create_job(client, config) == LakehouseJobCreated("job", "op")
    assert calls == [("POST", _CREATE), ("PUT", "/file"), ("POST", _CREATE)]


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("case", ["large", "length", "idle", "interrupted", "progress"])
def test_upload_response_stream_limits(
    config: Path,
    case: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(JobRPC.CREATE, "upload_challenge_max_bytes", 32)
    calls = []

    stream = _Stream(_response_chunks(case))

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
    assert stream.closed.wait(1)
    assert calls == [_PARSE, _CREATE]
    assert error.value.context.status_code == 400
    assert error.value.context.request_id == "req"
    if case == "progress":
        assert error.value.context.message == "a b"


def _response_chunks(case: str) -> Iterator[bytes]:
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
    resolve = _files._resolve

    def swap(root: Path, name: str) -> Path:
        path = resolve(root, name)
        source.rename(base / "saved")
        source.symlink_to(config.parent, target_is_directory=True)
        return path

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == _PARSE
        return httpx.Response(200, json={group: [{"path": "src/script.py" if group == "inputFiles" else "src"}]})

    monkeypatch.setattr(_files, "_resolve", swap)
    with _client(handle) as client, pytest.raises(DataLensValidationError):
        _builder(client, yaml).build()


@pytest.mark.parametrize("status", [200, 400])
def test_deadline_closes_stalled_response(config: Path, status: int) -> None:
    started = Event()

    def chunks() -> Iterator[bytes]:
        started.set()
        stream.closed.wait(5)
        yield b"{}"

    stream = _Stream(chunks())

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        return httpx.Response(status, stream=stream)

    with _client(handle) as client:
        try:
            with pytest.raises(DataLensJobTimeoutError):
                _builder(client, config).build(timeout=0.25)
            assert started.is_set()
            assert stream.closed.wait(1)
        finally:
            stream.close()


def test_stalled_error_body_keeps_status_even_if_transport_ignores_timeout(config: Path) -> None:
    released = Event()
    closing = Event()
    closed = Event()
    calls = []

    class StalledStream(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            yield b"{"
            released.wait(5)
            yield b"}"

        def close(self) -> None:
            closing.set()
            released.wait(5)
            closed.set()

    stream = StalledStream()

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
        assert closing.wait(1)
        assert not closed.is_set()
    finally:
        released.set()
    assert closed.wait(1)


class _SessionProbe:
    def __init__(self, config: Path) -> None:
        self.requests: list[httpx.Request] = []
        self.observed: list[str] = []
        challenge = _required([_upload_instruction(config.read_bytes())])
        self.creates = iter([challenge, httpx.Response(200, json=_PENDING)])

    def hook(self, event: httpx.Request | httpx.Response) -> None:
        assert isinstance(event, httpx.Request)
        self.observed.append(event.url.path)
        event.headers["x-private"] = "sdk"

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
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
        return next(self.creates) if request.url.path == _CREATE else httpx.Response(200, json=_DONE)


@pytest.mark.usefixtures("clock")
def test_job_rpcs_share_the_session_and_signed_put_skips_hooks(config: Path) -> None:
    probe = _SessionProbe(config)
    with DataLensClientYC(
        auth=_AUTH,
        base_url="https://storage.example",
        transport=httpx.MockTransport(probe.handler),
        event_hooks={"request": [probe.hook]},
    ) as client:
        assert _create_job(client, config).job_id == "job"
        assert client.get.lakehouse_operation(by_id="op").done
    assert probe.observed == [_PARSE, _CREATE, _CREATE, _GET, _GET]
    assert [r.method for r in probe.requests] == ["POST", "POST", "PUT", "POST", "POST", "POST"]


class _CountingTransport(httpx.MockTransport):
    closed = 0

    def close(self) -> None:
        self.closed += 1


def test_job_does_not_close_injected_session_or_change_normal_rpc_errors(config: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        return httpx.Response(403, json={"message": "denied", "details": {"role": "viewer"}})

    transport = _CountingTransport(handler)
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
            shared.post_json(_CREATE, {})
        assert other.value.context.details == {"role": "viewer"}
    assert transport.closed == 1


class _JSONOnlyClient:
    def post_json(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: RetryPolicy = DEFAULT_RETRY_POLICY,
        accept_response: ResponseAcceptancePredicate | None = None,
    ) -> dict[str, object]:
        assert path == _GET
        return dict(_DONE)

    post_json_object = post_json


def test_json_only_client_can_use_other_apis(config: Path) -> None:
    with DataLensClientYC(http_client=_JSONOnlyClient()) as client:
        with pytest.raises(DataLensConfigurationError, match="transport="):
            client.get.lakehouse_job(by_id="job")
        with pytest.raises(DataLensConfigurationError, match="transport="):
            next(client.list.lakehouse_jobs(collection="collection").pages())
        with pytest.raises(DataLensConfigurationError, match="transport="):
            _builder(client, config).build()
        assert client.get.lakehouse_operation(by_id="op").done


class _TestTransformer:
    def __init__(self) -> None:
        self.failures: list[DataLensAPIError] = []

    def transform(self, exception: DataLensAPIError) -> Exception:
        self.failures.append(exception)
        return DataLensError("transformed")


@pytest.mark.usefixtures("clock")
def test_job_retries_before_applying_custom_error_transformer(config: Path) -> None:
    transformer = _TestTransformer()
    statuses = iter([503, 403])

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
            error_transformer=transformer,
        ) as shared,
        DataLensClientYC(http_client=shared) as client,
        pytest.raises(DataLensError, match="transformed"),
    ):
        _builder(client, config).build()
    failures = transformer.failures
    assert len(failures) == 1
    assert failures[0].context.attempts == 2
    assert failures[0].context.status_code == 403
    assert failures[0].context.request_id == "request-2"
    assert "secret-value" not in str(failures[0])


@pytest.mark.usefixtures("clock")
def test_slow_503_cannot_consume_retry_budget(config: Path) -> None:
    attempts = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path != _CREATE:
            return _pending_response(request)
        attempts.append(time.monotonic())
        if len(attempts) == 1:
            return httpx.Response(503, stream=_Stream(_trickle()))
        return httpx.Response(200, json=_DONE)

    with _client(handle) as client:
        assert _builder(client, config).build(timeout=6).done
    assert len(attempts) == 2


def _trickle() -> Iterator[bytes]:
    for _ in range(12):
        time.sleep(0.8)
        yield b" "


@pytest.mark.parametrize("encoding", ["utf-16", "utf-32", "NaN", "Infinity", "-Infinity"])
@pytest.mark.parametrize("status", [200, 400])
def test_invalid_wire_json_never_triggers_upload(
    config: Path,
    encoding: str,
    status: int,
) -> None:
    body = _invalid_body(config, encoding, status)

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        if request.url.path == _PARSE:
            return httpx.Response(200, json={"inputFiles": [{"path": "job.yaml"}]})
        return httpx.Response(status, content=body, headers={"x-request-id": "wire-id"})

    with _client(handle) as client, pytest.raises(DataLensAPIError) as error:
        _builder(client, config).build()
    assert error.value.context.request_id == "wire-id"
    assert error.value.context.status_code == (502 if status == 200 else 400)


def _invalid_body(
    config: Path,
    encoding: str,
    status: int,
) -> bytes:
    instruction = _upload_instruction(config.read_bytes())
    data = json.dumps(_DONE if status == 200 else _required([instruction]).json())
    if encoding.startswith("utf-"):
        return data.encode(encoding)
    return (data[:-1] + ',"invalid":' + encoding + "}").encode()


@pytest.mark.parametrize(
    ("detail", "expected"),
    [
        ("  Jobs storage\nfailed.\t", "Jobs storage failed."),
        ("Backend error: cloud-token", ""),
        ("Backend error\x1b", ""),
        (_URL, ""),
        ("я" * 520, "я" * 512 + "…"),
    ],
)
@pytest.mark.usefixtures("clock")
def test_operation_error_keeps_only_safe_text(
    config: Path,
    detail: str,
    expected: str,
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path != _CREATE:
            return _pending_response(request)
        return httpx.Response(200, json={**_PENDING, "done": True, "error": {"code": 13, "message": detail}})

    with _client(handle) as client:
        operation = _builder(client, config).build()
    assert operation.error is not None
    assert operation.error.message == expected
    with pytest.raises(LakehouseJobCreationError) as error:
        LakehouseJobCreated.from_operation(operation)
    assert str(error.value) == "Job creation failed (operation 'op')"
    assert error.value.operation_id == "op"


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("token", ["parse-key", "retry-key", "create-key"])
def test_job_error_filters_rotated_credentials(config: Path, token: str) -> None:
    headers = _auth_headers("parse-key", "retry-key", "create-key")
    attempts = []

    def handle(request: httpx.Request) -> httpx.Response:
        attempts.append(request.headers["authorization"])
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        if len(attempts) == 2:
            raise httpx.ReadError("reset")
        failure = {"code": 13, "message": f"Backend error: {token}"}
        return httpx.Response(200, json={**_PENDING, "done": True, "error": failure})

    with patch.object(StaticYCIAMAuthProvider, "get_headers", side_effect=headers), _client(handle) as client:
        operation = _builder(client, config).build()
    assert attempts == [item["Authorization"] for item in headers]
    assert token not in repr(operation)
    assert token not in repr(operation.raw)


def _auth_headers(*tokens: str) -> list[dict[str, str]]:
    return [{"Authorization": f"Bearer {token}"} for token in tokens]


@pytest.mark.usefixtures("clock")
def test_job_filters_credentials_set_by_transport(config: Path) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path != _CREATE:
            return _pending_response(request)
        request.headers["authorization"] = "Bearer transport-key"
        failure = {"code": 13, "message": "Backend error: transport-key"}
        return httpx.Response(200, json={**_PENDING, "done": True, "error": failure})

    with _client(handle) as client:
        operation = _builder(client, config).build()
    assert "transport-key" not in repr(operation.raw)


def test_http_error_filters_previous_credentials_only_for_current_submission(config: Path) -> None:
    headers = _auth_headers("old-key", "new-key", "another-key", "last-key")

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        return httpx.Response(403, headers={"x-request-id": "old-key"}, json={"code": "old-key", "message": "old-key"})

    with patch.object(StaticYCIAMAuthProvider, "get_headers", side_effect=headers), _client(handle) as client:
        builder = _builder(client, config)
        with pytest.raises(DataLensAPIError) as first:
            builder.build()
        with pytest.raises(DataLensAPIError) as second:
            builder.build()
    assert "old-key" not in str(first.value)
    assert first.value.context.request_id is None
    assert first.value.context.code is None
    assert second.value.context.message == "old-key"


class _WrappedClient(DataLensHTTPClient):
    observed: list[str]

    def post_json(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: RetryPolicy = DEFAULT_RETRY_POLICY,
        accept_response: ResponseAcceptancePredicate | None = None,
    ) -> object | None:
        self.observed.append(path)
        return super().post_json(path, body, retry_policy=retry_policy, accept_response=accept_response)


def test_job_bypasses_json_overrides_but_keeps_put_transport(config: Path) -> None:
    replies = iter([_required([_upload_instruction(config.read_bytes())]), httpx.Response(200, json=_DONE)])
    uploads = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            uploads.append(request.content)
            return httpx.Response(204)
        if request.url.path == _PARSE:
            return httpx.Response(200, json={"inputFiles": [{"path": "job.yaml"}]})
        return next(replies)

    shared = _shared_client(_WrappedClient, handle)
    assert isinstance(shared, _WrappedClient)
    with shared, DataLensClientYC(http_client=shared) as client:
        assert _create_job(client, config).job_id == "job"
        assert shared.observed == []
    assert uploads == [config.read_bytes()]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows handle sharing")
def test_windows_pins_module_directory_while_open(config: Path) -> None:
    root = config.parent
    package = root / "pkg"
    package.mkdir()
    with _paths.open_root(root, root.stat()) as source, source.child("pkg") as child:
        assert child.is_directory
        with pytest.raises(PermissionError):
            package.rename(root / "moved")
    package.rename(root / "released")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows alternate data streams")
def test_windows_rejects_alternate_data_streams(config: Path) -> None:
    declarations = JobFileDeclarations(inputs=("job.yaml:hidden",))
    with (
        pytest.raises(DataLensValidationError, match="alternate data streams"),
        _files.prepare_files(
            config.parent,
            declarations,
            float("inf"),
        ),
    ):
        pytest.fail("accepted alternate stream")


class _DerivedClient(DataLensHTTPClient):
    pass


@pytest.mark.parametrize("client_type", [_DerivedClient, _WrappedClient])
@pytest.mark.parametrize("status", [200, 412])
def test_subclass_uses_job_response_checks(
    config: Path,
    caplog: pytest.LogCaptureFixture,
    client_type: type[DataLensHTTPClient],
    status: int,
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        if status == 200:
            return httpx.Response(200, content=json.dumps(_DONE).encode("utf-16"))
        return _required([{"presignedUrl": _URL}], status=status)

    shared = _shared_client(client_type, handle)
    with shared, DataLensClientYC(http_client=shared) as client, pytest.raises(DataLensAPIError) as error:
        _builder(client, config).build()
    assert error.value.context.status_code == (502 if status == 200 else 412)
    assert "secret-value" not in str(error.value)
    assert "secret-value" not in caplog.text
    if isinstance(shared, _WrappedClient):
        assert shared.observed == []


def _shared_client(
    client_type: type[DataLensHTTPClient],
    handle: Callable[[httpx.Request], httpx.Response],
    *,
    request_hooks: list[Callable[[httpx.Request | httpx.Response], object]] | None = None,
) -> DataLensHTTPClient:
    shared = client_type(
        installation="yacloud",
        sdk_version="test",
        base_url="https://example.test",
        transport=httpx.MockTransport(handle),
        event_hooks={"request": request_hooks or []},
    )
    if isinstance(shared, _WrappedClient):
        shared.observed = []
    return shared


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("late_hook", [False, True])
def test_deadline_is_checked_after_request_hooks(config: Path, late_hook: bool) -> None:
    sent = []

    def pause(request: httpx.Request | httpx.Response) -> None:
        if request.url.path == _CREATE:
            time.sleep(2)

    def send(request: httpx.Request) -> httpx.Response:
        sent.append(request.url.path)
        return httpx.Response(200, json={} if request.url.path == _PARSE else _DONE)

    shared = _shared_client(DataLensHTTPClient, send, request_hooks=[] if late_hook else [pause])
    with shared, DataLensClientYC(http_client=shared) as client:
        hooks = shared.connection.client.event_hooks["request"]
        if late_hook:
            hooks.append(pause)
        with pytest.raises(DataLensJobTimeoutError):
            _builder(client, config).build(timeout=1)
        assert sent == [_PARSE]
        assert hooks == [pause]
        assert client.get.lakehouse_operation(by_id="op").done


class _RuntimeTransformer:
    def transform(self, exception: DataLensAPIError) -> RuntimeError:
        return RuntimeError("custom error")


@pytest.mark.usefixtures("clock")
def test_poll_preserves_operation_on_transformed_exception(config: Path) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _GET:
            return httpx.Response(403)
        return _pending_response(request)

    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="test",
            base_url="https://example.test",
            transport=httpx.MockTransport(handle),
            error_transformer=_RuntimeTransformer(),
        ) as shared,
        DataLensClientYC(http_client=shared) as client,
    ):
        operation = _builder(client, config).build()
        with pytest.raises(RuntimeError, match="custom error"):
            operation.wait()
        assert operation.id == "op"


class _InterruptedUpload(httpx.BaseTransport):
    def __init__(
        self,
        config: Path,
        stall: bool,
    ) -> None:
        self.instruction = _upload_instruction(config.read_bytes())
        self.stall = stall
        self.release = Event()
        self.started = Event()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={"inputFiles": [{"path": "job.yaml"}]})
        if request.url.path == _CREATE:
            return _required([self.instruction])
        assert request.method == "PUT"
        assert isinstance(request.stream, httpx.SyncByteStream)
        stream = iter(request.stream)
        assert next(stream)
        self.started.set()
        if self.stall:
            self.release.wait(5)
        raise httpx.WriteError("disconnected")


@pytest.mark.parametrize("stall", [False, True])
def test_interrupted_upload_closes_snapshot_before_cleanup(
    config: Path,
    monkeypatch: pytest.MonkeyPatch,
    stall: bool,
) -> None:
    opened = _track_snapshots(monkeypatch)
    transport = _InterruptedUpload(config, stall)
    expected = DataLensJobTimeoutError if stall else DataLensTransportError
    try:
        with DataLensClientYC(auth=_AUTH, transport=transport) as client, pytest.raises(expected) as error:
            _builder(client, config).build(timeout=0.5)
        assert transport.started.is_set()
        assert isinstance(error.value, expected)
        assert opened
        assert all(file.closed and not Path(file.name).exists() for file in opened)
    finally:
        transport.release.set()


def _track_snapshots(monkeypatch: pytest.MonkeyPatch) -> list[IO[Any]]:
    opened: list[IO[Any]] = []
    original = Path.open

    def track(
        path: Path,
        mode: str = "r",
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        file = original(path, mode, *args, **kwargs)
        if path.parent.name.startswith("datalens-job-") and mode == "rb":
            opened.append(file)
        return file

    monkeypatch.setattr(Path, "open", track)
    return opened


def test_unfiltered_operation_message_is_not_displayed() -> None:
    operation = LakehouseOperation(
        id="op", done=True, metadata={}, error=LakehouseOperationError(code=13, message=_URL)
    )
    with pytest.raises(LakehouseJobCreationError) as error:
        LakehouseJobCreated.from_operation(operation)
    assert "secret-value" not in str(error.value)
    assert error.value.operation_id == "op"


def test_nested_call_to_same_path_uses_normal_http_client(config: Path) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={})
        if json.loads(request.content) == {"nested": True}:
            return httpx.Response(403, json={"message": "denied", "details": {"role": "viewer"}})
        return httpx.Response(200, json=_DONE)

    def hook(request: httpx.Request) -> None:
        if request.url.path == _CREATE and "idempotencyKey" in json.loads(request.content):
            with pytest.raises(DataLensAPIError) as error:
                shared.post_json(_CREATE, {"nested": True})
            assert error.value.context.details == {"role": "viewer"}

    with _shared_client(DataLensHTTPClient, handle) as shared, DataLensClientYC(http_client=shared) as client:
        shared.connection.client.event_hooks["request"].append(hook)
        assert _create_job(client, config).job_id == "job"


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("slow_rpc", [_PARSE, _CREATE])
def test_rpc_uses_remaining_job_budget(config: Path, slow_rpc: str) -> None:
    attempts = []

    def handle(request: httpx.Request) -> httpx.Response:
        budget = request.extensions["timeout"]["read"]
        if request.url.path == slow_rpc:
            attempts.append(budget)
            time.sleep(min(budget, 35))
            if budget < 35:
                raise httpx.ReadTimeout("slow response")
        else:
            assert budget <= 90 - time.monotonic()
        return httpx.Response(200, json={_PARSE: {}, _CREATE: _PENDING, _GET: _DONE}[request.url.path])

    with _client(handle) as client:
        assert _builder(client, config).build(timeout=90).id == "op"
    assert attempts == [90]


@pytest.mark.parametrize("status", [200, 403])
def test_cleanup_failure_preserves_create_outcome(
    config: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == _PARSE:
            return httpx.Response(200, json={"inputFiles": [{"path": "job.yaml"}]})
        return httpx.Response(status, json=_DONE if status == 200 else {"message": "denied"})

    monkeypatch.setattr(tempfile.TemporaryDirectory, "cleanup", _fail_after_cleanup)
    with _client(handle) as client:
        if status == 200:
            assert _create_job(client, config) == LakehouseJobCreated("job", "op")
        else:
            with pytest.raises(DataLensAPIError) as error:
                _builder(client, config).build()
            assert error.value.context.status_code == status
    assert "Cannot remove temporary Job files" in caplog.text


_original_cleanup = tempfile.TemporaryDirectory.cleanup


def _fail_after_cleanup(directory: tempfile.TemporaryDirectory[str]) -> None:
    _original_cleanup(directory)
    raise PermissionError("locked file")


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("bypass", [False, True])
def test_upload_obeys_https_proxy_without_logging_url(
    config: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    bypass: bool,
) -> None:
    proxy = "http://proxy.example:3128"
    for key in ("https_proxy", "no_proxy", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", proxy)
    monkeypatch.setenv("NO_PROXY", "storage.example" if bypass else "other.example")
    caplog.set_level(logging.DEBUG)
    probe = _SessionProbe(config)
    with (
        DataLensClientYC(
            auth=_AUTH, base_url="https://storage.example", event_hooks={"request": [probe.hook]}
        ) as client,
        patch.object(httpx.HTTPTransport, "handle_request", side_effect=probe.handler),
        patch("httpx.HTTPTransport", return_value=httpx.MockTransport(probe.handler)) as storage,
    ):
        assert _create_job(client, config).job_id == "job"
    storage.assert_called_once_with(proxy=None if bypass else proxy)
    assert "secret-value" not in caplog.text


_JOB = {
    "id": "job-1",
    "name": "Example",
    "description": "Example job",
    "collectionId": "collection",
    "cloudEnvironmentId": "cloud-env",
    "yamlConfig": "cmd: date\n",
    "createdById": "user",
    "createdAt": {"seconds": "1796119200", "nanos": 0},
    "files": [
        {
            "fileDescriptor": {"path": "data.csv", "alias": "input"},
            "sha256": "a" * 64,
            "sizeBytes": "42",
            "compressionType": "NONE",
        }
    ],
}


def test_existing_namespaces_can_be_constructed_without_job_operations() -> None:
    ops = Mock()
    shared = {
        "spark_cluster_operations": ops,
        "spark_application_operations": ops,
        "trino_cluster_operations": ops,
        "cloud_environment_operations": ops,
        "cloud_environment_storage_operations": ops,
    }
    get = YCGetNamespace(
        sql_query_operations=ops,
        lakehouse_operation_operations=ops,
        chart_operations=ops,
        collection_operations=ops,
        connection_operations=ops,
        dashboard_operations=ops,
        dataset_operations=ops,
        folder_operations=ops,
        html_page_operations=ops,
        workbook_operations=ops,
        **shared,
    )
    listing = YCListNamespace(rest_catalog_operations=ops, **shared)
    with pytest.raises(DataLensConfigurationError, match="Job"):
        get.lakehouse_job(by_id="job")
    with pytest.raises(DataLensConfigurationError, match="Job"):
        listing.lakehouse_jobs(collection="collection")


def test_get_job_preserves_config_files_and_unknown_fields() -> None:
    raw = {**_JOB, "futureField": True}

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/rpc/getLakehouseJob"
        assert request.headers["accept"] == "application/json"
        assert json.loads(request.content) == {"jobId": "job-1"}
        assert request.headers["authorization"] == "Bearer cloud-token"
        assert request.headers["x-dl-org-id"] == "org"
        return httpx.Response(200, json=raw)

    with _client(handle) as client:
        job = client.get.lakehouse_job(by_id="job-1")
    assert isinstance(job, LakehouseJob)
    assert (job.id, job.name, job.description) == ("job-1", "Example", "Example job")
    assert (job.collection_id, job.cloud_environment_id, job.created_by_id) == ("collection", "cloud-env", "user")
    assert job.created_at == LakehouseTimestamp(seconds="1796119200", nanos=0)
    assert job.yaml_config == "cmd: date\n"
    assert job.files == (LakehouseJobFile("data.csv", "input", "a" * 64, 42, "NONE"),)
    assert job.raw == raw
    assert "cmd: date" not in repr(job)


def test_list_job_file_sizes_are_integers_and_preserve_raw_values() -> None:
    file = {"fileDescriptor": {"path": "data.csv"}, "sha256": "a" * 64}
    raw = {**_JOB, "files": [file, {**file, "sizeBytes": "9007199254740993"}]}
    with _client(lambda request: httpx.Response(200, json={"jobs": [raw]})) as client:
        (job,) = client.list.lakehouse_jobs(collection="collection")
    assert [item.size_bytes for item in job.files] == [0, 9007199254740993]
    assert job.raw == raw


@pytest.mark.parametrize("header", [None, "from-header"])
def test_get_unknown_job_preserves_permission_error(header: str | None) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            headers={"x-request-id": header} if header else {},
            json={"code": "PERMISSION_DENIED", "message": "Permission denied", "requestId": "request-1"},
        )

    with _client(handle) as client, pytest.raises(ForbiddenError) as error:
        client.get.lakehouse_job(by_id="unknown")
    context = error.value.context
    assert context.status_code == 403
    assert context.code == "PERMISSION_DENIED"
    assert context.message == "Permission denied"
    assert context.request_id == "request-1"


@pytest.mark.parametrize("empty", [{}, {"jobs": []}, {"jobs": None}])
def test_list_jobs_follows_empty_page_and_binds_jobs(empty: dict[str, object]) -> None:
    requests: list[dict[str, object]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rpc/getLakehouseJob":
            assert json.loads(request.content) == {"jobId": "job-1"}
            return httpx.Response(200, json={**_JOB, "name": "Refreshed"})
        assert request.url.path == "/rpc/listLakehouseJobs"
        assert request.headers["accept"] == "application/json"
        assert request.headers["authorization"] == "Bearer cloud-token"
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return httpx.Response(200, json={**empty, "nextPageToken": "next+/=="})
        return httpx.Response(200, json={"jobs": [_JOB], "nextPageToken": ""})

    with _client(handle) as client:
        pages = client.list.lakehouse_jobs(collection=EntryLocation.collection("collection")).pages()
        assert not requests
        first = next(pages)
        assert first.items == ()
        assert first.next_page_token == "next+/=="
        assert requests == [{"collectionId": "collection", "pageSize": "10"}]
        last = next(pages)
        assert last.next_page_token == ""
        (job,) = last.items
        assert job.raw == _JOB
        assert job.yaml_config == _JOB["yamlConfig"]
        assert job.refresh().name == "Refreshed"
        assert list(pages) == []
    assert requests[1:] == [{"collectionId": "collection", "pageSize": "10", "pageToken": "next+/=="}]


@pytest.mark.parametrize("size", [1, 100])
def test_resume_job_list_with_explicit_token(size: int) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content) == {"collectionId": "я" * 50, "pageSize": str(size), "pageToken": "a+/="}
        return httpx.Response(200, json={"jobs": [_JOB, {**_JOB, "id": "job-2", "files": []}]})

    with _client(handle) as client:
        jobs = client.list.lakehouse_jobs(collection="я" * 50, page_size=size, page_token="a+/=")
        assert [job.id for job in jobs] == ["job-1", "job-2"]


def test_job_list_rejects_repeated_token() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"nextPageToken": "loop"})

    with _client(handle) as client, pytest.raises(InvalidResponseError, match="repeated nextPageToken"):
        list(client.list.lakehouse_jobs(collection="collection", page_token="loop"))


@pytest.fixture
def offline_client() -> Iterator[DataLensClientYC]:
    with _client(lambda request: pytest.fail("unexpected request")) as client:
        yield client


@pytest.mark.parametrize("value", ["", "  ", "x" * 51, None, 1])
def test_job_reads_validate_ids_before_http(offline_client: DataLensClientYC, value: Any) -> None:
    with pytest.raises(DataLensValidationError):
        offline_client.get.lakehouse_job(by_id=value)
    with pytest.raises(DataLensValidationError):
        offline_client.list.lakehouse_jobs(collection=value)


@pytest.mark.parametrize("size", [-1, 0, 101, 4294967297, True, 1.5, "10"])
def test_job_list_validates_page_size_before_http(offline_client: DataLensClientYC, size: Any) -> None:
    with pytest.raises(DataLensValidationError, match="page_size"):
        offline_client.list.lakehouse_jobs(collection="collection", page_size=size)


def test_job_list_rejects_workbooks_and_non_string_tokens(offline_client: DataLensClientYC) -> None:
    with pytest.raises(DataLensValidationError, match="collection"):
        offline_client.list.lakehouse_jobs(collection=EntryLocation.workbook("workbook"))
    invalid_token: Any = 42
    with pytest.raises(DataLensValidationError, match="page_token"):
        offline_client.list.lakehouse_jobs(collection="collection", page_token=invalid_token)


@pytest.mark.parametrize("page", [{"jobs": {}}, {"nextPageToken": 123}])
def test_invalid_job_page(page: dict[str, object]) -> None:
    with (
        _client(lambda request: httpx.Response(200, json=page)) as client,
        pytest.raises(InvalidResponseError, match="listLakehouseJobs"),
    ):
        next(client.list.lakehouse_jobs(collection="collection").pages())


@pytest.mark.parametrize(
    "invalid",
    [
        {"id": " "},
        {"id": "x" * 51},
        {"files": [{}]},
        {"files": [{"fileDescriptor": {"path": "a"}, "sha256": "hash", "sizeBytes": "-1"}]},
        {"createdAt": []},
        {"yamlConfig": 1},
    ],
)
def test_invalid_job_responses_do_not_expose_yaml(invalid: dict[str, object]) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        job = {**_JOB, **invalid}
        return httpx.Response(200, json=job if request.url.path == "/rpc/getLakehouseJob" else {"jobs": [job]})

    with _client(handle) as client:
        with pytest.raises(InvalidResponseError, match="getLakehouseJob") as get_error:
            client.get.lakehouse_job(by_id="job-1")
        with pytest.raises(InvalidResponseError, match="listLakehouseJobs") as list_error:
            list(client.list.lakehouse_jobs(collection="collection"))
    assert "cmd: date" not in str(get_error.value)
    assert "cmd: date" not in str(list_error.value)


@pytest.mark.parametrize("header", ["safe-request-id", "cloud-token"])
def test_job_reads_filter_error_credentials(header: str, caplog: pytest.LogCaptureFixture) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        request.headers["authorization"] = "Bearer transport-key"
        return httpx.Response(
            403,
            headers={"x-request-id": header},
            json={"code": "cloud-token", "message": "bad transport-key", "requestId": "cloud-token"},
        )

    caplog.set_level(logging.DEBUG)
    with _client(handle) as client, pytest.raises(ForbiddenError) as error:
        next(client.list.lakehouse_jobs(collection="collection").pages())
    context = error.value.context
    assert context.request_id == (header if header == "safe-request-id" else None)
    assert context.code is None
    assert context.message == "Request failed"
    for secret in ("cloud-token", "transport-key"):
        assert secret not in str(error.value)
        assert secret not in caplog.text


@pytest.mark.parametrize("body", [b"", b"null", b"[]", b'{"value":NaN}', "{}".encode("utf-16"), b"\xff"])
def test_list_rejects_malformed_second_page(body: bytes) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if "pageToken" not in json.loads(request.content):
            return httpx.Response(200, json={"jobs": [_JOB], "nextPageToken": "more"})
        return httpx.Response(200, content=body)

    with _client(handle) as client:
        jobs = iter(client.list.lakehouse_jobs(collection="collection"))
        assert next(jobs).id == "job-1"
        with pytest.raises(InvalidResponseError, match="listLakehouseJobs"):
            next(jobs)


def test_job_read_uses_injected_session_once_without_json_overrides() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"message": "temporarily unavailable"})

    shared = _shared_client(_WrappedClient, handle)
    with shared, DataLensClientYC(http_client=shared) as client, pytest.raises(DataLensAPIError) as error:
        client.get.lakehouse_job(by_id="job-1")
    assert error.value.context.status_code == 503
    assert error.value.context.attempts == 1
    assert isinstance(shared, _WrappedClient)
    assert shared.observed == []


def test_get_job_rejects_oversized_success_before_reading() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-length": str((64 << 20) + 1)}, json=_JOB)

    with _client(handle) as client, pytest.raises(InvalidResponseError, match="size limit"):
        client.get.lakehouse_job(by_id="job-1")


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("slow", [True, False])
def test_get_job_ignores_slow_or_oversized_error_body(slow: bool) -> None:
    def chunks() -> Iterator[bytes]:
        if slow:
            time.sleep(1.1)
        else:
            yield b" " * (64 << 10)
        yield b'{"requestId":"body","message":"discarded"}'

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, headers={"x-request-id": "header"}, stream=_Stream(chunks()))

    with _client(handle) as client, pytest.raises(ForbiddenError) as error:
        client.get.lakehouse_job(by_id="job-1")
    assert error.value.context.request_id == "header"
    assert error.value.context.message == "Request failed"


@pytest.mark.usefixtures("clock")
def test_get_job_checks_deadline_at_eof() -> None:
    def chunks() -> Iterator[bytes]:
        yield json.dumps(_JOB).encode()
        time.sleep(30)

    stream = _Stream(chunks())
    with _client(lambda request: httpx.Response(200, stream=stream)) as client, pytest.raises(DataLensJobTimeoutError):
        client.get.lakehouse_job(by_id="job-1")
    assert stream.closed.wait(1)


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("failure", [httpx.ReadTimeout, httpx.ReadError, OSError, TimeoutError])
@pytest.mark.parametrize("before_headers", [True, False])
def test_get_job_deadline_takes_precedence_over_io_failure(
    failure: type[Exception],
    before_headers: bool,
) -> None:
    def fail_at_deadline() -> None:
        time.sleep(2)
        raise failure("connection lost")

    def chunks() -> Iterator[bytes]:
        yield b'{"id":'
        fail_at_deadline()

    def handle(request: httpx.Request) -> httpx.Response:
        if before_headers:
            fail_at_deadline()
        return httpx.Response(200, stream=_Stream(chunks()))

    with _client(handle) as client, pytest.raises(DataLensJobTimeoutError, match="getLakehouseJob"):
        client.get.lakehouse_job(by_id="job-1", timeout=2)


def test_get_job_wraps_early_transport_timeout() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise TimeoutError("cloud-token")

    with _client(handle) as client, pytest.raises(DataLensTransportError) as error:
        client.get.lakehouse_job(by_id="job-1", timeout=30)
    assert error.value.reason == "TimeoutError"
    assert "cloud-token" not in str(error.value)


@pytest.mark.parametrize("failure", [OSError, TimeoutError, httpx.ReadError, httpx.ReadTimeout])
def test_list_jobs_wraps_early_read_failure(failure: type[Exception]) -> None:
    def chunks() -> Iterator[bytes]:
        yield b'{"jobs":['
        raise failure("cloud-token")

    stream = _Stream(chunks())
    with (
        _client(lambda request: httpx.Response(200, stream=stream)) as client,
        pytest.raises(DataLensTransportError) as error,
    ):
        next(client.list.lakehouse_jobs(collection="collection").pages())
    assert stream.closed.wait(1)
    assert error.value.url == "/rpc/listLakehouseJobs"
    assert error.value.attempts == 1
    assert error.value.reason == failure.__name__
    assert "cloud-token" not in str(error.value)


@pytest.mark.usefixtures("clock")
def test_list_job_deadline_is_per_page() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        time.sleep(1)
        if "pageToken" in json.loads(request.content):
            return httpx.Response(200, json={"jobs": [_JOB]})
        return httpx.Response(200, json={"nextPageToken": "next"})

    with _client(handle) as client:
        pages = client.list.lakehouse_jobs(collection="collection", timeout=1.5).pages()
        assert next(pages).next_page_token == "next"
        time.sleep(10)
        (job,) = next(pages).items
        with pytest.raises(DataLensJobTimeoutError):
            job.refresh(timeout=0.5)


@pytest.mark.parametrize("timeout", [0.0, -1.0, float("nan"), float("inf"), True])
def test_job_reads_validate_timeout_before_http(offline_client: DataLensClientYC, timeout: float) -> None:
    with pytest.raises(DataLensValidationError, match="timeout"):
        offline_client.get.lakehouse_job(by_id="job", timeout=timeout)
    with pytest.raises(DataLensValidationError, match="timeout"):
        offline_client.list.lakehouse_jobs(collection="collection", timeout=timeout)
