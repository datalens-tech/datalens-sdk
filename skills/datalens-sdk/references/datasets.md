# Datasets

Read this when creating a dataset from sources or editing its fields, calculations, parameters, joins, filters, RLS, or settings with the update DSL.

## Create from sources

```python
src = (
    client.create.source(using=conn)
    .ch_table(alias="sales", db_name="samples", table_name="MS_SalesFacts")
    .build(strict=True)
)

ds = client.create.dataset(name="Sales", location=wb).sources([src]).description("Sales facts").build()

ds = client.get.dataset(by_id=ds.id)  # MANDATORY before any field operation
```

**The re-`get` is not optional.** The create response omits field snapshots, so `ds.fields.by_name(...)` on the create result raises "field not found" for every field. Always re-fetch first.

`DatasetCreate` also accepts nearly the whole update DSL below (`add_field`, `add_calculation`, `add_parameter`, `add_default_filter`, `add_rls`, `update_setting`, ...) so a dataset can be born fully configured in one `.build()`. One signature differs: creation-time `add_relation` additionally requires `left_source=` / `right_source=` (a `Source` or its id), because before the first validation there are no field snapshots to infer the join sides from.

## The read model

After the re-`get`:

```python
ds.fields  # FieldsProxy — a sequence of DatasetField
ds.fields.by_name("Sales")  # matches title or name; raises DataLensValidationError
#   with "Did you mean ...?" hints on a miss
ds.fields.by_guid(guid)  # exact guid; raises on a miss

ds.find_field("Sales")  # forgiving twin: guid first, then title/name; returns None on a miss
ds.find_fields(grep="amount", kind="MEASURE", hidden=False)  # filtered list[DatasetField]

ds.parameters  # FieldsProxy of parameter fields only (calc_mode == "parameter")
ds.sources  # SourcesProxy; ds.sources.by_alias("sales") matches title or id
```

`find_field` / `find_fields` live on the **`Dataset`**, not on `FieldsProxy`. `find_fields` filters: `grep=` (case-insensitive regex on title), `calc_mode=` (`"direct"` / `"formula"` / `"parameter"`), `kind=` (`"DIMENSION"` / `"MEASURE"`), `hidden=`, `only_with_description=`.

A `DatasetField` is a frozen dataclass: `guid`, `title`, `name`, `calc_mode`, `data_type`, `type`, `aggregation`, `cast`, `source` (backing column), `avatar_id`, `formula`, `description`, `hidden`, plus the raw payload in `.raw`.

`Source` is a slotted dataclass with public attributes `id`, `source_type`,
`title`, `connection_id`, `connection_type`, `parameters`, `raw_schema`,
`valid`, and `fields`. It has no `.raw` and no instance `__dict__`; read those
typed attributes directly.

Structural snapshots for id lookups are deliberately mapping-shaped:
`ds.relations`, `ds.default_filters`, `ds.source_avatars`, and `ds.rls2`.
In particular, each `source_avatars` item and the result of
`ds.find_source_avatar(title_or_id)` is a `Mapping[str, object]`, not an object
with `.id`/`.title`; use `avatar.get("id")`, `avatar.get("source_id")`, and
`avatar.get("title")`.

## The update DSL

