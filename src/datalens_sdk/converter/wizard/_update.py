from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
import copy
from typing import TYPE_CHECKING

from datalens_sdk._runtime.method_specs import METHOD_SPECS, resolve_method_carriers
from datalens_sdk._runtime.wizard_field_references import WizardFieldReferences
from datalens_sdk._runtime.wizard_semantics import (
    get_wizard_visualization_semantics,
    validate_slot_name,
    validate_visualization_transition,
)
from datalens_sdk._runtime.wizard_structure import WizardFieldStructure, WizardVisualizationRegistry
from datalens_sdk.converter.wizard._assemble import (
    _apply_color_encoding,
    _apply_implicit_measure_names,
    _apply_item_mutations,
    _apply_label_mode,
    _apply_labels_position,
    _apply_measure_formats,
    _apply_palette_to_visualization,
    _apply_shape_encoding,
    _chart_settings_structure,
    _default_slot_settings,
    _iter_visualization_slots,
    _json_object,
    _layer_slot,
    _layer_slot_settings_structure,
    _normalize_fields,
    _placed_measure_guids,
    _project_field,
    _reconcile_area_measure_names,
    _record_field_roles,
    _remove_duplicate_donut_category,
    _selected_layer,
    _slot_settings_structure,
    _sync_axis_modes,
    _validate_structural_settings,
    _without_field_decorations,
    reject_non_measures,
)
from datalens_sdk.converter.wizard._normalizer import _hierarchies_map, _local_fields_map, _Normalizer
from datalens_sdk.converter.wizard._semantic_guids import _SemanticGuidRegistry
from datalens_sdk.converter.wizard._types import WizardJsonObject
from datalens_sdk.domain.wizard_chart import resolve_field_snapshot
from datalens_sdk.errors import DataLensConfigurationError, DataLensValidationError
from datalens_sdk.serialization.json_types import JsonValue

if TYPE_CHECKING:
    from datalens_sdk.domain.wizard_chart import WizardChartUpdate

_DATE_DATA_TYPES = frozenset({"date", "datetime", "genericdatetime", "datetimetz"})


def _sources(data: WizardJsonObject) -> WizardJsonObject:
    value = data.get("sources")
    if not isinstance(value, dict):
        raise DataLensConfigurationError("Wizard V1 config requires a sources object.")
    return value


def _visualization(data: WizardJsonObject) -> WizardJsonObject:
    value = data.get("visualization")
    if not isinstance(value, dict):
        raise DataLensConfigurationError("Wizard V1 config requires a visualization object.")
    return value


def _known_visualization(data: WizardJsonObject, *, mutation_requested: bool) -> WizardJsonObject:
    visualization = _visualization(data)
    visualization_type = visualization.get("type")
    if mutation_requested and not isinstance(visualization_type, str):
        raise DataLensConfigurationError(
            f"Typed Wizard V1 updates require a string visualization type; got {visualization_type!r}."
        )
    return visualization


def _has_layers(visualization: Mapping[str, object]) -> bool:
    return isinstance(visualization.get("layers"), list)


def _slots_for_edit(visualization: WizardJsonObject, slot_name: str) -> list[WizardJsonObject]:
    visualization_type = visualization.get("type")
    if not _has_layers(visualization):
        return [_slot(visualization, slot_name)]
    layers = visualization.get("layers")
    if visualization_type == "combined-chart" and slot_name == "x":
        if not isinstance(layers, list) or not layers:
            raise DataLensConfigurationError("Wizard combined-chart visualization requires layers.")
        return [_layer_slot(layer, slot_name) for layer in layers if isinstance(layer, dict)]
    return [_layer_slot(_selected_layer(visualization), slot_name)]


def _dataset_ids(data: WizardJsonObject) -> list[JsonValue]:
    value = _sources(data).get("datasetsIds")
    if not isinstance(value, list):
        raise DataLensConfigurationError("Wizard V1 config requires sources.datasetsIds.")
    return value


def _primary_dataset_id(data: WizardJsonObject) -> str | None:
    return next((item for item in _dataset_ids(data) if isinstance(item, str)), None)


def _field_definitions_from_data(data: WizardJsonObject) -> list[Mapping[str, object]]:
    updates = _sources(data).get("updates")
    if not isinstance(updates, list):
        return []
    fields: list[Mapping[str, object]] = []
    for operation in updates:
        if not isinstance(operation, Mapping) or operation.get("action") not in {
            "add",
            "add_field",
            "update",
            "update_field",
        }:
            continue
        field = operation.get("field")
        if isinstance(field, Mapping):
            fields.append(field)
    return fields


def _local_fields_from_data(data: WizardJsonObject) -> dict[str, dict[str, object]]:
    fields = _field_definitions_from_data(data)
    return _local_fields_map(fields)


def _project_local_field_addition(
    addition: Mapping[str, object],
    *,
    dataset_id: str | None,
    field_structure: WizardFieldStructure,
) -> WizardJsonObject:
    field = _json_object(
        {key: value for key, value in addition.items() if key in field_structure["update_properties"]},
        context="Wizard local field",
    )
    if dataset_id is not None and "datasetId" not in field:
        field["datasetId"] = dataset_id
    return field


def _local_fields_for_update(
    data: WizardJsonObject,
    update: WizardChartUpdate,
    *,
    field_structure: WizardFieldStructure,
) -> dict[str, dict[str, object]]:
    dataset_id = _primary_dataset_id(data)
    fields = [*_field_definitions_from_data(data)]
    fields.extend(
        _project_local_field_addition(
            addition,
            dataset_id=dataset_id,
            field_structure=field_structure,
        )
        for addition in update.local_field_additions
    )
    return _local_fields_map(fields)


