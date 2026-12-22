from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from datalens_sdk._runtime.builder_base import BaseConnectionCreate
    from datalens_sdk._runtime.chart_builder_base import (
        _BaseEditorNodeCreate,
        _BaseQLChartCreate,
        _BaseWizardChartCreate,
    )
    from datalens_sdk.domain.chart import Chart
    from datalens_sdk.domain.chart_data import ChartData, ChartDataQuery
    from datalens_sdk.domain.cloud_environment import (
        CloudEnvironment,
        CloudEnvironmentCreate,
        CloudEnvironmentListOptions,
        CloudEnvironmentUpdate,
    )
    from datalens_sdk.domain.cloud_environment_storage import (
        CloudEnvironmentStorageObjectMetadata,
        CloudEnvironmentStorageSignedUrl,
    )
    from datalens_sdk.domain.collection import Collection, CollectionCreate, CollectionUpdate
    from datalens_sdk.domain.common_types import UILanguage, UITheme
    from datalens_sdk.domain.connection import Connection, ConnectionUpdate
    from datalens_sdk.domain.dashboard import Dashboard
    from datalens_sdk.domain.dashboard_create import DashboardCreate
    from datalens_sdk.domain.dashboard_state import DashboardStateData, DashboardStateRecord
    from datalens_sdk.domain.dashboard_update import DashboardUpdate
    from datalens_sdk.domain.data import DatasetData, DatasetDataQuery
    from datalens_sdk.domain.dataset import Dataset, DatasetCreate, Source
    from datalens_sdk.domain.dataset_types import RawSchemaColumnPayload
    from datalens_sdk.domain.dataset_update import DatasetUpdate
    from datalens_sdk.domain.editor_chart import EditorChart, EditorChartUpdate
    from datalens_sdk.domain.entry_location import EntryLocation
    from datalens_sdk.domain.entry_types import EntryBranch, EntryUpdateMode
    from datalens_sdk.domain.folder import Folder, FolderCreate, FolderUpdate
    from datalens_sdk.domain.html_page import (
        HtmlPage,
        HtmlPageCreate,
        HtmlPageUpdate,
    )
    from datalens_sdk.domain.lakehouse_job import LakehouseJob, LakehouseJobListOptions
    from datalens_sdk.domain.lakehouse_operation import LakehouseOperation
    from datalens_sdk.domain.license import License, LicenseLimits, LicenseListOptions
    from datalens_sdk.domain.navigation import (
        CollectionListOptions,
        DirectoryListOptions,
        DirectoryPager,
        EntryMoveResult,
        EntryRelation,
        EntrySummary,
        GetEntriesOptions,
        Pager,
        RelationOptions,
        StructureSummary,
        WorkbookListOptions,
    )
    from datalens_sdk.domain.ql_chart import QLChart, QLChartUpdate
    from datalens_sdk.domain.rest_catalog import RestCatalog, RestCatalogCreate, RestCatalogListOptions
    from datalens_sdk.domain.revisions import EntryRevision, EntryRevisionsOptions
    from datalens_sdk.domain.screenshot import EntityScreenshot, ScreenshotRequest
    from datalens_sdk.domain.spark_application import (
        SparkApplication,
        SparkApplicationCreate,
        SparkApplicationListOptions,
        SparkApplicationLogOptions,
        SparkApplicationLogPager,
    )
    from datalens_sdk.domain.spark_cluster import (
        SparkCluster,
        SparkClusterCreate,
        SparkClusterListOptions,
        SparkResourcePreset,
        SparkResourcePresetListOptions,
    )
    from datalens_sdk.domain.specs.lakehouse_job import LakehouseJobCreateSpec
    from datalens_sdk.domain.specs.raw_resource import (
        RawCreateSpec,
        RawReplaceSpec,
    )
    from datalens_sdk.domain.sql_query import SqlQuery, SqlQueryCreate, SqlQueryRun, SqlQueryRunValue, SqlQueryUpdate
    from datalens_sdk.domain.trino_cluster import (
        TrinoCluster,
        TrinoClusterCreate,
        TrinoClusterListOptions,
        TrinoResourcePreset,
        TrinoResourcePresetListOptions,
    )
    from datalens_sdk.domain.wizard_chart import WizardChart, WizardChartUpdate
    from datalens_sdk.domain.workbook import Workbook, WorkbookCreate, WorkbookUpdate
    from datalens_sdk.serialization.artifacts import ArtifactPath
    from datalens_sdk.serialization.json_types import JsonObject


