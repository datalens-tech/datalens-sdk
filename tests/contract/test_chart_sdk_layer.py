from __future__ import annotations

from dataclasses import replace
import json
from typing import cast

import httpx
import pytest

import datalens_sdk as dl
from datalens_sdk._generated import dto as generated_dto
from datalens_sdk._generated.dto import WIZARD_VISUALIZATION_STRUCTURE
from datalens_sdk.domain.chart import Chart
from datalens_sdk.domain.editor_chart import EditorChart
from datalens_sdk.domain.fields import DatasetField
from datalens_sdk.domain.wizard_chart import WizardChart


class _RecordedTransport:
    def __init__(self, routes: dict[str, list[httpx.Response] | httpx.Response]) -> None:
        self.requests: list[httpx.Request] = []
        self._routes = {
            path: list(response) if isinstance(response, list) else [response] for path, response in routes.items()
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        responses = self._routes.get(request.url.path)
        if not responses:
            return httpx.Response(404, json={"code": "NOT_FOUND", "message": f"Unexpected {request.url.path}"})
        response = responses.pop(0)
        response.request = request
        return response

    def request_json(self, index: int) -> dict[str, object]:
        data: object = json.loads(self.requests[index].content.decode())
        assert isinstance(data, dict)
        return cast(dict[str, object], data)

    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]


def _dataset() -> dl.Dataset:
    return dl.Dataset(
        id="ds-1",
        name="sales",
        location=dl.EntryLocation.path("/"),
        result_schema=(
            {"guid": "g_date", "title": "Order Date", "type": "DIMENSION", "data_type": "date", "calc_mode": "direct"},
            {"guid": "g_amt", "title": "Amount", "type": "MEASURE", "data_type": "float", "calc_mode": "direct"},
            {"guid": "g_reg", "title": "Region", "type": "DIMENSION", "data_type": "string", "calc_mode": "direct"},
        ),
    )


def _wizard_response(*, entry_id: str = "chart-1", viz_id: str = "line") -> dict[str, object]:
    visualization: dict[str, object] = {
        "type": viz_id,
        **{slot_name: {"items": []} for slot_name in WIZARD_VISUALIZATION_STRUCTURE[viz_id]["slots"]},
    }
    if viz_id == "line":
        visualization["x"] = {
            "items": [
                {"guid": "g_date", "datasetId": "ds-1", "title": "Order Date"},
                {"guid": "g_reg", "datasetId": "ds-1", "title": "Region"},
            ]
        }
        visualization["y"] = {"items": [{"guid": "g_amt", "datasetId": "ds-1", "title": "Amount"}]}
    return {
        "entry": {
            "createdAt": "2026-01-01T00:00:00.000Z",
            "createdBy": "user-1",
            "version": 1,
            "entryId": entry_id,
            "hidden": False,
            "key": "/Users/me/Sales",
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
                "sources": {"datasetsIds": ["ds-1"], "filters": []},
                "visualization": visualization,
            },
            "workbookId": None,
        },
        "isFavorite": False,
        "permissions": {"admin": True, "edit": True, "execute": True, "read": True},
    }


def _sparse_wizard_response(*, entry_id: str) -> dict[str, object]:
    return {
        "entry": {
            "createdAt": "2026-01-01T00:00:00.000Z",
            "createdBy": "user-1",
            "version": 1,
            "entryId": entry_id,
            "hidden": False,
            "key": None,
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
                "visualization": {
                    "type": "line",
                    **{slot_name: {"items": []} for slot_name in WIZARD_VISUALIZATION_STRUCTURE["line"]["slots"]},
                },
            },
            "workbookId": None,
        },
        "isFavorite": False,
        "permissions": {"admin": True, "edit": True, "execute": True, "read": True},
    }


def _wizard_sum_cast_data(
    *, data_type: str = "integer", aggregation: str = "sum", expanded: bool = False
) -> dict[str, object]:
    amount = {"guid": "g_amount", "datasetId": "ds-2", "fakeTitle": "Total"}
    if expanded:
        amount.update(cast=data_type, data_type=data_type)
    return {
        "sources": {
            "datasetsIds": ["ds-1", "ds-2"],
            "updates": [
                {"action": "update_field", "field": {"guid": "g_date", "title": "Date"}},
                {
                    "action": "update_field",
                    "field": {
                        "guid": "g_amount",
                        "datasetId": "ds-2",
                        "title": "Amount",
                        "calc_mode": "direct",
                        "source": "amount",
                        "type": "MEASURE",
                        "aggregation": aggregation,
                        "autoaggregated": False,
                        "cast": data_type,
                        "data_type": data_type,
                    },
                },
            ],
        },
        "visualization": {
            "type": "line",
            "x": {"items": [{"guid": "g_date", "datasetId": "ds-1"}]},
            "y": {"items": [amount]},
            "sort": {"items": [{**amount, "direction": "DESC"}]},
        },
    }


def _wizard_sum_cast_response(data: dict[str, object]) -> dict[str, object]:
    response = _wizard_response()
    cast(dict[str, object], response["entry"])["data"] = data
    return response


@pytest.mark.parametrize("expanded", [False, True], ids=["compact", "expanded"])
def test_wizard_sum_cast_keeps_field_identity(expanded: bool) -> None:
    original = _wizard_sum_cast_data(expanded=expanded)
    expected = _wizard_sum_cast_data(data_type="float", expanded=expanded)
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=_wizard_sum_cast_response(original)),
            "/rpc/updateWizardChart": httpx.Response(200, json=_wizard_sum_cast_response(expected)),
        }
    )
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = client.get.wizard_chart(by_id="chart-1")
        original_field = chart.fields.by_guid("g_amount")
        updated = (
            chart.update.change_field_type(original_field, data_type="float")
            .change_field_type("g_amount", data_type="float")
            .execute()
        )

    assert recorder.paths() == ["/rpc/getWizardChart", "/rpc/updateWizardChart"]
    payload = recorder.request_json(1)
    assert payload == {"chartId": "chart-1", "mode": "save", "data": expected}
    if not expanded:
        generated_dto.WizardV1ConfigSchemaDTO.model_validate(payload["data"])
    assert chart.data == original
    changed = updated.fields.by_guid("g_amount")
    assert (changed.cast, changed.data_type, changed.aggregation, changed.dataset_id) == (
        "float",
        "float",
        "sum",
        "ds-2",
    )
    assert updated.dataset_ids == ("ds-1", "ds-2")


