# Changelog

## Unreleased

### Added

- Add `client.create.lakehouse_job(...)` on Yandex Cloud for creating a Job
  from YAML with local files and Python modules. `build()` returns a
  `LakehouseOperation`. Use `LakehouseJobCreated.from_operation(operation.wait())`
  to obtain the Job and operation IDs.
- Pass `rate_limiter=RateLimiter(max_rps=...)` to pace SDK operations
  across threads, including Lakehouse Job RPCs. Token exchanges and signed
  storage uploads bypass the limiter. Shared waits honor 429 cooldowns and
  explicit quota exhaustion. Positive remaining counts are advisory.
  If a shared pause prevents a Job creation retry, the SDK preserves
  the 429 and request ID even if the pause grows during backoff.
  The screenshot methods detect 429 inside HTTP 200 before response
  hooks run.
  The client checks the remaining budget before authentication and dispatch.
  Use an SDK auth provider, HTTPX Basic auth, or no auth with the limiter.
  Digest and custom HTTPX auth flows require disabling the limiter.
  During authentication and request hooks, nested calls on the same thread
  must use an independent limiter. Response hooks may reuse the same limiter.

### Changed

- Honor `Retry-After` on HTTP 429 and 503 for retryable RPCs. Count the wait
  from receipt of the response headers. Without a hint, the default three
  attempts now use full jitter over 0–1 and 0–2 seconds. Lakehouse operation
  reads use the same policy within the polling deadline. Job submission
  keeps its own retry schedule. If the polling deadline prevents a new refresh,
  `wait()` raises `DataLensOperationTimeoutError` with the latest snapshot.
  Retry 408 and stop retrying 501 and non-transient transport errors.
  Configure either client with `transient_retry_policy=RetryPolicy(...)`.
  To retain the old local delays use `max_attempts=3`, `backoff_factor=0.1`,
  `max_backoff=1` and `jitter="none"`. Set `respect_retry_after=False` to
  ignore server delays or customize `retryable_status_codes` if needed.
  The transport now reads `retry_deadline` directly. Migrate overrides of
  `can_start_retry_after()` to this monotonic cutoff or use `max_attempts=1`
  to disable retries. Register hooks through `event_hooks=` at construction.
  Direct use of `connection.client` is outside the supported API.
  Dataset responses with component errors take precedence over status retries.
  Ordinary writes keep their single attempt. Screenshot resubmission requires
  a confirmed 429 from the render endpoint with a valid `Retry-After`.
  Wrappers should forward `retry_policy` unchanged. Standalone exceptions
  from injected clients and responses from multi-request auth flows no longer
  trigger automatic resubmission. Attempt counts include rejected sends.

### Fixed

- Honor HTTP 429 `Retry-After` when retrying Job creation and Lakehouse
  operation reads. Skip retries that cannot fit in the remaining budget.
- Accept `null` in optional Lakehouse operation fields when calling
  `client.get.lakehouse_operation()` or `refresh()`, including `nanos` in
  creation and modification timestamps. A null `error.details`
  now yields an empty tuple and preserves the server's error code and message.
  The original response remains available in `operation.raw`.

## 3.4.0 - 2026-12-16

### Added

- Add the experimental Wizard update method `change_field_type()` for a
  dataset-backed integer SUM measure with an existing field update. The
  SDK keeps the measure GUID and aggregation when it sends a float cast.
- Support Measure Names colors on Wizard area charts with multiple Y measures.
  Use `color_by_measure_name()` on creates and updates to set colors by field.
  Area updates keep colors for retained measures when the Y measures change.
- Add `client.shared_entries` for shared object bindings on Yandex Cloud and
  Enterprise. Binding lists return typed permissions for entries and workbooks
  when requested. Binding lists and effective workbook checks use the same
  `WorkbookPermissions` model.
- Add typed `client.permissions` APIs for entry ACL reads, changes and copy;
  workbook and collection role reads and changes; shared-entry role reads;
  effective access checks; and identity lookup. Results preserve pagination,
  inherited bindings, operation receipts and API errors. Effective permission
  results expose `copy_` and distinguish collection `browse` from `view`.
  `caller.get_bulk()` checks entries, workbooks, and collections in batches
  of up to 1000 IDs per resource kind. With no IDs it returns three empty
  mappings without an HTTP request. Response validation retains available
  HTTP status and request ID and omits response values from diagnostics.
  The namespace is available when the installation declares the permissions
  capability.
