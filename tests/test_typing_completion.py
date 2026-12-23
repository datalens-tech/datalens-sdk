from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, cast, get_args, get_type_hints

import httpx
from typing_extensions import assert_type

import datalens_sdk as sdk
from datalens_sdk import (
    CacheInvalidationSource,
    CloudEnvironment,
    CloudEnvironmentCreate,
    CloudEnvironmentStatus,
    CloudEnvironmentStorageSettings,
    CloudEnvironmentUpdate,
    Collection,
    CollectionCreate,
    CollectionSummary,
    CollectionUpdate,
    Dashboard,
    DashboardTabView,
    DataLensClientEnterprise,
    DataLensClientYC,
    DataLensOperationTimeoutError,
    Dataset,
    DatasetData,
    DatasetDataFilter,
    DatasetDataParameter,
    DatasetDataSort,
    DatasetField,
    DatasetUpdate,
    DirectoryPager,
    EditorChart,
    EntityScreenshot,
    EntryLocation,
    EntryPermissionsCopyResult,
    EntryRelation,
    EntrySummary,
    FieldLike,
    FieldsProxy,
    Folder,
    FolderCreate,
    FolderUpdate,
    HtmlPage,
    HtmlPageCreate,
    HtmlPageUpdate,
    JsonValue,
    LakehouseOperation,
    LakehouseOperationError,
    LakehouseTimestamp,
    License,
    Page,
    Pager,
    QLChart,
    QLChartUpdate,
    QLColumn,
    RawConnectionCreate,
    RawConnectionReplace,
    RawDashboardCreate,
    RawDashboardReplace,
    RawEditorChartCreate,
    RawEditorChartReplace,
    RawQLChartCreate,
    RawQLChartReplace,
    RawWizardChartCreate,
    RawWizardChartReplace,
    RestCatalogCreate,
    ScreenshotParams,
    ScreenshotTheme,
    SparkApplication,
    SparkApplicationCatalogRef,
    SparkApplicationConnectSpec,
    SparkApplicationCreate,
    SparkApplicationLogPage,
    SparkApplicationLogPager,
    SparkApplicationPySparkSpec,
    SparkApplicationSparkSpec,
    SparkApplicationStatus,
    SparkAutoScalePolicy,
    SparkCluster,
    SparkClusterConfig,
    SparkClusterCreate,
    SparkClusterDependencies,
    SparkClusterHealth,
    SparkClusterStatus,
    SparkFixedScalePolicy,
    SparkLoggingConfig,
    SparkResourcePoolConfig,
    SparkResourcePoolsConfig,
    SparkResourcePreset,
    SparkScalePolicy,
    SqlQuery,
    SqlQueryCell,
    SqlQueryCreate,
    SqlQueryInterval,
    SqlQueryParameter,
    SqlQueryParameterType,
    SqlQueryPermissions,
    SqlQueryRun,
    SqlQueryRunColumn,
    SqlQueryRunStatus,
    SqlQueryRunValue,
    SqlQueryScalar,
    SqlQueryStatementError,
    SqlQueryStatementPosition,
    SqlQueryStatementResult,
    SqlQueryStatementSuccess,
    SqlQueryUpdate,
    TrinoCluster,
    TrinoClusterCreate,
    TrinoResourcePreset,
    UILanguage,
    UITheme,
    WizardAggregatedMeasure,
    WizardChart,
    WizardChartUpdate,
    WizardFieldLike,
    WizardFieldRef,
    WizardHierarchy,
    WizardLocalField,
    Workbook,
    WorkbookCreate,
    WorkbookSummary,
    WorkbookUpdate,
)
from datalens_sdk._generated.builders.charts import (
    DonutWizardChartCreate,
    EnterpriseEditorChartCreateFactory,
    LineWizardChartCreate,
    PieWizardChartCreate,
    WizardChartCreateFactory,
    YacloudAdvancedChartNodeNodeCreate,
    YacloudEditorChartCreateFactory,
)
from datalens_sdk._generated.builders.dataset_sources import (
    EnterpriseSourceCreateFactory,
    YacloudSourceCreateFactory,
)
from datalens_sdk._generated.builders.enterprise import (
    ClickhouseConnectionCreate as EnterpriseClickhouseConnectionCreate,
)
from datalens_sdk._generated.builders.enterprise import (
    ConnectionCreateFactory as EnterpriseConnectionCreateFactory,
)
from datalens_sdk._generated.builders.yacloud import (
    ClickhouseConnectionCreate as YacloudClickhouseConnectionCreate,
)
from datalens_sdk._generated.builders.yacloud import (
    ConnectionCreateFactory as YacloudConnectionCreateFactory,
)
from datalens_sdk._generated.builders.yacloud import (
    PostgresConnectionCreate,
    TrinoConnectionCreate,
    YdbConnectionCreate,
)
from datalens_sdk.client import (
    CreateNamespace,
    DashboardCreateFactory,
    DataLensClientBase,
    DataNamespace,
    DatasetCreateFactory,
    GetNamespace,
    LicensesNamespace,
    ListNamespace,
    NavigationNamespace,
    YCCreateNamespace,
    YCGetNamespace,
    YCListNamespace,
)
from datalens_sdk.domain import (
    Connection,
    DashboardCreate,
    DashboardTab,
    DashboardUpdate,
    DatasetCreate,
    EntryRevision,
    RawDatasetCreate,
    RawDatasetReplace,
    SourceCreate,
)
from datalens_sdk.domain.chart_types import DiscretePaletteId, GradientPaletteId, PaletteId
from datalens_sdk.domain.dataset import SourceBuilder
from datalens_sdk.domain.fields import FieldRef
from datalens_sdk.domain.rest_catalog import (
    RestCatalog,
    RestCatalogBucket,
    RestCatalogBucketDetails,
    RestCatalogBucketSettings,
    RestCatalogListOptions,
    RestCatalogSortField,
)
from datalens_sdk.raw import (
    RawConnectionCreateFactory,
    RawConnectionReplaceFactory,
    RawCreateNamespace,
    RawDashboardCreateFactory,
    RawDashboardReplaceFactory,
    RawDatasetCreateFactory,
    RawDatasetReplaceFactory,
    RawEditorChartCreateFactory,
    RawEditorChartReplaceFactory,
    RawNamespace,
    RawQLChartCreateFactory,
    RawQLChartReplaceFactory,
    RawReplaceNamespace,
    RawWizardChartCreateFactory,
    RawWizardChartReplaceFactory,
)


class YaTeamStyleClient(DataLensClientBase):
    INSTALLATION = "yateam"


def test_trino_lifecycle_surface_is_yc_only_for_static_tools() -> None:
    client = DataLensClientYC(auth=None, transport=_transport())
    if TYPE_CHECKING:
        yateam = cast(YaTeamStyleClient, client)
        enterprise = cast(DataLensClientEnterprise, client)
        assert_type(yateam.create, CreateNamespace[object, SourceBuilder, object])
        assert_type(
            enterprise.create,
            CreateNamespace[
                EnterpriseConnectionCreateFactory,
                EnterpriseSourceCreateFactory,
                EnterpriseEditorChartCreateFactory,
            ],
        )
        builder = client.create.trino_cluster(
            name="analytics-trino",
            location=EntryLocation.collection("collection-1"),
            cloud_environment_id="env-1",
        )
        assert_type(builder, TrinoClusterCreate)
        assert_type(builder.worker(resource_preset="preset-1", min_count=1, max_count=8), TrinoClusterCreate)
        assert_type(builder.description(""), TrinoClusterCreate)
        assert_type(builder.labels({}), TrinoClusterCreate)
        assert_type(builder.trino_version("476"), TrinoClusterCreate)
        catalog = cast(RestCatalog, object())
        assert_type(builder.catalogs([catalog, "catalog-2"]), TrinoClusterCreate)
        assert_type(builder.build(), LakehouseOperation)
        cluster = client.get.trino_cluster(by_id="trino-1")
        assert_type(cluster.start(), LakehouseOperation)
        assert_type(cluster.stop(), LakehouseOperation)
        assert_type(cluster.delete(), LakehouseOperation)
        assert_type(cluster.attach_catalog(catalog), LakehouseOperation)
        assert_type(cluster.detach_catalog("catalog-2"), LakehouseOperation)


