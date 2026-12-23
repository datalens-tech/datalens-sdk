# Datasets

Read this to inspect saved fields, sources, joins and RLS rules, or to
create or update a dataset.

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
ds.sources  # SourcesProxy of registered sources
```

`find_field` / `find_fields` live on the **`Dataset`**, not on `FieldsProxy`. `find_fields` filters: `grep=` (case-insensitive regex on title), `calc_mode=` (`"direct"` / `"formula"` / `"parameter"`), `kind=` (`"DIMENSION"` / `"MEASURE"`), `hidden=`, `only_with_description=`.

A `DatasetField` is a frozen dataclass: `guid`, `title`, `name`, `calc_mode`, `data_type`, `type`, `aggregation`, `cast`, `source` (backing column), `avatar_id`, `formula`, `description`, `hidden`, `valid`, plus the raw payload in `.raw`.

`Source` is a slotted dataclass with public attributes `id`, `source_type`,
`title`, `connection_id`, `connection_type`, `parameters`, `raw_schema`,
`valid`, `fields`, `table_name` and `subsql`. It has no `.raw` and no instance `__dict__`; read those
typed attributes directly.

### Trace fields to joins and sources

A source can appear several times in one dataset. `field.source` names a
column. Follow `field.avatar_id` to the exact instance (`SourceAvatar`), then
`avatar.source_id` to its registered `Source`. The two `by_id` lookups raise
`DataLensValidationError` on a missing or duplicate ID.

These views use the loaded dataset without making requests. To list only
direct fields whose instances participate in a join, reuse the collections
throughout the loop. Cache each source lookup for this snapshot only.
Rebuild the collections and cache after reloading the dataset or changing a
source ID.

```python
avatars, joins, rules = ds.avatars, ds.joins, ds.rls_rules
sources_by_id = {}
for field in ds.fields:
    if field.calc_mode != "direct" or field.avatar_id is None:
        continue
    avatar = avatars.by_id(field.avatar_id)
    related = joins.for_avatar(avatar.id)
    if not related or avatar.source_id is None:
        continue
    if avatar.source_id not in sources_by_id:
        sources_by_id[avatar.source_id] = ds.sources.by_id(avatar.source_id)
    source = sources_by_id[avatar.source_id]
    print(field.guid, source.title, len(related), len(rules.get(field.guid, ())))
```

- `field.valid` and `avatar.valid` can be `True`, `False` or `None` (unknown).
  An avatar can also lack a title, source ID or `is_root` flag.
  `source.table_name` and `source.subsql` return the corresponding string
  parameter or `None`. For lists and ranges, inspect `source.parameters`.
- `joins.for_avatar(id)` looks up both sides in one index per collection.
  It preserves response order, includes a self-join once and returns `()`
  for no matches. Check existence separately with `avatars.by_id(id)`.
  To check a specific column, match the avatar on the left or right side
  and inspect the operand on that same side of each condition.
- Each `DatasetJoin` has an `id`. Its `left_avatar_id`, `right_avatar_id`
  and `join_type` may be `None`. `required` defaults to `False`. Use
  `any(join.required for join in joins)` for a dataset-wide check if your
  policy requires one. `ds.get_relations()` fetches dependencies between
  DataLens entries, a separate operation.
- Iterate `join.conditions` for each condition's `operator`, `left` and
  `right`. Check each operand's `calc_mode` before reading `source` for
  `"direct"`, `formula` for `"formula"` or `field_id` for `"result_field"`.

### Read saved RLS rules

Use `ds.rls_rules.get(field.guid, ())` for one field. The read-only mapping
holds tuples of immutable `SavedRLSRule` objects in response order, including
duplicates. Each rule has `field_guid`, `subject_id`, `subject_type`,
`subject_name`, `pattern_type` and `allowed_value`. If `field_guid` is missing
or null, the rule uses the mapping key. A missing subject type is `None`.
Keep it distinct from `"unknown"`, `"notfound"` and `"user"`.
A `"userid"` subject can have an empty ID. The default pattern is `"value"`.

For writes, specify the intended rules explicitly. Never unpack a saved rule
with `**asdict(rule)` into `add_rls`. A saved rule includes a field GUID and
can have a subject type outside the write vocabulary.
`update.rls2_changes` shows queued operations only.

### Compatibility

Each typed view validates its own section when accessed. An omitted or empty
section yields an empty view. A malformed section raises `DataLensValidationError`
when you read that view. Stop synchronization if `ds.rls_rules` raises. Falling
back to an empty policy could overwrite saved rules. You can still inspect
`ds.raw` and export the original response.

Keep working code intact during unrelated edits. Use the existing mappings
for diagnostics or properties without typed access. Only branch on SDK
features when the same script must support several versions.

| Task | Preferred read | Existing access |
|---|---|---|
| Saved rules | `ds.rls_rules` | `ds.rls2` |
| Exact source instance | `ds.avatars.by_id(id)` | `ds.source_avatars`, `ds.find_source_avatar(title_or_id)` |
| Internal joins | `ds.joins` | `ds.relations`, `ds.avatar_relations` |
| Exact source | `ds.sources.by_id(id)` | `ds.sources.by_alias(title_or_id)` |

`find_source_avatar` also matches source IDs and titles. It returns a mapping
or `None`. `by_alias` matches a title or ID. Neither guarantees a unique ID.

## The update DSL

Typed updates and `client.raw.replace.dataset` follow the
[shared revision lifecycle](core-concepts.md#revision-lifecycle).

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

Field actions accept a `DatasetField` object or a string (guid, title, name, or source column). Prefer the `DatasetField` — in multi-source datasets a bare string that matches fields on several avatars is ambiguous. For RLS methods, prefer a `DatasetField` or an exact field GUID. Formulas reference other fields by `[Title]`.

For expression syntax, calculation levels, functions, diagnostics, and the
choice between reusable Dataset formulas and chart-local Wizard formulas, read
[the formula index](formulas/_index.md). A successful `.execute()` persists
formula text; it does not prove semantic validity at render time.

### Fields, calculations, parameters

```python
avatar = ds.avatars.by_id(shop_avatar_id)
u = ds.update
u.add_field(title="Shop", source="ShopName", kind="DIMENSION", cast="string", avatar_id=avatar.id)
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
        conditions=[JoinCondition(left="OrderShopID", right="ShopID", operator="eq")],
        drop_duplicates=False,
    )
    .mode("publish")
    .execute()
)
```

Read saved conditions as `DatasetJoinCondition` objects. For writes,
`JoinCondition(left, right, operator="eq")` takes source column names and
creates direct operands. Operators are `"eq"`, `"ne"`, `"gt"`, `"gte"`,
`"lt"`, `"lte"`.

On create, supply `left_source=` and `right_source=` explicitly. On update,
`ds.update.add_relation` infers each side from the first condition. For each
column string it takes the first field in dataset order whose GUID, name,
title or source column matches. Two `ShopID` columns can resolve to the same
instance. Check all matches on each side before writing. Stop if either
side is missing or ambiguous.

Use `join.id` from `ds.joins` as `relation_id` for `update_relation` or
`delete_relation`. To change only the join type, omit `conditions` in
`ds.update.update_relation(relation_id=join.id, type="inner")`. This preserves
the saved operands and instance IDs. Supplying new conditions resolves the
sides again and raises `DataLensValidationError` on matches across multiple
instances.

### Default filters

```python
u = ds.update
u.add_default_filter(field="Shop", operator="EQ", values=["Epsilon"])
u.update_default_filter(filter_id=fid, operator="IN", values=["Epsilon", "Delta"])  # fid from ds.default_filters
u.delete_default_filter(filter_id=fid)
ds = u.mode("publish").execute()
```

Filter operators (`WhereOperation`) are uppercase: `"EQ"`, `"NE"`, `"GT"`, `"GTE"`, `"LT"`, `"LTE"`, `"IN"`, `"NIN"`, `"BETWEEN"`, `"CONTAINS"`, `"ICONTAINS"`, `"STARTSWITH"`, `"ISNULL"`, `"ISNOTNULL"`, ...

### Row-level security (RLS)

See [Read saved RLS rules](#read-saved-rls-rules). Every RLS `field=` accepts a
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

#### Replace one field's rules

Confirm `dataset_id`, `shop_guid`, `user_id` and approval to replace all rules
for that field. The update sends the entire loaded dataset snapshot. Start
each run from the published revision so unrelated draft changes stay out of
the publication.
This policy ignores display names and rule order but counts duplicates.
It replaces only the selected field's rules, publishes once if they differ,
then reads the published revision to verify the result.

```python
from collections import Counter

