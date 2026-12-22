from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast

from datalens_sdk.domain.dashboard_state import DashboardState, StateSelection
from datalens_sdk.domain.dashboard_state_builder import DashboardStateBuilder
from datalens_sdk.domain.dashboard_types import KNOWN_DASHBOARD_ITEM_TYPES, ValidationIssue
from datalens_sdk.domain.dashboard_update import DashboardUpdate
from datalens_sdk.domain.dashboard_validate import validate_dashboard
from datalens_sdk.domain.entry_location import (
    EntryLocation,
    key_from_location,
    resolve_entry_move_location,
    validate_entry_name,
    workbook_id_from_location,
)
from datalens_sdk.domain.navigation import EntryRelation, EntryScope, LinkDirection, Pager, RelationOptions
from datalens_sdk.domain.ports import DashboardOperations
from datalens_sdk.domain.revisions import EntryRevision, EntryRevisionsOptions
from datalens_sdk.domain.screenshot import (
    DASHBOARD_PAGE_PARAMS,
    DASHBOARD_SCREENSHOT_WIDTH,
    DEFAULT_SCREENSHOT_TIMEOUT,
    EntityScreenshot,
    ScreenshotParams,
    ScreenshotRequest,
    ScreenshotTheme,
)
from datalens_sdk.errors import DataLensConfigurationError, DataLensValidationError
from datalens_sdk.serialization.artifacts import ArtifactPath, write_dashboard_artifact
from datalens_sdk.serialization.json_types import JsonValue

_UNBOUND = "Object is not bound to client operations. Use a client namespace."


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _optional_number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    return float(value) if isinstance(value, (int, float)) else None


def _mapping(value: object) -> Mapping[str, object]:
    return cast("Mapping[str, object]", value) if isinstance(value, Mapping) else {}


def _sequence(value: object) -> Sequence[object]:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return value
    return ()


def _mappings(value: object) -> tuple[Mapping[str, object], ...]:
    return tuple(_mapping(entry) for entry in _sequence(value) if isinstance(entry, Mapping))


@dataclass(frozen=True, slots=True)
class DashboardItemView:
    """Tolerant read-view over a single dashboard tab item.

    Every item type — including ``neuro_widget`` and types unknown to this SDK
    version — is served by this view; ``raw`` always keeps the original wire
    dict verbatim.
    """

    raw: Mapping[str, object]

    @property
    def id(self) -> str | None:
        return _optional_str(self.raw.get("id"))

    @property
    def item_type(self) -> str | None:
        return _optional_str(self.raw.get("type"))

    @property
    def namespace(self) -> str | None:
        return _optional_str(self.raw.get("namespace"))

    @property
    def data(self) -> Mapping[str, object]:
        return _mapping(self.raw.get("data"))

    @property
    def defaults(self) -> Mapping[str, object]:
        return _mapping(self.raw.get("defaults"))

    @property
    def order_id(self) -> float | None:
        return _optional_number(self.raw.get("orderId"))

    @property
    def default_order_id(self) -> float | None:
        return _optional_number(self.raw.get("defaultOrderId"))

    @property
    def is_known_type(self) -> bool:
        return self.item_type in KNOWN_DASHBOARD_ITEM_TYPES

    @property
    def action_params_enabled(self) -> bool:
        # Read view only; the field is writable on create/update per current API.
        return any(
            tab.get("enableActionParams") is True
            for tab in _sequence(self.data.get("tabs"))
            if isinstance(tab, Mapping)
        )


@dataclass(frozen=True, slots=True)
class ControlSourceView:
    """Tolerant read-view over a selector ``source`` dict."""

    raw: Mapping[str, object]

    @property
    def element_type(self) -> str | None:
        return _optional_str(self.raw.get("elementType"))

    @property
    def dataset_id(self) -> str | None:
        return _optional_str(self.raw.get("datasetId"))

    @property
    def dataset_field_id(self) -> str | None:
        return _optional_str(self.raw.get("datasetFieldId"))

    @property
    def field_type(self) -> str | None:
        return _optional_str(self.raw.get("fieldType"))

    @property
    def param_name(self) -> str | None:
        return _optional_str(self.raw.get("fieldName"))

    @property
    def chart_id(self) -> str | None:
        return _optional_str(self.raw.get("chartId"))

    @property
    def operation(self) -> str | None:
        return _optional_str(self.raw.get("operation"))

    @property
    def multiselect(self) -> bool:
        return self.raw.get("multiselectable") is True

    @property
    def is_range(self) -> bool:
        return self.raw.get("isRange") is True

    @property
    def required(self) -> bool:
        return self.raw.get("required") is True

    @property
    def default_value(self) -> object:
        """The raw wire ``defaultValue`` (unprefixed form), if present."""
        return self.raw.get("defaultValue")

    @property
    def acceptable_values(self) -> tuple[Mapping[str, object], ...]:
        return _mappings(self.raw.get("acceptableValues"))


