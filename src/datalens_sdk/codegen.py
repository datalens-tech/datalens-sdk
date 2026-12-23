from __future__ import annotations

import argparse
import ast
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import MISSING, fields
from enum import Enum
import hashlib
import json
import keyword
from pathlib import Path
import re
import symtable
from typing import Annotated, Literal, TypedDict, TypeVar, cast, get_args, get_type_hints

from pydantic import BaseModel, Field, TypeAdapter
from pydantic_core import SchemaError
from typing_extensions import NotRequired

from datalens_sdk._runtime.method_specs import (
    MethodSpec,
    method_specs_for_visualization,
    resolve_method_carriers,
)
from datalens_sdk._runtime.viz_specs import QL_VIZ_SPECS, factory_method_name, to_snake
from datalens_sdk._runtime.wizard_semantics import (
    WIZARD_VISUALIZATION_SEMANTICS,
)
from datalens_sdk._runtime.wizard_structure import (
    WizardFieldStructure,
    WizardLayerStructure,
    WizardSlotStructure,
    WizardValueStructure,
    WizardVisualizationRegistry,
    WizardVisualizationStructure,
)
from datalens_sdk.api_version import API_VERSION
from datalens_sdk.domain.dataset_rls import SavedRLSRule
from datalens_sdk.domain.dataset_structure import DatasetJoin, DatasetJoinCondition, JoinOperand, SourceAvatar
from datalens_sdk.domain.dataset_types import CalcMode
from datalens_sdk.serialization.json_types import JsonValue, normalize_json_object, normalize_json_value

ROOT = Path(__file__).resolve().parents[2]
SPEC_DIR = ROOT / "spec"
PACKAGE_DIR = Path("src") / "datalens_sdk"

INSTALLATIONS = {
    "enterprise": SPEC_DIR / "enterprise.json",
    "yacloud": SPEC_DIR / "yacloud.json",
}

NAMESPACES = {
    "enterprise": [
        "collections",
        "connections",
        "dashboards",
        "data",
        "datasets",
        "folders",
        "html_pages",
        "permissions",
        "shared_entries",
        "workbooks",
    ],
    "yacloud": [
        "collections",
        "connections",
        "dashboards",
        "data",
        "datasets",
        "folders",
        "html_pages",
        "licenses",
        "permissions",
        "shared_entries",
        "workbooks",
    ],
}

READ_ONLY_FIELDS = {"id", "key", "created_at", "updated_at", "meta"}
LOCATION_FIELDS = {"name", "dir_path", "workbook_id", "collection_id"}
RESERVED_METHODS = {
    "build",
    "description",
    "workbook_id",
    "required_fields",
    "missing_required",
    "optional_fields",
    "allowed_values",
    "fields_help",
    "installation",
    "connector",
}
_WIZARD_VISUALIZATION_BASE_CREATE: dict[str, str] = {
    "combined-chart": "_CombinedWizardChartCreate",
    "geolayer": "_GeolayerWizardChartCreate",
    "metric": "_MetricWizardChartCreate",
    "flatTable": "_TableWizardChartCreate",
    "pivotTable": "_PivotWizardChartCreate",
    "scatter": "_ScatterWizardChartCreate",
}
_WIZARD_ROUTES = (
    "/rpc/createWizardChart",
    "/rpc/deleteWizardChart",
    "/rpc/getWizardChart",
    "/rpc/updateWizardChart",
)
_DASHBOARD_V2_ROOTS = (
    "CreateDashboardV2Args",
    "DeleteDashboardArgs",
    "GetDashboardV2Args",
    "GetDashboardV2Result",
    "UpdateDashboardV2Args",
)
_HTML_PAGE_ROUTES = {
    "/rpc/createHtmlPage": ("CreateHtmlPageArgs", "CreateHtmlPageResult"),
    "/rpc/deleteHtmlPage": ("DeleteHtmlPageArgs", None),
    "/rpc/getHtmlPage": ("GetHtmlPageArgs", "GetHtmlPageResult"),
    "/rpc/getHtmlPagePreviewUrl": ("GetHtmlPagePreviewUrlArgs", "GetHtmlPagePreviewUrlResult"),
    "/rpc/updateHtmlPage": ("UpdateHtmlPageArgs", "UpdateHtmlPageResult"),
}
_SCREENSHOT_ROUTES = {
    "/rpc/getChartScreenshot": ("GetChartScreenshotArgs", "GetScreenshotResult"),
    "/rpc/getDashScreenshot": ("GetDashScreenshotArgs", "GetScreenshotResult"),
}
_DATASET_DATA_ROUTE = "/rpc/getDatasetData"
_DATASET_DATA_ROOTS = ("DatasetDataArgs", "DatasetData")
_CHART_DATA_ROUTE = "/rpc/getChartData"
_CHART_DATA_ROOTS = ("GetChartDataArgs", "GetChartDataResult")
_EDITOR_CHART_DATA_TABLE = "GetEditorChartDataTable"
_EDITOR_CHART_DATA_RAW = "GetEditorChartDataRaw"
_EDITOR_CHART_DATA_BRANCHES = {
    frozenset({"rows", "schema"}): _EDITOR_CHART_DATA_TABLE,
    frozenset({"rawData"}): _EDITOR_CHART_DATA_RAW,
}
_CHART_DATA_VARIANTS = {
    "wizard": "GetWizardChartDataResult",
    "ql": "GetQLChartDataResult",
    "editor": "GetEditorChartDataResult",
}
_ENTRY_REVISIONS_ROUTE = "/rpc/getRevisions"
_ENTRY_REVISIONS_ROOTS = ("GetRevisionsArgs", "GetRevisionsResult")
_ENTRY_STATE_GET_ROUTE = "/rpc/getEntryState"
_ENTRY_STATE_CREATE_ROUTE = "/rpc/createEntryState"
_ENTRY_STATE_GET_ROOTS = ("GetStateArgs", "GetStateResult")
_ENTRY_STATE_CREATE_ROOTS = ("CreateStateArgs", "CreateStateResult")
_ENTRY_STATE_OPAQUE_DATA_SCHEMAS = ("CreateStateArgs", "GetStateResult")
_ENTRY_STATE_NULLABLE_DATA_SCHEMAS = ("GetStateResult",)
_DASHBOARD_STATE_SCHEMA = "DashboardState"
_DASHBOARD_STATE_META_KEY = "__meta__"
_DASHBOARD_STATE_META_SCHEMA = "DashboardStateMeta"
_DASHBOARD_STATE_WIDGET_SCHEMA = "DashboardStateWidget"
_DASHBOARD_STATE_ROOTS = (_DASHBOARD_STATE_META_SCHEMA, _DASHBOARD_STATE_WIDGET_SCHEMA)
_PERMISSIONS_ROUTES: dict[str, tuple[str | None, str]] = {
    "/rpc/getPermissions": ("GetPermissionsArgs", "GetPermissionsResult"),
    "/rpc/modifyPermissions": ("ModifyPermissionsArgs", "ModifyPermissionsResult"),
    "/rpc/dlsSuggest": ("DlsSuggestArgs", "DlsSuggestResult"),
    "/rpc/listCollectionAccessBindings": ("ListCollectionAccessBindingsArgs", "ListIamAccessBindingsResult"),
    "/rpc/listWorkbookAccessBindings": ("ListWorkbookAccessBindingsArgs", "ListIamAccessBindingsResult"),
    "/rpc/listSharedEntryAccessBindings": ("ListSharedEntryAccessBindingsArgs", "ListIamAccessBindingsResult"),
    "/rpc/updateCollectionAccessBindings": ("UpdateCollectionAccessBindingsArgs", "DatalensOperation"),
    "/rpc/updateWorkbookAccessBindings": ("UpdateWorkbookAccessBindingsArgs", "DatalensOperation"),
    "/rpc/getEntriesPermissions": ("GetEntriesPermissionsArgs", "GetEntriesPermissionsResult"),
    "/rpc/getPermissionsBulk": ("GetPermissionsBulkArgs", "GetPermissionsBulkResult"),
    "/rpc/getRootCollectionPermissions": (None, "GetRootCollectionPermissionsResult"),
    "/rpc/batchListMembers": ("AccessExtBatchListMembersArgs", "AccessExtBatchListMembersResult"),
}
# Cloud and YaTeam use the unprefixed components for the binding results.
_PERMISSION_BINDING_SCHEMA_ALIASES = {
    "ListAccessBindingsResult": "ListIamAccessBindingsResult",
    "SubjectWithBindings": "IamSubjectWithBindings",
    "AccessBinding": "IamAccessBinding",
}
_PERMISSION_PARTICIPANT_OPTIONAL_FIELDS = {"approver", "description", "extras", "requester"}
_PERMISSIONS_ROOTS = tuple(
    dict.fromkeys(root for roots in _PERMISSIONS_ROUTES.values() for root in roots if root is not None)
)
_ENTRY_MOVE_ROUTE = "/rpc/moveFolderEntry"
_ENTRY_MOVE_ROOTS = ("MoveEntryArgs", "MoveEntryResult", "MoveEntryResultEntry")
_SCHEMA_REF_PREFIX = "#/components/schemas/"
_SCHEMA_DOCUMENTATION_KEYS = frozenset({"$comment", "deprecated", "description", "example", "examples", "title"})
_SCHEMA_NAMED_MAP_KEYS = frozenset({"properties"})
_SCHEMA_SET_LIKE_KEYS = frozenset({"allOf", "anyOf", "enum", "required", "type"})
_SCHEMA_MULTISET_KEYS = frozenset({"oneOf"})
_SCHEMA_SUPPORTED_KEYS = frozenset(
    {
        "$ref",
        "additionalProperties",
        "allOf",
        "anyOf",
        "enum",
        "items",
        "oneOf",
        "prefixItems",
        "properties",
        "required",
        "type",
    }
)
_WIZARD_SCHEMA_SUPPORTED_KEYS = frozenset({"default", "maximum", "minLength", "minimum", "pattern", "writeOnly"})
_DASHBOARD_SCHEMA_SUPPORTED_KEYS = frozenset({"discriminator", "maxItems", "minItems", "minLength", "minimum"})
_PERMISSIONS_SCHEMA_SUPPORTED_KEYS = frozenset({"minItems", "maxItems"})
_DATASET_DATA_SCHEMA_SUPPORTED_KEYS = frozenset({"maximum", "minItems", "minLength", "minimum", "not"})
_CHART_DATA_SCHEMA_SUPPORTED_KEYS = frozenset({"discriminator", "minLength", "minimum", "minItems", "not"})
_ENTRY_REVISIONS_SCHEMA_SUPPORTED_KEYS = frozenset({"default", "maximum", "maxItems", "minItems", "minimum"})
_ENTRY_STATE_SCHEMA_SUPPORTED_KEYS = frozenset({"minLength", "pattern"})
_HTML_PAGE_SCHEMA_SUPPORTED_KEYS = frozenset({"maxLength"})
_SCREENSHOT_SCHEMA_SUPPORTED_KEYS = frozenset({"exclusiveMinimum", "maximum", "pattern"})
_PYDANTIC_PATTERN_CONTRACTS = frozenset({"Wizard", "entryState", "Screenshots"})
# After translating \d, accept only anchored runs of ASCII ranges with exact counts.
_ID_PATTERN_RE = re.compile(r"\^(?:\[(?:[a-z]-[a-z]|[A-Z]-[A-Z]|[0-9]-[0-9])+\]\{[1-9][0-9]*\})+\$")
_TAGGED_RPC_SCHEMA_SUPPORTED_KEYS = frozenset(
    {
        "discriminator",
        "minLength",
        "maxLength",
        "pattern",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "minItems",
        "maxItems",
    }
)


class _WizardSchemaFeatureState(Enum):
    DOCUMENTATION_ONLY = "documentation-only"
    SUPPORTED = "supported"
    SEMANTIC_UNSUPPORTED = "semantic-unsupported"


_WIZARD_SCHEMA_FEATURE_POLICY: dict[str, _WizardSchemaFeatureState] = {
    **dict.fromkeys(_SCHEMA_DOCUMENTATION_KEYS, _WizardSchemaFeatureState.DOCUMENTATION_ONLY),
    **dict.fromkeys(_SCHEMA_SUPPORTED_KEYS, _WizardSchemaFeatureState.SUPPORTED),
}


class FieldMeta(TypedDict):
    type: str
    mapping_value_types: NotRequired[list[str]]
    mapping_nullable: NotRequired[bool]
    nullable: NotRequired[bool]


class ConnectorMeta(TypedDict):
    schema: str
    required: list[str]
    available_fields: list[str]
    fields: dict[str, FieldMeta]
    defaults: dict[str, object]
    enum_restrictions: dict[str, list[object]]


class SourceMeta(TypedDict):
    schema: str
    method: str
    connection_type: str
    parameters: dict[str, str]


class NodeFieldMeta(TypedDict):
    required: bool


class EditorNodeMeta(TypedDict):
    wire_type: str
    create_schema: str
    data_fields: dict[str, NodeFieldMeta]


class EditorReadNodeMeta(TypedDict):
    wire_type: str
    read_schema: str


class EditorCreateNodeMeta(EditorNodeMeta):
    factory_method: str


class ChartMeta(TypedDict):
    editor_read_nodes: dict[str, EditorReadNodeMeta]
    editor_nodes: dict[str, EditorCreateNodeMeta]
    editor_update_nodes: dict[str, EditorNodeMeta]


class ChartFactoryMeta(TypedDict):
    wizard: list[str]
    ql: list[str]
    editor: list[str]


class WizardRouteMeta(TypedDict):
    method: str
    request_schema: str
    result_schema: str | None
    request_body_required: bool
    request_dto: str
    result_dto: str | None


class WizardInventory(TypedDict):
    routes: int
    roots: int
    schemas: int
    visualizations: int
    geo_layers: int
    combined_layers: int


class WizardSchemaMeta(TypedDict):
    api_version: str
    wizard_version: int
    routes: dict[str, WizardRouteMeta]
    roots: list[str]
    schemas: dict[str, JsonValue]
    visualizations: list[str]
    geo_layers: list[str]
    combined_layers: list[str]
    visualization_variants: dict[str, str]
    geo_layer_variants: dict[str, str]
    combined_layer_variants: dict[str, str]
    inventory: WizardInventory


class WizardContractMeta(TypedDict):
    fingerprint: str
    manifest: WizardSchemaMeta
    visualization_structure: WizardVisualizationRegistry
    field_structure: WizardFieldStructure


class DashboardContractMeta(TypedDict):
    roots: list[str]
    schemas: dict[str, JsonValue]


class DatasetReadContractMeta(TypedDict):
    roots: list[str]
    schemas: dict[str, JsonValue]


class DatasetDataContractMeta(TypedDict):
    roots: list[str]
    schemas: dict[str, JsonValue]


class ChartDataContractMeta(TypedDict):
    roots: list[str]
    schemas: dict[str, JsonValue]
    wizard_aggregation: NotRequired[JsonValue]


class EntryRevisionsContractMeta(TypedDict):
    roots: list[str]
    schemas: dict[str, JsonValue]


class EntryStateContractMeta(TypedDict):
    roots: list[str]
    schemas: dict[str, JsonValue]


class PermissionsContractMeta(TypedDict):
    roots: list[str]
    schemas: dict[str, JsonValue]


class EntryMoveContractMeta(TypedDict):
    roots: list[str]
    schemas: dict[str, JsonValue]


class HtmlPageContractMeta(TypedDict):
    roots: list[str]
    schemas: dict[str, JsonValue]


class ScreenshotContractMeta(TypedDict):
    roots: list[str]
    schemas: dict[str, JsonValue]


class RpcNamespaceConfig(TypedDict):
    tag: str
    namespace: str
    operation_name_overrides: NotRequired[dict[str, str]]
    excluded_routes: NotRequired[tuple[str, ...]]
    installations: NotRequired[tuple[str, ...]]
    alias_only_read: NotRequired[bool]
    routes: NotRequired[tuple[str, ...]]


class RpcOperationMeta(TypedDict):
    name: str
    method: str
    route: str
    request_schema: str
    result_schema: str
    request_body_required: bool
    request_dto: str
    result_dto: str


class RpcNamespaceContractMeta(TypedDict):
    tag: str
    namespace: str
    alias_only_read: bool
    operations: dict[str, RpcOperationMeta]
    roots: list[str]
    schemas: dict[str, JsonValue]


RPC_NAMESPACE_CONFIGS: tuple[RpcNamespaceConfig, ...] = (
    RpcNamespaceConfig(
        tag="SharedEntry",
        namespace="shared_entries",
        routes=(
            "/rpc/createSharedEntryBinding",
            "/rpc/getSharedEntryDelegation",
            "/rpc/getSharedEntryBindings",
            "/rpc/updateSharedEntryBinding",
            "/rpc/deleteSharedEntryBinding",
        ),
    ),
    RpcNamespaceConfig(tag="SqlQueries", namespace="sql_queries"),
    RpcNamespaceConfig(
        tag="CloudEnvironments", namespace="cloud_environments", installations=("yacloud",), alias_only_read=True
    ),
    RpcNamespaceConfig(
        tag="CloudEnvironmentStorage",
        namespace="cloud_environment_storage",
        installations=("yacloud",),
        alias_only_read=True,
    ),
    RpcNamespaceConfig(
        tag="LakehouseOperations", namespace="lakehouse_operations", installations=("yacloud",), alias_only_read=True
    ),
    RpcNamespaceConfig(
        tag="TrinoClusters", namespace="trino_clusters", installations=("yacloud",), alias_only_read=True
    ),
    RpcNamespaceConfig(tag="RestCatalogs", namespace="rest_catalogs", installations=("yacloud",)),
    RpcNamespaceConfig(
        tag="SparkClusters",
        namespace="spark_clusters",
        installations=("yacloud",),
        alias_only_read=True,
        excluded_routes=("/rpc/updateSparkCluster",),
    ),
    RpcNamespaceConfig(
        tag="SparkApplications",
        namespace="spark_applications",
        installations=("yacloud",),
        alias_only_read=True,
    ),
)


class InstallationMetadata(TypedDict):
    name: str
    namespaces: list[str]
    connectors: dict[str, ConnectorMeta]
    dataset_sources: dict[str, SourceMeta]
    charts: ChartMeta
    chart_factories: ChartFactoryMeta
    wizard: NotRequired[WizardContractMeta]


class Metadata(TypedDict):
    installations: dict[str, InstallationMetadata]
    dashboard: NotRequired[DashboardContractMeta]
    dataset_read: NotRequired[DatasetReadContractMeta]
    dataset_data: NotRequired[DatasetDataContractMeta]
    chart_data: NotRequired[ChartDataContractMeta]
    permissions: NotRequired[PermissionsContractMeta]
    entry_move: NotRequired[EntryMoveContractMeta]
    entry_revisions: NotRequired[EntryRevisionsContractMeta]
    entry_state: NotRequired[EntryStateContractMeta]
    html_page: NotRequired[HtmlPageContractMeta]
    screenshot: NotRequired[ScreenshotContractMeta]
    rpc_namespaces: NotRequired[dict[str, RpcNamespaceContractMeta]]


