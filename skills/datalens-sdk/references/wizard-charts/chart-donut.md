# Donut Wizard chart

Factory: `client.create.wizard_chart.donut(name=..., location=...)`
`chart.visualization_id`: `donut`

`Field` below means `DatasetField`, `WizardLocalField`, `WizardAggregatedMeasure`, `WizardHierarchy`, or an exact string reference. Prefer identity objects: save Dataset fields from the dataset schema and reuse GUID-bearing Wizard handles. After fetching a chart, resolve direct snapshots by exact GUID with `chart.fields.by_guid(...)`, never by title.

## Placeholders

| Public setter | Field group | Role | Required | Capacity |
| --- | --- | --- | --- | --- |
| `x()` | `dimensions` | slice category | no | 1 |
| semantic color API | `colors` | slice color | no | 1 |
| `y()` | `measures` | slice size | yes | 1 |

## Fluent operations

`C` = create, `U` = update, `CU` = both.

| Operation | Arguments | Surface |
| --- | --- | --- |
| `client.create.wizard_chart.donut()` | `name: str`, `location: EntryLocation` | C |
| `dataset()` | `dataset: Dataset` | C |
| `x()` | `fields: Sequence[Field]` | CU |
| `y()` | `fields: Sequence[Field]` | CU |
| `measures()` | `fields: Sequence[Field]` | U |
| `add_aggregated_measure()` | `field: WizardAggregatedMeasure` | CU |
| `add_local_field()` | `field: WizardLocalField` | CU |
| `add_filter()` | `field: Field, *, operation: FilterOperation, values: Sequence[str] = ()` | CU |
| `add_date_filter()` | `field: Field, *, start: str, end: str, inclusive_end: bool = True` | CU |
| `add_relative_date_filter()` | `field: Field, *, start_offset: str, end_offset: str` | CU |
| `add_sort()` | `field: Field, *, direction: Literal['asc', 'desc'] = 'asc'` | CU |
| `sort()` | `fields: Sequence[Field]` | C |
| `chart_title()` | `*, text: str = '', mode: Literal['show', 'hide'] = 'show'` | CU |
| `description()` | `text: str` | CU |
| `legend()` | `*, mode: Literal['show', 'hide']` | CU |
| `tooltip()` | `*, mode: Literal['show', 'hide']` | CU |
| `labels()` | `fields: Sequence[Field]` | CU |
| `label_mode()` | `*, mode: Literal['absolute', 'percent']` | CU |
| `totals()` | `*, enabled: bool` | CU |
| `palette()` | `*, id: PaletteId \| str` | CU |
| `color_by_dimension()` | `field: Field` | CU |
| `measure_format()` | `field: Field, *, format: Literal['number', 'percent'] \| None = None, precision: int \| None = None, unit: Literal['auto', 'k', 'm', 'b', 't'] \| None = None, prefix: str \| None = None, postfix: str \| None = None, show_rank_delimiter: bool \| None = None` | CU |
| `replace_formula()` | `field: Field, *, formula: str` | U |
| `change_aggregation()` | `field: DatasetField, *, aggregation: Literal['sum', 'avg', 'min', 'max', 'count', 'countunique'], name: str, guid: str \| None = None` | U |
| `replace_field()` | `old: Field, new: Field` | U |
| `delete_field()` | `field: Field` | U |
| `delete_filter()` | `field: Field` | U |
| `replace_dataset()` | `*, old: str, new: str` | U |
| `build()` | none | C |
| `mode()` | `value: EntryUpdateMode` | U |
| `execute()` | none | U |

## Canonical create

Assume `client` is a configured SDK client and `dataset` is fetched.

```python
from datalens_sdk import EntryLocation

category = dataset.fields.by_name("Country")
value = dataset.fields.by_name("Revenue")

chart = (
    client.create.wizard_chart.donut(
        name="Donut",
        location=EntryLocation.path("/Charts"),
    )
    .dataset(dataset)
    .y([value])
    .color_by_dimension(category)
    .labels([value])
    .label_mode(mode="percent")
    .totals(enabled=True)
    .palette(id="datalens-neo-20")
    .build()
)
```

## Update

Create and update responses can be minimal. Re-fetch before any state-dependent follow-up. Pass new or unplaced fields as `DatasetField` objects.

```python
chart = client.get.wizard_chart(by_id=chart.id)
profit = dataset.fields.by_name("Profit")
chart = chart.update.measures([profit]).measure_format(profit, format="number").mode("publish").execute()
```

## Constraints and gotchas

- `x` sets the dimension field; `y` sets the required measure field.
- When creating a donut with totals, use one binding for a shared category.
  The SDK keeps the category in Colors if the same field is supplied for both
  Dimensions and Colors. Distinct fields stay in their respective slots.
- Both dimensions and measures have capacity 1.
- When the same field defines both slices and colors, use
  `color_by_dimension(category)` alone. If a different field defines color
  groups, use `.x([category]).color_by_dimension(color_group)`.
- Creation uses the default label placement. Calling `labels_position()` on
  an update raises `DataLensConfigurationError` immediately. Use `labels()`
  to select label fields and `label_mode()` to choose absolute or percent values.
- Pass an installation's custom categorical palette ID with
  `.palette(id=custom_palette_id)`. If you omit `color_by_dimension()`, the
  SDK uses the dimension from `x()` as the color source.
- `chart.update.color_by_dimension(field)` keeps a compatible saved palette.
  It keeps manual value colors for the same dataset and field GUID. Choosing
  a different field clears those assignments and warns if any were saved.
- No visualization transition is supported from this visualization.

## Related references

- [Common chart operations](common-operations.md)
- [Chart-type routing and full operation matrix](_index.md)