@pytest.mark.parametrize(
    ("scenario", "message"),
    [
        ("unknown_guid", "g_missing"),
        ("other_aggregation", "SUM"),
        ("missing_definition", "existing update_field"),
        ("deleted_definition", "existing update_field"),
        ("delete_field", "conflicts"),
        ("replace_field", "conflicts"),
        ("change_aggregation", "conflicts"),
        ("replace_dataset", "conflicts"),
    ],
)
def test_wizard_sum_cast_rejects_unsupported_or_conflicting_update_before_rpc(scenario: str, message: str) -> None:
    data = _wizard_sum_cast_data(aggregation="count" if scenario == "other_aggregation" else "sum")
    sources = cast(dict[str, object], data["sources"])
    updates = cast(list[dict[str, object]], sources["updates"])
    if scenario in {"missing_definition", "deleted_definition"}:
        field = cast(dict[str, object], updates[-1]["field"])
        visualization = cast(dict[str, object], data["visualization"])
        visualization["y"] = {"items": [{**field, "fakeTitle": "Total"}]}
        if scenario == "missing_definition":
            updates.pop()
        else:
            updates.append({"action": "delete_field", "field": {"guid": "g_amount"}})
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=_wizard_sum_cast_response(data)),
        }
    )
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = client.get.wizard_chart(by_id="chart-1")
        guid = "g_missing" if scenario == "unknown_guid" else "g_amount"
        if scenario in {"unknown_guid", "other_aggregation"}:
            with pytest.raises(dl.DataLensValidationError, match=message):
                chart.update.change_field_type(guid, data_type="float")
        else:
            update = chart.update.change_field_type(guid, data_type="float")
            if scenario == "delete_field":
                update.delete_field(guid)
            elif scenario == "replace_field":
                update.replace_field(guid, "g_date")
            elif scenario == "change_aggregation":
                update.change_aggregation(chart.fields.by_guid(guid), aggregation="avg", name="Average")
            elif scenario == "replace_dataset":
                update.replace_dataset(old="ds-2", new="ds-3")
            with pytest.raises(dl.DataLensValidationError, match=message):
                update.execute()

    assert recorder.paths() == ["/rpc/getWizardChart"]


def test_wizard_sum_cast_rejects_same_guid_from_another_dataset() -> None:
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=_wizard_sum_cast_response(_wizard_sum_cast_data())),
        }
    )
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = client.get.wizard_chart(by_id="chart-1")
        foreign = replace(chart.fields.by_guid("g_amount"), dataset_id="ds-1")
        with pytest.raises(dl.DataLensValidationError, match="different dataset"):
            chart.update.change_field_type(foreign, data_type="float").execute()
    assert recorder.paths() == ["/rpc/getWizardChart"]


@pytest.mark.parametrize("has_definition", [False, True])
def test_wizard_sum_cast_checks_definition_when_placement_is_already_float(has_definition: bool) -> None:
    data = _wizard_sum_cast_data()
    sources = cast(dict[str, object], data["sources"])
    updates = cast(list[dict[str, object]], sources["updates"])
    definition = cast(dict[str, object], updates[-1]["field"])
    visualization = cast(dict[str, object], data["visualization"])
    expanded = {**definition, "cast": "float", "data_type": "float", "fakeTitle": "Total"}
    visualization["y"] = {"items": [expanded]}
    visualization.pop("sort")
    if not has_definition:
        updates.pop()
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=_wizard_sum_cast_response(data)),
            "/rpc/updateWizardChart": httpx.Response(200, json=_wizard_sum_cast_response(data)),
        }
    )
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = client.get.wizard_chart(by_id="chart-1")
        if not has_definition:
            with pytest.raises(dl.DataLensValidationError, match="existing update_field"):
                chart.update.change_field_type("g_amount", data_type="float").execute()
        else:
            chart.update.change_field_type("g_amount", data_type="float").execute()
    if not has_definition:
        assert recorder.paths() == ["/rpc/getWizardChart"]
    else:
        written = cast(dict[str, object], recorder.request_json(1)["data"])
        written_sources = cast(dict[str, object], written["sources"])
        written_definition = cast(
            dict[str, object], cast(list[dict[str, object]], written_sources["updates"])[-1]["field"]
        )
        assert written_definition == {**definition, "cast": "float", "data_type": "float"}


def test_wizard_sum_cast_does_not_bypass_published_revision_guard_when_already_float() -> None:
    response = _wizard_sum_cast_response(_wizard_sum_cast_data(data_type="float"))
    cast(dict[str, object], response["entry"])["savedId"] = "revision-2"
    recorder = _RecordedTransport({"/rpc/getWizardChart": httpx.Response(200, json=response)})
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = client.get.wizard_chart(by_id="chart-1", branch="published")
        with pytest.raises(dl.DataLensConfigurationError, match="newer saved draft"):
            chart.update.change_field_type("g_amount", data_type="float").mode("publish").execute()

    assert recorder.paths() == ["/rpc/getWizardChart"]


@pytest.mark.parametrize("client_class", [dl.DataLensClientEnterprise, dl.DataLensClientYC])
def test_area_measure_names_colors_round_trip(
    client_class: type[dl.DataLensClientEnterprise | dl.DataLensClientYC],
) -> None:
    dataset = _dataset()
    dataset = replace(
        dataset,
        result_schema=(
            *dataset.result_schema,
            {"guid": "g_costs", "title": "Costs", "type": "MEASURE", "data_type": "float", "calc_mode": "direct"},
        ),
    )
    date = dataset.fields.by_guid("g_date")
    amount = dataset.fields.by_guid("g_amt")
    costs = dataset.fields.by_guid("g_costs")
    saved = _wizard_response(viz_id="area")
    entry = cast(dict[str, object], saved["entry"])
    visualization = cast(dict[str, object], cast(dict[str, object], entry["data"])["visualization"])
    visualization["x"] = {"items": [{"guid": "g_date", "datasetId": "ds-1", "title": "Order Date"}]}
    visualization["y"] = {
        "items": [
            {
                "guid": field.guid,
                "datasetId": "ds-1",
                "title": field.title,
                "fakeTitle": "Visible amount",
                "type": "MEASURE",
                "data_type": "float",
                "calc_mode": "direct",
            }
            for field in (amount, costs)
        ]
    }
    visualization["colors"] = {"items": [], "settings": {"futureSetting": True}, "futureSlotValue": "keep"}
    recorder = _RecordedTransport(
        {
            "/rpc/createWizardChart": httpx.Response(200, json=_wizard_response(viz_id="area")),
            "/rpc/getWizardChart": httpx.Response(200, json=saved),
            "/rpc/updateWizardChart": httpx.Response(200, json=_wizard_response(viz_id="area")),
        }
    )
    with client_class(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)) as client:
        created = (
            client.create.wizard_chart.area(name="Sales", location=dl.EntryLocation.path("/Charts"))
            .dataset(dataset)
            .x([date])
            .y([amount, costs])
            .color_by_measure_name(colors_map={amount: "#112233", costs: "#445566"})
            .palette(id="classic20")
            .build()
        )
        loaded = client.get.wizard_chart(by_id=created.id)
        loaded.update.color_by_measure_name(colors_map={loaded.fields.by_guid("g_amt"): "#112244"}).mode(
            "publish"
        ).execute()

    assert recorder.paths() == ["/rpc/createWizardChart", "/rpc/getWizardChart", "/rpc/updateWizardChart"]
    create_viz = cast(dict[str, object], cast(dict[str, object], recorder.request_json(0)["data"])["visualization"])
    assert create_viz["type"] == "area"
    assert cast(dict[str, object], create_viz["x"])["items"] == [{"guid": "g_date", "datasetId": "ds-1"}]
    assert cast(dict[str, object], create_viz["y"])["items"] == [
        {"guid": "g_amt", "datasetId": "ds-1"},
        {"guid": "g_costs", "datasetId": "ds-1"},
    ]
    pseudo = {"title": "Measure Names", "type": "PSEUDO", "data_type": "string"}
    assert create_viz["colors"] == {
        "items": [pseudo],
        "settings": {
            "coloredByMeasure": True,
            "colorMode": "palette",
            "mountedColors": {"g_amt": "#112233", "g_costs": "#445566"},
            "palette": "classic20",
            "polygonBorders": "show",
        },
    }
    update = recorder.request_json(2)
    update_viz = cast(dict[str, object], cast(dict[str, object], update["data"])["visualization"])
    assert update["mode"] == "publish"
    assert update_viz["y"] == visualization["y"]
    assert update_viz["colors"] == {
        "items": [pseudo],
        "settings": {
            "coloredByMeasure": True,
            "colorMode": "palette",
            "futureSetting": True,
            "mountedColors": {"g_amt": "#112244", "g_costs": "1"},
            "polygonBorders": "show",
        },
        "futureSlotValue": "keep",
    }