def _hierarchies_for_update(
    data: WizardJsonObject,
    update: WizardChartUpdate,
) -> dict[str, dict[str, object]]:
    combined: list[Mapping[str, object]] = []
    existing = _sources(data).get("hierarchies")
    if isinstance(existing, list):
        combined.extend(item for item in existing if isinstance(item, Mapping))
    combined.extend(update.new_hierarchies)
    return _hierarchies_map(combined)


def _normalizer(
    data: WizardJsonObject,
    update: WizardChartUpdate,
    *,
    field_structure: WizardFieldStructure,
) -> _Normalizer:
    return _Normalizer(
        dataset=None,
        local_fields=_local_fields_for_update(data, update, field_structure=field_structure),
        fields=list(update.chart.fields),
        hierarchies=_hierarchies_for_update(data, update),
        dataset_replacement=update.dataset_replacement,
        field_structure=field_structure,
    )


def _validate_update_semantic_guids(data: WizardJsonObject, update: WizardChartUpdate) -> None:
    registry = _SemanticGuidRegistry()

    def observe(guid: object, *, kind: str, owner: str) -> None:
        if not isinstance(guid, str) or not guid:
            return
        registry.register(
            guid,
            kind="hierarchy" if kind == "hierarchy" else "field",
            owner=owner,
            allow_existing_same_kind=True,
        )

    def claim_field(field: Mapping[str, object]) -> None:
        title = field.get("title")
        registry.register(
            field.get("guid"),
            kind="field",
            owner=f"staged chart-local field {title!r}",
        )

    for field in _field_definitions_from_data(data):
        observe(field.get("guid"), kind="field", owner=f"existing field {field.get('title')!r}")

    hierarchies = _sources(data).get("hierarchies")
    if isinstance(hierarchies, list):
        for stored_hierarchy in hierarchies:
            if isinstance(stored_hierarchy, Mapping):
                observe(
                    stored_hierarchy.get("guid"),
                    kind="hierarchy",
                    owner=f"existing hierarchy {stored_hierarchy.get('title')!r}",
                )

    for field in WizardFieldReferences(data).unique_active_snapshots():
        hierarchy = field.get("data_type") == "hierarchy"
        observe(
            field.get("guid"),
            kind="hierarchy" if hierarchy else "field",
            owner=("mounted hierarchy" if hierarchy else "active field") + f" {field.get('title')!r}",
        )

    for addition in update.local_field_additions:
        claim_field(addition)

    for staged_hierarchy in update.new_hierarchies:
        title = staged_hierarchy.get("title")
        registry.register(
            staged_hierarchy.get("guid"),
            kind="hierarchy",
            owner=f"staged hierarchy {title!r}",
            allow_existing_same_kind=True,
        )


def _slot(visualization: WizardJsonObject, slot_name: str) -> WizardJsonObject:
    visualization_type = visualization.get("type")
    if not isinstance(visualization_type, str):
        raise DataLensConfigurationError("Wizard V1 visualization requires a string type discriminator.")
    canonical_name = validate_slot_name(
        method="Wizard update",
        visualization_type=visualization_type,
        slot_name=slot_name,
    )
    value = visualization.get(canonical_name)
    if value is None:
        value = {"items": []}
        visualization[canonical_name] = value
    if not isinstance(value, dict):
        raise DataLensConfigurationError(f"Wizard V1 visualization.{canonical_name} must be an object.")
    items = value.get("items")
    if not isinstance(items, list):
        raise DataLensConfigurationError(f"Wizard V1 visualization.{canonical_name}.items must be an array.")
    return value


def _apply_local_field_additions(
    data: WizardJsonObject,
    update: WizardChartUpdate,
    *,
    field_structure: WizardFieldStructure,
) -> None:
    additions = update.local_field_additions
    if not additions:
        return
    sources = _sources(data)
    updates = sources.setdefault("updates", [])
    if not isinstance(updates, list):
        raise DataLensConfigurationError("Wizard V1 sources.updates must be an array.")
    existing_guids: set[str] = set()
    for operation in updates:
        field = operation.get("field") if isinstance(operation, Mapping) else None
        existing_guid = field.get("guid") if isinstance(field, Mapping) else None
        if isinstance(existing_guid, str):
            existing_guids.add(existing_guid)
    dataset_id = _primary_dataset_id(data)
    for addition in additions:
        addition_guid = addition.get("guid")
        if addition_guid in existing_guids:
            raise DataLensValidationError(f"add_local_field: field guid {addition_guid!r} already exists in the chart.")
        field = _project_local_field_addition(
            addition,
            dataset_id=dataset_id,
            field_structure=field_structure,
        )
        updates.append(_json_object({"action": "add_field", "field": field}, context="Wizard field update"))
        if isinstance(addition_guid, str):
            existing_guids.add(addition_guid)


def _apply_slot_edits(
    data: WizardJsonObject,
    update: WizardChartUpdate,
    *,
    field_structure: WizardFieldStructure,
    area_roles: dict[str, str] | None,
) -> None:
    if not update.slot_edits:
        return
    visualization = _known_visualization(data, mutation_requested=True)
    normalizer = _normalizer(data, update, field_structure=field_structure)
    dataset_id = _primary_dataset_id(data)
    for slot_name, refs in update.slot_edits.items():
        normalized = normalizer.normalize(refs)
        if area_roles is not None and slot_name == "y":
            _record_field_roles(normalized, area_roles, normalizer=normalizer)
        for target in _slots_for_edit(visualization, slot_name):
            target["items"] = [
                _project_field(item, dataset_id=dataset_id, normalizer=normalizer) for item in normalized
            ]
            settings = target.get("settings")
            if isinstance(settings, Mapping) and "axisModeMap" in settings:
                _sync_axis_modes(target, normalized)
    if (
        not _has_layers(visualization)
        and visualization["type"] != "area"
        and "colors" not in update.slot_edits
        and update.color_encoding is None
    ):
        _apply_implicit_measure_names(visualization)