Typed updates and `client.raw.replace.dataset` follow the
[shared revision lifecycle](core-concepts.md#revision-lifecycle).

For raw replacement, each `.execute()` tries to read the target by ID and
sends its internal `dataset.revision_id` in the update when available. If the
read returns HTTP 403, the SDK tries the update without a revision token.
Other read errors, including HTTP 400 with component diagnostics, stop the
replacement. A successful response with component diagnostics is usable only
when it identifies the target and contains a nonempty revision. The write mode (`save` or `publish`) selects
whether to save a draft or publish the new content. The SDK makes one write
attempt. A server response with status 400 and code
`ERR.DS_API.DATASET_REVISION_MISMATCH` raises `BadRequestError` with the code
and the server's `x-request-id` in its context when provided. Inspect the
current target before deciding whether to execute the replacement again.

Read the draft with `client.get.dataset(by_id=..., branch="saved")` or the
publication with `branch="published"`. Dataset branch reads resolve the current
revision pointer, then read that exact `rev_id`, so they can make two requests.
A missing requested pointer raises `DataLensValidationError`.

The authoring examples below explicitly publish their Dataset changes.

`ds.update` is a property returning a fresh `DatasetUpdate`. Methods accumulate changes; **chain as many as you like and finish with a single `.execute()`**, which saves once and returns the new `Dataset`. Field and source actions run through `validateDataset` before the save; an RLS-only update does not call it:

```python
ds = (
    ds.update.change_field_aggregation(field=ds.fields.by_name("Sales"), to="sum")
    .add_calculation(
        name="Margin",
        formula="SUM([Profit]) / SUM([Sales])",
        kind="MEASURE",
        cast="float",
    )
    .hide_field(field="OrderID")
    .mode("publish")
    .execute()
)
```

Field actions accept a `DatasetField` object or a string (guid, title, name, or source column). Prefer the `DatasetField` — in multi-source datasets a bare string that matches fields on several avatars is ambiguous. RLS methods require a `DatasetField` or an exact field GUID; resolve a name with `ds.fields.by_name(...)`. Formulas reference other fields by `[Title]`.

For expression syntax, calculation levels, functions, diagnostics, and the
choice between reusable Dataset formulas and chart-local Wizard formulas, read
[the formula index](formulas/_index.md). A successful `.execute()` persists
formula text; it does not prove semantic validity at render time.

### Fields, calculations, parameters

```python
u = ds.update
u.add_field(
    title="Shop", source="ShopName", kind="DIMENSION", cast="string", avatar_id=src_b.id
)  # direct field from a source column;
# avatar_id disambiguates multi-source datasets
u.add_calculation(
    name="AOV", formula="SUM([Sales]) / COUNTD([OrderID])", kind="MEASURE", aggregation="none", cast="float"
)
u.add_parameter(name="Threshold", type="integer", default=100)

u.change_field_type(field="AOV", to="float")
u.change_field_aggregation(field="Sales", to="sum")  # "none" flips the field back to a dimension
u.change_field_description(field="AOV", to="Average order value")
u.update_field(field="AOV", title="Avg order value", hidden=False)  # general-purpose editor
u.update_field_format(
    field="AOV", format_="number", precision=2, unit="auto", prefix="$", show_rank_delimiter=True
)  # note: format_ with underscore
u.update_calculation(field="AOV", formula="AVG([Sales])", kind="MEASURE")
u.update_parameter(field="Threshold", default=200)
u.clone_field(field="AOV", new_title="AOV copy")
u.hide_field(field="AOV copy")
u.show_field(field="AOV copy")
u.delete_field(field="AOV copy")
ds = u.mode("publish").execute()
```

For how a Dataset parameter reaches Wizard widgets through widget params,
dashboard global params, manual selectors, URL state, or action filtering,
read [parameters.md](parameters.md). The exact Dataset parameter `name`, not a
display title, is the receiving key.

Cache invalidation has a separate formula-bearing surface:
`update_cache_invalidation_source(source=CacheInvalidationSource(...))` on
both Dataset create and update builders. Its
`CacheInvalidationFormula(formula=..., guid_formula=...)` pair controls cache
freshness and does not create a reusable Dataset field. Use it only for cache
invalidation workflows; see
[formula SDK surfaces](formulas/sdk-surfaces.md#direct-authoring).

Value vocabularies (all plain string literals):

| Parameter | Allowed values |
|---|---|
| `kind` (`FieldKind`) | `"DIMENSION"`, `"MEASURE"` |
| `aggregation` (`Aggregation`) | `"none"`, `"sum"`, `"avg"`, `"min"`, `"max"`, `"count"`, `"countunique"` |
| `cast` / `to` (`DataType`) | `"string"`, `"integer"`, `"float"`, `"date"`, `"datetime"`, `"genericdatetime"`, `"boolean"`, `"geopoint"`, `"geopolygon"`, ... |
| parameter `type` (`ParameterDataType`) | `"string"`, `"integer"`, `"float"`, `"date"`, `"datetime"`, `"boolean"` |
| `format_` / `unit` | `"number"` or `"percent"` / `"auto"`, `"k"`, `"m"`, `"b"`, `"t"` |

### Joins (relations)

```python
from datalens_sdk import JoinCondition

ds = (
    ds.update.add_relation(
        type="left",  # "inner" | "left" | "right" | "full"
        conditions=[JoinCondition(left="ShopID", right="ShopID", operator="eq")],
        drop_duplicates=False,
    )
    .mode("publish")
    .execute()
)
```

`JoinCondition(left, right, operator="eq")` takes **source column names** for each side; operators: `"eq"`, `"ne"`, `"gt"`, `"gte"`, `"lt"`, `"lte"`. On the update path the avatars are inferred from the first condition's columns; on the create path pass `left_source=` / `right_source=` explicitly (see the full example below). Edit an existing join with `update_relation(relation_id=..., type=..., conditions=..., drop_duplicates=...)` or remove it with `delete_relation(relation_id=...)` — ids come from `ds.relations`.

### Default filters

```python
u = ds.update
u.add_default_filter(field="Shop", operator="EQ", values=["Epsilon"])
u.update_default_filter(filter_id=fid, operator="IN", values=["Epsilon", "Delta"])  # fid from ds.default_filters
u.delete_default_filter(filter_id=fid)
ds = u.mode("publish").execute()
```

Filter operators (`WhereOperation`) are uppercase: `"EQ"`, `"NE"`, `"GT"`, `"GTE"`, `"LT"`, `"LTE"`, `"IN"`, `"NIN"`, `"BETWEEN"`, `"CONTAINS"`, `"ICONTAINS"`, `"STARTSWITH"`, `"ISNULL"`, `"ISNOTNULL"`, ...

### Row-level security (RLS2)

Use `ds.rls2` to inspect saved rules. Every RLS `field=` accepts a
`DatasetField` or a string. Strings resolve by exact GUID first, then name/title,
then source column. Unknown or ambiguous references raise `DataLensValidationError`
before saving. References are checked against the schema being saved, including
the result of `validateDataset`, so fields added in the same create/update builder
can be referenced by their new title or GUID. Use a `DatasetField` or GUID to keep
a reference stable across a rename; a `DatasetField` from another dataset is rejected.

- `add_rls(...)` appends a rule.
- `update_rls(...)` replaces all rules for the same field, `subject_type`, and
  `subject_id` with the supplied rule, including earlier additions in the builder.
  Other subjects and fields are preserved. If there is no matching subject rule,
  it adds one. `subject_name` and `pattern_type` are not part of subject identity;
  changing a pattern removes the old patterns too. A matching saved subject with
  a missing or unresolved type raises an error instead of guessing its identity.
- `delete_rls(field=...)` removes all rules for that field, including additions
  already queued in the same builder. Other fields retain their rules.
- `clear_rls()` removes all dataset RLS rules, including additions already
  queued in the builder. It preserves other dataset changes.
- Additions after a deletion or clear become the new rules. Repeated deletions
  and clears are allowed. For RLS, `DatasetCreate` supports only `add_rls`.

To replace one subject's rules, use
`ds = ds.update.update_rls(field="Shop", subject_id=user_id, allowed_value="Delta").mode("publish").execute()`.
Use `add_rls` for each additional allowed value after that replacement.

`update.rls2_changes` is an immutable tuple of typed operations from
`datalens_sdk.domain.dataset_rls`, in call order (`RLSAdd`, `RLSUpdate`,
`RLSDelete`, `RLSClear`). It contains the complete change, including deletions
and clears; a clear discards the earlier operations and remains explicit in
the tuple. `to_spec().rls2_changes` takes the same immutable snapshot.

To replace all rules, clear and add the desired rules in **one builder with
one `.execute()`**:

```python
shop = ds.fields.by_name("Shop")
ds = (
    ds.update.clear_rls()
    .add_rls(field=shop, subject_id=user_id, allowed_value="Epsilon")
    .add_rls(field=shop, subject_id=user_id, allowed_value="Delta")
    .mode("publish")
    .execute()
)
```

To replace only one field's rules and preserve all other fields:

```python
shop = ds.fields.by_name("Shop")
ds = (
    ds.update.delete_rls(field=shop)
    .add_rls(field=shop, subject_id=user_id, allowed_value="Delta")
    .mode("publish")
    .execute()
)
```

To remove every rule without adding replacements, use
`ds = ds.update.clear_rls().mode("publish").execute()`. These sequences make one save; do not
save the clear or deletion separately before adding replacement rules.
`subject_type` accepts `"user"` (default), `"group"`, `"all"`, or `"userid"`.
An RLS-only save has no preliminary `validateDataset` call and does not promise
validation of subject existence or rule semantics. Re-fetch with
`ds = client.get.dataset(by_id=ds.id)` and inspect `ds.rls2` to verify persistence.

### Sources, settings, connection

```python
u = ds.update
u.add_source(source=extra_src)  # registers the source; creates no avatar
u.update_source(
    source_id=src.id,
    title="facts-v2",
    parameters={**src.parameters, "db_name": "samples", "table_name": "FactsV2"},
)
u.delete_source(source_id=extra_src.id)
avatar = ds.find_source_avatar(src.id)  # Mapping[str, object] | None
avatar_id = avatar.get("id") if avatar is not None else None
if not isinstance(avatar_id, str):
    raise LookupError(f"Source avatar for {src.id!r} not found")
u.update_source_avatar(avatar_id=avatar_id, title="Shops")
# Alternative destructive action when explicitly requested:
# u.delete_source_avatar(avatar_id=avatar_id)
u.refresh_source(src.id, force_update_fields=False)  # re-sync fields after schema drift (positional id)
u.replace_connection(old_connection_id=old_id, new_connection_id=new_id)
u.update_setting(name="load_preview_by_default", value=False)
# names: "load_preview_by_default" | "template_enabled" | "data_export_forbidden"
u.name("Sales v2")  # rename inside the same update
u.description("Refreshed")
ds = u.mode("publish").execute()
```

`update_source(*, source_id, title=None, parameters=None)` preserves the
current title or parameters only when that argument is omitted. When changing
source parameters, pass the complete desired mapping—normally a copy of
`src.parameters` with narrow overrides—so connector-specific keys are not
lost. Do not look for `src.raw` or patch a dataset snapshot.

To refresh every registered source, force fields to follow the current
source schemas, and publish the result, use one update batch:

```python
ds = client.get.dataset(by_id=dataset_id)
u = ds.update
for source in ds.sources:
    u.refresh_source(source.id, force_update_fields=True)
ds = u.mode("publish").execute()
ds = client.get.dataset(by_id=dataset_id)
```

`ds.enrich_via_refresh(force_update_fields=True)` performs a draft-only refresh
using the default `save`. Read that result with `branch="saved"` when preparing
changes without publishing them.

### Typed source-schema migration

Use this sequence for a connection/table migration; keep each mutation narrow
and re-fetch between phases so the next builder uses current server state:

1. Fetch the dataset, its sources, source avatars, fields, and outgoing
   relations. Record source ids, full `Source.parameters`, field GUIDs, and
   every dependent chart before mutating.
2. If the connection changes, call
   `replace_connection(old_connection_id=..., new_connection_id=...).mode("publish").execute()`
   and re-fetch.
3. Resolve the current `Source` from `ds.sources`, merge the desired table or
   query keys into `source.parameters`, and call
   `update_source(source_id=..., title=..., parameters=...).mode("publish").execute()`. Re-fetch.
4. Queue `refresh_source(source.id, force_update_fields=True)` for every
   current source in one `ds.update` builder and finish with
   `.mode("publish").execute()`. Re-fetch and inspect `source.valid`,
   `source.raw_schema`, `ds.fields`, and source-avatar mappings.
5. Apply only confirmed field/formula changes with the typed dataset update
   DSL and `.mode("publish").execute()`. Then update each dependent chart with
   its typed update builder, preserving chart and dataset ids.
6. Re-fetch the dataset and every dependent chart and verify connection ids,
   source parameters/schema, field GUIDs/formulas, chart references, and saved
   versus published state where applicable.

Schema similarity is not permission to invent semantics. Do not guess renamed
column mappings, formulas, aggregations, field kinds, or derived values from
spelling or sample names. If old fields lack an exact source match and the
task/data contract does not define their replacements, stop before that
mutation and ask the user for the mapping. Likewise, add newly discovered
columns as direct fields only when their source identity and intended kind are
known; do not synthesize fields such as month/year ids without an explicit
definition.

## Complete example: two-table join

```python
conn = client.get.connection(by_id=connection_id)

factory = client.create.source(using=conn)
facts = factory.ch_table(alias="facts", db_name="samples", table_name="MS_SalesFacts").build(strict=True)
shops = factory.ch_table(alias="shops", db_name="samples", table_name="MS_Shops").build(strict=True)

from datalens_sdk import JoinCondition

ds = (
    client.create.dataset(name="Sales by shop", location=wb)
    .sources([facts, shops])
    .add_relation(
        type="left",
        conditions=[JoinCondition(left="ShopID", right="ShopID")],
        left_source=facts,
        right_source=shops,
    )
    .build()
)

ds = client.get.dataset(by_id=ds.id)  # re-get before field ops
ds = (
    ds.update.change_field_aggregation(field=ds.fields.by_name("Sales"), to="sum")
    .add_calculation(name="Sales per shop", formula="SUM([Sales])", kind="MEASURE", cast="float")
    .mode("publish")
    .execute()
)
```

Verify before reporting done (hard rule 4): the returned `ds` reflects the applied actions — check `ds.relations`, `ds.fields.by_name("Sales per shop")`, aggregations.

## Related references

- [dataset-data.md](dataset-data.md) — reading typed rows from an existing dataset
- [core-concepts.md](core-concepts.md) — namespaces, locations, field-reference rules, retries
- [connections.md](connections.md) — building the connection and sources a dataset consumes
- [wizard-charts/_index.md](wizard-charts/_index.md) — putting dataset fields into charts
- [troubleshooting.md](troubleshooting.md) — any `DataLensAPIError`, before retrying anything