def _string_object_dict(value: object, *, context: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError(f"{context} must be an object")
    result: dict[str, object] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            raise TypeError(f"{context} contains a non-string key")
        result[key] = item
    return result


def _schema_dict(value: object, *, context: str) -> dict[str, dict[str, object]]:
    raw = _string_object_dict(value, context=context)
    result: dict[str, dict[str, object]] = {}
    for key, item in raw.items():
        if not isinstance(item, dict):
            raise TypeError(f"{context}.{key} must be an object")
        result[key] = _string_object_dict(item, context=f"{context}.{key}")
    return result


def _without_schema_property(schema: dict[str, object], field: str, *, context: str) -> dict[str, object]:
    properties = _string_object_dict(schema.get("properties"), context=f"{context}.properties")
    if field not in properties:
        return schema
    del properties[field]
    result = {**schema, "properties": properties}
    if "required" in schema:
        result["required"] = [
            name for name in _string_list(schema["required"], context=f"{context}.required") if name != field
        ]
    return result


def _string_list(value: object, *, context: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise TypeError(f"{context} must be a list of strings")
    return list(value)


def _string_mapping(value: object, *, context: str) -> dict[str, str]:
    raw = _string_object_dict(value, context=context)
    result: dict[str, str] = {}
    for key, item in raw.items():
        if not isinstance(item, str):
            raise TypeError(f"{context}.{key} must be a string")
        result[key] = item
    return result


def _load_json(path: Path) -> dict[str, object]:
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise TypeError(f"{path} did not contain a JSON object")
    return _string_object_dict(data, context=str(path))


def _schemas(spec: Mapping[str, object]) -> dict[str, dict[str, object]]:
    components = _string_object_dict(spec.get("components"), context="components")
    return _schema_dict(components.get("schemas"), context="components.schemas")


def _ref_name(ref: str) -> str:
    return ref.removeprefix("#/components/schemas/")


def _schema_ref_name(value: object, *, context: str) -> str:
    schema = _string_object_dict(value, context=context)
    ref = schema.get("$ref")
    if not isinstance(ref, str) or not ref.startswith(_SCHEMA_REF_PREFIX):
        raise ValueError(f"{context} must contain a local schema $ref")
    name = ref.removeprefix(_SCHEMA_REF_PREFIX)
    if not name or "/" in name:
        raise ValueError(f"{context} contains unsupported schema $ref {ref!r}")
    return name


def _schema_refs(value: object) -> set[str]:
    return {name for name, _ in _schema_refs_with_pointers(value, pointer="")}


def _schema_refs_with_pointers(value: object, *, pointer: str) -> list[tuple[str, str]]:
    if isinstance(value, list):
        return [
            ref
            for index, item in enumerate(value)
            for ref in _schema_refs_with_pointers(item, pointer=_schema_pointer(pointer, index))
        ]
    if not isinstance(value, dict):
        return []
    refs = (
        [(_schema_ref_name(value, context="schema node"), _schema_pointer(pointer, "$ref"))] if "$ref" in value else []
    )
    for key, child in sorted(value.items()):
        if key in _SCHEMA_NAMED_MAP_KEYS and isinstance(child, dict):
            for name, schema in sorted(child.items()):
                refs.extend(
                    _schema_refs_with_pointers(schema, pointer=_schema_pointer(_schema_pointer(pointer, key), name))
                )
        elif key in {"additionalProperties", "allOf", "anyOf", "items", "oneOf", "prefixItems"}:
            refs.extend(_schema_refs_with_pointers(child, pointer=_schema_pointer(pointer, key)))
    return refs


def _canonical_json(value: JsonValue) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _deduplicate_sorted_json(values: list[JsonValue]) -> list[JsonValue]:
    by_json = {_canonical_json(value): value for value in values}
    return [by_json[key] for key in sorted(by_json)]


def _json_pointer_token(value: str) -> str:
    return value.replace("~", "~0").replace("/", "~1")


def _schema_pointer(pointer: str, key: str | int) -> str:
    return f"{pointer}/{_json_pointer_token(str(key))}"


def mutually_exclusive_properties(schema: Mapping[str, object], *, pointer: str, contract: str) -> tuple[str, ...]:
    """Return the optional properties that ``not: {required: [...]}`` forbids from appearing together."""
    if "not" not in schema:
        return ()
    negated = schema["not"]
    names = negated.get("required") if isinstance(negated, Mapping) and set(negated) == {"required"} else None
    properties = schema.get("properties")
    required = schema.get("required")
    if (
        not isinstance(names, list)
        or len(names) < 2
        or len(set(names)) != len(names)
        or not isinstance(properties, Mapping)
        or any(name not in properties for name in names)
        or (isinstance(required, list) and any(name in required for name in names))
    ):
        raise ValueError(
            f"Unsupported behavior-bearing {contract} schema feature at {_schema_pointer(pointer, 'not')}: "
            "only not.required over two or more declared optional properties is supported"
        )
    return tuple(names)


def _wizard_schema_feature_state(key: str) -> _WizardSchemaFeatureState:
    if key.startswith("x-datalens-"):
        return _WizardSchemaFeatureState.SEMANTIC_UNSUPPORTED
    if key.startswith("x-"):
        return _WizardSchemaFeatureState.DOCUMENTATION_ONLY
    return _WIZARD_SCHEMA_FEATURE_POLICY.get(key, _WizardSchemaFeatureState.SEMANTIC_UNSUPPORTED)


def _singleton_schema_values(value: object) -> dict[str, str]:
    if not isinstance(value, Mapping):
        return {}
    properties = value.get("properties")
    required = value.get("required")
    if not isinstance(properties, Mapping) or not isinstance(required, list):
        return {}
    result: dict[str, str] = {}
    for property_name in required:
        property_schema = properties.get(property_name) if isinstance(property_name, str) else None
        if not isinstance(property_schema, Mapping):
            continue
        enum = property_schema.get("enum")
        if isinstance(enum, list) and len(enum) == 1:
            result[property_name] = _canonical_json(enum[0])
    return result


def _one_of_is_provably_disjoint(
    branches: list[object],
    *,
    component_schemas: Mapping[str, dict[str, object]] | None,
) -> bool:
    resolved: list[Mapping[str, object]] = []
    for branch in branches:
        seen: set[str] = set()
        while isinstance(branch, Mapping) and "$ref" in branch:
            if component_schemas is None:
                return False
            name = _schema_ref_name(branch, context="oneOf branch")
            if name in seen:
                return False
            seen.add(name)
            branch = component_schemas.get(name)
        if not isinstance(branch, Mapping):
            return False
        resolved.append(branch)

    singleton_values = [_singleton_schema_values(branch) for branch in resolved]
    common_keys = set.intersection(*(set(values) for values in singleton_values)) if singleton_values else set()
    if any(len({values[key] for values in singleton_values}) == len(branches) for key in common_keys):
        return True
    primitive_types: list[frozenset[str]] = []
    for branch in resolved:
        raw_type = branch.get("type")
        values = frozenset(raw_type if isinstance(raw_type, list) else [raw_type])
        if not values or not all(isinstance(item, str) for item in values):
            return False
        if "number" in values:
            values = values | {"integer"}
        primitive_types.append(values)
    return all(
        left.isdisjoint(right) for index, left in enumerate(primitive_types) for right in primitive_types[index + 1 :]
    )


def _all_of_property_variants(
    value: object,
    *,
    schemas: Mapping[str, dict[str, object]],
    pointer: str,
    contract: str,
    seen: frozenset[str] = frozenset(),
) -> list[dict[str, object]]:
    if not isinstance(value, Mapping):
        return [{}]
    if value.get("additionalProperties") is False:
        raise ValueError(
            f"Unsupported behavior-bearing {contract} schema feature at "
            f"{_schema_pointer(pointer, 'additionalProperties')}: allOf cannot merge a closed object branch"
        )
    if contract.startswith("tagged RPC ") and value.get("additionalProperties") is True:
        raise ValueError(
            f"Unsupported behavior-bearing {contract} schema feature at "
            f"{_schema_pointer(pointer, 'additionalProperties')}: allOf cannot merge an open map branch"
        )
    if contract.startswith("tagged RPC ") and isinstance(value.get("additionalProperties"), Mapping):
        raise ValueError(
            f"Unsupported behavior-bearing {contract} schema feature at "
            f"{_schema_pointer(pointer, 'additionalProperties')}: allOf cannot merge a typed map branch"
        )
    ref = value.get("$ref")
    if isinstance(ref, str):
        name = _ref_name(ref)
        if name in seen:
            return [{}]
        target = schemas.get(name)
        return _all_of_property_variants(
            target,
            schemas=schemas,
            pointer=f"/schemas/{_json_pointer_token(name)}",
            contract=contract,
            seen=seen | {name},
        )
    for union_key in ("oneOf", "anyOf"):
        branches = value.get(union_key)
        if isinstance(branches, list):
            return [
                variant
                for index, branch in enumerate(branches)
                for variant in _all_of_property_variants(
                    branch,
                    schemas=schemas,
                    pointer=_schema_pointer(_schema_pointer(pointer, union_key), index),
                    contract=contract,
                    seen=seen,
                )
            ]
    properties = value.get("properties")
    own = (
        {name: schema for name, schema in properties.items() if isinstance(name, str)}
        if isinstance(properties, Mapping)
        else {}
    )
    branches = value.get("allOf")
    if not isinstance(branches, list):
        return [own]
    combinations = [own]
    for index, branch in enumerate(branches):
        combinations = [
            {**left, **right}
            for left in combinations
            for right in _all_of_property_variants(
                branch,
                schemas=schemas,
                pointer=_schema_pointer(_schema_pointer(pointer, "allOf"), index),
                contract=contract,
                seen=seen,
            )
        ]
    return combinations


def _all_of_open_map_pointer(
    value: object,
    *,
    schemas: Mapping[str, dict[str, object]],
    pointer: str,
    seen: frozenset[str] = frozenset(),
) -> str | None:
    if not isinstance(value, Mapping):
        return None
    additional = value.get("additionalProperties")
    properties = value.get("properties")
    if additional is True or isinstance(additional, Mapping) or (additional is None and not properties):
        return _schema_pointer(pointer, "additionalProperties")
    ref = value.get("$ref")
    if isinstance(ref, str):
        name = _ref_name(ref)
        if name in seen:
            return None
        return _all_of_open_map_pointer(
            schemas.get(name),
            schemas=schemas,
            pointer=f"/schemas/{_json_pointer_token(name)}",
            seen=seen | {name},
        )
    for key in ("allOf", "oneOf", "anyOf"):
        branches = value.get(key)
        if isinstance(branches, list):
            for index, branch in enumerate(branches):
                location = _all_of_open_map_pointer(
                    branch,
                    schemas=schemas,
                    pointer=_schema_pointer(_schema_pointer(pointer, key), index),
                    seen=seen,
                )
                if location is not None:
                    return location
    return None


def _audit_tagged_rpc_pattern(pattern: str, *, pointer: str, contract: str) -> None:
    if not contract.startswith("tagged RPC "):
        return
    try:
        re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"Unsupported tagged RPC pattern at {pointer}: invalid regular expression") from exc

    in_character_class = False
    escaped = False
    for index, character in enumerate(pattern):
        if escaped:
            if character in "dDwWsSbBAZN" and not (character in {"d", "S"} and not in_character_class):
                raise ValueError(
                    f"Unsupported tagged RPC pattern at {pointer}: escape \\{character} has different "
                    "semantics in Python and ECMAScript regular expressions"
                )
            escaped = False
            continue
        if character == "\\":
            escaped = True
            continue
        if in_character_class:
            if character == "]":
                in_character_class = False
            continue
        if character == "[":
            in_character_class = True
            continue
        if pattern.startswith(("(?P", "(?#", "(?>"), index) or re.match(r"\(\?[aiLmsux-]+\)", pattern[index:]):
            raise ValueError(f"Unsupported tagged RPC pattern at {pointer}: Python-only regular expression construct")
        if pattern[index : index + 2] in {"*+", "++", "?+", "}+"}:
            raise ValueError(f"Unsupported tagged RPC pattern at {pointer}: Python-only possessive quantifier")


def _pydantic_pattern(pattern: str, *, contract: str) -> str:
    r"""Translate a published ECMAScript pattern for the Rust engine behind ``Field(pattern=...)``.

    Only Wizard encodes the ``/i`` flag in the pattern text. All three contracts use ASCII ``\d``,
    which Rust would otherwise match against every Unicode digit.
    """
    flags = ""
    if contract == "Wizard" and pattern.endswith("$/i"):
        flags = "(?i)"
        pattern = pattern.removesuffix("/i")
    result: list[str] = []
    escaped = False
    in_character_class = False
    for character in pattern:
        if escaped:
            if character == "d":
                result.append("0-9" if in_character_class else "[0-9]")
            else:
                result.append(f"\\{character}")
            escaped = False
            continue
        if character == "\\":
            escaped = True
            continue
        if character == "[":
            in_character_class = True
        elif character == "]":
            in_character_class = False
        result.append(character)
    if escaped:
        result.append("\\")
    return flags + "".join(result)


def unicode_sensitive_escape(pattern: str) -> str | None:
    r"""Return the first class escape that Rust widens to Unicode while ECMAScript keeps it ASCII, except ``\d``."""
    escaped = False
    for character in pattern:
        if escaped:
            if character in "DwWbB":
                return f"\\{character}"
            escaped = False
        elif character == "\\":
            escaped = True
    return None


def pydantic_rejects_pattern(pattern: str) -> bool:
    """Compile with the engine behind ``Field(pattern=...)``; it lacks look-around and backreferences."""
    try:
        TypeAdapter(Annotated[str, Field(pattern=pattern)])
    except SchemaError:
        return True
    return False


def _python_tagged_rpc_pattern(pattern: str) -> str:
    """Translate supported ECMAScript regex escapes to Python equivalents."""
    result: list[str] = []
    escaped = False
    in_character_class = False
    for character in pattern:
        if escaped:
            if character == "d" and not in_character_class:
                result.append("[0-9]")
            elif character == "S" and not in_character_class:
                result.append(r"[^\u0009-\u000d\u0020\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]")
            else:
                result.append(f"\\{character}")
            escaped = False
            continue
        if character == "\\":
            escaped = True
            continue
        if character == "[":
            in_character_class = True
        elif character == "]":
            in_character_class = False
        if character == "$" and not in_character_class:
            result.append(r"\Z")
        else:
            result.append(character)
    if escaped:
        result.append("\\")
    return "".join(result)


def _audit_pydantic_schema_features(
    value: object,
    *,
    pointer: str,
    contract: str,
    require_provably_disjoint_one_of: bool,
    component_schemas: Mapping[str, dict[str, object]] | None = None,
    id_pattern_scope: Literal["root", "field"] | None = None,
) -> None:
    if not isinstance(value, Mapping):
        raise TypeError(f"{contract} schema node at {pointer} must be an object")

    for key in value:
        if not isinstance(key, str):
            raise TypeError(f"{contract} schema node at {pointer} contains a non-string key")
        state = _wizard_schema_feature_state(key)
        contract_extension = (
            (contract == "Wizard" and key in _WIZARD_SCHEMA_SUPPORTED_KEYS)
            or (contract == "Dashboard" and key in _DASHBOARD_SCHEMA_SUPPORTED_KEYS)
            or (contract == "getDatasetData" and key in _DATASET_DATA_SCHEMA_SUPPORTED_KEYS)
            or (contract == "getChartData" and key in _CHART_DATA_SCHEMA_SUPPORTED_KEYS)
            or (contract == "getRevisions" and key in _ENTRY_REVISIONS_SCHEMA_SUPPORTED_KEYS)
            or (contract == "entryState" and key in _ENTRY_STATE_SCHEMA_SUPPORTED_KEYS)
            or (contract == "HtmlPages" and key in _HTML_PAGE_SCHEMA_SUPPORTED_KEYS)
            or (contract == "Screenshots" and key in _SCREENSHOT_SCHEMA_SUPPORTED_KEYS)
            or (contract.startswith("tagged RPC ") and key in _TAGGED_RPC_SCHEMA_SUPPORTED_KEYS)
            or (contract == "Permissions" and key in _PERMISSIONS_SCHEMA_SUPPORTED_KEYS)
        )
        if state is _WizardSchemaFeatureState.SEMANTIC_UNSUPPORTED and not contract_extension:
            raise ValueError(
                f"Unsupported behavior-bearing {contract} schema feature at {_schema_pointer(pointer, key)}: {key}"
            )

    if "deprecated" in value and not isinstance(value["deprecated"], bool):
        raise ValueError(f"{contract} schema feature at {_schema_pointer(pointer, 'deprecated')} must be a boolean")

    ref = value.get("$ref")
    if "$ref" in value and not isinstance(ref, str):
        raise ValueError(f"{contract} schema feature at {_schema_pointer(pointer, '$ref')} must be a string")
    raw_type = value.get("type")
    schema_types = raw_type if isinstance(raw_type, list) else [raw_type]
    if "type" in value and (
        not schema_types
        or any(
            not isinstance(schema_type, str)
            or schema_type not in {"array", "boolean", "integer", "null", "number", "object", "string"}
            for schema_type in schema_types
        )
    ):
        raise ValueError(
            f"{contract} schema feature at {_schema_pointer(pointer, 'type')} must contain supported JSON Schema types"
        )
    if contract in _PYDANTIC_PATTERN_CONTRACTS:
        constraint_types = {
            "minimum": {"integer", "number", "null"},
            "maximum": {"integer", "number", "null"},
            "minLength": {"string", "null"},
            "pattern": {"string", "null"},
        }
        for constraint, allowed_types in constraint_types.items():
            if constraint in value and (
                "type" not in value
                or not set(schema_types) <= allowed_types
                or set(schema_types) == {"null"}
                or any(key in value for key in ("$ref", "allOf", "anyOf", "oneOf"))
            ):
                raise ValueError(
                    f"Unsupported behavior-bearing {contract} schema feature at "
                    f"{_schema_pointer(pointer, constraint)}: incompatible schema type or composition"
                )
        if "pattern" in value:
            pattern = value["pattern"]
            location = _schema_pointer(pointer, "pattern")
            if not isinstance(pattern, str):
                raise ValueError(f"{contract} schema feature at {location} must be a string")
            if contract != "Wizard":
                if "enum" in value:
                    raise ValueError(f"Unsupported {contract} pattern at {location}: constrained enum")
                if id_pattern_scope != "field" or raw_type != "string":
                    raise ValueError(f"Unsupported {contract} pattern at {location}: expected a direct plain string ID")
            pattern = _pydantic_pattern(pattern, contract=contract)
            if pydantic_rejects_pattern(pattern):
                raise ValueError(
                    f"Unsupported behavior-bearing {contract} schema feature at "
                    f"{location}: Pydantic cannot compile the regular expression"
                )
            widened_escape = unicode_sensitive_escape(pattern)
            if widened_escape is not None:
                raise ValueError(
                    f"Unsupported behavior-bearing {contract} schema feature at "
                    f"{location}: escape {widened_escape} matches Unicode in Pydantic "
                    "and ASCII in ECMAScript"
                )
            if contract != "Wizard" and not _ID_PATTERN_RE.fullmatch(pattern):
                raise ValueError(
                    f"Unsupported {contract} pattern at {location}: expected anchored, fixed-length ASCII ranges"
                )
    if contract == "getChartData" or contract.startswith("tagged RPC "):
        for composition_key in ("$ref", "anyOf", "oneOf"):
            if composition_key not in value:
                continue
            preserved_keys = {composition_key}
            if composition_key != "$ref":
                preserved_keys.add("discriminator")
            siblings = {
                key
                for key in value
                if key not in preserved_keys
                and _wizard_schema_feature_state(key) is not _WizardSchemaFeatureState.DOCUMENTATION_ONLY
            }
            if siblings:
                # Prefer the specific constraint pointer to a sibling type declaration.
                constraint = min(siblings, key=lambda key: (key == "type", key))
                raise ValueError(
                    f"Unsupported behavior-bearing {contract} schema feature at "
                    f"{_schema_pointer(pointer, constraint)}: {composition_key} sibling constraint"
                )
        actual_types = set(schema_types)
        constraints_by_type = {
            "minItems": {"array", "null"},
            "maxItems": {"array", "null"},
            "minLength": {"string", "null"},
            "maxLength": {"string", "null"},
            "pattern": {"string", "null"},
            "minimum": {"integer", "number", "null"},
            "maximum": {"integer", "number", "null"},
            "exclusiveMinimum": {"integer", "number", "null"},
        }
        for constraint, allowed_types in constraints_by_type.items():
            if constraint in value and (
                "type" not in value or not actual_types <= allowed_types or actual_types == {"null"}
            ):
                raise ValueError(
                    f"Unsupported behavior-bearing {contract} schema feature at "
                    f"{_schema_pointer(pointer, constraint)}: incompatible schema type"
                )
        pattern = value.get("pattern")
        if "pattern" in value and not isinstance(pattern, str):
            raise ValueError(f"{contract} schema feature at {_schema_pointer(pointer, 'pattern')} must be a string")
        if isinstance(pattern, str):
            _audit_tagged_rpc_pattern(pattern, pointer=_schema_pointer(pointer, "pattern"), contract=contract)
    required = value.get("required")
    if "required" in value and (not isinstance(required, list) or any(not isinstance(name, str) for name in required)):
        raise ValueError(f"{contract} schema feature at {_schema_pointer(pointer, 'required')} must be a string list")
    mutually_exclusive_properties(value, pointer=pointer, contract=contract)
    if "writeOnly" in value and not isinstance(value["writeOnly"], bool):
        raise ValueError(f"{contract} schema feature at {_schema_pointer(pointer, 'writeOnly')} must be a boolean")
    declared_properties = value.get("properties")
    if isinstance(required, list) and isinstance(declared_properties, Mapping):
        for name in required:
            property_schema = declared_properties.get(name)
            if isinstance(property_schema, Mapping) and property_schema.get("writeOnly") is True:
                raise ValueError(
                    f"Unsupported behavior-bearing {contract} schema feature at "
                    f"{_schema_pointer(_schema_pointer(_schema_pointer(pointer, 'properties'), name), 'writeOnly')}: "
                    "a required write-only property cannot be absent from read models"
                )

    enum = value.get("enum")
    if "enum" in value and (
        not isinstance(enum, list)
        or not enum
        or any(item is not None and not isinstance(item, (str, bool, int, float)) for item in enum)
    ):
        raise ValueError(f"{contract} schema enum at {_schema_pointer(pointer, 'enum')} must contain JSON scalars")
    if contract.startswith("tagged RPC ") and isinstance(enum, list) and "type" in value:
        for item in enum:
            if item is None:
                item_types = {"null"}
            elif isinstance(item, bool):
                item_types = {"boolean"}
            elif isinstance(item, int):
                item_types = {"integer", "number"}
            elif isinstance(item, float):
                item_types = {"number"}
                if item.is_integer():
                    item_types.add("integer")
            else:
                item_types = {"string"}
            if set(schema_types).isdisjoint(item_types):
                raise ValueError(
                    f"Unsupported behavior-bearing {contract} schema feature at "
                    f"{_schema_pointer(pointer, 'enum')}: enum value has an incompatible schema type"
                )
    if (
        (contract in _PYDANTIC_PATTERN_CONTRACTS or contract.startswith("tagged RPC "))
        and isinstance(enum, list)
        and isinstance(raw_type, list)
    ):
        for constraint in ("minLength", "maxLength", "pattern", "minimum", "maximum"):
            if constraint in value:
                raise ValueError(
                    f"Unsupported behavior-bearing {contract} schema feature at "
                    f"{_schema_pointer(pointer, constraint)}: constrained enum with a type array"
                )

    for constraint in ("maxItems", "maxLength", "minItems", "minLength"):
        constraint_value = value.get(constraint)
        if constraint in value and (
            not isinstance(constraint_value, int) or isinstance(constraint_value, bool) or constraint_value < 0
        ):
            raise ValueError(
                f"{contract} schema feature at {_schema_pointer(pointer, constraint)} must be a non-negative integer"
            )
    minimum = value.get("minimum")
    if "minimum" in value and (not isinstance(minimum, (int, float)) or isinstance(minimum, bool)):
        raise ValueError(f"{contract} schema feature at {_schema_pointer(pointer, 'minimum')} must be a number")
    maximum = value.get("maximum")
    if "maximum" in value and (not isinstance(maximum, (int, float)) or isinstance(maximum, bool)):
        raise ValueError(f"{contract} schema feature at {_schema_pointer(pointer, 'maximum')} must be a number")
    exclusive_minimum = value.get("exclusiveMinimum")
    if "exclusiveMinimum" in value and (
        not isinstance(exclusive_minimum, (int, float)) or isinstance(exclusive_minimum, bool)
    ):
        raise ValueError(
            f"{contract} schema feature at {_schema_pointer(pointer, 'exclusiveMinimum')} must be a number"
        )

    discriminator = value.get("discriminator")
    if "discriminator" in value:
        if not isinstance(discriminator, Mapping) or not isinstance(discriminator.get("propertyName"), str):
            raise ValueError(
                f"{contract} schema feature at {_schema_pointer(pointer, 'discriminator')} "
                "must contain a string propertyName"
            )
        mapping = discriminator.get("mapping")
        if mapping is not None and (
            not isinstance(mapping, Mapping)
            or any(not isinstance(tag, str) or not isinstance(ref_value, str) for tag, ref_value in mapping.items())
        ):
            raise ValueError(
                f"{contract} schema feature at {_schema_pointer(pointer, 'discriminator')}/mapping "
                "must map strings to schema references"
            )

    additional = value.get("additionalProperties")
    if "additionalProperties" in value and not isinstance(additional, (bool, Mapping)):
        raise ValueError(
            f"{contract} schema feature at {_schema_pointer(pointer, 'additionalProperties')} "
            "must be a boolean or schema"
        )
    properties = value.get("properties")
    if (
        contract.startswith("tagged RPC ")
        and (additional is False or isinstance(additional, Mapping))
        and raw_type != "object"
        and not (isinstance(raw_type, list) and "object" in raw_type)
        and not (raw_type is None and isinstance(properties, Mapping) and properties)
    ):
        raise ValueError(
            f"Unsupported behavior-bearing {contract} schema feature at "
            f"{_schema_pointer(pointer, 'additionalProperties')}: constrained map requires an object type"
        )
    if isinstance(additional, Mapping) and isinstance(properties, Mapping) and properties:
        raise ValueError(
            f"Unsupported behavior-bearing {contract} schema feature at "
            f"{_schema_pointer(pointer, 'additionalProperties')}: typed extras on an object with named properties"
        )
    if contract.startswith("tagged RPC ") and additional is True and isinstance(properties, Mapping) and properties:
        raise ValueError(
            f"Unsupported behavior-bearing {contract} schema feature at "
            f"{_schema_pointer(pointer, 'additionalProperties')}: open extras on an object with named properties"
        )
    for map_key in ("properties",):
        children = value.get(map_key)
        if map_key not in value:
            continue
        if not isinstance(children, Mapping):
            raise ValueError(f"{contract} schema feature at {_schema_pointer(pointer, map_key)} must be an object")
        python_fields: dict[str, str] = {}
        for name, child in children.items():
            if not isinstance(name, str):
                raise TypeError(
                    f"{contract} schema map at {_schema_pointer(pointer, map_key)} contains a non-string key"
                )
            if contract.startswith("tagged RPC "):
                python_name = _wizard_python_field_name(name)
                if contract == "tagged RPC SharedEntry" and name == "copy":
                    python_name = "copy_"
                if not python_name.isidentifier() or python_name.startswith("_"):
                    raise ValueError(
                        f"Unsupported behavior-bearing {contract} schema feature at "
                        f"{_schema_pointer(_schema_pointer(pointer, map_key), name)}: "
                        f"wire property {name!r} has an unusable Python field name {python_name!r}"
                    )
                if python_name.startswith("model_") or hasattr(BaseModel, python_name):
                    raise ValueError(
                        f"Unsupported behavior-bearing {contract} schema feature at "
                        f"{_schema_pointer(_schema_pointer(pointer, map_key), name)}: "
                        f"wire property {name!r} shadows Pydantic member {python_name!r}"
                    )
                previous = python_fields.get(python_name)
                if previous is not None:
                    raise ValueError(
                        f"Unsupported behavior-bearing {contract} schema feature at "
                        f"{_schema_pointer(_schema_pointer(pointer, map_key), name)}: "
                        f"wire properties {previous!r} and {name!r} both normalize to Python field {python_name!r}"
                    )
                python_fields[python_name] = name
            # Only a plain object emits its direct ID properties unchanged. Never
            # propagate this permission through references or union branches.
            direct_id = (
                id_pattern_scope == "root"
                and name.endswith("Id")
                and raw_type == "object"
                and not {"$ref", "enum", "allOf", "anyOf", "oneOf", "items", "prefixItems"}.intersection(value)
            )
            _audit_pydantic_schema_features(
                child,
                pointer=_schema_pointer(_schema_pointer(pointer, map_key), name),
                contract=contract,
                require_provably_disjoint_one_of=require_provably_disjoint_one_of,
                component_schemas=component_schemas,
                id_pattern_scope="field" if direct_id else None,
            )

    items = value.get("items")
    if "items" not in value:
        pass
    elif isinstance(items, Mapping):
        _audit_pydantic_schema_features(
            items,
            pointer=_schema_pointer(pointer, "items"),
            contract=contract,
            require_provably_disjoint_one_of=require_provably_disjoint_one_of,
            component_schemas=component_schemas,
        )
    elif not (contract.startswith("tagged RPC ") and "prefixItems" in value and isinstance(items, bool)):
        raise ValueError(f"{contract} schema feature at {_schema_pointer(pointer, 'items')} must be a schema")

    additional_schema = value.get("additionalProperties")
    if isinstance(additional_schema, Mapping):
        _audit_pydantic_schema_features(
            additional_schema,
            pointer=_schema_pointer(pointer, "additionalProperties"),
            contract=contract,
            require_provably_disjoint_one_of=require_provably_disjoint_one_of,
            component_schemas=component_schemas,
        )

    for list_key in ("allOf", "anyOf", "oneOf", "prefixItems"):
        children = value.get(list_key)
        if list_key not in value:
            continue
        if not isinstance(children, list) or not children:
            raise ValueError(
                f"{contract} schema feature at {_schema_pointer(pointer, list_key)} must be a non-empty list"
            )
        if (
            list_key == "oneOf"
            and require_provably_disjoint_one_of
            and not _one_of_is_provably_disjoint(children, component_schemas=component_schemas)
        ):
            raise ValueError(
                f"Unsupported behavior-bearing {contract} schema feature at "
                f"{_schema_pointer(pointer, list_key)}: oneOf branches are not provably disjoint"
            )
        if list_key == "allOf" and contract.startswith("tagged RPC "):
            if raw_type is not None and raw_type != "object" and raw_type != ["object"]:
                raise ValueError(
                    f"Unsupported behavior-bearing {contract} schema feature at "
                    f"{_schema_pointer(pointer, 'type')}: allOf parent constraint is not preserved by an object DTO"
                )
            if "enum" in value:
                raise ValueError(
                    f"Unsupported behavior-bearing {contract} schema feature at "
                    f"{_schema_pointer(pointer, 'enum')}: allOf parent constraint is not preserved by an object DTO"
                )
        prior_variants: list[dict[str, object]] = (
            [{name: schema for name, schema in properties.items() if isinstance(name, str)}]
            if list_key == "allOf" and contract.startswith("tagged RPC ") and isinstance(properties, Mapping)
            else [{}]
        )
        if (
            list_key == "allOf"
            and contract.startswith("tagged RPC ")
            and (additional is True or isinstance(additional, Mapping))
        ):
            map_kind = "open" if additional is True else "typed"
            raise ValueError(
                f"Unsupported behavior-bearing {contract} schema feature at "
                f"{_schema_pointer(pointer, 'additionalProperties')}: "
                f"allOf cannot merge a {map_kind} map branch"
            )
        for index, child in enumerate(children):
            child_pointer = _schema_pointer(_schema_pointer(pointer, list_key), index)
            if list_key == "allOf" and contract.startswith("tagged RPC ") and component_schemas is not None:
                child_variants = _all_of_property_variants(
                    child, schemas=component_schemas, pointer=child_pointer, contract=contract
                )
                if additional is False or isinstance(additional, Mapping):
                    parent_properties = set(properties) if isinstance(properties, Mapping) else set()
                    if any(set(variant) - parent_properties for variant in child_variants):
                        raise ValueError(
                            f"Unsupported behavior-bearing {contract} schema feature at "
                            f"{_schema_pointer(pointer, 'additionalProperties')}: "
                            "allOf introduces properties constrained by the parent"
                        )
                for prior in prior_variants:
                    for current in child_variants:
                        prior_python_fields = {_wizard_python_field_name(name): name for name in prior}
                        for name in sorted(current):
                            python_name = _wizard_python_field_name(name)
                            previous = prior_python_fields.get(python_name)
                            if previous is not None and previous != name:
                                location = (
                                    _schema_pointer(_schema_pointer(child_pointer, "properties"), name)
                                    if isinstance(child, Mapping) and isinstance(child.get("properties"), Mapping)
                                    else child_pointer
                                )
                                raise ValueError(
                                    f"Unsupported behavior-bearing {contract} schema feature at {location}: "
                                    f"wire properties {previous!r} and {name!r} "
                                    f"both normalize to Python field {python_name!r}"
                                )
                        for name in sorted(prior.keys() & current.keys()):
                            if _normalize_wizard_schema(prior[name]) != _normalize_wizard_schema(current[name]):
                                location = (
                                    _schema_pointer(_schema_pointer(child_pointer, "properties"), name)
                                    if isinstance(child, Mapping) and isinstance(child.get("properties"), Mapping)
                                    else child_pointer
                                )
                                raise ValueError(
                                    f"Unsupported behavior-bearing {contract} schema feature at {location}: "
                                    f"allOf overlaps property {name!r} with a different definition"
                                )
                prior_variants = [{**prior, **current} for prior in prior_variants for current in child_variants]
            if list_key == "allOf" and isinstance(child, Mapping):
                unsupported_merge_keys = {
                    key
                    for key in child
                    if (
                        _wizard_schema_feature_state(str(key)) is _WizardSchemaFeatureState.SUPPORTED
                        or (contract == "Wizard" and key in _WIZARD_SCHEMA_SUPPORTED_KEYS)
                        or (contract == "Dashboard" and key in _DASHBOARD_SCHEMA_SUPPORTED_KEYS)
                        or (contract == "getDatasetData" and key in _DATASET_DATA_SCHEMA_SUPPORTED_KEYS)
                        or (contract == "getChartData" and key in _CHART_DATA_SCHEMA_SUPPORTED_KEYS)
                        or (contract == "getRevisions" and key in _ENTRY_REVISIONS_SCHEMA_SUPPORTED_KEYS)
                        or (contract == "entryState" and key in _ENTRY_STATE_SCHEMA_SUPPORTED_KEYS)
                        or (contract == "Screenshots" and key in _SCREENSHOT_SCHEMA_SUPPORTED_KEYS)
                        or (contract == "HtmlPages" and key in _HTML_PAGE_SCHEMA_SUPPORTED_KEYS)
                        or (contract == "Permissions" and key in _PERMISSIONS_SCHEMA_SUPPORTED_KEYS)
                    )
                    and key not in {"$ref", "properties", "required", "type"}
                    and not (contract.startswith("tagged RPC ") and key in {"anyOf", "oneOf"})
                }
                if unsupported_merge_keys:
                    key = min(str(item) for item in unsupported_merge_keys)
                    raise ValueError(
                        f"Unsupported behavior-bearing {contract} schema feature at "
                        f"{_schema_pointer(child_pointer, key)}: allOf constraint merging"
                    )
            _audit_pydantic_schema_features(
                child,
                pointer=child_pointer,
                contract=contract,
                require_provably_disjoint_one_of=require_provably_disjoint_one_of,
                component_schemas=component_schemas,
            )


def _audit_wizard_schema_features(value: object, *, pointer: str) -> None:
    _audit_pydantic_schema_features(
        value,
        pointer=pointer,
        contract="Wizard",
        require_provably_disjoint_one_of=True,
    )


def _audit_dashboard_schema_features(value: object, *, pointer: str) -> None:
    _audit_pydantic_schema_features(
        value,
        pointer=pointer,
        contract="Dashboard",
        require_provably_disjoint_one_of=False,
    )


def _normalize_wizard_schema(value: object, *, parent_key: str | None = None) -> JsonValue:
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, list):
        normalized = [_normalize_wizard_schema(item) for item in value]
        if parent_key in _SCHEMA_SET_LIKE_KEYS:
            return _deduplicate_sorted_json(normalized)
        if parent_key in _SCHEMA_MULTISET_KEYS:
            return sorted(normalized, key=_canonical_json)
        return normalized
    if not isinstance(value, Mapping):
        raise TypeError(f"Wizard schema contains unsupported value {type(value).__name__}")

    normalized_object: dict[str, JsonValue] = {}
    for key, child in sorted(value.items()):
        if not isinstance(key, str):
            raise TypeError("Wizard schema contains a non-string object key")
        if parent_key not in _SCHEMA_NAMED_MAP_KEYS and (
            _wizard_schema_feature_state(key) is _WizardSchemaFeatureState.DOCUMENTATION_ONLY
        ):
            continue
        if key == "default" and parent_key not in _SCHEMA_NAMED_MAP_KEYS:
            normalized_object[key] = normalize_json_value(child, context="schema default")
        else:
            normalized_object[key] = _normalize_wizard_schema(child, parent_key=key)
    return normalized_object


def _route_schema(
    operation: dict[str, object],
    *,
    route: str,
    request: bool,
) -> tuple[str | None, bool]:
    if request:
        body = _string_object_dict(operation.get("requestBody"), context=f"{route}.post.requestBody")
        content = _string_object_dict(body.get("content"), context=f"{route}.post.requestBody.content")
        media = _string_object_dict(
            content.get("application/json"),
            context=f"{route}.post.requestBody.content.application/json",
        )
        schema = _string_object_dict(
            media.get("schema"),
            context=f"{route}.post.requestBody.content.application/json.schema",
        )
        return _schema_ref_name(schema, context=f"{route} request schema"), body.get("required") is True

    responses = _string_object_dict(operation.get("responses"), context=f"{route}.post.responses")
    response = _string_object_dict(responses.get("200"), context=f"{route}.post.responses.200")
    content = _string_object_dict(response.get("content"), context=f"{route}.post.responses.200.content")
    media = _string_object_dict(
        content.get("application/json"),
        context=f"{route}.post.responses.200.content.application/json",
    )
    schema = _string_object_dict(
        media.get("schema"),
        context=f"{route}.post.responses.200.content.application/json.schema",
    )
    ref = schema.get("$ref")
    if ref is None:
        return None, False
    return _schema_ref_name(schema, context=f"{route} result schema"), False


def _wizard_schema_dto_name(schema_name: str, *, read: bool = False) -> str:
    suffix = "ReadDTO" if read else "DTO"
    return f"{schema_name}{suffix}"


def _rpc_route_schema(
    operation: dict[str, object],
    *,
    route: str,
    name: str,
    request: bool,
    schemas: dict[str, dict[str, object]],
) -> tuple[str, bool]:
    """Extract a tagged JSON root without changing legacy inline-result handling."""

    context = f"{route} {'request' if request else 'result'} schema"
    try:
        if request:
            body = _string_object_dict(operation.get("requestBody"), context=f"{route}.post.requestBody")
            required = body.get("required", False)
            if not isinstance(required, bool):
                raise ValueError(f"{route}.post.requestBody.required must be a boolean")
        else:
            responses = _string_object_dict(operation.get("responses"), context=f"{route}.post.responses")
            body = _string_object_dict(responses.get("200"), context=f"{route}.post.responses.200")
            required = False
        content = _string_object_dict(body.get("content"), context=f"{context}.content")
        content_pointer = (
            f"/paths/{_json_pointer_token(route)}/post/{'requestBody' if request else 'responses/200'}/content"
        )
        unsupported = sorted(set(content) - {"application/json"})
        if unsupported:
            pointer = f"{content_pointer}/{_json_pointer_token(unsupported[0])}"
            raise ValueError(f"{route}: Unsupported tagged RPC media representation at {pointer}")
        if "application/json" not in content:
            raise ValueError(f"{route}: tagged RPC requires application/json at {content_pointer}")
        media = _string_object_dict(content.get("application/json"), context=f"{context}.content.application/json")
        schema = _string_object_dict(media.get("schema"), context=context)
    except TypeError as exc:
        raise ValueError(str(exc)) from exc

    normalized = _normalize_wizard_schema(schema)
    if isinstance(normalized, dict) and set(normalized) == {"$ref"}:
        return _schema_ref_name(schema, context=context), required

    root_name = _class_name(name, "Args" if request else "Result")
    existing = schemas.get(root_name)
    if existing is not None and _normalize_wizard_schema(existing) != normalized:
        raise ValueError(f"{context} inline root {root_name!r} collides with an existing component")
    schemas[root_name] = schema
    return root_name, required


def _is_transport_api_version_parameter(parameter: object, *, components: Mapping[str, object]) -> bool:
    if parameter != {"$ref": "#/components/parameters/ApiVersionHeader"}:
        return False
    component_parameters = components.get("parameters")
    if not isinstance(component_parameters, Mapping):
        return False
    header = component_parameters.get("ApiVersionHeader")
    if not isinstance(header, Mapping) or set(header) - {"description", "in", "name", "required", "schema"}:
        return False
    schema = header.get("schema")
    return (
        header.get("in") == "header"
        and header.get("name") == "x-dl-api-version"
        and header.get("required") is True
        and isinstance(schema, Mapping)
        and not (set(schema) - {"const", "description", "example", "type"})
        and schema.get("type") == "string"
        and schema.get("const") == API_VERSION
        and ("example" not in schema or schema["example"] == API_VERSION)
    )


def build_rpc_namespace_contract_meta(
    spec: Mapping[str, object],
    *,
    config: RpcNamespaceConfig,
) -> RpcNamespaceContractMeta | None:
    """Derive one tagged RPC namespace and its transitive schema closure."""

    paths = _string_object_dict(spec.get("paths"), context="paths")
    excluded_routes = frozenset(config.get("excluded_routes", ()))
    selected: list[tuple[str, str, dict[str, object], dict[str, object]]] = []
    http_methods = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
    for route in sorted(paths.keys() - excluded_routes):
        path_item = _string_object_dict(paths[route], context=route)
        for method in sorted(http_methods & path_item.keys()):
            operation = _string_object_dict(path_item[method], context=f"{route}.{method}")
            tags = _string_list(operation.get("tags", []), context=f"{route}.{method}.tags")
            if config["tag"] in tags and ("routes" not in config or route in config["routes"]):
                selected.append((route, method, path_item, operation))
    if not selected:
        return None
    if "routes" in config and {route for route, _, _, _ in selected} != set(config["routes"]):
        raise ValueError(f"tagged RPC {config['tag']} is missing required routes")

    components = _string_object_dict(spec.get("components", {}), context="components")
    schemas = _schema_dict(components.get("schemas", {}), context="components.schemas")
    if config["namespace"] == "spark_clusters":
        # REST catalog attachments are outside the existing SDK contract.
        for name in ("CreateSparkClusterArgs", "SparkCluster"):
            if name in schemas:
                schemas[name] = _without_schema_property(schemas[name], "catalogs", context=name)
    operations: dict[str, RpcOperationMeta] = {}
    root_contexts: dict[str, str] = {}
    overrides = config.get("operation_name_overrides", {})
    for route, method, path_item, operation in selected:
        if method != "post" or re.fullmatch(r"/rpc/[A-Za-z_][A-Za-z0-9_-]*", route) is None:
            raise ValueError(f"{route}.{method} tagged RPC must use POST /rpc/<operation>")
        version_header_seen = False
        for owner, source in (("", path_item), ("/post", operation)):
            if "parameters" not in source:
                continue
            pointer = f"/paths/{_json_pointer_token(route)}{owner}/parameters"
            parameters = source["parameters"]
            if not isinstance(parameters, list):
                raise ValueError(f"{route}: tagged RPC parameters must be an array at {pointer}")
            for index, parameter in enumerate(parameters):
                if version_header_seen or not _is_transport_api_version_parameter(parameter, components=components):
                    raise ValueError(f"{route}: Unsupported tagged RPC parameter at {pointer}/{index}")
                version_header_seen = True
        raw_name = overrides.get(route, operation.get("operationId", route.removeprefix("/rpc/")))
        if not isinstance(raw_name, str):
            raise ValueError(f"{route}.{method} RPC operation name must be a string")
        name = to_snake(raw_name)
        if not name.isidentifier() or keyword.iskeyword(name):
            raise ValueError(f"{route}.{method} has invalid RPC operation name {name!r}")
        if name in operations:
            raise ValueError(f"duplicate RPC operation name {name!r}: {operations[name]['route']} and {route}")
        request_schema, required = _rpc_route_schema(operation, route=route, name=name, request=True, schemas=schemas)
        result_schema, _ = _rpc_route_schema(operation, route=route, name=name, request=False, schemas=schemas)
        operations[name] = {
            "name": name,
            "method": method,
            "route": route,
            "request_schema": request_schema,
            "result_schema": result_schema,
            "request_body_required": required,
            "request_dto": _wizard_schema_dto_name(request_schema),
            "result_dto": _wizard_schema_dto_name(result_schema, read=True),
        }
        for root in (request_schema, result_schema):
            root_contexts.setdefault(root, f"{route} schema {root!r}")

    reached: set[str] = set()
    queue = sorted(root_contexts.items())
    normalized_schemas: dict[str, JsonValue] = {}
    while queue:
        name, context = queue.pop(0)
        if name in reached:
            continue
        schema = schemas.get(name)
        if schema is None:
            raise ValueError(f"{context} references missing component {name!r}")
        try:
            _audit_pydantic_schema_features(
                schema,
                pointer=f"/schemas/{_json_pointer_token(name)}",
                contract=f"tagged RPC {config['tag']}",
                require_provably_disjoint_one_of=True,
                component_schemas=schemas,
            )
            normalized = _normalize_wizard_schema(schema)
            refs = _schema_refs(normalized)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{context}: {exc}") from exc
        reached.add(name)
        normalized_schemas[name] = normalized
        queue.extend((ref, f"{context} via schema {name!r}") for ref in sorted(refs - reached))

    visited: set[str] = set()
    active: set[str] = set()

    def reject_recursive_schema(name: str) -> None:
        if name in visited:
            return
        active.add(name)
        pointer = f"/schemas/{_json_pointer_token(name)}"
        for referenced_name, reference_pointer in _schema_refs_with_pointers(normalized_schemas[name], pointer=pointer):
            if referenced_name in active:
                raise ValueError(f"Unsupported recursive tagged RPC schema reference at {reference_pointer}")
            reject_recursive_schema(referenced_name)
        active.remove(name)
        visited.add(name)

    for root in sorted(root_contexts):
        reject_recursive_schema(root)

    def union_request_branch_emits_model(branch: object, *, pointer: str) -> bool:
        if not isinstance(branch, Mapping):
            return False
        seen_refs: set[str] = set()
        while isinstance(branch.get("$ref"), str):
            name = _ref_name(cast(str, branch["$ref"]))
            if name in seen_refs:
                return False
            seen_refs.add(name)
            pointer = f"/schemas/{_json_pointer_token(name)}"
            branch = normalized_schemas[name]
            if not isinstance(branch, Mapping):
                return False
        all_of = branch.get("allOf")
        if isinstance(all_of, list):
            variants = _all_of_property_variants(
                branch,
                schemas=schemas,
                pointer=pointer,
                contract=f"tagged RPC {config['tag']}",
            )
            if len(variants) != 1:
                return False
            branch = variants[0]
        properties = branch.get("properties")
        additional = branch.get("additionalProperties")
        if not properties and (additional is True or isinstance(additional, Mapping)):
            raise ValueError(
                f"Unsupported behavior-bearing tagged RPC {config['tag']} schema feature at "
                f"{pointer}/additionalProperties: "
                "map request union branches do not emit DTOs with validation and payload methods"
            )
        raw_type = branch.get("type")
        return (
            (raw_type == "object" or raw_type == ["object"] or (raw_type is None and isinstance(properties, Mapping)))
            and "enum" not in branch
            and "oneOf" not in branch
            and "anyOf" not in branch
            and "items" not in branch
            and "prefixItems" not in branch
        )

    for rpc_operation in operations.values():
        request_root_name = rpc_operation["request_schema"]
        request_root_schema = normalized_schemas[request_root_name]
        seen_request_refs = {request_root_name}
        while isinstance(request_root_schema, Mapping):
            ref = request_root_schema.get("$ref")
            if not isinstance(ref, str):
                break
            request_root_name = _ref_name(ref)
            if request_root_name in seen_request_refs:
                break
            seen_request_refs.add(request_root_name)
            request_root_schema = normalized_schemas[request_root_name]
        if not isinstance(request_root_schema, Mapping):
            continue
        properties = request_root_schema.get("properties")
        additional = request_root_schema.get("additionalProperties")
        root_pointer = f"/schemas/{_json_pointer_token(request_root_name)}"
        all_of = request_root_schema.get("allOf")
        if (
            not isinstance(all_of, list)
            and not isinstance(request_root_schema.get("anyOf"), list)
            and not isinstance(request_root_schema.get("oneOf"), list)
            and not properties
            and (additional is None or additional is True or isinstance(additional, Mapping))
        ):
            raise ValueError(
                f"{rpc_operation['route']} request schema {request_root_name!r}: "
                f"Unsupported behavior-bearing tagged RPC {config['tag']} schema feature at "
                f"{root_pointer}/additionalProperties: "
                "map request roots do not emit a DTO with validation and payload methods"
            )
        raw_type = request_root_schema.get("type")
        if isinstance(all_of, list):
            variants = _all_of_property_variants(
                request_root_schema,
                schemas=schemas,
                pointer=root_pointer,
                contract=f"tagged RPC {config['tag']}",
            )
            if any(not variant for variant in variants):
                map_pointer = _all_of_open_map_pointer(request_root_schema, schemas=schemas, pointer=root_pointer)
                if map_pointer is not None:
                    raise ValueError(
                        f"{rpc_operation['route']} request schema {request_root_name!r}: "
                        f"Unsupported behavior-bearing tagged RPC {config['tag']} schema feature at "
                        f"{map_pointer}: map request roots do not emit DTOs that accept map entries"
                    )
            emits_model = len(variants) == 1
        else:
            union_branches = request_root_schema.get("anyOf")
            object_union = (
                isinstance(union_branches, list)
                and bool(union_branches)
                and all(
                    union_request_branch_emits_model(branch, pointer=f"{root_pointer}/anyOf/{index}")
                    for index, branch in enumerate(union_branches)
                )
            )
            emits_model = object_union or (
                (
                    raw_type == "object"
                    or raw_type == ["object"]
                    or (raw_type is None and isinstance(properties, Mapping))
                )
                and "enum" not in request_root_schema
                and "oneOf" not in request_root_schema
                and "anyOf" not in request_root_schema
                and "items" not in request_root_schema
                and "prefixItems" not in request_root_schema
            )
        if not emits_model:
            raise ValueError(
                f"{rpc_operation['route']} request schema {request_root_name!r}: "
                f"Unsupported behavior-bearing tagged RPC {config['tag']} schema at {root_pointer}: "
                "request root does not emit a DTO with validation and payload methods"
            )

    return {
        "tag": config["tag"],
        "namespace": config["namespace"],
        "alias_only_read": config.get("alias_only_read", False),
        "operations": dict(sorted(operations.items())),
        "roots": sorted(root_contexts),
        "schemas": dict(sorted(normalized_schemas.items())),
    }


def build_rpc_namespace_contracts(
    spec: Mapping[str, object],
    *,
    configs: Iterable[RpcNamespaceConfig],
) -> dict[str, RpcNamespaceContractMeta]:
    """Extract configured namespaces that are present in this installation."""

    contracts: dict[str, RpcNamespaceContractMeta] = {}
    namespaces: set[str] = set()
    for config in configs:
        namespace = config["namespace"]
        if namespace in namespaces:
            raise ValueError(f"duplicate RPC namespace configuration {namespace!r}")
        namespaces.add(namespace)
        contract = build_rpc_namespace_contract_meta(spec, config=config)
        if contract is not None:
            contracts[namespace] = contract
    return dict(sorted(contracts.items()))


def _singleton_union_variant_paths(
    schema: object,
    *,
    context: str,
    pointer: str,
) -> dict[str, str]:
    schema_object = _string_object_dict(_normalize_wizard_schema(schema), context=context)
    branches = schema_object.get("oneOf")
    if not isinstance(branches, list):
        raise ValueError(f"{context}.oneOf must be a list")

    variants: dict[str, str] = {}
    for index, branch in enumerate(branches):
        branch_object = _string_object_dict(branch, context=f"{context}.oneOf[{index}]")
        properties = _string_object_dict(
            branch_object.get("properties"),
            context=f"{context}.oneOf[{index}].properties",
        )
        type_schema = _string_object_dict(
            properties.get("type"),
            context=f"{context}.oneOf[{index}].properties.type",
        )
        enum = type_schema.get("enum")
        if not isinstance(enum, list) or len(enum) != 1 or not isinstance(enum[0], str):
            raise ValueError(f"{context}.oneOf[{index}].properties.type.enum must contain one string")
        tag = enum[0]
        if tag in variants:
            raise ValueError(f"{context} contains duplicate type tag {tag!r}")
        variants[tag] = f"{pointer}/oneOf/{index}"
    return dict(sorted(variants.items()))