def _apply_chart_settings(data: WizardJsonObject, update: WizardChartUpdate) -> None:
    edits = update.chart_settings_edits
    if not edits:
        return
    visualization = _known_visualization(data, mutation_requested=True)
    current = visualization.get("chartSettings")
    settings = current if isinstance(current, dict) else {}
    _merge_settings(settings, edits)
    visualization["chartSettings"] = settings


def _merge_settings(current: WizardJsonObject, edits: Mapping[str, object]) -> None:
    for key, value in _json_object(edits, context="Wizard slot settings").items():
        existing = current.get(key)
        if isinstance(existing, dict) and isinstance(value, dict):
            _merge_settings(existing, value)
        else:
            current[key] = value


def _apply_slot_settings(data: WizardJsonObject, update: WizardChartUpdate) -> None:
    if not update.slot_settings_edits:
        return
    visualization = _known_visualization(data, mutation_requested=True)
    for slot_name, edits in update.slot_settings_edits.items():
        for target in _slots_for_edit(visualization, slot_name):
            current = target.get("settings")
            settings = current if isinstance(current, dict) else {}
            _merge_settings(settings, edits)
            target["settings"] = settings


def _apply_dataset_replacement(data: WizardJsonObject, update: WizardChartUpdate) -> None:
    replacement = update.dataset_replacement
    if replacement is None:
        return
    old_id, new_id = replacement
    dataset_ids = _dataset_ids(data)
    if old_id not in dataset_ids:
        raise DataLensValidationError(
            f"replace_dataset(old={old_id!r}, new={new_id!r}) cannot proceed: the chart datasets are {dataset_ids!r}."
        )
    references = WizardFieldReferences(data)
    references.replace_dataset(old_id, new_id)
    replaced_ids: list[JsonValue] = [new_id if item == old_id else item for item in dataset_ids]
    _sources(data)["datasetsIds"] = replaced_ids
    references.assert_dataset_absent(old_id)


def _apply_filter_deletions(data: WizardJsonObject, update: WizardChartUpdate) -> None:
    if not update.deleted_filter_guids:
        return
    sources = _sources(data)
    filters = sources.get("filters")
    if not isinstance(filters, list):
        return
    sources["filters"] = [
        item for item in filters if not (isinstance(item, Mapping) and item.get("guid") in update.deleted_filter_guids)
    ]


def _resolve_replacement_snapshot(
    data: WizardJsonObject,
    update: WizardChartUpdate,
    field: object,
    *,
    field_structure: WizardFieldStructure,
) -> WizardJsonObject:
    return _json_object(
        resolve_field_snapshot(
            field,  # type: ignore[arg-type]
            fields=list(update.chart.fields),
            local_fields=_local_fields_for_update(data, update, field_structure=field_structure),
        ),
        context="Wizard replacement field",
    )


def _validate_link_mutations(
    data: WizardJsonObject,
    update: WizardChartUpdate,
    *,
    field_structure: WizardFieldStructure,
) -> None:
    references = WizardFieldReferences(data)
    deleted = update.deleted_field_guids
    for guid in deleted:
        references.validate_field_deletion(guid)

    dataset_id = _primary_dataset_id(data)
    normalizer = _normalizer(data, update, field_structure=field_structure)
    for old_guid, staged in update.aggregation_field_replacements.items():
        if old_guid not in deleted:
            link_replacement = _project_field(staged, dataset_id=dataset_id, normalizer=normalizer)
            link_replacement.update(_json_object(staged, context="Wizard aggregated field replacement"))
            references.validate_field_replacement(old_guid, link_replacement)
    for old_guid, field in update.field_replacements.items():
        if old_guid not in deleted:
            references.validate_field_replacement(
                old_guid,
                _resolve_replacement_snapshot(data, update, field, field_structure=field_structure),
            )
    if update.dataset_replacement is not None:
        references.validate_dataset_replacement(*update.dataset_replacement)


def final_replacements(
    guids: Iterable[str],
    data: WizardJsonObject,
    update: WizardChartUpdate,
    *,
    field_structure: WizardFieldStructure,
) -> list[Mapping[str, object]]:
    """Return the snapshots that replace ``guids`` once every staged mutation is applied.

    The order mirrors ``_apply_structural_field_mutations``, so a chain of replacements
    is judged by the field it ends on.
    """
    current: dict[str, Mapping[str, object] | None] = dict.fromkeys(guids)
    for guid in update.deleted_field_guids:
        current.pop(guid, None)
    for old_guid, staged in update.aggregation_field_replacements.items():
        staged_guid = staged.get("guid")
        if old_guid in current and isinstance(staged_guid, str):
            del current[old_guid]
            current[staged_guid] = staged
    for old_guid, field in update.field_replacements.items():
        if old_guid not in current:
            continue
        snapshot = _resolve_replacement_snapshot(data, update, field, field_structure=field_structure)
        replacement_guid = snapshot.get("guid")
        if isinstance(replacement_guid, str):
            del current[old_guid]
            current[replacement_guid] = snapshot
    return [snapshot for snapshot in current.values() if snapshot is not None]