@dataclass(frozen=True, slots=True)
class ControlMemberView:
    """One selector member normalized out of any control wire format."""

    raw: Mapping[str, object]
    id: str | None
    title: str | None
    source_type: str | None
    source: ControlSourceView
    defaults: Mapping[str, object]

    @property
    def impact_type(self) -> str | None:
        return _optional_str(self.raw.get("impactType"))

    @property
    def impact_tabs_ids(self) -> tuple[str, ...] | None:
        value = self.raw.get("impactTabsIds")
        if value is None:
            return None
        return tuple(entry for entry in _sequence(value) if isinstance(entry, str))

    @property
    def placement_mode(self) -> str | None:
        return _optional_str(self.raw.get("placementMode"))

    @property
    def width(self) -> str | None:
        return _optional_str(self.raw.get("width"))


@dataclass(frozen=True, slots=True)
class ControlView:
    """Read-normalization of the three selector wire formats.

    Serves ``group_control``, standalone ``control``, and tabs-wrapped
    controls as a wrapper plus members.
    """

    item: DashboardItemView

    _GROUP_CONTROL = "group_control"
    _STANDALONE = "standalone_control"
    _TABS = "tabs_control"

    @classmethod
    def from_item(cls, item: DashboardItemView) -> ControlView | None:
        """Wrap a control-ish item; ``None`` for any other item type."""
        return cls(item=item) if item.item_type in ("control", "group_control") else None

    @property
    def id(self) -> str | None:
        """The wrapper item id (NOT a selector identity for group_control)."""
        return self.item.id

    @property
    def wire_format(self) -> str:
        if self.item.item_type == "group_control":
            return self._GROUP_CONTROL
        return self._TABS if "tabs" in self.item.data else self._STANDALONE

    @property
    def members(self) -> tuple[ControlMemberView, ...]:
        data = self.item.data
        if self.wire_format == self._GROUP_CONTROL:
            return tuple(self._member_from_group_entry(entry) for entry in _mappings(data.get("group")))
        if self.wire_format == self._TABS:
            return tuple(self._member_from_tab_entry(entry) for entry in _mappings(data.get("tabs")))
        return (
            ControlMemberView(
                raw=self.item.raw,
                id=self.item.id,
                title=_optional_str(data.get("title")),
                source_type=_optional_str(data.get("sourceType")),
                source=ControlSourceView(raw=_mapping(data.get("source"))),
                defaults=self.item.defaults,
            ),
        )

    def member(self, member_id: str) -> ControlMemberView | None:
        """Resolve a selector by its member id (for standalone controls the
        member id equals the item id)."""
        for entry in self.members:
            if entry.id == member_id:
                return entry
        return None

    @staticmethod
    def _member_from_group_entry(entry: Mapping[str, object]) -> ControlMemberView:
        return ControlMemberView(
            raw=entry,
            id=_optional_str(entry.get("id")),
            title=_optional_str(entry.get("title")),
            source_type=_optional_str(entry.get("sourceType")),
            source=ControlSourceView(raw=_mapping(entry.get("source"))),
            defaults=_mapping(entry.get("defaults")),
        )

    @staticmethod
    def _member_from_tab_entry(entry: Mapping[str, object]) -> ControlMemberView:
        return ControlMemberView(
            raw=entry,
            id=_optional_str(entry.get("id")),
            title=_optional_str(entry.get("title")),
            source_type=_optional_str(entry.get("sourceType")),
            source=ControlSourceView(raw=_mapping(entry.get("source"))),
            defaults=_mapping(entry.get("defaults")),
        )


@dataclass(frozen=True, slots=True)
class DashboardLayoutItemView:
    raw: Mapping[str, object]

    @property
    def item_id(self) -> str | None:
        return _optional_str(self.raw.get("i"))

    @property
    def x(self) -> float | None:
        return _optional_number(self.raw.get("x"))

    @property
    def y(self) -> float | None:
        return _optional_number(self.raw.get("y"))

    @property
    def w(self) -> float | None:
        return _optional_number(self.raw.get("w"))

    @property
    def h(self) -> float | None:
        return _optional_number(self.raw.get("h"))

    @property
    def parent(self) -> str | None:
        return _optional_str(self.raw.get("parent"))