- Validate permission arguments before HTTP. Both ACL copy modes apply a
  best-effort snapshot diff. A copy result with `modification=None` means the
  computed diff was empty. Exact equality and grant-pair preservation require
  readback because service normalization and concurrent edits can affect stored ACLs.
- With `nested=True`, ACL writes traverse the entire folder tree. The final
  receipt is available after traversal completes. The SDK uses the server's
  default page size unless `modify()` sets `page_size`. If traversal stops,
  `RecursivePermissionsError` reports the stopped page, failure phase,
  acknowledged receipts, original exception and available request ID.
- Return Editor chart results that have no table as `EditorChartRawData`.
  `EditorChartData.results` items are now `ChartDataTable` or
  `EditorChartRawData`, so check the item type before reading `schema` or
  `rows`. Charts that call `Editor.setRawData()` still return tables.
- Add `metric_comparison()` to the typed Wizard indicator create builder. It
  sets the secondary value compared with the KPI and accepts measures only. A
  dimension needs a `WizardAggregatedMeasure`. On Yandex Cloud the comparison
  is currently disabled by default in production: the API saves it, but the
  Wizard editor hides the comparison section and the indicator shows only the
  primary value.
- Add the `DELETING` status to `TrinoClusterStatus`.
- Select a revision for data reads with `rev_id` or `branch` on
  `client.data.get_chart_data()`, `client.data.get_dataset_data()`,
  `chart.get_chart_data()`, and `dataset.get_dataset_data()`. The arguments are
  mutually exclusive, and passing both raises `DataLensValidationError` before
  HTTP. Dataset reads with `rev_id` or `branch="saved"` query the source.
  `branch="published"` or no selector uses the extract when one exists.

### Changed

- Validate REST catalog list filters against the API form before HTTP. A
  filter is `name="…"` or `created_by_id="…"`, at most 200 characters, with at
  most 100 filters per request. Other forms raise `DTOValidationError`.

### Fixed

- Reject `labels_position()` for Wizard pie and donut charts when the
  method is called. Omit the method to keep the default label placement.
- Accept custom categorical palette IDs on Wizard charts. Dimension color
  updates keep compatible palettes and preserve manual value colors for the
  same field. The SDK warns when a change clears saved color assignments.
- Refresh the Yandex Cloud OpenAPI snapshot and align the shared Enterprise
  contracts with it. Generation accepts `exclusiveMinimum` in tagged RPC
  schemas, mutually exclusive request properties, and `minLength`, `pattern`,
  and `writeOnly` in Wizard schemas.
- Keep a Wizard indicator comparison consistent in chart updates.
  `replace_dataset()` and `replace_field()` now move the comparison date
  field, and `delete_field()` rejects deleting it. `replace_field()` rejects a
  dimension for a field placed in the comparison slot, and a replacement of
  the date field that is a known non-date field, a measure, or a field of a
  dataset the chart does not use. A chain of replacements is judged by the
  field it ends on. `chart.fields` lists the date field.
- Reject an Editor chart result item that mixes table fields with `rawData`
  as `DTOValidationError`. The SDK used to return one part and drop the other.
- Apply the request timeout to HTTP writes and connection-pool acquisition.
  All four HTTP phase limits use the remaining retry budget.
- Preserve the configured base URL path prefix in transport error URLs and
  request logs.
- Preserve the original HTTP status in invalid JSON response diagnostics.

### Documentation

- Correct the Wizard donut example with totals to place the shared category
  in the color slot only.

## 3.3.1 - 2026-12-03

### Added

- Support the Activities tab on Yandex Cloud Advanced Editor charts during
  typed creation and updates. Updates to other tabs preserve the saved
  Activities source.
- Preserve Yandex Cloud Wizard pivot metadata in `ChartDataTable.aggregation`,
  including the detail, subtotal, or total level and its grouping columns.
- Follow dependencies and dependents with `get_relations()` on dashboards,
  charts, datasets, and connections. The default `max_depth=1` fetches direct
  links. Pass a larger positive integer to follow links up to that depth, or
  `max_depth="all"` to find every reachable entry in the chosen direction.
  The SDK batches entries at the same depth to reduce RPC calls.