@runtime_checkable
class LakehouseJobOperations(Protocol):
    def get_lakehouse_job(
        self,
        job_id: str,
        *,
        timeout: float,
    ) -> LakehouseJob: ...

    def list_lakehouse_jobs(self, options: LakehouseJobListOptions) -> Pager[LakehouseJob]: ...

    def create_lakehouse_job(
        self,
        spec: LakehouseJobCreateSpec,
        *,
        deadline: float,
    ) -> LakehouseOperation: ...


@runtime_checkable
class LakehouseOperationOperations(Protocol):
    def get_lakehouse_operation(
        self,
        operation_id: str,
        *,
        retry_deadline: float | None = None,
    ) -> LakehouseOperation: ...


@runtime_checkable
class TrinoClusterOperations(Protocol):
    def create_trino_cluster(self, builder: TrinoClusterCreate) -> LakehouseOperation: ...

    def start_trino_cluster(self, cluster_id: str) -> LakehouseOperation: ...

    def stop_trino_cluster(self, cluster_id: str) -> LakehouseOperation: ...

    def delete_trino_cluster(self, trino_cluster_id: str) -> LakehouseOperation: ...

    def attach_trino_cluster_catalog(self, cluster: TrinoCluster, catalog: RestCatalog | str) -> LakehouseOperation: ...

    def detach_trino_cluster_catalog(self, cluster: TrinoCluster, catalog: RestCatalog | str) -> LakehouseOperation: ...

    def get_trino_cluster(self, trino_cluster_id: str) -> TrinoCluster: ...

    def list_trino_clusters(self, options: TrinoClusterListOptions) -> Pager[TrinoCluster]: ...

    def get_trino_resource_preset(
        self,
        resource_preset_id: str,
        *,
        cloud_environment_id: str,
    ) -> TrinoResourcePreset: ...

    def list_trino_resource_presets(self, options: TrinoResourcePresetListOptions) -> Pager[TrinoResourcePreset]: ...


@runtime_checkable
class RestCatalogOperations(Protocol):
    def create_rest_catalog(self, builder: RestCatalogCreate) -> LakehouseOperation: ...

    def list_rest_catalogs(self, options: RestCatalogListOptions) -> Pager[RestCatalog]: ...


@runtime_checkable
class CloudEnvironmentOperations(Protocol):
    def create_cloud_environment(self, builder: CloudEnvironmentCreate) -> LakehouseOperation: ...

    def get_cloud_environment(
        self, cloud_environment_id: str, *, include_permissions: bool | None = None
    ) -> CloudEnvironment: ...

    def update_cloud_environment(self, builder: CloudEnvironmentUpdate) -> LakehouseOperation: ...

    def delete_cloud_environment(self, cloud_environment_id: str) -> LakehouseOperation: ...

    def list_cloud_environments(self, options: CloudEnvironmentListOptions) -> Pager[CloudEnvironment]: ...


@runtime_checkable
class CloudEnvironmentStorageOperations(Protocol):
    def create_bucket_upload_url(
        self, cloud_environment_id: str, path: str, size: str, content_md5: str
    ) -> CloudEnvironmentStorageSignedUrl: ...

    def create_bucket_download_url(self, cloud_environment_id: str, path: str) -> CloudEnvironmentStorageSignedUrl: ...

    def get_bucket_object_metadata(
        self, cloud_environment_id: str, path: str
    ) -> CloudEnvironmentStorageObjectMetadata: ...

    def list_bucket_objects(
        self,
        cloud_environment_id: str,
        prefix: str | None = None,
        page_size: int = 1000,
        page_token: str | None = None,
    ) -> Pager[str]: ...


@runtime_checkable
class SparkClusterOperations(Protocol):
    def create_spark_cluster(self, builder: SparkClusterCreate) -> LakehouseOperation: ...

    def get_spark_cluster(self, spark_cluster_id: str) -> SparkCluster: ...

    def start_spark_cluster(self, cluster_id: str) -> LakehouseOperation: ...

    def stop_spark_cluster(self, cluster_id: str) -> LakehouseOperation: ...

    def delete_spark_cluster(self, spark_cluster_id: str) -> LakehouseOperation: ...

    def list_spark_clusters(self, options: SparkClusterListOptions) -> Pager[SparkCluster]: ...

    def get_spark_resource_preset(
        self, resource_preset_id: str, *, cloud_environment_id: str
    ) -> SparkResourcePreset: ...

    def list_spark_resource_presets(self, options: SparkResourcePresetListOptions) -> Pager[SparkResourcePreset]: ...


