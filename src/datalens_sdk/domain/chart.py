from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol, cast

from typing_extensions import Self

from datalens_sdk.domain.chart_data import ChartData, ChartDataQuery
from datalens_sdk.domain.chart_types import ChartCategory
from datalens_sdk.domain.connection import _optional_str
from datalens_sdk.domain.entry_location import (
    EntryLocation,
    collection_id_from_location,
    dir_path_from_location,
    key_from_location,
    resolve_entry_move_location,
    validate_entry_name,
    workbook_id_from_location,
)
from datalens_sdk.domain.entry_types import EntryBranch
from datalens_sdk.domain.navigation import EntryRelation, EntryScope, LinkDirection, Pager, RelationOptions
from datalens_sdk.domain.ports import ChartOperations
from datalens_sdk.domain.revisions import EntryRevision, EntryRevisionsOptions
from datalens_sdk.domain.runtime_params import RuntimeParams
from datalens_sdk.domain.screenshot import (
    CHART_SCREENSHOT_HEIGHT,
    CHART_SCREENSHOT_WIDTH,
    DEFAULT_SCREENSHOT_TIMEOUT,
    EntityScreenshot,
    ScreenshotParams,
    ScreenshotRequest,
    ScreenshotTheme,
)
from datalens_sdk.errors import DataLensConfigurationError, DataLensValidationError
from datalens_sdk.serialization.artifacts import ArtifactPath, write_chart_artifact
from datalens_sdk.serialization.json_types import JsonValue

_UNBOUND = "Object is not bound to client operations. Use a client namespace."


class ChartUpdate(Protocol):
    def execute(self) -> Chart: ...