### Fixed

- Preserve the concrete client type in `with ... as client` blocks so
  installation-specific methods retain their types. Subclasses that override
  `__enter__` and return `self` can annotate the return type with `Self`.
- Load the connection when typed creation returns only an ID and a null
  operation. Keep the known connection ID and destination when the read
  response omits them so callers can bind a dataset source.
- Refresh the Yandex Cloud OpenAPI snapshot and keep generation compatible
  with the updated screenshot, chart-data, and Spark contracts.
- Preserve the API status, code, message, and request ID when a screenshot
  RPC returns a structured error in an HTTP 200 response. For a wrapped `429`,
  honor `Retry-After` and retry when the remaining timeout permits it.
- Allow Wizard field inspection and update resolution when occurrences of the
  same field have different numeric formatting, date formats, or display titles.
  Reads and unrelated updates preserve each occurrence's presentation properties.
  `chart.fields` lists currently referenced fields, deduplicated by GUID, with
  the first snapshot enriched by its chart-local definition. Slot setters copy
  the supplied snapshot's decorations when replacing the complete field list.

### Documentation

- Clarify typed connection creates, including the `ai_access_level` default
  and overrides, `builder.connector`, and the accepted certificate, JSON API
  header, and PromQL authentication types. Describe how to re-fetch a
  connection created with a pending operation before binding a source.
- Document installation-aware DataLens UI links for saved objects in the
  bundled SDK skill.
- Correct the Wizard chart dependency example to use `link_direction="from"`.
  Use `"to"` to find entries that depend on the chart.
- Document formatting for all Editor tabs in the bundled SDK skill. Prefer
  `buildSource` for dataset-backed charts and explain how to choose and
  migrate chart sources.

### Known limitations and follow-up

- Spark cluster updates (`/rpc/updateSparkCluster`) and typed `catalogs` on
  cluster creation and reads are deferred.

## 3.3.0 - 2026-11-19

### Changed

- Refresh shared Enterprise and Yandex Cloud SQL, Dashboard, HTML-page, and
  Wizard contracts while preserving the Enterprise connector and source catalogs.
- Use ordinary DataLens entry IDs for Trino and Spark cluster actions,
  Spark applications and logs, and Trino catalog membership. Pass the same
  `cluster.id` to Trino connection `cluster_entry_id` and UI links. Separate
  Lakehouse IDs are no longer used; `cluster.cluster_id` remains the managed
  cloud cluster ID.

### Added

- Add dashboard states over `/rpc/getEntryState` and `/rpc/createEntryState`:
  `dashboard.get_state(hash, tab=None, strict=False)` returns an immutable
  `DashboardState` with queue-ordered selections, decoded operations, intervals
  and relative dates, and `ValidationIssue` entries for items missing from the
  loaded revision (one warning, or an error with `strict=True`). The state JSON
  is read and written through DTOs generated from the `DashboardState` schema
  and exposed as typed `DashboardStateData`, including widget `state.tabId`. Build new
  states with `dashboard.new_state(tab)`, `dashboard.create_state(tab,
  selections)`, or `state.edit()`; `create()` rejects orphans, foreign-tab
  items, undeclared parameters, and payloads above 50 000 characters.
  `state.params_for(item)` and `state.effects(resolve_charts=False)` follow
  DashKit: active chart tabs, ignore connections between active endpoints,
  selector visibility of global groups, and the declared-parameter filter; `state.url()` builds the UI link from the new client
  argument `ui_base_url` (`https://datalens.ru` by default on Yandex Cloud).
  `dashboard.screenshot(state=...)` accepts a `DashboardState`. An unknown hash
  raises `DashboardStateNotFoundError`.
- `DateInterval` accepts `inclusive_end` and `RelativeDate` edges with
  rounding (`__relative_-7d_sd`); selector defaults encode them too.
- Add experimental chart tables through `client.data.get_chart_data()` and
  `chart.get_chart_data()` for Wizard, QL, and Editor, with typed ordered
  tables, positional JSON rows, and caller runtime parameters. Both entrypoints
  execute by chart ID without selecting the loaded revision; no automatic
  pagination or file export is provided.
- Expose shared `RuntimeParams` and `RuntimeParamValue` types while retaining
  the existing screenshot parameter aliases and validation policy.