def test_trino_read_actions_have_yc_only_static_types() -> None:
    client = DataLensClientYC(auth=None, transport=_transport())
    assert_type(client.get, YCGetNamespace)
    assert_type(client.list, YCListNamespace)
    assert get_type_hints(YaTeamStyleClient)["get"] is GetNamespace
    assert get_type_hints(YaTeamStyleClient)["list"] is ListNamespace
    assert get_type_hints(DataLensClientEnterprise)["get"] is GetNamespace
    assert get_type_hints(DataLensClientEnterprise)["list"] is ListNamespace
    if TYPE_CHECKING:
        yateam = cast(YaTeamStyleClient, client)
        enterprise = cast(DataLensClientEnterprise, client)
        assert_type(yateam.get, GetNamespace)
        assert_type(yateam.list, ListNamespace)
        assert_type(enterprise.get, GetNamespace)
        assert_type(enterprise.list, ListNamespace)
        cluster = client.get.trino_cluster(by_id="cluster-1")
        preset = client.get.trino_resource_preset(by_id="preset-1", cloud_environment_id="env-1")
        assert_type(cluster, TrinoCluster)
        assert_type(cluster.refresh(), TrinoCluster)
        assert_type(preset, TrinoResourcePreset)
        clusters = client.list.trino_clusters(collection=EntryLocation.collection("collection-1"))
        catalog_clusters = client.list.trino_clusters(catalog=cast(RestCatalog, object()))
        presets = client.list.trino_resource_presets(cloud_environment_id="env-1")
        assert_type(clusters, Pager[TrinoCluster])
        assert_type(catalog_clusters, Pager[TrinoCluster])
        assert_type(presets, Pager[TrinoResourcePreset])
        cluster_page = next(clusters.pages())
        preset_page = next(presets.pages())
        assert_type(cluster_page, Page[TrinoCluster])
        assert_type(preset_page, Page[TrinoResourcePreset])
        assert_type(cluster_page.items, tuple[TrinoCluster, ...])
        assert_type(preset_page.items, tuple[TrinoResourcePreset, ...])


def _check_context_manager_client_types(yacloud: DataLensClientYC, enterprise: DataLensClientEnterprise) -> None:
    with yacloud as yc_client:
        assert_type(yc_client, DataLensClientYC)
    with enterprise as enterprise_client:
        assert_type(enterprise_client, DataLensClientEnterprise)


def _check_recursive_relation_types(
    chart: sdk.Chart, connection: Connection, dashboard: Dashboard, dataset: Dataset
) -> None:
    assert_type(chart.get_relations(link_direction="from", max_depth="all"), Pager[EntryRelation])
    assert_type(connection.get_relations(link_direction="to", max_depth=3, scope="dash"), Pager[EntryRelation])
    assert_type(dashboard.get_relations(max_depth=2), Pager[EntryRelation])
    assert_type(dataset.get_relations(max_depth="all"), Pager[EntryRelation])


def _check_entry_mutation_return_types(
    *,
    collection: Collection,
    workbook: Workbook,
    folder: Folder,
    connection: Connection,
    dataset: Dataset,
    dashboard: Dashboard,
    wizard: WizardChart,
    editor: EditorChart,
    ql: QLChart,
) -> None:
    assert_type(collection.rename("Renamed"), Collection)
    assert_type(workbook.rename("Renamed"), Workbook)
    assert_type(folder.rename("Renamed"), Folder)
    assert_type(collection.move(EntryLocation.collection("parent")), Collection)
    assert_type(workbook.move(None), Workbook)
    assert_type(folder.move(EntryLocation.path("/Destination")), Folder)
    assert_type(connection.rename("Renamed"), Connection)
    assert_type(dataset.rename("Renamed"), Dataset)
    assert_type(dashboard.rename("Renamed"), Dashboard)
    assert_type(wizard.rename("Renamed"), WizardChart)
    assert_type(editor.rename("Renamed"), EditorChart)
    assert_type(ql.rename("Renamed"), QLChart)
    assert_type(connection.move(EntryLocation.path("/Destination")), Connection)
    assert_type(dataset.move(EntryLocation.path("/Destination")), Dataset)
    assert_type(dashboard.move(EntryLocation.path("/Destination")), Dashboard)
    assert_type(wizard.move(EntryLocation.path("/Destination")), WizardChart)
    assert_type(editor.move(EntryLocation.path("/Destination")), EditorChart)
    assert_type(ql.move(EntryLocation.path("/Destination")), QLChart)
    assert_type(
        ql.update.x([QLColumn("x")])
        .y(["y"])
        .y2(["y2"])
        .dimensions(["dimension"])
        .measures(["measure"])
        .points(["point"])
        .size(["size"])
        .flat_table_columns(["column"])
        .colors(["color"])
        .labels(["label"])
        .shapes(["shape"])
        .tooltips(["tooltip"])
        .description("Description"),
        QLChartUpdate,
    )


def _check_entry_revision_return_types(
    *,
    connection: Connection,
    dataset: Dataset,
    dashboard: Dashboard,
    wizard: WizardChart,
    editor: EditorChart,
    ql: QLChart,
) -> None:
    assert_type(connection.get_revisions(), Pager[EntryRevision])
    assert_type(dataset.get_revisions(), Pager[EntryRevision])
    assert_type(dashboard.get_revisions(page_size=10, page_token="opaque", rev_ids=["rev-1"]), Pager[EntryRevision])
    assert_type(wizard.get_revisions(), Pager[EntryRevision])
    assert_type(editor.get_revisions(), Pager[EntryRevision])
    assert_type(ql.get_revisions(), Pager[EntryRevision])
    page = next(dashboard.get_revisions().pages())
    assert_type(page, Page[EntryRevision])
    assert_type(page.items, tuple[EntryRevision, ...])
    assert_type(page.next_page_token, str | None)
    revision = next(iter(dashboard.get_revisions()))
    assert_type(revision, EntryRevision)
    assert_type(revision.rev_id, str)
    assert_type(revision.updated_at, str)
    assert_type(revision.updated_by, str)
    assert_type(revision.is_saved, bool)
    assert_type(revision.is_published, bool)


def _wizard_raw_snapshot() -> dict[str, JsonValue]:
    return {
        "entry": {
            "createdAt": "2026-01-01T00:00:00.000Z",
            "createdBy": "user-1",
            "version": 1,
            "entryId": "source",
            "hidden": False,
            "key": "/raw/source",
            "meta": {},
            "public": False,
            "publishedId": "revision-1",
            "revId": "revision-1",
            "savedId": "revision-1",
            "scope": "widget",
            "tenantId": "tenant-1",
            "type": "d3_wizard_node",
            "updatedAt": "2026-01-02T00:00:00.000Z",
            "updatedBy": "user-1",
            "data": {
                "sources": {"datasetsIds": []},
                "visualization": {"type": "line", "x": {"items": []}},
            },
            "workbookId": None,
        },
        "isFavorite": False,
        "permissions": {"admin": True, "edit": True, "execute": True, "read": True},
    }


def _check_raw_chart_return_types(
    *,
    client: DataLensClientYC,
    wizard: WizardChart,
    editor: EditorChart,
    ql: QLChart,
) -> None:
    wizard_create = client.raw.create.wizard_chart(
        response_snapshot=_wizard_raw_snapshot(),
        name="Wizard",
        location=EntryLocation.path("/raw"),
    )
    editor_create = client.raw.create.editor_chart(
        response_snapshot={"entry": {"entryId": "source", "type": "advanced-chart_node", "data": {}}},
        name="Editor",
        location=EntryLocation.path("/raw"),
    )
    ql_create = client.raw.create.ql_chart(
        response_snapshot={"entryId": "source", "type": "d3_ql_node", "data": {}},
        name="QL",
        location=EntryLocation.path("/raw"),
    )
    assert_type(wizard_create, RawWizardChartCreate)
    assert_type(editor_create, RawEditorChartCreate)
    assert_type(ql_create, RawQLChartCreate)
    assert_type(wizard_create.build(), WizardChart)
    assert_type(editor_create.build(), EditorChart)
    assert_type(ql_create.build(), QLChart)

    wizard_replace = client.raw.replace.wizard_chart(
        target=wizard,
        response_snapshot=_wizard_raw_snapshot(),
    )
    editor_replace = client.raw.replace.editor_chart(
        target=editor,
        response_snapshot={"entry": {"entryId": "source", "type": "advanced-chart_node", "data": {}}},
    )
    ql_replace = client.raw.replace.ql_chart(
        target=ql,
        response_snapshot={"entryId": "source", "type": "d3_ql_node", "data": {}},
    )
    assert_type(wizard_replace, RawWizardChartReplace)
    assert_type(editor_replace, RawEditorChartReplace)
    assert_type(ql_replace, RawQLChartReplace)
    assert_type(wizard_replace.mode("publish").execute(), WizardChart)
    assert_type(editor_replace.mode("publish").execute(), EditorChart)
    assert_type(ql_replace.mode("publish").execute(), QLChart)

    artifact = Path("/raw/chart-artifact")
    assert_type(client.raw.replace.wizard_chart.from_file(artifact, target=wizard), RawWizardChartReplace)
    assert_type(client.raw.replace.editor_chart.from_file(artifact, target=editor), RawEditorChartReplace)
    assert_type(client.raw.replace.ql_chart.from_file(artifact, target=ql), RawQLChartReplace)
    assert_type(editor.to_file(artifact, split_tabs=True), Path)