def validate_measure_only_replacements(
    data: WizardJsonObject,
    update: WizardChartUpdate,
    *,
    field_structure: WizardFieldStructure,
) -> None:
    visualization = _known_visualization(data, mutation_requested=True)
    visualization_type = visualization.get("type")
    if not isinstance(visualization_type, str):
        return
    semantics = get_wizard_visualization_semantics(visualization_type)
    if semantics is None:
        return
    normalizer = _normalizer(data, update, field_structure=field_structure)
    for slot_name in semantics.get("measure_only_slots", ()):
        slot = visualization.get(slot_name)
        items = slot.get("items") if isinstance(slot, Mapping) else None
        if not isinstance(items, list):
            continue
        placed_guids: list[str] = []
        for item in items:
            guid = item.get("guid") if isinstance(item, Mapping) else None
            if isinstance(guid, str):
                placed_guids.append(guid)
        reject_non_measures(
            final_replacements(placed_guids, data, update, field_structure=field_structure),
            visualization_type=visualization_type,
            slot_name=slot_name,
            normalizer=normalizer,
        )


def validate_date_field_replacements(
    data: WizardJsonObject,
    update: WizardChartUpdate,
    *,
    field_structure: WizardFieldStructure,
) -> None:
    dataset_ids = _dataset_ids(data)
    renamed_dataset = update.dataset_replacement
    if renamed_dataset is not None:
        dataset_ids = [renamed_dataset[1] if item == renamed_dataset[0] else item for item in dataset_ids]
    for location in WizardFieldReferences(data).snapshot_locations():
        if location.carrier != "slot_setting" or location.guid is None:
            continue
        setting = ".".join(str(part) for part in location.path)
        for snapshot in final_replacements([location.guid], data, update, field_structure=field_structure):
            name = snapshot.get("title") or snapshot.get("guid")
            field_type = snapshot.get("type")
            data_type = snapshot.get("data_type")
            wrong_type = isinstance(field_type, str) and field_type != "DIMENSION"
            wrong_data_type = isinstance(data_type, str) and data_type not in _DATE_DATA_TYPES
            if wrong_type or wrong_data_type:
                known = " ".join(part for part in (data_type, field_type) if isinstance(part, str))
                raise DataLensValidationError(
                    f"Wizard setting {setting} accepts date dimensions only; field {name!r} is a {known}."
                )
            dataset_id = snapshot.get("datasetId") or _primary_dataset_id(data)
            if renamed_dataset is not None and dataset_id == renamed_dataset[0]:
                dataset_id = renamed_dataset[1]
            if isinstance(dataset_id, str) and dataset_id not in dataset_ids:
                raise DataLensValidationError(
                    f"Wizard setting {setting} cannot take field {name!r}: it belongs to dataset {dataset_id!r}, "
                    f"but the chart datasets are {dataset_ids!r}."
                )


def _apply_structural_field_mutations(
    data: WizardJsonObject,
    update: WizardChartUpdate,
    *,
    field_structure: WizardFieldStructure,
    area_roles: dict[str, str] | None,
) -> None:
    references = WizardFieldReferences(data)
    normalizer = _normalizer(data, update, field_structure=field_structure)
    deleted = update.deleted_field_guids
    for guid in deleted:
        references.delete_field(guid)

    local_fields = _local_fields_from_data(data)
    for old_guid, staged in update.aggregation_field_replacements.items():
        if old_guid in deleted:
            continue
        replacement_guid = staged.get("guid")
        replacement = local_fields.get(replacement_guid) if isinstance(replacement_guid, str) else None
        if replacement is None:
            raise DataLensValidationError(
                f"change_aggregation could not resolve its staged replacement for field {old_guid!r}."
            )
        if area_roles is not None:
            _record_field_roles([replacement], area_roles, normalizer=normalizer)
        references.replace_field(
            old_guid,
            _project_field(replacement, dataset_id=_primary_dataset_id(data), normalizer=normalizer),
            link_replacement=replacement,
        )

    for old_guid, field in update.field_replacements.items():
        if old_guid not in deleted:
            resolved_replacement = _resolve_replacement_snapshot(
                data,
                update,
                field,
                field_structure=field_structure,
            )
            if area_roles is not None:
                _record_field_roles([resolved_replacement], area_roles, normalizer=normalizer)
            references.replace_field(
                old_guid,
                _project_field(
                    resolved_replacement,
                    dataset_id=_primary_dataset_id(data),
                    normalizer=normalizer,
                ),
                link_replacement=resolved_replacement,
            )


def _merge_hierarchy_fields(current: object, replacement: object) -> list[JsonValue]:
    current_by_guid: dict[str, list[Mapping[str, object]]] = {}
    if isinstance(current, list):
        for field in current:
            if not isinstance(field, Mapping):
                continue
            guid = field.get("guid")
            if isinstance(guid, str) and guid:
                current_by_guid.setdefault(guid, []).append(field)

    merged: list[JsonValue] = []
    if not isinstance(replacement, list):
        return merged
    for field in replacement:
        if not isinstance(field, Mapping):
            merged.append(copy.deepcopy(field))
            continue
        guid = field.get("guid")
        candidates = current_by_guid.get(guid, []) if isinstance(guid, str) else []
        previous = candidates.pop(0) if candidates else {}
        item = {key: copy.deepcopy(value) for key, value in previous.items() if key not in {"guid", "datasetId"}}
        item.update({key: copy.deepcopy(value) for key, value in field.items() if key in {"guid", "datasetId"}})
        merged.append(_json_object(item, context="Wizard hierarchy field"))
    return merged