- Expose `has_more_rows` on successful SQL statements so callers can detect
  omitted rows.
- Add experimental server-rendered screenshots: `screenshot()` on loaded charts
  and dashboards returns an `EntityScreenshot` with PNG bytes, `save(path)`, and
  `get_temp_s3_url()`. The loaded revision is rendered as an embedded page
  without the DataLens navigation. Dashboards are captured at full length and
  accept `tab`, `state` (the hash of a saved selector state), `show_title`, and
  `show_tabs`; both entities accept `theme`, `params`, and a per-call
  `timeout`. Dashboard `params` must name parameters declared in the dashboard
  settings, because DataLens ignores any other name; an undeclared one is
  rejected before HTTP. A rate-limited screenshot request is sent again after
  the server's `Retry-After` when that wait fits in `timeout`.
- Add `APIErrorContext.retry_after` with the seconds from a numeric
  `Retry-After` response header.

### Fixed

- Reject chart-data `params` named `revId`, `branch`, `tab`, or `state` with
  `DataLensValidationError` before HTTP instead of forwarding them. Remove
  these names from `params`: chart-data reads execute by chart ID and cannot
  select a draft or historical revision, dashboard tab, or saved selector state.
- Allow `EditorChartUpdate.config(None)` for renderers with an optional config
  tab while rejecting missing config for renderers that require it.
- Accept boolean OpenAPI `deprecated` annotations and current Wizard numeric
  bounds and defaults during generation without filling omitted write fields.
- Always derive Trino and Spark `entry_id` from `id` as a compatibility
  alias; ignore a returned legacy `entryId`.

## 3.2.0 - 2026-10-07

### Breaking changes

- Regenerate Yandex Cloud connection builders from the refreshed contract:
  `data_export_forbidden`, `ssl_enable`, ClickHouse `experimental_features` and
  `ssl_ca_verify`, PromQL and SpeechSense `auth_type`, and Trino `auth_type` and
  `listing_sources` become enums; `ssl_ca` becomes a string. Applicable Yandex
  Cloud connectors default `ai_access_level` to `"allow"`; ClickHouse, MySQL,
  and PostgreSQL also default `variant` to `"default"`. Replace custom values
  and mappings with generated literals and scalars.
- Hide the SDK-managed `type` discriminator from `required_fields()`,
  `optional_fields()`, and `fields_help()` for both public installations.
  Use `builder.connector` for connector identity.

### Changed

- Refresh the Yandex Cloud OpenAPI document from the current preprod Public API
  contract and BI backend schemas, including SQL Editor, cloud environments,
  Spark and Trino lifecycle/resource-preset/catalog RPCs, and HTML preview URLs.
- Add optional `manual` to generated Yandex Cloud dataset source builders;
  explicit `False` is preserved in validation and creation requests.

### Added

- Add Yandex Cloud bucket upload/download signed URLs, typed object metadata,
  and resumable object listing for cloud environment storage.
- Add Yandex Cloud cloud environment create, get, list, refresh, update, and
  delete support.
- Add Yandex Cloud Trino catalog selection, filtering, attachment, and detachment support.
- Add Yandex Cloud Trino cluster create, start, stop, and delete support.
- Add Yandex Cloud Spark application log fragment pagination.
- Add Yandex Cloud Spark application create and cancel support.
- Add Yandex Cloud Spark application get, list, and refresh support.
- Add Yandex Cloud Spark cluster create, start, stop, and delete support.
- Add Yandex Cloud Spark cluster and resource preset get, list, and refresh support.
- Add Yandex Cloud Trino cluster and resource preset get, list, and refresh support.
- Add typed Yandex Cloud REST catalog listing with filtering, sorting,
  permissions, and resumable pagination.
- Add typed Yandex Cloud REST catalog creation returning a Lakehouse operation.
- Add Yandex Cloud Lakehouse operation retrieval and explicit refresh/wait
  polling for asynchronous Trino and Spark workflows.
- Add Yandex Cloud SQL query create, get, update, delete, and run support,
  including typed saved parameters and per-statement results.

### Fixed

- Accept null metadata in Yandex Cloud Lakehouse operation responses while preserving it in `operation.raw`.
- Allow REST catalog listing responses with null bucket details.

