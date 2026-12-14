from __future__ import annotations

from typing import Any, cast

import pytest

from datalens_sdk._runtime.wizard_field_references import WizardFieldReferences
from datalens_sdk.converter.wizard_chart import WizardChartConverter
from datalens_sdk.domain.fields import DatasetField, WizardAggregatedMeasure
from datalens_sdk.domain.wizard_chart import WizardChart
from datalens_sdk.errors import DataLensConfigurationError, DataLensValidationError

_DATE_FIELD = {"guid": "order-date", "datasetId": "dataset-a"}


def dataset_field(guid: str, *, field_type: str, data_type: str, dataset_id: str = "dataset-a") -> DatasetField:
    return DatasetField(
        guid=guid,
        title=guid.title(),
        name=guid,
        type=field_type,
        data_type=data_type,
        calc_mode="direct",
        aggregation="sum" if field_type == "MEASURE" else "none",
        dataset_id=dataset_id,
    )


def indicator(*, comparison_items: list[dict[str, Any]], settings: dict[str, Any] | None = None) -> WizardChart:
    comparison: dict[str, Any] = {"items": comparison_items}
    if settings is not None:
        comparison["settings"] = settings
    return WizardChart(
        id="chart-1",
        installation="yacloud",
        data={
            "sources": {"datasetsIds": ["dataset-a"]},
            "visualization": {
                "type": "metric",
                "measures": {
                    "items": [{"guid": "revenue", "datasetId": "dataset-a", "type": "MEASURE", "title": "Revenue"}]
                },
                "metricComparison": comparison,
            },
        },
    )


def previous_period_indicator(*, comparison_items: list[dict[str, Any]] | None = None) -> WizardChart:
    return indicator(
        comparison_items=comparison_items or [],
        settings={"comparisonType": "previous", "period": "month", "dateField": dict(_DATE_FIELD), "arrow": True},
    )


def comparison(update: object) -> dict[str, Any]:
    data = WizardChartConverter.from_domain_update(cast(Any, update)).to_payload()["data"]
    return cast(dict[str, Any], cast(dict[str, Any], data)["visualization"]["metricComparison"])


def count_item() -> dict[str, Any]:
    return {"guid": "count", "datasetId": "dataset-a", "type": "MEASURE", "title": "Count"}


class TestReplaceFieldInTheComparisonSlot:
    def test_dimension_is_rejected(self) -> None:
        chart = indicator(comparison_items=[count_item()])
        region = dataset_field("region", field_type="DIMENSION", data_type="string")

        with pytest.raises(DataLensConfigurationError, match="'metricComparison' accepts measures only"):
            comparison(chart.update.replace_field("count", region))

    def test_measure_is_accepted(self) -> None:
        chart = indicator(comparison_items=[count_item()])
        plan = dataset_field("plan", field_type="MEASURE", data_type="float")

        assert comparison(chart.update.replace_field("count", plan))["items"] == [
            {"guid": "plan", "datasetId": "dataset-a"}
        ]

    def test_aggregated_dimension_is_accepted(self) -> None:
        chart = indicator(comparison_items=[count_item()])
        regions = WizardAggregatedMeasure(
            field=dataset_field("region", field_type="DIMENSION", data_type="string"),
            aggregation="countunique",
            title="Regions",
        )

        update = chart.update.add_aggregated_measure(regions).replace_field("count", regions)

        assert comparison(update)["items"] == [{"guid": regions.guid, "datasetId": "dataset-a"}]

    def test_dimension_may_replace_a_field_outside_the_comparison_slot(self) -> None:
        chart = indicator(comparison_items=[count_item()])
        cast(dict[str, Any], chart.data["sources"])["filters"] = [
            {"guid": "city", "datasetId": "dataset-a", "filter": {"operation": {"code": "EQ"}, "value": ["x"]}}
        ]
        region = dataset_field("region", field_type="DIMENSION", data_type="string")

        assert comparison(chart.update.replace_field("city", region))["items"] == [
            {"guid": "count", "datasetId": "dataset-a", "type": "MEASURE", "title": "Count"}
        ]


class TestComparisonDateField:
    @pytest.mark.parametrize("with_items", [False, True])
    def test_replace_dataset_moves_the_date_field(self, with_items: bool) -> None:
        chart = previous_period_indicator(comparison_items=[count_item()] if with_items else [])

        update = chart.update.replace_dataset(old="dataset-a", new="dataset-b")
        data = cast(dict[str, Any], WizardChartConverter.from_domain_update(cast(Any, update)).to_payload()["data"])

        assert data["sources"]["datasetsIds"] == ["dataset-b"]
        assert data["visualization"]["metricComparison"]["settings"] == {
            "comparisonType": "previous",
            "period": "month",
            "dateField": {"guid": "order-date", "datasetId": "dataset-b"},
            "arrow": True,
        }

    def test_replace_dataset_keeps_a_date_field_of_another_dataset(self) -> None:
        chart = previous_period_indicator()
        cast(dict[str, Any], chart.data["sources"])["datasetsIds"] = ["dataset-a", "dataset-c"]
        settings = cast(dict[str, Any], chart.data["visualization"])["metricComparison"]["settings"]
        settings["dateField"]["datasetId"] = "dataset-c"

        update = chart.update.replace_dataset(old="dataset-a", new="dataset-b")

        assert comparison(update)["settings"]["dateField"] == {"guid": "order-date", "datasetId": "dataset-c"}

    def test_replace_field_moves_the_date_field(self) -> None:
        chart = previous_period_indicator()
        ship_date = dataset_field("ship-date", field_type="DIMENSION", data_type="date")

        settings = comparison(chart.update.replace_field("order-date", ship_date))["settings"]

        assert settings == {
            "comparisonType": "previous",
            "period": "month",
            "dateField": {"guid": "ship-date", "datasetId": "dataset-a"},
            "arrow": True,
        }

    def test_delete_field_is_rejected_for_the_date_field(self) -> None:
        chart = previous_period_indicator()

        with pytest.raises(DataLensValidationError, match=r"order-date.*metricComparison.*dateField"):
            comparison(chart.update.delete_field("order-date"))

    def test_chart_fields_list_the_date_field(self) -> None:
        chart = previous_period_indicator()

        assert chart.fields.by_guid("order-date").dataset_id == "dataset-a"

    def test_traversal_covers_slot_settings_inside_layers(self) -> None:
        data: dict[str, Any] = {
            "visualization": {
                "layers": [
                    {
                        "layerSettings": {"id": "layer-1"},
                        "y": {"items": [], "settings": {"dateField": dict(_DATE_FIELD)}},
                    }
                ]
            }
        }
        references = WizardFieldReferences(data)

        references.replace_dataset("dataset-a", "dataset-b")

        (location,) = references.snapshot_locations()
        assert (location.carrier, location.layer_id) == ("slot_setting", "layer-1")
        assert location.path == ("visualization", "layers", 0, "y", "settings", "dateField")
        assert location.snapshot == {"guid": "order-date", "datasetId": "dataset-b"}
        references.assert_dataset_absent("dataset-a")
