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


def typed_date_filter() -> dict[str, Any]:
    return {
        **_DATE_FIELD,
        "title": "Order date",
        "type": "DIMENSION",
        "data_type": "date",
        "calc_mode": "direct",
        "source": "order_date",
        "filter": {"operation": {"code": "GTE"}, "value": ["2026-01-01"]},
    }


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

    def test_chain_ending_in_a_dimension_is_rejected(self) -> None:
        chart = indicator(comparison_items=[count_item()])
        plan = dataset_field("plan", field_type="MEASURE", data_type="float")
        region = dataset_field("region", field_type="DIMENSION", data_type="string")

        with pytest.raises(DataLensConfigurationError, match="'metricComparison' accepts measures only"):
            comparison(chart.update.replace_field("count", plan).replace_field("plan", region))

    def test_chain_ending_in_a_measure_is_accepted(self) -> None:
        chart = indicator(comparison_items=[count_item()])
        plan = dataset_field("plan", field_type="MEASURE", data_type="float")
        region = dataset_field("region", field_type="DIMENSION", data_type="string")

        update = chart.update.replace_field("count", region).replace_field("region", plan)

        assert comparison(update)["items"] == [{"guid": "plan", "datasetId": "dataset-a"}]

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

    @pytest.mark.parametrize("data_type", ["date", "datetime", "genericdatetime", "datetimetz"])
    def test_replace_field_accepts_every_date_type(self, data_type: str) -> None:
        chart = previous_period_indicator()
        ship_date = dataset_field("ship-date", field_type="DIMENSION", data_type=data_type)

        settings = comparison(chart.update.replace_field("order-date", ship_date))["settings"]

        assert settings["dateField"] == {"guid": "ship-date", "datasetId": "dataset-a"}

    @pytest.mark.parametrize(
        ("replacement", "message"),
        [
            (dataset_field("region", field_type="DIMENSION", data_type="string"), "string DIMENSION"),
            (dataset_field("plan", field_type="MEASURE", data_type="float"), "float MEASURE"),
            (dataset_field("last-order", field_type="MEASURE", data_type="date"), "date MEASURE"),
            (
                dataset_field("ship-date", field_type="DIMENSION", data_type="date", dataset_id="dataset-b"),
                r"dataset 'dataset-b'.*\['dataset-a'\]",
            ),
        ],
    )
    def test_replace_field_rejects_an_invalid_date_field(self, replacement: DatasetField, message: str) -> None:
        chart = previous_period_indicator()

        with pytest.raises(DataLensValidationError, match=f"dateField.*{message}"):
            comparison(chart.update.replace_field("order-date", replacement))

    def test_replace_field_rejects_a_chain_ending_in_a_non_date_field(self) -> None:
        chart = previous_period_indicator()
        ship_date = dataset_field("ship-date", field_type="DIMENSION", data_type="date")
        region = dataset_field("region", field_type="DIMENSION", data_type="string")

        with pytest.raises(DataLensValidationError, match=r"dateField.*string DIMENSION"):
            comparison(chart.update.replace_field("order-date", ship_date).replace_field("ship-date", region))

    def test_replace_field_accepts_a_field_of_the_dataset_that_replaces_the_current_one(self) -> None:
        chart = previous_period_indicator()
        ship_date = dataset_field("ship-date", field_type="DIMENSION", data_type="date", dataset_id="dataset-b")

        update = chart.update.replace_field("order-date", ship_date).replace_dataset(old="dataset-a", new="dataset-b")

        assert comparison(update)["settings"]["dateField"] == {"guid": "ship-date", "datasetId": "dataset-b"}

    def test_replace_field_rejects_a_field_of_the_dataset_being_replaced_away(self) -> None:
        chart = previous_period_indicator()
        cast(dict[str, Any], chart.data["sources"])["datasetsIds"] = ["dataset-a", "dataset-c"]
        ship_date = dataset_field("ship-date", field_type="DIMENSION", data_type="date", dataset_id="dataset-d")

        update = chart.update.replace_field("order-date", ship_date).replace_dataset(old="dataset-a", new="dataset-b")

        with pytest.raises(
            DataLensValidationError, match=r"dateField.*dataset 'dataset-d'.*\['dataset-b', 'dataset-c'\]"
        ):
            comparison(update)

    def test_change_aggregation_is_rejected_for_the_date_field(self) -> None:
        chart = previous_period_indicator()
        cast(dict[str, Any], chart.data["sources"])["filters"] = [typed_date_filter()]

        update = chart.update.change_aggregation(
            chart.fields.by_guid("order-date"),
            aggregation="countunique",
            name="Order dates",
        )

        with pytest.raises(DataLensValidationError, match=r"dateField.*MEASURE"):
            comparison(update)

    def test_replace_field_does_not_check_a_replacement_of_unknown_type(self) -> None:
        chart = previous_period_indicator()
        mystery = DatasetField(guid="mystery", title="Mystery", name="mystery", calc_mode="direct")

        settings = comparison(chart.update.replace_field("order-date", mystery))["settings"]

        assert settings["dateField"] == {"guid": "mystery", "datasetId": "dataset-a"}

    def test_delete_field_is_rejected_for_the_date_field(self) -> None:
        chart = previous_period_indicator()

        with pytest.raises(DataLensValidationError, match=r"order-date.*metricComparison.*dateField"):
            comparison(chart.update.delete_field("order-date"))

    def test_chart_fields_list_the_date_field(self) -> None:
        chart = previous_period_indicator()

        assert chart.fields.by_guid("order-date").dataset_id == "dataset-a"

    def test_chart_fields_prefer_a_fuller_snapshot_of_the_date_field(self) -> None:
        chart = previous_period_indicator()
        cast(dict[str, Any], chart.data["sources"])["filters"] = [typed_date_filter()]

        field = chart.fields.by_guid("order-date")

        assert (field.type, field.data_type, field.title) == ("DIMENSION", "date", "Order date")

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