## 3.1.0 - 2026-10-01

### Breaking changes

- Default typed Dataset updates and raw Dataset replacements to `save`,
  explicitly sending `data.mode="save"` instead of delegating to the server
  default. Calls that should publish must add `.mode("publish")` before
  `.execute()`.
- Make `DatasetUpdate.update_rls()` replace the matching field and subject's
  rules (`subject_type` + `subject_id`), including queued additions and old
  patterns. Use `add_rls()` to append allowed values. Other subjects and fields
  retain their rules; a missing subject is added.
- Resolve RLS string fields by GUID, name/title, or source column and reject
  unknown or ambiguous references before saving. Validate against the schema
  being saved, including fields created in the same builder. Reject field
  objects from another dataset and subject replacement with an unresolved
  saved subject type.
- Replace the incomplete `DatasetUpdate.rls2_changes` map with an immutable
  tuple of typed `RLSAdd`, `RLSUpdate`, `RLSDelete`, and `RLSClear` operations.
  Dataset specs and converters consume this complete ordered snapshot, without
  separate deletion or clear flags. Code inspecting the old map must migrate.

### Added

- Add `.mode("save" | "publish")` to typed Dataset updates and raw Dataset
  replacements, serialized as `data.mode` with a default of `save`.
  Dataset reads accept `branch="saved" | "published"`, resolved through
  current revision pointers and an exact-revision request.
- Add `.mode(...)` to typed and raw Dashboard updates while preserving
  `execute(publish=bool)`. Require an explicit choice, reject non-bool publish
  values and conflicting selections before HTTP.
- Add Editor and HTML-page `publish_revision(rev_id=existing_revision_id)`
  to publish an existing saved draft or historical revision while preserving
  its ID, and HTML-page `get_revisions()` history. Content updates with
  `.mode("publish").execute()` write and publish a new revision.
  Existing no-argument Wizard/Dashboard publication APIs remain available.
- Expose `rev_id`, `saved_id`, and `published_id` on every chart family.
  The existing Dashboard `is_draft` boolean retains its behavior.
- Allow `DashboardUpdate.set_chart_params(..., widget_tab_id=...)` to merge,
  replace, or clear params on one internal chart tab while preserving the
  existing all-tabs behavior when the argument is omitted.
- Add lazy `get_revisions()` history on connections, datasets, dashboards,
  and all chart families for Yandex Cloud and Enterprise. Results are immutable
  `EntryRevision` records with server-provided saved and published flags;
  filtering and continuation tokens work with ordinary iteration or `.pages()`.
  Read a selected revision's contents with `client.get.*(..., rev_id=...)`.
  The default and maximum page size are 200; revision-id filters accept
  up to 1000 ids.

- Add ID-preserving `.move(EntryLocation.path(...), name=...)` operations for
  connections, datasets, dashboards, and every chart family. The SDK validates
  the `moveFolderEntry` result against the moved entry id and returns the
  refreshed resource with its current name and location.
- Add `client.get.html_page_preview_url(by_id=..., branch=..., rev_id=..., lang=..., theme=...)`
  for Enterprise and Yandex Cloud. It returns the temporary preview URL;
  `client.get.html_page(...)` still returns metadata and no source HTML.
  Preview options use shared `UILanguage` and `UITheme` types exported from
  `datalens_sdk` and owned by `domain.common_types`.
- Add typed HTML page create, metadata read, content/revision update, and delete
  operations for Enterprise and Yandex Cloud installations. Create and update
  responses expose processing warning codes and object/revision metadata. The
  `getHtmlPage` contract does not return the HTML source. Reads resolve missing
  workbook entry names through navigation, and HTML pages expose the shared
  entry location properties.
- Add `DatasetUpdate.clear_rls()` to remove all dataset RLS2 rules or replace
  them with subsequent `add_rls(...)` calls in a single `.execute()`.

### Fixed

- Stop sending the target revision selector in raw Wizard replacements.
  Direct raw publish now persists the supplied content as a new revision
  instead of publishing the target's old revision. Publishing an existing
  saved draft or historical revision remains available through
  `publish_revision(rev_id=existing_revision_id)`.
- Reject unsupported Connection update `.mode()` calls instead of recording
  an arbitrary connection data field.