@runtime_checkable
class SparkApplicationOperations(Protocol):
    def create_spark_application(self, builder: SparkApplicationCreate) -> LakehouseOperation: ...

    def cancel_spark_application(self, cluster_id: str, application_id: str) -> LakehouseOperation: ...

    def get_spark_application(self, cluster_id: str, application_id: str) -> SparkApplication: ...

    def list_spark_applications(self, options: SparkApplicationListOptions) -> Pager[SparkApplication]: ...

    def list_spark_application_log(self, options: SparkApplicationLogOptions) -> SparkApplicationLogPager: ...


@runtime_checkable
class NavigationOperations(Protocol):
    def get_entries(self, options: GetEntriesOptions) -> Pager[EntrySummary]: ...

    def list_folder_entries(
        self,
        path: str,
        options: DirectoryListOptions,
    ) -> DirectoryPager[EntrySummary]: ...

    def move_folder_entry(
        self,
        *,
        entry_id: str,
        location: EntryLocation,
        name: str | None = None,
    ) -> EntryMoveResult: ...

    def list_collection_entries(
        self,
        collection_id: str,
        options: CollectionListOptions,
    ) -> Pager[StructureSummary]: ...

    def list_workbook_entries(
        self,
        workbook_id: str,
        options: WorkbookListOptions,
    ) -> Pager[EntrySummary]: ...

    def get_entry_relations(
        self,
        entry_id: str,
        options: RelationOptions,
    ) -> Pager[EntryRelation]: ...


@runtime_checkable
class EntryRevisionsOperations(Protocol):
    def get_entry_revisions(self, entry_id: str, options: EntryRevisionsOptions) -> Pager[EntryRevision]: ...


@runtime_checkable
class DashboardStateOperations(Protocol):
    def get_dashboard_state(self, entry_id: str, hash: str) -> DashboardStateRecord: ...

    def create_dashboard_state(self, entry_id: str, data: DashboardStateData) -> DashboardStateRecord: ...


@runtime_checkable
class ScreenshotOperations(Protocol):
    def get_screenshot(self, request: ScreenshotRequest) -> EntityScreenshot: ...

    def get_screenshot_url(self, request: ScreenshotRequest) -> str: ...


@runtime_checkable
class ConnectionOperations(EntryRevisionsOperations, Protocol):
    def create_connection(self, builder: BaseConnectionCreate) -> Connection: ...

    def create_connection_from_raw(
        self,
        spec: RawCreateSpec,
        *,
        overrides: JsonObject | None,
    ) -> Connection: ...

    def get_connection(
        self,
        connection_id: str,
        workbook_id: str | None = None,
        rev_id: str | None = None,
    ) -> Connection: ...

    def update_connection(self, builder: ConnectionUpdate) -> Connection: ...

    def replace_connection_from_raw(
        self,
        spec: RawReplaceSpec,
        *,
        target_connector_type: str,
        overrides: JsonObject | None,
    ) -> Connection: ...

    def delete_connection(self, connection_id: str) -> None: ...

    def rename_connection(self, connection: Connection, name: str) -> Connection: ...

    def move_connection(
        self,
        connection: Connection,
        location: EntryLocation,
        *,
        name: str | None = None,
    ) -> Connection: ...

    def get_entry_relations(self, entry_id: str, options: RelationOptions) -> Pager[EntryRelation]: ...


@runtime_checkable
class DatasetDataOperations(Protocol):
    def get_dataset_data(self, query: DatasetDataQuery) -> DatasetData: ...


@runtime_checkable
class ChartDataOperations(Protocol):
    def get_chart_data(self, query: ChartDataQuery) -> ChartData: ...


@runtime_checkable
class DataOperations(DatasetDataOperations, ChartDataOperations, Protocol):
    pass


@runtime_checkable
class DatasetOperations(EntryRevisionsOperations, DatasetDataOperations, Protocol):
    def create_dataset(self, builder: DatasetCreate) -> Dataset: ...

    def create_dataset_from_raw(self, spec: RawCreateSpec) -> Dataset: ...

    def get_dataset(
        self,
        dataset_id: str,
        workbook_id: str | None = None,
        rev_id: str | None = None,
        branch: EntryBranch | None = None,
    ) -> Dataset: ...

    def update_dataset(self, builder: DatasetUpdate) -> Dataset: ...

    def replace_dataset_from_raw(
        self,
        spec: RawReplaceSpec,
        *,
        mode: EntryUpdateMode = "save",
    ) -> Dataset: ...

    def delete_dataset(self, dataset_id: str) -> None: ...

    def rename_dataset(self, dataset: Dataset, name: str) -> Dataset: ...

    def move_dataset(
        self,
        dataset: Dataset,
        location: EntryLocation,
        *,
        name: str | None = None,
    ) -> Dataset: ...

    def get_entry_relations(self, entry_id: str, options: RelationOptions) -> Pager[EntryRelation]: ...

    def validate_source(
        self,
        source: Source,
        *,
        strict: bool = False,
    ) -> tuple[tuple[RawSchemaColumnPayload, ...], bool]: ...