def test_area_implicit_colors_do_not_count_a_y_dimension() -> None:
    dataset = _dataset()
    recorder = _RecordedTransport({"/rpc/createWizardChart": httpx.Response(200, json=_wizard_response(viz_id="area"))})
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        (
            client.create.wizard_chart.area(name="Sales", location=dl.EntryLocation.path("/Charts"))
            .dataset(dataset)
            .x(["g_date"])
            .y(["g_amt", "g_reg"])
            .build()
        )

    viz = cast(dict[str, object], cast(dict[str, object], recorder.request_json(0)["data"])["visualization"])
    assert cast(dict[str, object], viz["colors"])["items"] == []
    assert cast(dict[str, object], viz["y"])["items"] == [
        {"guid": "g_amt", "datasetId": "ds-1"},
        {"guid": "g_reg", "datasetId": "ds-1"},
    ]


def _area_response_with_colors(*, saved_colors: bool, compact: bool = False) -> dict[str, object]:
    response = _wizard_response(viz_id="area")
    entry = cast(dict[str, object], response["entry"])
    visualization = cast(dict[str, object], cast(dict[str, object], entry["data"])["visualization"])
    visualization["y"] = {
        "items": [
            {"guid": "g_amt", "datasetId": "ds-1"},
            {"guid": "g_costs", "datasetId": "ds-1"},
            {"guid": "g_reg", "datasetId": "ds-1", **({} if compact else {"type": "DIMENSION"})},
        ]
    }
    if saved_colors:
        visualization["colors"] = {
            "items": [{"title": "Measure Names", "type": "PSEUDO", "data_type": "string"}],
            "settings": {"mountedColors": {"g_reg": "0", "g_amt": "#123456", "g_costs": "2"}},
        }
    return response


@pytest.mark.parametrize("scenario", ["create", "expanded-update", "compact-update"])
def test_area_explicit_colors_reject_a_dimension_key_even_with_two_measures(scenario: str) -> None:
    update = scenario != "create"
    response = _area_response_with_colors(saved_colors=False, compact=scenario == "compact-update")
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=response),
            "/rpc/createWizardChart": httpx.Response(200, json=response),
            "/rpc/updateWizardChart": httpx.Response(200, json=response),
        }
    )
    dataset = _dataset()
    costs = replace(dataset.fields.by_guid("g_amt"), guid="g_costs", title="Costs", raw={})
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        if update:
            chart = client.get.wizard_chart(by_id="chart-1")
            region = dataset.fields.by_guid("g_reg") if scenario == "compact-update" else "g_reg"
            with pytest.raises(dl.DataLensConfigurationError, match="not placed as a measure"):
                chart.update.color_by_measure_name(colors_map={region: "#123456"}).execute()
        else:
            builder = (
                client.create.wizard_chart.area(name="Sales", location=dl.EntryLocation.path("/Charts"))
                .dataset(dataset)
                .x(["g_date"])
                .y(["g_amt", costs, "g_reg"])
            )
            with pytest.raises(dl.DataLensConfigurationError, match="not placed as a measure"):
                builder.color_by_measure_name(colors_map={"g_reg": "#123456"}).build()

    assert recorder.paths() == (["/rpc/getWizardChart"] if update else [])


@pytest.mark.parametrize("replace_field", [False, True], ids=["y-edit", "field-replacement"])
def test_area_saved_measure_colors_are_reconciled_after_editing_y_with_a_dimension(*, replace_field: bool) -> None:
    response = _area_response_with_colors(saved_colors=True)
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=response),
            "/rpc/updateWizardChart": httpx.Response(200, json=response),
        }
    )
    new_dimension = replace(_dataset().fields.by_guid("g_reg"), guid="g_new_region", raw={})
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = client.get.wizard_chart(by_id="chart-1")
        if replace_field:
            chart.update.replace_field("g_reg", new_dimension).execute()
        else:
            chart.update.y(["g_costs", "g_amt", new_dimension]).execute()

    assert recorder.paths() == ["/rpc/getWizardChart", "/rpc/updateWizardChart"]
    viz = cast(dict[str, object], cast(dict[str, object], recorder.request_json(1)["data"])["visualization"])
    settings = cast(dict[str, object], cast(dict[str, object], viz["colors"])["settings"])
    assert settings["mountedColors"] == {"g_costs": "2", "g_amt": "#123456"}


@pytest.mark.parametrize("binding", ["explicit", "confirmed", "mixed-compact", "unknown-compact"])
@pytest.mark.parametrize("has_settings", [False, True])
def test_area_update_colors_when_saved_items_are_omitted(binding: str, has_settings: bool) -> None:
    response = _area_response_with_colors(saved_colors=False)
    entry = cast(dict[str, object], response["entry"])
    visualization = cast(dict[str, object], cast(dict[str, object], entry["data"])["visualization"])
    existing_x = "g_costs" if binding == "unknown-compact" else "g_date"
    visualization["x"] = {"items": [{"guid": existing_x, "datasetId": "ds-1"}]}
    visualization["y"] = {"items": [{"guid": "g_amt", "datasetId": "ds-1"}]}
    visualization["colors"] = {"settings": {"palette": "datalens-neo-20"}} if has_settings else {}
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=response),
            "/rpc/updateWizardChart": httpx.Response(200, json=response),
        }
    )
    amount = _dataset().fields.by_guid("g_amt")
    costs = replace(amount, guid="g_costs", title="Costs", raw={})
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = client.get.wizard_chart(by_id="chart-1")
        if binding in {"explicit", "confirmed"}:
            update = chart.update.y([amount, costs])
        else:
            update = chart.update.y(["g_amt", "g_date" if binding == "mixed-compact" else "g_costs"])
        if binding == "explicit":
            update.color_by_measure_name()
        update.execute()
    written_data = cast(dict[str, object], recorder.request_json(1)["data"])
    saved_colors = cast(dict[str, object], cast(dict[str, object], written_data["visualization"])["colors"])
    if binding in {"explicit", "confirmed"}:
        assert saved_colors["items"] == [{"title": "Measure Names", "type": "PSEUDO", "data_type": "string"}]
    else:
        assert saved_colors["items"] == []
    if has_settings:
        assert cast(dict[str, object], saved_colors["settings"])["palette"] == "datalens-neo-20"