def build_wizard_schema_meta(spec: Mapping[str, object]) -> WizardSchemaMeta:
    """Extract the API-v3 envelope and embedded Wizard V1 contract from OpenAPI."""

    paths = _string_object_dict(spec.get("paths"), context="paths")
    discovered_routes = {path for path in paths if "WizardChart" in path}
    if discovered_routes != set(_WIZARD_ROUTES):
        raise ValueError(
            f"Wizard routes differ from the expected contract: "
            f"expected {sorted(_WIZARD_ROUTES)}, got {sorted(discovered_routes)}"
        )
    route_meta: dict[str, WizardRouteMeta] = {}
    roots: set[str] = set()
    for route in _WIZARD_ROUTES:
        path_item = _string_object_dict(paths.get(route), context=route)
        operation = _string_object_dict(path_item.get("post"), context=f"{route}.post")
        request_schema, request_body_required = _route_schema(operation, route=route, request=True)
        assert request_schema is not None
        result_schema, _ = _route_schema(operation, route=route, request=False)
        roots.add(request_schema)
        if result_schema is not None:
            roots.add(result_schema)
        route_meta[route] = {
            "method": "post",
            "request_schema": request_schema,
            "result_schema": result_schema,
            "request_body_required": request_body_required,
            "request_dto": _wizard_schema_dto_name(request_schema),
            "result_dto": _wizard_schema_dto_name(result_schema, read=True) if result_schema is not None else None,
        }

    schemas = _schemas(spec)
    reached: set[str] = set()
    queue = sorted(roots)
    normalized_schemas: dict[str, JsonValue] = {}
    while queue:
        name = queue.pop(0)
        if name in reached:
            continue
        schema = schemas.get(name)
        if schema is None:
            raise ValueError(f"Wizard schema graph references missing component {name!r}")
        reached.add(name)
        _audit_wizard_schema_features(schema, pointer=f"/schemas/{_json_pointer_token(name)}")
        normalized_schemas[name] = _normalize_wizard_schema(schema)
        queue.extend(sorted(_schema_refs(schema) - reached - set(queue)))

    config = schemas.get("WizardV1ConfigSchema")
    if config is None:
        raise ValueError("Wizard schema graph does not contain WizardV1ConfigSchema")
    config_properties = _string_object_dict(
        config.get("properties"),
        context="WizardV1ConfigSchema.properties",
    )
    visualization_variants = _singleton_union_variant_paths(
        config_properties.get("visualization"),
        context="WizardV1ConfigSchema.properties.visualization",
        pointer="/schemas/WizardV1ConfigSchema/properties/visualization",
    )
    geo_layer_variants = _singleton_union_variant_paths(
        schemas.get("WizardV1GeolayerLayerSchema"),
        context="WizardV1GeolayerLayerSchema",
        pointer="/schemas/WizardV1GeolayerLayerSchema",
    )
    combined_layer_variants = _singleton_union_variant_paths(
        schemas.get("WizardV1CombinedChartLayerSchema"),
        context="WizardV1CombinedChartLayerSchema",
        pointer="/schemas/WizardV1CombinedChartLayerSchema",
    )

    wizard = schemas.get("WizardV1")
    if wizard is None:
        raise ValueError("Wizard schema graph does not contain WizardV1")
    wizard_properties = _string_object_dict(wizard.get("properties"), context="WizardV1.properties")
    version_schema = _string_object_dict(wizard_properties.get("version"), context="WizardV1.properties.version")
    version_enum = version_schema.get("enum")
    if (
        not isinstance(version_enum, list)
        or len(version_enum) != 1
        or not isinstance(version_enum[0], int)
        or isinstance(version_enum[0], bool)
    ):
        raise ValueError("WizardV1.properties.version.enum must contain one integer")

    info = _string_object_dict(spec.get("info"), context="info")
    api_version = info.get("version")
    if not isinstance(api_version, str):
        raise ValueError("info.version must be a string")

    inventory: WizardInventory = {
        "routes": len(route_meta),
        "roots": len(roots),
        "schemas": len(reached),
        "visualizations": len(visualization_variants),
        "geo_layers": len(geo_layer_variants),
        "combined_layers": len(combined_layer_variants),
    }
    return {
        "api_version": api_version,
        "wizard_version": version_enum[0],
        "routes": route_meta,
        "roots": sorted(roots),
        "schemas": dict(sorted(normalized_schemas.items())),
        "visualizations": sorted(visualization_variants),
        "geo_layers": sorted(geo_layer_variants),
        "combined_layers": sorted(combined_layer_variants),
        "visualization_variants": visualization_variants,
        "geo_layer_variants": geo_layer_variants,
        "combined_layer_variants": combined_layer_variants,
        "inventory": inventory,
    }


def build_dashboard_contract_meta(spec: Mapping[str, object]) -> DashboardContractMeta:
    """Extract the focused Dashboard V2 roots and their transitive schema closure."""

    schemas = _schemas(spec)
    missing_roots = sorted(set(_DASHBOARD_V2_ROOTS) - schemas.keys())
    if missing_roots:
        raise ValueError(f"Dashboard V2 contract is missing roots: {missing_roots}")

    reached: set[str] = set()
    queue = list(_DASHBOARD_V2_ROOTS)
    normalized_schemas: dict[str, JsonValue] = {}
    while queue:
        name = queue.pop(0)
        if name in reached:
            continue
        schema = schemas.get(name)
        if schema is None:
            raise ValueError(f"Dashboard V2 schema graph references missing component {name!r}")
        reached.add(name)
        _audit_dashboard_schema_features(schema, pointer=f"/schemas/{_json_pointer_token(name)}")
        normalized_schemas[name] = _normalize_wizard_schema(schema)
        queue.extend(sorted(_schema_refs(schema) - reached - set(queue)))

    return {
        "roots": list(_DASHBOARD_V2_ROOTS),
        "schemas": dict(sorted(normalized_schemas.items())),
    }


def build_entry_revisions_contract_meta(spec: Mapping[str, object]) -> EntryRevisionsContractMeta:
    paths = _string_object_dict(spec.get("paths"), context="paths")
    route_value = paths.get(_ENTRY_REVISIONS_ROUTE)
    if route_value is None:
        raise ValueError("getRevisions is missing from the installation specification")
    route = _string_object_dict(route_value, context=_ENTRY_REVISIONS_ROUTE)
    operation = _string_object_dict(route.get("post"), context=f"{_ENTRY_REVISIONS_ROUTE}.post")
    request_schema, _ = _route_schema(operation, route=_ENTRY_REVISIONS_ROUTE, request=True)
    result_schema, _ = _route_schema(operation, route=_ENTRY_REVISIONS_ROUTE, request=False)
    if (request_schema, result_schema) != _ENTRY_REVISIONS_ROOTS:
        raise ValueError(
            f"{_ENTRY_REVISIONS_ROUTE} must use {_ENTRY_REVISIONS_ROOTS!r}, got {(request_schema, result_schema)!r}"
        )

    schemas = _schemas(spec)
    reached: set[str] = set()
    queue = list(_ENTRY_REVISIONS_ROOTS)
    normalized_schemas: dict[str, JsonValue] = {}
    while queue:
        name = queue.pop(0)
        if name in reached:
            continue
        schema = schemas.get(name)
        if schema is None:
            raise ValueError(f"getRevisions schema graph references missing component {name!r}")
        normalized = _normalize_wizard_schema(schema)
        _audit_pydantic_schema_features(
            normalized,
            pointer=f"/schemas/{_json_pointer_token(name)}",
            contract="getRevisions",
            require_provably_disjoint_one_of=False,
        )
        reached.add(name)
        normalized_schemas[name] = normalized
        queue.extend(sorted(_schema_refs(normalized) - reached - set(queue)))
    return {
        "roots": list(_ENTRY_REVISIONS_ROOTS),
        "schemas": dict(sorted(normalized_schemas.items())),
    }


def _opaque_entry_state_data_schema(schema: JsonValue, *, schema_name: str) -> JsonValue:
    if not isinstance(schema, dict):
        raise ValueError(f"entryState schema {schema_name!r} must be an object")
    properties = schema.get("properties")
    data = properties.get("data") if isinstance(properties, dict) else None
    if not isinstance(properties, dict) or not isinstance(data, dict):
        raise ValueError(f"entryState schema {schema_name!r} must define a 'data' property")
    nullable = schema_name in _ENTRY_STATE_NULLABLE_DATA_SCHEMAS
    data_types = data.get("type")
    type_set = set(data_types) if isinstance(data_types, list) else {data_types}
    branches = data.get("anyOf")
    allowed_branches: list[JsonValue] = [
        {"$ref": f"{_SCHEMA_REF_PREFIX}{_DASHBOARD_STATE_SCHEMA}"},
        {"additionalProperties": True, "type": "object"},
    ]
    if nullable:
        allowed_branches.append({"type": "null"})
    if (
        type_set != ({"null", "object"} if nullable else {"object"})
        or not isinstance(branches, list)
        or sorted(_canonical_json(_open_schema_extras(branch)) for branch in branches)
        != sorted(_canonical_json(branch) for branch in allowed_branches)
    ):
        raise ValueError(
            f"entryState schema {schema_name!r} 'data' must be "
            f"{'a nullable' if nullable else 'an'} object of DashboardState or any object"
        )
    opaque: JsonValue = {"additionalProperties": True, "type": ["null", "object"] if nullable else "object"}
    return {**schema, "properties": {**properties, "data": opaque}}


def _open_schema_extras(value: JsonValue) -> JsonValue:
    """Spell ``additionalProperties: {}`` (any value) as ``true`` so open objects keep their named fields."""
    if isinstance(value, dict):
        return {
            key: True if key == "additionalProperties" and child == {} else _open_schema_extras(child)
            for key, child in value.items()
        }
    if isinstance(value, list):
        return [_open_schema_extras(_) for _ in value]
    return value


def _dashboard_state_components(schemas: Mapping[str, dict[str, object]]) -> dict[str, JsonValue]:
    """Split ``DashboardState`` into its ``__meta__`` object and the per-widget entry schema.

    The root mixes the reserved ``__meta__`` key with widget ids as free-form keys; the converter dispatches the
    keys, and each part is validated by a generated model.
    """
    schema = schemas.get(_DASHBOARD_STATE_SCHEMA)
    if schema is None:
        raise ValueError(f"entryState schema graph references missing component {_DASHBOARD_STATE_SCHEMA!r}")
    properties = schema.get("properties")
    meta = properties.get(_DASHBOARD_STATE_META_KEY) if isinstance(properties, Mapping) else None
    widget = schema.get("additionalProperties")
    if (
        schema.get("type") != "object"
        or not isinstance(properties, Mapping)
        or set(properties) != {_DASHBOARD_STATE_META_KEY}
        or not isinstance(meta, Mapping)
        or not isinstance(widget, Mapping)
        or schema.get("required") != [_DASHBOARD_STATE_META_KEY]
    ):
        raise ValueError(
            f"{_DASHBOARD_STATE_SCHEMA} must be an object with a required {_DASHBOARD_STATE_META_KEY!r} property "
            "and widget entries in additionalProperties"
        )
    return {
        _DASHBOARD_STATE_META_SCHEMA: _open_schema_extras(_normalize_wizard_schema(meta)),
        _DASHBOARD_STATE_WIDGET_SCHEMA: _open_schema_extras(_normalize_wizard_schema(widget)),
    }


def build_entry_state_contract_meta(spec: Mapping[str, object]) -> EntryStateContractMeta | None:
    """Build the getEntryState/createEntryState contract.

    The RPC ``data`` field stays an opaque object (any entry scope may store a state); the dashboard format comes
    from the ``DashboardState`` component as ``DashboardStateMeta`` and ``DashboardStateWidget`` roots.
    """
    paths = _string_object_dict(spec.get("paths"), context="paths")
    routes = {_ENTRY_STATE_GET_ROUTE: _ENTRY_STATE_GET_ROOTS, _ENTRY_STATE_CREATE_ROUTE: _ENTRY_STATE_CREATE_ROOTS}
    present = [route for route in routes if route in paths]
    if not present:
        return None
    if len(present) != len(routes):
        missing = sorted(set(routes) - set(present))
        raise ValueError(f"entry state routes must be published together, missing {missing!r}")
    for route, expected_roots in routes.items():
        operation = _string_object_dict(
            _string_object_dict(paths[route], context=route).get("post"), context=f"{route}.post"
        )
        request_schema, _ = _route_schema(operation, route=route, request=True)
        result_schema, _ = _route_schema(operation, route=route, request=False)
        if (request_schema, result_schema) != expected_roots:
            raise ValueError(f"{route} must use {expected_roots!r}, got {(request_schema, result_schema)!r}")

    schemas = _schemas(spec)
    derived = _dashboard_state_components(schemas)
    roots = (*_ENTRY_STATE_GET_ROOTS, *_ENTRY_STATE_CREATE_ROOTS, *_DASHBOARD_STATE_ROOTS)
    reached: set[str] = set()
    queue = list(roots)
    normalized_schemas: dict[str, JsonValue] = {}
    while queue:
        name = queue.pop(0)
        if name in reached:
            continue
        if name in derived:
            normalized = derived[name]
        else:
            schema = schemas.get(name)
            if schema is None:
                raise ValueError(f"entryState schema graph references missing component {name!r}")
            normalized = _open_schema_extras(_normalize_wizard_schema(schema))
        if name in _ENTRY_STATE_OPAQUE_DATA_SCHEMAS:
            normalized = _opaque_entry_state_data_schema(normalized, schema_name=name)
        _audit_pydantic_schema_features(
            normalized,
            pointer=f"/schemas/{_json_pointer_token(name)}",
            contract="entryState",
            require_provably_disjoint_one_of=False,
            id_pattern_scope="root" if name in _ENTRY_STATE_GET_ROOTS or name in _ENTRY_STATE_CREATE_ROOTS else None,
        )
        reached.add(name)
        normalized_schemas[name] = normalized
        queue.extend(sorted(_schema_refs(normalized) - reached - set(queue)))
    return {"roots": list(roots), "schemas": dict(sorted(normalized_schemas.items()))}


def build_entry_move_contract_meta(spec: Mapping[str, object]) -> EntryMoveContractMeta | None:
    paths = _string_object_dict(spec.get("paths"), context="paths")
    route_value = paths.get(_ENTRY_MOVE_ROUTE)
    if route_value is None:
        return None
    route = _string_object_dict(route_value, context=_ENTRY_MOVE_ROUTE)
    operation = _string_object_dict(route.get("post"), context=f"{_ENTRY_MOVE_ROUTE}.post")
    request_schema, _ = _route_schema(operation, route=_ENTRY_MOVE_ROUTE, request=True)
    result_schema, _ = _route_schema(operation, route=_ENTRY_MOVE_ROUTE, request=False)
    if request_schema != _ENTRY_MOVE_ROOTS[0] or result_schema != _ENTRY_MOVE_ROOTS[1]:
        raise ValueError(
            f"{_ENTRY_MOVE_ROUTE} must use {_ENTRY_MOVE_ROOTS[0]!r} and {_ENTRY_MOVE_ROOTS[1]!r}, "
            f"got {request_schema!r} and {result_schema!r}"
        )

    schemas = _schemas(spec)
    result = schemas.get(_ENTRY_MOVE_ROOTS[1])
    if result is None:
        raise ValueError(f"{_ENTRY_MOVE_ROUTE} is missing result schema {_ENTRY_MOVE_ROOTS[1]!r}")
    items = _string_object_dict(result.get("items"), context=f"{_ENTRY_MOVE_ROOTS[1]}.items")
    item_schema = _schema_ref_name(items, context=f"{_ENTRY_MOVE_ROOTS[1]}.items")
    if item_schema != _ENTRY_MOVE_ROOTS[2]:
        raise ValueError(f"{_ENTRY_MOVE_ROOTS[1]}.items must reference {_ENTRY_MOVE_ROOTS[2]!r}, got {item_schema!r}")

    reached: set[str] = set()
    queue = list(_ENTRY_MOVE_ROOTS)
    normalized_schemas: dict[str, JsonValue] = {}
    while queue:
        name = queue.pop(0)
        if name in reached:
            continue
        schema = schemas.get(name)
        if schema is None:
            raise ValueError(f"{_ENTRY_MOVE_ROUTE} schema graph references missing component {name!r}")
        normalized = _normalize_wizard_schema(schema)
        _audit_pydantic_schema_features(
            normalized,
            pointer=f"/schemas/{_json_pointer_token(name)}",
            contract="moveFolderEntry",
            require_provably_disjoint_one_of=False,
        )
        reached.add(name)
        normalized_schemas[name] = normalized
        queue.extend(sorted(_schema_refs(normalized) - reached - set(queue)))
    return {
        "roots": list(_ENTRY_MOVE_ROOTS),
        "schemas": dict(sorted(normalized_schemas.items())),
    }


def _expect_dataset_read(path: str, actual: object, expected: object) -> None:
    # Defaults must distinguish a missing key from null, and false from 0.
    if actual != expected or type(actual) is not type(expected):
        raise ValueError(f"{path}: expected {expected!r}, got {actual!r}")


class _DatasetReadSchema:
    """Follow only properties consumed by the typed views, keeping a diagnostic path."""

    def __init__(
        self,
        schemas: dict[str, dict[str, object]],
        value: object,
        path: str,
        kind: str | None = "object",
        *,
        nullable: bool = False,
    ) -> None:
        self.schemas = schemas
        seen: set[str] = set()
        siblings: dict[str, object] = {}
        self.name: str | None = None
        while isinstance(value, dict) and "$ref" in value:
            self.name = _schema_ref_name(value, context=path)
            if self.name in seen:
                raise ValueError(f"{path}: expected an acyclic schema, got recursive reference to {self.name!r}")
            for key, item in value.items():
                if key == "$ref" or _wizard_schema_feature_state(key) is _WizardSchemaFeatureState.DOCUMENTATION_ONLY:
                    continue
                if key not in {"type", "readOnly", "default", "enum", "minLength", "maxLength", "minItems", "maxItems"}:
                    raise ValueError(f"{path}.{key}: unsupported getDataset constraint next to $ref")
                _expect_dataset_read(f"{path}.{key}", item, siblings.setdefault(key, item))
            seen.add(self.name)
            path = f"{path}.{self.name}"
            value = schemas.get(self.name)
        if not isinstance(value, dict):
            raise ValueError(f"{path}: expected a {kind} schema, got {value!r}")
        self.schema = _string_object_dict(value, context=path)
        for key, item in siblings.items():
            _expect_dataset_read(f"{path}.{key}", item, self.schema.setdefault(key, item))
        self.path = path
        types = self.schema.get("type")
        actual_type = sorted(types, key=str) if isinstance(types, list) else types
        if kind is None:
            # Required wire-only properties such as managed_by have no domain counterpart.
            variants = types if isinstance(types, list) else [types]
            nullable = "null" in variants
            kind = next((t for t in variants if isinstance(t, str) and t != "null"), None)
            if kind not in ("string", "boolean", "integer", "number"):
                raise ValueError(f"{path}.type: expected a scalar, got {types!r}")
        _expect_dataset_read(f"{path}.type", actual_type, sorted([kind, "null"]) if nullable else kind)

        # Only accept constraints we can carry through to the read DTO.
        allowed = {"type", "readOnly"}
        if kind == "object":
            allowed.update(("properties", "required", "additionalProperties", "oneOf", "discriminator"))
        elif kind == "array":
            allowed.add("items")
        else:
            allowed.update(("default", "enum"))
        bounds = {"string": ("minLength", "maxLength"), "array": ("minItems", "maxItems")}.get(kind, ())
        for key, item in self.schema.items():
            if key in bounds:
                if type(item) is not int or item < 0:
                    raise ValueError(f"{path}.{key}: expected a non-negative integer, got {item!r}")
            elif (
                key not in allowed
                and _wizard_schema_feature_state(key) is not _WizardSchemaFeatureState.DOCUMENTATION_ONLY
            ):
                raise ValueError(f"{path}.{key}: unsupported getDataset constraint")

    def child(self, key: str, kind: str = "object") -> _DatasetReadSchema:
        return _DatasetReadSchema(self.schemas, self.schema.get(key), f"{self.path}.{key}", kind)

    def field(
        self,
        name: str,
        kind: str = "string",
        *,
        required: bool = False,
        nullable: bool = False,
        enum: Iterable[str] | None = None,
        default: object = ...,
    ) -> _DatasetReadSchema:
        path = f"{self.path}.{name}"
        properties = _string_object_dict(self.schema.get("properties"), context=f"{self.path}.properties")
        required_fields = _string_list(self.schema.get("required", []), context=f"{self.path}.required")
        _expect_dataset_read(f"{path}.required", name in required_fields, required)
        node = _DatasetReadSchema(self.schemas, properties.get(name), path, kind, nullable=nullable)
        _expect_dataset_read(f"{path}.default", node.schema.get("default", ...), default)
        values = node.schema.get("enum")
        actual_enum = sorted(values, key=str) if isinstance(values, list) else values
        _expect_dataset_read(f"{path}.enum", actual_enum, sorted(enum) if enum is not None else None)
        return node

    def variants(self, key: str, *, tags: Iterable[str] | None = None) -> dict[str, _DatasetReadSchema]:
        path = f"{self.path}.discriminator"
        discriminator = _string_object_dict(self.schema.get("discriminator"), context=path)
        _expect_dataset_read(f"{path}.propertyName", discriminator.get("propertyName"), key)
        mapping = _string_mapping(discriminator.get("mapping"), context=f"{path}.mapping")
        branches = self.schema.get("oneOf")
        if not isinstance(branches, list) or not branches:
            raise ValueError(f"{self.path}.oneOf: expected a list of schemas, got {branches!r}")
        refs = [_schema_ref_name(branch, context=f"{self.path}.oneOf") for branch in branches]
        mapped = [_schema_ref_name({"$ref": ref}, context=f"{path}.mapping.{tag}") for tag, ref in mapping.items()]
        if tags is not None:
            _expect_dataset_read(f"{path}.mapping", sorted(mapping), sorted(tags))
            _expect_dataset_read(f"{path}.mapping", sorted(mapped), sorted(refs))
        # Installation-specific source catalogs can expose a subset of oneOf.
        elif not mapping or not set(mapped).issubset(refs):
            raise ValueError(f"{path}.mapping: expected references into {refs!r}, got {mapped!r}")
        # Resolve the actual oneOf branch so $ref siblings are not lost.
        by_name = dict(zip(refs, branches, strict=True))
        return {
            tag: _DatasetReadSchema(self.schemas, by_name[_ref_name(ref)], f"{path}.mapping.{tag}")
            for tag, ref in mapping.items()
        }

    def project(
        self,
        model: type[SourceAvatar | DatasetJoin | DatasetJoinCondition | SavedRLSRule | JoinOperand],
        *,
        nested: Mapping[str, object] | None = None,
        subject: bool = False,
    ) -> dict[str, object]:
        """Select view fields from the response, keeping the wire schema and its required fields."""
        properties = dict(nested or {})
        hints = get_type_hints(model)
        for field in fields(model):
            name = field.name
            if name in properties or (model is SavedRLSRule and name.startswith("subject_") != subject):
                continue
            hint = hints[name]
            if type(None) in get_args(hint):
                hint = get_args(hint)[0]
            # The bucket key supplies a missing field_guid. Nullable strings in saved rules
            # have explicit null defaults; other optional attributes may only be omitted.
            nullable = model is SavedRLSRule and name in {"allowed_value", "field_guid", "subject_name"}
            required = field.default is MISSING and not nullable
            default: object = ...
            if nullable:
                default = None
            elif not required and field.default is not None:
                default = field.default
            properties[name] = self.field(
                name,
                "boolean" if hint is bool else "string",
                required=required,
                nullable=nullable,
                default=default,
                enum=get_args(hint) or None,
            ).schema
        required_names = _string_list(self.schema.get("required", []), context=self.path)
        for name in set(required_names) - properties.keys():
            # Required wire-only fields (e.g. managed_by) must still be validated.
            raw = _string_object_dict(self.schema.get("properties"), context=self.path)
            properties[name] = _DatasetReadSchema(self.schemas, raw.get(name), f"{self.path}.{name}", kind=None).schema
        return {**self.schema, "properties": properties}


def build_dataset_read_contract_meta(spec: Mapping[str, object], *, installation: str = "") -> DatasetReadContractMeta:
    """Extract the three lazily read sections from the actual getDataset response."""
    path = installation
    response: object = spec
    for key in ("paths", "/rpc/getDataset", "post", "responses", "200", "content", "application/json", "schema"):
        path = f"{path}.{key}" if path else key
        if not isinstance(response, Mapping) or key not in response:
            raise ValueError(f"{path}: expected a response schema path, got a missing key")
        response = response[key]
    root = _DatasetReadSchema(_schemas(spec), response, path)
    dataset = root.field("dataset", "object", required=True)

    schemas: dict[str, JsonValue] = {}

    def component(name: str, schema: dict[str, object]) -> dict[str, str]:
        normalized = _normalize_wizard_schema(schema)
        if name in schemas:
            _expect_dataset_read(f"{dataset.path}.{name}", normalized, schemas[name])
        schemas[name] = normalized
        return {"$ref": f"#/components/schemas/{name}"}

    policies = dataset.field("rls2", "object")
    entries = policies.child("additionalProperties", "array")
    rule = entries.child("items")
    subject = rule.field("subject", "object", required=True)
    subject_ref = component("DatasetRLS2Subject", subject.project(SavedRLSRule, subject=True))
    rule_ref = component("DatasetRLS2Rule", rule.project(SavedRLSRule, nested={"subject": subject_ref}))

    avatars = dataset.field("source_avatars", "array")
    avatar = avatars.child("items")
    avatar_ref = component("DatasetSourceAvatar", avatar.project(SourceAvatar))

    relations = dataset.field("avatar_relations", "array")
    relation = relations.child("items")
    conditions = relation.field("conditions", "array")
    condition = conditions.child("items")
    binary = condition.field("type", required=True, enum=("binary",))
    sides: dict[str, object] = {"type": binary.schema}
    operands = {get_args(get_type_hints(model)["calc_mode"])[0]: model for model in get_args(JoinOperand)}
    for side in ("left", "right"):
        part = condition.field(side, "object", required=True)
        # The emitted union keeps only its branches. Shared requirements would be lost.
        _expect_dataset_read(f"{part.path}.required", part.schema.get("required", []), [])
        additional = part.schema.get("additionalProperties", True)
        if additional is not True and additional != {}:
            raise ValueError(f"{part.path}.additionalProperties: unsupported constraint on JOIN operand oneOf")
        branches = []
        for tag, operand in part.variants("calc_mode", tags=operands).items():
            # Each branch lists all tags. Only the mapping identifies its actual literal.
            tag_field = operand.field("calc_mode", required=True, enum=operands)
            model = operands[tag]
            branch = operand.project(model, nested={"calc_mode": {**tag_field.schema, "enum": [tag]}})
            branches.append(component(f"Dataset{model.__name__}", branch))
        # Pydantic 2.0 supports a nested plain union with distinct literal tags.
        sides[side] = component("DatasetJoinOperand", {"oneOf": branches})

    condition_ref = component("DatasetJoinCondition", condition.project(DatasetJoinCondition, nested=sides))
    relation_ref = component(
        "DatasetJoin",
        relation.project(
            DatasetJoin,
            nested={"conditions": {**conditions.schema, "items": condition_ref}},
        ),
    )
    component(
        "DatasetSections",
        {
            "type": "object",
            "properties": {
                "rls2": {**policies.schema, "additionalProperties": {**entries.schema, "items": rule_ref}},
                "source_avatars": {**avatars.schema, "items": avatar_ref},
                "avatar_relations": {**relations.schema, "items": relation_ref},
            },
        },
    )

    # Source catalogs vary by installation. Check the existing views without emitting their full graphs.
    fields = dataset.field("result_schema", "array").child("items")
    for mode, field in fields.variants("calc_mode", tags=get_args(CalcMode)).items():
        field.field("guid")
        field.field("valid", "boolean", nullable=True)
        if mode == "direct":
            field.field("avatar_id", nullable=True)
            field.field("source")

    sources = dataset.field("sources", "array").child("items")
    table_parameters = {"SQLParameters", "SchematizedParameters", "BigQueryTableParameters", "SnowFlakeTableParameters"}
    for source in sources.variants("source_type").values():
        source.field("id", required=True)
        source.field("valid", "boolean", default=True)
        parameters = source.field("parameters", "object")
        properties = _string_object_dict(parameters.schema.get("properties", {}), context=parameters.path)
        if parameters.name == "SubselectParameters" or "subsql" in properties:
            parameters.field("subsql")
        if parameters.name in table_parameters or "table_name" in properties:
            parameters.field("table_name", nullable=True)
    return {"roots": ["DatasetSections"], "schemas": schemas}


def validate_dataset_update_mode_contract(spec: Mapping[str, object]) -> None:
    """Validate data.mode from the RPC exporter without changing downloaded specs.

    The exporter currently attaches a Zod optional enum next to the data
    $ref instead of placing mode inside DatasetUpdate.properties. Accept the
    equivalent standard OpenAPI form as well so an exporter fix needs no
    SDK contract change.
    """
    context = "/rpc/updateDataset"
    paths = _string_object_dict(spec.get("paths"), context="paths")
    route = _string_object_dict(paths.get(context), context=context)
    operation = _string_object_dict(route.get("post"), context=f"{context}.post")
    request = _string_object_dict(operation.get("requestBody"), context=f"{context}.requestBody")
    content = _string_object_dict(request.get("content"), context=f"{context}.content")
    json_content = _string_object_dict(content.get("application/json"), context=f"{context}.application/json")
    schema = _string_object_dict(json_content.get("schema"), context=f"{context}.schema")
    properties = _string_object_dict(schema.get("properties"), context=f"{context}.properties")
    data = _string_object_dict(properties.get("data"), context=f"{context}.data")
    if data.get("$ref") is not None:
        referenced = _schemas(spec).get(_ref_name(str(data["$ref"])))
        if referenced is None:
            raise ValueError("updateDataset data references a missing schema")
        data_properties = _string_object_dict(referenced.get("properties"), context=f"{context}.data.properties")
    else:
        data_properties = _string_object_dict(data.get("properties"), context=f"{context}.data.properties")
    mode_schemas = [mode for mode in (data_properties.get("mode"), data.get("mode")) if mode is not None]
    if not mode_schemas:
        mode_schemas = [None]
    for mode_schema in mode_schemas:
        mode = _string_object_dict(mode_schema, context=f"{context}.data.mode")
        values = mode.get("enum")
        if values is None and mode.get("type") == "optional":
            definition = _string_object_dict(mode.get("def"), context=f"{context}.data.mode.def")
            inner = _string_object_dict(definition.get("innerType"), context=f"{context}.data.mode.innerType")
            values = inner.get("options")
        modes = sorted(_string_list(values, context=f"{context}.data.mode.enum"))
        if modes != ["publish", "save"]:
            raise ValueError(f"updateDataset data.mode must support save and publish, got {modes!r}")


def _allow_nullable_html_page_version(schema: JsonValue, *, context: str, wrapper: bool) -> JsonValue:
    """The YaTeam RPC has returned version=null even though all three specs enumerate version=1."""

    root = _string_object_dict(schema, context=context)
    entry = (
        _string_object_dict(root.get("properties"), context=f"{context}.properties").get("entry") if wrapper else root
    )
    entry_schema = _string_object_dict(entry, context=f"{context}.entry")
    properties = _string_object_dict(entry_schema.get("properties"), context=f"{context}.properties")
    version = _string_object_dict(properties.get("version"), context=f"{context}.version")
    if version.get("enum") is None:
        raise ValueError(f"{context}.version must preserve a schema enum")
    properties["version"] = {"anyOf": [version, {"type": "null"}]}
    entry_schema["properties"] = properties
    if wrapper:
        root_properties = _string_object_dict(root.get("properties"), context=f"{context}.properties")
        root_properties["entry"] = entry_schema
        root["properties"] = root_properties
    else:
        root = entry_schema
    return cast(JsonValue, root)


def build_html_page_contract_meta(spec: Mapping[str, object]) -> HtmlPageContractMeta:
    """Extract the HTML-page RPC routes and their focused schema closure."""

    paths = _string_object_dict(spec.get("paths"), context="paths")
    discovered = {path for path in paths if "HtmlPage" in path}
    expected = set(_HTML_PAGE_ROUTES)
    if discovered != expected:
        raise ValueError(
            f"HTML-page routes differ from the expected contract: expected {sorted(expected)}, got {sorted(discovered)}"
        )

    roots: set[str] = set()
    for route, (expected_request, expected_result) in sorted(_HTML_PAGE_ROUTES.items()):
        path_item = _string_object_dict(paths.get(route), context=route)
        operation = _string_object_dict(path_item.get("post"), context=f"{route}.post")
        request_schema, _ = _route_schema(operation, route=route, request=True)
        result_schema, _ = _route_schema(operation, route=route, request=False)
        if (request_schema, result_schema) != (expected_request, expected_result):
            raise ValueError(
                f"{route} schema references differ: expected "
                f"{(expected_request, expected_result)!r}, got {(request_schema, result_schema)!r}"
            )
        roots.add(expected_request)
        if expected_result is not None:
            roots.add(expected_result)

    schemas = _schemas(spec)
    reached: set[str] = set()
    queue = sorted(roots)
    normalized_schemas: dict[str, JsonValue] = {}
    while queue:
        name = queue.pop(0)
        if name in reached:
            continue
        schema = schemas.get(name)
        if schema is None:
            raise ValueError(f"HTML-page schema graph references missing component {name!r}")
        reached.add(name)
        _audit_pydantic_schema_features(
            schema,
            pointer=f"/schemas/{_json_pointer_token(name)}",
            contract="HtmlPages",
            require_provably_disjoint_one_of=False,
        )
        normalized_schemas[name] = _normalize_wizard_schema(schema)
        queue.extend(sorted(_schema_refs(schema) - reached - set(queue)))

    update = _string_object_dict(normalized_schemas["UpdateHtmlPageArgs"], context="UpdateHtmlPageArgs")
    branches = update.get("anyOf")
    if not isinstance(branches, list) or len(branches) != 2:
        raise ValueError("UpdateHtmlPageArgs must have distinct content and revision branches")
    branch_fields = [
        set(_string_object_dict(branch.get("properties"), context=f"UpdateHtmlPageArgs.anyOf[{index}]"))
        for index, branch in enumerate(branches)
        if isinstance(branch, dict)
    ]
    content_fields = {"annotation", "content", "entryId", "mode"}
    if (
        len(branch_fields) != 2
        or branch_fields[0] not in (content_fields, content_fields | {"lockToken"})
        or branch_fields[1] != {"entryId", "mode", "revId"}
    ):
        raise ValueError(f"UpdateHtmlPageArgs branches differ from content/revision contract: {branch_fields!r}")
    content_branch = _string_object_dict(branches[0], context="UpdateHtmlPageArgs.anyOf[0]")
    content_properties = _string_object_dict(
        content_branch.get("properties"), context="UpdateHtmlPageArgs.anyOf[0].properties"
    )
    if "lockToken" in content_properties and (
        content_properties["lockToken"] != {"type": "string"}
        or "lockToken"
        in _string_list(content_branch.get("required", []), context="UpdateHtmlPageArgs.anyOf[0].required")
    ):
        raise ValueError("UpdateHtmlPageArgs content lockToken must be an optional string")

    for root_name in ("CreateHtmlPageResult", "GetHtmlPageResult", "UpdateHtmlPageResult"):
        normalized_schemas[root_name] = _allow_nullable_html_page_version(
            normalized_schemas[root_name],
            context=root_name,
            wrapper=root_name != "GetHtmlPageResult",
        )

    return {"roots": sorted(roots), "schemas": dict(sorted(normalized_schemas.items()))}


def build_screenshot_contract_meta(spec: Mapping[str, object]) -> ScreenshotContractMeta | None:
    """Extract the screenshot RPC routes and their schema closure, when the installation has them."""

    paths = _string_object_dict(spec.get("paths"), context="paths")
    discovered = {path for path in paths if path.endswith("Screenshot")}
    if not discovered:
        return None
    expected = set(_SCREENSHOT_ROUTES)
    if discovered != expected:
        raise ValueError(
            f"Screenshot routes differ from the expected contract: expected {sorted(expected)}, got {sorted(discovered)}"
        )

    roots: set[str] = set()
    for route, (expected_request, expected_result) in sorted(_SCREENSHOT_ROUTES.items()):
        path_item = _string_object_dict(paths.get(route), context=route)
        operation = _string_object_dict(path_item.get("post"), context=f"{route}.post")
        request_schema, _ = _route_schema(operation, route=route, request=True)
        result_schema, _ = _route_schema(operation, route=route, request=False)
        if (request_schema, result_schema) != (expected_request, expected_result):
            raise ValueError(
                f"{route} schema references differ: expected "
                f"{(expected_request, expected_result)!r}, got {(request_schema, result_schema)!r}"
            )
        roots.update((expected_request, expected_result))

    schemas = _schemas(spec)
    reached: set[str] = set()
    queue = sorted(roots)
    normalized_schemas: dict[str, JsonValue] = {}
    while queue:
        name = queue.pop(0)
        if name in reached:
            continue
        schema = schemas.get(name)
        if schema is None:
            raise ValueError(f"Screenshot schema graph references missing component {name!r}")
        reached.add(name)
        _audit_pydantic_schema_features(
            schema,
            pointer=f"/schemas/{_json_pointer_token(name)}",
            contract="Screenshots",
            require_provably_disjoint_one_of=False,
            id_pattern_scope="root" if name in roots else None,
        )
        normalized_schemas[name] = _normalize_wizard_schema(schema)
        queue.extend(sorted(_schema_refs(schema) - reached - set(queue)))

    return {"roots": sorted(roots), "schemas": dict(sorted(normalized_schemas.items()))}


def _dataset_data_route_schema(spec: Mapping[str, object], *, request: bool) -> dict[str, object] | None:
    paths = _string_object_dict(spec.get("paths"), context="paths")
    route_value = paths.get(_DATASET_DATA_ROUTE)
    if route_value is None:
        return None
    route = _string_object_dict(route_value, context=_DATASET_DATA_ROUTE)
    operation = _string_object_dict(route.get("post"), context=f"{_DATASET_DATA_ROUTE}.post")
    if request:
        body = _string_object_dict(
            operation.get("requestBody"),
            context=f"{_DATASET_DATA_ROUTE}.post.requestBody",
        )
        content = _string_object_dict(
            body.get("content"),
            context=f"{_DATASET_DATA_ROUTE}.post.requestBody.content",
        )
        media = _string_object_dict(
            content.get("application/json"),
            context=f"{_DATASET_DATA_ROUTE}.post.requestBody.content.application/json",
        )
        return _string_object_dict(
            media.get("schema"),
            context=f"{_DATASET_DATA_ROUTE} request schema",
        )

    responses = _string_object_dict(
        operation.get("responses"),
        context=f"{_DATASET_DATA_ROUTE}.post.responses",
    )
    response = _string_object_dict(
        responses.get("200"),
        context=f"{_DATASET_DATA_ROUTE}.post.responses.200",
    )
    content = _string_object_dict(
        response.get("content"),
        context=f"{_DATASET_DATA_ROUTE}.post.responses.200.content",
    )
    media = _string_object_dict(
        content.get("application/json"),
        context=f"{_DATASET_DATA_ROUTE}.post.responses.200.content.application/json",
    )
    return _string_object_dict(
        media.get("schema"),
        context=f"{_DATASET_DATA_ROUTE} response schema",
    )