def _check_raw_namespace_return_types(
    *,
    client: DataLensClientYC,
    connection: Connection,
    dataset: Dataset,
    dashboard: Dashboard,
    wizard: WizardChart,
    editor: EditorChart,
    ql: QLChart,
) -> None:
    connection_snapshot: dict[str, JsonValue] = {"id": "source", "type": "postgres", "name": "Source"}
    dataset_snapshot: dict[str, JsonValue] = {"id": "source", "dataset": {}}
    dashboard_snapshot: dict[str, JsonValue] = {"entry": {"entryId": "source", "data": {}}}
    wizard_snapshot = _wizard_raw_snapshot()
    editor_snapshot: dict[str, JsonValue] = {"entry": {"entryId": "source", "type": "advanced-chart_node", "data": {}}}
    ql_snapshot: dict[str, JsonValue] = {"entryId": "source", "type": "d3_ql_node", "data": {}}
    artifact = Path("/raw/artifact")

    assert_type(client.raw, RawNamespace)
    assert_type(client.raw.create, RawCreateNamespace)
    assert_type(client.raw.replace, RawReplaceNamespace)
    assert_type(client.raw.create.connection, RawConnectionCreateFactory)
    assert_type(client.raw.replace.connection, RawConnectionReplaceFactory)
    assert_type(client.raw.create.dataset, RawDatasetCreateFactory)
    assert_type(client.raw.replace.dataset, RawDatasetReplaceFactory)
    assert_type(client.raw.create.dashboard, RawDashboardCreateFactory)
    assert_type(client.raw.replace.dashboard, RawDashboardReplaceFactory)
    assert_type(client.raw.create.wizard_chart, RawWizardChartCreateFactory)
    assert_type(client.raw.replace.wizard_chart, RawWizardChartReplaceFactory)
    assert_type(client.raw.create.editor_chart, RawEditorChartCreateFactory)
    assert_type(client.raw.replace.editor_chart, RawEditorChartReplaceFactory)
    assert_type(client.raw.create.ql_chart, RawQLChartCreateFactory)
    assert_type(client.raw.replace.ql_chart, RawQLChartReplaceFactory)
    assert_type(
        client.raw.create.connection(
            response_snapshot=connection_snapshot,
            name="Connection",
            location=EntryLocation.path("/raw"),
            overrides={"password": "secret"},
        ),
        RawConnectionCreate,
    )
    assert_type(
        client.raw.create.connection.from_file(
            artifact,
            name="Connection",
            location=EntryLocation.path("/raw"),
            overrides={"password": "secret"},
        ),
        RawConnectionCreate,
    )
    assert_type(
        client.raw.replace.connection(
            target=connection,
            response_snapshot=connection_snapshot,
            overrides={"password": "secret"},
        ),
        RawConnectionReplace,
    )
    assert_type(
        client.raw.replace.connection.from_file(
            artifact,
            target=connection,
            overrides={"password": "secret"},
        ),
        RawConnectionReplace,
    )
    assert_type(
        client.raw.create.dataset(
            response_snapshot=dataset_snapshot,
            name="Dataset",
            location=EntryLocation.path("/raw"),
        ),
        RawDatasetCreate,
    )
    assert_type(
        client.raw.create.dataset.from_file(
            artifact,
            name="Dataset",
            location=EntryLocation.path("/raw"),
        ),
        RawDatasetCreate,
    )
    assert_type(
        client.raw.replace.dataset(
            target=dataset,
            response_snapshot=dataset_snapshot,
        ),
        RawDatasetReplace,
    )
    assert_type(client.raw.replace.dataset.from_file(artifact, target=dataset), RawDatasetReplace)
    assert_type(
        client.raw.create.dashboard(
            response_snapshot=dashboard_snapshot,
            name="Dashboard",
            location=EntryLocation.path("/raw"),
        ),
        RawDashboardCreate,
    )
    assert_type(
        client.raw.create.dashboard.from_file(
            artifact,
            name="Dashboard",
            location=EntryLocation.path("/raw"),
        ),
        RawDashboardCreate,
    )
    assert_type(
        client.raw.replace.dashboard(
            target=dashboard,
            response_snapshot=dashboard_snapshot,
        ),
        RawDashboardReplace,
    )
    assert_type(client.raw.replace.dashboard.from_file(artifact, target=dashboard), RawDashboardReplace)
    assert_type(
        client.raw.create.wizard_chart(
            response_snapshot=wizard_snapshot,
            name="Wizard",
            location=EntryLocation.path("/raw"),
        ),
        RawWizardChartCreate,
    )
    assert_type(
        client.raw.create.wizard_chart.from_file(
            artifact,
            name="Wizard",
            location=EntryLocation.path("/raw"),
        ),
        RawWizardChartCreate,
    )
    assert_type(
        client.raw.replace.wizard_chart(
            target=wizard,
            response_snapshot=wizard_snapshot,
        ).mode("publish"),
        RawWizardChartReplace,
    )
    assert_type(
        client.raw.replace.wizard_chart.from_file(artifact, target=wizard).mode("publish"),
        RawWizardChartReplace,
    )
    assert_type(
        client.raw.create.editor_chart(
            response_snapshot=editor_snapshot,
            name="Editor",
            location=EntryLocation.path("/raw"),
        ),
        RawEditorChartCreate,
    )
    assert_type(
        client.raw.create.editor_chart.from_file(
            artifact,
            name="Editor",
            location=EntryLocation.path("/raw"),
        ),
        RawEditorChartCreate,
    )
    assert_type(
        client.raw.replace.editor_chart(
            target=editor,
            response_snapshot=editor_snapshot,
        ).mode("publish"),
        RawEditorChartReplace,
    )
    assert_type(
        client.raw.replace.editor_chart.from_file(
            artifact,
            target=editor,
        ).mode("publish"),
        RawEditorChartReplace,
    )
    assert_type(
        client.raw.create.ql_chart(
            response_snapshot=ql_snapshot,
            name="QL",
            location=EntryLocation.path("/raw"),
        ),
        RawQLChartCreate,
    )
    assert_type(
        client.raw.create.ql_chart.from_file(
            artifact,
            name="QL",
            location=EntryLocation.path("/raw"),
        ),
        RawQLChartCreate,
    )
    assert_type(
        client.raw.replace.ql_chart(
            target=ql,
            response_snapshot=ql_snapshot,
        ).mode("publish"),
        RawQLChartReplace,
    )
    assert_type(
        client.raw.replace.ql_chart.from_file(artifact, target=ql).mode("publish"),
        RawQLChartReplace,
    )
    assert_type(
        client.raw.create.connection(
            response_snapshot=connection_snapshot,
            name="Connection",
            location=EntryLocation.path("/raw"),
        ).build(),
        Connection,
    )
    assert_type(
        client.raw.replace.connection(target=connection, response_snapshot=connection_snapshot).execute(),
        Connection,
    )
    assert_type(
        client.raw.create.dataset(
            response_snapshot=dataset_snapshot,
            name="Dataset",
            location=EntryLocation.path("/raw"),
        ).build(),
        Dataset,
    )
    assert_type(
        client.raw.replace.dataset(target=dataset, response_snapshot=dataset_snapshot).execute(),
        Dataset,
    )
    assert_type(
        client.raw.create.dashboard(
            response_snapshot=dashboard_snapshot,
            name="Dashboard",
            location=EntryLocation.path("/raw"),
        ).build(),
        Dashboard,
    )
    assert_type(
        client.raw.replace.dashboard(target=dashboard, response_snapshot=dashboard_snapshot).execute(publish=False),
        Dashboard,
    )
    assert_type(
        client.raw.create.wizard_chart(
            response_snapshot=wizard_snapshot,
            name="Wizard",
            location=EntryLocation.path("/raw"),
        ).build(),
        WizardChart,
    )
    assert_type(
        client.raw.replace.wizard_chart(target=wizard, response_snapshot=wizard_snapshot).execute(),
        WizardChart,
    )
    assert_type(
        client.raw.create.editor_chart(
            response_snapshot=editor_snapshot,
            name="Editor",
            location=EntryLocation.path("/raw"),
        ).build(),
        EditorChart,
    )
    assert_type(
        client.raw.replace.editor_chart(target=editor, response_snapshot=editor_snapshot).execute(),
        EditorChart,
    )
    assert_type(
        client.raw.create.ql_chart(
            response_snapshot=ql_snapshot,
            name="QL",
            location=EntryLocation.path("/raw"),
        ).build(),
        QLChart,
    )
    assert_type(
        client.raw.replace.ql_chart(target=ql, response_snapshot=ql_snapshot).execute(),
        QLChart,
    )