@dataclass(frozen=True, slots=True)
class DashboardTabView:
    raw: Mapping[str, object]

    @property
    def id(self) -> str | None:
        return _optional_str(self.raw.get("id"))

    @property
    def title(self) -> str | None:
        return _optional_str(self.raw.get("title"))

    @property
    def hidden(self) -> bool:
        return self.raw.get("hidden") is True

    @property
    def items(self) -> tuple[DashboardItemView, ...]:
        return tuple(DashboardItemView(raw=entry) for entry in _mappings(self.raw.get("items")))

    @property
    def layout(self) -> tuple[DashboardLayoutItemView, ...]:
        return tuple(DashboardLayoutItemView(raw=entry) for entry in _mappings(self.raw.get("layout")))

    @property
    def connections(self) -> tuple[Mapping[str, object], ...]:
        return _mappings(self.raw.get("connections"))

    @property
    def aliases(self) -> Mapping[str, object]:
        return _mapping(self.raw.get("aliases"))

    @property
    def global_items(self) -> tuple[DashboardItemView, ...]:
        return tuple(DashboardItemView(raw=entry) for entry in _mappings(self.raw.get("globalItems")))

    @property
    def controls(self) -> tuple[ControlView, ...]:
        """Every selector wrapper on this tab (items and globalItems)."""
        views = (ControlView.from_item(item) for item in (*self.items, *self.global_items))
        return tuple(view for view in views if view is not None)

    @property
    def settings(self) -> Mapping[str, object]:
        return _mapping(self.raw.get("settings"))


