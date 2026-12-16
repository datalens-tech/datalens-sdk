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