def test_area_update_does_not_add_measure_names_for_a_new_y_dimension() -> None:
    response = _area_response_with_colors(saved_colors=False)
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=response),
            "/rpc/updateWizardChart": httpx.Response(200, json=response),
        }
    )
    new_dimension = replace(_dataset().fields.by_guid("g_reg"), guid="g_new_region", raw={})
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = client.get.wizard_chart(by_id="chart-1")
        chart.update.y(["g_amt", new_dimension]).execute()

    viz = cast(dict[str, object], cast(dict[str, object], recorder.request_json(1)["data"])["visualization"])
    assert cast(dict[str, object], viz["colors"])["items"] == []


def test_wizard_create_payload_carries_v3_field_references() -> None:
    recorder = _RecordedTransport({"/rpc/createWizardChart": httpx.Response(200, json=_wizard_response())})
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))
    dataset = _dataset()

    client.create.wizard_chart.line(name="Sales", location=dl.EntryLocation.path("/Users/me")).dataset(dataset).x(
        ["Order Date"]
    ).y(["Amount"]).build()

    payload = recorder.request_json(0)
    data = cast(dict[str, object], payload["data"])
    viz = cast(dict[str, object], data["visualization"])
    x_items = cast(list[dict[str, object]], cast(dict[str, object], viz["x"])["items"])
    assert x_items[0]["guid"] == "g_date"
    assert x_items[0]["datasetId"] == "ds-1"
    assert set(x_items[0]) == {"guid", "datasetId"}


@pytest.mark.parametrize("viz_id", ["pie", "donut"])
@pytest.mark.parametrize("explicit_colors", [False, True])
def test_wizard_create_with_custom_palette(viz_id: str, explicit_colors: bool) -> None:
    recorder = _RecordedTransport({"/rpc/createWizardChart": httpx.Response(200, json=_wizard_response(viz_id=viz_id))})
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        factory = client.create.wizard_chart
        create = factory.pie if viz_id == "pie" else factory.donut
        chart = create(name="Sales", location=dl.EntryLocation.path("/Users/me")).dataset(_dataset()).y(["Amount"])
        chart.x(["Order Date" if explicit_colors else "Region"])
        if explicit_colors:
            chart.color_by_dimension("Region")
        palette_id: str = "org-brand-2026"
        chart.palette(id=palette_id).build()

    assert recorder.paths() == ["/rpc/createWizardChart"]
    assert _request_colors(recorder, 0) == {
        "items": [{"guid": "g_reg", "datasetId": "ds-1"}],
        "settings": {"palette": "org-brand-2026"},
    }


@pytest.mark.parametrize("category_mode", ["colors-only", "duplicate", "implicit", "distinct", "implicit-no-palette"])
def test_donut_totals_palette_uses_one_slot_per_category(category_mode: str) -> None:
    recorder = _RecordedTransport(
        {"/rpc/createWizardChart": httpx.Response(200, json=_wizard_response(viz_id="donut"))}
    )
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = (
            client.create.wizard_chart.donut(name="Sales", location=dl.EntryLocation.path("/Charts"))
            .dataset(_dataset())
            .y(["Amount"])
            .labels(["Amount"])
            .label_mode(mode="percent")
            .totals(enabled=True)
        )
        if category_mode != "implicit-no-palette":
            chart.palette(id="datalens-neo-20")
        if category_mode != "colors-only":
            chart.x(["Order Date" if category_mode == "distinct" else "Region"])
        if category_mode not in {"implicit", "implicit-no-palette"}:
            chart.color_by_dimension("Region")
        chart.build()

    payload = cast(dict[str, object], recorder.request_json(0)["data"])
    visualization = cast(dict[str, object], payload["visualization"])
    dimensions = cast(dict[str, object], visualization["dimensions"])
    assert dimensions["items"] == ([{"guid": "g_date", "datasetId": "ds-1"}] if category_mode == "distinct" else [])
    assert _request_colors(recorder, 0) == {
        "items": [{"guid": "g_reg", "datasetId": "ds-1"}],
        "settings": {} if category_mode == "implicit-no-palette" else {"palette": "datalens-neo-20"},
    }


def _request_colors(recorder: _RecordedTransport, index: int) -> dict[str, object]:
    data = cast(dict[str, object], recorder.request_json(index)["data"])
    visualization = cast(dict[str, object], data["visualization"])
    return cast(dict[str, object], visualization["colors"])


def _wizard_with_custom_palette(viz_id: str) -> dict[str, object]:
    response = _wizard_response(viz_id=viz_id)
    entry = cast(dict[str, object], response["entry"])
    visualization = cast(dict[str, object], cast(dict[str, object], entry["data"])["visualization"])
    visualization["colors"] = {
        "items": [{"guid": "g_reg", "datasetId": "ds-1"}],
        "settings": {
            "palette": "org-brand-2026",
            "colorMode": "palette",
            "fieldGuid": "g_reg",
            "mountedColors": {"North": "#123456", "South": "1"},
            "paletteManualValues": ["North", "South"],
            "reversed": True,
            "futureSetting": "kept",
        },
    }
    visualization["measures"] = {"items": [{"guid": "g_amt", "datasetId": "ds-1"}]}
    visualization["chartSettings"] = {"titleMode": "hide"}
    return response


@pytest.mark.parametrize("viz_id", ["pie", "donut"])
def test_wizard_update_custom_palette_keeps_manual_colors(viz_id: str) -> None:
    response = _wizard_with_custom_palette(viz_id)
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=response),
            "/rpc/updateWizardChart": httpx.Response(200, json=response),
        }
    )
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = client.get.wizard_chart(by_id="chart-1")
        chart.update.palette(id="org-brand-next").execute()

    assert recorder.paths() == ["/rpc/getWizardChart", "/rpc/updateWizardChart"]
    colors = _request_colors(recorder, 1)
    assert colors["items"] == [{"guid": "g_reg", "datasetId": "ds-1"}]
    settings = cast(dict[str, object], colors["settings"])
    assert settings["palette"] == "org-brand-next"
    assert settings["mountedColors"] == {"North": "#123456", "South": "1"}
    assert settings["paletteManualValues"] == ["North", "South"]