@dataclass(slots=True)
class Dashboard:
    id: str | None
    name: str | None = None
    installation: str = ""
    location: EntryLocation | None = None
    data: Mapping[str, object] = field(default_factory=dict)
    raw: Mapping[str, object] = field(default_factory=dict)
    response_snapshot: Mapping[str, JsonValue] = field(
        default_factory=dict,
        repr=False,
        compare=False,
        kw_only=True,
    )
    rev_id: str | None = None
    saved_id: str | None = None
    published_id: str | None = None
    workbook_id: str | None = None
    _operations: DashboardOperations | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.name is None:
            self.name = _optional_str(self.raw.get("name"))

    def __getattr__(self, name: str) -> object:
        if name in self.raw:
            return self.raw[name]
        raise AttributeError(name)

    @property
    def key(self) -> str | None:
        return _optional_str(self.raw.get("key")) or key_from_location(self.location, name=self.name)

    @property
    def description(self) -> str | None:
        """The description in the loaded dashboard's annotation."""
        return _optional_str(_mapping(self.raw.get("annotation")).get("description"))

    @property
    def access_description(self) -> str | None:
        """The loaded revision's message shown when access is denied."""
        return _optional_str(self.data.get("accessDescription"))

    @property
    def support_description(self) -> str | None:
        """The loaded revision's message shown when contacting support."""
        return _optional_str(self.data.get("supportDescription"))

    @property
    def rev_updated_by(self) -> str | None:
        """ID of the user who last updated the loaded revision."""
        return _optional_str(self.raw.get("revUpdatedBy"))

    @property
    def rev_updated_at(self) -> str | None:
        """Last update time of the loaded revision, as returned by DataLens."""
        return _optional_str(self.raw.get("revUpdatedAt"))

    @property
    def tabs(self) -> tuple[DashboardTabView, ...]:
        return tuple(DashboardTabView(raw=entry) for entry in _mappings(self.data.get("tabs")))

    @property
    def is_draft(self) -> bool:
        return self.saved_id != self.published_id

    @property
    def update(self) -> DashboardUpdate:
        """Start a raw read-modify-write update over this loaded revision.

        The builder snapshots this object's raw ``data`` verbatim. The server
        has no optimistic locking (last-write-wins): call :meth:`refresh`
        right before ``.update`` and keep the builder short-lived, or
        concurrent edits made after this fetch are silently overwritten.
        """
        if not self.id:
            raise DataLensValidationError("Cannot update a dashboard without an id")
        return DashboardUpdate(dashboard=self, operations=self._operations)

    def to_file(
        self,
        path: ArtifactPath,
        *,
        with_dependencies: bool = False,
    ) -> Path:
        if not with_dependencies:
            return write_dashboard_artifact(
                path,
                self.response_snapshot,
                name=self.name,
                resource_id=self.id,
            )
        if self._operations is None:
            raise DataLensConfigurationError(_UNBOUND)
        return self._operations.export_dashboard_with_dependencies(self, path)

    def screenshot(
        self,
        *,
        width: int = DASHBOARD_SCREENSHOT_WIDTH,
        height: int | None = None,
        full_page: bool | None = None,
        tab: str | None = None,
        state: str | DashboardState | None = None,
        theme: ScreenshotTheme | None = None,
        show_title: bool = True,
        show_tabs: bool = True,
        params: ScreenshotParams | None = None,
        timeout: float = DEFAULT_SCREENSHOT_TIMEOUT,
    ) -> EntityScreenshot:
        """Render the revision loaded into this dashboard on the server and return it as a PNG.

        Without ``height`` the whole tab is captured at full length. With ``height``
        the picture is cut to that viewport unless ``full_page=True`` is passed.
        ``tab`` is a tab id from ``tabs``. ``state`` is a :class:`DashboardState` of this
        dashboard (its tab is used when ``tab`` is omitted) or the hash of a saved selector
        state, taken from a dashboard link; a bare hash is not checked, and DataLens
        draws an error notice into the picture for an unknown one. ``params`` are
        values of parameters declared in the dashboard settings; DataLens ignores
        any other name, so an undeclared one is rejected here instead of producing
        an unfiltered picture. Names DataLens reserves for the page itself, such as
        ``scale``, cannot be declared and are passed through unchanged.
        """
        if self._operations is None:
            raise DataLensConfigurationError(_UNBOUND)
        if isinstance(state, DashboardState):
            if state.dashboard_id != self.id:
                raise DataLensValidationError(
                    f"State belongs to dashboard {state.dashboard_id!r}, not to dashboard {self.id!r}"
                )
            if tab is not None and tab != state.tab_id:
                raise DataLensValidationError(f"State is for tab {state.tab_id!r}, but tab={tab!r} was passed")
            if not state.hash:
                raise DataLensValidationError("State has no hash yet; store it with create() first")
            tab = state.tab_id
            state = state.hash
        if tab is not None:
            tab_ids = [_.id for _ in self.tabs if _.id]
            if tab not in tab_ids:
                raise DataLensValidationError(f"Unknown dashboard tab id {tab!r}; available tab ids: {tab_ids}")
        request = ScreenshotRequest.create(
            entity_kind="dashboard",
            entity_id=self.id,
            width=width,
            height=height,
            full_page=height is None if full_page is None else full_page,
            params=params,
            rev_id=self.rev_id,
            tab=tab,
            state=state,
            theme=theme,
            show_title=show_title,
            show_tabs=show_tabs,
            timeout=timeout,
        )
        declared = sorted(_mapping(_mapping(self.data.get("settings")).get("globalParams")))
        undeclared = [_ for _ in request.params if _ not in declared and _ not in DASHBOARD_PAGE_PARAMS]
        if undeclared:
            raise DataLensValidationError(
                f"Dashboard settings do not declare parameters {undeclared}, so DataLens would ignore their values; "
                f"declared parameters: {declared}. Declare a parameter with dashboard.update.global_params(...) first"
            )
        return self._operations.get_screenshot(request)

    def refresh(self) -> Dashboard:
        """Re-read the current default revision of this dashboard.

        The branch/rev_id used to load this object is not remembered: refresh
        never replays it and always returns the API's current revision.
        """
        if self._operations is None:
            raise DataLensConfigurationError(_UNBOUND)
        if not self.id:
            raise DataLensValidationError("Cannot refresh a dashboard without an id")
        return self._operations.get_dashboard(self.id, workbook_id=self.workbook_id)

    def validate(self) -> tuple[ValidationIssue, ...]:
        """Collect structural problems without HTTP and without raising.

        Covers duplicate ids, out-of-grid and overlapping items, empty chart
        ids, item/layout coverage, and undersized alias groups; the result is
        empty for a valid (or empty) dashboard. This is the inspection mirror
        of the fail-loud converter validators. For broken cross-entity
        references (missing charts/datasets/fields), use the HTTP recipe
        :func:`~datalens_sdk.recipes.validate_dashboard_refs` instead.
        """
        return validate_dashboard(self.data)

    def publish_revision(self, *, rev_id: str | None = None, lock_token: str | None = None) -> Dashboard:
        """Publish an existing revision without creating a new one.

        ``rev_id=None`` publishes the revision this object was loaded as.
        Server ignores entry.data for this call; to persist changes AND
        publish, use ``.update(...).execute(publish=True)`` instead.
        """
        if self._operations is None:
            raise DataLensConfigurationError(_UNBOUND)
        if not self.id:
            raise DataLensValidationError("Cannot publish a dashboard without an id")
        effective_rev_id = rev_id if rev_id is not None else self.rev_id
        if not effective_rev_id:
            raise DataLensValidationError("Cannot publish: no rev_id given and the dashboard carries none")
        return self._operations.publish_dashboard(self, effective_rev_id, lock_token=lock_token)

    def delete(self, lock_token: str | None = None) -> None:
        if self._operations is None:
            raise DataLensConfigurationError(_UNBOUND)
        if not self.id:
            raise DataLensValidationError("Cannot delete a dashboard without an id")
        self._operations.delete_dashboard(self.id, lock_token=lock_token)

    def rename(self, name: str) -> Dashboard:
        if self._operations is None:
            raise DataLensConfigurationError(_UNBOUND)
        if not self.id:
            raise DataLensValidationError("Cannot rename a dashboard without an id")
        validate_entry_name(name=name, location=self.location)
        return self._operations.rename_dashboard(self, name)

    def move(self, location: EntryLocation, *, name: str | None = None) -> Dashboard:
        if self._operations is None:
            raise DataLensConfigurationError(_UNBOUND)
        if not self.id:
            raise DataLensValidationError("Cannot move a dashboard without an id")
        resolved_location = resolve_entry_move_location(
            location,
            self.installation,
            self.workbook_id or workbook_id_from_location(self.location),
            name,
            "Dashboard move",
        )
        return self._operations.move_dashboard(self, resolved_location, name=name)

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
            raise DataLensValidationError("Cannot get revisions for a dashboard without an id")
        return self._operations.get_entry_revisions(
            self.id,
            EntryRevisionsOptions.create(page_size=page_size, page_token=page_token, rev_ids=rev_ids),
        )

    def get_state(
        self,
        hash: str,
        *,
        tab: str | DashboardTabView | None = None,
        strict: bool = False,
    ) -> DashboardState:
        """Read a saved state by its hash (the ``state=`` value of a dashboard link).

        A state is not bound to a revision: it is checked against the revision loaded into this object. Items,
        group members, widget tabs and parameters missing from it are collected into ``issues`` and reported with
        one warning; ``strict=True`` raises instead. Without ``tab`` the first tab holding every queued item is used
        (states of global selectors fit every tab: pass ``tab`` from the link's ``?tab=``); a one-tab dashboard uses
        its tab. When no tab holds every queued item, :class:`DataLensValidationError` is raised before orphans are
        collected, whatever ``strict`` is. A hash unknown for this dashboard raises
        :class:`~datalens_sdk.errors.DashboardStateNotFoundError`.
        """
        if self._operations is None:
            raise DataLensConfigurationError(_UNBOUND)
        if not self.id:
            raise DataLensValidationError("Cannot read a state of a dashboard without an id")
        record = self._operations.get_dashboard_state(self.id, hash)
        return DashboardState.from_data(
            self,
            record.data,
            raw=record.raw,
            tab=tab,
            hash=record.hash,
            created_at=record.created_at,
            strict=strict,
        )

    def new_state(self, tab: str | DashboardTabView) -> DashboardStateBuilder:
        """Start an empty state for one tab (id, title or view); finish with ``.select(...).create()``."""
        return DashboardStateBuilder(self, tab)

    def create_state(
        self,
        tab: str | DashboardTabView,
        selections: Sequence[StateSelection | Mapping[str, object]],
    ) -> DashboardState:
        """Store a state from selections of a read state or raw ``{"id", "groupItemId", "tabId", "params"}`` items.

        Runs the same validation as :meth:`DashboardStateBuilder.create` and raises on any problem.
        """
        if isinstance(selections, (str, Mapping)) or not isinstance(selections, Sequence):
            raise DataLensValidationError("selections must be a sequence of StateSelection objects or mappings")
        builder = self.new_state(tab)
        for selection in selections:
            builder.add(selection)
        return builder.create()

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
            raise DataLensValidationError("Cannot get relations for a dashboard without an id")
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