def _merge_hierarchy_snapshot(
    current: Mapping[str, object],
    replacement: Mapping[str, object],
    *,
    mounted: bool,
) -> WizardJsonObject:
    owned = {"guid", "title", "fields"}
    if mounted:
        owned.add("data_type")
    merged = {key: copy.deepcopy(value) for key, value in current.items() if key not in owned}
    merged.update({key: copy.deepcopy(value) for key, value in replacement.items() if key in owned})
    merged["fields"] = _merge_hierarchy_fields(current.get("fields"), replacement.get("fields"))
    return _json_object(merged, context="Wizard mounted hierarchy" if mounted else "Wizard source hierarchy")


def _apply_hierarchies(
    data: WizardJsonObject,
    update: WizardChartUpdate,
    *,
    field_structure: WizardFieldStructure,
) -> None:
    if not update.new_hierarchies:
        return
    sources = _sources(data)
    current = sources.get("hierarchies")
    hierarchies = list(current) if isinstance(current, list) else []
    positions = {
        item.get("guid"): index
        for index, item in enumerate(hierarchies)
        if isinstance(item, Mapping) and isinstance(item.get("guid"), str)
    }
    normalizer = _normalizer(data, update, field_structure=field_structure).for_hierarchy_fields()
    dataset_id = _primary_dataset_id(data)
    visualization = _known_visualization(data, mutation_requested=True)
    for spec in update.new_hierarchies:
        refs = spec.get("fields")
        fields = _normalize_fields(
            normalizer,
            list(refs) if isinstance(refs, Sequence) and not isinstance(refs, (str, bytes)) else [],
            dataset_id=dataset_id,
        )
        source_hierarchy = _json_object(
            {
                "guid": spec.get("guid"),
                "title": spec.get("title"),
                "fields": [{"guid": item.get("guid"), "datasetId": item.get("datasetId")} for item in fields],
            },
            context="Wizard hierarchy",
        )
        guid = source_hierarchy.get("guid")
        if guid in positions:
            index = positions[guid]
            current_hierarchy = hierarchies[index]
            hierarchies[index] = (
                _merge_hierarchy_snapshot(current_hierarchy, source_hierarchy, mounted=False)
                if isinstance(current_hierarchy, Mapping)
                else source_hierarchy
            )
        else:
            positions[guid] = len(hierarchies)
            hierarchies.append(source_hierarchy)

        mounted = _json_object(
            {**source_hierarchy, "data_type": "hierarchy"},
            context="Wizard hierarchy field",
        )
        for slot in _iter_visualization_slots(visualization):
            items = slot.get("items")
            if not isinstance(items, list):
                continue
            for index, item in enumerate(items):
                if isinstance(item, Mapping) and item.get("guid") == guid and item.get("data_type") == "hierarchy":
                    items[index] = _merge_hierarchy_snapshot(item, mounted, mounted=True)
    sources["hierarchies"] = hierarchies


def _apply_filters_and_sort(
    data: WizardJsonObject,
    update: WizardChartUpdate,
    *,
    field_structure: WizardFieldStructure,
) -> None:
    normalizer = _normalizer(data, update, field_structure=field_structure)
    dataset_id = _primary_dataset_id(data)
    if update.pending_filters:
        sources = _sources(data)
        filters = sources.setdefault("filters", [])
        if not isinstance(filters, list):
            raise DataLensConfigurationError("Wizard V1 sources.filters must be an array.")
        for ref, operation, values in update.pending_filters:
            item = _normalize_fields(normalizer, [ref], dataset_id=dataset_id)[0]
            filter_value: WizardJsonObject = {"operation": {"code": operation}}
            if values:
                filter_value["value"] = list(values)
            filter_item: WizardJsonObject = {
                "guid": item["guid"],
                "datasetId": item["datasetId"],
                "filter": filter_value,
            }
            if "fakeTitle" in item:
                filter_item["fakeTitle"] = item["fakeTitle"]
            filters.append(filter_item)
    if update.sort_direction_items:
        visualization = _known_visualization(data, mutation_requested=True)
        sort_slot = _slots_for_edit(visualization, "sort")[0]
        items = sort_slot["items"]
        if not isinstance(items, list):
            raise AssertionError("Wizard sort slot items were narrowed to a list")
        for ref, direction in update.sort_direction_items:
            item = _without_field_decorations(
                _normalize_fields(normalizer, [ref], dataset_id=dataset_id)[0],
                normalizer=normalizer,
            )
            item["direction"] = direction.upper()
            items.append(item)


def _apply_encodings_and_decorations(
    data: WizardJsonObject,
    update: WizardChartUpdate,
    *,
    field_structure: WizardFieldStructure,
    non_measure_guids: Collection[str],
) -> None:
    visualization = _known_visualization(data, mutation_requested=True)
    normalizer = _normalizer(data, update, field_structure=field_structure)
    dataset_id = _primary_dataset_id(data)
    if _has_layers(visualization) and any(
        (update.color_encoding is not None, update.colors_palette is not None, update.shape_encoding is not None)
    ):
        raise DataLensConfigurationError("Layered Wizard V1 encodings must be configured by add_layer().")
    if update.color_encoding is not None:
        previous_visualization = update.chart.data.get("visualization")
        _apply_color_encoding(
            visualization,
            update.color_encoding,
            normalizer=normalizer,
            dataset_id=dataset_id,
            palette=update.colors_palette,
            non_measure_guids=non_measure_guids,
            previous_visualization=previous_visualization if isinstance(previous_visualization, Mapping) else None,
        )
    elif update.colors_palette is not None:
        _apply_palette_to_visualization(
            visualization,
            update.colors_palette,
            normalizer=normalizer,
        )
    if update.color_encoding is not None or update.colors_palette is not None:
        _remove_duplicate_donut_category(visualization)
    if update.shape_encoding is not None:
        _apply_shape_encoding(
            visualization,
            update.shape_encoding,
            normalizer=normalizer,
            dataset_id=dataset_id,
        )
    _apply_item_mutations(
        visualization,
        update.item_mutations,
        normalizer=normalizer,
        dataset_id=dataset_id,
    )
    _apply_measure_formats(
        visualization,
        update.pending_measure_formats,
        normalizer=normalizer,
        dataset_id=dataset_id,
    )