def _widen_dataset_data_column_type(schemas: dict[str, JsonValue]) -> None:
    response = _string_object_dict(schemas["DatasetData"], context="DatasetData")
    properties = _string_object_dict(response.get("properties"), context="DatasetData.properties")
    schema_array = _string_object_dict(properties.get("schema"), context="DatasetData.properties.schema")
    column = _string_object_dict(schema_array.get("items"), context="DatasetData.properties.schema.items")
    seen: set[str] = set()
    referenced_name: str | None = None
    while "$ref" in column:
        name = _schema_ref_name(column, context="DatasetData.properties.schema.items")
        if name in seen:
            raise ValueError(f"Recursive getDatasetData schema {name!r} is not supported")
        seen.add(name)
        referenced_name = name
        target = schemas.get(name)
        if target is None:
            raise ValueError(f"getDatasetData schema graph references missing component {name!r}")
        column = _string_object_dict(target, context=f"getDatasetData schema {name}")
    column_properties = _string_object_dict(
        column.get("properties"),
        context="DatasetData.properties.schema.items.properties",
    )
    type_schema = _string_object_dict(
        column_properties.get("type"),
        context="DatasetData.properties.schema.items.properties.type",
    )
    type_schema.pop("enum", None)
    type_schema["type"] = "string"
    column_properties["type"] = type_schema
    column["properties"] = column_properties
    if referenced_name is not None:
        schemas[referenced_name] = cast(JsonValue, column)
        return
    schema_array["items"] = column
    properties["schema"] = schema_array
    response["properties"] = properties
    schemas["DatasetData"] = cast(JsonValue, response)


def build_dataset_data_contract_meta(spec: Mapping[str, object]) -> DatasetDataContractMeta | None:
    request_schema = _dataset_data_route_schema(spec, request=True)
    response_schema = _dataset_data_route_schema(spec, request=False)
    if request_schema is None and response_schema is None:
        return None
    if request_schema is None or response_schema is None:
        raise ValueError("getDatasetData must define both request and response schemas")

    normalized_request = _string_object_dict(
        _normalize_wizard_schema(request_schema),
        context="getDatasetData request schema",
    )
    request_properties = _string_object_dict(
        normalized_request.get("properties"),
        context="getDatasetData request schema.properties",
    )
    request_properties.pop("workbookId", None)
    normalized_request["properties"] = request_properties
    required = normalized_request.get("required")
    if isinstance(required, list):
        normalized_request["required"] = [item for item in required if item != "workbookId"]

    normalized_response = _string_object_dict(
        _normalize_wizard_schema(response_schema),
        context="getDatasetData response schema",
    )
    available: dict[str, object] = {
        **_schemas(spec),
        "DatasetDataArgs": normalized_request,
        "DatasetData": normalized_response,
    }
    reached: set[str] = set()
    queue = list(_DATASET_DATA_ROOTS)
    normalized_schemas: dict[str, JsonValue] = {}
    while queue:
        name = queue.pop(0)
        if name in reached:
            continue
        schema = available.get(name)
        if schema is None:
            raise ValueError(f"getDatasetData schema graph references missing component {name!r}")
        normalized = _normalize_wizard_schema(schema)
        _audit_pydantic_schema_features(
            normalized,
            pointer=f"/schemas/{_json_pointer_token(name)}",
            contract="getDatasetData",
            require_provably_disjoint_one_of=False,
        )
        reached.add(name)
        normalized_schemas[name] = normalized
        queue.extend(sorted(_schema_refs(normalized) - reached - set(queue)))

    _widen_dataset_data_column_type(normalized_schemas)
    return {
        "roots": list(_DATASET_DATA_ROOTS),
        "schemas": dict(sorted(normalized_schemas.items())),
    }


def build_chart_data_contract_meta(spec: Mapping[str, object]) -> ChartDataContractMeta | None:
    """Extract the shared chart-data schemas and optional Wizard pivot extension."""

    paths = _string_object_dict(spec.get("paths"), context="paths")
    if _CHART_DATA_ROUTE not in paths:
        return None
    path_item = _string_object_dict(paths[_CHART_DATA_ROUTE], context=_CHART_DATA_ROUTE)
    operation = _string_object_dict(path_item.get("post"), context=f"{_CHART_DATA_ROUTE}.post")
    request, _ = _route_schema(operation, route=_CHART_DATA_ROUTE, request=True)
    response, _ = _route_schema(operation, route=_CHART_DATA_ROUTE, request=False)
    if (request, response) != _CHART_DATA_ROOTS:
        raise ValueError(
            f"getChartData schema references differ: expected {_CHART_DATA_ROOTS!r}, got {(request, response)!r}"
        )

    for request_side, keys in (
        (True, ("requestBody", "content", "application/json", "schema")),
        (False, ("responses", "200", "content", "application/json", "schema")),
    ):
        route_schema = operation
        context = f"{_CHART_DATA_ROUTE}.post"
        for key in keys:
            context = f"{context}.{key}"
            route_schema = _string_object_dict(route_schema.get(key), context=context)
        _audit_pydantic_schema_features(
            route_schema,
            pointer=f"{_CHART_DATA_ROUTE}/{'request' if request_side else 'response'}",
            contract="getChartData",
            require_provably_disjoint_one_of=False,
        )

    available = _schemas(spec)
    wizard_name = _CHART_DATA_VARIANTS["wizard"]
    wizard_aggregation = None
    if wizard_name in available:
        available[wizard_name], wizard_aggregation = _split_wizard_chart_aggregation(available[wizard_name])
    reached: dict[str, JsonValue] = {}
    visiting: set[str] = set()

    def visit(name: str) -> None:
        if name in visiting:
            raise ValueError(f"Recursive getChartData schema {name!r} is not supported")
        if name in reached:
            return
        schema = available.get(name)
        if schema is None:
            raise ValueError(f"getChartData schema graph references missing component {name!r}")
        _audit_pydantic_schema_features(
            schema,
            pointer=f"/schemas/{_json_pointer_token(name)}",
            contract="getChartData",
            require_provably_disjoint_one_of=False,
        )
        visiting.add(name)
        for referenced in sorted(_schema_refs(schema)):
            visit(referenced)
        visiting.remove(name)
        # Compare the supported source before widening read types or discarding annotations.
        reached[name] = normalize_json_value(schema, context=f"getChartData schema {name}")

    for root in _CHART_DATA_ROOTS:
        visit(root)

    result = _string_object_dict(reached["GetChartDataResult"], context="GetChartDataResult")
    discriminator = _string_object_dict(result.get("discriminator"), context="GetChartDataResult.discriminator")
    expected_mapping = {tag: f"{_SCHEMA_REF_PREFIX}{name}" for tag, name in _CHART_DATA_VARIANTS.items()}
    if discriminator != {"propertyName": "chartType", "mapping": expected_mapping}:
        raise ValueError("getChartData discriminator must map wizard, ql and editor to their result schemas")
    branches = result.get("oneOf")
    if (
        not isinstance(branches, list)
        or len(branches) != len(_CHART_DATA_VARIANTS)
        or {_schema_ref_name(branch, context="GetChartDataResult.oneOf") for branch in branches}
        != set(_CHART_DATA_VARIANTS.values())
    ):
        raise ValueError("getChartData oneOf must contain exactly the wizard, ql and editor result schemas")
    for tag, name in _CHART_DATA_VARIANTS.items():
        variant = _string_object_dict(reached[name], context=name)
        properties = _string_object_dict(variant.get("properties"), context=f"{name}.properties")
        chart_type = _string_object_dict(properties.get("chartType"), context=f"{name}.properties.chartType")
        required = _string_list(variant.get("required"), context=f"{name}.required")
        if chart_type.get("type") != "string" or chart_type.get("enum") != [tag] or "chartType" not in required:
            raise ValueError(f"getChartData variant {name!r} must require the literal chartType {tag!r}")
    contract: ChartDataContractMeta = {"roots": list(_CHART_DATA_ROOTS), "schemas": dict(sorted(reached.items()))}
    if wizard_aggregation is not None:
        contract["wizard_aggregation"] = wizard_aggregation
    return contract


def _split_wizard_chart_aggregation(schema: dict[str, object]) -> tuple[dict[str, object], JsonValue | None]:
    """Compare the table shape separately from the optional pivot extension."""
    response = dict(schema)
    node = response
    context = _CHART_DATA_VARIANTS["wizard"]
    for key in ("properties", "results"):
        context = f"{context}.{key}"
        child = _string_object_dict(node.get(key), context=context)
        node[key] = child
        node = child
    table_context = f"{context}.items"
    table = _string_object_dict(node.get("items"), context=table_context)
    table_fields = _string_object_dict(table.get("properties"), context=f"{table_context}.properties")
    if "aggregation" not in table_fields:
        return response, None
    if "aggregation" in _string_list(table.get("required", []), context=f"{table_context}.required"):
        raise ValueError("getChartData Wizard table aggregation must be optional")
    aggregation_context = f"{table_context}.properties.aggregation"
    aggregation = _string_object_dict(table_fields.pop("aggregation"), context=aggregation_context)
    table["properties"] = table_fields
    node["items"] = table
    branches = aggregation.get("oneOf")
    if not isinstance(branches, list):
        raise ValueError("getChartData Wizard aggregation must define oneOf variants")
    normalized_branches = [
        _normalize_wizard_aggregation_branch(branch, context=f"{aggregation_context}.oneOf[{index}]")
        for index, branch in enumerate(branches)
    ]
    if {_singleton_schema_values(branch).get("type") for branch in normalized_branches} != {
        _canonical_json(tag) for tag in ("detail", "subtotal", "total")
    }:
        raise ValueError("getChartData Wizard aggregation must define detail, subtotal, and total variants")
    aggregation["oneOf"] = normalized_branches
    _audit_pydantic_schema_features(
        aggregation,
        pointer=aggregation_context,
        contract="getChartData",
        require_provably_disjoint_one_of=True,
    )
    return response, _normalize_wizard_schema(aggregation)


def _normalize_wizard_aggregation_branch(value: object, *, context: str) -> dict[str, object]:
    branch = _string_object_dict(value, context=context)
    fields = _string_object_dict(branch.get("properties"), context=f"{context}.properties")
    group_by = _string_object_dict(fields.get("groupBy"), context=f"{context}.properties.groupBy")
    if _singleton_schema_values(branch).get("type") == _canonical_json("total") and group_by == {
        "type": "array",
        "prefixItems": [],
    }:
        # The published empty prefix does not define an array length bound.
        group_by = {"type": "array", "items": {"type": "integer", "minimum": 0}}
    item_context = f"{context}.properties.groupBy.items"
    items = _string_object_dict(group_by.get("items"), context=item_context)
    required = _string_list(branch.get("required"), context=f"{context}.required")
    if group_by.get("type") != "array" or items.get("type") != "integer" or "groupBy" not in required:
        raise ValueError(f"{context}.groupBy must be a required array of integer schema indices")
    fields["groupBy"] = group_by
    branch["properties"] = fields
    return branch


def _prepare_wizard_chart_data_read(schemas: dict[str, JsonValue], *, aggregation: JsonValue) -> None:
    """Widen Wizard column types and include the optional pivot metadata in generated reads."""

    name = "GetWizardChartDataResult"
    response = _string_object_dict(schemas[name], context=name)
    properties = _string_object_dict(response.get("properties"), context=f"{name}.properties")
    results = _string_object_dict(properties.get("results"), context=f"{name}.results")
    table = _string_object_dict(results.get("items"), context=f"{name}.results.items")
    table_properties = _string_object_dict(table.get("properties"), context=f"{name}.results.items.properties")
    columns = _string_object_dict(table_properties.get("schema"), context=f"{name}.results.items.schema")
    column = _string_object_dict(columns.get("items"), context=f"{name}.results.items.schema.items")
    referenced_name: str | None = None
    while "$ref" in column:
        referenced_name = _schema_ref_name(column, context=f"{name} column")
        column = _string_object_dict(schemas[referenced_name], context=referenced_name)
    column_properties = _string_object_dict(column.get("properties"), context=f"{name} column.properties")
    type_schema = _string_object_dict(column_properties.get("type"), context=f"{name} column.type")
    type_schema.pop("enum", None)
    type_schema["type"] = "string"
    column_properties["type"] = type_schema
    column["properties"] = column_properties
    if referenced_name is not None:
        schemas[referenced_name] = cast(JsonValue, column)
    else:
        columns["items"] = column
        table_properties["schema"] = columns
    if aggregation is not None:
        table_properties["aggregation"] = aggregation
    table["properties"] = table_properties
    results["items"] = table
    properties["results"] = results
    response["properties"] = properties
    schemas[name] = cast(JsonValue, response)


def prepare_editor_chart_data_read(schemas: dict[str, JsonValue]) -> dict[str, tuple[str, ...]]:
    """Give the Editor table and raw-data result branches stable component names.

    Return, per branch name, the properties of the other branches. Read DTOs ignore
    unknown keys, so each branch has to reject its siblings' known ones explicitly.
    """

    name = _CHART_DATA_VARIANTS["editor"]
    response = _string_object_dict(schemas[name], context=name)
    properties = _string_object_dict(response.get("properties"), context=f"{name}.properties")
    results = _string_object_dict(properties.get("results"), context=f"{name}.results")
    items = _string_object_dict(results.get("items"), context=f"{name}.results.items")
    branches = items.get("anyOf")
    if "anyOf" not in items:
        return {}
    named: dict[str, JsonValue] = {}
    for branch in branches if isinstance(branches, list) else []:
        branch_schema = _string_object_dict(branch, context=f"{name}.results.items.anyOf")
        required = frozenset(_string_list(branch_schema.get("required"), context=f"{name}.results.items.required"))
        branch_name = _EDITOR_CHART_DATA_BRANCHES.get(required)
        if branch_name is not None:
            named[branch_name] = cast(JsonValue, branch_schema)
    if (
        not isinstance(branches, list)
        or len(branches) != len(named)
        or set(named) != set(_EDITOR_CHART_DATA_BRANCHES.values())
    ):
        raise ValueError("getChartData Editor results must be exactly a table branch and a rawData branch")
    collisions = sorted(set(named) & set(schemas))
    if collisions:
        raise ValueError(f"getChartData Editor result branch names collide with components: {collisions!r}")
    schemas.update(named)
    results["items"] = {"anyOf": [{"$ref": f"{_SCHEMA_REF_PREFIX}{branch_name}"} for branch_name in sorted(named)]}
    properties["results"] = results
    response["properties"] = properties
    schemas[name] = cast(JsonValue, response)
    branch_properties: dict[str, frozenset[str]] = {}
    for branch_name, named_schema in named.items():
        named_branch = _string_object_dict(named_schema, context=branch_name)
        branch_properties[branch_name] = frozenset(
            _string_object_dict(named_branch.get("properties"), context=f"{branch_name}.properties")
        )
    conflicting: dict[str, tuple[str, ...]] = {}
    for branch_name, own_properties in branch_properties.items():
        foreign: set[str] = set()
        for other_name, other_properties in branch_properties.items():
            if other_name != branch_name:
                foreign |= other_properties - own_properties
        conflicting[branch_name] = tuple(sorted(foreign))
    return conflicting