@runtime_checkable
class CollectionOperations(Protocol):
    def create_collection(self, builder: CollectionCreate) -> Collection: ...

    def get_collection(self, collection_id: str) -> Collection: ...

    def update_collection(self, builder: CollectionUpdate) -> Collection: ...

    def delete_collection(self, collection_id: str) -> None: ...

    def move_collection(
        self,
        collection: Collection,
        location: EntryLocation | None,
        *,
        name: str | None = None,
    ) -> Collection: ...

    def list_collection_entries(
        self,
        collection_id: str,
        options: CollectionListOptions,
    ) -> Pager[StructureSummary]: ...


@runtime_checkable
class WorkbookOperations(Protocol):
    def create_workbook(self, builder: WorkbookCreate) -> Workbook: ...

    def get_workbook(self, workbook_id: str) -> Workbook: ...

    def update_workbook(self, builder: WorkbookUpdate) -> Workbook: ...

    def delete_workbook(self, workbook_id: str) -> None: ...

    def move_workbook(
        self,
        workbook: Workbook,
        location: EntryLocation | None,
        *,
        name: str | None = None,
    ) -> Workbook: ...

    def list_workbook_entries(
        self,
        workbook_id: str,
        options: WorkbookListOptions,
    ) -> Pager[EntrySummary]: ...


@runtime_checkable
class FolderOperations(Protocol):
    def create_folder(self, builder: FolderCreate) -> Folder: ...

    def get_folder(self, path: str) -> Folder: ...

    def update_folder(self, builder: FolderUpdate) -> Folder: ...

    def delete_folder(self, folder_id: str) -> None: ...

    def move_folder(self, folder: Folder, location: EntryLocation, *, name: str | None = None) -> Folder: ...

    def list_folder_entries(
        self,
        path: str,
        options: DirectoryListOptions,
    ) -> DirectoryPager[EntrySummary]: ...


@runtime_checkable
class SqlQueryOperations(Protocol):
    def create_sql_query(self, builder: SqlQueryCreate) -> SqlQuery: ...

    def get_sql_query(
        self,
        sql_query_id: str,
        *,
        rev_id: str | None = None,
        include_favorite: bool | None = None,
        include_permissions: bool | None = None,
    ) -> SqlQuery: ...

    def update_sql_query(self, builder: SqlQueryUpdate) -> SqlQuery: ...

    def delete_sql_query(self, sql_query_id: str) -> None: ...

    def run_sql_query(
        self,
        sql_query_id: str,
        *,
        params: Mapping[str, SqlQueryRunValue] | None = None,
    ) -> SqlQueryRun: ...


@runtime_checkable
class HtmlPageOperations(EntryRevisionsOperations, Protocol):
    def create_html_page(self, builder: HtmlPageCreate) -> HtmlPage: ...

    def get_html_page(
        self,
        entry_id: str,
        *,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
        include_favorite: bool | None = None,
        include_permissions: bool | None = None,
    ) -> HtmlPage: ...

    def get_html_page_preview_url(
        self,
        entry_id: str,
        *,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
        lang: UILanguage | None = None,
        theme: UITheme | None = None,
    ) -> str: ...

    def update_html_page(self, builder: HtmlPageUpdate) -> HtmlPage: ...

    def delete_html_page(self, entry_id: str) -> None: ...