@pytest.mark.parametrize("viz_id", ["pie", "donut"])
@pytest.mark.parametrize("absent_slot", ["dimensions", "colors"])
def test_wizard_update_palette_uses_available_dimension_binding(viz_id: str, absent_slot: str) -> None:
    response = _wizard_with_custom_palette(viz_id)
    entry = cast(dict[str, object], response["entry"])
    data = cast(dict[str, object], entry["data"])
    visualization = cast(dict[str, object], data["visualization"])
    visualization["dimensions"] = {"items": [{"guid": "g_reg", "datasetId": "ds-1"}]}
    del visualization[absent_slot]
    if absent_slot == "dimensions" and viz_id == "donut":
        visualization["chartSettings"] = {"totals": "on"}
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=response),
            "/rpc/updateWizardChart": httpx.Response(200, json=response),
        }
    )

    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = client.get.wizard_chart(by_id="chart-1")
        chart.update.palette(id="org-brand-next").execute()

    assert recorder.paths() == ["/rpc/getWizardChart", "/rpc/updateWizardChart"]
    colors = _request_colors(recorder, 1)
    assert colors["items"] == [{"guid": "g_reg", "datasetId": "ds-1"}]
    settings = cast(dict[str, object], colors["settings"])
    assert settings["palette"] == "org-brand-next"
    saved_data = cast(dict[str, object], recorder.request_json(1)["data"])
    saved_visualization = cast(dict[str, object], saved_data["visualization"])
    if absent_slot == "dimensions":
        assert "dimensions" not in saved_visualization
        assert settings["mountedColors"] == {"North": "#123456", "South": "1"}
    else:
        assert saved_visualization["dimensions"] == {"items": [{"guid": "g_reg", "datasetId": "ds-1"}]}
        assert settings == {"palette": "org-brand-next"}


@pytest.mark.parametrize("viz_id", ["pie", "donut"])
@pytest.mark.parametrize("shape", ["settings-only", "compact-colors", "empty-items", "malformed", "measure"])
def test_wizard_update_palette_with_optional_color_fields(viz_id: str, shape: str) -> None:
    response = _wizard_with_custom_palette(viz_id)
    entry = cast(dict[str, object], response["entry"])
    visualization = cast(dict[str, object], cast(dict[str, object], entry["data"])["visualization"])
    category = {"guid": "g_reg", "datasetId": "ds-1"}
    visualization["dimensions"] = {"items": [category]}
    shapes: dict[str, dict[str, object]] = {
        "settings-only": {"settings": {"palette": "classic20", "reversed": True}},
        "compact-colors": {"items": [category]},
        "empty-items": {"items": []},
        "malformed": {"items": None},
        "measure": {"items": [{**category, "type": "MEASURE"}]},
    }
    visualization["colors"] = shapes[shape]
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=response),
            "/rpc/updateWizardChart": httpx.Response(200, json=_wizard_response(viz_id=viz_id)),
        }
    )
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = client.get.wizard_chart(by_id="chart-1")
        if shape in {"malformed", "measure"}:
            with pytest.raises(dl.DataLensError):
                chart.update.palette(id="org-brand-next").execute()
        else:
            chart.update.palette(id="org-brand-next").execute()
    if shape in {"malformed", "measure"}:
        assert recorder.paths() == ["/rpc/getWizardChart"]
    else:
        expected_settings: dict[str, object] = {"palette": "org-brand-next"}
        if shape == "settings-only":
            expected_settings["reversed"] = True
        assert _request_colors(recorder, 1) == {"items": [category], "settings": expected_settings}


@pytest.mark.parametrize("client_class", [dl.DataLensClientEnterprise, dl.DataLensClientYC])
@pytest.mark.parametrize(
    ("color_slot", "keep_dimension"),
    [
        pytest.param(None, False, id="missing"),
        pytest.param({"items": []}, False, id="empty"),
        pytest.param({"settings": {"reversed": True}}, False, id="settings-only"),
        pytest.param({"items": [{"guid": "g_reg", "datasetId": "ds-1"}]}, False, id="same-field"),
        pytest.param({"items": [{"guid": "g_date", "datasetId": "ds-1"}]}, True, id="other-field"),
    ],
)
def test_donut_totals_update_palette(
    client_class: type[dl.DataLensClientEnterprise | dl.DataLensClientYC],
    color_slot: dict[str, object] | None,
    keep_dimension: bool,
) -> None:
    response = _wizard_response(viz_id="donut")
    entry = cast(dict[str, object], response["entry"])
    data = cast(dict[str, object], entry["data"])
    visualization = cast(dict[str, object], data["visualization"])
    category = {"guid": "g_reg", "datasetId": "ds-1"}
    measure = {"guid": "g_amt", "datasetId": "ds-1", "aggregation": "sum"}
    visualization["chartSettings"] = {"totals": "on"}
    visualization["dimensions"] = {"items": [category]}
    visualization["measures"] = {"items": [measure]}
    visualization["labels"] = {"items": [{**measure, "formatting": {"labelMode": "percent"}}]}
    if color_slot is None:
        del visualization["colors"]
    else:
        visualization["colors"] = color_slot
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=response),
            "/rpc/updateWizardChart": httpx.Response(200, json=_wizard_response(viz_id="donut")),
        }
    )
    with client_class(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)) as client:
        chart = client.get.wizard_chart(by_id="chart-1")
        chart.update.palette(id="datalens-neo-20").execute()

    assert recorder.paths() == ["/rpc/getWizardChart", "/rpc/updateWizardChart"]
    saved = cast(dict[str, object], recorder.request_json(1)["data"])
    settings = cast(dict[str, object], (color_slot or {}).get("settings", {}))
    assert saved["visualization"] == {
        **visualization,
        "dimensions": {"items": [category] if keep_dimension else []},
        "colors": {
            "items": (color_slot or {}).get("items") or [category],
            "settings": {**settings, "palette": "datalens-neo-20"},
        },
    }


@pytest.mark.parametrize("viz_id", ["pie", "donut"])
@pytest.mark.parametrize("override", [False, True])
def test_rebind_dimension_with_saved_color_settings(viz_id: str, override: bool) -> None:
    response = _wizard_with_custom_palette(viz_id)
    entry = cast(dict[str, object], response["entry"])
    visualization = cast(dict[str, object], cast(dict[str, object], entry["data"])["visualization"])
    category = {"guid": "g_reg", "datasetId": "ds-1"}
    visualization["dimensions"] = {"items": [category]}
    settings = {"palette": "classic20", "reversed": True, "mountedColors": {"North": "#123456"}}
    visualization["colors"] = {"settings": settings}
    if viz_id == "donut":
        visualization["chartSettings"] = {"totals": "on"}
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=response),
            "/rpc/updateWizardChart": httpx.Response(200, json=_wizard_response(viz_id=viz_id)),
        }
    )
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = client.get.wizard_chart(by_id="chart-1")
        update = chart.update.color_by_dimension(_dataset().fields.by_guid("g_reg"))
        if override:
            update.palette(id="org-brand-next")
        update.execute()

    saved = cast(dict[str, object], recorder.request_json(1)["data"])
    assert cast(dict[str, object], saved["visualization"])["dimensions"] == {
        "items": [] if viz_id == "donut" else [category]
    }
    assert _request_colors(recorder, 1) == {
        "items": [category],
        "settings": {**settings, "palette": "org-brand-next" if override else "classic20"},
    }