def _transport() -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(200, json={}))


def _dataset_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rpc/getDatasetData":
            return httpx.Response(200, json={"schema": [], "rows": []})
        return httpx.Response(
            200,
            json={"id": "ds-1", "dataset": {"description": "", "sources": [], "result_schema": []}},
        )

    return httpx.MockTransport(handler)


def _object_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rpc/getCollection":
            return httpx.Response(200, json={"collectionId": "collection-1", "title": "Analytics"})
        if request.url.path == "/rpc/getWorkbook":
            return httpx.Response(200, json={"workbookId": "workbook-1", "title": "Sales"})
        if request.url.path in ("/rpc/getDashboard", "/rpc/updateDashboard"):
            return httpx.Response(
                200,
                json={
                    "entry": {
                        "entryId": "dash-1",
                        "key": "/Users/me/Dash",
                        "revId": "rev-1",
                        "data": {"tabs": [{"id": "tab_1", "title": "One", "items": [], "layout": []}]},
                    }
                },
            )
        if request.url.path in ("/rpc/getWizardChart", "/rpc/updateWizardChart"):
            return httpx.Response(
                200,
                json={
                    "entry": {
                        "createdAt": "2026-01-01T00:00:00.000Z",
                        "createdBy": "user-1",
                        "version": 1,
                        "entryId": "chart-1",
                        "hidden": False,
                        "key": "/Users/me/Chart",
                        "meta": {},
                        "public": False,
                        "publishedId": "rev-1",
                        "revId": "rev-1",
                        "savedId": "rev-1",
                        "scope": "widget",
                        "tenantId": "tenant-1",
                        "type": "d3_wizard_node",
                        "updatedAt": "2026-01-02T00:00:00.000Z",
                        "updatedBy": "user-1",
                        "data": {
                            "sources": {"datasetsIds": [], "filters": []},
                            "visualization": {
                                "type": "line",
                                "x": {"items": []},
                                "y": {"items": []},
                            },
                        },
                        "workbookId": None,
                    },
                    "isFavorite": False,
                    "permissions": {"admin": True, "edit": True, "execute": True, "read": True},
                },
            )
        if request.url.path == "/rpc/listDirectory":
            return httpx.Response(
                200,
                json={
                    "entries": [
                        {
                            "entryId": "folder-1",
                            "key": "/Users/me/Archive",
                            "scope": "folder",
                            "type": "",
                        }
                    ],
                    "breadCrumbs": [],
                    "hasNextPage": False,
                },
            )
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_yacloud_client_namespaces_are_visible_to_static_tools() -> None:
    client = DataLensClientYC(auth=None, transport=_dataset_transport())

    assert_type(
        client.create,
        YCCreateNamespace[YacloudConnectionCreateFactory, YacloudSourceCreateFactory, YacloudEditorChartCreateFactory],
    )
    assert_type(client.create.connection, YacloudConnectionCreateFactory)
    assert_type(
        client.raw.create.connection(
            response_snapshot={"id": "source", "type": "postgres", "name": "Source"},
            name="Raw connection",
            location=EntryLocation.path("/raw"),
            overrides={"password": "secret"},
        ),
        RawConnectionCreate,
    )
    assert_type(client.create.editor_chart, YacloudEditorChartCreateFactory)
    assert_type(client.create.dashboard, DashboardCreateFactory)
    assert_type(
        client.raw.create.dashboard(
            response_snapshot={"entry": {"entryId": "source", "data": {}}},
            name="Raw dashboard",
            location=EntryLocation.path("/raw"),
        ),
        RawDashboardCreate,
    )
    assert_type(client.create.dataset, DatasetCreateFactory)
    if TYPE_CHECKING:
        rest_catalog_create = client.create.rest_catalog(
            name="analytics",
            cloud_environment_id="environment-1",
            bucket_settings=RestCatalogBucketSettings(
                storage_class="STANDARD",
                max_size="1073741824",
                alias="analytics-bucket",
            ),
        )
        assert_type(rest_catalog_create, RestCatalogCreate)
        assert_type(rest_catalog_create.build(), LakehouseOperation)
    assert_type(client.get, YCGetNamespace)
    assert_type(client.list, YCListNamespace)
    assert_type(client.data, DataNamespace)
    assert_type(
        client.data.get_dataset_data(
            dataset_id="ds-1",
            columns=["region", "sales"],
            filters=[DatasetDataFilter(field="region", operation="EQ", values=("East",))],
            params=[DatasetDataParameter(field="threshold", value=100)],
            sort=[DatasetDataSort(field="sales", direction="desc")],
        ),
        DatasetData,
    )
    assert_type(client.navigation, NavigationNamespace)
    assert_type(client.navigation.get_entries(), Pager[EntrySummary])
    assert_type(client.licenses, LicensesNamespace)
    assert_type(client.licenses.list(), Pager[License])
    if TYPE_CHECKING:
        assert_type(
            client.permissions.entry_acl.copy(source_entry_id="source-1", target_entry_id="target-1", mode="replace"),
            EntryPermissionsCopyResult,
        )
    dataset = client.get.dataset(by_id="ds-1")
    assert_type(dataset, Dataset)
    assert_type(dataset.fields, FieldsProxy)
    assert_type(dataset.parameters, FieldsProxy)
    assert_type(dataset.find_source_avatar("source-1"), Mapping[str, object] | None)
    if TYPE_CHECKING:
        assert_type(dataset.rls_rules, Mapping[str, tuple[sdk.SavedRLSRule, ...]])
        rule = dataset.rls_rules["guid"][0]
        assert_type(rule.subject_type, sdk.SavedRLSSubjectType | None)
        assert_type(rule.pattern_type, sdk.RLSPatternType)
        assert_type(dataset.fields[0].valid, bool | None)
        assert_type(dataset.avatars, sdk.AvatarsProxy)
        avatar = assert_type(dataset.avatars.by_id("avatar"), sdk.SourceAvatar)
        assert_type(avatar.valid, bool | None)
        if avatar.source_id is not None:
            source = assert_type(dataset.sources.by_id(avatar.source_id), sdk.Source)
            assert_type(source.table_name, str | None)
            assert_type(source.subsql, str | None)
        assert_type(dataset.joins, sdk.JoinsProxy)
        assert_type(dataset.joins.for_avatar(avatar.id), tuple[sdk.DatasetJoin, ...])
        for join in dataset.joins:
            assert_type(join.join_type, sdk.JoinType | None)
            assert_type(join.conditions, tuple[sdk.DatasetJoinCondition, ...])
            for condition in join.conditions:
                assert_type(condition.operator, sdk.JoinOperator)
                operand = assert_type(condition.left, sdk.JoinOperand)
                if operand.calc_mode == "direct":
                    assert_type(operand.source, str)
                elif operand.calc_mode == "formula":
                    assert_type(operand.formula, str)
                else:
                    assert_type(operand.field_id, str)
    assert_type(dataset.update, DatasetUpdate)
    assert_type(dataset.update.clear_rls(), DatasetUpdate)
    assert_type(dataset.update.clear_rls().add_rls(field="region", subject_id="user-1"), DatasetUpdate)
    assert_type(
        dataset.get_dataset_data(
            columns=["region", "sales"],
            filters=[DatasetDataFilter(field="region", operation="EQ", values=("East",))],
            params=[DatasetDataParameter(field="threshold", value=100)],
            sort=[DatasetDataSort(field="sales", direction="desc")],
        ),
        DatasetData,
    )
    assert_type(
        client.raw.create.dataset(
            response_snapshot={"id": "source", "dataset": {}},
            name="Raw dataset",
            location=EntryLocation.path("/raw"),
        ),
        RawDatasetCreate,
    )
    assert_type(
        client.raw.replace.dataset(
            target=dataset,
            response_snapshot={"id": "source", "dataset": {}},
        ),
        RawDatasetReplace,
    )
    assert_type(dataset.get_relations(), Pager[EntryRelation])
    dashboard = Dashboard(id="dashboard-1", data={})
    assert_type(
        client.raw.replace.dashboard(
            target=dashboard,
            response_snapshot={"entry": {"entryId": "source", "data": {}}},
        ),
        RawDashboardReplace,
    )
    if TYPE_CHECKING:
        assert_type(dashboard.to_file(Path("/raw"), with_dependencies=True), Path)

    connection = client.domain_connection(id="conn-1", type="postgres")
    assert_type(connection, Connection)
    assert_type(
        client.raw.replace.connection(
            target=connection,
            response_snapshot={"id": "source", "type": "postgres", "name": "Source"},
            overrides={"password": "secret"},
        ),
        RawConnectionReplace,
    )
    assert_type(connection.get_relations(), Pager[EntryRelation])
    assert_type(client.create.source(using=connection), YacloudSourceCreateFactory)
    assert_type(
        client.create.connection.postgres(name="PG", location=EntryLocation.path("/sdk")),
        PostgresConnectionCreate,
    )
    builder = client.create.connection.postgres(name="PG", location=EntryLocation.path("/sdk"))
    assert_type(builder.host("db.local"), PostgresConnectionCreate)
    assert_type(builder.port(5432), PostgresConnectionCreate)
    assert_type(builder.raw_sql_level("off"), PostgresConnectionCreate)
    clickhouse_builder = client.create.connection.clickhouse(name="CH", location=EntryLocation.path("/sdk"))
    assert_type(clickhouse_builder.secure("on"), YacloudClickhouseConnectionCreate)
    if TYPE_CHECKING:
        postgres_builder = client.create.connection.postgres(name="PG", location=EntryLocation.path("/sdk"))
        assert_type(postgres_builder.mode(None), PostgresConnectionCreate)
        assert_type(postgres_builder.password(None), PostgresConnectionCreate)
        trino_builder = client.create.connection.trino(name="Trino", location=EntryLocation.path("/sdk"))
        assert_type(trino_builder.extra_credentials({"token": "secret", "role": None}), TrinoConnectionCreate)
        assert_type(trino_builder.extra_credentials(None), TrinoConnectionCreate)
        assert_type(trino_builder.auth_type(None), TrinoConnectionCreate)
        ydb_builder = client.create.connection.ydb(name="YDB", location=EntryLocation.path("/sdk"))
        assert_type(ydb_builder.auth_type(None), YdbConnectionCreate)
    assert_type(
        client.create.dataset(name="DS", location=EntryLocation.path("/sdk")),
        DatasetCreate,
    )
    assert_type(
        client.create.source(using=connection).pg_table(alias="orders", table_name="orders"),
        SourceCreate,
    )


