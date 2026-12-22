from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import import_module, resources
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, ClassVar, Generic, Protocol, TypedDict, TypeVar, cast
import warnings

import httpx
from typing_extensions import Self

from datalens_sdk.api.chart import ChartAPI, ChartService
from datalens_sdk.api.cloud_environment import CloudEnvironmentAPI, CloudEnvironmentService
from datalens_sdk.api.cloud_environment_storage import CloudEnvironmentStorageAPI, CloudEnvironmentStorageService
from datalens_sdk.api.collection import CollectionAPI, CollectionService
from datalens_sdk.api.connection import ConnectionAPI, ConnectionService
from datalens_sdk.api.dashboard import DashboardAPI, DashboardService
from datalens_sdk.api.data import DataAPI, DataDtoModule, DataService
from datalens_sdk.api.dataset import DatasetAPI, DatasetService
from datalens_sdk.api.entries import EntriesAPI, EntriesDtoModule, EntriesService
from datalens_sdk.api.folder import FolderAPI, FolderService
from datalens_sdk.api.html_page import HtmlPageAPI, HtmlPageService
from datalens_sdk.api.lakehouse_job import LakehouseJobAPI, LakehouseJobService
from datalens_sdk.api.lakehouse_operation import LakehouseOperationAPI, LakehouseOperationService
from datalens_sdk.api.license import LicenseAPI, LicenseService
from datalens_sdk.api.navigation import NavigationService
from datalens_sdk.api.permissions import PermissionsAPI, PermissionsService
from datalens_sdk.api.rest_catalog import RestCatalogAPI, RestCatalogService
from datalens_sdk.api.screenshot import ScreenshotAPI, ScreenshotService
from datalens_sdk.api.shared_entries import SharedBindingAPI, SharedEntriesService
from datalens_sdk.api.spark_application import SparkApplicationAPI, SparkApplicationService
from datalens_sdk.api.spark_cluster import SparkClusterAPI, SparkClusterService
from datalens_sdk.api.sql_query import SqlQueryAPI, SqlQueryService
from datalens_sdk.api.trino_cluster import TrinoClusterAPI, TrinoClusterService
from datalens_sdk.api.workbook import WorkbookAPI, WorkbookService
from datalens_sdk.auth import (
    AuthProviderProtocol,
    EnterpriseServiceAccountCredentialsAuthProvider,
    NoAuthProvider,
    YCIAMAuthProvider,
    _AuthProviderHTTPXAuth,
)
from datalens_sdk.converter.cloud_environment import CloudEnvironmentDtoModule
from datalens_sdk.converter.cloud_environment_storage import CloudEnvironmentStorageDtoModule
from datalens_sdk.converter.collection import CollectionDtoModule
from datalens_sdk.converter.connection import ConnectionDtoModule
from datalens_sdk.converter.dashboard import DashboardDtoModule
from datalens_sdk.converter.dataset import DatasetDtoModule
from datalens_sdk.converter.editor_chart import EditorChartDtoModule, editor_read_wire_types
from datalens_sdk.converter.folder import FolderDtoModule
from datalens_sdk.converter.html_page import HtmlPageDtoModule
from datalens_sdk.converter.lakehouse_operation import LakehouseOperationDtoModule
from datalens_sdk.converter.license import LicenseDtoModule
from datalens_sdk.converter.permissions import PermissionsDtoModule
from datalens_sdk.converter.rest_catalog import RestCatalogDtoModule
from datalens_sdk.converter.screenshot import ScreenshotDtoModule
from datalens_sdk.converter.shared_entries import SharedEntriesDtoModule
from datalens_sdk.converter.spark_application import SparkApplicationDtoModule
from datalens_sdk.converter.spark_cluster import SparkClusterDtoModule
from datalens_sdk.converter.sql_query import SqlQueryDtoModule
from datalens_sdk.converter.trino_cluster import TrinoClusterDtoModule
from datalens_sdk.converter.wizard_chart import WizardChartDtoModule
from datalens_sdk.converter.workbook import WorkbookDtoModule
from datalens_sdk.domain.chart_data import ChartData, ChartDataQuery
from datalens_sdk.domain.cloud_environment import (
    CloudEnvironment,
    CloudEnvironmentCreate,
    CloudEnvironmentListOptions,
)
from datalens_sdk.domain.cloud_environment_storage import (
    CloudEnvironmentStorageObjectMetadata,
    CloudEnvironmentStorageSignedUrl,
)
from datalens_sdk.domain.collection import Collection, CollectionCreate
from datalens_sdk.domain.common_types import SortDirection, UILanguage, UITheme
from datalens_sdk.domain.connection import Connection
from datalens_sdk.domain.dashboard import Dashboard
from datalens_sdk.domain.dashboard_create import DashboardCreate
from datalens_sdk.domain.data import (
    DatasetData,
    DatasetDataFilter,
    DatasetDataParameter,
    DatasetDataQuery,
    DatasetDataSort,
)
from datalens_sdk.domain.dataset import Dataset, DatasetCreate, SourceBuilder
from datalens_sdk.domain.editor_chart import EditorChart
from datalens_sdk.domain.entry_location import EntryLocation
from datalens_sdk.domain.entry_types import EntryBranch
from datalens_sdk.domain.fields import FieldRef
from datalens_sdk.domain.folder import Folder, FolderCreate
from datalens_sdk.domain.html_page import (
    HtmlPage,
    HtmlPageCreate,
)
from datalens_sdk.domain.lakehouse_job import (
    DEFAULT_JOB_READ_TIMEOUT,
    LakehouseJob,
    LakehouseJobCreate,
    LakehouseJobListOptions,
)
from datalens_sdk.domain.lakehouse_operation import LakehouseOperation
from datalens_sdk.domain.license import (
    License,
    LicenseLimits,
    LicenseListOptions,
    LicenseSortField,
    LicenseStatus,
)
from datalens_sdk.domain.navigation import (
    EntryOrderField,
    EntryScope,
    EntrySummary,
    GetEntriesOptions,
    Pager,
)
from datalens_sdk.domain.ports import (
    ChartOperations,
    CloudEnvironmentOperations,
    CloudEnvironmentStorageOperations,
    CollectionOperations,
    ConnectionOperations,
    DashboardOperations,
    DataOperations,
    DatasetOperations,
    FolderOperations,
    HtmlPageOperations,
    LakehouseJobOperations,
    LakehouseOperationOperations,
    LicenseOperations,
    NavigationOperations,
    RestCatalogOperations,
    SparkApplicationOperations,
    SparkClusterOperations,
    SqlQueryOperations,
    TrinoClusterOperations,
    WorkbookOperations,
)
from datalens_sdk.domain.ql_chart import QLChart
from datalens_sdk.domain.rest_catalog import (
    RestCatalog,
    RestCatalogBucketSettings,
    RestCatalogCreate,
    RestCatalogListOptions,
    RestCatalogSortField,
)
from datalens_sdk.domain.runtime_params import RuntimeParams
from datalens_sdk.domain.spark_application import (
    SparkApplication,
    SparkApplicationCreate,
    SparkApplicationListOptions,
    SparkApplicationLogOptions,
    SparkApplicationLogPager,
    normalize_spark_application_cluster,
)
from datalens_sdk.domain.spark_cluster import (
    SparkCluster,
    SparkClusterCreate,
    SparkClusterListOptions,
    SparkResourcePreset,
    SparkResourcePresetListOptions,
)
from datalens_sdk.domain.sql_query import SqlQuery, SqlQueryCreate
from datalens_sdk.domain.trino_cluster import (
    TrinoCluster,
    TrinoClusterCreate,
    TrinoClusterListOptions,
    TrinoResourcePreset,
    TrinoResourcePresetListOptions,
)
from datalens_sdk.domain.wizard_chart import WizardChart
from datalens_sdk.domain.workbook import Workbook, WorkbookCreate
from datalens_sdk.errors import DataLensConfigurationError, DataLensValidationError, NotSupportedError
from datalens_sdk.http import (
    DataLensHTTPClient,
    HTTPClientProtocol,
    HTTPEventHooks,
)
from datalens_sdk.permissions import PermissionsNamespace as PermissionsNamespace
from datalens_sdk.raw import RawNamespace
from datalens_sdk.recipes.dashboard_export import DashboardBundleExporter