@pytest.mark.parametrize("viz_id", ["pie", "donut"])
def test_rebind_dimension_rejects_malformed_color_items(viz_id: str) -> None:
    response = _wizard_with_custom_palette(viz_id)
    entry = cast(dict[str, object], response["entry"])
    visualization = cast(dict[str, object], cast(dict[str, object], entry["data"])["visualization"])
    visualization["colors"] = {"items": None, "settings": {"palette": "classic20"}}
    recorder = _RecordedTransport({"/rpc/getWizardChart": httpx.Response(200, json=response)})
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = client.get.wizard_chart(by_id="chart-1")
        with pytest.raises(dl.DataLensConfigurationError, match=r"colors\.items must be an array"):
            chart.update.color_by_dimension(_dataset().fields.by_guid("g_reg")).execute()
    assert recorder.paths() == ["/rpc/getWizardChart"]


@pytest.mark.parametrize("viz_id", ["pie", "donut"])
def test_wizard_update_palette_without_dimension_binding_does_not_write(viz_id: str) -> None:
    response = _wizard_with_custom_palette(viz_id)
    entry = cast(dict[str, object], response["entry"])
    data = cast(dict[str, object], entry["data"])
    visualization = cast(dict[str, object], data["visualization"])
    del visualization["dimensions"]
    del visualization["colors"]
    recorder = _RecordedTransport({"/rpc/getWizardChart": httpx.Response(200, json=response)})

    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = client.get.wizard_chart(by_id="chart-1")
        snapshot = json.dumps(chart.data, sort_keys=True)
        with pytest.raises(dl.DataLensConfigurationError, match="requires a field in the colors slot"):
            chart.update.palette(id="org-brand-next").execute()
        assert json.dumps(chart.data, sort_keys=True) == snapshot

    assert recorder.paths() == ["/rpc/getWizardChart"]


@pytest.mark.parametrize("viz_id", ["pie", "donut"])
@pytest.mark.parametrize("same_field", [False, True])
def test_wizard_dimension_update_preserves_compatible_palette_state(viz_id: str, same_field: bool) -> None:
    response = _wizard_with_custom_palette(viz_id)
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=response),
            "/rpc/updateWizardChart": httpx.Response(200, json=response),
        }
    )
    with dl.DataLensClientEnterprise(
        auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
    ) as client:
        chart = client.get.wizard_chart(by_id="chart-1")
        snapshot = json.dumps(chart.data, sort_keys=True)
        ds = _dataset()
        field = ds.fields.by_guid("g_reg" if same_field else "g_date")
        update = chart.update.color_by_dimension(field).mode("save")
        if same_field:
            update.execute()
        else:
            with pytest.warns(UserWarning, match="saved value colors cannot be preserved") as warning:
                update.execute()
            assert len(warning) == 1
        assert json.dumps(chart.data, sort_keys=True) == snapshot

    assert recorder.paths() == ["/rpc/getWizardChart", "/rpc/updateWizardChart"]
    payload = recorder.request_json(1)
    assert payload["chartId"] == "chart-1"
    assert payload["mode"] == "save"
    data = cast(dict[str, object], payload["data"])
    assert cast(dict[str, object], data["visualization"])["chartSettings"] == {"titleMode": "hide"}
    colors = _request_colors(recorder, 1)
    assert colors["items"] == [{"guid": field.guid, "datasetId": "ds-1"}]
    settings = cast(dict[str, object], colors["settings"])
    expected: dict[str, object] = {
        "palette": "org-brand-2026",
        "colorMode": "palette",
        "reversed": True,
        "futureSetting": "kept",
    }
    if same_field:
        expected.update(
            {"mountedColors": {"North": "#123456", "South": "1"}, "paletteManualValues": ["North", "South"]}
        )
    assert settings == expected


def test_wizard_custom_palette_server_rejection_preserves_api_error() -> None:
    recorder = _RecordedTransport(
        {
            "/rpc/createWizardChart": httpx.Response(
                400,
                json={"code": "TEST_PALETTE_NOT_FOUND", "message": "Palette cannot be used"},
                headers={"x-request-id": "palette-invalid-1"},
            )
        }
    )
    with (
        dl.DataLensClientEnterprise(
            auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler)
        ) as client,
        pytest.raises(dl.BadRequestError) as error,
    ):
        (
            client.create.wizard_chart.pie(name="Sales", location=dl.EntryLocation.path("/Users/me"))
            .dataset(_dataset())
            .x(["Region"])
            .y(["Amount"])
            .palette(id="missing-brand-palette")
            .build()
        )

    assert recorder.paths() == ["/rpc/createWizardChart"]
    assert (error.value.context.status_code, error.value.context.code, error.value.context.request_id) == (
        400,
        "TEST_PALETTE_NOT_FOUND",
        "palette-invalid-1",
    )


def test_chart_create_accepts_resource_objects_and_equivalent_location_refs() -> None:
    recorder = _RecordedTransport(
        {
            "/rpc/createWizardChart": [
                httpx.Response(200, json=_sparse_wizard_response(entry_id=f"wizard-{index}")) for index in range(4)
            ],
            "/rpc/createEditorChart": [
                httpx.Response(
                    200,
                    json={
                        "entryId": f"editor-{index}",
                        "type": "advanced-chart_node",
                        "data": {},
                    },
                )
                for index in range(4)
            ],
        }
    )
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))
    folder = dl.Folder(
        id="folder-1",
        name="Archive",
        key="/Users/me/Archive",
        installation="yacloud",
    )
    workbook = dl.Workbook(id="workbook-1", name="Sales", installation="yacloud")

    wizard_folder = client.create.wizard_chart.line(name="Chart", location=folder).build()
    wizard_path = client.create.wizard_chart.line(
        name="Chart", location=dl.EntryLocation.path("/Users/me/Archive")
    ).build()
    wizard_workbook = client.create.wizard_chart.line(name="Chart", location=workbook).build()
    wizard_workbook_ref = client.create.wizard_chart.line(
        name="Chart", location=dl.EntryLocation.workbook("workbook-1")
    ).build()

    editor_folder = client.create.editor_chart.advanced_chart(name="Chart", location=folder).build()
    editor_path = client.create.editor_chart.advanced_chart(
        name="Chart", location=dl.EntryLocation.path("/Users/me/Archive")
    ).build()
    editor_workbook = client.create.editor_chart.advanced_chart(name="Chart", location=workbook).build()
    editor_workbook_ref = client.create.editor_chart.advanced_chart(
        name="Chart", location=dl.EntryLocation.workbook("workbook-1")
    ).build()

    wizard_path_payloads = [recorder.request_json(index) for index in (0, 1)]
    wizard_workbook_payloads = [recorder.request_json(index) for index in (2, 3)]
    assert wizard_path_payloads[0] == wizard_path_payloads[1]
    assert wizard_path_payloads[0]["key"] == "/Users/me/Archive/Chart"
    assert "name" not in wizard_path_payloads[0]
    assert wizard_workbook_payloads[0] == wizard_workbook_payloads[1]
    assert wizard_workbook_payloads[0]["name"] == "Chart"
    assert wizard_workbook_payloads[0]["workbookId"] == "workbook-1"
    assert "key" not in wizard_workbook_payloads[0]

    editor_path_payloads = [cast(dict[str, object], recorder.request_json(index)["entry"]) for index in (4, 5)]
    editor_workbook_payloads = [cast(dict[str, object], recorder.request_json(index)["entry"]) for index in (6, 7)]
    assert editor_path_payloads[0] == editor_path_payloads[1]
    assert editor_path_payloads[0]["key"] == "/Users/me/Archive/Chart"
    assert "name" not in editor_path_payloads[0]
    assert editor_workbook_payloads[0] == editor_workbook_payloads[1]
    assert editor_workbook_payloads[0]["name"] == "Chart"
    assert editor_workbook_payloads[0]["workbookId"] == "workbook-1"
    assert "key" not in editor_workbook_payloads[0]

    path_charts: tuple[Chart, ...] = (wizard_folder, wizard_path, editor_folder, editor_path)
    for chart in path_charts:
        assert chart.name == "Chart"
        assert chart.location == dl.EntryLocation.path("/Users/me/Archive")
        assert chart.dir_path == "/Users/me/Archive"
        assert chart.key == "/Users/me/Archive/Chart"
    workbook_charts: tuple[Chart, ...] = (
        wizard_workbook,
        wizard_workbook_ref,
        editor_workbook,
        editor_workbook_ref,
    )
    for chart in workbook_charts:
        assert chart.name == "Chart"
        assert chart.location == dl.EntryLocation.workbook("workbook-1")
        assert chart.workbook_id == "workbook-1"
        assert chart.key is None