- Preserve RLS deletion when `delete_rls(field=...)` is followed by
  `add_rls(...)` in the same update: the new rules now replace that field's
  saved rules while other fields retain theirs.

### Changed

- Add `nox -s update-specs -- --derive-enterprise` to refresh both specifications
  from the same YaCloud API version while preserving Enterprise connector and
  dataset-source subsets. Synchronize shared schemas and route metadata through
  this workflow.
- Refresh the Yandex Cloud API v3 specification and synchronize Enterprise
  Editor schemas with it. The configured Enterprise spec endpoint returned
  HTTP 404; its unrelated installation-specific schemas are preserved.
- Support `activities(str | None)` on Selector, Table, and Gravity UI Charts
  create and update builders for both public installations. Advanced and
  Markdown continue to reject Activities before HTTP. Existing Activities
  text is preserved when another supported tab is updated.
- Generate separate Editor read, create, and update type catalogs from their
  operation-specific OpenAPI discriminators. Generic chart reads and dashboard
  dependency exports now use the read catalog, while raw create and replace
  remain limited by their respective write catalogs. Generation now fails fast
  when the same create or update renderer has incompatible fields or
  requiredness across installations instead of silently reusing the first
  generated DTO or builder.
- Keep the existing `chart.update` facade, but reject renderer-incompatible tab
  setters with `NotSupportedError` before DTO construction or HTTP. The
  update builder also retains its original renderer and rejects later
  `wire_type` changes before HTTP. The facade's Python autocomplete remains
  intentionally broad across installations and renderers.
- Guide agents through recovery when Yandex Cloud preflight finds neither the
  `yc` CLI nor static IAM credentials: safely load static credentials from the
  current project's `.env`, offer an informed global or project-local CLI
  installation using the official installer, refuse a non-empty local
  destination, leave initialization and authentication to the user, and pass
  the selected binary and profile explicitly to later processes.

## 3.0.0 - 2026-09-09

### Breaking changes

- Require at least one tab when creating a dashboard, matching the refreshed
  API v3 Dashboard contract. Empty create builders now raise an actionable
  `DataLensValidationError` before HTTP; add a `DashboardTab` before calling
  `build()`.
- Restrict navigation write filters to the nine values in `EntryScope`.
  Global and workbook listing calls that previously accepted arbitrary scope
  strings now raise `DataLensValidationError` eagerly for unsupported or custom
  values, before creating a pager or sending HTTP.

### Changed

- Add the `scope` filter to folder `list_entries()` calls and complete the
  shared `EntryScope` enum with `compute`, `artifact`, and `sql_query`.
  Empty scope sequences omit the filter rather than serializing as an empty
  array.
- Refresh the Yandex Cloud OpenAPI specification from the authoritative API v3
  endpoint and derive the Enterprise specification from the same contract with
  its unsupported connector and dataset-source mappings removed.

## 3.0.0rc2 - 2026-09-04

### Changed

- Align Enterprise and Yandex Cloud Editor reads with the current API
  contracts: Editor CRUD no longer exposes UI-managed `secrets`. Defensive
  stripping remains for legacy snapshots and unexpected backend drift.
- Preserve Dashboard array upper bounds from OpenAPI `maxItems` constraints in
  generated Pydantic DTOs.
- Rework the bundled Editor guidance around the installed typed contract:
  distinguish documented runtime behavior from writable SDK setters, preserve
  untouched tabs during read-modify-write operations, separate destructive
  deletion from rename and relation recipes, and route renderer-specific work
  through the active installation index.
- Clarify that public Editor `meta` aliases are required for linked DataLens
  objects but may be omitted by dependency-free charts; the converter keeps
  filling an omitted required tab with an empty string for transport.
- Bundle the `env-specific.yaml` overlay manifest in wheels next to the public
  skill and verify that installed artifacts expose it at the documented path.
- Make the authentication troubleshooting probe explicit and valid by listing
  entries with `scope="dataset"` when distinguishing 401 from 403 failures.
- Document the current public Activities gap: runtime documentation supports
  Activities for Selector, Table, and Gravity UI Charts, while the generated
  public create and update DTOs do not expose that tab yet. The skill reports
  the limitation and does not invent a setter or raw-request workaround.

### Known limitations and follow-up