if TYPE_CHECKING:
    from datalens_sdk._generated.builders.charts import (
        EnterpriseEditorChartCreateFactory,
        QLChartCreateFactory,
        WizardChartCreateFactory,
        YacloudEditorChartCreateFactory,
    )
    from datalens_sdk._generated.builders.dataset_sources import (
        EnterpriseSourceCreateFactory,
        YacloudSourceCreateFactory,
    )
    from datalens_sdk._generated.builders.enterprise import (
        ConnectionCreateFactory as EnterpriseConnectionCreateFactory,
    )
    from datalens_sdk._generated.builders.yacloud import (
        ConnectionCreateFactory as YacloudConnectionCreateFactory,
    )


ConnectionFactoryT_co = TypeVar("ConnectionFactoryT_co", covariant=True)
SourceFactoryT_co = TypeVar("SourceFactoryT_co", bound=SourceBuilder, covariant=True)
EditorChartFactoryT_co = TypeVar("EditorChartFactoryT_co", covariant=True)
_DEFAULT_AUTH_PROVIDER = cast(AuthProviderProtocol, object())


def _distribution_version(distribution: str) -> str:
    try:
        return version(distribution)
    except PackageNotFoundError:
        return "unknown"


class SourceFactoryConstructor(Protocol[SourceFactoryT_co]):
    def __call__(self, *, connection: Connection, operations: DatasetOperations | None = None) -> SourceFactoryT_co: ...


class ChartFactoryCapabilities(TypedDict):
    wizard: list[str]
    ql: list[str]
    editor: list[str]


class InstallationInfo(TypedDict):
    connectors: dict[str, object]
    dataset_sources: dict[str, object]
    namespaces: list[str]
    chart_factories: ChartFactoryCapabilities


def _class_name(value: str, suffix: str) -> str:
    return "".join(part.capitalize() for part in value.split("_")) + suffix


def _string_keyed_dict(value: object, *, context: str) -> dict[str, object]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{context} metadata is invalid")
    result: dict[str, object] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            raise TypeError(f"{context} metadata contains a non-string key")
        result[key] = item
    return result


