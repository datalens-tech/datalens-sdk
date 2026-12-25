# Core concepts

Read this for client namespaces, the entity and revision lifecycles, locations, field references, retries, pagination, or the update sentinels.

## Client actions and utilities

Configured clients share core actions and utilities; the table also marks the
Yandex Cloud-only listing extension.

| Namespace                                | Role                             | Terminal call              |
|------------------------------------------|----------------------------------|----------------------------|
| `client.get.*`                           | fetch by id                      | entity or preview URL      |
| `client.create.*`                        | fluent builders for new entities | `.build()`                 |
| `client.list.*`                          | Yandex Cloud resource listing    | lazy `Pager`               |
| `obj.update` / `.rename()` / `.delete()` | mutate a fetched object          | `.execute()` (update only) |
| `client.navigation` / `client.raw`       | listing / snapshot import-export | —                          |
| `client.permissions`                     | [ACLs, roles, identity and effective checks](permissions.md) | result or lazy pager |

### `client.get.*` — by id only

Getters take keyword-only arguments and require an id. There is **no key- or name-based lookup** here — to find an entity by name, list with `client.navigation.get_entries(name=...)` and then `get` by the id you found.

```python
conn = client.get.connection(by_id="...", workbook_id=None, rev_id=None)
ds = client.get.dataset(by_id="...", workbook_id=None, rev_id=None)
wch = client.get.wizard_chart(by_id="...")  # also: editor_chart, ql_chart
ch = client.get.chart(by_id="...")  # returns WizardChart | EditorChart | QLChart
dash = client.get.dashboard(by_id="...")
col = client.get.collection(by_id="...")
wb = client.get.workbook(by_id="...")
fold = client.get.folder(by_path="Users/someone/dir")  # the one path-based getter
preview_url = client.get.html_page_preview_url(by_id="...")  # temporary URL, not HTML source
```

Dataset, chart, Dashboard, and HTML-page getters accept `branch=`
(`"saved"` or `"published"`) and `rev_id=`. Passing both emits a `UserWarning`
and ignores `branch`: the explicit `rev_id` pins the revision. Use one selector.
Connection getters also accept `rev_id=`, but have no branch selector.

### `client.create.*` — fluent builders, terminal `.build()`

Builders accumulate state and persist nothing until `.build()`. A chain without `.build()` "succeeds" and creates nothing.
Dashboard create builders additionally require at least one `.add_tab(DashboardTab(...))` before `.build()`; an empty dashboard raises `DataLensValidationError` before HTTP.

```python
conn = client.create.connection.clickhouse(name="prod-ch", location=wb).host("ch.example.net").port(8443).build()
src = client.create.source(using=conn).ch_table(alias="sales", db_name="samples", table_name="sales").build()
ds = client.create.dataset(name="Sales", location=wb).sources([src]).build()
ds = client.get.dataset(by_id=ds.id)
chart = (
    client.create.wizard_chart.line(name="Trend", location=wb)
    .dataset(ds)
    .x([ds.fields.by_name("Date")])
    .y([ds.fields.by_name("Sales")])
    .build()
)
dashboard = client.create.dashboard(name="Overview", location=wb).add_tab(...).build()
col = client.create.collection(name="Team", parent=None).build()
wb2 = client.create.workbook(name="Q3", collection=col).build()
fold = client.create.folder(
    name="probes",
    location=EntryLocation.path("Users/me"),
).build()
```

Connection types (`client.create.connection.<type>`), dataset source types (`client.create.source(using=conn).<type>`), and editor chart node types are generated per installation; `client.capabilities` lists what your client actually has (see below). Chart families each have their own factory: `client.create.wizard_chart.<viz>`, `client.create.ql_chart.<viz>`, `client.create.editor_chart.<node>` — routing and per-type placeholders live in the chart references.

### Updating, renaming, deleting a fetched object

