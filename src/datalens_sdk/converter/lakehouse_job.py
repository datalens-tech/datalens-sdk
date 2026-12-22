"""Job RPC shapes from the CLI contract, pending publication in the Cloud OpenAPI spec."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TypeVar
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator

from datalens_sdk.domain.lakehouse_job import (
    MAX_JOB_READ_ID_LENGTH,
    LakehouseJob,
    LakehouseJobFile,
    LakehouseJobListOptions,
)
from datalens_sdk.domain.lakehouse_operation import LakehouseTimestamp
from datalens_sdk.domain.navigation import Page
from datalens_sdk.domain.ports import LakehouseJobOperations
from datalens_sdk.domain.specs.lakehouse_job import (
    JobFileDeclarations,
    JobFileMetadata,
    JobFilesMetadata,
    LakehouseJobCreateSpec,
)
from datalens_sdk.errors import translate_invalid_response_error

_UPLOAD_TYPE = "type.googleapis.com/yandex.cloud.priv.lakehouse.platform.v1.jobs.FileUploadsRequired"


class _Declaration(BaseModel):
    model_config = ConfigDict(strict=True)
    path: str


class _Declarations(BaseModel):
    model_config = ConfigDict(strict=True)
    inputs: list[_Declaration] = Field(default_factory=list, alias="inputFiles")
    modules: list[_Declaration] = Field(default_factory=list, alias="localModules")

    @field_validator("inputs", "modules", mode="before")
    @classmethod
    def empty_declarations(cls, value: object) -> object:
        return [] if value is None else value


class FileUpload(BaseModel):
    model_config = ConfigDict(strict=True)
    sha256: str
    url: str = Field(alias="presignedUrl", repr=False)
    headers: dict[str, str] = Field(default_factory=dict, alias="requiredHeaders", repr=False)

    @field_validator("headers", mode="before")
    @classmethod
    def empty_headers(cls, value: object) -> object:
        return {} if value is None else value


_UPLOADS = TypeAdapter(list[FileUpload])


def get_payload(job_id: str) -> dict[str, object]:
    return {"jobId": job_id}


def list_payload(options: LakehouseJobListOptions, page_token: str | None) -> dict[str, object]:
    payload: dict[str, object] = {"collectionId": options.collection_id, "pageSize": str(options.page_size)}
    if page_token:
        payload["pageToken"] = page_token
    return payload


def parse_payload(config: str) -> dict[str, object]:
    return {"yamlConfig": config}


def file_declarations(raw: object) -> JobFileDeclarations:
    try:
        declarations = _Declarations.model_validate(raw)
    except ValidationError:
        raise translate_invalid_response_error(
            operation="parseLakehouseJobConfig", reason="invalid Job file declarations"
        ) from None
    return JobFileDeclarations(
        inputs=tuple(item.path for item in declarations.inputs),
        modules=tuple(item.path for item in declarations.modules),
    )


def create_payload(
    spec: LakehouseJobCreateSpec,
    config: str,
    metadata: JobFilesMetadata,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "collectionId": spec.collection_id,
        "cloudEnvironmentId": spec.cloud_environment_id,
        "name": spec.name,
        "yamlConfig": config,
        "idempotencyKey": str(uuid4()),
    }
    if spec.description:
        payload["description"] = spec.description
    if metadata.inputs or metadata.modules:
        payload["filesMetadata"] = {
            key: [_file_metadata(item) for item in items]
            for key, items in (("inputFiles", metadata.inputs), ("localModules", metadata.modules))
            if items
        }
    return payload


def _file_metadata(item: JobFileMetadata) -> dict[str, str]:
    return {"path": item.path, "sha256": item.sha256, "sizeBytes": str(item.size)}


def upload_detail(status: int, payload: object) -> Mapping[str, object] | None:
    if status != 400 or not isinstance(payload, Mapping):
        return None
    details = payload.get("details")
    items = details.get("details") if isinstance(details, Mapping) else None
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict) and item.get("@type") == _UPLOAD_TYPE:
                return item
    return None


def file_uploads(detail: Mapping[str, object]) -> list[FileUpload]:
    try:
        uploads = _UPLOADS.validate_python(detail.get("fileUploads"), strict=True)
        if uploads:
            return uploads
    except ValidationError:
        pass
    raise translate_invalid_response_error(operation="createLakehouseJob", reason="invalid file upload instructions")


class _FileDescriptor(BaseModel):
    path: str = Field(min_length=1)
    alias: str = ""


class _JobFile(BaseModel):
    descriptor: _FileDescriptor = Field(alias="fileDescriptor")
    sha256: str = Field(min_length=1)
    size_bytes: int = Field(alias="sizeBytes", default=0)
    compression_type: str = Field(alias="compressionType", default="FILE_COMPRESSION_TYPE_UNSPECIFIED")

    @field_validator("size_bytes", mode="before")
    @classmethod
    def parse_size(cls, value: object) -> int:
        if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
            raise ValueError("sizeBytes must be an unsigned decimal string")
        return int(value)

    def to_file(self) -> LakehouseJobFile:
        return LakehouseJobFile(
            path=self.descriptor.path,
            alias=self.descriptor.alias,
            sha256=self.sha256,
            size_bytes=self.size_bytes,
            compression_type=self.compression_type,
        )


class _Timestamp(BaseModel):
    seconds: str
    nanos: int | None = None


class _Job(BaseModel):
    id: str = Field(pattern=r"\S", max_length=MAX_JOB_READ_ID_LENGTH)
    name: str
    description: str = ""
    collection_id: str = Field(alias="collectionId")
    cloud_environment_id: str = Field(alias="cloudEnvironmentId")
    created_by_id: str = Field(alias="createdById")
    created_at: _Timestamp = Field(alias="createdAt")
    yaml_config: str = Field(alias="yamlConfig", repr=False)
    files: list[_JobFile] = Field(default_factory=list)


class _JobPage(BaseModel):
    jobs: list[dict[str, object]] | None = None
    next_page_token: str | None = Field(alias="nextPageToken", default=None)


_Response = TypeVar("_Response", bound=BaseModel)


def _validate_response(
    model: type[_Response],
    raw: dict[str, object],
    *,
    operation: str,
    reason: str,
) -> _Response:
    try:
        return model.model_validate(raw, strict=True)
    except ValidationError:
        raise translate_invalid_response_error(operation=operation, reason=reason) from None


def to_job(
    raw: dict[str, object],
    operations: LakehouseJobOperations,
    *,
    rpc_action: str,
) -> LakehouseJob:
    job = _validate_response(_Job, raw, operation=rpc_action, reason="invalid Job")
    return LakehouseJob(
        id=job.id,
        name=job.name,
        description=job.description,
        collection_id=job.collection_id,
        cloud_environment_id=job.cloud_environment_id,
        created_by_id=job.created_by_id,
        created_at=LakehouseTimestamp(seconds=job.created_at.seconds, nanos=job.created_at.nanos),
        yaml_config=job.yaml_config,
        files=tuple(item.to_file() for item in job.files),
        raw=raw,
        _operations=operations,
    )


def to_job_page(
    raw: dict[str, object],
    operations: LakehouseJobOperations,
    *,
    rpc_action: str,
) -> Page[LakehouseJob]:
    page = _validate_response(_JobPage, raw, operation=rpc_action, reason="invalid Job page")
    return Page(
        items=tuple(to_job(item, operations, rpc_action=rpc_action) for item in page.jobs or ()),
        next_page_token=page.next_page_token or "",
    )