@dataclass(slots=True)
class Chart(ABC):
    id: str | None
    installation: str = ""
    name: str | None = None
    location: EntryLocation | None = None
    wire_type: str | None = None
    data: Mapping[str, object] = field(default_factory=dict)
    raw: Mapping[str, object] = field(default_factory=dict)
    response_snapshot: Mapping[str, JsonValue] = field(default_factory=dict, repr=False, compare=False)
    _operations: ChartOperations | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.name is None:
            self.name = _optional_str(self.raw.get("name"))

    @property
    def key(self) -> str | None:
        return _optional_str(self.raw.get("key")) or key_from_location(self.location, name=self.name)

    @property
    def dir_path(self) -> str | None:
        return dir_path_from_location(self.location) or _optional_str(self.raw.get("dir_path"))

    @property
    def workbook_id(self) -> str | None:
        return workbook_id_from_location(self.location) or _optional_str(self.raw.get("workbook_id"))

    @property
    def collection_id(self) -> str | None:
        return collection_id_from_location(self.location) or _optional_str(self.raw.get("collection_id"))

    @property
    def description(self) -> str | None:
        annotation = self.raw.get("annotation")
        if not isinstance(annotation, Mapping):
            return None
        return _optional_str(annotation.get("description"))

    @property
    def rev_id(self) -> str | None:
        """The revision loaded into this chart."""
        return _optional_str(self.raw.get("revId")) or _optional_str(self.raw.get("rev_id"))

    @property
    def saved_id(self) -> str | None:
        return _optional_str(self.raw.get("savedId")) or _optional_str(self.raw.get("saved_id"))

    @property
    def published_id(self) -> str | None:
        return _optional_str(self.raw.get("publishedId")) or _optional_str(self.raw.get("published_id"))

    def get_revisions(
        self,
        *,
        page_size: int = 200,
        page_token: str | None = None,
        rev_ids: Sequence[str] | None = None,
    ) -> Pager[EntryRevision]:
        """Lazily list this entry's revisions, optionally filtered or resumed.

        Iterating again fetches a fresh history. The revision loaded into this
        object does not restrict the history; content is read with client.get.
        """
        if self._operations is None:
            raise DataLensConfigurationError(_UNBOUND)
        if not self.id:
            raise DataLensValidationError("Cannot get revisions for a chart without an id")
        return self._operations.get_entry_revisions(
            self.id,
            EntryRevisionsOptions.create(page_size=page_size, page_token=page_token, rev_ids=rev_ids),
        )

    def get_relations(
        self,
        *,
        include_permissions_info: bool | None = None,
        link_direction: LinkDirection | None = None,
        page_size: int = 100,
        scope: EntryScope | None = None,
        max_depth: int | Literal["all"] = 1,
    ) -> Pager[EntryRelation]:
        """Lazily list related entries within max_depth links (default 1, "all" for unlimited).

        Use "from" for dependencies and "to" for dependents. Omit link_direction
        to use the server default at every depth. Multi-hop traversal follows all
        scopes and applies the scope filter to the returned entries.
        """
        if self._operations is None:
            raise DataLensConfigurationError(_UNBOUND)
        if not self.id:
            raise DataLensValidationError("Cannot get relations for a chart without an id")
        return self._operations.get_entry_relations(
            self.id,
            RelationOptions(
                include_permissions_info=include_permissions_info,
                link_direction=link_direction,
                page_size=page_size,
                scope=scope,
                max_depth=max_depth,
            ),
        )

    def rename(self, name: str) -> Self:
        if self._operations is None:
            raise DataLensConfigurationError(_UNBOUND)
        if not self.id:
            raise DataLensValidationError("Cannot rename a chart without an id")
        validate_entry_name(name=name, location=self.location)
        return cast(Self, self._operations.rename_chart(self, name))

    def move(self, location: EntryLocation, *, name: str | None = None) -> Self:
        if self._operations is None:
            raise DataLensConfigurationError(_UNBOUND)
        if not self.id:
            raise DataLensValidationError("Cannot move a chart without an id")
        resolved_location = resolve_entry_move_location(
            location, self.installation, self.workbook_id, name, "Chart move"
        )
        return cast(Self, self._operations.move_chart(self, resolved_location, name=name))

    def _write_artifact(
        self,
        path: ArtifactPath,
        *,
        split_tabs: bool,
    ) -> Path:
        return write_chart_artifact(
            path,
            self.response_snapshot,
            name=self.name,
            resource_id=self.id,
            category=self.category,
            split_tabs=split_tabs,
        )

    def to_file(self, path: ArtifactPath) -> Path:
        return self._write_artifact(path, split_tabs=False)

    def get_chart_data(
        self,
        *,
        params: RuntimeParams | None = None,
        rev_id: str | None = None,
        branch: EntryBranch | None = None,
    ) -> ChartData:
        """Execute this chart by ID and return its ordered results.

        Wizard and QL results are tables. Each Editor result is a table or an
        ``EditorChartRawData``. The loaded revision and local chart content are
        not sent. Pass ``rev_id`` or ``branch`` to select a revision; they are
        mutually exclusive, and ``rev_id=None`` sends no selector.
        ``params`` rejects revision selectors ``branch``/``revId`` and dashboard
        controls ``tab``/``state``; other names retain their chart-specific meaning.
        """
        if self._operations is None:
            raise DataLensConfigurationError(_UNBOUND)
        if not self.id:
            raise DataLensValidationError("Cannot get data for a chart without an id")
        return self._operations.get_chart_data(
            ChartDataQuery(chart_id=self.id, params=params, rev_id=rev_id, branch=branch)
        )

    def screenshot(
        self,
        *,
        width: int = CHART_SCREENSHOT_WIDTH,
        height: int = CHART_SCREENSHOT_HEIGHT,
        theme: ScreenshotTheme | None = None,
        params: ScreenshotParams | None = None,
        timeout: float = DEFAULT_SCREENSHOT_TIMEOUT,
    ) -> EntityScreenshot:
        """Render the revision loaded into this chart on the server and return it as a PNG.

        The chart fills the ``width`` x ``height`` viewport. ``params`` are chart
        parameters, keyed by field or parameter name.
        """
        if self._operations is None:
            raise DataLensConfigurationError(_UNBOUND)
        return self._operations.get_screenshot(
            ScreenshotRequest.create(
                entity_kind="chart",
                entity_id=self.id,
                width=width,
                height=height,
                params=params,
                rev_id=self.rev_id,
                theme=theme,
                timeout=timeout,
            )
        )

    @property
    @abstractmethod
    def category(self) -> ChartCategory: ...

    @property
    @abstractmethod
    def update(self) -> ChartUpdate: ...

    @abstractmethod
    def delete(self) -> None: ...