def _canonicalize_permission_binding_refs(schema: JsonValue) -> JsonValue:
    if isinstance(schema, list):
        return [_canonicalize_permission_binding_refs(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    ref = schema.get("$ref")
    if isinstance(ref, str) and (name := _ref_name(ref)) in _PERMISSION_BINDING_SCHEMA_ALIASES:
        schema = {**schema, "$ref": f"{_SCHEMA_REF_PREFIX}{_PERMISSION_BINDING_SCHEMA_ALIASES[name]}"}
    return {key: _canonicalize_permission_binding_refs(value) for key, value in schema.items()}


def build_permissions_contract_meta(spec: Mapping[str, object]) -> PermissionsContractMeta:
    """Extract the selected permissions RPC contracts from each installation."""

    paths = _string_object_dict(spec.get("paths"), context="paths")
    missing = sorted(set(_PERMISSIONS_ROUTES) - paths.keys())
    if missing:
        raise ValueError(f"Permissions contract is missing routes: {missing}")
    schema_roots: set[str] = set()
    for route, expected_roots in _PERMISSIONS_ROUTES.items():
        path_item = _string_object_dict(paths[route], context=route)
        operation = _string_object_dict(path_item.get("post"), context=f"{route}.post")
        request_schema = None
        if "requestBody" in operation:
            request_schema, _ = _route_schema(operation, route=route, request=True)
        result_schema, _ = _route_schema(operation, route=route, request=False)
        result_name = _PERMISSION_BINDING_SCHEMA_ALIASES.get(result_schema, result_schema) if result_schema else None
        if result_schema is None or (request_schema, result_name) != expected_roots:
            raise ValueError(
                f"Permissions route {route!r} must reference {expected_roots!r}, "
                f"got {(request_schema, result_schema)!r}"
            )
        if request_schema is not None:
            schema_roots.add(request_schema)
        schema_roots.add(result_schema)

    schemas = _schemas(spec)
    reached: set[str] = set()
    queue = sorted(schema_roots)
    normalized_schemas: dict[str, JsonValue] = {}
    while queue:
        name = queue.pop(0)
        if name in reached:
            continue
        schema = schemas.get(name)
        if schema is None:
            raise ValueError(f"Permissions schema graph references missing component {name!r}")
        upstream_schema = _normalize_wizard_schema(schema)
        normalized = _canonicalize_permission_binding_refs(upstream_schema)
        _audit_pydantic_schema_features(
            normalized,
            pointer=f"/schemas/{_json_pointer_token(name)}",
            contract="Permissions",
            require_provably_disjoint_one_of=True,
        )
        canonical_name = _PERMISSION_BINDING_SCHEMA_ALIASES.get(name, name)
        if canonical_name in normalized_schemas and normalized != normalized_schemas[canonical_name]:
            raise ValueError(f"Permissions schema aliases for {canonical_name!r} differ")
        reached.add(name)
        normalized_schemas[canonical_name] = normalized
        queue.extend(sorted(_schema_refs(upstream_schema) - reached - set(queue)))
    return {
        "roots": list(_PERMISSIONS_ROOTS),
        "schemas": dict(sorted(normalized_schemas.items())),
    }


def _permission_properties(schema: JsonValue) -> dict[str, JsonValue]:
    return cast(dict[str, JsonValue], cast(dict[str, JsonValue], schema)["properties"])


def _comparable_permissions_schemas(contract: PermissionsContractMeta) -> dict[str, JsonValue]:
    """Normalize the read-side differences between Enterprise and the cloud installations."""

    schemas = deepcopy(contract["schemas"])
    participant = cast(dict[str, JsonValue], schemas["DlsPermissionParticipant"])
    required = _string_list(participant["required"], context="DlsPermissionParticipant.required")
    participant["required"] = [field for field in required if field not in _PERMISSION_PARTICIPANT_OPTIONAL_FIELDS]

    list_result = cast(dict[str, JsonValue], schemas["ListIamAccessBindingsResult"])
    access_binding = cast(dict[str, JsonValue], schemas["IamAccessBinding"])
    subject = cast(dict[str, JsonValue], schemas["IamSubjectWithBindings"])
    inherited_from = cast(dict[str, JsonValue], _permission_properties(access_binding)["inheritedFrom"])
    claims = cast(dict[str, JsonValue], _permission_properties(subject)["subjectClaims"])
    for node in (list_result, access_binding, subject, inherited_from, claims):
        if node.get("additionalProperties") is False:
            del node["additionalProperties"]
    subject_type = cast(dict[str, JsonValue], _permission_properties(claims)["subType"])
    subject_type["enum"] = [value for value in cast(list[JsonValue], subject_type["enum"]) if value != "_system"]

    # Enterprise spells out the shared-entry permissions. Cloud also returns a
    # narrower resource permission variant, which remains in the emitted DTO.
    if "SharedEntryPermissions" in schemas:
        resource_flags = ("delete", "get", "listAccessBindings", "update", "updateAccessBindings", "use")
        full_permissions = {
            "anyOf": [
                {"$ref": f"{_SCHEMA_REF_PREFIX}SharedEntryPermissions"},
                {
                    "properties": {name: {"type": "boolean"} for name in resource_flags},
                    "required": list(resource_flags),
                    "type": "object",
                },
            ]
        }
        entries = cast(dict[str, JsonValue], _permission_properties(schemas["GetPermissionsBulkResult"])["entries"])
        entry = cast(dict[str, JsonValue], entries["additionalProperties"])
        for branch in cast(list[JsonValue], entry["anyOf"]):
            properties = _permission_properties(branch)
            if properties.get("fullPermissions") == full_permissions:
                properties["fullPermissions"] = schemas.pop("SharedEntryPermissions")
                break
    return schemas


def wizard_schema_fingerprint(meta: WizardSchemaMeta) -> str:
    canonical = normalize_json_object(meta, context="Wizard schema metadata")
    return hashlib.sha256(_canonical_json(canonical).encode("utf-8")).hexdigest()


def _wizard_value_structure(value: object, *, context: str) -> WizardValueStructure:
    schema = _string_object_dict(value, context=context)
    enum = schema.get("enum")
    if enum is None:
        return {}
    if not isinstance(enum, list) or not all(isinstance(item, str) for item in enum):
        raise ValueError(f"{context}.enum must contain only strings")
    return {"enum": list(enum)}


def _wizard_resolved_schema(
    meta: WizardSchemaMeta,
    value: object,
    *,
    context: str,
) -> dict[str, object]:
    schema = _string_object_dict(value, context=context)
    ref = schema.get("$ref")
    if ref is None:
        return schema
    if not isinstance(ref, str):
        raise ValueError(f"{context}.$ref must be a string")
    schema_name = _schema_ref_name(schema, context=context)
    return _string_object_dict(meta["schemas"].get(schema_name), context=schema_name)


def _wizard_schema_allows_null(
    meta: WizardSchemaMeta,
    value: object,
    *,
    context: str,
) -> bool:
    schema = _wizard_resolved_schema(meta, value, context=context)
    schema_type = schema.get("type")
    if schema_type == "null":
        return True
    if isinstance(schema_type, list) and "null" in schema_type:
        return True
    for union_key in ("anyOf", "oneOf"):
        branches = schema.get(union_key)
        if branches is None:
            continue
        if not isinstance(branches, list):
            raise ValueError(f"{context}.{union_key} must be a list")
        return any(
            _wizard_schema_allows_null(
                meta,
                branch,
                context=f"{context}.{union_key}[{index}]",
            )
            for index, branch in enumerate(branches)
        )
    return False


def build_wizard_field_structure(meta: WizardSchemaMeta) -> WizardFieldStructure:
    """Build focused property metadata used to project Wizard field snapshots."""

    field_schema = _wizard_resolved_schema(
        meta,
        meta["schemas"].get("WizardFieldSchema"),
        context="WizardFieldSchema",
    )
    branches = field_schema.get("anyOf")
    if not isinstance(branches, list):
        raise ValueError("WizardFieldSchema.anyOf must be a list")

    direct_candidates: list[dict[str, object]] = []
    for index, raw_branch in enumerate(branches):
        branch = _wizard_resolved_schema(
            meta,
            raw_branch,
            context=f"WizardFieldSchema.anyOf[{index}]",
        )
        properties = _string_object_dict(
            branch.get("properties"),
            context=f"WizardFieldSchema.anyOf[{index}].properties",
        )
        required_value = branch.get("required", [])
        if not isinstance(required_value, list) or not all(isinstance(item, str) for item in required_value):
            raise ValueError(f"WizardFieldSchema.anyOf[{index}].required must contain strings")
        if {"guid", "datasetId"} <= properties.keys() and {"guid", "datasetId"} <= set(required_value):
            direct_candidates.append(properties)
    if len(direct_candidates) != 1:
        raise ValueError(
            "WizardFieldSchema.anyOf must contain exactly one direct-field branch requiring guid and datasetId"
        )
    direct_properties = sorted(direct_candidates[0].keys() - {"guid", "datasetId"})

    config = _wizard_resolved_schema(
        meta,
        meta["schemas"].get("WizardV1ConfigSchema"),
        context="WizardV1ConfigSchema",
    )
    config_properties = _string_object_dict(config.get("properties"), context="WizardV1ConfigSchema.properties")
    sources = _wizard_resolved_schema(
        meta,
        config_properties.get("sources"),
        context="WizardV1ConfigSchema.properties.sources",
    )
    source_properties = _string_object_dict(
        sources.get("properties"),
        context="WizardV1ConfigSchema.properties.sources.properties",
    )
    updates = _wizard_resolved_schema(
        meta,
        source_properties.get("updates"),
        context="WizardV1ConfigSchema.properties.sources.properties.updates",
    )
    update_item = _wizard_resolved_schema(
        meta,
        updates.get("items"),
        context="WizardV1ConfigSchema.properties.sources.properties.updates.items",
    )
    update_properties = _string_object_dict(
        update_item.get("properties"),
        context="WizardV1ConfigSchema.properties.sources.properties.updates.items.properties",
    )
    update_field = _wizard_resolved_schema(
        meta,
        update_properties.get("field"),
        context="WizardV1ConfigSchema.properties.sources.properties.updates.items.properties.field",
    )
    field_properties = _string_object_dict(
        update_field.get("properties"),
        context="WizardV1ConfigSchema.properties.sources.properties.updates.items.properties.field.properties",
    )
    nullable_properties = [
        name
        for name, value in sorted(field_properties.items())
        if _wizard_schema_allows_null(
            meta,
            value,
            context=(
                f"WizardV1ConfigSchema.properties.sources.properties.updates.items.properties.field.properties.{name}"
            ),
        )
    ]
    return {
        "direct_properties": tuple(direct_properties),
        "update_properties": tuple(sorted(field_properties)),
        "nullable_update_properties": tuple(nullable_properties),
    }


def _wizard_slot_structures(
    properties: Mapping[str, object],
    required: set[str],
    *,
    context: str,
) -> dict[str, WizardSlotStructure]:
    slots: dict[str, WizardSlotStructure] = {}
    for property_name, raw_property in sorted(properties.items()):
        if not isinstance(raw_property, dict):
            continue
        nested_properties = raw_property.get("properties")
        if not isinstance(nested_properties, dict) or "items" not in nested_properties:
            continue
        nested_required_value = raw_property.get("required", [])
        if not isinstance(nested_required_value, list) or not all(
            isinstance(item, str) for item in nested_required_value
        ):
            raise ValueError(f"{context}.{property_name}.required must contain strings")
        settings: dict[str, WizardValueStructure] = {}
        raw_settings = nested_properties.get("settings")
        if isinstance(raw_settings, dict):
            setting_properties = raw_settings.get("properties")
            if isinstance(setting_properties, dict):
                settings = {
                    name: _wizard_value_structure(
                        value,
                        context=f"{context}.{property_name}.settings.{name}",
                    )
                    for name, value in sorted(setting_properties.items())
                }
        slots[property_name] = {
            "required": property_name in required,
            "items_required": "items" in nested_required_value,
            "settings": settings,
        }
    return slots


def _wizard_layer_structures(
    meta: WizardSchemaMeta,
    schema_name: str,
    *,
    context: str,
) -> dict[str, WizardLayerStructure]:
    schema = _string_object_dict(meta["schemas"].get(schema_name), context=schema_name)
    branches = schema.get("oneOf")
    if not isinstance(branches, list):
        raise ValueError(f"{schema_name}.oneOf must be a list")
    result: dict[str, WizardLayerStructure] = {}
    for index, raw_branch in enumerate(branches):
        branch = _string_object_dict(raw_branch, context=f"{context} branch {index}")
        properties = _string_object_dict(
            branch.get("properties"),
            context=f"{context} branch {index}.properties",
        )
        type_schema = _string_object_dict(
            properties.get("type"),
            context=f"{context} branch {index}.properties.type",
        )
        type_enum = type_schema.get("enum")
        if not isinstance(type_enum, list) or len(type_enum) != 1 or not isinstance(type_enum[0], str):
            raise ValueError(f"{context} branch {index} requires one string type discriminator")
        layer_type = type_enum[0]
        required_value = branch.get("required", [])
        if not isinstance(required_value, list) or not all(isinstance(item, str) for item in required_value):
            raise ValueError(f"{context} branch {layer_type!r}.required must contain strings")
        required = set(required_value)
        raw_layer_settings = properties.get("layerSettings")
        layer_settings: dict[str, WizardValueStructure] = {}
        if isinstance(raw_layer_settings, dict):
            setting_properties = raw_layer_settings.get("properties")
            if isinstance(setting_properties, dict):
                layer_settings = {
                    name: _wizard_value_structure(
                        value,
                        context=f"{context} {layer_type}.layerSettings.{name}",
                    )
                    for name, value in sorted(setting_properties.items())
                }
        result[layer_type] = {
            "properties": sorted(properties),
            "required": sorted(required),
            "slots": _wizard_slot_structures(
                properties,
                required,
                context=f"{context} {layer_type}",
            ),
            "layer_settings": layer_settings,
        }
    return dict(sorted(result.items()))


def build_wizard_visualization_structure(meta: WizardSchemaMeta) -> dict[str, WizardVisualizationStructure]:
    """Build the compact runtime registry for Wizard V1 visualization structure."""

    config = _string_object_dict(meta["schemas"]["WizardV1ConfigSchema"], context="WizardV1ConfigSchema")
    config_properties = _string_object_dict(config.get("properties"), context="WizardV1ConfigSchema.properties")
    visualization = _string_object_dict(
        config_properties.get("visualization"),
        context="WizardV1ConfigSchema.properties.visualization",
    )
    branches = visualization.get("oneOf")
    if not isinstance(branches, list):
        raise ValueError("WizardV1ConfigSchema.properties.visualization.oneOf must be a list")

    result: dict[str, WizardVisualizationStructure] = {}
    for index, raw_branch in enumerate(branches):
        branch = _string_object_dict(raw_branch, context=f"Wizard visualization branch {index}")
        properties = _string_object_dict(
            branch.get("properties"),
            context=f"Wizard visualization branch {index}.properties",
        )
        type_schema = _string_object_dict(
            properties.get("type"),
            context=f"Wizard visualization branch {index}.properties.type",
        )
        type_enum = type_schema.get("enum")
        if not isinstance(type_enum, list) or len(type_enum) != 1 or not isinstance(type_enum[0], str):
            raise ValueError(f"Wizard visualization branch {index} requires one string type discriminator")
        visualization_type = type_enum[0]
        required_value = branch.get("required", [])
        if not isinstance(required_value, list) or not all(isinstance(item, str) for item in required_value):
            raise ValueError(f"Wizard visualization branch {visualization_type!r}.required must contain strings")
        required = set(required_value)

        chart_settings: dict[str, WizardValueStructure] = {}
        raw_chart_settings = properties.get("chartSettings")
        if isinstance(raw_chart_settings, dict):
            chart_setting_properties = raw_chart_settings.get("properties")
            if isinstance(chart_setting_properties, dict):
                chart_settings = {
                    name: _wizard_value_structure(
                        value,
                        context=f"Wizard visualization {visualization_type}.chartSettings.{name}",
                    )
                    for name, value in sorted(chart_setting_properties.items())
                }

        slots = _wizard_slot_structures(
            properties,
            required,
            context=f"Wizard visualization {visualization_type}",
        )
        layers: dict[str, WizardLayerStructure] = {}
        raw_layers = properties.get("layers")
        if isinstance(raw_layers, dict):
            raw_items = raw_layers.get("items")
            if isinstance(raw_items, dict) and isinstance(raw_items.get("$ref"), str):
                schema_name = _schema_ref_name(
                    raw_items,
                    context=f"Wizard visualization {visualization_type}.layers.items",
                )
                layers = _wizard_layer_structures(
                    meta,
                    schema_name,
                    context=f"Wizard visualization {visualization_type} layer",
                )

        result[visualization_type] = {
            "properties": sorted(properties),
            "required": sorted(required),
            "slots": slots,
            "chart_settings": chart_settings,
            "layers": layers,
        }
    return dict(sorted(result.items()))


def _display_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _diff_json(before: object, after: object, *, pointer: str, lines: list[str]) -> None:
    if isinstance(before, dict) and isinstance(after, dict):
        before_keys = {key for key in before if isinstance(key, str)}
        after_keys = {key for key in after if isinstance(key, str)}
        if len(before_keys) != len(before) or len(after_keys) != len(after):
            raise TypeError("Wizard manifest diff requires string object keys")
        for key in sorted(before_keys | after_keys):
            child_pointer = f"{pointer}/{_json_pointer_token(key)}"
            if key not in before:
                lines.append(f"+ {child_pointer}: {_display_json(after[key])}")
            elif key not in after:
                lines.append(f"- {child_pointer}: {_display_json(before[key])}")
            else:
                _diff_json(before[key], after[key], pointer=child_pointer, lines=lines)
        return
    if type(before) is type(after) and before == after:
        return
    lines.append(f"~ {pointer or '/'}: {_display_json(before)} -> {_display_json(after)}")


def diff_wizard_schema_meta(before: WizardSchemaMeta, after: WizardSchemaMeta) -> str:
    """Render a stable JSON-pointer diff for two normalized Wizard manifests."""

    lines: list[str] = []
    _diff_json(before, after, pointer="", lines=lines)
    return "\n".join(lines) if lines else "No structural changes."


def _safe_name(name: str) -> str:
    return f"{name}_" if keyword.iskeyword(name) or name in RESERVED_METHODS else name


_CAMEL_SPLIT_RE = re.compile(r"[-_]|(?<=[a-z0-9])(?=[A-Z])")
_EDITOR_CREATE_SCHEMA_RE = re.compile(r"^CreateEditor(?P<ui_name>[A-Z][A-Za-z0-9]*?)(?:Node)?Entry$")
_EDITOR_FACTORY_METHOD_OVERRIDES = {
    "metric_node": "indicator",
}
_CONNECTOR_DEFAULT_OVERRIDES: dict[tuple[str, str], dict[str, object]] = {
    ("yateam", "ch_over_yt"): {"additional_cluster": ""},
}
_CONNECTOR_FIELD_ENUM_OVERRIDES: dict[tuple[str, str], dict[str, list[object]]] = {
    ("enterprise", "clickhouse"): {"secure": ["on", "off"]},
    ("yacloud", "clickhouse"): {"secure": ["on", "off"]},
    ("yateam", "clickhouse"): {"secure": ["on", "off"]},
}


def _class_name(value: str, suffix: str) -> str:
    return "".join(part.capitalize() for part in _CAMEL_SPLIT_RE.split(value) if part) + suffix


def _editor_factory_method_name(wire_type: str, schema_name: str) -> str:
    match = _EDITOR_CREATE_SCHEMA_RE.fullmatch(schema_name)
    if match is None or match.group("ui_name") == "Node":
        raise ValueError(
            f"Editor factory method cannot be derived from schema {schema_name!r}; "
            "expected CreateEditor<UiName>[Node]Entry"
        )
    method = _EDITOR_FACTORY_METHOD_OVERRIDES.get(wire_type, to_snake(match.group("ui_name")))
    if not method.isidentifier() or keyword.iskeyword(method) or method in RESERVED_METHODS:
        raise ValueError(
            f"Editor factory method {method!r} derived from schema {schema_name!r} "
            f"for wire type {wire_type!r} is not a safe public method name"
        )
    return method


def _visualization_factory_methods(visualization_types: list[str], *, family: str) -> dict[str, str]:
    methods: dict[str, str] = {}
    owners: dict[str, str] = {}
    for visualization_type in visualization_types:
        method = factory_method_name(visualization_type)
        if not method.isidentifier() or keyword.iskeyword(method) or method in RESERVED_METHODS:
            raise ValueError(
                f"{family} factory method {method!r} derived from visualization type "
                f"{visualization_type!r} is not a safe public method name"
            )
        previous_visualization_type = owners.get(method)
        if previous_visualization_type is not None:
            raise ValueError(
                f"{family} factory method collision: visualization types {previous_visualization_type!r} "
                f"and {visualization_type!r} both map to {method!r}"
            )
        owners[method] = visualization_type
        methods[visualization_type] = method
    return methods


def _node_class_name(wire_type: str) -> str:
    return "".join(part.capitalize() for part in wire_type.replace("-", "_").split("_"))


def _ql_class_name(viz_id: str) -> str:
    return "Ql" + viz_id[0].upper() + viz_id[1:] + "ChartCreate"


def _field_type(schema: dict[str, object]) -> str:
    enum = schema.get("enum")
    if isinstance(enum, list):
        return "enum"
    raw_type = schema.get("type")
    if isinstance(raw_type, list):
        raw_type = next((item for item in raw_type if item != "null"), "object")
    if raw_type is None and "default" in schema and schema["default"] is not None:
        default = schema["default"]
        if isinstance(default, bool):
            return "boolean"
        if isinstance(default, int):
            return "integer"
        if isinstance(default, float):
            return "number"
        if isinstance(default, str):
            return "string"
        if isinstance(default, list):
            return "array"
        if isinstance(default, dict):
            return "object"
    return str(raw_type or "object")


def _annotation_for_schema_type(field_type: str) -> str:
    if field_type == "string":
        return "str"
    if field_type == "integer":
        return "int"
    if field_type == "number":
        return "float"
    if field_type == "boolean":
        return "bool"
    if field_type == "array":
        return "Sequence[object]"
    if field_type == "object":
        return "Mapping[str, object]"
    return "object"


def _annotation_for_field(field: str, meta: ConnectorMeta) -> str:
    enum_values = meta["enum_restrictions"].get(field)
    if enum_values and all(isinstance(value, str) or value is None for value in enum_values):
        values = [value for value in enum_values if isinstance(value, str)]
        if not values:
            return "None"
        annotation = f"Literal[{', '.join(repr(value) for value in values)}]"
        return f"{annotation} | None" if None in enum_values else annotation
    field_meta = meta["fields"].get(field)
    if field_meta is not None and (value_types := field_meta.get("mapping_value_types")):
        value_annotation = " | ".join(
            "None" if value_type == "null" else _annotation_for_schema_type(value_type) for value_type in value_types
        )
        annotation = f"Mapping[str, {value_annotation}]"
        return f"{annotation} | None" if field_meta.get("mapping_nullable") else annotation
    field_type = field_meta["type"] if field_meta is not None else "object"
    annotation = _annotation_for_schema_type(field_type)
    return f"{annotation} | None" if field_meta is not None and field_meta.get("nullable") else annotation


def _connector_meta(
    schemas: dict[str, dict[str, object]],
    connector: str,
    ref: str,
    installation: str,
) -> ConnectorMeta:
    schema = schemas[_ref_name(ref)]
    properties = _schema_dict(schema.get("properties", {}), context=f"{connector}.properties")
    required = set(_string_list(schema.get("required", []), context=f"{connector}.required"))
    fields: dict[str, FieldMeta] = {}
    defaults: dict[str, object] = {}
    enums: dict[str, list[object]] = {}
    for field, field_schema in sorted(properties.items()):
        if field in READ_ONLY_FIELDS or field_schema.get("readOnly"):
            continue
        field_type = _field_type(field_schema)
        field_meta: FieldMeta = {"type": field_type}
        raw_type = field_schema.get("type")
        if isinstance(raw_type, list) and "null" in raw_type:
            field_meta["nullable"] = True
        additional_properties = field_schema.get("additionalProperties")
        if field_type == "object" and isinstance(additional_properties, dict):
            raw_value_types = additional_properties.get("type")
            if isinstance(raw_value_types, str):
                value_types = [raw_value_types]
            elif isinstance(raw_value_types, list) and all(
                isinstance(value_type, str) for value_type in raw_value_types
            ):
                value_types = raw_value_types
            else:
                value_types = []
            if value_types and set(value_types) <= {"string", "integer", "number", "boolean", "null"}:
                field_meta["mapping_value_types"] = value_types
                raw_field_type = field_schema.get("type")
                field_meta["mapping_nullable"] = isinstance(raw_field_type, list) and "null" in raw_field_type
        fields[field] = field_meta
        if "default" in field_schema and field_schema["default"] is not None:
            defaults[field] = field_schema["default"]
        enum_values = field_schema.get("enum")
        if isinstance(enum_values, list):
            nullable = isinstance(raw_type, list) and "null" in raw_type
            enums[field] = [item for item in enum_values if item is not None or nullable]
    for field, default in _CONNECTOR_DEFAULT_OVERRIDES.get((installation, connector), {}).items():
        if field not in fields:
            raise ValueError(f"Default override targets unknown field {installation}.{connector}.{field}")
        defaults[field] = default
    for field, enum_values in _CONNECTOR_FIELD_ENUM_OVERRIDES.get((installation, connector), {}).items():
        if field not in fields:
            raise ValueError(f"Enum override targets unknown field {installation}.{connector}.{field}")
        fields[field]["type"] = "enum"
        enums[field] = list(enum_values)
    return {
        "schema": _ref_name(ref),
        "required": sorted(field for field in required if field in fields and field not in LOCATION_FIELDS),
        "available_fields": sorted(fields),
        "fields": fields,
        "defaults": defaults,
        "enum_restrictions": enums,
    }


def _infer_connection_type(source_type: str, installation: str) -> str:
    lowered = source_type.lower()
    if source_type.startswith("CHYT_USER_AUTH_"):
        return "ch_over_yt_user_auth"
    if source_type.startswith("CHYT_"):
        return "ch_over_yt" if installation == "yateam" else "chyt"
    if source_type.startswith("CHYT_YTSAURUS_"):
        return "chyt"
    prefix_map = {
        "APPMETRICA_API": "appmetrica_api",
        "BIGQUERY": "bigquery",
        "CH_BILLING_ANALYTICS": "ch_billing_analytics",
        "CH_SMB_HEATMAPS": "smb_heatmaps",
        "CH_USAGE_TRACKING_YA_TEAM": "usage_tracking_ya_team",
        "CH_YA_MUSIC_PODCAST_STATS": "ch_ya_music_podcast_stats",
        "CH": "clickhouse",
        "EQUEO": "equeo",
        "EXTRACTOR_1C": "extractor1c",
        "GP": "greenplum",
        "GSHEETS": "gsheets",
        "JSON_API": "json_api",
        "KONTUR_MARKET": "kontur_market",
        "METRIKA_API": "metrika_api",
        "MONITORING": "monitoring",
        "MOYSKLAD": "moysklad",
        "MSSQL": "mssql",
        "MYSQL": "mysql",
        "ORACLE": "oracle",
        "PG": "postgres",
        "PROMQL": "promql",
        "SNOWFLAKE": "snowflake",
        "SOLOMON": "solomon",
        "SPEECHSENSE": "speechsense",
        "TRINO": "trino",
        "YDB": "ydb",
        "YQ": "yq",
    }
    for prefix, connection_type in prefix_map.items():
        if source_type == prefix or source_type.startswith(prefix + "_"):
            return connection_type
    return lowered.split("_", 1)[0]


def _source_params(schemas: dict[str, dict[str, object]], ref: str) -> dict[str, str]:
    source_schema = schemas[_ref_name(ref)]
    source_properties = _schema_dict(source_schema.get("properties", {}), context=f"{ref}.properties")
    parameters = source_properties.get("parameters", {})
    parameter_ref = parameters.get("$ref")
    if not isinstance(parameter_ref, str):
        return {}
    parameter_schema = schemas.get(_ref_name(parameter_ref), {})
    props = _schema_dict(parameter_schema.get("properties", {}), context=f"{parameter_ref}.properties")
    return {name: _annotation_for_schema_type(_field_type(prop_schema)) for name, prop_schema in sorted(props.items())}


def _source_meta(
    schemas: dict[str, dict[str, object]],
    source_type: str,
    ref: str,
    installation: str,
) -> SourceMeta:
    return {
        "schema": _ref_name(ref),
        "method": source_type.lower(),
        "connection_type": _infer_connection_type(source_type, installation),
        "parameters": _source_params(schemas, ref),
    }


def _editor_discriminator_mapping(
    value: object,
    *,
    schemas: Mapping[str, object],
    context: str,
) -> dict[str, str]:
    discriminator = _string_object_dict(value, context=context)
    property_name = discriminator.get("propertyName")
    if property_name != "type":
        raise ValueError(f"{context}.propertyName must be 'type', got {property_name!r}")
    mapping = _string_mapping(discriminator.get("mapping"), context=f"{context}.mapping")
    resolved: dict[str, str] = {}
    for wire_type, ref in sorted(mapping.items()):
        schema_name = _schema_ref_name({"$ref": ref}, context=f"{context}.mapping.{wire_type}")
        if schema_name not in schemas:
            raise ValueError(f"{context}.mapping.{wire_type} references missing schema {schema_name!r}")
        resolved[wire_type] = schema_name
    return resolved


def _editor_data_fields(schemas: dict[str, dict[str, object]], schema_name: str) -> dict[str, NodeFieldMeta]:
    schema = schemas[schema_name]
    schema_props = _string_object_dict(schema.get("properties", {}), context=f"{schema_name}.properties")
    data_raw = schema_props.get("data", {})
    data_schema = _string_object_dict(data_raw, context=f"{schema_name}.properties.data")
    data_props_raw = data_schema.get("properties", {})
    data_props = _schema_dict(data_props_raw, context=f"{schema_name}.properties.data.properties")
    data_required_raw = data_schema.get("required", [])
    data_required = set(_string_list(data_required_raw, context=f"{schema_name}.properties.data.required"))
    return {field: {"required": field in data_required} for field in sorted(data_props)}


def _chart_meta(schemas: dict[str, dict[str, object]]) -> ChartMeta:
    editor_read_nodes: dict[str, EditorReadNodeMeta] = {}
    if "GetEditorChartResult" in schemas:
        read_args = schemas["GetEditorChartResult"]
        read_props = _string_object_dict(
            read_args.get("properties", {}),
            context="GetEditorChartResult.properties",
        )
        read_entry = _string_object_dict(
            read_props.get("entry", {}),
            context="GetEditorChartResult.properties.entry",
        )
        read_mapping = _editor_discriminator_mapping(
            read_entry.get("discriminator"),
            schemas=schemas,
            context="GetEditorChartResult.properties.entry.discriminator",
        )
        editor_read_nodes = {
            wire_type: {"wire_type": wire_type, "read_schema": schema_name}
            for wire_type, schema_name in read_mapping.items()
        }

    editor_nodes: dict[str, EditorCreateNodeMeta] = {}
    if "CreateEditorChartArgs" in schemas:
        create_args = schemas["CreateEditorChartArgs"]
        create_props = _string_object_dict(
            create_args.get("properties", {}),
            context="CreateEditorChartArgs.properties",
        )
        create_entry = _string_object_dict(
            create_props.get("entry", {}),
            context="CreateEditorChartArgs.properties.entry",
        )
        all_of_raw = create_entry.get("allOf")
        if not isinstance(all_of_raw, list) or not all_of_raw:
            raise ValueError("CreateEditorChartArgs.properties.entry.allOf must be a non-empty list")
        discriminator_part = _string_object_dict(
            all_of_raw[0],
            context="CreateEditorChartArgs.properties.entry.allOf[0]",
        )
        create_mapping = _editor_discriminator_mapping(
            discriminator_part.get("discriminator"),
            schemas=schemas,
            context="CreateEditorChartArgs.properties.entry.allOf[0].discriminator",
        )

        editor_method_owners: dict[str, str] = {}
        for wire_type, schema_name in create_mapping.items():
            factory_method = _editor_factory_method_name(wire_type, schema_name)
            previous_wire_type = editor_method_owners.get(factory_method)
            if previous_wire_type is not None:
                raise ValueError(
                    f"Editor factory method collision: wire types {previous_wire_type!r} and "
                    f"{wire_type!r} both map to {factory_method!r}"
                )
            editor_method_owners[factory_method] = wire_type
            editor_nodes[wire_type] = {
                "wire_type": wire_type,
                "create_schema": schema_name,
                "data_fields": _editor_data_fields(schemas, schema_name),
                "factory_method": factory_method,
            }

    update_editor_nodes: dict[str, EditorNodeMeta] = {}
    if "UpdateEditorChartArgs" in schemas:
        update_args = schemas["UpdateEditorChartArgs"]
        update_props = _string_object_dict(
            update_args.get("properties", {}),
            context="UpdateEditorChartArgs.properties",
        )
        update_entry = _string_object_dict(
            update_props.get("entry", {}),
            context="UpdateEditorChartArgs.properties.entry",
        )
        update_mapping = _editor_discriminator_mapping(
            update_entry.get("discriminator"),
            schemas=schemas,
            context="UpdateEditorChartArgs.properties.entry.discriminator",
        )
        for wire_type, schema_name in update_mapping.items():
            update_editor_nodes[wire_type] = {
                "wire_type": wire_type,
                "create_schema": schema_name,
                "data_fields": _editor_data_fields(schemas, schema_name),
            }

    read_types = set(editor_read_nodes)
    create_only = sorted(set(editor_nodes) - read_types)
    if create_only:
        raise ValueError(f"Editor create types are missing from the read discriminator: {create_only!r}")
    update_only = sorted(set(update_editor_nodes) - read_types)
    if update_only:
        raise ValueError(f"Editor update types are missing from the read discriminator: {update_only!r}")

    return {
        "editor_read_nodes": editor_read_nodes,
        "editor_nodes": editor_nodes,
        "editor_update_nodes": update_editor_nodes,
    }


def build_metadata(
    installations: dict[str, Path],
    *,
    rpc_namespace_configs: Iterable[RpcNamespaceConfig] = RPC_NAMESPACE_CONFIGS,
) -> Metadata:
    out: Metadata = {"installations": {}}
    configs = tuple(rpc_namespace_configs)
    rpc_namespace_contracts: dict[str, tuple[str, RpcNamespaceContractMeta]] = {}
    dashboard_contracts: list[tuple[str, DashboardContractMeta]] = []
    dataset_read_contracts: list[tuple[str, DatasetReadContractMeta]] = []
    dataset_data_contracts: list[tuple[str, DatasetDataContractMeta]] = []
    dataset_data_missing: list[str] = []
    chart_data_contracts: list[tuple[str, ChartDataContractMeta]] = []
    chart_data_missing: list[str] = []
    permissions_contracts: list[tuple[str, PermissionsContractMeta]] = []
    entry_move_contracts: list[tuple[str, EntryMoveContractMeta]] = []
    entry_move_missing: list[str] = []
    entry_revisions_contracts: list[tuple[str, EntryRevisionsContractMeta]] = []
    entry_state_contracts: list[tuple[str, EntryStateContractMeta]] = []
    entry_state_missing: list[str] = []
    html_page_contracts: list[tuple[str, HtmlPageContractMeta]] = []
    screenshot_contracts: list[tuple[str, ScreenshotContractMeta]] = []
    ql_factory_methods = sorted(_visualization_factory_methods(sorted(QL_VIZ_SPECS), family="QL").values())
    for installation, spec_path in sorted(installations.items()):
        spec = _load_json(spec_path)
        installation_rpc_contracts = build_rpc_namespace_contracts(
            spec,
            configs=(
                config for config in configs if "installations" not in config or installation in config["installations"]
            ),
        )
        for namespace, contract in installation_rpc_contracts.items():
            previous_rpc = rpc_namespace_contracts.get(namespace)
            if previous_rpc is not None and previous_rpc[1] != contract:
                raise ValueError(
                    f"tagged RPC namespace {namespace!r} differs between {previous_rpc[0]!r} and {installation!r}"
                )
            rpc_namespace_contracts[namespace] = (installation, contract)
        schemas = _schemas(spec)
        validate_dataset_update_mode_contract(spec)
        dataset_read_contracts.append((installation, build_dataset_read_contract_meta(spec, installation=installation)))
        dashboard_contract = build_dashboard_contract_meta(spec)
        dashboard_contracts.append((installation, dashboard_contract))
        entry_revisions_contracts.append((installation, build_entry_revisions_contract_meta(spec)))
        entry_state_contract = build_entry_state_contract_meta(spec)
        if entry_state_contract is None:
            entry_state_missing.append(installation)
        else:
            entry_state_contracts.append((installation, entry_state_contract))
        entry_move_contract = build_entry_move_contract_meta(spec)
        if entry_move_contract is None:
            entry_move_missing.append(installation)
        else:
            entry_move_contracts.append((installation, entry_move_contract))
        html_page_contract = build_html_page_contract_meta(spec)
        html_page_contracts.append((installation, html_page_contract))
        screenshot_contract = build_screenshot_contract_meta(spec)
        if screenshot_contract is not None:
            screenshot_contracts.append((installation, screenshot_contract))
        dataset_data_contract = build_dataset_data_contract_meta(spec)
        if dataset_data_contract is None:
            dataset_data_missing.append(installation)
        else:
            dataset_data_contracts.append((installation, dataset_data_contract))
        chart_data_contract = build_chart_data_contract_meta(spec)
        if chart_data_contract is None:
            chart_data_missing.append(installation)
        else:
            chart_data_contracts.append((installation, chart_data_contract))
        permissions_contracts.append((installation, build_permissions_contract_meta(spec)))
        connection_discriminator = _string_object_dict(
            schemas["ConnectionCreate"].get("discriminator"),
            context="ConnectionCreate.discriminator",
        )
        source_discriminator = _string_object_dict(
            schemas["DataSourceStrict"].get("discriminator"),
            context="DataSourceStrict.discriminator",
        )
        connection_mapping = _string_mapping(
            connection_discriminator.get("mapping"),
            context="ConnectionCreate.discriminator.mapping",
        )
        source_mapping = _string_mapping(
            source_discriminator.get("mapping"),
            context="DataSourceStrict.discriminator.mapping",
        )
        chart_meta = _chart_meta(schemas)
        installation_metadata: InstallationMetadata = {
            "name": installation,
            "namespaces": list(NAMESPACES[installation]),
            "connectors": {
                connector: _connector_meta(schemas, connector, ref, installation)
                for connector, ref in sorted(connection_mapping.items())
            },
            "dataset_sources": {
                source_type: _source_meta(schemas, source_type, ref, installation)
                for source_type, ref in sorted(source_mapping.items())
            },
            "charts": chart_meta,
            "chart_factories": {
                "wizard": [],
                "ql": ql_factory_methods,
                "editor": sorted(node["factory_method"] for node in chart_meta["editor_nodes"].values()),
            },
        }
        wizard_manifest = build_wizard_schema_meta(spec)
        wizard_structure = build_wizard_visualization_structure(wizard_manifest)
        installation_metadata["wizard"] = {
            "fingerprint": wizard_schema_fingerprint(wizard_manifest),
            "manifest": wizard_manifest,
            "visualization_structure": wizard_structure,
            "field_structure": build_wizard_field_structure(wizard_manifest),
        }
        installation_metadata["chart_factories"]["wizard"] = sorted(
            _visualization_factory_methods(sorted(wizard_structure), family="Wizard").values()
        )
        out["installations"][installation] = installation_metadata
    if dataset_read_contracts:
        canonical_installation, canonical_dataset_read = dataset_read_contracts[0]
        for installation, candidate in dataset_read_contracts[1:]:
            if candidate != canonical_dataset_read:
                raise ValueError(
                    f"getDataset read schemas differ between {canonical_installation!r} and {installation!r}"
                )
        out["dataset_read"] = canonical_dataset_read
    if dashboard_contracts:
        canonical_installation, canonical_dashboard = dashboard_contracts[0]
        for installation, candidate in dashboard_contracts[1:]:
            if candidate != canonical_dashboard:
                raise ValueError(
                    f"Dashboard V2 schema closure differs between {canonical_installation!r} and {installation!r}"
                )
        out["dashboard"] = canonical_dashboard
    if html_page_contracts:
        canonical_installation, canonical_html_page = html_page_contracts[0]
        for installation, candidate in html_page_contracts[1:]:
            if candidate != canonical_html_page:
                raise ValueError(f"HTML-page schemas differ between {canonical_installation!r} and {installation!r}")
        out["html_page"] = canonical_html_page
    if screenshot_contracts:
        canonical_installation, canonical_screenshot = screenshot_contracts[0]
        for installation, candidate in screenshot_contracts[1:]:
            if candidate != canonical_screenshot:
                raise ValueError(f"Screenshot schemas differ between {canonical_installation!r} and {installation!r}")
        out["screenshot"] = canonical_screenshot
    if dataset_data_contracts and dataset_data_missing:
        raise ValueError(
            "getDatasetData availability differs between installations: "
            f"present on {[name for name, _ in dataset_data_contracts]!r}, missing on {dataset_data_missing!r}"
        )
    if dataset_data_contracts:
        canonical_installation, canonical_dataset_data = dataset_data_contracts[0]
        for installation, candidate in dataset_data_contracts[1:]:
            if candidate != canonical_dataset_data:
                raise ValueError(
                    f"getDatasetData schemas differ between {canonical_installation!r} and {installation!r}"
                )
        out["dataset_data"] = canonical_dataset_data
    if chart_data_contracts and chart_data_missing:
        raise ValueError(
            "getChartData availability differs between installations: "
            f"present on {[name for name, _ in chart_data_contracts]!r}, missing on {chart_data_missing!r}"
        )
    if chart_data_contracts:
        canonical_installation, canonical_chart_data = chart_data_contracts[0]
        aggregation = canonical_chart_data.get("wizard_aggregation")
        aggregation_installation = canonical_installation
        for installation, candidate in chart_data_contracts[1:]:
            if (
                candidate["roots"] != canonical_chart_data["roots"]
                or candidate["schemas"] != canonical_chart_data["schemas"]
            ):
                raise ValueError(f"getChartData schemas differ between {canonical_installation!r} and {installation!r}")
            candidate_aggregation = candidate.get("wizard_aggregation")
            if candidate_aggregation is None:
                continue
            if aggregation is not None and candidate_aggregation != aggregation:
                raise ValueError(
                    f"getChartData Wizard aggregation differs between {aggregation_installation!r} and {installation!r}"
                )
            aggregation = candidate_aggregation
            aggregation_installation = installation
        if aggregation is not None:
            canonical_chart_data["wizard_aggregation"] = aggregation
        out["chart_data"] = canonical_chart_data
    if permissions_contracts:
        canonical_installation, canonical_permissions = max(
            permissions_contracts, key=lambda item: "SharedEntryPermissions" in item[1]["schemas"]
        )
        canonical_comparable_schemas = _comparable_permissions_schemas(canonical_permissions)
        for installation, candidate in permissions_contracts:
            if candidate["roots"] != canonical_permissions["roots"] or (
                candidate != canonical_permissions
                and (
                    "SharedEntryPermissions" in candidate["schemas"]
                    or _comparable_permissions_schemas(candidate) != canonical_comparable_schemas
                )
            ):
                raise ValueError(f"Permissions schemas differ between {canonical_installation!r} and {installation!r}")
        out["permissions"] = canonical_permissions
    if entry_move_missing:
        raise ValueError(f"moveFolderEntry is missing from installations: {entry_move_missing!r}")
    if entry_move_contracts:
        canonical_move_installation, canonical_entry_move = entry_move_contracts[0]
        for installation, candidate in entry_move_contracts[1:]:
            if candidate != canonical_entry_move:
                raise ValueError(
                    f"moveFolderEntry schemas differ between {canonical_move_installation!r} and {installation!r}"
                )
        out["entry_move"] = canonical_entry_move
    if entry_revisions_contracts:
        canonical_revisions_installation, canonical_entry_revisions = entry_revisions_contracts[0]
        for installation, candidate in entry_revisions_contracts[1:]:
            if candidate != canonical_entry_revisions:
                raise ValueError(
                    f"getRevisions schemas differ between {canonical_revisions_installation!r} and {installation!r}"
                )
        out["entry_revisions"] = canonical_entry_revisions
    if entry_state_contracts and entry_state_missing:
        raise ValueError(
            "entry state availability differs between installations: "
            f"present on {[name for name, _ in entry_state_contracts]!r}, missing on {entry_state_missing!r}"
        )
    if entry_state_contracts:
        canonical_state_installation, canonical_entry_state = entry_state_contracts[0]
        for installation, candidate in entry_state_contracts[1:]:
            if candidate != canonical_entry_state:
                raise ValueError(
                    f"entryState schemas differ between {canonical_state_installation!r} and {installation!r}"
                )
        out["entry_state"] = canonical_entry_state
    if rpc_namespace_contracts:
        out["rpc_namespaces"] = {
            namespace: contract for namespace, (_, contract) in sorted(rpc_namespace_contracts.items())
        }
    editor_methods_by_wire_type: dict[str, tuple[str, str]] = {}
    for installation, info in sorted(out["installations"].items()):
        for wire_type, node_meta in sorted(info["charts"]["editor_nodes"].items()):
            method = node_meta["factory_method"]
            previous = editor_methods_by_wire_type.get(wire_type)
            if previous is not None and previous[1] != method:
                raise ValueError(
                    f"Editor wire type {wire_type!r} maps to factory methods "
                    f"{previous[1]!r} in {previous[0]!r} and {method!r} in {installation!r}"
                )
            editor_methods_by_wire_type[wire_type] = (installation, method)
    return out


def _emit_literal(value: object) -> str:
    return repr(value)


def _wizard_python_field_name(wire_name: str) -> str:
    value = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", wire_name).replace("-", "_").lower()
    if not value.isidentifier():
        value = re.sub(r"\W", "_", value)
    if value[:1].isdigit():
        value = f"field_{value}"
    return f"{value}_" if keyword.iskeyword(value) else value


def _wizard_inline_model_name(path: tuple[str, ...], *, read: bool) -> str:
    stem = "".join(part[:1].upper() + part[1:] for value in path for part in _CAMEL_SPLIT_RE.split(value) if part)
    return f"{stem}{'ReadDTO' if read else 'DTO'}"


def _wizard_contract(metadata: Metadata) -> WizardContractMeta | None:
    contracts = [
        (installation, info["wizard"])
        for installation, info in sorted(metadata["installations"].items())
        if "wizard" in info
    ]
    if not contracts:
        return None
    canonical_installation, canonical = contracts[0]
    for installation, candidate in contracts[1:]:
        if candidate["fingerprint"] != canonical["fingerprint"]:
            diff = diff_wizard_schema_meta(canonical["manifest"], candidate["manifest"])
            raise ValueError(
                f"Wizard schema fingerprint differs between {canonical_installation!r} and {installation!r}:\n{diff}"
            )
    return canonical


class _PydanticSchemaEmitter:
    """Emit the focused Pydantic subset shared by Wizard and Dashboard schemas."""

    def __init__(
        self,
        schemas: Mapping[str, JsonValue],
        *,
        read: bool,
        contract: str,
        open_schema_refs: Mapping[str, str] | frozenset[str] = frozenset(),
        field_name_overrides: Mapping[tuple[str, ...], str] | None = None,
        model_name_overrides: Mapping[tuple[str, ...], str] | None = None,
        use_schema_defaults: bool = False,
        payload_methods: Literal["none", "roots", "recursive"] = "none",
        strict_write_extra: bool = False,
        empty_object_models: bool = False,
        alias_only_read_schemas: frozenset[str] = frozenset(),
        wire_name_overrides: Mapping[str, str] | None = None,
        root_models: frozenset[str] = frozenset(),
        conflicting_properties: Mapping[str, tuple[str, ...]] | None = None,
    ) -> None:
        self._schemas = schemas
        self._read = read
        self._contract = contract
        self._open_schema_refs = (
            dict(open_schema_refs)
            if isinstance(open_schema_refs, Mapping)
            else dict.fromkeys(open_schema_refs, "dict[str, JsonValue]")
        )
        self._field_name_overrides = dict(field_name_overrides or {})
        self._model_name_overrides = dict(model_name_overrides or {})
        self._use_schema_defaults = use_schema_defaults
        self._payload_methods = payload_methods
        self._strict_write_extra = strict_write_extra
        self._empty_object_models = empty_object_models
        self._alias_only_read_schemas = alias_only_read_schemas
        self._payload_schemas: set[str] = set()
        self._payload_paths: set[tuple[str, ...]] = set()
        self._root_level_paths: set[tuple[str, ...]] = set()
        self._payload_root_names: set[str] = set()
        self._wire_name_overrides = dict(wire_name_overrides or {})
        self._root_models = root_models
        self._conflicting_properties = dict(conflicting_properties or {})
        self._lines: list[str] = []
        self._emitted: set[str] = set()
        self._emitted_components: dict[str, str] = {}
        self._emitted_paths: dict[str, tuple[str, ...]] = {}
        self._emitting: set[str] = set()
        self._definitions: dict[str, tuple[str, bool]] = {}
        self._definitions_by_schema: dict[tuple[str, bool], str] = {}
        self._definitions_by_schema_and_payload: dict[tuple[str, bool, bool], str] = {}

    def emit(self, schema_names: Iterable[str]) -> str:
        roots = sorted(set(schema_names))
        if self._payload_methods != "none":
            self._payload_root_names.update(roots)
            for schema_name in roots:
                raw = self._schemas.get(schema_name)
                if raw is None:
                    raise ValueError(f"{self._contract} contract references missing schema {schema_name!r}")
                self._collect_payload_schemas(
                    self._schema_object(raw, context=schema_name), path=(schema_name,), seen=frozenset({schema_name})
                )
        for schema_name in roots:
            self._emit_named(schema_name)
        return "\n".join(self._lines)

    def _collect_payload_schemas(
        self,
        schema: dict[str, JsonValue],
        *,
        path: tuple[str, ...],
        seen: frozenset[str],
    ) -> None:
        if self._payload_methods == "roots":
            self._root_level_paths.add(path)
        ref = schema.get("$ref")
        if isinstance(ref, str):
            name = _ref_name(ref)
            if self._payload_methods == "roots":
                self._payload_root_names.add(name)
            if name not in seen:
                raw = self._schemas.get(name)
                if raw is None:
                    raise ValueError(f"{self._contract} contract references missing schema {name!r}")
                self._collect_payload_schemas(self._schema_object(raw, context=name), path=(name,), seen=seen | {name})
            return
        for union_key in ("oneOf", "anyOf"):
            branches = schema.get(union_key)
            if isinstance(branches, list):
                for index, branch in enumerate(branches):
                    self._collect_payload_schemas(
                        self._schema_object(branch, context=union_key),
                        path=(*path, f"{union_key}{index}"),
                        seen=seen,
                    )
                return
        if isinstance(schema.get("allOf"), list):
            variants = self._all_of_variants(schema, context="payload", seen=frozenset())
            for index, variant in enumerate(variants):
                self._collect_payload_schemas(
                    variant, path=(*path, f"allOf{index}") if len(variants) > 1 else path, seen=seen
                )
            return
        raw_type = schema.get("type")
        if isinstance(raw_type, list):
            for item in raw_type:
                if isinstance(item, str):
                    self._collect_payload_schemas({**schema, "type": item}, path=(*path, item), seen=seen)
            return
        if schema.get("type") == "object" or isinstance(schema.get("properties"), dict):
            self._payload_schemas.add(_canonical_json(schema))
            self._payload_paths.add(path)
        if self._payload_methods != "recursive":
            return
        properties = schema.get("properties")
        if isinstance(properties, dict):
            for name, child in properties.items():
                self._collect_payload_schemas(
                    self._schema_object(child, context="property"), path=(*path, name), seen=seen
                )
        additional = schema.get("additionalProperties")
        if isinstance(additional, dict):
            self._collect_payload_schemas(additional, path=(*path, "value"), seen=seen)
        items = schema.get("items")
        if isinstance(items, dict):
            self._collect_payload_schemas(items, path=(*path, "item"), seen=seen)
        prefix_items = schema.get("prefixItems")
        if isinstance(prefix_items, list):
            for index, item in enumerate(prefix_items):
                self._collect_payload_schemas(
                    self._schema_object(item, context="prefixItems"), path=(*path, f"item{index}"), seen=seen
                )

    def _model_name(self, path: tuple[str, ...]) -> str:
        return self._model_name_overrides.get(path, _wizard_inline_model_name(path, read=self._read))

    def _schema_object(self, value: JsonValue, *, context: str) -> dict[str, JsonValue]:
        if not isinstance(value, dict):
            raise TypeError(f"{context} must be an object")
        return value

    def _emit_named(self, schema_name: str, *, nested_reference: bool = False) -> str:
        root_name = self._model_name_overrides.get(
            (schema_name,), _wizard_schema_dto_name(schema_name, read=self._read)
        )
        name = f"{root_name}NestedReference" if nested_reference else root_name
        path = (schema_name, "nestedReference") if nested_reference else (schema_name,)
        if name in self._emitted:
            previous_path = self._emitted_paths[name]
            if previous_path != path:
                previous = f"#/components/schemas/{_json_pointer_token(previous_path[0])}"
                if len(previous_path) > 1:
                    previous += f" (schema path {previous_path[1:]!r})"
                current = f"#/components/schemas/{_json_pointer_token(schema_name)}"
                raise ValueError(
                    f"{self._contract} generated model name {name!r} collides between {previous} and {current}"
                )
            return name
        if name in self._emitting:
            raise ValueError(f"Recursive {self._contract} schema {schema_name!r} is not supported")
        raw = self._schemas.get(schema_name)
        if raw is None:
            raise ValueError(f"{self._contract} contract references missing schema {schema_name!r}")
        schema = self._schema_object(raw, context=f"{self._contract} schema {schema_name}")
        self._emitting.add(name)
        annotation = self._annotation(schema, path=path, preferred_name=name)
        if annotation != name:
            if schema_name in self._root_models:
                self._lines.append(f"class {name}(RootModel[{annotation}]):")
                self._lines.append("    model_config = ConfigDict(strict=True)")
            elif (
                not self._read
                and not nested_reference
                and self._contract == "tagged RPC"
                and self._payload_methods == "recursive"
                and isinstance(schema.get("anyOf"), list)
            ):
                self._lines.extend(
                    (
                        f"class {name}(RootModel[{annotation}]):",
                        "    def to_payload(self) -> dict[str, object]:",
                        '        return self.root.model_dump(mode="json", by_alias=True, exclude_unset=True)',
                    )
                )
            else:
                self._lines.append(f"{name} = {annotation}")
            self._lines.append("")
            self._emitted.add(name)
            self._emitted_components[name] = schema_name
            self._emitted_paths[name] = path
        self._emitting.remove(name)
        return name

    @staticmethod
    def _read_union_branch_annotation(
        annotation: str, *, known_properties: frozenset[str], branch_properties: frozenset[str]
    ) -> str:
        return (
            f"Annotated[{annotation}, BeforeValidator(partial(_validate_tagged_rpc_read_union_branch, "
            f"known_properties=frozenset({sorted(known_properties)!r}), "
            f"branch_properties=frozenset({sorted(branch_properties)!r})))]"
        )

    def _annotation(
        self,
        schema: dict[str, JsonValue],
        *,
        path: tuple[str, ...],
        preferred_name: str | None = None,
    ) -> str:
        ref = schema.get("$ref")
        if isinstance(ref, str):
            schema_name = _ref_name(ref)
            if schema_name in self._open_schema_refs:
                return self._open_schema_refs[schema_name]
            nested_reference = (
                self._payload_methods == "roots"
                and schema_name in self._payload_root_names
                and path not in self._root_level_paths
            )
            return self._emit_named(schema_name, nested_reference=nested_reference)

        raw_type = schema.get("type")
        enum = schema.get("enum")
        if isinstance(enum, list) and enum:
            literal = f"Literal[{', '.join(_emit_literal(value) for value in enum)}]"
            if raw_type == "string":
                return self._with_constraints(
                    literal, schema, length_key="minLength", max_length_key="maxLength", pattern=True
                )
            if raw_type == "integer" or raw_type == "number":
                return self._with_constraints(literal, schema, minimum=True)
            return literal

        for union_key in ("oneOf", "anyOf"):
            branches = schema.get(union_key)
            if isinstance(branches, list):
                branch_schemas = [
                    self._schema_object(branch, context=f"{'.'.join(path)}.{union_key}[{index}]")
                    for index, branch in enumerate(branches)
                ]
                branch_properties: list[frozenset[str]] | None = None
                if self._read and self._contract == "tagged RPC" and union_key == "anyOf":
                    resolved: list[dict[str, JsonValue]] = []
                    for index, branch_schema in enumerate(branch_schemas):
                        if branch_schema.get("type") == "null":
                            break
                        try:
                            variants = self._object_variants(
                                branch_schema, context=f"{'.'.join(path)}.anyOf[{index}]", seen=frozenset()
                            )
                        except ValueError:
                            break
                        if (
                            len(variants) != 1
                            or variants[0].get("additionalProperties") is not False
                            or not isinstance(variants[0].get("properties"), dict)
                        ):
                            break
                        resolved.append(variants[0])
                    if len(resolved) == len(branch_schemas) and resolved:
                        branch_properties = [
                            frozenset(
                                key
                                for wire_name in cast(dict[str, JsonValue], item["properties"])
                                for key in (wire_name, _wizard_python_field_name(wire_name))
                            )
                            for item in resolved
                        ]
                constrained_nullable_index: int | None = None
                if union_key == "anyOf":
                    non_null_indices = [
                        index
                        for index, branch_schema in enumerate(branch_schemas)
                        if branch_schema.get("type") != "null"
                    ]
                    if (
                        len(non_null_indices) == 1
                        and all(
                            index == non_null_indices[0] or branch_schema.get("type") == "null"
                            for index, branch_schema in enumerate(branch_schemas)
                        )
                        and any(
                            key in branch_schemas[non_null_indices[0]]
                            for key in ("maxItems", "minItems", "minLength", "minimum")
                        )
                    ):
                        constrained_nullable_index = non_null_indices[0]

                annotations: list[str] = []
                constrained_nullable_schema: dict[str, JsonValue] | None = None
                for index, branch_schema in enumerate(branch_schemas):
                    emitted_schema = branch_schema
                    if index == constrained_nullable_index:
                        constrained_nullable_schema = branch_schema
                        emitted_schema = {
                            key: value
                            for key, value in branch_schema.items()
                            if key not in {"maxItems", "minItems", "minLength", "minimum"}
                        }
                    branch_annotation = self._annotation(emitted_schema, path=(*path, f"{union_key}{index}"))
                    if branch_properties is not None:
                        branch_annotation = self._read_union_branch_annotation(
                            branch_annotation,
                            known_properties=frozenset().union(*branch_properties),
                            branch_properties=branch_properties[index],
                        )
                    annotations.append(branch_annotation)
                annotation = " | ".join(dict.fromkeys(annotations))
                if constrained_nullable_schema is not None:
                    constrained_type = constrained_nullable_schema.get("type")
                    if constrained_type == "string":
                        annotation = self._with_constraints(
                            annotation,
                            constrained_nullable_schema,
                            length_key="minLength",
                        )
                    elif constrained_type == "array":
                        annotation = self._with_constraints(
                            annotation,
                            constrained_nullable_schema,
                            length_key="minItems",
                            max_length_key="maxItems",
                        )
                    elif constrained_type in {"integer", "number"}:
                        annotation = self._with_constraints(annotation, constrained_nullable_schema, minimum=True)
                discriminator = schema.get("discriminator")
                discriminator_property = discriminator.get("propertyName") if isinstance(discriminator, dict) else None
                # Pydantic 2.0 cannot reuse a discriminated type alias inside nested models.
                # Dashboard variants already carry disjoint Literal tags, so their plain union
                # preserves validation semantics across the supported Pydantic range.
                if isinstance(discriminator_property, str) and self._contract != "Dashboard":
                    property_name = _wizard_python_field_name(discriminator_property)
                    return f"Annotated[{annotation}, Field(discriminator={property_name!r})]"
                if self._read and self._contract == "Permissions":
                    # The success projection can be empty. Discriminate explicit errors
                    # before tolerant success parsing, including unknown error codes.
                    for index, branch in enumerate(branch_schemas):
                        properties = branch.get("properties")
                        if isinstance(properties, dict) and "error" in properties:
                            error_model = annotations[index]
                            return (
                                f"Annotated[{annotation}, BeforeValidator("
                                f"lambda value: {error_model}.model_validate(value) "
                                "if isinstance(value, dict) and 'error' in value else value)]"
                            )
                return annotation

        if isinstance(schema.get("allOf"), list):
            variants = self._all_of_variants(schema, context=".".join(path), seen=frozenset())
            annotations = [
                self._emit_object(
                    variant,
                    path=(*path, f"allOf{index}") if len(variants) > 1 else path,
                    preferred_name=preferred_name if len(variants) == 1 else None,
                )
                for index, variant in enumerate(variants)
            ]
            return " | ".join(dict.fromkeys(annotations))

        if isinstance(raw_type, list):
            annotations = [
                self._annotation(
                    {**schema, "type": item},
                    path=(*path, str(item)),
                    preferred_name=preferred_name if len(raw_type) == 1 else None,
                )
                for item in raw_type
                if isinstance(item, str)
            ]
            return " | ".join(dict.fromkeys(annotations)) or "JsonValue"

        if raw_type == "string":
            return self._with_constraints(
                "str", schema, length_key="minLength", max_length_key="maxLength", pattern=True
            )
        if raw_type == "integer":
            return self._with_constraints("int", schema, minimum=True)
        if raw_type == "number":
            annotation = "int | float" if self._contract in {"Permissions", "tagged RPC"} else "float"
            return self._with_constraints(annotation, schema, minimum=True)
        if raw_type == "boolean":
            return "bool"
        if raw_type == "null":
            return "None"
        if raw_type == "array" or "items" in schema or "prefixItems" in schema:
            prefix_items = schema.get("prefixItems")
            if isinstance(prefix_items, list) and prefix_items:
                annotations = [
                    self._annotation(
                        self._schema_object(item, context=f"{'.'.join(path)}.prefixItems[{index}]"),
                        path=(*path, f"item{index}"),
                    )
                    for index, item in enumerate(prefix_items)
                ]
                if self._contract == "tagged RPC":
                    items = schema.get("items")
                    tail_annotation = (
                        self._annotation(items, path=(*path, "item")) if isinstance(items, dict) else "JsonValue"
                    )
                    prefix_adapters = (
                        f"({', '.join(f'TypeAdapter({item})' for item in annotations)}"
                        f"{',' if len(annotations) == 1 else ''})"
                    )
                    tail_adapter = f"TypeAdapter({tail_annotation})" if items is not False else "None"
                    annotation = (
                        "Annotated[list[object], BeforeValidator(partial(_validate_tagged_rpc_prefix_items, "
                        f"prefix_adapters={prefix_adapters}, tail_adapter={tail_adapter}))]"
                    )
                else:
                    annotation = f"Annotated[tuple[{', '.join(annotations)}], BeforeValidator(_json_array_to_tuple)]"
                return self._with_constraints(
                    annotation,
                    schema,
                    length_key="minItems",
                    max_length_key="maxItems",
                )
            items = schema.get("items")
            item_annotation = self._annotation(items, path=(*path, "item")) if isinstance(items, dict) else "JsonValue"
            return self._with_constraints(
                f"list[{item_annotation}]",
                schema,
                length_key="minItems",
                max_length_key="maxItems",
            )

        properties = schema.get("properties")
        if raw_type == "object" or isinstance(properties, dict):
            if isinstance(properties, dict) and properties:
                return self._emit_object(schema, path=path, preferred_name=preferred_name)
            additional = schema.get("additionalProperties")
            if additional is False or (self._empty_object_models and additional is None):
                return self._emit_object(schema, path=path, preferred_name=preferred_name)
            required = schema.get("required")
            if self._contract == "tagged RPC" and isinstance(required, list) and required:
                raise ValueError(
                    f"tagged RPC schema {'.'.join(path)} has required property {required[0]!r} "
                    "that a map alias cannot validate"
                )
            if isinstance(additional, dict) and additional:
                value_annotation = self._annotation(additional, path=(*path, "value"))
            else:
                value_annotation = "JsonValue"
            return f"dict[str, {value_annotation}]"

        return "JsonValue"

    def _with_constraints(
        self,
        annotation: str,
        schema: Mapping[str, JsonValue],
        *,
        length_key: str | None = None,
        max_length_key: str | None = None,
        minimum: bool = False,
        pattern: bool = False,
    ) -> str:
        constraints: list[str] = []
        if length_key is not None and isinstance(schema.get(length_key), int):
            constraints.append(f"min_length={schema[length_key]!r}")
        if max_length_key is not None and isinstance(schema.get(max_length_key), int):
            constraints.append(f"max_length={schema[max_length_key]!r}")
        if minimum and isinstance(schema.get("minimum"), (int, float)):
            constraints.append(f"ge={schema['minimum']!r}")
        if minimum and isinstance(schema.get("exclusiveMinimum"), (int, float)):
            constraints.append(f"gt={schema['exclusiveMinimum']!r}")
        if minimum and isinstance(schema.get("maximum"), (int, float)):
            constraints.append(f"le={schema['maximum']!r}")
        pattern_validation = None
        pattern_value = schema.get("pattern")
        if pattern and isinstance(pattern_value, str):
            if self._contract == "tagged RPC":
                pattern_validation = (
                    "AfterValidator(partial(_validate_tagged_rpc_pattern, "
                    f"pattern={_python_tagged_rpc_pattern(pattern_value)!r}))"
                )
            elif self._contract in _PYDANTIC_PATTERN_CONTRACTS:
                constraints.append(f"pattern={_pydantic_pattern(pattern_value, contract=self._contract)!r}")
            else:
                constraints.append(f"pattern={pattern_value!r}")
        metadata: list[str] = []
        if constraints:
            metadata.append(f"Field({', '.join(constraints)})")
        if pattern_validation is not None:
            metadata.append(pattern_validation)
        if not metadata:
            return annotation
        return f"Annotated[{annotation}, {', '.join(metadata)}]"

    def _object_extra(self, schema: Mapping[str, JsonValue]) -> str:
        if self._read:
            return "ignore"
        if self._strict_write_extra:
            return "forbid"
        additional = schema.get("additionalProperties")
        return "allow" if additional is True or isinstance(additional, dict) else "forbid"

    @staticmethod
    def _embed_field_alias(annotation: str, alias: str) -> tuple[str, bool]:
        if not annotation.startswith("Annotated["):
            return annotation, False
        # Only the outermost Field can describe the model field. Nested tuple items may
        # contain Field constraints while the outer annotation ends in BeforeValidator.
        expression = ast.parse(annotation, mode="eval").body
        if (
            not isinstance(expression, ast.Subscript)
            or not isinstance(expression.value, ast.Name)
            or expression.value.id != "Annotated"
            or not isinstance(expression.slice, ast.Tuple)
        ):
            return annotation, False
        field_metadata = next(
            (
                metadata
                for metadata in expression.slice.elts
                if isinstance(metadata, ast.Call)
                and isinstance(metadata.func, ast.Name)
                and metadata.func.id == "Field"
            ),
            None,
        )
        if field_metadata is None or any(keyword.arg == "alias" for keyword in field_metadata.keywords):
            return annotation, False
        field_metadata.keywords.append(ast.keyword(arg="alias", value=ast.Constant(value=alias)))
        return ast.unparse(expression), True

    def _emit_object(
        self,
        schema: dict[str, JsonValue],
        *,
        path: tuple[str, ...],
        preferred_name: str | None,
    ) -> str:
        canonical = _canonical_json(schema)
        alias_only_read = self._read and self._contract == "tagged RPC" and path[0] in self._alias_only_read_schemas
        payload_eligible = (
            canonical in self._payload_schemas
            if self._payload_methods == "recursive"
            else self._payload_methods == "roots" and path in self._payload_paths
        )
        if preferred_name is None:
            existing_name = (
                self._definitions_by_schema_and_payload.get((canonical, payload_eligible, alias_only_read))
                if self._payload_methods == "roots"
                else self._definitions_by_schema.get((canonical, alias_only_read))
            )
            if existing_name is not None:
                return existing_name

        name = preferred_name or self._model_name(path)
        previous = self._definitions.get(name)
        if previous is not None:
            if previous[0] == canonical and previous[1] != alias_only_read:
                raise ValueError(f"{self._contract} inline model {name} has conflicting read alias policies")
            if previous[0] != canonical:
                raise ValueError(f"{self._contract} inline model name collision for {name}")
            return name
        self._definitions[name] = (canonical, alias_only_read)

        properties_value = schema.get("properties")
        properties = properties_value if isinstance(properties_value, dict) else {}
        required_value = schema.get("required")
        required = (
            {value for value in required_value if isinstance(value, str)} if isinstance(required_value, list) else set()
        )
        if self._contract == "tagged RPC" and isinstance(required_value, list):
            for index, wire_name in enumerate(required_value):
                if wire_name not in properties:
                    raise ValueError(
                        f"Unsupported behavior-bearing tagged RPC schema feature at "
                        f"/schemas/{_json_pointer_token(path[0])}/required/{index}: "
                        f"required property {wire_name!r} is not declared in generated model {name!r}"
                    )

        fields: list[tuple[str, str, str, bool, bool]] = []
        for wire_name, raw_field_schema in sorted(properties.items()):
            if not isinstance(raw_field_schema, dict):
                raise TypeError(f"{self._contract} schema {'.'.join(path)}.{wire_name} must be an object")
            python_name = self._field_name_overrides.get(
                (*path, wire_name),
                self._wire_name_overrides.get(wire_name, _wizard_python_field_name(wire_name)),
            )
            if self._contract == "tagged RPC" and payload_eligible and python_name == "to_payload":
                pointer = f"/schemas/{_json_pointer_token(path[0])}/properties/{_json_pointer_token(wire_name)}"
                raise ValueError(
                    f"Unsupported behavior-bearing tagged RPC schema feature at {pointer}: "
                    f"wire property {wire_name!r} shadows generated method {python_name!r}"
                )
            annotation = self._annotation(raw_field_schema, path=(*path, wire_name))
            alias_in_annotation = False
            if python_name != wire_name:
                annotation, alias_in_annotation = self._embed_field_alias(annotation, wire_name)
            fields.append((python_name, wire_name, annotation, wire_name in required, alias_in_annotation))

        extra = self._object_extra(schema)
        populate_by_name = not alias_only_read
        self._lines.append(f"class {name}(BaseModel):")
        self._lines.append(
            f"    model_config = ConfigDict(extra={extra!r}, populate_by_name={populate_by_name!r}, strict=True)"
        )
        self._lines.append("")
        if not fields:
            self._lines.append("    pass")
        for python_name, wire_name, annotation, is_required, alias_in_annotation in fields:
            alias = (
                f" = Field(alias={wire_name!r})"
                if python_name != wire_name and is_required and not alias_in_annotation
                else ""
            )
            if is_required:
                self._lines.append(f"    {python_name}: {annotation}{alias}")
                continue
            field_schema = properties[wire_name]
            if self._use_schema_defaults and isinstance(field_schema, dict) and "default" in field_schema:
                default = repr(field_schema["default"])
                if python_name != wire_name and not alias_in_annotation:
                    default = f"Field(default={default}, alias={wire_name!r})"
                self._lines.append(f"    {python_name}: {annotation} = {default}")
                continue
            # Pydantic keeps the shared omitted default unvalidated, while an explicitly supplied
            # None is validated against the annotation. Its Any annotation preserves that runtime
            # distinction without making the generated field annotation nullable.
            if python_name != wire_name:
                if alias_in_annotation:
                    self._lines.append(f"    {python_name}: {annotation} = _UNVALIDATED_NONE_DEFAULT")
                else:
                    self._lines.append(
                        f"    {python_name}: {annotation} = "
                        f"Field(default=_UNVALIDATED_NONE_DEFAULT, alias={wire_name!r})"
                    )
            else:
                self._lines.append(f"    {python_name}: {annotation} = _UNVALIDATED_NONE_DEFAULT")
        exclusive_wire_names = mutually_exclusive_properties(
            schema,
            pointer=f"/schemas/{_json_pointer_token(path[0])}",
            contract=self._contract,
        )
        if exclusive_wire_names:
            python_names_by_wire_name = {wire_name: python_name for python_name, wire_name, *_ in fields}
            exclusive_python_names = sorted(python_names_by_wire_name[wire_name] for wire_name in exclusive_wire_names)
            exclusive_set = ", ".join(repr(python_name) for python_name in exclusive_python_names)
            exclusive_message = f"{' and '.join(exclusive_wire_names)} are mutually exclusive"
            self._lines.extend(
                (
                    "",
                    '    @model_validator(mode="after")',
                    f"    def reject_mutually_exclusive_fields(self) -> {name}:",
                    f"        if {{{exclusive_set}}} <= self.model_fields_set:",
                    f"            raise ValueError({exclusive_message!r})",
                    "        return self",
                )
            )
        conflicting_wire_names = self._conflicting_properties.get(path[0], ()) if len(path) == 1 else ()
        if conflicting_wire_names:
            conflicting_set = ", ".join(repr(wire_name) for wire_name in sorted(conflicting_wire_names))
            self._lines.extend(
                (
                    "",
                    '    @model_validator(mode="before")',
                    "    @classmethod",
                    "    def reject_sibling_variant_fields(cls, value: object) -> object:",
                    "        if isinstance(value, Mapping):",
                    f"            conflicts = sorted({{{conflicting_set}}} & value.keys())",
                    "            if conflicts:",
                    "                raise ValueError(f\"fields of another variant: {', '.join(conflicts)}\")",
                    "        return value",
                )
            )
        if payload_eligible:
            self._lines.extend(
                (
                    "",
                    "    def to_payload(self) -> dict[str, object]:",
                    '        return self.model_dump(mode="json", by_alias=True, exclude_unset=True)',
                )
            )
        self._lines.append("")
        self._emitted.add(name)
        self._emitted_components[name] = path[0]
        self._emitted_paths[name] = path
        self._definitions_by_schema.setdefault((canonical, alias_only_read), name)
        self._definitions_by_schema_and_payload.setdefault((canonical, payload_eligible, alias_only_read), name)
        return name

    def _object_variants(
        self,
        schema: dict[str, JsonValue],
        *,
        context: str,
        seen: frozenset[str],
    ) -> list[dict[str, JsonValue]]:
        ref = schema.get("$ref")
        if isinstance(ref, str):
            schema_name = _ref_name(ref)
            if schema_name in seen:
                raise ValueError(f"Recursive {self._contract} allOf schema {schema_name!r} is not supported")
            raw = self._schemas.get(schema_name)
            if raw is None:
                raise ValueError(f"{self._contract} contract references missing schema {schema_name!r}")
            return self._object_variants(
                self._schema_object(raw, context=f"{self._contract} schema {schema_name}"),
                context=schema_name,
                seen=seen | {schema_name},
            )
        for union_key in ("oneOf", "anyOf"):
            branches = schema.get(union_key)
            if isinstance(branches, list):
                variants: list[dict[str, JsonValue]] = []
                for index, branch in enumerate(branches):
                    variants.extend(
                        self._object_variants(
                            self._schema_object(branch, context=f"{context}.{union_key}[{index}]"),
                            context=f"{context}.{union_key}[{index}]",
                            seen=seen,
                        )
                    )
                return variants
        if isinstance(schema.get("allOf"), list):
            return self._all_of_variants(schema, context=context, seen=seen)
        if schema.get("type") == "object" or isinstance(schema.get("properties"), dict):
            return [schema]
        raise ValueError(f"{self._contract} allOf member {context} is not an object schema")

    def _all_of_variants(
        self,
        schema: dict[str, JsonValue],
        *,
        context: str,
        seen: frozenset[str],
    ) -> list[dict[str, JsonValue]]:
        all_of = schema.get("allOf")
        if not isinstance(all_of, list):
            return [schema]
        own = {key: value for key, value in schema.items() if key != "allOf"}
        combinations: list[dict[str, JsonValue]] = [own]
        for index, member in enumerate(all_of):
            member_object = self._schema_object(member, context=f"{context}.allOf[{index}]")
            variants = self._object_variants(
                member_object,
                context=f"{context}.allOf[{index}]",
                seen=seen,
            )
            combinations = [self._merge_object_schemas(base, variant) for base in combinations for variant in variants]
        return combinations

    @staticmethod
    def _merge_object_schemas(
        left: dict[str, JsonValue],
        right: dict[str, JsonValue],
    ) -> dict[str, JsonValue]:
        merged: dict[str, JsonValue] = {"type": "object"}
        properties: dict[str, JsonValue] = {}
        required: set[str] = set()
        for source in (left, right):
            source_properties = source.get("properties")
            if isinstance(source_properties, dict):
                properties.update(source_properties)
            source_required = source.get("required")
            if isinstance(source_required, list):
                required.update(value for value in source_required if isinstance(value, str))
        if properties:
            merged["properties"] = dict(sorted(properties.items()))
        if required:
            required_values: list[JsonValue] = []
            for value in sorted(required):
                required_values.append(value)
            merged["required"] = required_values
        additional_values = [
            source["additionalProperties"] for source in (left, right) if "additionalProperties" in source
        ]
        if False in additional_values:
            merged["additionalProperties"] = False
        elif additional_values:
            merged["additionalProperties"] = additional_values[-1]
        return merged


def _emit_wizard_dto(metadata: Metadata) -> str:
    contract = _wizard_contract(metadata)
    fingerprint = contract["fingerprint"] if contract is not None else None
    visualization_structure = contract["visualization_structure"] if contract is not None else {}
    field_structure: WizardFieldStructure = (
        contract["field_structure"]
        if contract is not None
        else {
            "direct_properties": (),
            "update_properties": (),
            "nullable_update_properties": (),
        }
    )
    strict_models = ""
    read_models = ""
    create_validation = "_validate_wizard_v1_config(self.data)"
    update_validation = "_validate_wizard_v1_config(self.data)"
    entry_model = """class WizardChartEntryReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    version: Literal[1]
    entry_id: str = Field(alias="entryId")
    type: str | None = None
    data: dict[str, JsonValue]
"""
    if contract is not None:
        manifest = contract["manifest"]
        request_schemas = {route_meta["request_schema"] for route_meta in manifest["routes"].values()}
        result_schemas: set[str] = set()
        for route_meta in manifest["routes"].values():
            result_schema = route_meta["result_schema"]
            if result_schema is not None:
                result_schemas.add(result_schema)
        update_request_schema = manifest["routes"]["/rpc/updateWizardChart"]["request_schema"]
        strict_models = _PydanticSchemaEmitter(
            manifest["schemas"],
            read=False,
            contract="Wizard",
        ).emit(request_schemas)
        read_models = _PydanticSchemaEmitter(
            manifest["schemas"],
            read=True,
            contract="Wizard",
            open_schema_refs=frozenset({"WizardV1ConfigSchema"}),
        ).emit((*result_schemas, update_request_schema, "WizardV1ConfigSchema"))
        create_request_dto = manifest["routes"]["/rpc/createWizardChart"]["request_dto"]
        update_request_read_dto = _wizard_schema_dto_name(update_request_schema, read=True)
        create_validation = f"{create_request_dto}.model_validate(self.to_payload())"
        update_validation = (
            f"{update_request_read_dto}.model_validate(self.to_payload())\n"
            "        WizardV1ConfigSchemaReadDTO.model_validate(self.data)"
        )
        entry_model = f"WizardChartEntryReadDTO = {_wizard_schema_dto_name('WizardV1', read=True)}"
    field_structure_lines = "\n".join(
        f"    {name!r}: {values!r},"
        for name, values in (
            ("direct_properties", field_structure["direct_properties"]),
            ("nullable_update_properties", field_structure["nullable_update_properties"]),
            ("update_properties", field_structure["update_properties"]),
        )
    )

    return f"""
WIZARD_SCHEMA_FINGERPRINT: str | None = {fingerprint!r}
WIZARD_VISUALIZATION_STRUCTURE: WizardVisualizationRegistry = {visualization_structure!r}
WIZARD_FIELD_STRUCTURE: WizardFieldStructure = {{
{field_structure_lines}
}}

{strict_models}
{read_models}

def _validate_wizard_v1_config(data: Mapping[str, JsonValue]) -> None:
    sources = data.get("sources")
    visualization = data.get("visualization")
    if not isinstance(sources, Mapping) or not isinstance(sources.get("datasetsIds"), list):
        raise ValueError("Wizard V1 config sources.datasetsIds must be an array")
    supported = sorted(WIZARD_VISUALIZATION_STRUCTURE)
    if not supported:
        raise NotSupportedError("Wizard API v3 is unavailable for this installation")
    if not isinstance(visualization, Mapping) or visualization.get("type") not in supported:
        raise ValueError(f"Wizard V1 config visualization.type must be one of {{sorted(supported)}}")


class WizardChartCreateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, strict=True)

    data: dict[str, JsonValue]
    key: str | None = None
    name: str | None = None
    workbook_id: str | None = Field(default=None, serialization_alias="workbookId")
    annotation: dict[str, JsonValue] | None = None

    @model_validator(mode="after")
    def _validate_data(self) -> WizardChartCreateDTO:
        {create_validation}
        return self

    def to_payload(self) -> dict[str, JsonValue]:
        payload: dict[str, JsonValue] = {{"data": dict(self.data)}}
        if self.key is not None:
            payload["key"] = self.key
        if self.name is not None:
            payload["name"] = self.name
        if self.workbook_id is not None:
            payload["workbookId"] = self.workbook_id
        if self.annotation is not None:
            payload["annotation"] = dict(self.annotation)
        return payload


class WizardChartUpdateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, strict=True)

    chart_id: str = Field(serialization_alias="chartId")
    mode: Literal["save", "publish"]
    data: dict[str, JsonValue]
    annotation: dict[str, JsonValue] | None = None
    rev_id: str | None = Field(default=None, serialization_alias="revId")

    @model_validator(mode="after")
    def _validate_data(self) -> WizardChartUpdateDTO:
        {update_validation}
        return self

    def to_payload(self) -> dict[str, JsonValue]:
        payload: dict[str, JsonValue] = {{
            "chartId": self.chart_id,
            "mode": self.mode,
            "data": dict(self.data),
        }}
        if self.annotation is not None:
            payload["annotation"] = dict(self.annotation)
        if self.rev_id is not None:
            payload["revId"] = self.rev_id
        return payload


{entry_model}

class WizardChartReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    entry: WizardChartEntryReadDTO
    raw: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _capture_raw(cls, value: object) -> object:
        if isinstance(value, dict) and "raw" not in value:
            return {{**value, "raw": value}}
        return value


class WizardChartGetArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    chart_id: str = Field(serialization_alias="chartId")
    workbook_id: str | None = Field(default=None, serialization_alias="workbookId")

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {{"chartId": self.chart_id}}
        if self.workbook_id is not None:
            payload["workbookId"] = self.workbook_id
        return payload


class WizardChartDeleteArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    chart_id: str = Field(serialization_alias="chartId")

    def to_payload(self) -> dict[str, object]:
        return {{"chartId": self.chart_id}}
"""


_EditorNode = TypeVar("_EditorNode", bound=EditorNodeMeta)


def _editor_node_variants(
    nodes: Mapping[str, Mapping[str, _EditorNode]], *, operation: Literal["create", "update"]
) -> dict[tuple[str, str], _EditorNode]:
    nodes_by_wire_type: dict[str, dict[str, _EditorNode]] = {}
    for installation, installation_nodes in sorted(nodes.items()):
        for wire_type, node in installation_nodes.items():
            nodes_by_wire_type.setdefault(wire_type, {})[installation] = node

    variants: dict[tuple[str, str], _EditorNode] = {}
    for wire_type, installation_nodes in nodes_by_wire_type.items():
        common_installation, common = min(installation_nodes.items(), key=lambda item: len(item[1]["data_fields"]))
        common_fields = common["data_fields"]
        variants[wire_type, ""] = common
        for installation, node in installation_nodes.items():
            fields = node["data_fields"]
            if fields == common_fields:
                continue
            if (
                wire_type == "advanced-chart_node"
                and "activities" not in common_fields
                and fields.get("activities") == {"required": False}
                and {name: info for name, info in fields.items() if name != "activities"} == common_fields
            ):
                variants[wire_type, installation] = node
                continue
            raise ValueError(
                f"Editor {operation} wire type {wire_type!r} has incompatible data fields or requiredness "
                f"across installations {common_installation!r} and {installation!r}: "
                f"{common_fields!r} != {fields!r}. "
                "Only optional Advanced Activities may vary across installations."
            )
    return variants


def _editor_create_nodes(metadata: Metadata) -> dict[tuple[str, str], EditorCreateNodeMeta]:
    return _editor_node_variants(
        {installation: info["charts"]["editor_nodes"] for installation, info in metadata["installations"].items()},
        operation="create",
    )


def _emit_chart_dto(metadata: Metadata) -> str:
    all_editor_nodes = _editor_create_nodes(metadata)
    all_editor_update_nodes = _editor_node_variants(
        {
            installation: info["charts"]["editor_update_nodes"]
            for installation, info in metadata["installations"].items()
        },
        operation="update",
    )
    installation_editor_read_types: dict[str, list[str]] = {}
    installation_editor_create_types: dict[str, list[str]] = {}
    installation_editor_update_types: dict[str, list[str]] = {}
    installation_editor_update_tabs: dict[str, dict[str, list[str]]] = {}
    for installation, info in sorted(metadata["installations"].items()):
        chart_meta = info["charts"]
        installation_editor_read_types[installation] = sorted(chart_meta["editor_read_nodes"])
        installation_editor_create_types[installation] = sorted(chart_meta["editor_nodes"])
        installation_editor_update_types[installation] = sorted(chart_meta["editor_update_nodes"])
        installation_editor_update_tabs[installation] = {
            wire_type: sorted(node_meta["data_fields"])
            for wire_type, node_meta in sorted(chart_meta["editor_update_nodes"].items())
        }

    lines: list[str] = []

    lines.append("")
    lines.append("INSTALLATION_EDITOR_READ_NODE_TYPES: dict[str, frozenset[str]] = {")
    for installation, node_types in sorted(installation_editor_read_types.items()):
        lines.append(f"    {installation!r}: frozenset({node_types!r}),")
    lines.append("}")
    lines.append("")

    lines.append("INSTALLATION_EDITOR_CREATE_NODE_TYPES: dict[str, frozenset[str]] = {")
    for installation, node_types in sorted(installation_editor_create_types.items()):
        lines.append(f"    {installation!r}: frozenset({node_types!r}),")
    lines.append("}")
    lines.append("")

    lines.append("INSTALLATION_EDITOR_UPDATE_NODE_TYPES: dict[str, frozenset[str]] = {")
    for installation, node_types in sorted(installation_editor_update_types.items()):
        lines.append(f"    {installation!r}: frozenset({node_types!r}),")
    lines.append("}")
    lines.append("")

    dto_prefixes = {
        (installation, wire_type, operation): _class_name(installation, "")
        for operation, variants in (("create", all_editor_nodes), ("update", all_editor_update_nodes))
        for wire_type, installation in variants
        if installation
    }
    if dto_prefixes:
        lines.append("INSTALLATION_EDITOR_DTO_PREFIXES: dict[tuple[str, str, str], str] = {")
        for key, prefix in sorted(dto_prefixes.items()):
            lines.append(f"    {key!r}: {prefix!r},")
        lines.extend(["}", ""])

    lines.append("INSTALLATION_EDITOR_UPDATE_TABS_BY_WIRE_TYPE: dict[str, dict[str, frozenset[str]]] = {")
    for installation, tabs_by_wire_type in sorted(installation_editor_update_tabs.items()):
        lines.append(f"    {installation!r}: {{")
        for wire_type, tabs in sorted(tabs_by_wire_type.items()):
            lines.append(f"        {wire_type!r}: frozenset({tabs!r}),")
        lines.append("    },")
    lines.append("}")
    lines.append("")

    lines.append("# Compatibility: this symbol keeps its historical create/write meaning.")
    lines.append("INSTALLATION_EDITOR_NODE_TYPES = INSTALLATION_EDITOR_CREATE_NODE_TYPES")
    lines.append("")

    lines.append(_emit_wizard_dto(metadata))

    lines.append("""
class QLChartCreateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    template: Literal["ql"]
    data: Mapping[str, object]
    key: str | None = None
    name: str | None = None
    workbook_id: str | None = Field(default=None, serialization_alias="workbookId")
    annotation: Mapping[str, object] | None = None

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "template": self.template,
            "data": dict(self.data),
        }
        if self.key is not None:
            payload["key"] = self.key
        if self.name is not None:
            payload["name"] = self.name
        if self.workbook_id is not None:
            payload["workbookId"] = self.workbook_id
        if self.annotation is not None:
            payload["annotation"] = dict(self.annotation)
        return payload


class QLChartUpdateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    entry_id: str = Field(serialization_alias="entryId")
    template: Literal["ql"]
    mode: Literal["save", "publish"]
    data: Mapping[str, object]
    annotation: Mapping[str, object] | None = None

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "entryId": self.entry_id,
            "template": self.template,
            "mode": self.mode,
            "data": dict(self.data),
        }
        if self.annotation is not None:
            payload["annotation"] = dict(self.annotation)
        return payload


class QLChartReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    entry_id: str | None = Field(default=None, alias="entryId")
    type: str | None = None
    data: dict[str, object] | None = None
    raw: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _capture_raw(cls, value: object) -> object:
        if isinstance(value, dict) and "raw" not in value:
            return {**value, "raw": dict(value)}
        return value


class QLChartGetArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    chart_id: str = Field(serialization_alias="chartId")
    workbook_id: str | None = Field(default=None, serialization_alias="workbookId")

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {"chartId": self.chart_id}
        if self.workbook_id is not None:
            payload["workbookId"] = self.workbook_id
        return payload


class QLChartDeleteArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    chart_id: str = Field(serialization_alias="chartId")

    def to_payload(self) -> dict[str, object]:
        return {"chartId": self.chart_id}
""")

    for (wire_type, installation), node_meta in sorted(all_editor_nodes.items()):
        cls_prefix = _class_name(installation, _node_class_name(wire_type))
        data_fields = node_meta["data_fields"]

        data_cls = f"{cls_prefix}NodeDataDTO"
        lines.append(f"class {data_cls}(BaseModel):")
        lines.append('    model_config = ConfigDict(extra="forbid", populate_by_name=True)')
        lines.append("")
        required_fields = sorted(f for f, m in data_fields.items() if m["required"])
        optional_fields = sorted(f for f, m in data_fields.items() if not m["required"])
        for field in required_fields:
            lines.append(f"    {field}: str")
        for field in optional_fields:
            lines.append(f"    {field}: str | None = None")
        lines.append("")

        create_cls = f"{cls_prefix}NodeEntryCreateDTO"
        lines.append(f"class {create_cls}(BaseModel):")
        lines.append('    model_config = ConfigDict(extra="forbid", populate_by_name=True)')
        lines.append("")
        lines.append(f"    type: Literal[{wire_type!r}]")
        lines.append(f"    data: {data_cls}")
        lines.append("    key: str | None = None")
        lines.append("    name: str | None = None")
        lines.append("    workbook_id: str | None = Field(default=None, serialization_alias='workbookId')")
        lines.append("    annotation: Mapping[str, object] | None = None")
        lines.append("    links: Mapping[str, str] | None = None")
        lines.append("")
        lines.append("    def to_payload(self) -> dict[str, object]:")
        lines.append("        entry: dict[str, object] = {")
        lines.append(f"            'type': {wire_type!r},")
        lines.append("            'data': self.data.model_dump(exclude_none=True),")
        lines.append("        }")
        lines.append("        if self.annotation is not None:")
        lines.append("            entry['annotation'] = dict(self.annotation)")
        lines.append("        if self.links is not None:")
        lines.append("            entry['links'] = dict(self.links)")
        lines.append("        if self.key is not None:")
        lines.append("            entry['key'] = self.key")
        lines.append("        if self.name is not None:")
        lines.append("            entry['name'] = self.name")
        lines.append("        if self.workbook_id is not None:")
        lines.append("            entry['workbookId'] = self.workbook_id")
        lines.append("        return {'entry': entry}")
        lines.append("")

    for (wire_type, installation), update_node_meta in sorted(all_editor_update_nodes.items()):
        cls_prefix = _class_name(installation, _node_class_name(wire_type))
        data_fields = update_node_meta["data_fields"]

        upd_data_cls = f"{cls_prefix}NodeUpdateDataDTO"
        lines.append(f"class {upd_data_cls}(BaseModel):")
        lines.append('    model_config = ConfigDict(extra="forbid", populate_by_name=True)')
        lines.append("")
        required_fields = sorted(f for f, m in data_fields.items() if m["required"])
        optional_fields = sorted(f for f, m in data_fields.items() if not m["required"])
        for field in required_fields:
            lines.append(f"    {field}: str")
        for field in optional_fields:
            lines.append(f"    {field}: str | None = None")
        lines.append("")

        update_cls = f"{cls_prefix}NodeEntryUpdateDTO"
        lines.append(f"class {update_cls}(BaseModel):")
        lines.append('    model_config = ConfigDict(extra="forbid", populate_by_name=True)')
        lines.append("")
        lines.append(f"    type: Literal[{wire_type!r}]")
        lines.append("    entry_id: str = Field(serialization_alias='entryId')")
        lines.append(f"    data: {upd_data_cls}")
        lines.append("    mode: Literal['save', 'publish']")
        lines.append("    annotation: Mapping[str, object] | None = None")
        lines.append("    links: Mapping[str, str] | None = None")
        lines.append("    rev_id: str | None = Field(default=None, serialization_alias='revId')")
        lines.append("")
        lines.append("    def to_payload(self) -> dict[str, object]:")
        lines.append("        entry: dict[str, object] = {")
        lines.append(f"            'type': {wire_type!r},")
        lines.append("            'entryId': self.entry_id,")
        lines.append("            'data': self.data.model_dump(exclude_none=True),")
        lines.append("        }")
        lines.append("        if self.annotation is not None:")
        lines.append("            entry['annotation'] = dict(self.annotation)")
        lines.append("        if self.links is not None:")
        lines.append("            entry['links'] = dict(self.links)")
        lines.append("        if self.rev_id is not None:")
        lines.append("            entry['revId'] = self.rev_id")
        lines.append("        return {'entry': entry, 'mode': self.mode}")
        lines.append("")

    lines.append("""
class EditorChartReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    entry_id: str | None = Field(default=None, alias="entryId")
    type: str | None = None
    data: dict[str, object] | None = None
    raw: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _capture_raw(cls, value: object) -> object:
        if isinstance(value, dict) and "raw" not in value:
            return {**value, "raw": value}
        return value


class EditorChartGetArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    entry_id: str = Field(serialization_alias="entryId")
    workbook_id: str | None = Field(default=None, serialization_alias="workbookId")

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {"entryId": self.entry_id}
        if self.workbook_id is not None:
            payload["workbookId"] = self.workbook_id
        return payload


class EditorChartDeleteArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    entry_id: str = Field(serialization_alias="entryId")

    def to_payload(self) -> dict[str, object]:
        return {"entryId": self.entry_id}
""")

    return "\n".join(lines)


def _emit_navigation_dto() -> str:
    return r"""
class GetEntriesArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    ids: tuple[str, ...] = ()
    created_by: tuple[str, ...] = ()
    name: str | None = None
    exclude_locked: bool | None = None
    ignore_shared_entries: bool | None = None
    ignore_workbook_entries: bool | None = None
    include_data: bool | None = None
    include_links: bool | None = None
    include_permissions_info: bool | None = None
    order_field: Literal["createdAt", "name"] | None = None
    order_direction: Literal["asc", "desc"] = "asc"
    page_size: int = Field(default=100, ge=1, le=200)
    page_token: str | None = None
    scope: EntryScope | None = None
    type: str | None = None

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {"pageSize": self.page_size}
        if self.ids:
            payload["ids"] = list(self.ids)
        if self.created_by:
            payload["createdBy"] = list(self.created_by)
        if self.name is not None:
            payload["filters"] = {"name": self.name}
        for key, value in (
            ("excludeLocked", self.exclude_locked),
            ("ignoreSharedEntries", self.ignore_shared_entries),
            ("ignoreWorkbookEntries", self.ignore_workbook_entries),
            ("includeData", self.include_data),
            ("includeLinks", self.include_links),
            ("includePermissionsInfo", self.include_permissions_info),
        ):
            if value is not None:
                payload[key] = value
        if self.order_field is not None:
            payload["orderBy"] = {"field": self.order_field, "direction": self.order_direction}
        if self.page_token is not None:
            payload["pageToken"] = self.page_token
        if self.scope is not None:
            payload["scope"] = self.scope
        if self.type is not None:
            payload["type"] = self.type
        return payload


class ListDirectoryArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    path: str
    created_by: str | tuple[str, ...] | None = None
    name: str | None = None
    include_permissions_info: bool | None = None
    order_field: Literal["createdAt", "name"] | None = None
    order_direction: Literal["asc", "desc"] = "asc"
    page: int = Field(default=0, ge=0)
    page_size: int = Field(default=100, ge=1)
    scope: EntryScope | tuple[EntryScope, ...] | None = None

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {"path": self.path, "page": self.page, "pageSize": self.page_size}
        if self.created_by:
            payload["createdBy"] = list(self.created_by) if isinstance(self.created_by, tuple) else self.created_by
        if self.name is not None:
            payload["filters"] = {"name": self.name}
        if self.include_permissions_info is not None:
            payload["includePermissionsInfo"] = self.include_permissions_info
        if self.order_field is not None:
            payload["orderBy"] = {"field": self.order_field, "direction": self.order_direction}
        if self.scope:
            payload["scope"] = list(self.scope) if isinstance(self.scope, tuple) else self.scope
        return payload


class CollectionContentArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    collection_id: str
    filter_string: str | None = None
    include_permissions_info: bool | None = None
    mode: Literal["all", "onlyCollections", "onlyWorkbooks", "onlyEntries"] = "all"
    only_my: bool | None = None
    order_field: Literal["title", "createdAt", "updatedAt"] | None = None
    order_direction: Literal["asc", "desc"] = "asc"
    page: str | None = None
    page_size: int = Field(default=100, ge=1)

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "collectionId": self.collection_id,
            "mode": self.mode,
            "pageSize": self.page_size,
        }
        for key, value in (
            ("filterString", self.filter_string),
            ("includePermissionsInfo", self.include_permissions_info),
            ("onlyMy", self.only_my),
            ("page", self.page),
        ):
            if value is not None:
                payload[key] = value
        if self.order_field is not None:
            payload["orderField"] = self.order_field
            payload["orderDirection"] = self.order_direction
        return payload


class WorkbookEntriesArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    workbook_id: str
    created_by: str | None = None
    name: str | None = None
    include_permissions_info: bool | None = None
    order_field: Literal["name", "createdAt"] | None = None
    order_direction: Literal["asc", "desc"] = "asc"
    page: int = Field(default=0, ge=0)
    page_size: int = Field(default=100, ge=1)
    scope: EntryScope | tuple[EntryScope, ...] | None = None

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "workbookId": self.workbook_id,
            "page": self.page,
            "pageSize": self.page_size,
        }
        if self.created_by is not None:
            payload["createdBy"] = self.created_by
        if self.name is not None:
            payload["filters"] = {"name": self.name}
        if self.include_permissions_info is not None:
            payload["includePermissionsInfo"] = self.include_permissions_info
        if self.order_field is not None:
            payload["orderBy"] = {"field": self.order_field, "direction": self.order_direction}
        if self.scope:
            payload["scope"] = list(self.scope) if isinstance(self.scope, tuple) else self.scope
        return payload


class EntryRelationsArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    entry_ids: tuple[str, ...]
    include_permissions_info: bool | None = None
    link_direction: Literal["from", "to"] | None = None
    limit: int = Field(default=100, ge=1)
    page_token: str | None = None
    scope: EntryScope | None = None

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {"entryIds": list(self.entry_ids), "limit": self.limit}
        for key, value in (
            ("includePermissionsInfo", self.include_permissions_info),
            ("linkDirection", self.link_direction),
            ("pageToken", self.page_token),
            ("scope", self.scope),
        ):
            if value is not None:
                payload[key] = value
        return payload


class EntrySummaryReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: str = Field(validation_alias=AliasChoices("entryId", "id"))
    scope: str
    type: str
    name: str | None = Field(default=None, validation_alias=AliasChoices("name", "title", "displayKey"))
    key: str | None = None
    created_by: str | None = Field(default=None, validation_alias="createdBy")
    created_at: str | None = Field(default=None, validation_alias="createdAt")
    updated_by: str | None = Field(default=None, validation_alias="updatedBy")
    updated_at: str | None = Field(default=None, validation_alias="updatedAt")
    saved_id: str | None = Field(default=None, validation_alias="savedId")
    published_id: str | None = Field(default=None, validation_alias="publishedId")
    workbook_id: str | None = Field(default=None, validation_alias="workbookId")
    collection_id: str | None = Field(default=None, validation_alias="collectionId")
    hidden: bool | None = None
    is_favorite: bool | None = Field(default=None, validation_alias="isFavorite")
    is_locked: bool = Field(default=False, validation_alias="isLocked")
    meta: Mapping[str, object] | None = None
    permissions: Mapping[str, object] | None = None
    data: Mapping[str, object] | None = None
    links: Mapping[str, str] | None = None
    raw: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _capture_raw(cls, value: object) -> object:
        if isinstance(value, dict) and "raw" not in value:
            return {**value, "raw": value}
        return value


class GetEntriesResultDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    entries: tuple[EntrySummaryReadDTO, ...]
    next_page_token: str | None = Field(default=None, validation_alias="nextPageToken")


class DirectoryBreadcrumbReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: str = Field(validation_alias="entryId")
    name: str = Field(validation_alias="title")
    path: str
    is_locked: bool = Field(validation_alias="isLocked")
    permissions: Mapping[str, object]
    raw: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _capture_raw(cls, value: object) -> object:
        if isinstance(value, dict) and "raw" not in value:
            return {**value, "raw": value}
        return value


class ListDirectoryResultDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    entries: tuple[EntrySummaryReadDTO, ...]
    breadcrumbs: tuple[DirectoryBreadcrumbReadDTO, ...] = Field(validation_alias="breadCrumbs")
    has_next_page: bool = Field(validation_alias="hasNextPage")


class CollectionSummaryReadDTO(CollectionReadDTO):
    entity: Literal["collection"]


class WorkbookSummaryReadDTO(WorkbookReadDTO):
    entity: Literal["workbook"]


class StructureEntrySummaryReadDTO(EntrySummaryReadDTO):
    entity: Literal["entry"]


class CollectionContentResultDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    items: tuple[CollectionSummaryReadDTO | WorkbookSummaryReadDTO | StructureEntrySummaryReadDTO, ...]
    next_page_token: str | None = Field(default=None, validation_alias="nextPageToken")


class WorkbookEntriesResultDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    entries: tuple[EntrySummaryReadDTO, ...]
    next_page_token: str | None = Field(default=None, validation_alias="nextPageToken")


class EntryRelationReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: str = Field(validation_alias="entryId")
    scope: str
    type: str
    key: str | None = None
    created_at: str | None = Field(default=None, validation_alias="createdAt")
    public: bool = False
    tenant_id: str | None = Field(default=None, validation_alias="tenantId")
    workbook_id: str | None = Field(default=None, validation_alias="workbookId")
    collection_id: str | None = Field(default=None, validation_alias="collectionId")
    is_locked: bool = Field(default=False, validation_alias="isLocked")
    permissions: Mapping[str, object] | None = None
    full_permissions: Mapping[str, object] | None = Field(default=None, validation_alias="fullPermissions")
    raw: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _capture_raw(cls, value: object) -> object:
        if isinstance(value, dict) and "raw" not in value:
            return {**value, "raw": value}
        return value


class EntryRelationsResultDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    relations: tuple[EntryRelationReadDTO, ...]
    next_page_token: str | None = Field(default=None, validation_alias="nextPageToken")
"""


def _emit_dashboard_dto(metadata: Metadata) -> str:
    contract = metadata.get("dashboard")
    if contract is None:
        return ""

    schemas = contract["schemas"]
    create_models = _PydanticSchemaEmitter(
        schemas,
        read=False,
        contract="Dashboard",
        open_schema_refs={"EntryAnnotationArg": "EntryAnnotationArgDTO"},
    ).emit(("CreateDashboardV2Args",))
    update_models = _PydanticSchemaEmitter(
        schemas,
        read=False,
        contract="Dashboard",
        open_schema_refs={
            "DashDataV2": "dict[str, JsonValue]",
            "DashMetaV2": "dict[str, JsonValue] | None",
            "EntryAnnotationArg": "dict[str, JsonValue]",
            "EntryUpdateMode": "EntryUpdateModeDTO",
        },
    ).emit(("UpdateDashboardV2Args",))
    args_models = _PydanticSchemaEmitter(
        schemas,
        read=False,
        contract="Dashboard",
        open_schema_refs={"EntryBranch": "EntryBranchDTO"},
    ).emit(("DeleteDashboardArgs", "GetDashboardV2Args"))
    read_models = _PydanticSchemaEmitter(
        schemas,
        read=True,
        contract="Dashboard",
        open_schema_refs={
            "DashboardV2": "dict[str, JsonValue]",
            "EntryPermissions": "dict[str, JsonValue]",
        },
    ).emit(("GetDashboardV2Result",))

    return f"""

{create_models}
{update_models}
{args_models}
{read_models}

class DashboardCreateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, strict=True)

    data: Mapping[str, object]
    # Required but nullable by the DashMetaV2 schema: "meta": null must serialize.
    meta: Mapping[str, object] | None
    key: str | None = None
    name: str | None = None
    workbook_id: str | None = Field(default=None, serialization_alias="workbookId")
    annotation: Mapping[str, object] | None = None

    def to_payload(self) -> dict[str, object]:
        entry: dict[str, object] = {{
            "data": dict(self.data),
            "meta": None if self.meta is None else dict(self.meta),
        }}
        if self.annotation is not None:
            entry["annotation"] = dict(self.annotation)
        if self.key is not None:
            entry["key"] = self.key
        if self.name is not None:
            entry["name"] = self.name
        if self.workbook_id is not None:
            entry["workbookId"] = self.workbook_id
        model = CreateDashboardV2ArgsDTO.model_validate({{"entry": entry}})
        return model.model_dump(mode="json", by_alias=True, exclude_unset=True)


class DashboardUpdateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, strict=True)

    entry_id: str = Field(serialization_alias="entryId")
    data: Mapping[str, object]
    # Required but nullable by the DashMetaV2 schema: "meta": null must serialize.
    meta: Mapping[str, object] | None
    mode: Literal["save", "publish"]
    rev_id: str | None = Field(default=None, serialization_alias="revId")
    lock_token: str | None = Field(default=None, serialization_alias="lockToken")
    annotation: Mapping[str, object] | None = None

    def to_payload(self) -> dict[str, object]:
        entry: dict[str, object] = {{
            "entryId": self.entry_id,
            "data": dict(self.data),
            "meta": None if self.meta is None else dict(self.meta),
        }}
        if self.annotation is not None:
            entry["annotation"] = dict(self.annotation)
        if self.rev_id is not None:
            entry["revId"] = self.rev_id
        payload: dict[str, object] = {{"entry": entry, "mode": self.mode}}
        if self.lock_token is not None:
            payload["lockToken"] = self.lock_token
        UpdateDashboardV2ArgsDTO.model_validate(payload)
        return payload


class DashboardReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    entry_id: str | None = Field(default=None, alias="entryId")
    key: str | None = None
    name: str | None = None
    data: dict[str, object] | None = None
    rev_id: str | None = Field(default=None, alias="revId")
    saved_id: str | None = Field(default=None, alias="savedId")
    published_id: str | None = Field(default=None, alias="publishedId")
    workbook_id: str | None = Field(default=None, alias="workbookId")
    raw: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _capture_raw(cls, value: object) -> object:
        if isinstance(value, dict) and "raw" not in value:
            return {{**value, "raw": value}}
        return value


class DashboardGetArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, strict=True)

    dashboard_id: str = Field(serialization_alias="dashboardId")
    workbook_id: str | None = Field(default=None, serialization_alias="workbookId")
    rev_id: str | None = Field(default=None, serialization_alias="revId")
    branch: Literal["saved", "published"] | None = None
    include_favorite: bool | None = Field(default=None, serialization_alias="includeFavorite")
    include_links: bool | None = Field(default=None, serialization_alias="includeLinks")
    include_permissions: bool | None = Field(default=None, serialization_alias="includePermissions")

    def to_payload(self) -> dict[str, object]:
        payload = self.model_dump(mode="json", by_alias=True, exclude_none=True)
        model = GetDashboardV2ArgsDTO.model_validate(payload)
        return model.model_dump(mode="json", by_alias=True, exclude_unset=True)


class DashboardDeleteArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, strict=True)

    dashboard_id: str = Field(serialization_alias="dashboardId")
    lock_token: str | None = Field(default=None, serialization_alias="lockToken")

    def to_payload(self) -> dict[str, object]:
        payload = self.model_dump(mode="json", by_alias=True, exclude_none=True)
        model = DeleteDashboardArgsDTO.model_validate(payload)
        return model.model_dump(mode="json", by_alias=True, exclude_unset=True)
"""


def _emit_html_page_dto(metadata: Metadata) -> str:
    contract = metadata.get("html_page")
    if contract is None:
        return ""
    schemas = contract["schemas"]
    request_models = _PydanticSchemaEmitter(
        schemas,
        read=False,
        contract="HtmlPages",
        payload_methods="roots",
    ).emit(
        (
            "CreateHtmlPageArgs",
            "DeleteHtmlPageArgs",
            "GetHtmlPageArgs",
            "GetHtmlPagePreviewUrlArgs",
            "UpdateHtmlPageArgs",
        )
    )
    result_models = _PydanticSchemaEmitter(
        schemas,
        read=True,
        contract="HtmlPages",
    ).emit(("CreateHtmlPageResult", "GetHtmlPageResult", "GetHtmlPagePreviewUrlResult", "UpdateHtmlPageResult"))
    return f"\n{request_models}\n{result_models}".rstrip() + "\n"


def _emit_screenshot_dto(metadata: Metadata) -> str:
    contract = metadata.get("screenshot")
    if contract is None:
        return ""
    schemas = contract["schemas"]
    request_models = _PydanticSchemaEmitter(
        schemas,
        read=False,
        contract="Screenshots",
        payload_methods="roots",
    ).emit(("GetChartScreenshotArgs", "GetDashScreenshotArgs"))
    result_schema = schemas["GetScreenshotResult"]
    branches = result_schema.get("anyOf") if isinstance(result_schema, dict) else None
    if isinstance(branches, list):
        # Keep the success DTO's shape when the wire contract also describes an error branch.
        success_branches = [
            branch for branch in branches if isinstance(branch, dict) and branch.get("required") == ["data"]
        ]
        if len(success_branches) != 1:
            raise ValueError("GetScreenshotResult must have one success branch requiring data")
        schemas = {**schemas, "GetScreenshotResult": success_branches[0]}
    result_models = _PydanticSchemaEmitter(
        schemas,
        read=True,
        contract="Screenshots",
    ).emit(("GetScreenshotResult",))
    return f"\n{request_models}\n{result_models}".rstrip() + "\n"


def _rpc_result_schema_closure(roots: set[str], schemas: Mapping[str, JsonValue]) -> set[str]:
    reached: set[str] = set()
    pending = list(roots)
    while pending:
        name = pending.pop()
        if name in reached:
            continue
        schema = schemas.get(name)
        if schema is None:
            raise ValueError(f"tagged RPC result references missing schema {name!r}")
        reached.add(name)
        pending.extend(_schema_refs(schema) - reached)
    return reached


def _emit_rpc_namespace_dto(
    metadata: Metadata,
    *,
    reserved_model_names: set[str] | frozenset[str] = frozenset(),
) -> str:
    contracts = metadata.get("rpc_namespaces", {})
    if not contracts:
        return ""
    schemas: dict[str, JsonValue] = {}
    request_roots: set[str] = set()
    alias_only_result_roots: set[str] = set()
    default_result_roots: set[str] = set()
    for namespace, contract in sorted(contracts.items()):
        for name, schema in contract["schemas"].items():
            previous = schemas.get(name)
            if previous is not None and previous != schema:
                raise ValueError(f"tagged RPC namespace {namespace!r} has conflicting schema {name!r}")
            schemas[name] = schema
        for operation in contract["operations"].values():
            request_roots.add(operation["request_schema"])
            if contract["alias_only_read"] and operation["name"].startswith(("get_", "list_")):
                alias_only_result_roots.add(operation["result_schema"])
            else:
                default_result_roots.add(operation["result_schema"])
    alias_only_read_schemas = _rpc_result_schema_closure(alias_only_result_roots, schemas)
    request_emitter = _PydanticSchemaEmitter(
        schemas,
        read=False,
        contract="tagged RPC",
        payload_methods="recursive",
        strict_write_extra=True,
        empty_object_models=True,
    )
    request_models = request_emitter.emit(request_roots)
    response_emitter = _PydanticSchemaEmitter(
        schemas,
        read=True,
        contract="tagged RPC",
        empty_object_models=True,
        alias_only_read_schemas=frozenset(alias_only_read_schemas),
        field_name_overrides={
            ("SharedEntryBindingEntry", "permissions", "copy"): "copy_",
            ("WorkbookPermissions", "copy"): "copy_",
        },
    )
    response_models = response_emitter.emit(alias_only_result_roots | default_result_roots)
    collisions = request_emitter._emitted_components.keys() & response_emitter._emitted_components.keys()
    if collisions:
        name = min(collisions)
        request_component = _json_pointer_token(request_emitter._emitted_components[name])
        response_component = _json_pointer_token(response_emitter._emitted_components[name])
        raise ValueError(
            f"tagged RPC generated model name {name!r} collides between "
            f"request #/components/schemas/{request_component} and response #/components/schemas/{response_component}"
        )
    existing_class_collisions = (
        request_emitter._emitted_components.keys() | response_emitter._emitted_components.keys()
    ) & (reserved_model_names)
    if existing_class_collisions:
        name = min(existing_class_collisions)
        component = request_emitter._emitted_components.get(name) or response_emitter._emitted_components[name]
        raise ValueError(
            f"tagged RPC generated model name {name!r} collides with existing DTO class {name!r} "
            f"from #/components/schemas/{_json_pointer_token(component)}"
        )
    tagged_rpc_helpers = """
class _TaggedRpcTypeAdapter(Protocol):
    def validate_python(self, object: object, *, strict: bool) -> object: ...


def _validate_tagged_rpc_pattern(value: object, pattern: str) -> object:
    if not isinstance(value, str) or re.search(pattern, value) is None:
        raise ValueError("value does not match the OpenAPI pattern")
    return value


def _validate_tagged_rpc_read_union_branch(
    value: object,
    *,
    known_properties: frozenset[str],
    branch_properties: frozenset[str],
) -> object:
    if isinstance(value, Mapping) and any(
        isinstance(key, str) and key in known_properties and key not in branch_properties for key in value
    ):
        raise ValueError("tagged RPC read union contains a field from another variant")
    return value


def _validate_tagged_rpc_prefix_items(
    value: object,
    prefix_adapters: tuple[_TaggedRpcTypeAdapter, ...],
    tail_adapter: _TaggedRpcTypeAdapter | None,
) -> list[object]:
    if not isinstance(value, (list, tuple)):
        raise ValueError("tagged RPC prefixItems value must be an array")
    result: list[object] = []
    for index, item in enumerate(value):
        adapter = prefix_adapters[index] if index < len(prefix_adapters) else tail_adapter
        if adapter is None:
            raise ValueError("tagged RPC prefixItems array has forbidden tail items")
        result.append(adapter.validate_python(item, strict=True))
    return result
"""
    return f"\n{tagged_rpc_helpers}\n{request_models}\n{response_models}".rstrip() + "\n"


def inline_entry_branch_refs(schemas: Mapping[str, JsonValue]) -> dict[str, str]:
    """Inline the shared EntryBranch enum so data request DTOs do not redefine ``EntryBranchDTO``."""
    branch = schemas.get("EntryBranch")
    values = branch.get("enum") if isinstance(branch, dict) else None
    if not isinstance(values, list) or not values or not all(isinstance(value, str) for value in values):
        return {}
    return {"EntryBranch": f"Literal[{', '.join(repr(value) for value in sorted(cast(list[str], values)))}]"}


def _emit_dataset_data_dto(metadata: Metadata) -> str:
    contract = metadata.get("dataset_data")
    if contract is None:
        return ""
    schemas = contract["schemas"]
    request_models = _PydanticSchemaEmitter(
        schemas,
        read=False,
        contract="getDatasetData",
        open_schema_refs=inline_entry_branch_refs(schemas),
    ).emit(("DatasetDataArgs",))
    response_models = _PydanticSchemaEmitter(
        schemas,
        read=True,
        contract="getDatasetData",
        field_name_overrides={("DatasetData", "schema"): "columns"},
    ).emit(("DatasetData",))
    return f"\n{request_models}\n{response_models}\n"


def _emit_chart_data_dto(metadata: Metadata) -> str:
    contract = metadata.get("chart_data")
    if contract is None:
        return ""
    schemas = {name: _normalize_wizard_schema(schema) for name, schema in contract["schemas"].items()}
    request_models = _PydanticSchemaEmitter(
        schemas,
        read=False,
        contract="getChartData",
        payload_methods="roots",
        open_schema_refs=inline_entry_branch_refs(schemas),
    ).emit(("GetChartDataArgs",))
    _prepare_wizard_chart_data_read(schemas, aggregation=contract.get("wizard_aggregation"))
    editor_conflicting_properties = prepare_editor_chart_data_read(schemas)
    response_models = _PydanticSchemaEmitter(
        schemas,
        read=True,
        contract="getChartData",
        conflicting_properties=editor_conflicting_properties,
        field_name_overrides={
            **{(variant, "results", "item", "schema"): "columns" for variant in _CHART_DATA_VARIANTS.values()},
            (_EDITOR_CHART_DATA_TABLE, "schema"): "columns",
        },
        model_name_overrides={(name,): f"{name}DTO" for name in ("GetChartDataResult", *_CHART_DATA_VARIANTS.values())},
    ).emit(("GetChartDataResult",))
    return f"\n{request_models}\n{response_models}\n"


def _emit_entry_revisions_dto(metadata: Metadata) -> str:
    contract = metadata.get("entry_revisions")
    if contract is None:
        return ""
    schemas = contract["schemas"]
    request_schema = schemas.get("GetRevisionsArgs")
    if isinstance(request_schema, dict):
        properties = request_schema.get("properties")
        if isinstance(properties, dict):
            page_size = properties.get("pageSize")
            if isinstance(page_size, dict) and all(
                page_size.get(key) == value
                for key, value in {"type": "integer", "minimum": 1, "default": 1000, "maximum": 1000}.items()
            ):
                # Published specs advertise 1000, but getRevisions accepts at most 200.
                # Keep the source contract intact until the upstream specs are corrected.
                schemas = {
                    **schemas,
                    "GetRevisionsArgs": {
                        **request_schema,
                        "properties": {
                            **properties,
                            "pageSize": {**page_size, "default": 200, "maximum": 200},
                        },
                    },
                }
    request_models = _PydanticSchemaEmitter(
        schemas,
        read=False,
        contract="getRevisions",
        model_name_overrides={("GetRevisionsArgs",): "EntryRevisionsRequestDTO"},
        use_schema_defaults=True,
    ).emit(("GetRevisionsArgs",))
    response_models = _PydanticSchemaEmitter(
        contract["schemas"],
        read=True,
        contract="getRevisions",
        model_name_overrides={
            ("GetRevisionsResult",): "EntryRevisionsReadDTO",
            ("GetRevisionsResult", "entries", "item"): "EntryRevisionReadDTO",
        },
    ).emit(("GetRevisionsResult",))
    return f"\n{request_models}\n{response_models}"


def _emit_entry_state_dto(metadata: Metadata) -> str:
    contract = metadata.get("entry_state")
    if contract is None:
        return ""
    request_models = _PydanticSchemaEmitter(
        contract["schemas"],
        read=False,
        contract="entryState",
        model_name_overrides={(name,): f"{name}DTO" for name in ("GetStateArgs", "CreateStateArgs")},
        payload_methods="roots",
        # The dashboard contract already emits this alias; spell it inline to keep one definition.
        open_schema_refs={"DashStringDefaultValueV2": "list[str] | str"},
    ).emit(("GetStateArgs", "CreateStateArgs", *_DASHBOARD_STATE_ROOTS))
    response_models = _PydanticSchemaEmitter(
        contract["schemas"],
        read=True,
        contract="entryState",
        model_name_overrides={(name,): f"{name}DTO" for name in ("GetStateResult", "CreateStateResult")},
    ).emit(("GetStateResult", "CreateStateResult"))
    return f"\n{request_models}\n{response_models}"


def _emit_permissions_dto(metadata: Metadata) -> str:
    contract = metadata.get("permissions")
    if contract is None:
        return ""
    schemas = contract["schemas"]
    request_models = _PydanticSchemaEmitter(
        schemas,
        read=False,
        contract="Permissions",
    ).emit(root for root, _ in _PERMISSIONS_ROUTES.values() if root is not None)
    # Live responses can omit granted metadata required by the published schema.
    # Keep the upstream contract intact and relax only these read DTO fields.
    read_schemas = dict(schemas)
    participant = _string_object_dict(schemas["DlsPermissionParticipant"], context="DlsPermissionParticipant")
    required = _string_list(participant["required"], context="DlsPermissionParticipant.required")
    participant["required"] = [field for field in required if field not in _PERMISSION_PARTICIPANT_OPTIONAL_FIELDS]
    read_schemas["DlsPermissionParticipant"] = cast(JsonValue, participant)
    response_models = _PydanticSchemaEmitter(
        read_schemas,
        read=True,
        contract="Permissions",
        wire_name_overrides={"__rlsid": "rls_id", "__source": "source", "copy": "can_copy"},
        model_name_overrides={
            (
                "GetPermissionsBulkResult",
                "entries",
                "value",
                "anyOf1",
                "fullPermissions",
                "anyOf1",
            ): "SharedObjectPermissionsReadDTO",
        },
        root_models=frozenset({"DlsSuggestResult", "GetEntriesPermissionsResult"}),
    ).emit(dict.fromkeys(root for _, root in _PERMISSIONS_ROUTES.values()))
    return f"\n{request_models}\n{response_models}\n"


def _emit_entry_move_result_dto(metadata: Metadata) -> str:
    contract = metadata.get("entry_move")
    if contract is None:
        return ""
    return _PydanticSchemaEmitter(
        contract["schemas"],
        read=True,
        contract="moveFolderEntry",
        open_schema_refs={"EntryScope": "str"},
        field_name_overrides={("MoveEntryResultEntry", "entryId"): "id"},
    ).emit(("MoveEntryResultEntry",))


def _emit_dataset_read_dto(metadata: Metadata) -> str:
    contract = metadata.get("dataset_read")
    if contract is None:
        return ""
    return _PydanticSchemaEmitter(
        contract["schemas"],
        read=True,
        contract="getDataset",
        use_schema_defaults=True,
    ).emit(contract["roots"])


def emit_dto(metadata: Metadata) -> str:
    installations = metadata["installations"]
    connectors = {name: sorted(info["connectors"]) for name, info in sorted(installations.items())}
    connector_fields = {
        (name, connector): info["connectors"][connector]["available_fields"]
        for name, info in sorted(installations.items())
        for connector in sorted(info["connectors"])
    }
    sources = {name: sorted(info["dataset_sources"]) for name, info in sorted(installations.items())}
    chart_dto_block = _emit_chart_dto(metadata)
    dashboard_dto_block = _emit_dashboard_dto(metadata)
    dataset_data_dto_block = _emit_dataset_data_dto(metadata)
    chart_data_dto_block = _emit_chart_data_dto(metadata)
    permissions_dto_block = _emit_permissions_dto(metadata)
    entry_move_result_dto_block = _emit_entry_move_result_dto(metadata)
    entry_revisions_dto_block = _emit_entry_revisions_dto(metadata)
    entry_state_dto_block = _emit_entry_state_dto(metadata)
    html_page_dto_block = _emit_html_page_dto(metadata)
    screenshot_dto_block = _emit_screenshot_dto(metadata)
    navigation_dto_block = _emit_navigation_dto()
    has_tagged_rpcs = bool(metadata.get("rpc_namespaces"))
    stdlib_imports = ["from collections.abc import Mapping"]
    typing_imports = {"Annotated", "Any", "Literal"}
    pydantic_imports = {
        "AliasChoices",
        "BaseModel",
        "BeforeValidator",
        "ConfigDict",
        "Field",
        "RootModel",
        "model_validator",
    }
    if has_tagged_rpcs:
        stdlib_imports = ["import re", *stdlib_imports, "from functools import partial"]
        typing_imports.add("Protocol")
        pydantic_imports.update(("AfterValidator", "TypeAdapter"))
    base_dto_module = f"""# AUTOGENERATED by scripts/generate_sdk.py. Do not edit by hand.
# ruff: noqa
from __future__ import annotations

{chr(10).join(stdlib_imports)}
from typing import {", ".join(sorted(typing_imports))}
from pydantic import {", ".join(sorted(pydantic_imports))}

from datalens_sdk._runtime.wizard_structure import WizardFieldStructure, WizardVisualizationRegistry
from datalens_sdk.domain.dataset_types import RawSchemaColumnPayload
from datalens_sdk.domain.navigation import EntryScope
from datalens_sdk.errors import NotSupportedError
from datalens_sdk.serialization.json_types import JsonValue


_UNVALIDATED_NONE_DEFAULT: Any = None


def _json_array_to_tuple(value: object) -> object:
    return tuple(value) if isinstance(value, list) else value

INSTALLATION_CONNECTORS: dict[str, frozenset[str]] = {{
{chr(10).join(f"    {name!r}: frozenset({items!r})," for name, items in connectors.items())}
}}

CONNECTOR_FIELDS: dict[tuple[str, str], frozenset[str]] = {{
{chr(10).join(f"    {key!r}: frozenset({value!r})," for key, value in sorted(connector_fields.items()))}
}}

INSTALLATION_SOURCES: dict[str, frozenset[str]] = {{
{chr(10).join(f"    {name!r}: frozenset({items!r})," for name, items in sources.items())}
}}


class ConnectionCreateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    installation: str
    connection_type: str = Field(serialization_alias="connectionType")
    params: Mapping[str, object] = Field(repr=False)

    @model_validator(mode="after")
    def _validate_support(self) -> ConnectionCreateDTO:
        connectors = INSTALLATION_CONNECTORS.get(self.installation)
        if connectors is None or self.connection_type not in connectors:
            raise NotSupportedError(
                f"Connection type {{self.connection_type!r}} is not available on installation {{self.installation!r}}"
            )
        fields = CONNECTOR_FIELDS[(self.installation, self.connection_type)]
        unknown = sorted(set(self.params) - fields)
        if unknown:
            raise NotSupportedError(
                f"Fields {{unknown}} are not available for {{self.connection_type!r}} on {{self.installation!r}}"
            )
        return self

    def to_payload(self) -> dict[str, object]:
        payload = dict(self.params)
        payload["type"] = self.connection_type
        return payload


class ConnectionReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: str | None = None
    type: str | None = None
    db_type: str | None = None
    name: str | None = None
    description: str | None = None
    key: str | None = None
    dir_path: str | None = None
    raw: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _capture_raw(cls, value: object) -> object:
        if isinstance(value, dict) and "raw" not in value:
            return {{**value, "raw": value}}
        return value


class DatasetSourceDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    title: str
    source_type: str
    connection_id: str | None = None
    connection_type: str
    managed_by: str = "user"
    parameters: Mapping[str, object] = Field(default_factory=dict)
    raw_schema: tuple[RawSchemaColumnPayload, ...] = ()

    def to_payload(self) -> dict[str, object]:
        return {{
            "id": self.id,
            "title": self.title,
            "source_type": self.source_type,
            "connection_id": self.connection_id,
            "connection_type": self.connection_type,
            "managed_by": self.managed_by,
            "parameters": dict(self.parameters),
            "raw_schema": [dict(field) for field in self.raw_schema],
        }}


class DatasetContentDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    description: str = ""
    sources: tuple[DatasetSourceDTO, ...] = ()
    source_avatars: tuple[object, ...] = ()
    avatar_relations: tuple[object, ...] = ()
    result_schema: tuple[Mapping[str, object], ...] = ()
    obligatory_filters: tuple[Mapping[str, object], ...] = ()
    rls2: Mapping[str, object] | None = None

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {{
            "description": self.description,
            "sources": [source.to_payload() for source in self.sources],
            "source_avatars": list(self.source_avatars),
            "avatar_relations": list(self.avatar_relations),
        }}
        if self.result_schema:
            payload["result_schema"] = [dict(field) for field in self.result_schema]
        if self.obligatory_filters:
            payload["obligatory_filters"] = [dict(item) for item in self.obligatory_filters]
        if self.rls2 is not None:
            payload["rls2"] = dict(self.rls2)
        return payload


class DatasetCreateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    installation: str
    name: str
    dir_path: str | None = None
    workbook_id: str | None = None
    collection_id: str | None = None
    dataset: DatasetContentDTO

    @model_validator(mode="after")
    def _validate_sources(self) -> DatasetCreateDTO:
        available = INSTALLATION_SOURCES.get(self.installation, frozenset())
        for source in self.dataset.sources:
            if source.source_type not in available:
                raise NotSupportedError(
                    f"Dataset source {{source.source_type!r}} is not available on installation {{self.installation!r}}"
                )
        return self

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {{"name": self.name, "dataset": self.dataset.to_payload()}}
        if self.dir_path is not None:
            payload["dir_path"] = self.dir_path
        if self.workbook_id is not None:
            payload["workbook_id"] = self.workbook_id
        if self.collection_id is not None:
            payload["collection_id"] = self.collection_id
        return payload


class DatasetReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: str | None = None
    name: str | None = None
    dir_path: str | None = None
    workbook_id: str | None = None
    collection_id: str | None = None
    key: str | None = None
    is_favorite: bool | None = None
    permissions: Mapping[str, object] | None = None
    full_permissions: Mapping[str, object] | None = None
    options: Mapping[str, object] | None = None
    published_id: str | None = Field(default=None, validation_alias="publishedId")
    rev_id: str | None = Field(default=None, validation_alias="revId")
    saved_id: str | None = Field(default=None, validation_alias="savedId")
    dataset: dict[str, object] | None = None
    raw: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _capture_raw(cls, value: object) -> object:
        if isinstance(value, dict) and "raw" not in value:
            return {{**value, "raw": value}}
        return value


{_emit_dataset_read_dto(metadata)}
{permissions_dto_block}
{dataset_data_dto_block}
{chart_data_dto_block}
class DatasetValidateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    dataset_id: str = Field(serialization_alias="datasetId")
    data: Mapping[str, object]

    def to_payload(self) -> dict[str, object]:
        return {{"datasetId": self.dataset_id, "data": dict(self.data)}}


class DatasetUpdateDataDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: Mapping[str, object]
    mode: Literal['publish', 'save'] | None = None

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {{"dataset": dict(self.dataset)}}
        if self.mode is not None:
            payload["mode"] = self.mode
        return payload


class DatasetUpdateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    dataset_id: str = Field(serialization_alias="datasetId")
    data: DatasetUpdateDataDTO

    def to_payload(self) -> dict[str, object]:
        return {{"datasetId": self.dataset_id, "data": self.data.to_payload()}}


class EntryMoveDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    entry_id: str = Field(serialization_alias="entryId")
    destination: str
    name: str | None = None

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {{"entryId": self.entry_id, "destination": self.destination}}
        if self.name is not None:
            payload["name"] = self.name
        return payload


{entry_move_result_dto_block}

class EntryRenameDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    entry_id: str = Field(serialization_alias="entryId")
    name: str

    def to_payload(self) -> dict[str, object]:
        return {{"entryId": self.entry_id, "name": self.name}}


class CollectionCreateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str = Field(serialization_alias="title")
    parent_id: str | None = Field(serialization_alias="parentId")
    description: str | None = None

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {{"title": self.name, "parentId": self.parent_id}}
        if self.description is not None:
            payload["description"] = self.description
        return payload


class CollectionReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: str = Field(validation_alias="collectionId")
    name: str = Field(validation_alias="title")
    description: str | None = None
    parent_id: str | None = Field(default=None, validation_alias="parentId")
    tenant_id: str | None = Field(default=None, validation_alias="tenantId")
    created_by: str | None = Field(default=None, validation_alias="createdBy")
    created_at: str | None = Field(default=None, validation_alias="createdAt")
    updated_by: str | None = Field(default=None, validation_alias="updatedBy")
    updated_at: str | None = Field(default=None, validation_alias="updatedAt")
    meta: Mapping[str, object] | None = None
    permissions: Mapping[str, object] | None = None
    raw: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _capture_raw(cls, value: object) -> object:
        if isinstance(value, dict) and "raw" not in value:
            return {{**value, "raw": value}}
        return value


class CollectionUpdateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str = Field(serialization_alias="collectionId")
    name: str | None = Field(default=None, serialization_alias="title")
    description: str | None = None

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {{"collectionId": self.id}}
        if self.name is not None:
            payload["title"] = self.name
        if self.description is not None:
            payload["description"] = self.description
        return payload


class CollectionMoveDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str = Field(serialization_alias="collectionId")
    parent_id: str | None = Field(serialization_alias="parentId")
    name: str | None = Field(default=None, serialization_alias="title")

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {{"collectionId": self.id, "parentId": self.parent_id}}
        if self.name is not None:
            payload["title"] = self.name
        return payload


class WorkbookCreateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str = Field(serialization_alias="title")
    collection_id: str | None = Field(default=None, serialization_alias="collectionId")
    description: str | None = None

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {{"title": self.name}}
        if self.collection_id is not None:
            payload["collectionId"] = self.collection_id
        if self.description is not None:
            payload["description"] = self.description
        return payload


class WorkbookReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: str = Field(validation_alias="workbookId")
    name: str = Field(validation_alias="title")
    description: str | None = None
    collection_id: str | None = Field(default=None, validation_alias="collectionId")
    status: str | None = None
    tenant_id: str | None = Field(default=None, validation_alias="tenantId")
    created_by: str | None = Field(default=None, validation_alias="createdBy")
    created_at: str | None = Field(default=None, validation_alias="createdAt")
    updated_by: str | None = Field(default=None, validation_alias="updatedBy")
    updated_at: str | None = Field(default=None, validation_alias="updatedAt")
    meta: Mapping[str, object] | None = None
    permissions: Mapping[str, object] | None = None
    raw: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _capture_raw(cls, value: object) -> object:
        if isinstance(value, dict) and "raw" not in value:
            return {{**value, "raw": value}}
        return value


class WorkbookUpdateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str = Field(serialization_alias="workbookId")
    name: str | None = Field(default=None, serialization_alias="title")
    description: str | None = None

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {{"workbookId": self.id}}
        if self.name is not None:
            payload["title"] = self.name
        if self.description is not None:
            payload["description"] = self.description
        return payload


class WorkbookMoveDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str = Field(serialization_alias="workbookId")
    collection_id: str | None = Field(serialization_alias="collectionId")
    name: str | None = Field(default=None, serialization_alias="title")

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {{"workbookId": self.id, "collectionId": self.collection_id}}
        if self.name is not None:
            payload["title"] = self.name
        return payload


class FolderCreateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    key: str

    def to_payload(self) -> dict[str, object]:
        return {{"key": self.key}}


class FolderReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: str = Field(validation_alias="entryId")
    name: str | None = None
    key: str
    scope: str
    created_by: str | None = Field(default=None, validation_alias="createdBy")
    created_at: str | None = Field(default=None, validation_alias="createdAt")
    updated_by: str | None = Field(default=None, validation_alias="updatedBy")
    updated_at: str | None = Field(default=None, validation_alias="updatedAt")
    hidden: bool = False
    meta: Mapping[str, object] | None = None
    raw: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _capture_raw(cls, value: object) -> object:
        if isinstance(value, dict) and "raw" not in value:
            return {{**value, "raw": value}}
        return value


class FolderGetResultDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    entries: tuple[FolderReadDTO, ...]


class FolderUpdateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str = Field(serialization_alias="entryId")
    name: str

    def to_payload(self) -> dict[str, object]:
        return {{"entryId": self.id, "name": self.name}}


{navigation_dto_block}


class LicenseAssignArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    user_ids: tuple[str, ...] = Field(serialization_alias="userIds", min_length=1, max_length=1000)

    def to_payload(self) -> dict[str, object]:
        return {{"userIds": list(self.user_ids)}}


class LicenseListArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    user_ids: tuple[str, ...] = Field(default=(), serialization_alias="userIds", max_length=1000)
    status: Literal["active", "expired", "expiring"] | None = None
    sort_by: Literal["createdAt", "updatedAt"] | None = Field(default=None, serialization_alias="sortBy")
    order: Literal["asc", "desc"] = "asc"
    limit: int = Field(default=100, ge=1, le=200)
    page_token: str | None = Field(default=None, serialization_alias="pageToken")

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {{"limit": self.limit, "order": self.order}}
        if self.user_ids:
            payload["userIds"] = list(self.user_ids)
        if self.status is not None:
            payload["status"] = self.status
        if self.sort_by is not None:
            payload["sortBy"] = self.sort_by
        if self.page_token is not None:
            payload["pageToken"] = self.page_token
        return payload


class LicenseReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    license_id: str = Field(validation_alias="licenseId")
    user_id: str = Field(validation_alias="userId")
    tenant_id: str = Field(validation_alias="tenantId")
    license_type: Literal["creator"] = Field(validation_alias="licenseType")
    is_active: bool = Field(validation_alias="isActive")
    expires_at: str | None = Field(validation_alias="expiresAt")
    created_by: str = Field(validation_alias="createdBy")
    created_at: str = Field(validation_alias="createdAt")
    updated_by: str = Field(validation_alias="updatedBy")
    updated_at: str = Field(validation_alias="updatedAt")
    last_login_at: str | None = Field(default=None, validation_alias="lastLoginAt")
    meta: Mapping[str, object]
    raw: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _capture_raw(cls, value: object) -> object:
        if isinstance(value, dict) and "raw" not in value:
            return {{**value, "raw": value}}
        return value


class LicenseWithLastLoginReadDTO(LicenseReadDTO):
    last_login_at: str | None = Field(validation_alias="lastLoginAt")


class LicenseListResultDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    licenses: tuple[LicenseWithLastLoginReadDTO, ...]
    next_page_token: str | None = Field(default=None, validation_alias="nextPageToken")


class LicenseLimitReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    type: Literal["regular", "forced"]
    value: int
    started_at: str = Field(validation_alias="startedAt")
    active_licenses_count: int | None = Field(validation_alias="activeLicensesCount")


class LicenseLimitsReadDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    current: LicenseLimitReadDTO | None
    next: LicenseLimitReadDTO | None


class LicenseSetLimitArgsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    value: int = Field(ge=1, le=10000)

    def to_payload(self) -> dict[str, object]:
        return {{"value": self.value}}
{chart_dto_block}{dashboard_dto_block}{entry_revisions_dto_block}{entry_state_dto_block}
{html_page_dto_block}{screenshot_dto_block}"""
    if not has_tagged_rpcs:
        return base_dto_module
    reserved_model_names = {
        symbol.get_name()
        for symbol in symtable.symtable(base_dto_module, "<generated dto module>", "exec").get_symbols()
    }
    rpc_namespace_dto_block = _emit_rpc_namespace_dto(metadata, reserved_model_names=reserved_model_names)
    return f"{base_dto_module}{rpc_namespace_dto_block}"


def emit_builder_module(installation: str, info: InstallationMetadata) -> str:
    connectors = info["connectors"]
    metadata_lines: list[str] = []
    for connector, meta in sorted(connectors.items()):
        mapping_value_types = {
            field: (field_meta.get("mapping_nullable", False), tuple(field_meta["mapping_value_types"]))
            for field, field_meta in meta["fields"].items()
            if "mapping_value_types" in field_meta
        }
        mapping_types_line = (
            f"        mapping_value_types={_emit_literal(mapping_value_types)},\n" if mapping_value_types else ""
        )
        metadata_lines.append(
            f"    {connector!r}: ConnectorMetadata(\n"
            f"        connector={connector!r},\n"
            f"        required=frozenset({meta['required']!r}),\n"
            f"        available_fields=frozenset({meta['available_fields']!r}),\n"
            f"        defaults={_emit_literal(meta['defaults'])},\n"
            f"        enum_restrictions={_emit_literal(meta['enum_restrictions'])},\n"
            f"{mapping_types_line}"
            f"    ),"
        )
    lines = [
        "# AUTOGENERATED by scripts/generate_sdk.py. Do not edit by hand.",
        "# ruff: noqa",
        "from __future__ import annotations",
        "",
        "from collections.abc import Mapping, Sequence",
        "from typing import Literal",
        "",
        "from typing_extensions import Self",
        "",
        "from datalens_sdk.domain.entry_location import EntryLocation",
        "from datalens_sdk.domain.ports import ConnectionOperations",
        "from datalens_sdk.runtime import BaseConnectionCreate, ConnectorMetadata",
        "",
        f"INSTALLATION = {installation!r}",
        "METADATA: dict[str, ConnectorMetadata] = {",
        *metadata_lines,
        "}",
        "",
    ]
    for connector, meta in sorted(connectors.items()):
        cls = _class_name(connector, "ConnectionCreate")
        lines.extend(
            [
                f"class {cls}(BaseConnectionCreate):",
                "    def __init__(self, *, name: str, location: EntryLocation, operations: ConnectionOperations | None = None) -> None:",
                "        super().__init__(",
                "            installation=INSTALLATION,",
                "            location=location,",
                "            name=name,",
                f"            connector={connector!r},",
                f"            metadata=METADATA[{connector!r}],",
                "            operations=operations,",
                "        )",
                "",
            ]
        )
        for field in meta["available_fields"]:
            if field in {"name", "dir_path", "type", "description", "workbook_id", "collection_id"}:
                continue
            method = _safe_name(field)
            annotation = _annotation_for_field(field, meta)
            lines.extend(
                [
                    f"    def {method}(self, value: {annotation}) -> Self:",
                    f"        return self._set({field!r}, value)",
                    "",
                ]
            )
    lines.extend(
        [
            "class ConnectionCreateFactory:",
            "    def __init__(self, operations: ConnectionOperations) -> None:",
            "        self._operations = operations",
            "",
        ]
    )
    for connector in sorted(connectors):
        cls = _class_name(connector, "ConnectionCreate")
        lines.extend(
            [
                f"    def {connector}(self, *, name: str, location: EntryLocation) -> {cls}:",
                f"        return {cls}(name=name, location=location, operations=self._operations)",
                "",
            ]
        )
    return "\n".join(lines)


def emit_dataset_sources(metadata: Metadata) -> str:
    lines = [
        "# AUTOGENERATED by scripts/generate_sdk.py. Do not edit by hand.",
        "# ruff: noqa",
        "from __future__ import annotations",
        "",
        "from collections.abc import Mapping, Sequence",
        "",
        "from datalens_sdk.domain.connection import Connection",
        "from datalens_sdk.domain.dataset import Source, SourceBuilder, SourceCreate",
        "from datalens_sdk.domain.ports import DatasetOperations",
        "",
    ]
    for installation, info in sorted(metadata["installations"].items()):
        cls = _class_name(installation, "SourceCreateFactory")
        lines.extend(
            [
                f"{installation.upper()}_SOURCE_TYPES = {info['dataset_sources']!r}",
                "",
                f"class {cls}(SourceBuilder):",
                "    def __init__(self, *, connection: Connection, operations: DatasetOperations | None = None) -> None:",
                "        super().__init__(",
                f"            installation={installation!r},",
                "            connection=connection,",
                f"            source_types={installation.upper()}_SOURCE_TYPES,",
                "            operations=operations,",
                "        )",
                "",
            ]
        )
        for source_type, meta in sorted(info["dataset_sources"].items()):
            params = {param: annotation for param, annotation in meta["parameters"].items() if param.isidentifier()}
            signature = ", ".join(
                f"{_safe_name(param)}: {annotation} | None = None" for param, annotation in params.items()
            )
            if signature:
                signature = ", " + signature
            param_dict_items = ", ".join(f"{param!r}: {_safe_name(param)}" for param in params)
            lines.extend(
                [
                    f"    def {meta['method']}(self, *, alias: str{signature}) -> SourceCreate:",
                    f"        raw_params: dict[str, object | None] = {{{param_dict_items}}}",
                    "        source = self.raw(",
                    "            alias=alias,",
                    f"            source_type={source_type!r},",
                    "            parameters={key: value for key, value in raw_params.items() if value is not None},",
                    "        )",
                    "        return SourceCreate(source=source, operations=self._operations)",
                    "",
                ]
            )
    return "\n".join(lines)


_SLOT_NAME_HELPERS: frozenset[str] = frozenset({"axis_title", "axis_scale", "grid"})


def _wizard_builder_structure(metadata: Metadata) -> dict[str, WizardVisualizationStructure] | None:
    structures = [
        info["wizard"]["visualization_structure"] for info in metadata["installations"].values() if "wizard" in info
    ]
    if not structures:
        return None
    first = structures[0]
    if any(structure != first for structure in structures[1:]):
        raise ValueError("Wizard builder generation requires identical installation structures")
    return first


def _method_is_supported_by_structure(
    method_name: str,
    spec: MethodSpec,
    visualization_structure: WizardVisualizationStructure | None,
) -> bool:
    if visualization_structure is None:
        return True
    return resolve_method_carriers(
        method_name,
        spec,
        visualization_structure,
        scope="builder_surface",
    ).supported


def _setting_enum(
    visualization_structure: WizardVisualizationStructure | None,
    *,
    setting_key: str,
    slot_names: Iterable[str] = (),
) -> tuple[str, ...]:
    if visualization_structure is None:
        return ()
    if slot_names:
        values: list[str] = []
        for slot_name in slot_names:
            setting = visualization_structure["slots"][slot_name]["settings"].get(setting_key)
            if setting is not None:
                values.extend(setting.get("enum", ()))
        return tuple(dict.fromkeys(values))
    setting = visualization_structure["chart_settings"].get(setting_key)
    return tuple(setting.get("enum", ())) if setting is not None else ()


def _axis_slot_names(
    method_name: str,
    spec: MethodSpec,
    visualization_structure: WizardVisualizationStructure | None,
) -> list[str]:
    if visualization_structure is None:
        return []
    resolution = resolve_method_carriers(
        method_name,
        spec,
        visualization_structure,
        scope="builder_surface",
    )
    return [name for name in resolution.matched_slot_names if name in {"x", "y", "y2"}]


_HELPER_WRAPPERS: dict[str, tuple[str, str]] = {
    "chart_title": (
        "*, text: str = '', mode: Literal['show', 'hide'] = 'show'",
        "self._chart_title(text=text, mode=mode)",
    ),
    "description": ("text: str", "self._set_description(text)"),
    "add_local_field": (
        "field: WizardLocalField",
        "self._add_local_field(field)",
    ),
    "add_aggregated_measure": (
        "field: WizardAggregatedMeasure",
        "self._add_aggregated_measure(field)",
    ),
    "add_filter": (
        "field: WizardFieldRef, *, operation: FilterOperation, values: Sequence[str] = ()",
        "self._add_filter(field, operation=operation, values=values)",
    ),
    "add_date_filter": (
        "field: WizardFieldRef, *, start: str, end: str, inclusive_end: bool = True",
        "self._add_date_filter(field, start=start, end=end, inclusive_end=inclusive_end)",
    ),
    "add_relative_date_filter": (
        "field: WizardFieldRef, *, start_offset: str, end_offset: str",
        "self._add_relative_date_filter(field, start_offset=start_offset, end_offset=end_offset)",
    ),
    "add_sort": (
        "field: WizardFieldRef, *, direction: Literal['asc', 'desc'] = 'asc'",
        "self._add_sort(field, direction=direction)",
    ),
    "navigator": ("*, mode: Literal['show', 'hide']", "self._navigator(mode=mode)"),
    "pagination": ("*, enabled: bool, limit: int = 100", "self._pagination(enabled=enabled, limit=limit)"),
    "table_size": ("*, size: Literal['s', 'm', 'l']", "self._table_size(size=size)"),
    "freeze_columns": ("*, count: int = 1", "self._freeze_columns(count=count)"),
    "labels_position": (
        "*, mode: Literal['inside', 'outside', 'auto']",
        "self._labels_position(mode=mode)",
    ),
    "column_background": (
        "field: WizardFieldRef, *, mode: Literal['2-point', '3-point'] = '3-point', palette: GradientPaletteId = 'red-orange-green', thresholds: tuple[float, ...] | None = None, reversed: bool = False",
        "self._column_background(field, mode=mode, palette=palette, thresholds=thresholds, reversed=reversed)",
    ),
    "column_bars": (
        "field: WizardFieldRef, *, enabled: bool = True, color_type: Literal['one-color', 'two-color', 'gradient'] = 'one-color', color: str | None = None, palette: DiscretePaletteId | None = None, color_index: int | None = None, color_positive: str | None = None, color_negative: str | None = None, positive_color_index: int | None = None, negative_color_index: int | None = None, gradient_palette: GradientPaletteId | None = None, gradient_type: Literal['2-point', '3-point'] = '2-point', reversed: bool = False, show_labels: bool = True, show_in_totals: bool = False, align: Literal['default', 'left', 'right'] = 'default'",
        "self._column_bars(field, enabled=enabled, color_type=color_type, color=color, palette=palette, color_index=color_index, color_positive=color_positive, color_negative=color_negative, positive_color_index=positive_color_index, negative_color_index=negative_color_index, gradient_palette=gradient_palette, gradient_type=gradient_type, reversed=reversed, show_labels=show_labels, show_in_totals=show_in_totals, align=align)",
    ),
    "column_title": ("field: WizardFieldRef, *, title: str", "self._column_title(field, title=title)"),
    "subtotals": ("field: WizardFieldRef, *, enabled: bool", "self._subtotals(field, enabled=enabled)"),
    "measure_format": (
        "field: WizardFieldRef, *, format: Literal['number', 'percent'] | None = None, precision: int | None = None, unit: Literal['auto', 'k', 'm', 'b', 't'] | None = None, prefix: str | None = None, postfix: str | None = None, show_rank_delimiter: bool | None = None",
        "self._measure_format(field, format=format, precision=precision, unit=unit, prefix=prefix, postfix=postfix, show_rank_delimiter=show_rank_delimiter)",
    ),
    "shape": ("*, value: FunnelShape", "self._funnel_shape(value=value)"),
    "palette": ("*, id: PaletteId | str", "self._palette(id=id)"),
    "color_by_dimension": (
        "field: WizardFieldRef",
        "self._color_by_dimension(field)",
    ),
    "color_by_measure": (
        "field: WizardFieldRef, *, mode: Literal['2-point', '3-point'] | None = None, palette: GradientPaletteId | None = None, reversed: bool | None = None",
        "self._color_by_measure(field, mode=mode, palette=palette, reversed=reversed)",
    ),
    "color_by_measure_name": (
        "*, colors_map: Mapping[WizardFieldRef, str] | None = None",
        "self._color_by_measure_name(colors_map=colors_map)",
    ),
    "shape_by_dimension": (
        "field: WizardFieldRef, *, shapes_map: Mapping[str, ShapeStyle] | None = None",
        "self._shape_by_dimension(field, shapes_map=shapes_map)",
    ),
    "shape_by_measure_name": (
        "*, shapes_map: Mapping[WizardFieldRef, ShapeStyle] | None = None",
        "self._shape_by_measure_name(shapes_map=shapes_map)",
    ),
    "point_size_range": (
        "*, min_radius: float = 4.5, max_radius: float = 9.0",
        "self._point_size_range(min_radius=min_radius, max_radius=max_radius)",
    ),
    "font_size": ("*, size: Literal['xs', 's', 'm', 'l']", "self._font_size(size=size)"),
    "font_color": ("*, color: str", "self._font_color(color=color)"),
    "measure_title_mode": ("*, mode: Literal['by-field', 'manual', 'hide']", "self._measure_title_mode(mode=mode)"),
    "add_hierarchy": (
        "hierarchy: WizardHierarchy",
        "self._add_hierarchy(hierarchy)",
    ),
}


def _emit_wizard_methods(
    visualization_type: str,
    visualization_structure: WizardVisualizationStructure | None = None,
) -> list[str]:
    specs = {
        name: spec
        for name, spec in method_specs_for_visualization(visualization_type).items()
        if _method_is_supported_by_structure(name, spec, visualization_structure)
    }
    lines: list[str] = []
    for method_name, spec in sorted(specs.items()):
        kind = spec.get("kind", "")
        value_type = spec.get("value_type", "str")
        literal_values = spec.get("literal_values", ())
        value_map = spec.get("value_map", {})
        slot_name = spec.get("slot_name", "")
        setting_key = spec.get("setting_key", "")

        if kind == "chart_setting":
            literal_values = _setting_enum(visualization_structure, setting_key=setting_key) or literal_values
            if value_type == "literal":
                lit = ", ".join(repr(v) for v in literal_values)
                lines.extend(
                    [
                        f"    def {method_name}(self, *, mode: Literal[{lit}]) -> Self:",
                        f"        return self._set_chart_setting({setting_key!r}, mode)",
                        "",
                    ]
                )
            elif value_type == "bool":
                true_val = value_map.get("true", "on")
                false_val = value_map.get("false", "off")
                lines.extend(
                    [
                        f"    def {method_name}(self, *, enabled: bool) -> Self:",
                        f"        return self._set_chart_setting({setting_key!r}, {true_val!r} if enabled else {false_val!r})",
                        "",
                    ]
                )
            elif value_type == "str":
                lines.extend(
                    [
                        f"    def {method_name}(self, *, value: str) -> Self:",
                        f"        return self._set_chart_setting({setting_key!r}, value)",
                        "",
                    ]
                )

        elif kind == "slot_setting":
            axis_slot_names = _axis_slot_names(
                method_name,
                spec,
                visualization_structure,
            )
            axis_slot_literal = ", ".join(repr(slot_name) for slot_name in axis_slot_names)
            if not axis_slot_literal:
                continue
            literal_values = (
                _setting_enum(
                    visualization_structure,
                    setting_key=setting_key,
                    slot_names=axis_slot_names,
                )
                or literal_values
            )
            if value_type == "literal":
                lit = ", ".join(repr(v) for v in literal_values)
                lines.extend(
                    [
                        f"    def {method_name}(self, slot_name: Literal[{axis_slot_literal}], *, mode: Literal[{lit}]) -> Self:",
                        f"        return self._set_slot_setting(slot_name, {setting_key!r}, mode)",
                        "",
                    ]
                )
            elif value_type == "bool":
                true_val = value_map.get("true", "yes")
                false_val = value_map.get("false", "no")
                lines.extend(
                    [
                        f"    def {method_name}(self, slot_name: Literal[{axis_slot_literal}], *, enabled: bool) -> Self:",
                        f"        return self._set_slot_setting(slot_name, {setting_key!r}, {true_val!r} if enabled else {false_val!r})",
                        "",
                    ]
                )

        elif kind == "slot":
            lines.extend(
                [
                    f"    def {method_name}(self, fields: Sequence[WizardFieldRef]) -> Self:",
                    f"        return self._set_slot({slot_name!r}, fields)",
                    "",
                ]
            )

        elif kind == "helper" and method_name in _SLOT_NAME_HELPERS:
            axis_slot_names = _axis_slot_names(
                method_name,
                spec,
                visualization_structure,
            )
            axis_slot_literal = ", ".join(repr(slot_name) for slot_name in axis_slot_names)
            if not axis_slot_literal:
                continue
            if method_name == "axis_title":
                lines.extend(
                    [
                        f"    def axis_title(self, slot_name: Literal[{axis_slot_literal}], *, mode: Literal['off', 'manual', 'auto'], text: str = '') -> Self:",
                        "        return self._axis_title(slot_name, mode=mode, text=text)",
                        "",
                    ]
                )
            elif method_name == "axis_scale":
                lines.extend(
                    [
                        f"    def axis_scale(self, slot_name: Literal[{axis_slot_literal}], *, scale: Literal['linear', 'logarithmic'] = 'linear', mode: Literal['auto', 'manual'] = 'auto', min: str | None = None, max: str | None = None) -> Self:",
                        "        return self._axis_scale(slot_name, scale=scale, mode=mode, min=min, max=max)",
                        "",
                    ]
                )
            elif method_name == "grid":
                lines.extend(
                    [
                        "    def grid(self, slot_name: Literal["
                        + axis_slot_literal
                        + "], *, enabled: bool, step: int | None = None) -> Self:",
                        "        return self._grid(slot_name, enabled=enabled, step=step)",
                        "",
                    ]
                )
        elif kind == "helper" and method_name == "label_mode":
            semantics = WIZARD_VISUALIZATION_SEMANTICS[visualization_type]
            modes = ", ".join(repr(mode) for mode in semantics["label_modes"])
            lines.extend(
                [
                    f"    def label_mode(self, *, mode: Literal[{modes}]) -> Self:",
                    "        return self._label_mode(mode=mode)",
                    "",
                ]
            )
        elif kind == "helper" and method_name in _HELPER_WRAPPERS:
            signature, call = _HELPER_WRAPPERS[method_name]
            lines.extend(
                [
                    f"    def {method_name}(self, {signature}) -> Self:",
                    f"        return {call}",
                    "",
                ]
            )

    return lines


def _wizard_slot_methods(
    visualization_type: str,
    visualization_structure: WizardVisualizationStructure,
) -> dict[str, str]:
    semantics = WIZARD_VISUALIZATION_SEMANTICS.get(visualization_type)
    if semantics is None:
        return {}
    slots = frozenset(visualization_structure["slots"])
    aliases = semantics["slot_aliases"]
    method_slots = {
        spec["slot_name"]
        for spec in method_specs_for_visualization(visualization_type).values()
        if spec.get("kind") == "slot" and "slot_name" in spec
    }
    hidden_slots = {"colors", "shapes"} | method_slots
    alias_targets = set(aliases.values())
    exposed: dict[str, str] = {}
    for alias_name, target_slot in sorted(aliases.items()):
        if target_slot in slots and target_slot not in hidden_slots:
            exposed[alias_name.replace("-", "_")] = target_slot
    for slot_name in sorted(slots):
        if slot_name not in hidden_slots and slot_name not in alias_targets:
            exposed[slot_name.replace("-", "_")] = slot_name
    return exposed


def _ql_viz_methods(viz_id: str) -> list[str]:
    spec = QL_VIZ_SPECS.get(viz_id, {})
    placeholders = spec.get("placeholders", [])
    if not isinstance(placeholders, list):
        return []
    exposed: list[str] = []
    for placeholder in placeholders:
        if not isinstance(placeholder, dict):
            continue
        ph_id = placeholder.get("id")
        if not isinstance(ph_id, str):
            continue
        sanitized = ph_id.replace("-", "_")
        if sanitized not in exposed:
            exposed.append(sanitized)
    return exposed


def _ql_data_section_methods(viz_id: str) -> list[str]:
    spec = QL_VIZ_SPECS.get(viz_id, {})
    viz = spec.get("viz", {})
    if not isinstance(viz, dict):
        return []
    placeholder_methods = set(_ql_viz_methods(viz_id))
    sections: list[str] = []
    if viz.get("allowColors") and "colors" not in placeholder_methods:
        sections.append("colors")
    if viz.get("allowLabels") and "labels" not in placeholder_methods:
        sections.append("labels")
    if viz.get("allowShapes") and "shapes" not in placeholder_methods:
        sections.append("shapes")
    if "tooltips" not in placeholder_methods:
        sections.append("tooltips")
    return sections


def emit_chart_builders(metadata: Metadata) -> str:
    wizard_structure = _wizard_builder_structure(metadata)
    wizard_visualization_types = sorted(wizard_structure) if wizard_structure is not None else []
    wizard_factory_methods = _visualization_factory_methods(
        wizard_visualization_types,
        family="Wizard",
    )
    ql_factory_methods = _visualization_factory_methods(sorted(QL_VIZ_SPECS), family="QL")
    all_editor_nodes = _editor_create_nodes(metadata)
    installation_editor_types: dict[str, list[str]] = {}
    for installation, info in sorted(metadata["installations"].items()):
        node_types = sorted(info["charts"]["editor_nodes"])
        installation_editor_types[installation] = node_types

    lines = [
        "# AUTOGENERATED by scripts/generate_sdk.py. Do not edit by hand.",
        "# ruff: noqa",
        "from __future__ import annotations",
        "",
        "from collections.abc import Mapping, Sequence",
        f"from typing import {'Literal' if wizard_visualization_types else 'Any, Literal'}",
        "",
        "from typing_extensions import Self",
        "",
        "from datalens_sdk.runtime import (",
        "    _BaseEditorNodeCreate,",
        "    _BaseQLChartCreate,",
        "    _BaseWizardChartCreate,",
        "    _CombinedWizardChartCreate,",
        "    _GeolayerWizardChartCreate,",
        "    _MetricWizardChartCreate,",
        "    _PivotWizardChartCreate,",
        "    _ScatterWizardChartCreate,",
        "    _TableWizardChartCreate,",
        ")",
        "from datalens_sdk.domain.entry_location import EntryLocation",
        "from datalens_sdk.domain.chart_types import CombinedLayerType, DiscretePaletteId, FilterOperation, FunnelShape, GeoLayerFilter, GeoLayerType, GradientPaletteId, MeasureFormat, PaletteId, ShapeStyle",
        "from datalens_sdk.domain.fields import (",
        "    DatasetField,",
        "    WizardFieldRef,",
        "    WizardAggregatedMeasure,",
        "    WizardHierarchy,",
        "    WizardLocalField,",
        ")",
        "from datalens_sdk.domain.dataset import Dataset",
        "from datalens_sdk.domain.ports import ChartOperations",
        "from datalens_sdk.domain.ql_chart import QLColumn",
        *([] if wizard_visualization_types else ["from datalens_sdk.errors import NotSupportedError"]),
        "",
    ]

    lines.append("INSTALLATION_EDITOR_NODE_TYPES: dict[str, frozenset[str]] = {")
    for installation, node_types in sorted(installation_editor_types.items()):
        lines.append(f"    {installation!r}: frozenset({node_types!r}),")
    lines.append("}")
    lines.append("")

    for visualization_type in wizard_visualization_types:
        assert wizard_structure is not None
        visualization_structure = wizard_structure[visualization_type]
        base_create = _WIZARD_VISUALIZATION_BASE_CREATE.get(visualization_type, "_BaseWizardChartCreate")
        create_cls = _class_name(visualization_type, "WizardChartCreate")

        lines.extend(
            [
                f"class {create_cls}({base_create}):",
                "    def __init__(self, *, name: str, location: EntryLocation, operations: ChartOperations | None = None) -> None:",
                "        super().__init__(",
                f"            visualization_type={visualization_type!r},",
                "            name=name,",
                "            location=location,",
                "            operations=operations,",
                "        )",
                "",
            ]
        )

        if visualization_type not in {"combined-chart", "geolayer"}:
            methods = _wizard_slot_methods(visualization_type, visualization_structure)
            for method_name, slot_name in methods.items():
                lines.extend(
                    [
                        f"    def {method_name}(self, fields: Sequence[WizardFieldRef]) -> Self:",
                        f"        return self._set_slot({slot_name!r}, fields)",
                        "",
                    ]
                )
        if visualization_type == "combined-chart":
            lines.extend(
                [
                    "    def x(self, fields: Sequence[WizardFieldRef]) -> Self:",
                    "        return self._combined_x(fields)",
                    "",
                    "    def add_layer(self, layer_type: CombinedLayerType, *, y: WizardFieldRef | None = None, y2: WizardFieldRef | None = None, name: str | None = None) -> Self:",
                    "        return self._combined_add_layer(layer_type, y=y, y2=y2, name=name)",
                    "",
                ]
            )
        if visualization_type == "geolayer":
            lines.extend(
                [
                    "    def add_dataset(self, dataset: Dataset) -> Self:",
                    "        return self._geo_add_dataset(dataset)",
                    "",
                    "    def add_layer(self, layer_type: GeoLayerType, *, geopoint: WizardFieldRef | None = None, polygon: WizardFieldRef | None = None, polyline: WizardFieldRef | None = None, grouping: WizardFieldRef | None = None, size: WizardFieldRef | None = None, color: WizardFieldRef | None = None, color_mode: Literal['2-point', '3-point'] | None = None, color_palette: GradientPaletteId | None = None, color_reversed: bool | None = None, filters: Sequence[GeoLayerFilter] = (), tooltips: Sequence[WizardFieldRef] = (), labels: Sequence[WizardFieldRef] = (), sort_by: WizardFieldRef | None = None, sort_direction: Literal['asc', 'desc'] = 'asc', alpha: int = 80, name: str | None = None, dataset: Dataset | None = None) -> Self:",
                    "        return self._geo_add_layer(layer_type, geopoint=geopoint, polygon=polygon, polyline=polyline, grouping=grouping, size=size, color=color, color_mode=color_mode, color_palette=color_palette, color_reversed=color_reversed, filters=filters, tooltips=tooltips, labels=labels, sort_by=sort_by, sort_direction=sort_direction, alpha=alpha, name=name, dataset=dataset)",
                    "",
                    "    def map_center(self, *, lat: float, lon: float, zoom: int | None = None) -> Self:",
                    "        return self._map_center(lat=lat, lon=lon, zoom=zoom)",
                    "",
                ]
            )
        lines.extend(_emit_wizard_methods(visualization_type, visualization_structure))

    lines.extend(
        [
            "class WizardChartCreateFactory:",
            "    def __init__(self, operations: ChartOperations) -> None:",
            "        self._operations = operations",
            "",
        ]
    )
    for visualization_type in wizard_visualization_types:
        create_cls = _class_name(visualization_type, "WizardChartCreate")
        method_name = wizard_factory_methods[visualization_type]
        lines.extend(
            [
                f"    def {method_name}(self, *, name: str, location: EntryLocation) -> {create_cls}:",
                f"        return {create_cls}(name=name, location=location, operations=self._operations)",
                "",
            ]
        )
    if not wizard_visualization_types:
        lines.extend(
            [
                "    def __getattr__(self, name: str) -> Any:",
                "        raise NotSupportedError(",
                "            'Wizard API v3 is unavailable because this installation has no generated Wizard structure'",
                "        )",
                "",
            ]
        )

    for (wire_type, installation), node_meta in sorted(all_editor_nodes.items()):
        editor_cls = f"{_class_name(installation, _node_class_name(wire_type))}NodeCreate"
        data_fields = node_meta["data_fields"]
        if installation:
            base_cls = f"{_node_class_name(wire_type)}NodeCreate"
            lines.append(f"class {editor_cls}({base_cls}):")
            common_fields = all_editor_nodes[wire_type, ""]["data_fields"]
            data_fields = {name: info for name, info in data_fields.items() if name not in common_fields}
        else:
            lines.extend(
                [
                    f"class {editor_cls}(_BaseEditorNodeCreate):",
                    "    def __init__(self, *, name: str, location: EntryLocation, operations: ChartOperations | None = None) -> None:",
                    "        super().__init__(",
                    f"            wire_type={wire_type!r},",
                    "            name=name,",
                    "            location=location,",
                    "            operations=operations,",
                    "        )",
                    "",
                ]
            )
        for field in sorted(data_fields):
            meta = data_fields[field]
            annotation = "str" if meta["required"] else "str | None"
            lines.extend(
                [
                    f"    def {field}(self, value: {annotation}) -> Self:",
                    f"        return self._set_tab({field!r}, value)",
                    "",
                ]
            )

    for installation, node_types in sorted(installation_editor_types.items()):
        factory_cls = _class_name(installation, "EditorChartCreateFactory")
        lines.extend(
            [
                f"class {factory_cls}:",
                "    def __init__(self, operations: ChartOperations) -> None:",
                "        self._operations = operations",
                "",
            ]
        )
        for wire_type in sorted(node_types):
            node_meta = metadata["installations"][installation]["charts"]["editor_nodes"][wire_type]
            variant = installation if (wire_type, installation) in all_editor_nodes else ""
            editor_cls = f"{_class_name(variant, _node_class_name(wire_type))}NodeCreate"
            method = node_meta["factory_method"]
            lines.extend(
                [
                    f"    def {method}(self, *, name: str, location: EntryLocation) -> {editor_cls}:",
                    f"        return {editor_cls}(name=name, location=location, operations=self._operations)",
                    "",
                ]
            )

    for viz_id in sorted(QL_VIZ_SPECS):
        create_cls = _ql_class_name(viz_id)
        lines.extend(
            [
                f"class {create_cls}(_BaseQLChartCreate):",
                "    def __init__(self, *, name: str, location: EntryLocation, operations: ChartOperations | None = None) -> None:",
                "        super().__init__(",
                f"            viz_id={viz_id!r},",
                "            name=name,",
                "            location=location,",
                "            operations=operations,",
                "        )",
                "",
            ]
        )
        for method in _ql_viz_methods(viz_id):
            lines.extend(
                [
                    f"    def {method}(self, columns: Sequence[QLColumn | str]) -> Self:",
                    f"        return self._set_placeholder({method!r}, columns)",
                    "",
                ]
            )
        for section in _ql_data_section_methods(viz_id):
            lines.extend(
                [
                    f"    def {section}(self, columns: Sequence[QLColumn | str]) -> Self:",
                    f"        return self._set_data_section({section!r}, columns)",
                    "",
                ]
            )

    lines.extend(
        [
            "class QLChartCreateFactory:",
            "    def __init__(self, operations: ChartOperations) -> None:",
            "        self._operations = operations",
            "",
        ]
    )
    for viz_id in sorted(QL_VIZ_SPECS):
        create_cls = _ql_class_name(viz_id)
        method_name = ql_factory_methods[viz_id]
        lines.extend(
            [
                f"    def {method_name}(self, *, name: str, location: EntryLocation) -> {create_cls}:",
                f"        return {create_cls}(name=name, location=location, operations=self._operations)",
                "",
            ]
        )

    return "\n".join(lines)


def write_outputs(output_root: Path, metadata: Metadata) -> None:
    package_root = output_root / PACKAGE_DIR
    generated = package_root / "_generated"
    builders = generated / "builders"
    builders.mkdir(parents=True, exist_ok=True)
    (generated / "__init__.py").write_text("")
    (builders / "__init__.py").write_text("")
    persisted_metadata = {"installations": metadata["installations"]}
    (generated / "installations.json").write_text(json.dumps(persisted_metadata, indent=2, sort_keys=True) + "\n")
    (generated / "dto.py").write_text(emit_dto(metadata))
    for installation, info in metadata["installations"].items():
        (builders / f"{installation}.py").write_text(emit_builder_module(installation, info))
    (builders / "dataset_sources.py").write_text(emit_dataset_sources(metadata))
    (builders / "charts.py").write_text(emit_chart_builders(metadata))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-root", type=Path, default=ROOT)
    args = parser.parse_args()
    write_outputs(args.output_root, build_metadata(INSTALLATIONS))


if __name__ == "__main__":
    main()