ds = client.get.dataset(by_id=dataset_id, branch="published")
shop = ds.fields.by_guid(shop_guid)
values = ("Delta", "Epsilon")
desired = Counter(("user", user_id, "value", value) for value in values)


def saved_policy(dataset):
    return Counter(
        (rule.subject_type, rule.subject_id, rule.pattern_type, rule.allowed_value)
        for rule in dataset.rls_rules.get(shop.guid, ())
    )


if saved_policy(ds) != desired:
    update = ds.update.delete_rls(field=shop)
    for value in values:
        update.add_rls(field=shop, subject_type="user", subject_id=user_id, pattern_type="value", allowed_value=value)
    update.mode("publish").execute()
    ds = client.get.dataset(by_id=dataset_id, branch="published")
    if saved_policy(ds) != desired:
        raise RuntimeError("Published RLS rules differ from the requested policy")
```

#### Replace or remove all dataset rules

Confirm the target field GUID and the full replacement policy before
clearing all dataset rules. Clear and add the desired rules in **one
builder with one `.execute()`**.

```python
ds = client.get.dataset(by_id=dataset_id, branch="published")
shop = ds.fields.by_guid(shop_guid)
ds = (
    ds.update.clear_rls()
    .add_rls(field=shop, subject_id=user_id, allowed_value="Epsilon")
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
`branch="published"` after publishing or `branch="saved"` after saving a draft,
then inspect `ds.rls_rules`.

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
avatar = ds.avatars.by_id(avatar_id)  # confirmed instance ID
u.update_source_avatar(avatar_id=avatar.id, title="Shops")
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
   `source.raw_schema`, `ds.fields`, and `ds.avatars`.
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

On the first read after creation, record the avatar ID for each source.
This example expects exactly one instance per source. After publishing,
reload with `branch="published"` and check that `ds.joins` contains a LEFT
join with those same left and right IDs. Resolve both with
`ds.avatars.by_id(...)` and confirm their source IDs. Check that the only
condition compares the two direct `ShopID` columns with `eq`, then verify
`ds.fields.by_name("Sales per shop")` and the aggregation.

The [runnable two-table example](../examples/dataset_fields_and_join.py)
targets Yandex Cloud and Enterprise.

## Related references

- [dataset-data.md](dataset-data.md) — reading typed rows from an existing dataset
- [core-concepts.md](core-concepts.md) — namespaces, locations, field-reference rules, retries
- [connections.md](connections.md) — building the connection and sources a dataset consumes
- [wizard-charts/_index.md](wizard-charts/_index.md) — putting dataset fields into charts
- [troubleshooting.md](troubleshooting.md) — any `DataLensAPIError`, before retrying anything
