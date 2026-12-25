"""Job RPC shapes from the CLI contract, pending publication in the Cloud OpenAPI spec."""

from __future__ import annotations

from collections.abc import Mapping
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator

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
