from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import cast

from pydantic import ValidationError

from datalens_sdk._runtime.chart_builder_base import (
    _BaseEditorNodeCreate,
    _BaseQLChartCreate,
    _BaseWizardChartCreate,
)
from datalens_sdk._runtime.chart_constants import is_ql_wire_type
from datalens_sdk._runtime.wizard_structure import WizardVisualizationRegistry
from datalens_sdk.api.entries import EntriesService, validate_visualization_location
from datalens_sdk.converter.editor_chart import (
    EditorChartConverter,
    EditorChartDtoModule,
    editor_read_wire_types,
    editor_update_tabs,
    editor_update_wire_types,
)
from datalens_sdk.converter.ql_chart import QLChartConverter, QLChartDtoModule
from datalens_sdk.converter.wizard_chart import (
    WizardChartConverter,
    WizardChartDtoModule,
    validate_wizard_generated_contract,
)
from datalens_sdk.domain.chart import Chart
from datalens_sdk.domain.chart_data import ChartData, ChartDataQuery
from datalens_sdk.domain.editor_chart import EditorChart, EditorChartUpdate
from datalens_sdk.domain.entry_location import EntryLocation
from datalens_sdk.domain.entry_types import EntryBranch, EntryUpdateMode
from datalens_sdk.domain.navigation import (
    EntryRelation,
    GetEntriesOptions,
    Pager,
    RelationOptions,
)
from datalens_sdk.domain.ports import ChartDataOperations, ChartOperations, NavigationOperations, ScreenshotOperations
from datalens_sdk.domain.ql_chart import QLChart, QLChartUpdate
from datalens_sdk.domain.revisions import EntryRevision, EntryRevisionsOptions
from datalens_sdk.domain.screenshot import EntityScreenshot, ScreenshotRequest
from datalens_sdk.domain.specs.raw_resource import RawCreateSpec, RawReplaceSpec
from datalens_sdk.domain.wizard_chart import WizardChart, WizardChartUpdate
from datalens_sdk.errors import (
    DataLensValidationError,
    NotSupportedError,
    translate_dto_validation_error,
)
from datalens_sdk.http import DEFAULT_RETRY_POLICY, TRANSIENT_RETRY_POLICY, HTTPClientProtocol, RetryPolicy
from datalens_sdk.serialization.artifacts import ChartSnapshotView

GET_ENTRIES_MAX_IDS = 1000
GET_ENTRIES_MAX_PAGE_SIZE = 200


