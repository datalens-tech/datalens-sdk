from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class LakehouseJobCreateSpec:
    config: Path
    name: str
    collection_id: str
    cloud_environment_id: str
    description: str | None = None


@dataclass(frozen=True, slots=True)
class JobFileDeclarations:
    inputs: tuple[str, ...] = ()
    modules: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class JobFileMetadata:
    path: str
    sha256: str
    size: int


@dataclass(frozen=True, slots=True)
class JobFilesMetadata:
    inputs: tuple[JobFileMetadata, ...] = ()
    modules: tuple[JobFileMetadata, ...] = ()
