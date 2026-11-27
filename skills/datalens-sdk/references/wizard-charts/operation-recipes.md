# Wizard Chart Operation Recipes

Use these recipes with the installed public `datalens_sdk`. They complement the
signature catalog in [common operations](common-operations.md) and the
chart-specific applicability tables.

Examples assume `client` is configured. Replace IDs, field titles, formulas,
and locations with values from the user's DataLens installation.

## Contents

- [Resolve fields safely on update](#resolve-fields-safely-on-update)
- [Filter and sort](#filter-and-sort)
- [Create and mutate chart-local fields](#create-and-mutate-chart-local-fields)
- [Configure encodings, axes, and formatting](#configure-encodings-axes-and-formatting)
- [Configure table items](#configure-table-items)
- [Apply structural updates](#apply-structural-updates)
- [Build combined charts and geolayers](#build-combined-charts-and-geolayers)

## Resolve Fields Safely on Update

Re-fetch a chart before updating it. `chart.fields` contains fields currently
referenced by visualization and layer slots, sort lists, filters, and source hierarchy
members. Fetch its dataset and use a `DatasetField` when adding a field that is
not yet referenced. For each GUID, the proxy keeps the first encountered
snapshot and fills missing properties from its chart-local definition. Its
`.raw` exposes that enriched snapshot. Numeric formatting, date formats, and
title overrides may differ between occurrences; reading `.fields` leaves them
unchanged. Use the GUID when occurrences have different title overrides,
because name lookup uses only the selected snapshot's title and name.

```python
chart = client.get.wizard_chart(by_id="chart-id")

placed_revenue = chart.fields.by_guid("revenue-guid")
dataset = client.get.dataset(by_id=chart.dataset_ids[0])
new_profit = dataset.fields.by_name("Profit")

chart = chart.update.y([placed_revenue, new_profit]).mode("save").execute()
```

Placeholder setters replace the complete field list. Include fields that must
remain, and pass `[]` only when intentionally clearing an optional slot.
Setters copy the supplied snapshot's supported presentation properties. For example,
`chart.update.labels([chart.fields.by_guid(guid)])` can copy the representative
value-slot formatting over the existing label formatting. Reading `.fields`
itself preserves every placement's formatting.
The public typed API lists active fields through `chart.fields` but does not
report which slot each field occupies. This example assumes Revenue is
the complete current `y` list; if the current layout is unknown, ask the user
instead of guessing.

`measures()` is update-only for indicator, pie, donut, funnel, and treemap;
their typed create builders use `y()` instead. Pivot table uses `measures()`
on both create and update.

```python
indicator = client.get.wizard_chart(by_id="indicator-id")
dataset = client.get.dataset(by_id=indicator.dataset_ids[0])
replacement = dataset.fields.by_name("Net Revenue")

indicator = indicator.update.measures([replacement]).mode("publish").execute()
```

## Filter and Sort

Use `add_sort()` when direction matters. Values passed to `add_filter()` are
strings, including numeric comparisons.

```python
import datalens_sdk as dl

dataset = client.get.dataset(by_id="dataset-id")
date = dataset.fields.by_name("Order Date")
region = dataset.fields.by_name("Region")
revenue = dataset.fields.by_name("Revenue")

chart = (
    client.create.wizard_chart.line(
        name="Filtered revenue",
        location=dl.EntryLocation.path("/Charts"),
    )
    .dataset(dataset)
    .x([date])
    .y([revenue])
    .add_filter(region, operation="IN", values=["East", "West"])
    .add_relative_date_filter(date, start_offset="-30d", end_offset="+0d")
    .add_sort(date, direction="asc")
    .build()
)
```

Use `add_date_filter()` for an absolute interval. Delete an existing filter by
the field it references before adding its replacement.

```python
chart = client.get.wizard_chart(by_id=chart.id)

chart = (
    chart.update.delete_filter(date)
    .add_date_filter(
        date,
        start="2026-01-01",
        end="2026-01-31",
        inclusive_end=True,
    )
    .mode("publish")
    .execute()
)
```

Create-side `sort()` replaces the entire sort-field list and does not accept
directions. It is unavailable on update.

```python
builder = (
    client.create.wizard_chart.column(
        name="Revenue by date",
        location=dl.EntryLocation.path("/Charts"),
    )
    .dataset(dataset)
    .x([date])
    .y([revenue])
    .sort([date])
)
chart = builder.build()
```

## Create and Mutate Chart-Local Fields

Create every Wizard-owned field as an immutable, GUID-bearing handle before
building the chain. Pass the handle to its matching `add_*` method, then reuse
the same object anywhere a field reference is accepted.

```python
import datalens_sdk as dl

dataset = client.get.dataset(by_id="dataset-id")
country = dataset.fields.by_name("Country")
city = dataset.fields.by_name("City")
customer = dataset.fields.by_name("Customer")

revenue_per_order = dl.WizardLocalField.measure(
    guid="customer-revenue-per-order",
    title="Revenue per order",
    formula="SUM([Revenue]) / SUM([Orders])",
    cast="float",
)
unique_customers = dl.WizardAggregatedMeasure(
    guid="customer-unique-customers",
    field=customer,
    aggregation="countunique",
    title="Unique customers",
)
geo_hierarchy = dl.WizardHierarchy(
    guid="customer-country-city",
    title="Country → City",
    fields=[country, city],
)

chart = (
    client.create.wizard_chart.flat_table(
        name="Customer geography",
        location=dl.EntryLocation.path("/Charts"),
    )
    .dataset(dataset)
    .add_local_field(revenue_per_order)
    .add_aggregated_measure(unique_customers)
    .add_hierarchy(geo_hierarchy)
    .columns([geo_hierarchy, revenue_per_order, unique_customers])
    .build()
)
```

Remembered handles remain valid after re-fetch because they resolve by GUID;
`FieldsProxy` still returns `DatasetField` snapshots rather than reconstructing
handles. If a process does not have the original handle, use a known exact GUID
with `chart.fields.by_guid(...)`, never a title lookup. `replace_formula()`
preserves field identity. `change_aggregation()` takes the fetched
`DatasetField`, creates a replacement local measure, and rewrites active
references to it.

```python
chart = client.get.wizard_chart(by_id=chart.id)
customers = chart.fields.by_guid(unique_customers.guid)

chart = (
    chart.update.replace_formula(revenue_per_order, formula="SUM([Net Revenue]) / SUM([Orders])")
    .change_aggregation(
        customers,
        aggregation="count",
        name="Customer rows",
    )
    .mode("publish")
    .execute()
)
```

## Configure Encodings, Axes, and Formatting

Use measure-name encodings when one slot contains several measures. Map
measure fields to explicit colors or line shapes.

```python
import datalens_sdk as dl

dataset = client.get.dataset(by_id="dataset-id")
date = dataset.fields.by_name("Order Date")
revenue = dataset.fields.by_name("Revenue")
profit = dataset.fields.by_name("Profit")

chart = (
    client.create.wizard_chart.line(
        name="Revenue and profit",
        location=dl.EntryLocation.path("/Charts"),
    )
    .dataset(dataset)
    .x([date])
    .y([revenue, profit])
    .color_by_measure_name(
        colors_map={revenue: "#4DA2F1", profit: "#FF3D64"},
    )
    .shape_by_measure_name(
        shapes_map={revenue: "Solid", profit: "Dash"},
    )
    .axis_visibility("y", mode="show")
    .axis_scale("y", scale="linear", mode="manual", min="0")
    .grid("y", enabled=True, step=10_000)
    .hide_labels("x", enabled=False)
    .navigator(mode="show")
    .legend(mode="show")
    .tooltip_sum(enabled=False)
    .tooltip(mode="show")
    .measure_format(
        revenue,
        format="number",
        precision=0,
        unit="m",
        prefix="$",
        show_rank_delimiter=True,
    )
    .build()
)
```

`measure_format()` targets a GUID across its presentation placements and merges
only the supplied keys into each placement's original formatting. A precision
patch preserves distinct numeric formats, label modes, and other untouched
keys. Filter and sort references do not acquire presentation formatting.

Use `palette()` after binding color to a dimension when a categorical palette
is desired.

```python
region = dataset.fields.by_name("Region")

chart = (
    client.create.wizard_chart.column(
        name="Revenue by region",
        location=dl.EntryLocation.path("/Charts"),
    )
    .dataset(dataset)
    .x([region])
    .y([revenue])
    .color_by_dimension(region)
    .palette(id="datalens-classic-20")
    .build()
)
```

## Configure Table Items

Place a field in `columns()` or pivot `measures()` before applying item-level table
settings to it. Each `column_bars()` call configures one placed field.

```python
import datalens_sdk as dl

dataset = client.get.dataset(by_id="dataset-id")
country = dataset.fields.by_name("Country")
revenue = dataset.fields.by_name("Revenue")
profit = dataset.fields.by_name("Profit")
margin = dataset.fields.by_name("Margin")
growth = dataset.fields.by_name("Growth")

chart = (
    client.create.wizard_chart.flat_table(
        name="Country performance",
        location=dl.EntryLocation.path("/Charts"),
    )
    .dataset(dataset)
    .columns([country, revenue, profit, margin, growth])
    .column_title(revenue, title="Revenue, USD")
    .column_background(
        growth,
        mode="3-point",
        palette="red-orange-green",
        thresholds=(-0.1, 0.0, 0.2),
    )
    .column_bars(
        revenue,
        color_type="one-color",
        color="#4DA2F1",
    )
    .column_bars(
        profit,
        color_type="two-color",
        color_positive="#3DA67A",
        color_negative="#FF3D64",
    )
    .column_bars(
        margin,
        color_type="gradient",
        gradient_palette="red-orange-green",
        gradient_type="3-point",
        reversed=False,
    )
    .freeze_columns(count=1)
    .pagination(enabled=True, limit=50)
    .table_size(size="m")
    .build()
)
```

Do not mix arguments from different `color_type` modes:

- `"one-color"` uses `color`, `palette`, or `color_index`;
- `"two-color"` uses positive and negative color arguments;
- `"gradient"` requires `gradient_palette`, with a compatible
  `gradient_type`.

## Apply Structural Updates

Structural operations use the loaded chart as their source of truth.
`replace_field()` and `delete_field()` update every active reference to the
target field, not only one slot.

```python
chart = client.get.wizard_chart(by_id="chart-id")
dataset = client.get.dataset(by_id=chart.dataset_ids[0])

old_date = chart.fields.by_guid("order-date-guid")
new_date = dataset.fields.by_name("Order Month")
obsolete_profit = chart.fields.by_guid("outdated-profit-guid")

chart = chart.update.replace_field(old_date, new_date).delete_field(obsolete_profit).mode("save").execute()
```

Visualization changes are limited to `line ↔ column` and `line ↔ bar`.
The SDK maps retained slots, including the axis swap between line and
bar. Re-fetch and inspect the result before publishing.

```python
chart = client.get.wizard_chart(by_id="line-chart-id")
chart = chart.update.change_visualization_to(visualization_id="bar").mode("save").execute()
chart = client.get.wizard_chart(by_id=chart.id)
```

`replace_dataset()` rewrites dataset IDs in existing chart references. It does
not translate field GUIDs. Verify that the target dataset contains every
source-dataset field GUID used by the chart. Intersect with the source dataset
schema so chart-local field GUIDs are not mistaken for dataset fields.

```python
chart = client.get.wizard_chart(by_id="chart-id")
old_dataset_id = chart.dataset_ids[0]
new_dataset_id = "compatible-dataset-id"

target_dataset = client.get.dataset(by_id=new_dataset_id)
source_dataset = client.get.dataset(by_id=old_dataset_id)
target_guids = {field.guid for field in target_dataset.fields}
source_guids = {field.guid for field in source_dataset.fields}
required_guids = {field.guid for field in chart.fields if field.guid in source_guids}
missing_guids = required_guids - target_guids
if missing_guids:
    raise ValueError(
        f"Target dataset lacks chart field GUIDs: {sorted(missing_guids)}",
    )

chart = chart.update.replace_dataset(old=old_dataset_id, new=new_dataset_id).mode("publish").execute()
```

### Switching between pie and donut

The SDK rejects `pie → donut` and `donut → pie` locally with
`DataLensConfigurationError`. An in-place server update that preserves the chart
ID, compatible settings, and dashboard references is unverified. Raw snapshot
replacement is also unverified for this change of visualization.

If a new chart ID is acceptable, create the target type with the
[pie](chart-pie.md) or [donut](chart-donut.md) builder. Reapply the fields and
compatible settings. The new chart has its own ID. Existing links still open
the original chart.

For a dashboard you control, use
`dashboard.update.replace_chart(item_id=..., chart=new_chart, widget_tab_id=...)`
and choose save or publish mode before execution. This changes the chart ID for
the selected widget tab. Supply the tab ID for a widget with multiple chart
tabs. Verify the widget's parameters and selectors against the replacement
before publishing. See [dashboard updates](../dashboards.md#updating-an-existing-dashboard).

## Build Combined Charts and Geolayers

Combined layers are defined only during creation. An update can change the
shared `x` field and chart-wide settings, but it cannot add, remove, or
reconfigure layers.

```python
import datalens_sdk as dl

dataset = client.get.dataset(by_id="dataset-id")
date = dataset.fields.by_name("Order Date")
revenue = dataset.fields.by_name("Revenue")
conversion = dataset.fields.by_name("Conversion")

chart = (
    client.create.wizard_chart.combined_chart(
        name="Revenue and conversion",
        location=dl.EntryLocation.path("/Charts"),
    )
    .dataset(dataset)
    .x([date])
    .add_layer("column", y=revenue, name="Revenue")
    .add_layer("line", y2=conversion, name="Conversion")
    .build()
)
```

Geolayer datasets, layers, map type, and map center are also create-only. Layer
geometry arguments and supported decorations depend on the layer type. Use
`GeoLayerFilter` when a condition must affect one layer instead of the whole
chart.

```python
point = dataset.fields.by_name("Coordinates")
polygon = dataset.fields.by_name("Boundary")
route = dataset.fields.by_name("Route")
weight = dataset.fields.by_name("Revenue")
category = dataset.fields.by_name("Category")
point_number = dataset.fields.by_name("Point Number")

chart = (
    client.create.wizard_chart.geolayer(
        name="Geographic layers",
        location=dl.EntryLocation.path("/Charts"),
    )
    .dataset(dataset)
    .add_layer(
        "geopoint",
        geopoint=point,
        size=weight,
        color=weight,
        color_mode="3-point",
        color_palette="orange-gray-blue",
        color_reversed=False,
        filters=[
            dl.GeoLayerFilter(
                field=category,
                operation="IN",
                values=["Priority"],
            ),
        ],
        tooltips=[category, weight],
        labels=[category],
    )
    .add_layer("geopoint-with-cluster", geopoint=point, size=weight)
    .add_layer(
        "heatmap",
        geopoint=point,
        color=weight,
        color_mode="2-point",
        color_palette="orange-yellow",
    )
    .add_layer("geopolygon", polygon=polygon, color=weight)
    .add_layer(
        "polyline",
        polyline=route,
        grouping=category,
        color=weight,
        sort_by=point_number,
    )
    .map_center(lat=55.75, lon=37.62, zoom=8)
    .build()
)
```

Use `add_dataset()` for fields owned by another dataset. Passing the same
dataset to `add_layer(dataset=...)` binds that layer's field resolution to it.

```python
primary = client.get.dataset(by_id="primary-dataset-id")
secondary = client.get.dataset(by_id="secondary-dataset-id")
secondary_point = secondary.fields.by_name("Coordinates")

chart = (
    client.create.wizard_chart.geolayer(
        name="Multiple geo datasets",
        location=dl.EntryLocation.path("/Charts"),
    )
    .dataset(primary)
    .add_dataset(secondary)
    .add_layer(
        "geopoint",
        geopoint=secondary_point,
        dataset=secondary,
        name="Secondary points",
    )
    .build()
)
```

Do not confuse a geographic heatmap layer with a table heatmap:

- geographic density: `geolayer().add_layer("heatmap", geopoint=...)`;
- value matrix: `pivot_table()` plus `column_background(...)`.