def _string_list(value: object, *, context: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise TypeError(f"{context} metadata is invalid")
    return list(value)


def _chart_factory_capabilities(value: object, *, context: str) -> ChartFactoryCapabilities:
    raw = _string_keyed_dict(value, context=context)
    expected = {"wizard", "ql", "editor"}
    if set(raw) != expected:
        raise TypeError(f"{context} metadata must contain exactly {sorted(expected)!r}")
    return {
        "wizard": _string_list(raw["wizard"], context=f"{context}.wizard"),
        "ql": _string_list(raw["ql"], context=f"{context}.ql"),
        "editor": _string_list(raw["editor"], context=f"{context}.editor"),
    }


def _load_installations(generated_package: str) -> dict[str, InstallationInfo]:
    text = resources.files(generated_package).joinpath("installations.json").read_text()
    data: object = json.loads(text)
    if not isinstance(data, Mapping):
        raise TypeError("installations metadata is invalid")
    installations = data.get("installations")
    if not isinstance(installations, dict):
        raise TypeError("installations metadata is invalid")
    result: dict[str, InstallationInfo] = {}
    for name, info in installations.items():
        if not isinstance(name, str) or not isinstance(info, Mapping):
            raise TypeError("installations metadata is invalid")
        result[name] = {
            "connectors": _string_keyed_dict(info.get("connectors"), context=f"{name}.connectors"),
            "dataset_sources": _string_keyed_dict(
                info.get("dataset_sources"),
                context=f"{name}.dataset_sources",
            ),
            "namespaces": _string_list(info.get("namespaces"), context=f"{name}.namespaces"),
            "chart_factories": _chart_factory_capabilities(
                info.get("chart_factories"),
                context=f"{name}.chart_factories",
            ),
        }
    return result


class DatasetCreateFactory:
    def __init__(self, *, installation: str, operations: DatasetOperations) -> None:
        self._installation = installation
        self._operations = operations

    def __call__(self, *, name: str, location: EntryLocation) -> DatasetCreate:
        return DatasetCreate(
            installation=self._installation,
            location=location,
            name=name,
            operations=self._operations,
        )


class DataNamespace:
    def __init__(self, operations: DataOperations) -> None:
        self._operations = operations

    def get_chart_data(
        self,
        *,
        chart_id: str,
        params: RuntimeParams | None = None,
        rev_id: str | None = None,
        branch: EntryBranch | None = None,
    ) -> ChartData:
        """Execute a saved chart by ID, without automatic pagination.

        ``rev_id`` runs one revision from ``get_revisions()``; ``branch`` runs the
        latest saved or published revision. They are mutually exclusive.
        ``params`` rejects revision selectors ``branch``/``revId`` and dashboard
        controls ``tab``/``state``; other names retain their chart-specific meaning.
        """
        return self._operations.get_chart_data(
            ChartDataQuery(chart_id=chart_id, params=params, rev_id=rev_id, branch=branch)
        )

    def get_dataset_data(
        self,
        *,
        dataset_id: str,
        columns: Sequence[FieldRef],
        filters: Sequence[DatasetDataFilter] = (),
        params: Sequence[DatasetDataParameter] = (),
        sort: Sequence[DatasetDataSort] = (),
        limit: int = 500,
        offset: int | None = None,
        rev_id: str | None = None,
        branch: EntryBranch | None = None,
    ) -> DatasetData:
        """Read dataset rows by ID.

        ``rev_id`` or ``branch="saved"`` reads the source with that revision.
        ``branch="published"`` or no selector uses the extract when one exists.
        ``rev_id`` and ``branch`` are mutually exclusive.
        """
        return self._operations.get_dataset_data(
            DatasetDataQuery.create(
                dataset_id=dataset_id,
                columns=columns,
                filters=filters,
                params=params,
                sort=sort,
                limit=limit,
                offset=offset,
                rev_id=rev_id,
                branch=branch,
            )
        )


class DashboardCreateFactory:
    def __init__(self, *, installation: str, operations: DashboardOperations) -> None:
        self._installation = installation
        self._operations = operations

    def __call__(self, *, name: str, location: EntryLocation) -> DashboardCreate:
        return DashboardCreate(
            installation=self._installation,
            location=location,
            name=name,
            operations=self._operations,
        )


class CreateNamespace(Generic[ConnectionFactoryT_co, SourceFactoryT_co, EditorChartFactoryT_co]):
    def __init__(
        self,
        *,
        installation: str,
        connection_operations: ConnectionOperations,
        dashboard_operations: DashboardOperations,
        dataset_operations: DatasetOperations,
        chart_operations: ChartOperations,
        collection_operations: CollectionOperations,
        workbook_operations: WorkbookOperations,
        folder_operations: FolderOperations,
        html_page_operations: HtmlPageOperations,
        connection_factory: ConnectionFactoryT_co,
        source_factory_cls: SourceFactoryConstructor[SourceFactoryT_co],
        wizard_chart_factory: WizardChartCreateFactory,
        editor_chart_factory: EditorChartFactoryT_co,
        ql_chart_factory: QLChartCreateFactory,
    ) -> None:
        self._installation = installation
        self._collection_operations = collection_operations
        self._dataset_operations = dataset_operations
        self._chart_operations = chart_operations
        self._folder_operations = folder_operations
        self._html_page_operations = html_page_operations
        self._workbook_operations = workbook_operations
        self._source_factory_cls = source_factory_cls
        self._connection = connection_factory
        self._wizard_chart_factory = wizard_chart_factory
        self._editor_chart_factory = editor_chart_factory
        self._ql_chart_factory = ql_chart_factory
        self._dataset = DatasetCreateFactory(installation=installation, operations=dataset_operations)
        self._dashboard = DashboardCreateFactory(installation=installation, operations=dashboard_operations)

    @property
    def connection(self) -> ConnectionFactoryT_co:
        return self._connection

    @property
    def dashboard(self) -> DashboardCreateFactory:
        return self._dashboard

    @property
    def dataset(self) -> DatasetCreateFactory:
        return self._dataset

    @property
    def wizard_chart(self) -> WizardChartCreateFactory:
        return self._wizard_chart_factory

    @property
    def editor_chart(self) -> EditorChartFactoryT_co:
        return self._editor_chart_factory

    @property
    def ql_chart(self) -> QLChartCreateFactory:
        return self._ql_chart_factory

    def source(self, *, using: Connection) -> SourceFactoryT_co:
        return self._source_factory_cls(connection=using, operations=self._dataset_operations)

    def collection(self, *, name: str, parent: EntryLocation | None = None) -> CollectionCreate:
        return CollectionCreate(
            installation=self._installation,
            name=name,
            parent=parent,
            operations=self._collection_operations,
        )

    def workbook(self, *, name: str, collection: EntryLocation | None = None) -> WorkbookCreate:
        return WorkbookCreate(
            installation=self._installation,
            name=name,
            collection=collection,
            operations=self._workbook_operations,
        )

    def folder(self, *, name: str, location: EntryLocation) -> FolderCreate:
        return FolderCreate(
            installation=self._installation,
            location=location,
            name=name,
            operations=self._folder_operations,
        )

    def html_page(self, *, name: str, location: EntryLocation) -> HtmlPageCreate:
        return HtmlPageCreate(
            installation=self._installation,
            location=location,
            name=name,
            operations=self._html_page_operations,
        )


class YCCreateNamespace(CreateNamespace[ConnectionFactoryT_co, SourceFactoryT_co, EditorChartFactoryT_co]):
    def __init__(
        self,
        *,
        lakehouse_job_operations: LakehouseJobOperations,
        rest_catalog_operations: RestCatalogOperations,
        sql_query_operations: SqlQueryOperations,
        trino_cluster_operations: TrinoClusterOperations,
        spark_cluster_operations: SparkClusterOperations,
        spark_application_operations: SparkApplicationOperations,
        cloud_environment_operations: CloudEnvironmentOperations,
        cloud_environment_storage_operations: CloudEnvironmentStorageOperations,
        installation: str,
        connection_operations: ConnectionOperations,
        dashboard_operations: DashboardOperations,
        dataset_operations: DatasetOperations,
        chart_operations: ChartOperations,
        collection_operations: CollectionOperations,
        workbook_operations: WorkbookOperations,
        folder_operations: FolderOperations,
        html_page_operations: HtmlPageOperations,
        connection_factory: ConnectionFactoryT_co,
        source_factory_cls: SourceFactoryConstructor[SourceFactoryT_co],
        wizard_chart_factory: WizardChartCreateFactory,
        editor_chart_factory: EditorChartFactoryT_co,
        ql_chart_factory: QLChartCreateFactory,
    ) -> None:
        super().__init__(
            installation=installation,
            connection_operations=connection_operations,
            dashboard_operations=dashboard_operations,
            dataset_operations=dataset_operations,
            chart_operations=chart_operations,
            collection_operations=collection_operations,
            workbook_operations=workbook_operations,
            folder_operations=folder_operations,
            html_page_operations=html_page_operations,
            connection_factory=connection_factory,
            source_factory_cls=source_factory_cls,
            wizard_chart_factory=wizard_chart_factory,
            editor_chart_factory=editor_chart_factory,
            ql_chart_factory=ql_chart_factory,
        )
        self._lakehouse_job_operations = lakehouse_job_operations
        self._rest_catalog_operations = rest_catalog_operations
        self._sql_query_operations = sql_query_operations
        self._trino_cluster_operations = trino_cluster_operations
        self._spark_cluster_operations = spark_cluster_operations
        self._spark_application_operations = spark_application_operations
        self._cloud_environment_operations = cloud_environment_operations
        self._cloud_environment_storage_operations = cloud_environment_storage_operations

    def lakehouse_job(
        self,
        *,
        config: str | Path,
        name: str,
        location: EntryLocation,
        cloud_environment_id: str,
    ) -> LakehouseJobCreate:
        return LakehouseJobCreate(
            installation=self._installation,
            config=config,
            name=name,
            location=location,
            cloud_environment_id=cloud_environment_id,
            operations=self._lakehouse_job_operations,
        )

    def bucket_upload_url(
        self, cloud_environment_id: str, path: str, size: str, content_md5: str
    ) -> CloudEnvironmentStorageSignedUrl:
        return self._cloud_environment_storage_operations.create_bucket_upload_url(
            cloud_environment_id, path, size, content_md5
        )

    def bucket_download_url(self, cloud_environment_id: str, path: str) -> CloudEnvironmentStorageSignedUrl:
        return self._cloud_environment_storage_operations.create_bucket_download_url(cloud_environment_id, path)

    def cloud_environment(
        self,
        *,
        name: str,
        cloud_id: str,
        subnet_id: str,
    ) -> CloudEnvironmentCreate:
        return CloudEnvironmentCreate(
            name=name,
            cloud_id=cloud_id,
            subnet_id=subnet_id,
            operations=self._cloud_environment_operations,
        )

    def spark_application(self, *, cluster: SparkCluster | str, name: str | None = None) -> SparkApplicationCreate:
        return SparkApplicationCreate(
            installation=self._installation,
            cluster=cluster,
            name=name,
            operations=self._spark_application_operations,
        )

    def rest_catalog(
        self,
        *,
        name: str,
        cloud_environment_id: str,
        bucket_settings: RestCatalogBucketSettings,
    ) -> RestCatalogCreate:
        return RestCatalogCreate(
            installation=self._installation,
            name=name,
            cloud_environment_id=cloud_environment_id,
            bucket_settings=bucket_settings,
            operations=self._rest_catalog_operations,
        )

    def sql_query(self, *, name: str, location: EntryLocation) -> SqlQueryCreate:
        return SqlQueryCreate(
            installation=self._installation,
            name=name,
            location=location,
            operations=self._sql_query_operations,
        )

    def trino_cluster(
        self,
        *,
        name: str,
        location: EntryLocation,
        cloud_environment_id: str,
    ) -> TrinoClusterCreate:
        return TrinoClusterCreate(
            installation=self._installation,
            name=name,
            location=location,
            cloud_environment_id=cloud_environment_id,
            operations=self._trino_cluster_operations,
        )

    def spark_cluster(
        self,
        *,
        name: str,
        location: EntryLocation,
        cloud_environment_id: str,
    ) -> SparkClusterCreate:
        return SparkClusterCreate(
            installation=self._installation,
            name=name,
            location=location,
            cloud_environment_id=cloud_environment_id,
            operations=self._spark_cluster_operations,
        )


class GetNamespace:
    def __init__(
        self,
        *,
        chart_operations: ChartOperations,
        collection_operations: CollectionOperations,
        connection_operations: ConnectionOperations,
        dashboard_operations: DashboardOperations,
        dataset_operations: DatasetOperations,
        folder_operations: FolderOperations,
        html_page_operations: HtmlPageOperations,
        workbook_operations: WorkbookOperations,
    ) -> None:
        self._chart_operations = chart_operations
        self._collection_operations = collection_operations
        self._connection_operations = connection_operations
        self._dashboard_operations = dashboard_operations
        self._dataset_operations = dataset_operations
        self._folder_operations = folder_operations
        self._html_page_operations = html_page_operations
        self._workbook_operations = workbook_operations

    def connection(
        self,
        *,
        by_id: str | None = None,
        workbook_id: str | None = None,
        rev_id: str | None = None,
    ) -> Connection:
        if by_id is None:
            raise ValueError("by_id must be provided")
        return self._connection_operations.get_connection(by_id, workbook_id=workbook_id, rev_id=rev_id)

    def dashboard(
        self,
        *,
        by_id: str | None = None,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> Dashboard:
        if by_id is None:
            raise ValueError("by_id must be provided")
        if rev_id is not None and branch is not None:
            # stacklevel=2 points at the user callsite; the converter silently drops branch.
            warnings.warn(
                "branch is ignored because an explicit rev_id already pins the revision",
                UserWarning,
                stacklevel=2,
            )
        return self._dashboard_operations.get_dashboard(by_id, workbook_id=workbook_id, branch=branch, rev_id=rev_id)

    def dataset(
        self,
        *,
        by_id: str | None = None,
        workbook_id: str | None = None,
        rev_id: str | None = None,
        branch: EntryBranch | None = None,
    ) -> Dataset:
        if by_id is None:
            raise ValueError("by_id must be provided")
        if rev_id is not None and branch is not None:
            warnings.warn(
                "branch is ignored because an explicit rev_id already pins the revision",
                UserWarning,
                stacklevel=2,
            )
        return self._dataset_operations.get_dataset(by_id, workbook_id=workbook_id, rev_id=rev_id, branch=branch)

    def wizard_chart(
        self,
        *,
        by_id: str | None = None,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> WizardChart:
        if by_id is None:
            raise ValueError("by_id must be provided")
        if rev_id is not None and branch is not None:
            # stacklevel=2 points at the user callsite; the API layer silently drops branch.
            warnings.warn(
                "branch is ignored because an explicit rev_id already pins the revision",
                UserWarning,
                stacklevel=2,
            )
        return self._chart_operations.get_wizard_chart(by_id, workbook_id=workbook_id, branch=branch, rev_id=rev_id)

    def chart(
        self,
        *,
        by_id: str | None = None,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> WizardChart | EditorChart | QLChart:
        if by_id is None:
            raise ValueError("by_id must be provided")
        if rev_id is not None and branch is not None:
            warnings.warn(
                "branch is ignored because an explicit rev_id already pins the revision",
                UserWarning,
                stacklevel=2,
            )
        return self._chart_operations.get_chart(by_id, workbook_id=workbook_id, branch=branch, rev_id=rev_id)

    def editor_chart(
        self,
        *,
        by_id: str | None = None,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> EditorChart:
        if by_id is None:
            raise ValueError("by_id must be provided")
        if rev_id is not None and branch is not None:
            warnings.warn(
                "branch is ignored because an explicit rev_id already pins the revision",
                UserWarning,
                stacklevel=2,
            )
        return self._chart_operations.get_editor_chart(by_id, workbook_id=workbook_id, branch=branch, rev_id=rev_id)

    def ql_chart(
        self,
        *,
        by_id: str | None = None,
        workbook_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
    ) -> QLChart:
        if by_id is None:
            raise ValueError("by_id must be provided")
        if rev_id is not None and branch is not None:
            warnings.warn(
                "branch is ignored because an explicit rev_id already pins the revision",
                UserWarning,
                stacklevel=2,
            )
        return self._chart_operations.get_ql_chart(by_id, workbook_id=workbook_id, branch=branch, rev_id=rev_id)

    def collection(self, *, by_id: str | None = None) -> Collection:
        if by_id is None:
            raise ValueError("by_id must be provided")
        return self._collection_operations.get_collection(by_id)

    def workbook(self, *, by_id: str | None = None) -> Workbook:
        if by_id is None:
            raise ValueError("by_id must be provided")
        return self._workbook_operations.get_workbook(by_id)

    def folder(self, *, by_path: str | None = None) -> Folder:
        if by_path is None:
            raise ValueError("by_path must be provided")
        return self._folder_operations.get_folder(by_path)

    def html_page(
        self,
        *,
        by_id: str | None = None,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
        include_favorite: bool | None = None,
        include_permissions: bool | None = None,
    ) -> HtmlPage:
        if by_id is None:
            raise ValueError("by_id must be provided")
        if rev_id is not None and branch is not None:
            warnings.warn(
                "branch is ignored because an explicit rev_id already pins the revision",
                UserWarning,
                stacklevel=2,
            )
        return self._html_page_operations.get_html_page(
            by_id,
            branch=branch,
            rev_id=rev_id,
            include_favorite=include_favorite,
            include_permissions=include_permissions,
        )

    def html_page_preview_url(
        self,
        *,
        by_id: str,
        branch: EntryBranch | None = None,
        rev_id: str | None = None,
        lang: UILanguage | None = None,
        theme: UITheme | None = None,
    ) -> str:
        """Return a temporary URL for previewing an HTML page."""
        if rev_id is not None and branch is not None:
            warnings.warn(
                "branch is ignored because an explicit rev_id already pins the revision",
                UserWarning,
                stacklevel=2,
            )
        return self._html_page_operations.get_html_page_preview_url(
            by_id,
            branch=branch,
            rev_id=rev_id,
            lang=lang,
            theme=theme,
        )


def _require_job_operations(operations: LakehouseJobOperations | None) -> LakehouseJobOperations:
    if operations is None:
        raise DataLensConfigurationError("Lakehouse Job operations are not configured")
    return operations


class YCGetNamespace(GetNamespace):
    def __init__(
        self,
        *,
        sql_query_operations: SqlQueryOperations,
        lakehouse_job_operations: LakehouseJobOperations | None = None,
        lakehouse_operation_operations: LakehouseOperationOperations,
        spark_cluster_operations: SparkClusterOperations,
        spark_application_operations: SparkApplicationOperations,
        trino_cluster_operations: TrinoClusterOperations,
        cloud_environment_operations: CloudEnvironmentOperations,
        cloud_environment_storage_operations: CloudEnvironmentStorageOperations,
        chart_operations: ChartOperations,
        collection_operations: CollectionOperations,
        connection_operations: ConnectionOperations,
        dashboard_operations: DashboardOperations,
        dataset_operations: DatasetOperations,
        folder_operations: FolderOperations,
        html_page_operations: HtmlPageOperations,
        workbook_operations: WorkbookOperations,
    ) -> None:
        super().__init__(
            chart_operations=chart_operations,
            collection_operations=collection_operations,
            connection_operations=connection_operations,
            dashboard_operations=dashboard_operations,
            dataset_operations=dataset_operations,
            folder_operations=folder_operations,
            html_page_operations=html_page_operations,
            workbook_operations=workbook_operations,
        )
        self._sql_query_operations = sql_query_operations
        self._lakehouse_job_operations = lakehouse_job_operations
        self._lakehouse_operation_operations = lakehouse_operation_operations
        self._spark_cluster_operations = spark_cluster_operations
        self._spark_application_operations = spark_application_operations
        self._trino_cluster_operations = trino_cluster_operations
        self._cloud_environment_operations = cloud_environment_operations
        self._cloud_environment_storage_operations = cloud_environment_storage_operations

    def bucket_object_metadata(self, cloud_environment_id: str, path: str) -> CloudEnvironmentStorageObjectMetadata:
        return self._cloud_environment_storage_operations.get_bucket_object_metadata(cloud_environment_id, path)

    def cloud_environment(self, *, by_id: str, include_permissions: bool | None = None) -> CloudEnvironment:
        return self._cloud_environment_operations.get_cloud_environment(by_id, include_permissions=include_permissions)

    def spark_cluster(self, *, by_id: str) -> SparkCluster:
        """Get a cluster by its ordinary DataLens entry ID."""
        if not isinstance(by_id, str) or not by_id:
            raise DataLensValidationError("by_id must be a non-empty string")
        return self._spark_cluster_operations.get_spark_cluster(by_id)

    def spark_application(self, *, cluster: SparkCluster | str, by_id: str) -> SparkApplication:
        cluster_id = normalize_spark_application_cluster(cluster, installation="yacloud")
        if not isinstance(by_id, str) or not by_id:
            raise DataLensValidationError("by_id must be a non-empty string")
        return self._spark_application_operations.get_spark_application(cluster_id, by_id)

    def spark_resource_preset(self, *, by_id: str, cloud_environment_id: str) -> SparkResourcePreset:
        if not isinstance(by_id, str) or not by_id:
            raise DataLensValidationError("by_id must be a non-empty string")
        if not isinstance(cloud_environment_id, str) or not cloud_environment_id:
            raise DataLensValidationError("cloud_environment_id must be a non-empty string")
        return self._spark_cluster_operations.get_spark_resource_preset(
            by_id, cloud_environment_id=cloud_environment_id
        )

    def trino_cluster(self, *, by_id: str) -> TrinoCluster:
        """Get a cluster by its ordinary DataLens entry ID."""
        if not isinstance(by_id, str) or not by_id:
            raise DataLensValidationError("by_id must be a non-empty string")
        return self._trino_cluster_operations.get_trino_cluster(by_id)

    def trino_resource_preset(self, *, by_id: str, cloud_environment_id: str) -> TrinoResourcePreset:
        if not isinstance(by_id, str) or not by_id:
            raise DataLensValidationError("by_id must be a non-empty string")
        if not isinstance(cloud_environment_id, str) or not cloud_environment_id:
            raise DataLensValidationError("cloud_environment_id must be a non-empty string")
        return self._trino_cluster_operations.get_trino_resource_preset(
            by_id, cloud_environment_id=cloud_environment_id
        )

    def lakehouse_job(
        self,
        *,
        by_id: str,
        timeout: float = DEFAULT_JOB_READ_TIMEOUT,
    ) -> LakehouseJob:
        """Get a Job by the public ID returned by creation."""
        operations = _require_job_operations(self._lakehouse_job_operations)
        return operations.get_lakehouse_job(by_id, timeout=timeout)

    def lakehouse_operation(self, *, by_id: str) -> LakehouseOperation:
        if not isinstance(by_id, str) or not by_id:
            raise DataLensValidationError("by_id must be a non-empty string")
        return self._lakehouse_operation_operations.get_lakehouse_operation(by_id)

    def sql_query(
        self,
        *,
        by_id: str,
        rev_id: str | None = None,
        include_favorite: bool | None = None,
        include_permissions: bool | None = None,
    ) -> SqlQuery:
        if not isinstance(by_id, str) or not by_id:
            raise DataLensValidationError("by_id must be a non-empty string")
        return self._sql_query_operations.get_sql_query(
            by_id,
            rev_id=rev_id,
            include_favorite=include_favorite,
            include_permissions=include_permissions,
        )


class ListNamespace:
    pass


class YCListNamespace(ListNamespace):
    def __init__(
        self,
        *,
        lakehouse_job_operations: LakehouseJobOperations | None = None,
        spark_cluster_operations: SparkClusterOperations,
        spark_application_operations: SparkApplicationOperations,
        trino_cluster_operations: TrinoClusterOperations,
        rest_catalog_operations: RestCatalogOperations,
        cloud_environment_operations: CloudEnvironmentOperations,
        cloud_environment_storage_operations: CloudEnvironmentStorageOperations,
    ) -> None:
        self._lakehouse_job_operations = lakehouse_job_operations
        self._spark_cluster_operations = spark_cluster_operations
        self._spark_application_operations = spark_application_operations
        self._trino_cluster_operations = trino_cluster_operations
        self._rest_catalog_operations = rest_catalog_operations
        self._cloud_environment_operations = cloud_environment_operations
        self._cloud_environment_storage_operations = cloud_environment_storage_operations

    def lakehouse_jobs(
        self,
        *,
        collection: EntryLocation | str,
        page_size: int = 10,
        page_token: str | None = None,
        timeout: float = DEFAULT_JOB_READ_TIMEOUT,
    ) -> Pager[LakehouseJob]:
        """Iterate Jobs in a collection with a separate timeout for each page."""
        operations = _require_job_operations(self._lakehouse_job_operations)
        return operations.list_lakehouse_jobs(
            LakehouseJobListOptions.create(
                collection=collection, page_size=page_size, page_token=page_token, timeout=timeout
            )
        )

    def bucket_objects(
        self,
        cloud_environment_id: str,
        prefix: str | None = None,
        page_size: int = 1000,
        page_token: str | None = None,
    ) -> Pager[str]:
        return self._cloud_environment_storage_operations.list_bucket_objects(
            cloud_environment_id, prefix, page_size, page_token
        )

    def cloud_environments(
        self,
        *,
        filters: Sequence[str] = (),
        include_permissions: bool | None = None,
        page_size: int = 100,
        page_token: str | None = None,
    ) -> Pager[CloudEnvironment]:
        return self._cloud_environment_operations.list_cloud_environments(
            CloudEnvironmentListOptions.create(
                filters=filters,
                include_permissions=include_permissions,
                page_size=page_size,
                page_token=page_token,
            )
        )

    def spark_clusters(
        self,
        *,
        collection: EntryLocation | str | None = None,
        filters: Sequence[str] = (),
        page_size: int = 100,
        page_token: str | None = None,
    ) -> Pager[SparkCluster]:
        return self._spark_cluster_operations.list_spark_clusters(
            SparkClusterListOptions.create(
                installation="yacloud",
                collection=collection,
                filters=filters,
                page_size=page_size,
                page_token=page_token,
            )
        )

    def spark_applications(
        self,
        *,
        cluster: SparkCluster | str,
        filters: Sequence[str] = (),
        page_size: int = 100,
        page_token: str | None = None,
    ) -> Pager[SparkApplication]:
        return self._spark_application_operations.list_spark_applications(
            SparkApplicationListOptions.create(
                installation="yacloud",
                cluster=cluster,
                filters=filters,
                page_size=page_size,
                page_token=page_token,
            )
        )

    def spark_application_log(
        self,
        *,
        cluster: SparkCluster | str,
        application: SparkApplication | str,
        page_size: int | None = None,
        page_token: str | None = None,
    ) -> SparkApplicationLogPager:
        return self._spark_application_operations.list_spark_application_log(
            SparkApplicationLogOptions.create(
                installation="yacloud",
                cluster=cluster,
                application=application,
                page_size=page_size,
                page_token=page_token,
            )
        )

    def spark_resource_presets(
        self,
        *,
        cloud_environment_id: str,
        page_size: int = 100,
        page_token: str | None = None,
    ) -> Pager[SparkResourcePreset]:
        return self._spark_cluster_operations.list_spark_resource_presets(
            SparkResourcePresetListOptions.create(
                cloud_environment_id=cloud_environment_id,
                page_size=page_size,
                page_token=page_token,
            )
        )

    def trino_clusters(
        self,
        *,
        catalog: RestCatalog | str | None = None,
        collection: EntryLocation | str | None = None,
        filters: Sequence[str] = (),
        page_size: int = 100,
        page_token: str | None = None,
    ) -> Pager[TrinoCluster]:
        options = TrinoClusterListOptions.create(
            installation="yacloud",
            catalog=catalog,
            collection=collection,
            filters=filters,
            page_size=page_size,
            page_token=page_token,
        )
        return self._trino_cluster_operations.list_trino_clusters(options)

    def trino_resource_presets(
        self,
        *,
        cloud_environment_id: str,
        page_size: int = 100,
        page_token: str | None = None,
    ) -> Pager[TrinoResourcePreset]:
        options = TrinoResourcePresetListOptions.create(
            cloud_environment_id=cloud_environment_id,
            page_size=page_size,
            page_token=page_token,
        )
        return self._trino_cluster_operations.list_trino_resource_presets(options)

    def rest_catalogs(
        self,
        *,
        cloud_environment_id: str | None = None,
        filters: Sequence[str] = (),
        include_permissions: bool | None = None,
        sort_by: RestCatalogSortField | None = None,
        order: SortDirection = "asc",
        page_size: int = 100,
        page_token: str | None = None,
    ) -> Pager[RestCatalog]:
        return self._rest_catalog_operations.list_rest_catalogs(
            RestCatalogListOptions.create(
                cloud_environment_id=cloud_environment_id,
                filters=filters,
                include_permissions=include_permissions,
                sort_by=sort_by,
                order=order,
                page_size=page_size,
                page_token=page_token,
            )
        )


class NavigationNamespace:
    def __init__(self, operations: NavigationOperations) -> None:
        self._operations = operations

    def get_entries(
        self,
        *,
        ids: Sequence[str] = (),
        created_by: Sequence[str] = (),
        name: str | None = None,
        exclude_locked: bool | None = None,
        ignore_shared_entries: bool | None = None,
        ignore_workbook_entries: bool | None = None,
        include_data: bool | None = None,
        include_links: bool | None = None,
        include_permissions_info: bool | None = None,
        order_by: EntryOrderField | None = None,
        order_direction: SortDirection = "asc",
        page_size: int = 100,
        scope: EntryScope | None = None,
        type: str | None = None,
    ) -> Pager[EntrySummary]:
        return self._operations.get_entries(
            GetEntriesOptions.create(
                ids=ids,
                created_by=created_by,
                name=name,
                exclude_locked=exclude_locked,
                ignore_shared_entries=ignore_shared_entries,
                ignore_workbook_entries=ignore_workbook_entries,
                include_data=include_data,
                include_links=include_links,
                include_permissions_info=include_permissions_info,
                order_by=order_by,
                order_direction=order_direction,
                page_size=page_size,
                scope=scope,
                type=type,
            )
        )


class LicensesNamespace:
    def __init__(self, operations: LicenseOperations) -> None:
        self._operations = operations

    def assign(self, *, user_ids: Sequence[str]) -> tuple[License, ...]:
        ids = tuple(user_ids)
        if not 1 <= len(ids) <= 1000:
            raise DataLensValidationError("user_ids must contain between 1 and 1000 items")
        return self._operations.assign_licenses(ids)

    def list(
        self,
        *,
        user_ids: Sequence[str] = (),
        status: LicenseStatus | None = None,
        sort_by: LicenseSortField | None = None,
        order: SortDirection = "asc",
        page_size: int = 100,
    ) -> Pager[License]:
        return self._operations.list_licenses(
            LicenseListOptions.create(
                user_ids=user_ids,
                status=status,
                sort_by=sort_by,
                order=order,
                page_size=page_size,
            )
        )

    def get_limit(self) -> LicenseLimits:
        return self._operations.get_license_limits()

    def set_limit(self, *, value: int) -> LicenseLimits:
        if not 1 <= value <= 10000:
            raise DataLensValidationError("value must be between 1 and 10000")
        return self._operations.set_license_limit(value)


@dataclass(frozen=True, slots=True)
class _ActionNamespaceDependencies:
    installation: str
    chart_operations: ChartOperations
    collection_operations: CollectionOperations
    connection_operations: ConnectionOperations
    dashboard_operations: DashboardOperations
    dataset_operations: DatasetOperations
    folder_operations: FolderOperations
    html_page_operations: HtmlPageOperations
    workbook_operations: WorkbookOperations
    connection_factory: object
    source_factory_cls: SourceFactoryConstructor[SourceBuilder]
    wizard_chart_factory: WizardChartCreateFactory
    editor_chart_factory: object
    ql_chart_factory: QLChartCreateFactory


class DataLensClientBase:
    INSTALLATION = ""
    GENERATED_PACKAGE = "datalens_sdk._generated"
    SDK_DISTRIBUTION = "datalens-sdk"
    DEFAULT_BASE_URL = ""
    DEFAULT_UI_BASE_URL = ""
    KNOWN_NAMESPACE_OWNERS: ClassVar[dict[str, list[str]]] = {}
    create: CreateNamespace[object, SourceBuilder, object]
    data: DataNamespace
    get: GetNamespace
    list: ListNamespace
    navigation: NavigationNamespace
    permissions: PermissionsNamespace
    raw: RawNamespace
    shared_entries: SharedEntriesService

    @classmethod
    def _get_default_auth_provider(cls) -> AuthProviderProtocol:
        return NoAuthProvider()

    def __init__(
        self,
        *,
        auth: AuthProviderProtocol | None = _DEFAULT_AUTH_PROVIDER,
        base_url: str | None = None,
        transport: httpx.BaseTransport | None = None,
        event_hooks: HTTPEventHooks | None = None,
        http_client: HTTPClientProtocol | None = None,
        ui_base_url: str | None = None,
    ) -> None:
        if not self.INSTALLATION:
            raise TypeError("INSTALLATION must be defined by subclasses")
        self._installations = _load_installations(self.GENERATED_PACKAGE)
        self._installation_info = self._installations[self.INSTALLATION]
        if http_client is not None:
            if auth is not _DEFAULT_AUTH_PROVIDER or any(
                value is not None for value in (base_url, transport, event_hooks)
            ):
                raise DataLensConfigurationError(
                    "http_client cannot be combined with auth, base_url, transport, or event_hooks"
                )
            self._http = http_client
            self._owns_http_client = False
        else:
            resolved_base_url = base_url or self.DEFAULT_BASE_URL
            if not resolved_base_url:
                raise DataLensConfigurationError(f"{type(self).__name__} requires base_url.")
            if auth is _DEFAULT_AUTH_PROVIDER:
                auth_provider = self._get_default_auth_provider()
            elif auth is None:
                auth_provider = NoAuthProvider()
            else:
                auth_provider = auth
            if self.INSTALLATION == "enterprise" and isinstance(
                auth_provider, EnterpriseServiceAccountCredentialsAuthProvider
            ):
                auth_provider.set_base_url(resolved_base_url)
            self._http = DataLensHTTPClient(
                installation=self.INSTALLATION,
                sdk_version=_distribution_version(self.SDK_DISTRIBUTION),
                base_url=resolved_base_url,
                auth=_AuthProviderHTTPXAuth(auth_provider),
                transport=transport,
                event_hooks=event_hooks,
            )
            self._owns_http_client = True
        dto_module = import_module(f"{self.GENERATED_PACKAGE}.dto")
        entries_api = EntriesAPI(self._http)
        entries_service = EntriesService(
            api=entries_api,
            dto_module=cast(EntriesDtoModule, dto_module),
        )
        collection_api = CollectionAPI(self._http)
        workbook_api = WorkbookAPI(self._http)
        self._navigation_service = NavigationService(
            entries_api=entries_api,
            entries_service=entries_service,
            collection_api=collection_api,
            workbook_api=workbook_api,
            dto_module=cast(EntriesDtoModule, dto_module),
        )
        self._collection_service = CollectionService(
            installation=self.INSTALLATION,
            api=collection_api,
            navigation_operations=self._navigation_service,
            dto_module=cast(CollectionDtoModule, dto_module),
        )
        self._connection_service = ConnectionService(
            installation=self.INSTALLATION,
            api=ConnectionAPI(self._http),
            entries_service=entries_service,
            navigation_operations=self._navigation_service,
            dto_module=cast(ConnectionDtoModule, dto_module),
        )
        self._data_service = DataService(
            api=DataAPI(self._http),
            dto_module=cast(DataDtoModule, dto_module),
        )
        self._dataset_service = DatasetService(
            installation=self.INSTALLATION,
            api=DatasetAPI(self._http),
            data_operations=self._data_service,
            entries_service=entries_service,
            navigation_operations=self._navigation_service,
            dto_module=cast(DatasetDtoModule, dto_module),
        )
        screenshot_service = ScreenshotService(
            api=ScreenshotAPI(self._http),
            dto_module=cast(ScreenshotDtoModule, dto_module),
        )
        self._chart_service = ChartService(
            installation=self.INSTALLATION,
            api=ChartAPI(self._http),
            entries_service=entries_service,
            navigation_operations=self._navigation_service,
            screenshot_operations=screenshot_service,
            data_operations=self._data_service,
            dto_module=cast(WizardChartDtoModule, dto_module),
        )
        dashboard_bundle_exporter = DashboardBundleExporter(
            navigation_operations=self._navigation_service,
            chart_operations=self._chart_service,
            dataset_operations=self._dataset_service,
            editor_wire_types=editor_read_wire_types(
                self.INSTALLATION,
                cast(EditorChartDtoModule, dto_module),
            ),
        )
        self._dashboard_service = DashboardService(
            installation=self.INSTALLATION,
            api=DashboardAPI(self._http),
            entries_service=entries_service,
            navigation_operations=self._navigation_service,
            bundle_exporter=dashboard_bundle_exporter,
            screenshot_operations=screenshot_service,
            chart_operations=self._chart_service,
            dataset_operations=self._dataset_service,
            ui_base_url=(ui_base_url or self.DEFAULT_UI_BASE_URL).rstrip("/") or None,
            dto_module=cast(DashboardDtoModule, dto_module),
        )
        self._folder_service = FolderService(
            installation=self.INSTALLATION,
            api=FolderAPI(self._http),
            entries_service=entries_service,
            navigation_operations=self._navigation_service,
            dto_module=cast(FolderDtoModule, dto_module),
        )
        self._html_page_service = HtmlPageService(
            installation=self.INSTALLATION,
            api=HtmlPageAPI(self._http),
            entries_service=entries_service,
            navigation_operations=self._navigation_service,
            dto_module=cast(HtmlPageDtoModule, dto_module),
        )
        self._workbook_service = WorkbookService(
            installation=self.INSTALLATION,
            api=workbook_api,
            navigation_operations=self._navigation_service,
            dto_module=cast(WorkbookDtoModule, dto_module),
        )

        connection_module = import_module(f"{self.GENERATED_PACKAGE}.builders.{self.INSTALLATION}")
        source_module = import_module(f"{self.GENERATED_PACKAGE}.builders.dataset_sources")
        charts_module = import_module(f"{self.GENERATED_PACKAGE}.builders.charts")
        connection_factory = cast(object, connection_module.ConnectionCreateFactory(self._connection_service))
        source_factory_cls = cast(
            SourceFactoryConstructor[SourceBuilder],
            getattr(source_module, _class_name(self.INSTALLATION, "SourceCreateFactory")),
        )
        wizard_chart_factory = cast(
            "WizardChartCreateFactory", charts_module.WizardChartCreateFactory(self._chart_service)
        )
        editor_chart_factory = cast(
            object,
            getattr(charts_module, _class_name(self.INSTALLATION, "EditorChartCreateFactory"))(self._chart_service),
        )
        ql_chart_factory = cast("QLChartCreateFactory", charts_module.QLChartCreateFactory(self._chart_service))
        deps = _ActionNamespaceDependencies(
            installation=self.INSTALLATION,
            chart_operations=self._chart_service,
            collection_operations=self._collection_service,
            connection_operations=self._connection_service,
            dashboard_operations=self._dashboard_service,
            dataset_operations=self._dataset_service,
            folder_operations=self._folder_service,
            html_page_operations=self._html_page_service,
            workbook_operations=self._workbook_service,
            connection_factory=connection_factory,
            source_factory_cls=source_factory_cls,
            wizard_chart_factory=wizard_chart_factory,
            editor_chart_factory=editor_chart_factory,
            ql_chart_factory=ql_chart_factory,
        )
        self.create, self.get, self.list = self._build_action_namespaces(deps, dto_module)
        self.raw = RawNamespace(
            installation=self.INSTALLATION,
            connection_operations=self._connection_service,
            dataset_operations=self._dataset_service,
            dashboard_operations=self._dashboard_service,
            chart_operations=self._chart_service,
        )
        self.data = DataNamespace(self._data_service)
        self.navigation = NavigationNamespace(self._navigation_service)
        if "permissions" in self._installation_info["namespaces"]:
            self.permissions = PermissionsNamespace(
                entries_service,
                PermissionsService(api=PermissionsAPI(self._http), dto_module=cast(PermissionsDtoModule, dto_module)),
            )
        if "shared_entries" in self._installation_info["namespaces"]:
            self.shared_entries = SharedEntriesService(
                api=SharedBindingAPI(self._http), dto_module=cast(SharedEntriesDtoModule, dto_module)
            )
        if "licenses" in self._installation_info["namespaces"]:
            self._license_service = LicenseService(
                api=LicenseAPI(self._http),
                dto_module=cast(LicenseDtoModule, dto_module),
            )
            self.licenses = LicensesNamespace(self._license_service)

    def _build_action_namespaces(
        self,
        deps: _ActionNamespaceDependencies,
        dto_module: ModuleType,
    ) -> tuple[CreateNamespace[object, SourceBuilder, object], GetNamespace, ListNamespace]:
        return (
            CreateNamespace(
                installation=deps.installation,
                chart_operations=deps.chart_operations,
                collection_operations=deps.collection_operations,
                connection_operations=deps.connection_operations,
                dashboard_operations=deps.dashboard_operations,
                dataset_operations=deps.dataset_operations,
                folder_operations=deps.folder_operations,
                html_page_operations=deps.html_page_operations,
                workbook_operations=deps.workbook_operations,
                connection_factory=deps.connection_factory,
                source_factory_cls=deps.source_factory_cls,
                wizard_chart_factory=deps.wizard_chart_factory,
                editor_chart_factory=deps.editor_chart_factory,
                ql_chart_factory=deps.ql_chart_factory,
            ),
            GetNamespace(
                chart_operations=deps.chart_operations,
                collection_operations=deps.collection_operations,
                connection_operations=deps.connection_operations,
                dashboard_operations=deps.dashboard_operations,
                dataset_operations=deps.dataset_operations,
                folder_operations=deps.folder_operations,
                html_page_operations=deps.html_page_operations,
                workbook_operations=deps.workbook_operations,
            ),
            ListNamespace(),
        )

    @property
    def capabilities(self) -> InstallationInfo:
        return self._installation_info

    def close(self) -> None:
        if self._owns_http_client:
            cast(DataLensHTTPClient, self._http).close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: object | None,
    ) -> None:
        self.close()

    # -- typed port accessors (epic D4) ---------------------------------------
    #
    # Public seams for recipes (validate_dashboard_refs, copy, decompile):
    # cross-entity helpers depend on these operation Protocols instead of the
    # concrete client or private service attributes.

    @property
    def dashboard_ops(self) -> DashboardOperations:
        return self._dashboard_service

    @property
    def chart_ops(self) -> ChartOperations:
        return self._chart_service

    @property
    def dataset_ops(self) -> DatasetOperations:
        return self._dataset_service

    def domain_connection(self, *, id: str, type: str, name: str | None = None) -> Connection:
        return Connection(
            id=id,
            type=type,
            name=name,
            installation=self.INSTALLATION,
            raw={"name": name} if name is not None else {},
            _operations=self._connection_service,
        )

    def __getattr__(self, name: str) -> object:
        owners = [
            installation
            for installation, info in sorted(self._installations.items())
            if name in info.get("namespaces", [])
        ]
        owners.extend(owner for owner in self.KNOWN_NAMESPACE_OWNERS.get(name, []) if owner not in owners)
        if owners:
            raise NotSupportedError(
                f"Namespace {name!r} is not available on installation {self.INSTALLATION!r}. Available on: {owners}"
            )
        raise AttributeError(name)


class DataLensClientYC(DataLensClientBase):
    INSTALLATION = "yacloud"
    DEFAULT_BASE_URL = "https://api.datalens.tech"
    DEFAULT_UI_BASE_URL = "https://datalens.ru"

    @classmethod
    def _get_default_auth_provider(cls) -> AuthProviderProtocol:
        return YCIAMAuthProvider()

    def _build_action_namespaces(
        self,
        deps: _ActionNamespaceDependencies,
        dto_module: ModuleType,
    ) -> tuple[YCCreateNamespace[object, SourceBuilder, object], YCGetNamespace, YCListNamespace]:
        sql_query_service = SqlQueryService(
            installation=self.INSTALLATION,
            api=SqlQueryAPI(self._http),
            navigation_operations=self._navigation_service,
            dto_module=cast(SqlQueryDtoModule, dto_module),
        )
        lakehouse_operation_service = LakehouseOperationService(
            api=LakehouseOperationAPI(self._http),
            dto_module=cast(LakehouseOperationDtoModule, dto_module),
        )
        lakehouse_job_service = LakehouseJobService(
            api=LakehouseJobAPI(self._http),
            lakehouse_operations=lakehouse_operation_service,
            dto_module=cast(LakehouseOperationDtoModule, dto_module),
        )
        trino_cluster_service = TrinoClusterService(
            installation=self.INSTALLATION,
            api=TrinoClusterAPI(self._http),
            lakehouse_operations=lakehouse_operation_service,
            dto_module=cast(TrinoClusterDtoModule, dto_module),
        )
        spark_cluster_service = SparkClusterService(
            installation=self.INSTALLATION,
            api=SparkClusterAPI(self._http),
            lakehouse_operations=lakehouse_operation_service,
            dto_module=cast(SparkClusterDtoModule, dto_module),
        )
        spark_application_service = SparkApplicationService(
            installation=self.INSTALLATION,
            api=SparkApplicationAPI(self._http),
            lakehouse_operations=lakehouse_operation_service,
            dto_module=cast(SparkApplicationDtoModule, dto_module),
        )
        rest_catalog_service = RestCatalogService(
            installation=self.INSTALLATION,
            api=RestCatalogAPI(self._http),
            lakehouse_operations=lakehouse_operation_service,
            dto_module=cast(RestCatalogDtoModule, dto_module),
        )
        cloud_environment_service = CloudEnvironmentService(
            installation=self.INSTALLATION,
            api=CloudEnvironmentAPI(self._http),
            lakehouse_operations=lakehouse_operation_service,
            dto_module=cast(CloudEnvironmentDtoModule, dto_module),
        )
        cloud_environment_storage_service = CloudEnvironmentStorageService(
            api=CloudEnvironmentStorageAPI(self._http),
            dto_module=cast(CloudEnvironmentStorageDtoModule, dto_module),
        )
        return (
            YCCreateNamespace(
                lakehouse_job_operations=lakehouse_job_service,
                rest_catalog_operations=rest_catalog_service,
                sql_query_operations=sql_query_service,
                trino_cluster_operations=trino_cluster_service,
                spark_cluster_operations=spark_cluster_service,
                spark_application_operations=spark_application_service,
                cloud_environment_operations=cloud_environment_service,
                cloud_environment_storage_operations=cloud_environment_storage_service,
                installation=deps.installation,
                chart_operations=deps.chart_operations,
                collection_operations=deps.collection_operations,
                connection_operations=deps.connection_operations,
                dashboard_operations=deps.dashboard_operations,
                dataset_operations=deps.dataset_operations,
                folder_operations=deps.folder_operations,
                html_page_operations=deps.html_page_operations,
                workbook_operations=deps.workbook_operations,
                connection_factory=deps.connection_factory,
                source_factory_cls=deps.source_factory_cls,
                wizard_chart_factory=deps.wizard_chart_factory,
                editor_chart_factory=deps.editor_chart_factory,
                ql_chart_factory=deps.ql_chart_factory,
            ),
            YCGetNamespace(
                lakehouse_job_operations=lakehouse_job_service,
                sql_query_operations=sql_query_service,
                lakehouse_operation_operations=lakehouse_operation_service,
                spark_cluster_operations=spark_cluster_service,
                spark_application_operations=spark_application_service,
                trino_cluster_operations=trino_cluster_service,
                cloud_environment_operations=cloud_environment_service,
                cloud_environment_storage_operations=cloud_environment_storage_service,
                chart_operations=deps.chart_operations,
                collection_operations=deps.collection_operations,
                connection_operations=deps.connection_operations,
                dashboard_operations=deps.dashboard_operations,
                dataset_operations=deps.dataset_operations,
                folder_operations=deps.folder_operations,
                html_page_operations=deps.html_page_operations,
                workbook_operations=deps.workbook_operations,
            ),
            YCListNamespace(
                lakehouse_job_operations=lakehouse_job_service,
                spark_cluster_operations=spark_cluster_service,
                spark_application_operations=spark_application_service,
                trino_cluster_operations=trino_cluster_service,
                rest_catalog_operations=rest_catalog_service,
                cloud_environment_operations=cloud_environment_service,
                cloud_environment_storage_operations=cloud_environment_storage_service,
            ),
        )

    if TYPE_CHECKING:
        create: YCCreateNamespace[
            YacloudConnectionCreateFactory, YacloudSourceCreateFactory, YacloudEditorChartCreateFactory
        ]
        get: YCGetNamespace
        list: YCListNamespace
        licenses: LicensesNamespace


class DataLensClientEnterprise(DataLensClientBase):
    INSTALLATION = "enterprise"
    DEFAULT_BASE_URL = ""
    if TYPE_CHECKING:
        create: CreateNamespace[
            EnterpriseConnectionCreateFactory,
            EnterpriseSourceCreateFactory,
            EnterpriseEditorChartCreateFactory,
        ]