def test_enterprise_client_namespaces_are_visible_to_static_tools() -> None:
    client = DataLensClientEnterprise(
        auth=None,
        base_url="https://enterprise.example.test",
        transport=_transport(),
    )
    connection = client.domain_connection(id="conn-1", type="postgres")

    assert_type(
        client.create,
        CreateNamespace[
            EnterpriseConnectionCreateFactory,
            EnterpriseSourceCreateFactory,
            EnterpriseEditorChartCreateFactory,
        ],
    )
    assert_type(client.create.connection, EnterpriseConnectionCreateFactory)
    assert_type(client.get, GetNamespace)
    assert_type(client.list, ListNamespace)
    assert_type(
        client.raw.create.connection(
            response_snapshot={"id": "source", "type": "postgres", "name": "Source"},
            name="Raw connection",
            location=EntryLocation.path("/raw"),
        ),
        RawConnectionCreate,
    )
    assert_type(client.create.editor_chart, EnterpriseEditorChartCreateFactory)
    assert_type(client.create.source(using=connection), EnterpriseSourceCreateFactory)
    clickhouse_builder = client.create.connection.clickhouse(name="CH", location=EntryLocation.path("/sdk"))
    assert_type(clickhouse_builder.secure("on"), EnterpriseClickhouseConnectionCreate)
    if TYPE_CHECKING:
        assert_type(
            client.permissions.entry_acl.copy(source_entry_id="source-1", target_entry_id="target-1", mode="merge"),
            EntryPermissionsCopyResult,
        )


def test_sql_query_builders_parameters_and_run_results_are_visible_to_static_tools() -> None:
    client = DataLensClientYC(auth=None, transport=_transport())
    builder = client.create.sql_query(name="Revenue", location=EntryLocation.workbook("workbook-1"))
    assert_type(builder, SqlQueryCreate)
    assert_type(builder.connection("connection-1").query("select :day"), SqlQueryCreate)
    assert_type(SqlQueryParameter.string("text", "revenue"), SqlQueryParameter)
    assert_type(SqlQueryParameter.number("amount", 1.5), SqlQueryParameter)
    assert_type(SqlQueryParameter.boolean("enabled", False), SqlQueryParameter)
    assert_type(SqlQueryParameter.date("day", "2026-09-29"), SqlQueryParameter)
    assert_type(SqlQueryParameter.datetime("time", "2026-09-29T00:00:00"), SqlQueryParameter)
    interval = SqlQueryInterval("start", "end")
    assert_type(SqlQueryParameter.date_interval("days", interval), SqlQueryParameter)
    assert_type(SqlQueryParameter.datetime_interval("times", interval), SqlQueryParameter)
    parameter = SqlQueryParameter.date("day")
    assert_type(parameter.type, SqlQueryParameterType)
    assert_type(parameter.default_value, SqlQueryScalar | SqlQueryInterval | None)
    assert_type(builder.parameters([parameter]).description("Daily revenue"), SqlQueryCreate)

    if TYPE_CHECKING:
        assert_type(builder.build(), SqlQuery)
        query = client.get.sql_query(by_id="query-1", include_favorite=False)
        assert_type(query, SqlQuery)
        assert_type(query.permissions, SqlQueryPermissions | None)
        assert_type(query.statement_positions, tuple[SqlQueryStatementPosition, ...])
        assert_type(query.update, SqlQueryUpdate)
        assert_type(query.update.query("select 1").parameters([]).clear_parameters().description(""), SqlQueryUpdate)
        assert_type(query.update.connection("connection-2").execute(), SqlQuery)
        overrides: Mapping[str, SqlQueryRunValue] = {"day": "2026-09-29", "range": interval, "values": [1, False]}
        run = query.run(params=overrides)
        assert_type(run, SqlQueryRun)
        assert_type(run.status, SqlQueryRunStatus)
        assert_type(run.results, tuple[SqlQueryStatementResult, ...])
        for statement in run.results:
            if statement.status == "success":
                assert_type(statement, SqlQueryStatementSuccess)
                assert_type(statement.columns, tuple[SqlQueryRunColumn, ...])
                assert_type(statement.rows, tuple[tuple[SqlQueryCell, ...], ...])
            else:
                assert_type(statement, SqlQueryStatementError)
                assert_type(statement.database_message, str | None)


def test_lakehouse_operation_surface_is_visible_to_static_tools() -> None:
    client = DataLensClientYC(auth=None, transport=_transport())
    base_client: DataLensClientBase = client
    assert_type(base_client.list, ListNamespace)
    if TYPE_CHECKING:
        operation = client.get.lakehouse_operation(by_id="operation-1")
        assert_type(operation, LakehouseOperation)
        assert_type(operation.refresh(), LakehouseOperation)
        assert_type(operation.wait(timeout=None, poll_interval=1.0), LakehouseOperation)
        assert_type(operation.created_at, LakehouseTimestamp | None)
        assert_type(operation.modified_at, LakehouseTimestamp | None)
        assert_type(operation.error, LakehouseOperationError | None)
        assert_type(LakehouseTimestamp(seconds="0", nanos=0).seconds, str)
        assert_type(LakehouseTimestamp(seconds="0", nanos=0).nanos, int | float | None)
        assert_type(LakehouseOperationError(code=0, message="error").code, int | float)
        assert_type(LakehouseOperationError(code=0, message="error").details, tuple[object, ...])
        timeout_error = DataLensOperationTimeoutError(operation_id="operation-1", timeout=1.0, last_operation=operation)
        assert_type(timeout_error.last_operation, LakehouseOperation)


def test_cloud_environment_surface_is_typed_for_yandex_cloud() -> None:
    client = DataLensClientYC(auth=None, transport=_transport())

    if TYPE_CHECKING:
        builder = client.create.cloud_environment(name="analytics", cloud_id="cloud-1", subnet_id="subnet-1")
        assert_type(builder, CloudEnvironmentCreate)
        assert_type(builder.description("").security_group_ids([]).storage(max_size="0"), CloudEnvironmentCreate)
        assert_type(builder.build(), LakehouseOperation)
        environment = client.get.cloud_environment(by_id="environment-1", include_permissions=False)
        assert_type(environment, CloudEnvironment)
        assert_type(environment.status, CloudEnvironmentStatus)
        assert_type(environment.storage, CloudEnvironmentStorageSettings | None)
        assert_type(environment.refresh(), CloudEnvironment)
        assert_type(environment.update(), CloudEnvironmentUpdate)
        assert_type(environment.update().description("").execute(), LakehouseOperation)
        assert_type(environment.delete(), LakehouseOperation)
        assert_type(client.list.cloud_environments(), Pager[CloudEnvironment])