@runtime_checkable
class DashboardOperations(EntryRevisionsOperations, DashboardStateOperations, ScreenshotOperations, Protocol):
    @property
    def chart_operations(self) -> ChartOperations: ...

    @property
    def dataset_operations(self) -> DatasetOperations: ...

    @property
    def ui_base_url(self) -> str | None: ...

    def create_dashboard(self, builder: DashboardCreate) -> Dashboard: ...

    def create_dashboard_from_raw(self, spec: RawCreateSpec) -> Dashboard: ...

    def update_dashboard(
        self,
        builder: DashboardUpdate,
        *,
        publish: bool,
        lock_token: str | None = None,
    ) -> Dashboard: ...

    def replace_dashboard_from_raw(
        self,
        spec: RawReplaceSpec,
        *,
        publish: bool,
        lock_token: str | None = None,
    ) -> Dashboard: ...

    def publish_dashboard(
        self,
        dashboard: Dashboard,
        rev_id: str,
        lock_token: str | None = None,
    ) -> Dashboard: ...

    def get_dashboard(
        self,
        dashboard_id: str,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> Dashboard: ...

    def delete_dashboard(self, dashboard_id: str, lock_token: str | None = None) -> None: ...

    def rename_dashboard(self, dashboard: Dashboard, name: str) -> Dashboard: ...

    def move_dashboard(
        self,
        dashboard: Dashboard,
        location: EntryLocation,
        *,
        name: str | None = None,
    ) -> Dashboard: ...

    def get_entry_relations(
        self,
        entry_id: str,
        options: RelationOptions,
    ) -> Pager[EntryRelation]: ...

    def export_dashboard_with_dependencies(
        self,
        dashboard: Dashboard,
        path: ArtifactPath,
    ) -> Path: ...


@runtime_checkable
class LicenseOperations(Protocol):
    def assign_licenses(self, user_ids: Sequence[str]) -> tuple[License, ...]: ...

    def list_licenses(self, options: LicenseListOptions) -> Pager[License]: ...

    def get_license_limits(self) -> LicenseLimits: ...

    def set_license_limit(self, value: int) -> LicenseLimits: ...


@runtime_checkable
class ChartOperations(EntryRevisionsOperations, ScreenshotOperations, ChartDataOperations, Protocol):
    @property
    def installation(self) -> str: ...

    def create_wizard_chart(self, builder: _BaseWizardChartCreate) -> WizardChart: ...

    def create_wizard_chart_from_raw(self, spec: RawCreateSpec) -> WizardChart: ...

    def get_wizard_chart(
        self,
        chart_id: str,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> WizardChart: ...

    def update_wizard_chart(self, builder: WizardChartUpdate) -> WizardChart: ...

    def publish_wizard_chart(self, chart: WizardChart, rev_id: str) -> WizardChart: ...

    def replace_wizard_chart_from_raw(
        self,
        spec: RawReplaceSpec,
        *,
        target_wire_type: str,
        mode: EntryUpdateMode,
    ) -> WizardChart: ...

    def delete_wizard_chart(self, chart_id: str) -> None: ...

    def create_editor_chart(self, builder: _BaseEditorNodeCreate) -> EditorChart: ...

    def create_editor_chart_from_raw(self, spec: RawCreateSpec) -> EditorChart: ...

    def get_editor_chart(
        self,
        entry_id: str,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> EditorChart: ...

    def update_editor_chart(self, builder: EditorChartUpdate) -> EditorChart: ...

    def publish_editor_chart(self, chart: EditorChart, rev_id: str) -> EditorChart: ...

    def replace_editor_chart_from_raw(
        self,
        spec: RawReplaceSpec,
        *,
        target_wire_type: str,
        mode: EntryUpdateMode,
    ) -> EditorChart: ...

    def delete_editor_chart(self, entry_id: str) -> None: ...

    def create_ql_chart(self, builder: _BaseQLChartCreate) -> QLChart: ...

    def create_ql_chart_from_raw(self, spec: RawCreateSpec) -> QLChart: ...

    def get_ql_chart(
        self,
        chart_id: str,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> QLChart: ...

    def update_ql_chart(self, builder: QLChartUpdate) -> QLChart: ...

    def replace_ql_chart_from_raw(
        self,
        spec: RawReplaceSpec,
        *,
        target_wire_type: str,
        mode: EntryUpdateMode,
    ) -> QLChart: ...

    def delete_ql_chart(self, chart_id: str) -> None: ...

    def get_chart(
        self,
        chart_id: str,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> WizardChart | EditorChart | QLChart: ...

    def get_charts(self, chart_ids: Sequence[str]) -> Mapping[str, WizardChart | EditorChart | QLChart]: ...

    def rename_chart(self, chart: Chart, name: str) -> Chart: ...

    def move_chart(
        self,
        chart: Chart,
        location: EntryLocation,
        *,
        name: str | None = None,
    ) -> Chart: ...

    def get_entry_relations(self, entry_id: str, options: RelationOptions) -> Pager[EntryRelation]: ...