def _apply_field_type_changes(data: WizardJsonObject, update: WizardChartUpdate) -> bool:
    guids = update.field_type_changes
    if not guids:
        return False
    changed = False
    operations = _sources(data).get("updates")
    existing: dict[str, list[tuple[JsonValue, WizardJsonObject]]] = {}
    if isinstance(operations, list):
        for operation in operations:
            if not isinstance(operation, dict):
                continue
            field = operation.get("field")
            guid = field.get("guid") if isinstance(field, dict) else None
            if isinstance(field, dict) and isinstance(guid, str) and guid in guids:
                existing.setdefault(guid, []).append((operation.get("action"), field))

    conflicting_guids = (
        update.deleted_field_guids
        | update.field_replacements.keys()
        | update.aggregation_field_replacements.keys()
        | update.formula_replacements.keys()
    )
    active: dict[str, list[dict[str, object]]] = {}
    for location in WizardFieldReferences(data).snapshot_locations():
        if location.guid in guids and location.guid is not None:
            active.setdefault(location.guid, []).append(location.snapshot)
    dataset_ids = _dataset_ids(data)
    for guid in sorted(guids):
        if guid in conflicting_guids:
            raise DataLensValidationError(f"change_field_type({guid!r}) conflicts with another edit of the same field.")
        matches = existing.get(guid, [])
        if len(matches) != 1 or matches[0][0] != "update_field":
            raise DataLensValidationError(f"change_field_type({guid!r}) requires one existing update_field definition.")
        definition = matches[0][1]
        dataset_id = definition.get("datasetId")
        if update.dataset_replacement is not None and dataset_id == update.dataset_replacement[0]:
            raise DataLensValidationError(f"change_field_type({guid!r}) conflicts with replacement of its dataset.")
        if (
            dataset_id not in dataset_ids
            or definition.get("type") != "MEASURE"
            or definition.get("aggregation") != "sum"
            or definition.get("calc_mode") != "direct"
            or definition.get("local") is True
            or definition.get("autoaggregated") is True
            or not definition.get("source")
            or (definition.get("cast"), definition.get("data_type")) not in (("integer", "integer"), ("float", "float"))
        ):
            raise DataLensValidationError(
                f"change_field_type({guid!r}) requires an existing update_field definition for an integer SUM measure."
            )
        snapshots = active.get(guid, [])
        if not snapshots or any(snapshot.get("datasetId") not in (None, dataset_id) for snapshot in snapshots):
            raise DataLensValidationError(
                f"change_field_type({guid!r}) requires active references to the field's dataset."
            )
        if any(
            key in snapshot and snapshot[key] not in ("integer", "float")
            for snapshot in snapshots
            for key in ("cast", "data_type")
        ):
            raise DataLensValidationError(f"change_field_type({guid!r}) found incompatible active field types.")
        if definition.get("cast") != "float":
            definition["cast"] = definition["data_type"] = "float"
            changed = True
        for snapshot in snapshots:
            for key in ("cast", "data_type"):
                if key in snapshot and snapshot[key] != "float":
                    snapshot[key] = "float"
                    changed = True
    return changed


def _apply_formula_replacements(data: WizardJsonObject, update: WizardChartUpdate) -> None:
    if not update.formula_replacements:
        return
    updates = _sources(data).get("updates")
    if not isinstance(updates, list):
        return
    for operation in updates:
        if not isinstance(operation, Mapping):
            continue
        field = operation.get("field")
        if not isinstance(field, dict):
            continue
        guid = field.get("guid")
        if isinstance(guid, str) and guid in update.formula_replacements:
            field["formula"] = update.formula_replacements[guid]


def _apply_visualization_transition(
    data: WizardJsonObject,
    update: WizardChartUpdate,
    *,
    structure: WizardVisualizationRegistry,
) -> None:
    target_type = update.target_visualization_type
    if target_type is None:
        return
    source = _visualization(data)
    source_type = source.get("type")
    if not isinstance(source_type, str):
        raise DataLensConfigurationError("change_visualization_to requires a string source visualization type.")
    transition = validate_visualization_transition(
        method="change_visualization_to",
        source_visualization_type=source_type,
        target_visualization_type=target_type,
    )
    target_structure = structure.get(target_type)
    if target_structure is None:
        raise DataLensConfigurationError(f"Wizard V1 generated structure has no visualization {target_type!r}.")
    target_semantics = get_wizard_visualization_semantics(target_type)
    if target_semantics is None or target_structure["layers"]:
        raise DataLensConfigurationError(f"change_visualization_to does not support target {target_type!r}.")
    target: WizardJsonObject = {"type": target_type}
    for slot_name in target_structure["slots"]:
        slot: WizardJsonObject = {"items": []}
        settings = _default_slot_settings(target_type, slot_name)
        if settings is not None:
            slot["settings"] = settings
        target[slot_name] = slot
    for source_slot_name, target_slot_name in transition["slot_mapping"]:
        source_slot = source.get(source_slot_name)
        source_items = source_slot.get("items") if isinstance(source_slot, Mapping) else None
        target_slot = target.get(target_slot_name)
        if isinstance(source_items, list) and isinstance(target_slot, dict):
            capacity = target_semantics.get("slot_capacities", {}).get(target_slot_name)
            if capacity is not None and len(source_items) > capacity:
                raise DataLensValidationError(
                    f"change_visualization_to transition to {target_type!r} cannot retain {len(source_items)} "
                    f"items in slot {target_slot_name!r}: capacity is {capacity}."
                )
            target_slot["items"] = list(source_items)
            target_settings = target_slot.get("settings")
            if isinstance(target_settings, Mapping) and "axisModeMap" in target_settings:
                _sync_axis_modes(target_slot, [item for item in source_items if isinstance(item, Mapping)])
    data["visualization"] = target