def test_spark_read_surface_is_visible_to_static_tools() -> None:
    client = DataLensClientYC(auth=None, transport=_transport())
    base_client: DataLensClientBase = client
    enterprise = DataLensClientEnterprise(auth=None, base_url="https://enterprise.test", transport=_transport())
    assert_type(base_client.get, GetNamespace)
    assert_type(base_client.list, ListNamespace)
    assert_type(enterprise.get, GetNamespace)
    assert_type(enterprise.list, ListNamespace)
    assert_type(client.get, YCGetNamespace)
    assert_type(client.list, YCListNamespace)
    if TYPE_CHECKING:
        cluster = client.get.spark_cluster(by_id="public-1")
        preset = client.get.spark_resource_preset(by_id="preset-1", cloud_environment_id="environment-1")
        assert_type(cluster, SparkCluster)
        assert_type(preset, SparkResourcePreset)
        assert_type(cluster.refresh(), SparkCluster)
        assert_type(client.list.spark_clusters(collection="collection-1"), Pager[SparkCluster])
        assert_type(
            client.list.spark_resource_presets(cloud_environment_id="environment-1"), Pager[SparkResourcePreset]
        )
        assert_type(cluster.health, SparkClusterHealth)
        assert_type(cluster.status, SparkClusterStatus)
        assert_type(cluster.config, SparkClusterConfig)
        assert_type(cluster.config.resource_pools, SparkResourcePoolsConfig)
        assert_type(cluster.config.resource_pools.driver, SparkResourcePoolConfig)
        assert_type(cluster.config.dependencies, SparkClusterDependencies | None)
        assert_type(cluster.config.logging, SparkLoggingConfig | None)
        assert_type(cluster.config.resource_pools.driver.scale_policy, SparkScalePolicy)
        assert_type(SparkFixedScalePolicy(size=1), SparkFixedScalePolicy)
        assert_type(SparkAutoScalePolicy(min_size=0, max_size=10, initial_size=1), SparkAutoScalePolicy)


def test_spark_application_read_types_preserve_variant_narrowing() -> None:
    client = DataLensClientYC(auth=None, transport=_transport())
    if TYPE_CHECKING:
        application = client.get.spark_application(cluster="entry-1", by_id="application-1")
        pager = client.list.spark_applications(cluster="entry-1", filters=['name="analytics"'])
        assert_type(application, SparkApplication)
        assert_type(application.refresh(), SparkApplication)
        assert_type(application.status, SparkApplicationStatus)
        assert_type(application.catalogs, tuple[SparkApplicationCatalogRef, ...])
        assert_type(application.started_at, LakehouseTimestamp | None)
        assert_type(pager, Pager[SparkApplication])
        assert_type(next(pager.pages()), Page[SparkApplication])
        if isinstance(application.spec, SparkApplicationSparkSpec):
            assert_type(application.spec.main_jar_file_uri, str)
        elif isinstance(application.spec, SparkApplicationPySparkSpec):
            assert_type(application.spec.main_python_file_uri, str)
        elif isinstance(application.spec, SparkApplicationConnectSpec):
            assert_type(application.spec.properties, Mapping[str, str])


def test_spark_application_log_action_has_yc_only_pager_types() -> None:
    client = DataLensClientYC(auth=None, transport=_transport())
    assert get_type_hints(DataLensClientEnterprise)["list"] is ListNamespace
    assert get_type_hints(YaTeamStyleClient)["list"] is ListNamespace
    if TYPE_CHECKING:
        pager = client.list.spark_application_log(
            cluster="managed", application="application", page_size=0, page_token=""
        )
        assert_type(pager, SparkApplicationLogPager)
        assert_type(next(pager.pages()), SparkApplicationLogPage)
        assert_type(next(iter(pager)), str)


def test_spark_application_mutation_types_are_yc_only_and_keep_bound_operations() -> None:
    client = DataLensClientYC(auth=None, transport=_transport())
    base: DataLensClientBase = client
    enterprise = DataLensClientEnterprise(auth=None, base_url="https://enterprise.test", transport=_transport())
    assert_type(base.create, CreateNamespace[object, SourceBuilder, object])
    assert_type(
        enterprise.create,
        CreateNamespace[
            EnterpriseConnectionCreateFactory,
            EnterpriseSourceCreateFactory,
            EnterpriseEditorChartCreateFactory,
        ],
    )
    if TYPE_CHECKING:
        builder = client.create.spark_application(cluster="entry-1", name="analytics")
        assert_type(builder, SparkApplicationCreate)
        assert_type(builder.catalogs(["catalog-1"]), SparkApplicationCreate)
        assert_type(builder.spark(main_jar_file_uri="jar"), SparkApplicationCreate)
        assert_type(builder.pyspark(main_python_file_uri="python"), SparkApplicationCreate)
        assert_type(builder.spark_connect(), SparkApplicationCreate)
        assert_type(builder.build(), LakehouseOperation)
        application = client.get.spark_application(cluster="entry-1", by_id="application-1")
        assert_type(application.cancel(), LakehouseOperation)
        assert_type(application.cancel().refresh(), LakehouseOperation)
        assert_type(application.cancel().wait(timeout=1.0), LakehouseOperation)


def test_rest_catalog_list_is_typed_only_on_yandex_cloud() -> None:
    client = DataLensClientYC(auth=None, transport=_transport())
    enterprise = DataLensClientEnterprise(auth=None, base_url="https://enterprise.example.test", transport=_transport())
    sort_by: RestCatalogSortField = "updated_at"

    assert sdk.RestCatalog is RestCatalog
    assert sdk.RestCatalogBucket is RestCatalogBucket
    assert sdk.RestCatalogBucketSettings is RestCatalogBucketSettings
    assert sdk.RestCatalogBucketDetails is RestCatalogBucketDetails
    assert sdk.RestCatalogListOptions is RestCatalogListOptions
    assert sdk.RestCatalogSortField is RestCatalogSortField
    assert_type(sort_by, RestCatalogSortField)
    assert_type(client.list, YCListNamespace)
    assert_type(enterprise.list, ListNamespace)

    if TYPE_CHECKING:
        pager = client.list.rest_catalogs(
            cloud_environment_id="environment-1",
            filters=["name='analytics'"],
            include_permissions=False,
            sort_by=sort_by,
            order="desc",
            page_size=10,
            page_token="resume",
        )
        assert_type(pager, Pager[RestCatalog])
        page = next(pager.pages())
        assert_type(page, Page[RestCatalog])
        catalog = page.items[0]
        assert_type(catalog.id, str)
        assert_type(catalog.installation, str)
        assert_type(catalog.organization_id, str)
        assert_type(catalog.tenant_id, str)
        assert_type(catalog.cloud_environment_id, str)
        assert_type(catalog.name, str)
        assert_type(catalog.description, str)
        assert_type(catalog.created_by_id, str)
        assert_type(catalog.bucket, RestCatalogBucket)
        assert_type(catalog.bucket.settings, RestCatalogBucketSettings)
        assert_type(catalog.bucket.settings.storage_class, str)
        assert_type(catalog.bucket.settings.max_size, str)
        assert_type(catalog.bucket.settings.alias, str)
        assert_type(catalog.bucket.settings.description, str | None)
        assert_type(catalog.bucket.details, RestCatalogBucketDetails | None)
        assert_type(catalog.labels, Mapping[str, str])
        assert_type(catalog.permissions, Mapping[str, bool] | None)
        assert_type(catalog.created_at, LakehouseTimestamp | None)
        assert_type(catalog.updated_at, LakehouseTimestamp | None)
        assert_type(catalog.raw, Mapping[str, object])
        if catalog.bucket.details is not None:
            assert_type(catalog.bucket.details.max_size, str | None)
            assert_type(catalog.bucket.details.used_size, str | None)
            assert_type(catalog.bucket.details.updated_at, LakehouseTimestamp | None)


