"""Known differences between the public OpenAPI contracts, applied only to comparison copies."""

from collections.abc import Mapping
from copy import deepcopy
from typing import cast

from datalens_sdk.serialization.json_types import JsonValue

Schema = dict[str, JsonValue]


def _at(node: object, *keys: str) -> Schema:
    for key in keys:
        if not isinstance(node, dict):
            return {}
        node = node.get(key)
    return cast(Schema, node) if isinstance(node, dict) else {}


def _properties(node: object, *names: str) -> Schema:
    for name in names:
        node = _at(node, "properties", name)
    return _at(node, "properties")


def _branches(node: Schema, key: str) -> list[Schema]:
    values = node.get(key)
    if not isinstance(values, list) or not all(isinstance(item, dict) for item in values):
        return []
    return cast(list[Schema], values)


def _tag(branch: Schema) -> str:
    values = _at(branch, "properties", "type").get("enum")
    return str(values)


def _project_location(cloud: Schema, enterprise: Schema) -> None:
    # Only the workbook form exists in Enterprise. Never mask a new property or constraint.
    location = _at(cloud, "EntryLocationIdentifiers")
    target = _at(enterprise, "EntryLocationIdentifiers")
    if (
        target.get("required") == ["name", "workbookId"]
        and "required" not in location
        and _properties(location).get("key") == {"type": "string"}
        and "key" not in _properties(target)
    ):
        del _properties(location)["key"]
        location["required"] = ["name", "workbookId"]


def _omit_optional(cloud: Schema, enterprise: Schema, *names: str) -> None:
    # Required lists are compared separately and never relaxed.
    for name in names:
        if name not in enterprise:
            cloud.pop(name, None)


def _project_visualization(cloud: Schema, enterprise: Schema) -> None:
    kind = _at(cloud, "properties", "type").get("enum")
    if kind in (["area"], ["area100p"]):
        _omit_optional(_properties(cloud), _properties(enterprise), "shapes")
        _omit_optional(_properties(cloud, "colors", "settings"), _properties(enterprise, "colors", "settings"), "fill")
    if kind in (["column"], ["bar"]):
        _omit_optional(
            _properties(cloud, "labels", "settings"), _properties(enterprise, "labels", "settings"), "totals"
        )
    if kind in (["line"], ["scatter"]):
        settings = _properties(cloud, "shapes", "settings")
        target = _properties(enterprise, "shapes", "settings")
        _omit_optional(settings, target, "manualValues")
        if kind == ["line"]:
            _omit_optional(settings, target, "markers", "interpolation", "lineWidth", "linecap", "linejoin")
            common, other = _at(settings, "commonLineSettings"), _at(target, "commonLineSettings")
            _omit_optional(_properties(common), _properties(other), "markers", "interpolation")
            if common.get("writeOnly") is True and "writeOnly" not in other:
                del common["writeOnly"]
    if kind == ["metric"]:
        _omit_optional(_properties(cloud), _properties(enterprise), "metricComparison")
        comparison = _properties(cloud, "metricComparison", "settings")
        target = _properties(enterprise, "metricComparison", "settings")
        modes = _at(comparison, "comparisonType").get("enum")
        if isinstance(modes, list) and _at(target, "comparisonType").get("enum") == ["previous", "rolling", "to-date"]:
            _at(comparison, "comparisonType")["enum"] = [
                v for v in modes if v not in ("today-week-ago", "yesterday-week-ago")
            ]
        for color in ("positiveColor", "negativeColor"):
            current = _at(comparison, color, "properties", "color")
            other = _at(target, color, "properties", "color")
            if (
                current.get("pattern") == r"^#(?:[\da-fA-F]{3}|[\da-fA-F]{6})$"
                and other.get("pattern") == r"^#(?:[\da-f]{3}|[\da-f]{6})$/i"
            ):
                current["pattern"] = other["pattern"]


def wizard_matches(cloud: Mapping[str, object], enterprise: Mapping[str, object]) -> bool:
    left, right = deepcopy(dict(cloud)), deepcopy(dict(enterprise))
    a, b = _at(left, "schemas"), _at(right, "schemas")
    _project_location(a, b)
    _omit_optional(
        _properties(a.get("WizardV1LineShapeSettingsSchema")),
        _properties(b.get("WizardV1LineShapeSettingsSchema")),
        "markers",
    )
    # Canonical JSON sorting can move a variant when one of its optional fields changes.
    for path, index in (
        (("WizardV1ConfigSchema", "properties", "visualization"), "visualization_variants"),
        (("WizardV1CombinedChartLayerSchema",), "combined_layer_variants"),
    ):
        variants = _branches(_at(a, *path), "oneOf")
        targets = _branches(_at(b, *path), "oneOf")
        variants.sort(key=_tag)
        targets.sort(key=_tag)
        for source, target in zip(variants, targets, strict=False):
            _project_visualization(source, target)
        # These pointers are derived from the order before sorting.
        left.pop(index, None)
        right.pop(index, None)
    return left == right