def _apply_scatter_size(data: WizardJsonObject, update: WizardChartUpdate) -> None:
    if not update.geopoints_config:
        return
    visualization = _known_visualization(data, mutation_requested=True)
    if visualization.get("type") != "scatter":
        raise DataLensConfigurationError("point_size_range() is supported only by Wizard V1 scatter visualization.")
    size = _slot(visualization, "size")
    current = size.get("settings")
    settings = current if isinstance(current, dict) else {}
    settings.update(_json_object(update.geopoints_config, context="Wizard scatter size settings"))
    size["settings"] = settings


def _validate_update_structure(
    data: WizardJsonObject,
    update: WizardChartUpdate,
    structure: WizardVisualizationRegistry,
) -> None:
    visualization = _known_visualization(data, mutation_requested=True)
    visualization_type = visualization.get("type")
    if not isinstance(visualization_type, str) or visualization_type not in structure:
        raise DataLensConfigurationError(f"Wizard V1 generated structure has no visualization {visualization_type!r}.")
    raw = structure[visualization_type]
    slots = raw.get("slots")
    if not isinstance(slots, Mapping):
        raise DataLensConfigurationError(
            f"Wizard V1 generated structure for visualization {visualization_type!r} has no slots registry."
        )
    raw_layers = raw.get("layers")
    layer_structures = raw_layers if isinstance(raw_layers, Mapping) else {}
    layered = bool(layer_structures)
    selected = _selected_layer(visualization) if layered else None
    selected_layer_type = selected.get("type") if selected is not None else None
    for method_name in update.requested_structure_methods:
        method_spec = METHOD_SPECS[method_name]
        resolution = resolve_method_carriers(
            method_name,
            method_spec,
            raw,
            scope="active_layer",
            active_layer_type=selected_layer_type if isinstance(selected_layer_type, str) else None,
        )
        if resolution.failure is not None:
            failure = resolution.failure
            details = f"carrier resolution failed with {failure.code}"
            if failure.carrier is not None:
                details += f" for {failure.carrier!r}"
            if failure.missing:
                details += f"; missing {list(failure.missing)!r}"
            raise DataLensConfigurationError(
                f"Method {method_name!r} is not supported by generated structure for "
                f"visualization {visualization_type!r}: {details}."
            )
    edited_slot_names = set(update.slot_edits) | set(update.slot_settings_edits)
    if update.sort_direction_items:
        edited_slot_names.add("sort")
    for slot_name in edited_slot_names:
        canonical_name = (
            slot_name
            if layered
            else validate_slot_name(
                method="Wizard update",
                visualization_type=visualization_type,
                slot_name=slot_name,
            )
        )
        if layered:
            target_layer_types: list[str] = []
            if visualization_type == "combined-chart" and canonical_name == "x":
                layers = visualization.get("layers")
                if isinstance(layers, list):
                    target_layer_types = [
                        layer_type
                        for layer in layers
                        if isinstance(layer, Mapping) and isinstance((layer_type := layer.get("type")), str)
                    ]
            elif isinstance(selected_layer_type, str):
                target_layer_types = [selected_layer_type]
            layer_slots = []
            for layer_type in target_layer_types:
                layer = layer_structures.get(layer_type)
                raw_slots = layer.get("slots") if isinstance(layer, Mapping) else None
                layer_slots.append(raw_slots if isinstance(raw_slots, Mapping) else {})
            if not target_layer_types or any(canonical_name not in slots for slots in layer_slots):
                raise DataLensConfigurationError(
                    f"Wizard V1 visualization {visualization_type!r} has no generated layer slot {canonical_name!r}."
                )
        elif canonical_name not in slots:
            raise DataLensConfigurationError(
                f"Wizard V1 visualization {visualization_type!r} has no generated slot {canonical_name!r}."
            )
    _validate_structural_settings(
        update.chart_settings_edits,
        _chart_settings_structure(visualization_type, structure),
        context=f"Wizard V1 visualization {visualization_type!r}",
    )
    for slot_name, edits in update.slot_settings_edits.items():
        canonical_name = (
            slot_name
            if layered
            else validate_slot_name(
                method="Wizard update",
                visualization_type=visualization_type,
                slot_name=slot_name,
            )
        )
        if layered:
            target_layer_types = []
            if visualization_type == "combined-chart" and canonical_name == "x":
                layers = visualization.get("layers")
                if isinstance(layers, list):
                    target_layer_types = [
                        layer_type
                        for layer in layers
                        if isinstance(layer, Mapping) and isinstance((layer_type := layer.get("type")), str)
                    ]
            elif isinstance(selected_layer_type, str):
                target_layer_types = [selected_layer_type]
            for layer_type in target_layer_types:
                _validate_structural_settings(
                    edits,
                    _layer_slot_settings_structure(
                        visualization_type,
                        layer_type,
                        canonical_name,
                        structure,
                    ),
                    context=(
                        f"Wizard V1 visualization {visualization_type!r} layer {layer_type!r} slot {canonical_name!r}"
                    ),
                )
        else:
            _validate_structural_settings(
                edits,
                _slot_settings_structure(visualization_type, canonical_name, structure),
                context=f"Wizard V1 visualization {visualization_type!r} slot {canonical_name!r}",
            )