def test_spark_lifecycle_surface_is_visible_to_static_tools() -> None:
    client = DataLensClientYC(auth=None, transport=_transport())
    base_client: DataLensClientBase = client
    enterprise = DataLensClientEnterprise(auth=None, base_url="https://enterprise.test", transport=_transport())
    assert_type(base_client.create, CreateNamespace[object, SourceBuilder, object])
    assert_type(
        enterprise.create,
        CreateNamespace[
            EnterpriseConnectionCreateFactory,
            EnterpriseSourceCreateFactory,
            EnterpriseEditorChartCreateFactory,
        ],
    )
    if TYPE_CHECKING:
        builder = client.create.spark_cluster(
            name="analytics-spark",
            location=EntryLocation.collection("collection-1"),
            cloud_environment_id="environment-1",
        )
        assert_type(builder, SparkClusterCreate)
        preset = SparkResourcePreset(
            id="driver-1",
            installation="yacloud",
            cloud_environment_id="environment-1",
            cores="2",
            memory="8GiB",
            raw={},
        )
        fixed = SparkFixedScalePolicy(size=1)
        auto = SparkAutoScalePolicy(min_size=0, max_size=10, initial_size=2)
        assert_type(builder.driver(resource_preset=preset, scale_policy=fixed), SparkClusterCreate)
        assert_type(builder.executor(resource_preset="executor-1", scale_policy=auto), SparkClusterCreate)
        assert_type(builder.dependencies(pip_packages=["pandas"], deb_packages=[]), SparkClusterCreate)
        assert_type(builder.logging(enabled=False), SparkClusterCreate)
        assert_type(builder.description(""), SparkClusterCreate)
        assert_type(builder.labels({}), SparkClusterCreate)
        assert_type(builder.spark_version(""), SparkClusterCreate)
        assert_type(builder.build(), LakehouseOperation)
        cluster = client.get.spark_cluster(by_id="public-1")
        assert_type(cluster.start(), LakehouseOperation)
        assert_type(cluster.stop(), LakehouseOperation)
        assert_type(cluster.delete(), LakehouseOperation)


def test_screenshot_surface_is_visible_to_static_tools() -> None:
    yc_client = DataLensClientYC(auth=None, transport=_object_transport())
    enterprise_client = DataLensClientEnterprise(auth=None, base_url="http://test", transport=_object_transport())

    if TYPE_CHECKING:
        params: ScreenshotParams = {"City": ["Moscow", "Kazan"], "Year": "2026"}
        theme: ScreenshotTheme = "dark"
        chart_screenshot = yc_client.get.chart(by_id="chart-1").screenshot(
            width=800, height=600, theme=theme, params=params
        )
        assert_type(chart_screenshot, EntityScreenshot)
        assert_type(chart_screenshot.image, bytes)
        assert_type(chart_screenshot.width, int | None)
        assert_type(chart_screenshot.save("chart.png"), Path)
        assert_type(chart_screenshot.get_temp_s3_url(), str)
        dashboard_screenshot = enterprise_client.get.dashboard(by_id="dash-1").screenshot(
            tab="tab-1",
            state="a1b2c3",
            theme=theme,
            show_title=False,
            show_tabs=False,
            full_page=True,
            params=params,
            timeout=300.0,
        )
        assert_type(dashboard_screenshot, EntityScreenshot)

    hints = get_type_hints(sdk.Dashboard.screenshot)
    assert hints["return"] is EntityScreenshot
    assert get_type_hints(sdk.Chart.screenshot)["return"] is EntityScreenshot
    assert sdk.ScreenshotParams is ScreenshotParams
    assert "screenshot" in dir(sdk.Dashboard)
    assert "screenshot" in dir(sdk.Chart)


def test_object_crud_and_typed_destinations_are_visible_to_static_tools() -> None:
    client = DataLensClientYC(auth=None, transport=_object_transport())

    if TYPE_CHECKING:
        html_builder = client.create.html_page(name="Report", location=EntryLocation.workbook("workbook-1"))
        assert_type(html_builder, HtmlPageCreate)
        assert_type(html_builder.content("<html></html>").build(), HtmlPage)
        html_page = client.get.html_page(by_id="page-1", branch="saved")
        assert_type(html_page, HtmlPage)
        language: UILanguage = "en"
        theme: UITheme = "dark"
        assert_type(client.get.html_page_preview_url(by_id="page-1", lang=language, theme=theme), str)
        assert_type(html_page.location, EntryLocation | None)
        assert_type(html_page.key, str | None)
        assert_type(html_page.dir_path, str | None)
        assert_type(html_page.workbook_id, str | None)
        assert_type(html_page.update, HtmlPageUpdate)
        assert_type(html_page.update.revision("rev-1").mode("publish").execute(), HtmlPage)

    assert_type(client.create.collection(name="Analytics"), CollectionCreate)
    collection = client.get.collection(by_id="collection-1")
    assert_type(collection, Collection)
    assert_type(collection.update, CollectionUpdate)
    assert_type(collection.list_entries(), Pager[CollectionSummary | WorkbookSummary | EntrySummary])

    assert_type(client.create.workbook(name="Sales", collection=collection), WorkbookCreate)
    workbook = client.get.workbook(by_id="workbook-1")
    assert_type(workbook, Workbook)
    assert_type(workbook.update, WorkbookUpdate)
    assert_type(workbook.list_entries(), Pager[EntrySummary])

    assert_type(
        client.create.folder(name="Archive", location=EntryLocation.path("/Users/me")),
        FolderCreate,
    )
    folder = client.get.folder(by_path="/Users/me/Archive")
    assert_type(folder, Folder)
    assert_type(folder.update, FolderUpdate)
    assert_type(folder.list_entries(), DirectoryPager[EntrySummary])

    dashboard = client.get.dashboard(by_id="dash-1", branch="published")
    assert_type(dashboard, Dashboard)
    assert_type(dashboard.refresh(), Dashboard)
    assert_type(dashboard.tabs, tuple[DashboardTabView, ...])
    assert_type(dashboard.get_relations(), Pager[EntryRelation])
    assert_type(dashboard.update, DashboardUpdate)
    assert_type(dashboard.update.hide_tab("tab_1"), DashboardUpdate)
    assert_type(dashboard.update.execute(publish=True), Dashboard)
    assert_type(dashboard.publish_revision(rev_id="rev-1"), Dashboard)
    assert_type(
        client.create.dashboard(name="Dash", location=EntryLocation.path("/Users/me")),
        DashboardCreate,
    )
    tab = DashboardTab("Overview").add_text("hello", at=(0, 0, 12, 6))
    assert_type(tab, DashboardTab)
    assert_type(
        client.create.dashboard(name="Dash", location=EntryLocation.path("/Users/me")).add_tab(tab),
        DashboardCreate,
    )

    assert_type(client.create.dataset(location=workbook, name="Dataset"), DatasetCreate)
    assert_type(client.create.connection.postgres(location=workbook, name="PostgreSQL"), PostgresConnectionCreate)
    assert_type(
        client.create.wizard_chart.line(location=workbook, name="Wizard chart"),
        LineWizardChartCreate,
    )
    wizard_chart = client.get.wizard_chart(by_id="chart-1")
    assert_type(wizard_chart, WizardChart)
    assert_type(wizard_chart.rev_id, str | None)
    assert_type(wizard_chart.publish_revision(rev_id="rev-1"), WizardChart)
    local = WizardLocalField.measure(title="Revenue", formula="SUM([Sales])", cast="float")
    assert_type(local, WizardLocalField)
    assert_type(wizard_chart.update.add_local_field(local), WizardChartUpdate)
    city = DatasetField(
        guid="city",
        title="City",
        name="City",
        calc_mode="direct",
        data_type="string",
        type="DIMENSION",
    )
    dataset_field: FieldLike = city
    wizard_field: WizardFieldLike = local
    wizard_ref: WizardFieldRef = local
    assert_type(dataset_field, DatasetField)
    assert_type(wizard_field, WizardFieldLike)
    assert_type(wizard_ref, WizardFieldRef)
    unique_cities = WizardAggregatedMeasure(
        field=city,
        aggregation="countunique",
        title="Unique cities",
    )
    hierarchy = WizardHierarchy(title="Geo", fields=[city])
    assert_type(unique_cities, WizardAggregatedMeasure)
    assert_type(hierarchy, WizardHierarchy)
    assert_type(wizard_chart.update.add_aggregated_measure(unique_cities), WizardChartUpdate)
    assert_type(wizard_chart.update.add_hierarchy(hierarchy), WizardChartUpdate)
    editor_builder = client.create.editor_chart.advanced_chart(location=workbook, name="Editor chart")
    assert_type(editor_builder, YacloudAdvancedChartNodeNodeCreate)
    assert_type(editor_builder.sources("module.exports = {};").activities(None), YacloudAdvancedChartNodeNodeCreate)