- The Activities discrepancies between the DataLens documentation and public
  OpenAPI specifications have been reported to the DataLens team. Typed public
  support remains pending an upstream specification fix and regeneration.
- Editor create builders are installation- and renderer-specific, while the
  shared update facade can expose setters outside the selected generated
  update contract. Full create/update synchronization is deferred to
  `TAXIREPORTING-3130` (`[SDK] Техдолг по advanced чартам`); generated DTO
  validation remains the final guard in the current release.
- `scripts/update_specs.py yacloud` currently downloads an API v2 source and
  therefore cannot reproduce the checked-in API v3 specification. Refresh is
  limited until an authoritative API v3 source is configured.

## 3.0.0rc1 - 2026-08-27

### Breaking changes

- Increase the Dashboard auto-layout default for standalone and external
  selectors from `(2, 2)` to `(9, 2)`, allowing four controls per 36-column
  row. Pass an explicit `size=(2, 2)` to preserve the former compact geometry,
  and call `tab.start_row()` after a selector row when dashboard content must
  begin below it.
- Replace legacy Wizard API v2 payloads with HTTP API v3 envelopes carrying
  Wizard document schema V1. V2 raw snapshots and the former
  `template`/`placeholders` representation are no longer supported.
- Replace split chart-local field arguments with stable GUID-bearing
  `WizardLocalField`, `WizardAggregatedMeasure`, and `WizardHierarchy` handles.
  Reuse the same handle across create and update; after fetch, resolve direct
  fields by GUID or against an explicitly loaded `Dataset`.
- Rename the pivot-table measure setter from `.y(...)` to `.measures(...)` and
  remove unsupported `map_type()`, `currency`, and `bln` values. Measure units
  are now `auto`, `k`, `m`, `b`, and `t`.
- Remove `EditorChartUpdate.secrets()`. API v3 exposes this block as read-only,
  UI-managed state; the SDK excludes it from domain state, artifacts, and
  mutation payloads while ordinary updates preserve the server-side binding.
  Construct a handle first and pass it to `add_local_field()`,
  `add_aggregated_measure()`, or `add_hierarchy()`; the former split keyword
  signatures are removed. Reuse the same handle across create and update;
  after fetch, resolve direct fields by GUID or against an explicitly loaded
  `Dataset`.
- Rename the pivot-table measure setter from `.y(...)` to `.measures(...)`.
  Rename the `ph_id=` keyword to `slot_name=` for `axis_scale()`, `axis_title()`,
  `axis_visibility()`, `grid()`, `hide_labels()`, and `nulls_mode()`; positional
  calls are unaffected.
- Restrict `axis_scale()` to the axes present in the API v3 contract: `y` for
  area and column charts, `x` for bar charts, `y` and `y2` for line charts, and
  `x` and `y` for scatter charts. Restrict `nulls_mode()` to `y` for area and
  column charts, `x` for bar charts, and `y` and `y2` for line charts; scatter
  charts no longer expose it.
- Remove unsupported `measure_format(format="currency")`; use `format="number"`
  with `prefix` or `postfix` when appropriate. Rename the `bln` unit to `b` and
  add `t`; measure units are now `auto`, `k`, `m`, `b`, and `t`.
- Remove typed Wizard setters absent from the API v3 contract:
  - `tooltips(fields)` is removed from all 17 create builders and from
    `WizardChartUpdate`, with no general replacement. `tooltip(mode=...)`
    controls visibility only and does not select tooltip fields. Geolayer
    creation still accepts layer fields through `add_layer(..., tooltips=...)`.
  - `labels()` is removed from flat-table, pivot-table, scatter, and treemap
    builders; `labels_position()` is removed from area, area-100%, bar-100%,
    column-100%, donut, flat-table, geolayer, line, indicator, pie, pivot-table,
    scatter, and treemap builders.
  - `legend()` is removed from flat-table, indicator, pivot-table, and treemap
    builders; `navigator()` is removed from bar and bar-100% builders.
  - `tooltip_sum()` is removed from combined, donut, flat-table, funnel,
    geolayer, indicator, pie, pivot-table, scatter, and treemap builders.
  - `chart_title()` is removed from the indicator builder, `nulls_mode()` from
    the scatter builder, and `map_type()` from the geolayer builder. These
    removals have no equivalent typed Wizard replacement.