def _has_update_mutations(update: WizardChartUpdate) -> bool:
    return any(
        (
            update.slot_edits,
            update.chart_settings_edits,
            update.slot_settings_edits,
            update.field_replacements,
            update.deleted_field_guids,
            update.deleted_filter_guids,
            update.dataset_replacement,
            update.item_mutations,
            update.pending_filters,
            update.sort_direction_items,
            update.colors_palette is not None,
            update.color_encoding is not None,
            update.pending_measure_formats,
            update.shape_encoding is not None,
            update.formula_replacements,
            update.new_hierarchies,
            update.local_field_additions,
            update.geopoints_config,
            update.label_mode_value is not None,
            update.labels_position_value is not None,
            update.target_visualization_type is not None,
        )
    )


def _refuse_orphaning_publish(update: WizardChartUpdate) -> None:
    if update.mode_value != "publish":
        return
    raw = update.chart.raw
    published_id = raw.get("publishedId")
    saved_id = raw.get("savedId")
    revision_id = raw.get("revId")
    if (
        all(isinstance(value, str) for value in (published_id, saved_id, revision_id))
        and saved_id != published_id
        and revision_id == published_id
    ):
        raise DataLensConfigurationError(
            "Cannot publish a loaded published revision while a newer saved draft exists without chart changes. "
            "Load the saved draft first or include changes."
        )


def _apply_update_operations(
    data: WizardJsonObject,
    update: WizardChartUpdate,
    *,
    visualization_structure: WizardVisualizationRegistry,
    field_structure: WizardFieldStructure,
) -> None:
    other_mutations = _has_update_mutations(update)
    mutation_requested = other_mutations or bool(update.field_type_changes)
    if not mutation_requested:
        _refuse_orphaning_publish(update)
    _sources(data)
    _known_visualization(data, mutation_requested=mutation_requested)
    if not mutation_requested:
        return

    _apply_visualization_transition(data, update, structure=visualization_structure)
    _validate_update_structure(data, update, visualization_structure)
    _validate_update_semantic_guids(data, update)
    cast_changed = _apply_field_type_changes(data, update)
    if not (other_mutations or cast_changed):
        _refuse_orphaning_publish(update)
        return
    _validate_link_mutations(data, update, field_structure=field_structure)
    validate_measure_only_replacements(data, update, field_structure=field_structure)
    validate_date_field_replacements(data, update, field_structure=field_structure)
    _apply_local_field_additions(data, update, field_structure=field_structure)
    visualization = _known_visualization(data, mutation_requested=True)
    area_roles: dict[str, str] | None = {} if visualization["type"] == "area" else None
    if area_roles is not None:
        # Use stored roles when available. Legacy compact references may be untyped.
        _record_field_roles(
            (ref.snapshot for ref in WizardFieldReferences(data).snapshot_locations(include_definitions=True)),
            area_roles,
        )
    reconcile_area_colors = (
        area_roles is not None
        and not _has_layers(visualization)
        and "colors" not in update.slot_edits
        and update.color_encoding is None
    )
    original_y_guids = _placed_measure_guids(visualization, ("y",)) if reconcile_area_colors else []
    _apply_structural_field_mutations(data, update, field_structure=field_structure, area_roles=area_roles)
    _apply_slot_edits(data, update, field_structure=field_structure, area_roles=area_roles)
    roles = area_roles or {}
    non_measure_guids = {guid for guid, role in roles.items() if role != "MEASURE"}
    if reconcile_area_colors:
        y_guids = _placed_measure_guids(visualization, ("y",))
        measures = [guid for guid in y_guids if guid not in non_measure_guids]
        if y_guids != original_y_guids or ("y" in update.slot_edits and len(measures) < len(y_guids)):
            _reconcile_area_measure_names(
                visualization, measures, confirmed_measures={guid for guid, role in roles.items() if role == "MEASURE"}
            )
    _apply_chart_settings(data, update)
    _apply_slot_settings(data, update)
    decoration_target = _selected_layer(visualization) if _has_layers(visualization) else visualization
    _apply_label_mode(decoration_target, update.label_mode_value)
    _apply_labels_position(decoration_target, update.labels_position_value)
    _apply_dataset_replacement(data, update)
    _apply_filter_deletions(data, update)
    _apply_hierarchies(data, update, field_structure=field_structure)
    _apply_filters_and_sort(data, update, field_structure=field_structure)
    _apply_encodings_and_decorations(data, update, field_structure=field_structure, non_measure_guids=non_measure_guids)
    _apply_scatter_size(data, update)
    _apply_formula_replacements(data, update)

    references = WizardFieldReferences(data)
    stale_guids = (
        set(update.deleted_field_guids) | set(update.field_replacements) | set(update.aggregation_field_replacements)
    )
    for guid in stale_guids:
        references.assert_guid_absent(guid)
    if update.dataset_replacement is not None:
        references.assert_dataset_absent(update.dataset_replacement[0])