def test_dataset_update_public_signatures_avoid_broad_user_argument_types() -> None:
    field_ref_hint = get_type_hints(DatasetUpdate.change_field_type)["field"]
    assert field_ref_hint == FieldRef
    assert Mapping[str, object] not in getattr(field_ref_hint, "__args__", ())

    add_calc_hints = get_type_hints(DatasetUpdate.add_calculation)
    assert add_calc_hints["kind"] is not str
    assert add_calc_hints["aggregation"] != (str | None)
    assert add_calc_hints["cast"] != (str | None)

    parameter_hints = get_type_hints(DatasetUpdate.add_parameter)
    assert parameter_hints["type"] is not str
    assert parameter_hints["default"] is not object

    filter_hints = get_type_hints(DatasetUpdate.add_default_filter)
    assert filter_hints["operator"] is not str
    assert "object" not in repr(filter_hints["values"])

    relation_hints = get_type_hints(DatasetUpdate.add_relation)
    assert relation_hints["type"] is not str
    assert "conditions" in relation_hints
    assert "Sequence" in repr(relation_hints["conditions"])

    create_relation_hints = get_type_hints(DatasetCreate.add_relation)
    assert create_relation_hints["type"] is not str
    assert "conditions" in create_relation_hints
    assert "Sequence" in repr(create_relation_hints["conditions"])
    for source_hint in (create_relation_hints["left_source"], create_relation_hints["right_source"]):
        assert "Source" in repr(source_hint)
        assert "Any" not in repr(source_hint)
        assert "dict" not in repr(source_hint)

    cache_hints = get_type_hints(DatasetUpdate.update_cache_invalidation_source)
    assert cache_hints["source"] is CacheInvalidationSource

    setting_hints = get_type_hints(DatasetUpdate.update_setting)
    assert setting_hints["value"] is bool
    assert set(get_args(setting_hints["name"])) == {
        "load_preview_by_default",
        "template_enabled",
        "data_export_forbidden",
    }


def test_clickhouse_secure_public_signatures_are_literal_enums() -> None:
    for builder_type in (YacloudClickhouseConnectionCreate, EnterpriseClickhouseConnectionCreate):
        assert get_args(get_type_hints(builder_type.secure)["value"]) == ("on", "off")


def test_dataset_create_exposes_creation_safe_mutations() -> None:
    client = DataLensClientYC(auth=None, transport=_dataset_transport())
    builder = client.create.dataset(name="Dataset", location=EntryLocation.path("/Users/me"))

    assert_type(
        builder.add_calculation(name="Revenue", formula="SUM([revenue])", kind="MEASURE"),
        DatasetCreate,
    )
    assert_type(builder.hide_field(field="internal_id"), DatasetCreate)
    assert_type(builder.add_default_filter(field="country", operator="EQ", values=["US"]), DatasetCreate)
    assert_type(
        builder.update_cache_invalidation_source(source=CacheInvalidationSource(mode="sql", sql="SELECT 1")),
        DatasetCreate,
    )


def test_create_placement_signatures_use_one_entry_location_type() -> None:
    collection_hints = get_type_hints(CreateNamespace.collection)
    workbook_hints = get_type_hints(CreateNamespace.workbook)
    dashboard_hints = get_type_hints(DashboardCreateFactory.__call__)
    dataset_hints = get_type_hints(DatasetCreateFactory.__call__)
    connection_hints = get_type_hints(YacloudConnectionCreateFactory.postgres)
    wizard_chart_hints = get_type_hints(WizardChartCreateFactory.line)
    editor_chart_hints = get_type_hints(YacloudEditorChartCreateFactory.advanced_chart)

    assert collection_hints["parent"] == EntryLocation | None
    assert workbook_hints["collection"] == EntryLocation | None
    assert dashboard_hints["location"] == EntryLocation
    assert dashboard_hints["name"] is str
    assert dataset_hints["location"] == EntryLocation
    assert dataset_hints["name"] is str
    assert connection_hints["location"] == EntryLocation
    assert connection_hints["name"] is str
    assert wizard_chart_hints["location"] == EntryLocation
    assert wizard_chart_hints["name"] is str
    assert wizard_chart_hints["return"] is LineWizardChartCreate
    assert editor_chart_hints["location"] == EntryLocation
    assert editor_chart_hints["name"] is str


if TYPE_CHECKING:

    def _check_chart_data_types(client: DataLensClientYC, chart: sdk.Chart) -> None:
        params: sdk.RuntimeParams = {"region": ["East", "West"], "year": "2026"}
        legacy_params: sdk.ScreenshotParams = params
        current_params: sdk.RuntimeParams = legacy_params
        value: sdk.RuntimeParamValue = "2026"
        legacy_value: sdk.ScreenshotParamValue = value
        current_value: sdk.RuntimeParamValue = legacy_value
        assert_type(current_params, sdk.RuntimeParams)
        assert_type(current_value, sdk.RuntimeParamValue)
        assert_type(client.data.get_chart_data(chart_id="chart-1", params=params), sdk.ChartData)
        assert_type(chart.get_chart_data(params=params), sdk.ChartData)
        branch: sdk.EntryBranch = "saved"
        assert_type(client.data.get_chart_data(chart_id="chart-1", rev_id="rev-1"), sdk.ChartData)
        assert_type(chart.get_chart_data(branch=branch), sdk.ChartData)
        assert_type(
            client.data.get_dataset_data(dataset_id="ds-1", columns=["sales"], rev_id="rev-1"),
            sdk.DatasetData,
        )
        assert_type(
            client.get.dataset(by_id="ds-1").get_dataset_data(columns=["sales"], branch=branch),
            sdk.DatasetData,
        )
        result = chart.get_chart_data()
        if result.chart_type == "wizard":
            assert_type(result, sdk.WizardChartData)
            assert_type(result.results[0], sdk.ChartDataTable[sdk.WizardChartDataColumn])
            assert_type(result.results[0].schema[0].type, str)
            assert_type(result.results[0].schema[0].guid, str | None)
        elif result.chart_type == "ql":
            assert_type(result, sdk.QLChartData)
            assert_type(result.results[0], sdk.ChartDataTable[sdk.QLChartDataColumn])
            assert_type(result.results[0].schema[0].type, str)
        else:
            assert_type(result, sdk.EditorChartData)
            editor_result = result.results[0]
            assert_type(editor_result, sdk.ChartDataTable[sdk.EditorChartDataColumn] | sdk.EditorChartRawData)
            if isinstance(editor_result, sdk.EditorChartRawData):
                assert_type(editor_result.data, sdk.JsonValue)
            else:
                assert_type(editor_result.schema[0].name, str)

    def _check_dashboard_state_types(dashboard: sdk.Dashboard, field: sdk.DatasetField) -> None:
        state = dashboard.get_state("hash", tab="Overview", strict=True)
        assert_type(state, sdk.DashboardState)
        assert_type(state.selections, tuple[sdk.StateSelection, ...])
        assert_type(state.selections[0].values[0], sdk.StateValue)
        assert_type(state.selections[0].values[0].operation, sdk.ParamOperation | None)
        assert_type(state.selections[0].values[0].operands[0], sdk.StateOperand)
        assert_type(state.issues, tuple[sdk.ValidationIssue, ...])
        assert_type(state.effects(resolve_charts=True), tuple[sdk.StateEffect, ...])
        assert_type(state.url(), str)
        builder = dashboard.new_state("Overview").select("Region", ["EU"]).select(item="chart", field=field, values="x")
        assert_type(builder, sdk.DashboardStateBuilder)
        interval = sdk.DateInterval("2026-01-01", sdk.RelativeDate("-0d"))
        assert_type(state.edit().select("Period", interval), sdk.DashboardStateBuilder)
        assert_type(builder.create(), sdk.DashboardState)
        assert_type(dashboard.create_state("Overview", [{"id": "item", "params": {}}]), sdk.DashboardState)
        assert_type(dashboard.screenshot(state=state), sdk.EntityScreenshot)


def _wizard_palette_accepts_string_variables(
    client: DataLensClientEnterprise,
    chart: WizardChart,
    palette_id: str,
) -> None:
    location = EntryLocation.path("/Reports")
    assert_type(
        client.create.wizard_chart.pie(name="Pie", location=location).palette(id=palette_id), PieWizardChartCreate
    )
    assert_type(
        client.create.wizard_chart.donut(name="Donut", location=location).palette(id=palette_id), DonutWizardChartCreate
    )
    assert_type(chart.update.palette(id=palette_id), WizardChartUpdate)


def _accept_builtin_wizard_palette(palette_id: DiscretePaletteId | GradientPaletteId) -> None:
    assert_type(palette_id, DiscretePaletteId | GradientPaletteId)


def _wizard_palette_alias_remains_a_builtin_id(palette_id: PaletteId) -> None:
    _accept_builtin_wizard_palette(palette_id)