def test_chart_create_rejects_unsupported_or_foreign_destinations() -> None:
    client = dl.DataLensClientYC(
        auth=None,
        base_url="http://test",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})),
    )

    with pytest.raises(dl.DataLensValidationError, match="Wizard chart creation requires location kind"):
        client.create.wizard_chart.line(name="Chart", location=dl.EntryLocation.collection("collection-1"))
    with pytest.raises(dl.DataLensValidationError, match="Editor chart creation requires location kind"):
        client.create.editor_chart.advanced_chart(name="Chart", location=dl.EntryLocation.collection("collection-1"))
    with pytest.raises(dl.NotSupportedError, match="destination"):
        client.create.wizard_chart.line(
            name="Chart",
            location=dl.Workbook(id="workbook-1", name="Sales", installation="enterprise"),
        )
    with pytest.raises(dl.NotSupportedError, match="destination"):
        client.create.editor_chart.advanced_chart(
            name="Chart",
            location=dl.Folder(
                id="folder-1",
                name="Archive",
                key="/Users/me/Archive",
                installation="enterprise",
            ),
        )


def test_wizard_get_sends_chart_id() -> None:
    recorder = _RecordedTransport({"/rpc/getWizardChart": httpx.Response(200, json=_wizard_response())})
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))

    chart = client.get.wizard_chart(by_id="chart-1")

    assert isinstance(chart, WizardChart)
    assert chart.id == "chart-1"
    assert recorder.request_json(0) == {"chartId": "chart-1"}


def test_wizard_get_sends_branch() -> None:
    recorder = _RecordedTransport({"/rpc/getWizardChart": httpx.Response(200, json=_wizard_response())})
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))

    client.get.wizard_chart(by_id="chart-1", branch="published")

    assert recorder.request_json(0) == {"chartId": "chart-1", "branch": "published"}


def test_wizard_get_sends_rev_id_as_camel_case() -> None:
    recorder = _RecordedTransport({"/rpc/getWizardChart": httpx.Response(200, json=_wizard_response())})
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))

    client.get.wizard_chart(by_id="chart-1", rev_id="rev-7")

    assert recorder.request_json(0) == {"chartId": "chart-1", "revId": "rev-7"}


def test_wizard_get_rev_id_suppresses_branch_with_warning() -> None:
    recorder = _RecordedTransport({"/rpc/getWizardChart": httpx.Response(200, json=_wizard_response())})
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))

    with pytest.warns(UserWarning, match="branch is ignored"):
        client.get.wizard_chart(by_id="chart-1", branch="saved", rev_id="rev-7")

    body = recorder.request_json(0)
    assert body == {"chartId": "chart-1", "revId": "rev-7"}
    assert "branch" not in body


def test_wizard_delete_sends_chart_id() -> None:
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=_wizard_response()),
            "/rpc/deleteWizardChart": httpx.Response(200),
        }
    )
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))

    chart = client.get.wizard_chart(by_id="chart-1")
    chart.delete()

    assert recorder.request_json(1) == {"chartId": "chart-1"}


def test_update_from_fetched_chart_sends_mode_and_entry_id() -> None:
    update_response = _wizard_response()
    update_response_data = cast(dict[str, object], cast(dict[str, object], update_response["entry"])["data"])
    viz = cast(dict[str, object], update_response_data["visualization"])
    y_ph = cast(dict[str, object], viz["y"])
    y_ph["items"] = [{"guid": "g_reg", "datasetId": "ds-1"}]

    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=_wizard_response()),
            "/rpc/updateWizardChart": httpx.Response(200, json=update_response),
        }
    )
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))

    chart = client.get.wizard_chart(by_id="chart-1")
    updated = chart.update.y(["g_reg"]).mode("save").execute()

    assert isinstance(updated, WizardChart)
    assert recorder.paths() == ["/rpc/getWizardChart", "/rpc/updateWizardChart"]
    update_payload = recorder.request_json(1)
    assert update_payload["chartId"] == "chart-1"
    assert update_payload["mode"] == "save"
    assert "revId" not in update_payload
    update_data = cast(dict[str, object], update_payload["data"])
    update_viz = cast(dict[str, object], update_data["visualization"])
    y_items = cast(list[dict[str, object]], cast(dict[str, object], update_viz["y"])["items"])
    assert y_items[0]["guid"] == "g_reg"


def test_update_mode_defaults_to_save() -> None:
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=_wizard_response()),
            "/rpc/updateWizardChart": httpx.Response(200, json=_wizard_response()),
        }
    )
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))

    chart = client.get.wizard_chart(by_id="chart-1")
    chart.update.x(["g_date"]).execute()

    update_payload = recorder.request_json(1)
    assert update_payload["mode"] == "save"


def test_update_change_visualization_to_changes_viz_id_in_payload() -> None:
    update_response = _wizard_response(viz_id="bar")
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=_wizard_response()),
            "/rpc/updateWizardChart": httpx.Response(200, json=update_response),
        }
    )
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))

    chart = client.get.wizard_chart(by_id="chart-1")
    chart.update.change_visualization_to(visualization_id="bar").mode("publish").execute()

    update_payload = recorder.request_json(1)
    update_data = cast(dict[str, object], update_payload["data"])
    update_viz = cast(dict[str, object], update_data["visualization"])
    assert update_viz["type"] == "bar"