`update` is a **property** that returns a fresh builder; the terminal call is `.execute()`, which returns the updated object:

```python
ds = client.get.dataset(by_id=dataset_id)
ds = (
    ds.update.add_calculation(
        name="Margin",
        formula="SUM([Profit]) / SUM([Sales])",
        kind="MEASURE",
    )
    .mode("publish")
    .execute()
)

cht = cht.update.palette(id="datalens-neo-20").execute()

dash = dash.update.settings(hide_tabs=True).mode("publish").execute()
```

Content-update modes and publication of existing revisions follow the
[shared revision lifecycle](#revision-lifecycle).

Every entity also has direct `rename(name)` (returns the renamed object) and `delete()` methods. `Dashboard.delete()` additionally accepts `lock_token=`. Dashboard updates are **last-write-wins** — the server has no optimistic locking, so call `dash.refresh()` right before `.update` and keep the builder short-lived, or concurrent edits are silently overwritten.

### `client.navigation.get_entries()` — a lazy, re-iterable `Pager`

```python
pager = client.navigation.get_entries(scope="dataset", name="Sales", page_size=100)
for entry in pager:  # EntrySummary: .id, .scope, .type, .name, .key, .workbook_id, ...
    print(entry.id, entry.name)
```

`Pager` holds a loader, not results: nothing is fetched until you iterate, and **each iteration replays the query from the first page** (fresh HTTP calls — cheap to pass around, not a cache). `pager.pages()` yields `Page` objects (`.items`, `.next_page_token`) when you need page granularity. Useful filters: `ids=`, `created_by=`, `name=`, `scope=` (`"dash"`, `"report"`, `"widget"`, `"dataset"`, `"folder"`, `"connection"`, `"compute"`, `"artifact"`, `"sql_query"`), `type=`, `order_by=`/`order_direction=`, `exclude_locked=`.

### `client.raw` — snapshot-level create and replace

`client.raw.create.*` and `client.raw.replace.*` (for `connection`, `dataset`, `dashboard`, `wizard_chart`, `editor_chart`, `ql_chart`) work on full response snapshots, either passed as `response_snapshot=` or loaded with `.from_file(path, ...)` from an artifact written by an entity's `to_file()`. `raw.replace` is last-write-wins with no conflict check — hard rule 6 applies. Export, import, and clone workflows: [serialization.md](serialization.md).

### `client.capabilities` and installation gating

`client.capabilities` returns generated metadata for this client's
installation, grouped under four keys:

```python
capabilities = client.capabilities
capabilities["connectors"]  # connection factory metadata by factory name
capabilities["dataset_sources"]  # source factory metadata by factory name
capabilities["chart_factories"]  # {"wizard": [...], "ql": [...], "editor": [...]}
capabilities["namespaces"]  # generated namespace labels, not callable actions
```

Choose a chart family first, then check its factory name in
`capabilities["chart_factories"][family]`. Connector, source, and chart-factory
metadata describes those generated factories. `capabilities["namespaces"]`
also includes tagged RPC contract labels; it is not an inventory of methods
available on `client.create`, `client.get`, or `client.list`. Use the
selected installation's documented, typed action surface instead. In
particular, a namespace label in Enterprise metadata does not make a
Yandex Cloud-only action callable there.

The legacy top-level `client.licenses` check raises `NotSupportedError`
when unavailable; its message names where it *is* available:

```python
client.licenses
# NotSupportedError: Namespace 'licenses' is not available on this installation
```

`NotSupportedError` subclasses `AttributeError`, so `hasattr(client, "licenses")`
is a safe feature probe. Missing Yandex Cloud-only action methods on Enterprise
or YaTeam instead raise ordinary `AttributeError` at the action namespace:
for example, `client.list.rest_catalogs` is absent there. The existing
`NotSupportedError` also guards cross-installation destinations (e.g. passing
a `yacloud` workbook to an `enterprise` client).

## The entity lifecycle chain

Entities form a dependency chain; build left to right and reference by object or id:

```
connection -> source -> dataset -> chart -> dashboard
                        (fields)    (wizard | ql | editor)
```

- A **source** is not a standalone entity: `client.create.source(using=conn)` binds a table/query of a connection, and the built `Source` is fed to a dataset builder via `.add_source(...)`.
- A **dataset** owns fields (dimensions, measures, calculations, parameters).
- A **wizard chart** binds one dataset with `.dataset(ds)` and places fields into placeholders; QL charts skip datasets and query a connection directly; editor charts are hand-written code.
- A **dashboard** references charts by id and adds tabs, selectors, and layout.

## Revision lifecycle

Content updates and raw replacements write the supplied content as a new
revision. Choose `.mode("save")` to save a draft or `.mode("publish")` to write
and publish content, then call `.execute()`.

| Resource | Default update mode | Publish an existing revision without creating another |
|---|---|---|
| Dataset, QL chart | `save` | Not supported |
| Wizard chart, Editor chart, HTML page | `save` | `publish_revision(rev_id=existing_revision_id)` |
| Dashboard | Explicit mode or compatible `publish=bool` required | `publish_revision(rev_id=existing_revision_id)` |

Connections have no save/publish mode. Raw replacements use content from their
snapshot; source and target revision identifiers do not select the revision
written by the replacement.

`publish_revision(rev_id=...)` publishes an existing saved draft or historical
revision while preserving its ID. Wizard and Dashboard also allow
`publish_revision()` with no arguments, which publishes the revision loaded
into that object. HTML content updates require retained authored source;
publishing an existing HTML revision does not.

`rev_id` identifies the loaded revision. `saved_id` and `published_id` identify
the branches reported by the response and can be unavailable. Compare those
pointers when both are known to check whether the branches differ; a missing
pointer does not establish whether they differ. Read a branch or exact revision
with the [getter selectors](#clientget--by-id-only), and list history with
[`get_revisions()`](navigation.md#revision-history-on-an-entry).

## Locations: where an entity lives

Every `create` builder takes a destination. Construct one explicitly:

```python
from datalens_sdk import EntryLocation

EntryLocation.path("Users/me/reports")  # folder tree (path-based installations)
EntryLocation.workbook(workbook_id)  # inside a workbook
EntryLocation.collection(collection_id)  # inside a collection (workbook/collection creation)
```

`Workbook`, `Collection`, and `Folder` objects **are** `EntryLocation`s — pass a fetched or just-created object directly, no id plumbing:

```python
wb = client.create.workbook(name="Q3", collection=col).build()  # col: Collection object
ds = client.create.dataset(name="Sales", location=wb).build()  # wb: Workbook object
```

For a path-located entity, `name` must not contain `/` — the directory goes in the location, the leaf name in `name=`.

## Field references in chart builders

Use stable identity objects:

1. **Dataset fields → save and pass `DatasetField` objects.** Fetch the
   dataset, then resolve with `dataset.fields.by_name("Sales")` or
   `.by_guid(...)`. After fetching a chart, use the saved object or an exact
   GUID through `chart.fields.by_guid(...)`; do not target direct fields by
   chart title.
2. **Wizard-owned fields → create and reuse typed handles.** Formula fields,
   aggregated measures, and hierarchies use `WizardLocalField`,
   `WizardAggregatedMeasure`, and `WizardHierarchy`. A handle owns a stable
   GUID before persistence, so pass it both to the matching `add_*` method and
   to every placeholder or decoration that references it.

```python
from datalens_sdk import WizardLocalField

ds = client.get.dataset(by_id=dataset_id)
city = ds.fields.by_name("City")
aov = WizardLocalField.measure(
    guid="sales-aov",
    title="AOV",
    formula="SUM([Sales]) / COUNTD([Order ID])",
    cast="float",
)
chart = (
    client.create.wizard_chart.column(name="Sales by City", location=wb)
    .dataset(ds)
    .add_local_field(aov)
    .x([city])
    .y([aov])
    .build()
)
```

Strings still resolve against a bound dataset schema (GUID first, then
title/name), but they are a fallback for exact identifiers, not a way to name
new Wizard-owned fields. A title shared by several fields is ambiguous, and an
update knows only already-placed fields. Prefer saved objects and handles;
unresolvable strings fail at build/execute time.

## Critical behaviors

### No server idempotency — adopt on `ConflictError`

Re-running a successful create raises `ConflictError`: same name in the same location. Its original context is usually status 409, but legacy API paths may retain status 400 with code `ERR.US.DB.UNIQUE_VIOLATION`. Catch the exception type, not a hard-coded status. Never work around it by creating `name-2` copies — find the exact existing entry (via `client.navigation.get_entries(name=..., scope=...)`), `get` and verify it, then update it if its state differs. The full pattern with code: [troubleshooting.md](troubleshooting.md).

### Re-`get` a dataset after creating it

The `createDataset` response omits field snapshots. After `client.create.dataset(...).build()`, re-fetch with `client.get.dataset(by_id=ds.id)` **before any field operation** — `fields.by_name` on the create result will not see the schema.

### `.build()` / `.execute()` confirm persistence, not correctness

A clean terminal call means the server stored the entity — not that it renders, has the right fields, or queries successfully. Verify: re-`get` the entity and inspect the parts that matter (fields, placeholders, dataset ids) before reporting done.

Keep the mutation boundary separate from local verification. Once
`.build()`/`.execute()` returns, a later `AssertionError`, `AttributeError`, or
other verifier bug does not roll the server write back. Re-fetch the object and
rerun only the corrected read-only checks. Re-executing the mutation can create
duplicates, publish extra revisions, or reapply non-idempotent actions.

### Retry policies by operation

The API layer selects a policy for each RPC.

- Writes such as dashboard mutations and permission changes get one attempt. A failed follow-up read never causes the transport to replay the write. [Lakehouse Job creation](lakehouse-jobs.md) uses its own retry schedule and a stable idempotency key.
- Reads and explicitly retryable operations such as `validateDataset` and content-deduplicated `createEntryState` get up to three attempts by default. The SDK retries 408, 429, 500, 502, 503, 504 and 521, timeouts, network errors and remote protocol errors.
- On 429 and 503 the client measures a valid `Retry-After` (seconds or HTTP date) from receipt of the response headers. Reading the body and running response hooks count toward the wait. The default backoff uses a random delay of 0–1 seconds, then 0–2 seconds. [Lakehouse operation reads](lakehouse-operations.md) use the same backoff within the polling deadline.
- The default `total_timeout` of 100 seconds covers attempts and waits for one RPC. To increase it while keeping three attempts, use `RetryPolicy(max_attempts=3, total_timeout=180)`. A request already in progress can finish after the budget expires.
- Screenshots have their own timeout and only repeat a 429 rejection with a usable delay. See [screenshots.md](screenshots.md).

On Yandex Cloud and Enterprise, pass `transient_retry_policy=RetryPolicy(...)` at client construction to customize eligible calls. The supplied policy replaces all defaults for these calls. `RetryPolicy()` makes one attempt. Use `RetryPolicy(max_attempts=3, jitter="none")` for three attempts with deterministic local delays. An operation can accept an error status as a result before retries are considered. For example, `getDataset` and `validateDataset` return a dataset with `component_errors` even if your policy retries HTTP 400. An injected `http_client=` owns its policy and cannot be combined with these transport options.

Set `retry_deadline` on the `time.monotonic()` clock to limit when retries can start. The transport reads that field directly and no longer calls overrides of `can_start_retry_after()`. Use an injected `http_client=` if you need a dynamic veto.

Register hooks through `event_hooks=` at construction and use SDK methods for nested calls. Sending requests or changing hook lists directly on `connection.client` can interfere with the current request's deadline and retry decision.

Low-level wrappers should forward `retry_policy` unchanged. The native client recognizes the API layer's `TRANSIENT_RETRY_POLICY` by identity. A copy, even with equal values, counts as an explicit policy and keeps its own settings.

### Request rate

Yandex Cloud and Enterprise clients accept an optional `rate_limiter=RateLimiter(max_rps=...)`. Choose a positive rate within the installation's quota and allow for other callers. [Yandex Cloud](https://yandex.cloud/en/docs/datalens/concepts/limits) allows 60 requests per minute per user and 200 per instance. One request per second uses the entire user allowance.

```python
from datalens_sdk import DataLensClientYC, RateLimiter, RetryPolicy

with DataLensClientYC(
    transient_retry_policy=RetryPolicy(max_attempts=3),
    rate_limiter=RateLimiter(max_rps=1),
) as client:
    permissions = client.permissions.entry_acl.get(entry_id=entry_id)
```

One limiter spaces SDK operations across threads in the same process, including writes, pagination, retries and Lakehouse Job RPCs. The limiter creates no threads of its own. Separate token exchanges and signed storage uploads are outside the limiter.

A 429 pauses future attempts for the longer of `Retry-After` and `RateLimit-Reset` in seconds. A response with `RateLimit-Remaining: 0` and a valid reset time also pauses sends. The limiter does not predict when a positive remaining quota will run out. An ordinary write can still receive a 429 and will not be replayed automatically.

Shared pauses overlap retry delays and consume the RPC budget, even with retries or `respect_retry_after` disabled. The client waits before authentication and checks again immediately before dispatch. If an earlier response extends the pause during preparation, the SDK refreshes the provider's full header set after waiting without replaying request hooks. Keep the URL and provider headers unchanged in hooks. A conflicting edit prevents refresh and raises `DataLensConfigurationError`. Keep hooks short because a slow hook can outlive a token.

Only one thread at a time prepares a request per limiter. Auth providers and request hooks cannot make a nested call on the same thread through that limiter. The SDK raises `DataLensConfigurationError` before the nested send. Use an independent limiter or move the call to a response hook, which runs after dispatch. Avoid waiting for another thread that needs the same limiter during preparation.

The limiter supports SDK header providers, including custom ones. Low-level `DataLensHTTPClient` also supports no auth and HTTPX Basic auth. Digest and custom HTTPX auth flows may send multiple requests per attempt and require disabling the limiter.

### `UNSET` and `REMOVE_PARAM` — tri-state update channels

Dashboard update settings distinguish three intents: `UNSET` (default — leave the setting untouched), `None`/a value (write it), and, inside `settings.globalParams` merges, the `REMOVE_PARAM` sentinel (delete this key):

```python
from datalens_sdk import REMOVE_PARAM, UNSET

dash.update.settings(hide_tabs=True).mode("save").execute()  # others stay UNSET
dash.update.global_params({"region": REMOVE_PARAM}).mode("save").execute()
```

Never substitute `None` for "remove" or "skip" — `None` is a written value; `UNSET` skips; `REMOVE_PARAM` deletes.

## Related references

- [setup.md](setup.md) — environment, auth providers, env-var contract
- [connections.md](connections.md) — connection and source types per installation
- [datasets.md](datasets.md) — the field/action update DSL, joins, parameters, RLS
- [wizard-charts/_index.md](wizard-charts/_index.md), [ql-charts/_index.md](ql-charts/_index.md), [editor-charts/_index.md](editor-charts/_index.md) — chart families
- [dashboards.md](dashboards.md) — tabs, widgets, selectors, layout
- [navigation.md](navigation.md) — finding, listing, and moving entities
- [serialization.md](serialization.md) — export, import, clone via `to_file` and `client.raw`
- [troubleshooting.md](troubleshooting.md) — every error, before retrying anything