### Changed

- Preserve unknown backend scopes when reading entry relations instead of
  rejecting the entire relation page.
- Add typed `client.data.get_dataset_data(...)` reads for Yandex Cloud and
  Enterprise, with a default limit of 500 rows.
- Add `client.get.dataset(...).get_dataset_data(...)` as a dataset-bound
  convenience for the same typed read API.
- Align typed Dashboard create and update payloads with the API v3 Dashboard V2
  contract: descriptions use annotations, ordinary item colors use themed
  values, selector display and influence scopes stay separate, and new update
  fragments are validated by generated installation DTOs.
- Align the bundled Editor chart skill with the official Advanced HTML,
  selector controls, runtime-method, tab, Gravity UI, Markdown, and table
  contracts.
- Generate Wizard request/result DTOs, typed builders, fingerprints, and
  structural metadata from OpenAPI. The generator covers 17 visualizations,
  5 geo-layer variants, and 3 combined-layer variants when every installation
  in a generated package provides the same complete contract.
- Validate known Wizard write fields strictly, keep omitted properties distinct
  from explicit JSON `null`, and preserve unknown server-owned fields during
  read-modify-write operations.
- Derive builder and mutation applicability from generated carriers, including
  pivot-table `freeze_columns()`, while failing closed on stale layer selectors,
  ambiguous linked fields, and unsupported schema semantics.
- Keep ordinary updates one-phase and free of `revId`; use
  `WizardChart.publish_revision()` only to publish an existing revision.

## 0.9.0 - 2026-08-21

- Add `EnterpriseServiceAccountCredentialsAuthProvider` for PS256 service-account
  JWT exchange and automatic Bearer access-token refresh in DataLens Enterprise.

## 0.8.0 - 2026-08-14

- Standardize authentication environment variables: OAuth now uses
  `DATALENS_OAUTH_TOKEN`, while YC CLI auth accepts `DATALENS_YC_BIN`,
  `DATALENS_YC_PROFILE`, and `DATALENS_ORG_ID` with explicit arguments taking
  precedence. Static IAM examples use `DATALENS_IAM_TOKEN` and
  `DATALENS_ORG_ID`.

## 0.7.1 - 2026-08-14

- Publish the 0.7 release with a PyPI action compatible with Core Metadata 2.5.

## 0.7.0 - 2026-08-14

- Add complete Wizard geolayer support for point, clustered point, heatmap,
  polygon, and polyline layers, including chart- and layer-level filters,
  gradient colors, labels, tooltips, size, route grouping, and point sorting.
- Match the live geolayer wire contract for heatmap geometry, selected-layer
  field mirroring after decorations, and full polyline sort field snapshots.
- Reject field inputs, non-measure gradient colors, and gradient settings
  unsupported by the selected geolayer instead of silently dropping or
  serializing them.

## 0.6.0 - 2026-08-10

- Rename public SDK identifiers from the noncanonical `Datalens...` spelling to `DataLens...`; update imports to use the new names.

## 0.5.0 - 2026-08-07

- Bound `YCIAMAuthProvider` CLI calls with a configurable timeout.
- Delegate SDK environment and version management to the root `datalens-skills` skill, leaving the bundled preflight configuration-only.

## 0.4.0 - 2026-08-06

- Translate `ERR.US.DB.UNIQUE_VIOLATION` responses to `ConflictError` while preserving their original API context.
- Harden migration and verification guidance in the bundled skill

## 0.3.0 - 2026-08-05

- Constrain ClickHouse "secure" values
- Expose installation-specific Wizard, QL, and Editor chart factory capabilities

## 0.2.0 - 2026-08-04

- A skill for agents was added

## 0.1.0 - 2026-07-29

Initial alpha release of the public DataLens Python SDK:

- Typed clients for Yandex Cloud DataLens and DataLens Enterprise.
- Typed APIs for connections, datasets, charts, dashboards, collections,
  workbooks, folders, navigation, and licenses where supported.
- Generated builders and DTOs backed by the public API specifications.
- Authentication, transport, serialization, and dashboard export helpers.
- Action-first deferred raw JSON mutation builders under `client.raw.create`
  and `client.raw.replace`, kept separate from typed workflows.
- Runnable resource-creating examples that leave their output in place for inspection.