class ChartAPI:
    def __init__(self, client: HTTPClientProtocol) -> None:
        self._client = client

    def _post(
        self,
        path: str,
        body: dict[str, object],
        *,
        retry_policy: RetryPolicy = DEFAULT_RETRY_POLICY,
    ) -> dict[str, object]:
        return self._client.post_json_object(path, body, retry_policy=retry_policy)

    def create_wizard(self, payload: Mapping[str, object]) -> dict[str, object]:
        return self._post("/rpc/createWizardChart", dict(payload))

    def get_wizard(
        self,
        chart_id: str,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> dict[str, object]:
        body: dict[str, object] = {"chartId": chart_id}
        if workbook_id is not None:
            body["workbookId"] = workbook_id
        if rev_id is not None:
            body["revId"] = rev_id
        elif branch is not None:
            body["branch"] = branch
        return self._post("/rpc/getWizardChart", body, retry_policy=TRANSIENT_RETRY_POLICY)

    def update_wizard(self, payload: Mapping[str, object]) -> dict[str, object]:
        return self._post("/rpc/updateWizardChart", dict(payload))

    def delete_wizard(self, chart_id: str) -> None:
        self._post("/rpc/deleteWizardChart", {"chartId": chart_id})

    def create_editor(self, payload: dict[str, object]) -> dict[str, object]:
        return self._post("/rpc/createEditorChart", payload)

    def get_editor(
        self,
        entry_id: str,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> dict[str, object]:
        body: dict[str, object] = {"chartId": entry_id}
        if workbook_id is not None:
            body["workbookId"] = workbook_id
        if rev_id is not None:
            body["revId"] = rev_id
        elif branch is not None:
            body["branch"] = branch
        return self._post("/rpc/getEditorChart", body, retry_policy=TRANSIENT_RETRY_POLICY)

    def update_editor(self, payload: dict[str, object]) -> dict[str, object]:
        return self._post("/rpc/updateEditorChart", payload)

    def delete_editor(self, entry_id: str) -> None:
        self._post("/rpc/deleteEditorChart", {"chartId": entry_id})

    def create_ql(self, payload: dict[str, object]) -> dict[str, object]:
        return self._post("/rpc/createQLChart", payload)

    def get_ql(
        self,
        chart_id: str,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> dict[str, object]:
        body: dict[str, object] = {"chartId": chart_id}
        if workbook_id is not None:
            body["workbookId"] = workbook_id
        if rev_id is not None:
            body["revId"] = rev_id
        elif branch is not None:
            body["branch"] = branch
        return self._post("/rpc/getQLChart", body, retry_policy=TRANSIENT_RETRY_POLICY)

    def update_ql(self, payload: dict[str, object]) -> dict[str, object]:
        return self._post("/rpc/updateQLChart", payload)

    def delete_ql(self, chart_id: str) -> None:
        self._post("/rpc/deleteQLChart", {"chartId": chart_id})


class ChartService(ChartOperations):
    def __init__(
        self,
        *,
        installation: str,
        api: ChartAPI,
        entries_service: EntriesService,
        workbook_only: bool = False,
        navigation_operations: NavigationOperations,
        screenshot_operations: ScreenshotOperations,
        data_operations: ChartDataOperations,
        dto_module: WizardChartDtoModule | None = None,
        wizard_structure: WizardVisualizationRegistry | None = None,
    ) -> None:
        self._installation = installation
        self._api = api
        self._entries_service = entries_service
        self._workbook_only = workbook_only
        self._navigation_operations = navigation_operations
        self._screenshot_operations = screenshot_operations
        self._data_operations = data_operations
        self._dto_module = dto_module
        self._wizard_contract = validate_wizard_generated_contract(dto_module, visualization_structure=wizard_structure)

    def get_chart_data(self, query: ChartDataQuery) -> ChartData:
        return self._data_operations.get_chart_data(query)

    @property
    def installation(self) -> str:
        return self._installation

    def create_wizard_chart(self, builder: _BaseWizardChartCreate) -> WizardChart:
        spec = builder.to_spec()
        validate_visualization_location(spec.location, workbook_only=self._workbook_only)
        try:
            dto_obj = WizardChartConverter.from_domain_create(spec, dto_module=self._wizard_contract)
        except ValidationError as exc:
            raise translate_dto_validation_error(operation="createWizardChart", reason=str(exc)) from exc
        response = self._api.create_wizard(dto_obj.to_payload())
        return WizardChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            location=spec.location,
            name=spec.name,
            visualization_id_fallback=spec.visualization_type,
            dto_module=self._wizard_contract,
        )

    def create_wizard_chart_from_raw(self, spec: RawCreateSpec) -> WizardChart:
        validate_visualization_location(spec.location, workbook_only=self._workbook_only)
        source = ChartSnapshotView.from_raw(spec.response_snapshot, expected_category="wizard")
        payload = WizardChartConverter.from_raw_create(spec, source=source).to_payload()
        response = self._api.create_wizard(payload)
        return WizardChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            location=spec.location,
            name=spec.name,
            wire_type_fallback=source.wire_type,
            dto_module=self._wizard_contract,
        )

    def get_wizard_chart(
        self,
        chart_id: str,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> WizardChart:
        response = self._api.get_wizard(chart_id, workbook_id=workbook_id, branch=branch, rev_id=rev_id)
        return WizardChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            dto_module=self._wizard_contract,
        )

    def update_wizard_chart(self, builder: WizardChartUpdate) -> WizardChart:
        chart_id = builder.chart.id
        if not chart_id:
            raise ValueError("Cannot update chart without an id")
        try:
            dto_obj = WizardChartConverter.from_domain_update(builder, dto_module=self._wizard_contract)
        except ValidationError as exc:
            raise translate_dto_validation_error(operation="updateWizardChart", reason=str(exc)) from exc
        response = self._api.update_wizard(dto_obj.to_payload())
        return WizardChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            location=builder.chart.location,
            name=builder.chart.name,
            dto_module=self._wizard_contract,
        )

    def publish_wizard_chart(self, chart: WizardChart, rev_id: str) -> WizardChart:
        chart_id = chart.id
        if not chart_id:
            raise DataLensValidationError("Cannot publish a Wizard chart without an id")
        try:
            dto_obj = WizardChartConverter.from_domain_publish_revision(
                chart,
                rev_id=rev_id,
                dto_module=self._wizard_contract,
            )
        except ValidationError as exc:
            raise translate_dto_validation_error(operation="updateWizardChart", reason=str(exc)) from exc
        response = self._api.update_wizard(dto_obj.to_payload())
        return WizardChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            location=chart.location,
            name=chart.name,
            dto_module=self._wizard_contract,
        )

    def replace_wizard_chart_from_raw(
        self,
        spec: RawReplaceSpec,
        *,
        target_wire_type: str,
        mode: EntryUpdateMode,
    ) -> WizardChart:
        source = ChartSnapshotView.from_raw(spec.response_snapshot, expected_category="wizard")
        payload = WizardChartConverter.from_raw_replace(
            spec,
            target_wire_type=target_wire_type,
            mode=mode,
            source=source,
        ).to_payload()
        response = self._api.update_wizard(payload)
        return WizardChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            location=spec.target_location,
            name=spec.target_name,
            wire_type_fallback=target_wire_type,
            dto_module=self._wizard_contract,
        )

    def delete_wizard_chart(self, chart_id: str) -> None:
        self._api.delete_wizard(chart_id)

    def get_chart(
        self,
        chart_id: str,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> WizardChart | EditorChart | QLChart:
        entry = next(
            iter(
                self._navigation_operations.get_entries(
                    GetEntriesOptions(ids=(chart_id,), page_size=1),
                )
            ),
            None,
        )
        wire_type = entry.type if entry is not None else None
        return self.get_chart_of_type(chart_id, wire_type, workbook_id=workbook_id, branch=branch, rev_id=rev_id)

    def get_chart_of_type(
        self,
        chart_id: str,
        wire_type: str | None,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> WizardChart | EditorChart | QLChart:
        if wire_type in editor_read_wire_types(
            self._installation,
            cast(EditorChartDtoModule | None, self._dto_module),
        ):
            return self.get_editor_chart(chart_id, workbook_id=workbook_id, branch=branch, rev_id=rev_id)
        if is_ql_wire_type(wire_type):
            return self.get_ql_chart(chart_id, workbook_id=workbook_id, branch=branch, rev_id=rev_id)
        return self.get_wizard_chart(chart_id, workbook_id=workbook_id, branch=branch, rev_id=rev_id)

    def get_charts(self, chart_ids: Sequence[str]) -> dict[str, WizardChart | EditorChart | QLChart]:
        """Read several charts of any kind: one ``getEntries`` for their types, then one typed read per chart.

        Charts that ``getEntries`` does not return (deleted or not visible) are left out of the result.
        """
        unique_ids = tuple(dict.fromkeys(chart_ids))
        if not unique_ids:
            return {}
        wire_types: dict[str, str] = {}
        for start in range(0, len(unique_ids), GET_ENTRIES_MAX_IDS):
            batch = unique_ids[start : start + GET_ENTRIES_MAX_IDS]
            options = GetEntriesOptions(ids=batch, page_size=min(len(batch), GET_ENTRIES_MAX_PAGE_SIZE))
            wire_types.update((entry.id, entry.type) for entry in self._navigation_operations.get_entries(options))
        return {
            chart_id: self.get_chart_of_type(chart_id, wire_types[chart_id])
            for chart_id in unique_ids
            if chart_id in wire_types
        }

    def create_editor_chart(self, builder: _BaseEditorNodeCreate) -> EditorChart:
        spec = builder.to_spec()
        validate_visualization_location(spec.location, workbook_only=self._workbook_only)
        try:
            dto_obj = EditorChartConverter.from_domain_create(
                spec, installation=self._installation, dto_module=self._dto_module
            )
        except ValidationError as exc:
            raise translate_dto_validation_error(operation="createEditorChart", reason=str(exc)) from exc
        response = self._api.create_editor(dto_obj.to_payload())
        return EditorChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            location=spec.location,
            name=spec.name,
            dto_module=self._dto_module,
        )

    def create_editor_chart_from_raw(self, spec: RawCreateSpec) -> EditorChart:
        validate_visualization_location(spec.location, workbook_only=self._workbook_only)
        editor_dto_module = cast(EditorChartDtoModule, self._dto_module)
        source = ChartSnapshotView.from_raw(spec.response_snapshot, expected_category="editor")
        payload = EditorChartConverter.from_raw_create(
            spec,
            installation=self._installation,
            dto_module=editor_dto_module,
            source=source,
        ).to_payload()
        response = self._api.create_editor(payload)
        return EditorChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            location=spec.location,
            name=spec.name,
            wire_type_fallback=source.wire_type,
            dto_module=editor_dto_module,
        )

    def get_editor_chart(
        self,
        entry_id: str,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> EditorChart:
        response = self._api.get_editor(entry_id, workbook_id=workbook_id, branch=branch, rev_id=rev_id)
        return EditorChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            id_fallback=entry_id,
            dto_module=self._dto_module,
        )

    def _validate_editor_update_wire_type(
        self,
        wire_type: str | None,
    ) -> tuple[str, EditorChartDtoModule | None]:
        editor_dto_module = cast(EditorChartDtoModule | None, self._dto_module)
        if wire_type is None or wire_type not in editor_update_wire_types(self._installation, editor_dto_module):
            raise NotSupportedError(
                f"Editor chart type {wire_type!r} cannot be updated on installation {self._installation!r}"
            )
        return wire_type, editor_dto_module

    def build_editor_chart_update(self, chart: EditorChart) -> EditorChartUpdate:
        if not chart.id:
            raise DataLensValidationError("Cannot update an editor chart without an id")
        wire_type, editor_dto_module = self._validate_editor_update_wire_type(chart.wire_type)
        return EditorChartUpdate(
            chart=chart,
            operations=self,
            installation=self._installation,
            wire_type=wire_type,
            writable_tabs=editor_update_tabs(self._installation, wire_type, editor_dto_module),
        )

    def update_editor_chart(self, builder: EditorChartUpdate) -> EditorChart:
        entry_id = builder.chart.id
        if not entry_id:
            raise ValueError("Cannot update editor chart without an id")
        wire_type = builder.wire_type_value
        current_wire_type = builder.chart.wire_type
        if current_wire_type != wire_type:
            raise DataLensValidationError(
                "Editor chart wire type changed after update builder creation: "
                f"expected {wire_type!r}, got {current_wire_type!r}"
            )
        _, editor_dto_module = self._validate_editor_update_wire_type(wire_type)
        try:
            dto_obj = EditorChartConverter.from_domain_update(
                builder, installation=self._installation, dto_module=editor_dto_module
            )
        except ValidationError as exc:
            raise translate_dto_validation_error(operation="updateEditorChart", reason=str(exc)) from exc
        response = self._api.update_editor(dto_obj.to_payload())
        return EditorChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            location=builder.chart.location,
            name=builder.chart.name,
            id_fallback=entry_id,
            dto_module=self._dto_module,
        )

    def publish_editor_chart(self, chart: EditorChart, rev_id: str) -> EditorChart:
        if not chart.id:
            raise DataLensValidationError("Cannot publish an editor chart without an id")
        _, editor_dto_module = self._validate_editor_update_wire_type(chart.wire_type)
        try:
            dto_obj = EditorChartConverter.from_domain_publish_revision(
                chart, rev_id=rev_id, installation=self._installation, dto_module=editor_dto_module
            )
        except ValidationError as exc:
            raise translate_dto_validation_error(operation="updateEditorChart", reason=str(exc)) from exc
        response = self._api.update_editor(dto_obj.to_payload())
        return EditorChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            location=chart.location,
            name=chart.name,
            id_fallback=chart.id,
            dto_module=self._dto_module,
        )

    def replace_editor_chart_from_raw(
        self,
        spec: RawReplaceSpec,
        *,
        target_wire_type: str,
        mode: EntryUpdateMode,
    ) -> EditorChart:
        editor_dto_module = cast(EditorChartDtoModule, self._dto_module)
        source = ChartSnapshotView.from_raw(spec.response_snapshot, expected_category="editor")
        payload = EditorChartConverter.from_raw_replace(
            spec,
            target_wire_type=target_wire_type,
            mode=mode,
            installation=self._installation,
            dto_module=editor_dto_module,
            source=source,
        ).to_payload()
        response = self._api.update_editor(payload)
        return EditorChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            location=spec.target_location,
            name=spec.target_name,
            id_fallback=spec.target_id,
            wire_type_fallback=target_wire_type,
            dto_module=editor_dto_module,
        )

    def delete_editor_chart(self, entry_id: str) -> None:
        self._api.delete_editor(entry_id)

    def create_ql_chart(self, builder: _BaseQLChartCreate) -> QLChart:
        spec = builder.to_spec()
        validate_visualization_location(spec.location, workbook_only=self._workbook_only)
        try:
            dto_obj = QLChartConverter.from_domain_create(spec, dto_module=cast(QLChartDtoModule, self._dto_module))
        except ValidationError as exc:
            raise translate_dto_validation_error(operation="createQLChart", reason=str(exc)) from exc
        response = self._api.create_ql(dto_obj.to_payload())
        return QLChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            location=spec.location,
            name=spec.name,
            dto_module=cast(QLChartDtoModule, self._dto_module),
        )

    def create_ql_chart_from_raw(self, spec: RawCreateSpec) -> QLChart:
        validate_visualization_location(spec.location, workbook_only=self._workbook_only)
        source = ChartSnapshotView.from_raw(spec.response_snapshot, expected_category="ql")
        payload = QLChartConverter.from_raw_create(spec, source=source).to_payload()
        response = self._api.create_ql(payload)
        return QLChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            location=spec.location,
            name=spec.name,
            wire_type_fallback=source.wire_type,
            dto_module=cast(QLChartDtoModule, self._dto_module),
        )

    def get_ql_chart(
        self,
        chart_id: str,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> QLChart:
        response = self._api.get_ql(chart_id, workbook_id=workbook_id, branch=branch, rev_id=rev_id)
        return QLChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            id_fallback=chart_id,
            dto_module=cast(QLChartDtoModule, self._dto_module),
        )

    def update_ql_chart(self, builder: QLChartUpdate) -> QLChart:
        chart_id = builder.chart.id
        if not chart_id:
            raise ValueError("Cannot update QL chart without an id")
        try:
            dto_obj = QLChartConverter.from_domain_update(builder, dto_module=cast(QLChartDtoModule, self._dto_module))
        except ValidationError as exc:
            raise translate_dto_validation_error(operation="updateQLChart", reason=str(exc)) from exc
        response = self._api.update_ql(dto_obj.to_payload())
        return QLChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            location=builder.chart.location,
            name=builder.chart.name,
            id_fallback=chart_id,
            dto_module=cast(QLChartDtoModule, self._dto_module),
        )

    def replace_ql_chart_from_raw(
        self,
        spec: RawReplaceSpec,
        *,
        target_wire_type: str,
        mode: EntryUpdateMode,
    ) -> QLChart:
        source = ChartSnapshotView.from_raw(spec.response_snapshot, expected_category="ql")
        payload = QLChartConverter.from_raw_replace(
            spec,
            target_wire_type=target_wire_type,
            mode=mode,
            source=source,
        ).to_payload()
        response = self._api.update_ql(payload)
        return QLChartConverter.to_domain(
            response,
            installation=self._installation,
            operations=self,
            location=spec.target_location,
            name=spec.target_name,
            id_fallback=spec.target_id,
            wire_type_fallback=target_wire_type,
            dto_module=cast(QLChartDtoModule, self._dto_module),
        )

    def delete_ql_chart(self, chart_id: str) -> None:
        self._api.delete_ql(chart_id)

    def rename_chart(self, chart: Chart, name: str) -> Chart:
        if not chart.id:
            raise ValueError("Cannot rename a chart without an id")
        get_chart: Callable[[str, str | None], Chart]
        if isinstance(chart, EditorChart):
            get_chart = self.get_editor_chart
        elif isinstance(chart, QLChart):
            get_chart = self.get_ql_chart
        elif isinstance(chart, WizardChart):
            get_chart = self.get_wizard_chart
        else:
            raise NotSupportedError(f"Cannot rename unsupported chart type {type(chart).__name__!r}")
        self._entries_service.rename_entry(entry_id=chart.id, name=name)
        return get_chart(chart.id, chart.workbook_id)

    def move_chart(
        self,
        chart: Chart,
        location: EntryLocation,
        *,
        name: str | None = None,
    ) -> Chart:
        if not chart.id:
            raise ValueError("Cannot move a chart without an id")
        get_chart: Callable[[str, str | None], Chart]
        if isinstance(chart, EditorChart):
            get_chart = self.get_editor_chart
        elif isinstance(chart, QLChart):
            get_chart = self.get_ql_chart
        elif isinstance(chart, WizardChart):
            get_chart = self.get_wizard_chart
        else:
            raise NotSupportedError(f"Cannot move unsupported chart type {type(chart).__name__!r}")
        self._navigation_operations.move_folder_entry(entry_id=chart.id, location=location, name=name)
        return get_chart(chart.id, None)

    def get_entry_revisions(self, entry_id: str, options: EntryRevisionsOptions) -> Pager[EntryRevision]:
        return self._entries_service.get_entry_revisions(entry_id, options)

    def get_entry_relations(self, entry_id: str, options: RelationOptions) -> Pager[EntryRelation]:
        return self._navigation_operations.get_entry_relations(entry_id, options)

    def get_screenshot(self, request: ScreenshotRequest) -> EntityScreenshot:
        return self._screenshot_operations.get_screenshot(request)

    def get_screenshot_url(self, request: ScreenshotRequest) -> str:
        return self._screenshot_operations.get_screenshot_url(request)