def test_update_deep_merge_preserves_untouched_named_slots() -> None:
    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=_wizard_response()),
            "/rpc/updateWizardChart": httpx.Response(200, json=_wizard_response()),
        }
    )
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))

    chart = client.get.wizard_chart(by_id="chart-1")
    chart.update.y(["g_reg"]).mode("publish").execute()

    update_payload = recorder.request_json(1)
    update_data = cast(dict[str, object], update_payload["data"])
    update_viz = cast(dict[str, object], update_data["visualization"])
    assert "x" in update_viz
    x_ph = cast(dict[str, object], update_viz["x"])
    x_items = cast(list[dict[str, object]], x_ph["items"])
    assert x_items[0]["guid"] == "g_date"


def test_update_replace_field_via_client_namespace() -> None:
    update_response = _wizard_response()
    update_data = cast(dict[str, object], cast(dict[str, object], update_response["entry"])["data"])
    update_viz = cast(dict[str, object], update_data["visualization"])
    x_ph = cast(dict[str, object], update_viz["x"])
    x_ph["items"] = [{"guid": "g_new", "datasetId": "ds-1"}]

    recorder = _RecordedTransport(
        {
            "/rpc/getWizardChart": httpx.Response(200, json=_wizard_response()),
            "/rpc/updateWizardChart": httpx.Response(200, json=update_response),
        }
    )
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))

    chart = client.get.wizard_chart(by_id="chart-1")
    replacement = DatasetField(
        guid="g_new",
        title="New date",
        name="New date",
        calc_mode="direct",
        data_type="date",
        type="DIMENSION",
        dataset_id="ds-1",
    )
    chart.update.replace_field("g_date", replacement).mode("publish").execute()

    update_payload = recorder.request_json(1)
    update_data = cast(dict[str, object], update_payload["data"])
    update_viz = cast(dict[str, object], update_data["visualization"])
    x_items = cast(list[dict[str, object]], cast(dict[str, object], update_viz["x"])["items"])
    assert x_items[0]["guid"] == "g_new"


def test_update_invalid_mode_raises() -> None:
    recorder = _RecordedTransport({"/rpc/getWizardChart": httpx.Response(200, json=_wizard_response())})
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))

    chart = client.get.wizard_chart(by_id="chart-1")
    with pytest.raises(dl.DataLensValidationError, match="mode must be"):
        chart.update.mode("invalid")  # type: ignore[arg-type]


def test_update_without_id_raises() -> None:
    chart = WizardChart(id=None, installation="yacloud")
    with pytest.raises(dl.DataLensValidationError, match="Cannot update a chart without an id"):
        _ = chart.update


def _ql_response(*, entry_id: str = "chart-1", wire_type: str = "d3_ql_node") -> dict[str, object]:
    return {
        "entryId": entry_id,
        "key": "/dir/QL",
        "type": wire_type,
        "data": {"chartType": "sql", "type": "ql", "version": "7", "queryValue": "SELECT 1", "params": []},
    }


def _editor_response(*, entry_id: str = "chart-1", wire_type: str = "advanced-chart_node") -> dict[str, object]:
    return {
        "entryId": entry_id,
        "key": "/dir/Editor",
        "type": wire_type,
        "data": {"sources": "", "params": "", "controls": "", "meta": "", "prepare": ""},
    }


def _entries_response(wire_type: str, *, entry_id: str = "chart-1") -> dict[str, object]:
    return {"entries": [{"entryId": entry_id, "scope": "widget", "type": wire_type}]}


def test_base_chart_is_abstract() -> None:
    with pytest.raises(TypeError):
        Chart(id="chart-1")  # type: ignore[abstract]


def test_get_chart_dispatches_wizard_and_deletes_via_wizard_route() -> None:
    recorder = _RecordedTransport(
        {
            "/rpc/getEntries": httpx.Response(200, json=_entries_response("d3_wizard_node")),
            "/rpc/getWizardChart": httpx.Response(200, json=_wizard_response()),
            "/rpc/deleteWizardChart": httpx.Response(200),
        }
    )
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))

    chart = client.get.chart(by_id="chart-1")
    assert isinstance(chart, WizardChart)
    chart.delete()

    assert recorder.paths() == ["/rpc/getEntries", "/rpc/getWizardChart", "/rpc/deleteWizardChart"]
    assert recorder.request_json(2) == {"chartId": "chart-1"}


def test_get_chart_dispatches_editor_and_deletes_via_editor_route() -> None:
    recorder = _RecordedTransport(
        {
            "/rpc/getEntries": httpx.Response(200, json=_entries_response("advanced-chart_node")),
            "/rpc/getEditorChart": httpx.Response(200, json=_editor_response()),
            "/rpc/deleteEditorChart": httpx.Response(200),
        }
    )
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))

    chart = client.get.chart(by_id="chart-1")
    assert isinstance(chart, EditorChart)
    chart.delete()

    assert recorder.paths() == ["/rpc/getEntries", "/rpc/getEditorChart", "/rpc/deleteEditorChart"]
    assert recorder.request_json(2) == {"chartId": "chart-1"}


def test_get_chart_uses_read_catalog_for_read_only_editor_type(monkeypatch: pytest.MonkeyPatch) -> None:
    read_only_type = "legacy_read_only"
    monkeypatch.setitem(
        generated_dto.INSTALLATION_EDITOR_READ_NODE_TYPES,
        "yacloud",
        generated_dto.INSTALLATION_EDITOR_READ_NODE_TYPES["yacloud"] | {read_only_type},
    )
    recorder = _RecordedTransport(
        {
            "/rpc/getEntries": httpx.Response(200, json=_entries_response(read_only_type)),
            "/rpc/getEditorChart": httpx.Response(
                200,
                json=_editor_response(wire_type=read_only_type),
            ),
        }
    )
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))

    with pytest.warns(UserWarning, match="branch is ignored"):
        chart = client.get.chart(
            by_id="chart-1",
            workbook_id="workbook-1",
            branch="saved",
            rev_id="revision-1",
        )

    assert isinstance(chart, EditorChart)
    assert recorder.paths() == ["/rpc/getEntries", "/rpc/getEditorChart"]
    assert recorder.request_json(1) == {
        "chartId": "chart-1",
        "workbookId": "workbook-1",
        "revId": "revision-1",
    }
    with pytest.raises(dl.NotSupportedError, match="legacy_read_only"):
        _ = chart.update
    assert recorder.paths() == ["/rpc/getEntries", "/rpc/getEditorChart"]


def test_get_chart_routes_d3_ql_node_to_ql_chart() -> None:
    """QL charts (``d3_ql_node``) route to the QL endpoint and return a QLChart."""
    recorder = _RecordedTransport(
        {
            "/rpc/getEntries": httpx.Response(200, json=_entries_response("d3_ql_node")),
            "/rpc/getQLChart": httpx.Response(200, json=_ql_response()),
        }
    )
    client = dl.DataLensClientYC(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))
    chart = client.get.chart(by_id="chart-1")
    assert chart.category == "ql"
    assert recorder.requests[-1].url.path == "/rpc/getQLChart"