def dashboard_matches(cloud: Schema, enterprise: Schema) -> bool:
    expected = deepcopy(cloud)
    _project_location(expected, enterprise)
    controls = _branches(_at(expected, "DashControlElementV2"), "oneOf")
    actual = _branches(_at(enterprise, "DashControlElementV2"), "oneOf")
    segmented = [v for v in controls if _at(v, "properties", "elementType").get("enum") == ["segmented"]]
    if len(segmented) == 1 and len(controls) == len(actual) + 1:
        controls.remove(segmented[0])
    for item in _branches(_at(expected, "DashTabItemV2"), "oneOf"):
        if _at(item, "properties", "type").get("enum") == ["title"]:
            alignment = _properties(item, "data")
            if alignment.get("horizontalAlignment") == {"type": "string", "enum": ["center", "left", "right"]}:
                for target in _branches(_at(enterprise, "DashTabItemV2"), "oneOf"):
                    if _at(target, "properties", "type").get("enum") == ["title"]:
                        _omit_optional(alignment, _properties(target, "data"), "horizontalAlignment")
    return expected == enterprise


def permissions_match(cloud: Schema, enterprise: Schema) -> bool:
    expected = deepcopy(cloud)
    # Older distributions have no skill creation flag in collection permissions.
    path = ("GetPermissionsBulkResult", "properties", "collections", "additionalProperties")
    for left, right in zip(
        _branches(_at(expected, *path), "anyOf"), _branches(_at(enterprise, *path), "anyOf"), strict=False
    ):
        flags = _properties(left, "permissions")
        if flags.get("createSkill") == {"type": "boolean"}:
            _omit_optional(flags, _properties(right, "permissions"), "createSkill")
    return expected == enterprise


def data_matches(cloud: Schema, enterprise: Schema, request: str) -> bool:
    expected = deepcopy(cloud)
    args = _at(expected, request)
    props = _properties(args)
    if (
        not ({"branch", "revId"} & _properties(enterprise.get(request)).keys())
        and args.get("not") == {"required": ["branch", "revId"]}
        and props.get("branch") == {"$ref": "#/components/schemas/EntryBranch"}
        and "revId" in props
    ):
        del args["not"]
        del props["revId"]
        del props["branch"]
        expected.pop("EntryBranch", None)
    if request == "GetChartDataArgs":
        path = ("GetEditorChartDataResult", "properties", "results")
        variants = _branches(_at(expected, *path, "items"), "anyOf")
        table = _at(enterprise, *path, "items")
        if len(variants) == 2 and set(_properties(table)) == {"rows", "schema"}:
            # Compare the table branch before read normalization. Older responses describe only tables.
            for variant in variants:
                if set(_properties(variant)) == {"rows", "schema"}:
                    _at(expected, *path)["items"] = variant
            enterprise = deepcopy(enterprise)
            for schema in (expected, enterprise):
                _at(schema, "GetChartDataResult").pop("description", None)
                _at(schema, *path).pop("description", None)
                for key in ("GetEditorChartDataResult", "GetWizardChartDataResult"):
                    _at(schema, key, "properties", "results", "items", "properties", "rows").pop("description", None)
    return expected == enterprise


def shared_id_schemas(
    cloud: Schema, enterprise: Schema, patterns: dict[str, str], *, screenshot: bool
) -> Schema | None:
    """Keep the wider ID type in the shared DTO and enforce Cloud-only ID constraints at the API boundary."""
    expected = deepcopy(cloud)
    ids = (
        {"GetChartScreenshotArgs": "chartId", "GetDashScreenshotArgs": "dashId"}
        if screenshot
        else {"CreateStateArgs": "entryId", "GetStateArgs": "entryId", "GetStateResult": "entryId"}
    )
    for schema, name in ids.items():
        field = _at(expected, schema, "properties", name)
        pattern = field.get("pattern")
        if pattern == "^[0-9a-z]{13}$" and "pattern" not in _at(enterprise, schema, "properties", name):
            patterns[schema] = pattern
            del field["pattern"]
    if screenshot:
        result = _at(expected, "GetScreenshotResult")
        success = enterprise.get("GetScreenshotResult")
        if isinstance(success, dict) and success.get("required") == ["data"] and success in _branches(result, "anyOf"):
            expected["GetScreenshotResult"] = success
    return expected if expected == enterprise else None
