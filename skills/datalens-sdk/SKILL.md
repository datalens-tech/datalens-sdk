---
name: datalens-sdk
description: >-
  Use for DataLens automation with Python `datalens-sdk`. Trigger on:
  DataLens, datalens, даталенс, chart,
  чарт, график, dashboard, дашборд, dataset, датасет, connection, подключение,
  workbook, воркбук, collection, коллекция, permissions, ACL, доступ, права, HTML page, HTML-страница,
  saved SQL query, managing or executing a saved DataLens SQL query,
  сохранённый SQL-запрос, DataLens REST catalog, REST-каталог DataLens,
  REST-каталоги DataLens, Trino catalog membership, managed DataLens Trino
  cluster, Trino resource preset, кластер Trino, ресурсный пресет Trino,
  Yandex Cloud environment, cloud environment, облачное окружение,
  CloudEnvironment storage, bucket objects, signed upload URL,
  signed download URL, bucket metadata, CloudEnvironmentStorage,
  managed Spark cluster, Spark resource preset, кластер Spark,
  ресурсный пресет Spark, Spark application, Spark applications, PySpark
  application, Spark Connect application, Spark application logs,
  SparkApplications, Lakehouse Job, Lakehouse Jobs, создание джобы из YAML,
  wizard chart, QL chart, editor chart, BI automation, автоматизация DataLens,
  "create a dashboard", "построй дашборд", "создай чарт", "export dataset",
  or "clone dashboard"; entity IDs: dataset_id, chart_id, dashboard_id,
  workbook_id, or application_id; and requests to create, update, inspect,
  import, export, copy,
  or diagnose DataLens objects with code. NOT for: business questions about
  metric values; browsing the DataLens web UI; embedding or
  iframes; raw SQL/YQL analysis that does not manage DataLens entities; raw
  HTTP API calls.
---

# DataLens SDK

Operate Yandex DataLens through the official Python SDK. This skill covers
installation configuration and credentials, the full entity
lifecycle (connection → dataset → chart → dashboard), standalone HTML pages,
server-rendered chart and dashboard screenshots, reading dataset and chart
tables, and safe editing practices.
Write Python against the SDK — never hand-built HTTP requests.
For browsing the web UI, business metric interpretation, embedding, or
raw REST work, state that the request is outside this skill and stop instead of
improvising an SDK solution.

## Version and stability

These instructions ship inside `datalens-sdk` and therefore match the
installed package. Use the exact interpreter supplied by the calling
bootstrap, which must complete interpreter selection and package lifecycle
work before loading this bundled skill. Do not install, downgrade, or upgrade
the package from this skill.

## Workflow: preflight first

Before writing or running any SDK code in a session, keep the exact `PYTHON`
supplied by the calling bootstrap, resolve this skill's directory to an absolute
path, and run the bundled configuration diagnostic **from the user's project
directory**. It is fast and makes no network or package-management calls; on
the Enterprise path it may create an empty `./.env`:

```bash
bash "/absolute/path/to/datalens-sdk/scripts/preflight.sh"
# or append the explicit installation: yc | enterprise
```

Tell the user you are running a quick configuration check first, then parse
the `KEY=VALUE` lines after the `---PREFLIGHT---` marker and act on `STATUS`.
The current working directory deliberately controls where `./.env` lives;
never `cd` into the skill directory. To inspect only the
machine-readable block:

```bash
bash "/absolute/path/to/datalens-sdk/scripts/preflight.sh" |
  sed -n '/^---PREFLIGHT---$/,$p'
```

If the marker or `STATUS` is absent, stop and show the raw output. Do not infer
the configuration state from malformed output.

| STATUS        | Meaning                             | What to do                                                                                                                                       |
|---------------|-------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------|
| `ready`       | local configuration prerequisites detected | proceed with the supplied `PYTHON` after any pending user confirmation of CLI initialization |
| `needs_input` | installation choice is unresolved       | ask the one missing question (yc or Enterprise), then rerun preflight                                                              |
| `blocked`     | configuration action required           | for YC, offer both recovery options below; for Enterprise, request the base URL; do not work around it |

For YC with `YC_CLI=missing` and `YC_STATIC=absent`, offer both paths:

1. **Recommended — install `yc`:** link the [official guide](https://yandex.cloud/docs/cli/operations/install-cli).
   Global installation edits the user's shell profile for `PATH` and completion;
   local installation creates project `.yandex-cloud/`, may update
   `$PWD/.gitignore`, and leaves shell profiles unchanged. Ask for the scope,
   then follow [the CLI workflow](references/setup.md#installing-yc-for-the-user).
   The agent installs only; the user initializes. Wait for clear completion
   confirmation even when preflight reports `ready`.
2. **Without CLI:** use `DATALENS_ORG_ID` and `DATALENS_IAM_TOKEN` from the
   process environment or project `.env` with `StaticYCIAMAuthProvider`. For
   `.env`, follow [its rules](references/setup.md#env-rules) before repeated
   preflight and every SDK process; the SDK does not load it. Never request the
   token in chat.

After either change, rerun preflight.

Key output fields: `INSTALLATION`, `TOKEN`/`YC_CLI`/`YC_STATIC`/`BASE_URL`
(per installation), and `ENV_FILE`. Full state table and interpretation:
[references/setup.md](references/setup.md).

## Constructing a client

The only code this file shows — everything else lives in references.

```python
# Yandex Cloud: IAM auth via the `yc` CLI (default) or static credentials
from datalens_sdk import DataLensClientYC, StaticYCIAMAuthProvider

client = DataLensClientYC()  # YCIAMAuthProvider; configurable via environment
# or, with static credentials already loaded into the process environment
# (`.env` is not loaded by the SDK):
import os

client = DataLensClientYC(
    auth=StaticYCIAMAuthProvider(
        org_id=os.environ["DATALENS_ORG_ID"],
        token=os.environ["DATALENS_IAM_TOKEN"],
    )
)

# Enterprise: base_url is mandatory; auth depends on the deployment
from datalens_sdk import DataLensClientEnterprise

client = DataLensClientEnterprise(base_url=os.environ["DATALENS_BASE_URL"])
```

Clients are synchronous and work as context managers (`with ... as client:`).
All constructor arguments are keyword-only. Details, auth providers, and the
env-var contract: [references/setup.md](references/setup.md).

## Mental model

Entities form a dependency chain; you build left to right and reference by
object or id:

```
connection -> source -> dataset -> chart -> dashboard
                        (fields)    (wizard | ql | editor)
```

Standalone HTML pages are independent artifacts with their own revisions.
Saved SQL queries follow `connection -> saved SQL query -> run result` on
Yandex Cloud. Create/get are action-first; update/run/delete are bound to a
saved `SqlQuery` returned by `.build()` or `client.get.sql_query(...)`.
Managed Yandex Cloud Trino follows `collection + cloud environment -> Trino
cluster -> asynchronous Lakehouse operation`; existing REST catalogs become
cluster memberships. The user supplies the cloud environment. This is not
an ordinary Trino database connection or raw SQL analysis.
Managed Yandex Cloud Spark follows `collection + cloud environment -> Spark
cluster -> asynchronous Lakehouse operation`. A Spark cluster is distinct
from a Spark application submission and ordinary Apache Spark programming.
The user supplies the cloud environment. Spark applications run on an existing
managed Spark cluster. Create and cancel return a Lakehouse operation;
operation completion does not establish application status. Application
snapshots and log fragments have separate read actions.
Cloud environments are YC resources: create/get/list use
`client.create.cloud_environment(...)`, `client.get.cloud_environment(...)`,
and `client.list.cloud_environments(...)`. Bucket upload/download URLs,
object metadata, and object listing are separate actions documented in
[cloud environments](references/cloud-environments.md) and
[cloud environment storage](references/cloud-environment-storage.md).

Dataset, chart, Dashboard, and HTML content updates use
`.mode("save" | "publish")`. Save is the default except for Dashboard, which
requires an explicit choice. For content writes, publication of existing
revisions, and revision metadata, read the shared
[revision lifecycle](references/core-concepts.md#revision-lifecycle).

One client, action and utility namespaces:

| Namespace                          | Role                              | Terminal call         |
|------------------------------------|-----------------------------------|-----------------------|
| `client.get.*`                     | fetch by id (`by_id=`)            | entity or preview URL |
| `client.create.*`                  | fluent builders                   | `.build()` persists   |
| `client.list.*`                    | Yandex Cloud resource listing     | lazy `Pager`          |
| `obj.update...`                    | fluent update on a fetched object | `.execute()` persists |
| `client.data`                     | read dataset rows or chart tables | typed data result     |
| `client.shared_entries`           | manage shared-entry bindings      | binding or lazy `Pager` |
| `client.navigation`                 | list entries or related objects   | lazy `Pager`          |
| `client.raw`                        | snapshot import-export            | —                     |
| `client.permissions` | explicit ACL, roles, identity and effective access | resource namespaces; see permissions reference |

Forgetting the terminal call is the #1 mistake: a builder chain without
`.build()` or `.execute()` runs "successfully" and persists nothing.
Content lifecycle rules:

- A successful `.build()`/`.execute()` confirms **persistence, not
  correctness** — the entity may still render empty or wrong. Verify the
  result (re-`get` it, check fields/placeholders) before reporting done.
- Once a content builder write call returns successfully, treat that write as
  persisted. If later local verification code raises or asserts, re-fetch and
  rerun only the verifier; do not blindly execute the mutation again.
- After `client.create.dataset(...).build()`, re-fetch with
  `client.get.dataset(by_id=...)` before any field operations — the create
  response omits field snapshots.
- Before `client.create.dashboard(...).build()`, attach at least one
  `DashboardTab` with `.add_tab(...)`. Empty dashboards raise
  `DataLensValidationError` before HTTP.

Full object model, field-reference conventions, retry and pagination
behavior: [references/core-concepts.md](references/core-concepts.md).

## Hard rules

1. **Calling bootstrap, then preflight, before code.** Use the exact `PYTHON`
   supplied by the calling bootstrap. Run this bundled
   `scripts/preflight.sh` through its absolute path, from the user's project
   directory, before the first SDK call of a session.
2. **No Python package management here.** Never run pip, uv, or Poetry from
   this bundled skill and never suggest `--break-system-packages`; Python
   package installation and version decisions belong to the calling bootstrap.
   Installing the external `yc` CLI follows the user-selected scope above.
3. **Tokens are opaque.** Never print, log, echo, hash, or measure a token;
   never ask the user to paste one into chat. Secrets live in `.env`, which
   the user edits themselves. The only permitted checks are existence
   checks (`[ -n "$DATALENS_OAUTH_TOKEN" ]`, quiet grep for the key name).
4. **Validate, don't just create.** Report that a created or modified
   entity works only after re-fetching it and checking the parts that matter
   for the task. Re-fetch only when the read and its result handling are
   authorized. This applies to builder writes and direct operations such as
   rename, move, and publish.
   If the write succeeded but the local verifier failed, repair the verifier
   and repeat only the authorized readback. For ACL, role, binding, or
   delegation changes, follow the [permissions workflow](#permissions).
5. **Edit incrementally.** For a builder update, use `get` → `update`
   builder → `.execute()`. Use documented in-place operations for other
   edits. Never delete and recreate an entity to apply a change. Deletion
   destroys its ID, links, and permissions.
6. **Destructive operations need explicit approval.** Before `.delete()` on
   anything you did not create in this session, or before even constructing
   any `client.raw.replace` builder (last-write-wins, no conflict check), list
   what will be affected and get the user's confirmation. A missing typed
   update operation is not permission to prepare or attempt a raw replace.
7. **No idempotency — adopt on conflict.** Re-running a create raises
   `ConflictError`. Its context is usually 409, but legacy paths may report
   status 400 with `ERR.US.DB.UNIQUE_VIOLATION`. Fetch the exact existing
   entry, verify it, and reconcile it to the desired state; do not silently
   create `name-2` copies.
8. **Probes go to tmp.** When experimenting, create scratch entities in a
   dedicated tmp folder/workbook, not next to the user's deliverables, and
   tell the user where the probes are.
9. **Report `request_id` on API failures.** Every `DataLensAPIError`
   carries `context.request_id` — include it whenever you report a failed
   call; it is what support needs.
10. **A persisted formula is not necessarily valid.** Dataset and Wizard
    update calls persist formula text; semantic failures may appear only when
    the chart or dataset is validated or rendered. Verify formula-dependent
    output before reporting success.
11. **Dashboard charts always get semantic item ids.** Every
    `DashboardTab.add_chart(...)` and dashboard update `.add_chart(tab=...)`
    call must pass an explicit, stable `item_id=` that describes the chart's
    business role, such as `"revenue_by_region"` or `"orders_trend"`. Never
    omit it and never use generic ids such as `"main"`, `"chart_1"`, or
    `"widget"`. Treat this id as the chart's layout primary key: use it in
    `Layout.*`, `apply_layout`, move/resize/swap/pin operations, connections,
    replacements, and removals.
12. **Never read returned data without permission.** Do not inspect, iterate,
    print, summarize, sample, validate, count, or otherwise read values returned
    by a data-returning method unless the user explicitly requested or permitted
    that handling. Building or saving a script is not permission to run it. If
    the task does not unambiguously specify what should happen to the result,
    ask whether it should be shown in chat, saved to a file, left in a saved
    script as a variable, or analyzed in code. Do not call the method or read
    its result until the user answers. A smoke test is not an exception.
13. **Wizard-owned fields use stable handles.** Construct formula locals,
    aggregated measures, and hierarchies as `WizardLocalField`,
    `WizardAggregatedMeasure`, and `WizardHierarchy`; pass the handle to the
    matching `add_*` method and reuse that same object in placeholders and
    decorations. After a fetch, resolve direct fields by saved `DatasetField`
    or exact GUID, never by a chart-field title.

## Top mistakes

| Do not | Use instead |
|---|---|
| Retry a create under a new name after `ConflictError` | Find and adopt the exact existing entry, verify it, then update it if needed |
| Delete and recreate an entity to edit it | `get` → `update` → `.execute()` |
| Assume a builder chain already persisted | Finish creates with `.build()` and updates with `.execute()` |
| Rerun a successful mutation because a later local assertion crashed | Re-fetch current state and rerun only the verifier |
| Read fields from the dataset create response | Re-fetch with `client.get.dataset(by_id=...)` |
| Treat successful formula persistence as semantic validation | Validate or render the formula-dependent result |
| Add a dashboard chart without an id, or use `main`/`chart_1` | Pass a stable semantic `item_id=`, such as `orders_trend` |
| Refer to a new Wizard-local field by its title | Create a GUID-bearing Wizard handle, add it, and reuse the same object |
| Resolve a fetched chart field by title | Keep its `DatasetField` or resolve the exact GUID with `chart.fields.by_guid(...)` |
| Guess a factory, setter, field, or enum | Use the matching `client.capabilities` inventory, builder introspection, and the relevant matrix |
| Debug by printing credentials or only the exception text | Keep tokens opaque and report `e.context.request_id` |
| Fall back to raw HTTP or private imports | Stay on the documented public SDK surface |
| Prepare `client.raw.replace` because a typed update is missing | Stop, explain the SDK boundary, and request explicit approval before constructing it |
| Call or inspect a data-returning method as a smoke test without a requested result destination | Ask whether to show it in chat, save it to a file, leave it in a saved script variable, or analyze it in code; wait for the answer |

## Common scenarios

- **Configure:** calling bootstrap → bundled preflight → resolve `ready`,
  `needs_input`, or `blocked` → construct the matching client.
- **Create:** identify the entity and chart family → build dependencies from
  left to right → persist → re-fetch and verify.
- **Get/List:** use `client.get.*` for a known id and `client.navigation` for
  discovery or pagination.
- For [entry relations](references/navigation.md#entry-relations), use
  `client.navigation.get_relations(entry_ids=[...])`. A batch combines
  results. Query each ID separately when attribution matters.
- **Links to saved objects:** when sharing SDK results, make each object's
  name or ID a clickable [DataLens UI link](references/navigation.md#object-links).
- **Chart data:** after result-handling permission, use `client.data.get_chart_data()`
  or `chart.get_chart_data()`; follow [chart data](references/chart-data.md).
- **Dashboard state:** `dashboard.get_state(hash)`, `dashboard.new_state(tab)`,
  or `state.edit()`, then `create()` and `url()`; follow
  [dashboard state](references/dashboard-state.md).
- **Revision history:** read [navigation](references/navigation.md#revision-history-on-an-entry)
  for `get_revisions()`, continuation tokens, and the SDK's temporary page-size
  cap of `200` while the published specification's limit is corrected.
- **Update:** fetch the current entity → apply the narrow update builder →
  `.execute()` once → re-fetch and verify; if verification code fails locally,
  fix and rerun only the read-only verification phase.
- **Diagnose:** classify configuration, validation, transport, or API error →
  follow the troubleshooting decision tree and report `request_id` when
  available.

## Task routing

Read this file, then follow only the references routed for the task. Chart
families may require an index, one renderer reference, and a shared lifecycle
reference; do not read unrelated files.

The packaged [`../env-specific.yaml`](../env-specific.yaml) manifest marks
files with installation-specific variants. This base `SKILL.md` is the shared
starting point even though it appears in the manifest: read it first, then the
active overlay's `SKILL.md`. For other listed paths, use the overlay's route
when it provides a replacement. In particular, an overlay-provided Editor
index replaces the public Editor subtree for that installation.

| Task involves                                                              | Read                                                                     |
|----------------------------------------------------------------------------|--------------------------------------------------------------------------|
| Installation configuration, auth, tokens, preflight states                | [references/setup.md](references/setup.md)                               |
| Object model unclear; lifecycle, errors, retries, pagination               | [references/core-concepts.md](references/core-concepts.md)               |
| Creating/updating a connection or data source                              | [references/connections.md](references/connections.md)                   |
| Creating, reading, previewing, updating, or deleting a standalone HTML page | [references/html-pages.md](references/html-pages.md)                     |
| Creating, getting, updating, running, or deleting a saved SQL query         | [references/sql-queries.md](references/sql-queries.md)                   |
| Datasets: fields, calculations, parameters, joins, RLS                     | [references/datasets.md](references/datasets.md)                         |
| Reading tables from a saved Wizard, QL, or Editor chart | [references/chart-data.md](references/chart-data.md) |
| Reading rows from a dataset                                                 | [references/dataset-data.md](references/dataset-data.md)                 |
| Writing, fixing, or reviewing a calculated field or formula                | [references/formulas/_index.md](references/formulas/_index.md)           |
| An Editor chart, a named Editor renderer, or a custom JavaScript chart or selector | [references/editor-charts/_index.md](references/editor-charts/_index.md) |
| A declarative dataset chart without a requested chart family              | [references/wizard-charts/_index.md](references/wizard-charts/_index.md) |
| A QL chart or a chart that requires direct SQL with no requested chart family | [references/ql-charts/_index.md](references/ql-charts/_index.md)         |
| Parameters across Dataset/Wizard, QL, Editor, widgets, dashboards, selectors, or chart clicks | [references/parameters.md](references/parameters.md) |
| Dashboards: tabs, widgets, selectors, layout, read model                   | [references/dashboards.md](references/dashboards.md)                     |
| DataLens access: entry ACLs, workbook/collection/shared-object roles, identity, effective checks, or ACL 404 | [references/permissions.md](references/permissions.md) |
| A picture of a saved chart or dashboard; a visual check of a result         | [references/screenshots.md](references/screenshots.md)                   |
| A dashboard link with `state=`: reading, creating, or editing saved selector values; which widgets they reach | [references/dashboard-state.md](references/dashboard-state.md) |
| Finding, listing, linking, moving, or renaming entities; revision history; containers | [references/navigation.md](references/navigation.md)                     |
| Finding dependencies (`"from"`) or dependents (`"to"`) for one or more IDs, directly or recursively | [Entry relations](references/navigation.md#entry-relations) |
| Shared connections and datasets, source-to-target bindings, or delegated access | [references/shared-entries.md](references/shared-entries.md#access-and-delegation) |
| Listing DataLens REST catalogs or selecting one for a Trino cluster (Yandex Cloud only) | [references/rest-catalogs.md](references/rest-catalogs.md)                |
| Creating, getting, listing, updating, or deleting a Yandex Cloud environment | [references/cloud-environments.md](references/cloud-environments.md) |
| Creating bucket upload/download URLs, reading object metadata, or listing bucket keys (Yandex Cloud only) | [references/cloud-environment-storage.md](references/cloud-environment-storage.md) |
| Creating, getting, listing, starting, stopping, deleting, or changing catalog membership on a managed Trino cluster; Trino resource presets (Yandex Cloud only) | [references/trino-clusters.md](references/trino-clusters.md) |
| Creating a Lakehouse Job from YAML with files or Python modules (Yandex Cloud only) | [references/lakehouse-jobs.md](references/lakehouse-jobs.md) |
| Refreshing, waiting for, or interpreting a Job/Trino/Spark/REST catalog operation (Yandex Cloud only) | [references/lakehouse-operations.md](references/lakehouse-operations.md) |
| Creating, getting, listing, starting, stopping, refreshing, or deleting a managed Spark cluster; Spark resource presets (Yandex Cloud only) | [references/spark-clusters.md](references/spark-clusters.md) |
| Submitting, getting, listing, or canceling a managed DataLens Spark application; reading Spark application log fragments (Yandex Cloud only) | [references/spark-applications.md](references/spark-applications.md) |
| Export, import, clone, copy across workbooks                               | [references/serialization.md](references/serialization.md)               |
| Any `DataLensAPIError` or unexpected SDK exception                         | [references/troubleshooting.md](references/troubleshooting.md)           |
| "Make it look good" — visual design, palettes, dashboard composition       | [references/design-guide.md](references/design-guide.md)                 |

### Formula work

Use the official DataLens documentation for formula syntax, function
signatures, examples, and data-source availability; the
[formula index](references/formulas/_index.md) routes to those pages. Keep the
skill-specific workflow narrow:

1. Inspect the live Dataset/chart and resolve exact fields and grouping.
2. Store reusable formulas in the Dataset and one-chart formulas as Wizard
   local fields.
3. Check function availability for the actual connection and deployment.
4. Mutate through the typed public SDK, re-fetch the owner, and inspect the
   stored formula.
5. Treat semantic validation/rendering as separate from successful
   `.execute()`.

### Permissions

Read the [permissions reference](references/permissions.md) and the selected
installation's overlay if applicable.

1. Resolve the exact entry and installation. Reuse verified target metadata
   or require one exact ID match from an authorized lookup.
2. Select the access model and verify the full scope of the grant. A workbook
   write can reach sibling dashboards and charts. If the available grant
   exceeds the authorized scope, explain its scope and stop before writing.
   Apply the same rule to collection ancestors, recursive folders, and linked
   dependencies. For an authorized whole-tree write, use `nested=True`. The
   SDK traverses all pages, using the server's default size if `page_size` is
   omitted. See [recursive writes](references/permissions.md#run-a-recursive-write).
3. Verify the installation's write IDs, subject types, and roles. Preserve
   opaque values and distinguish ACL IDs from role-binding identities.
4. Match the user's authorization for mutations and
   [result handling](#hard-rules). A prepare-only request produces a draft with
   zero SDK calls. Copy requires two authorized ACL snapshot reads. Run
   verification only when the user has authorized the readback and its result
   handling. In-code verification permits the minimal readback in code. Use
   `caller.get_bulk()` for actions on specific resources and
   `caller.get_root()` for creation rights at the root. Both check the
   identity authenticated by the SDK client. To inspect who has been granted
   access, read the resource's ACL or list its role assignments.
5. Attempt each authorized write once. Report the outcome the user requested.
   When reporting ACL receipts, copy diff status, or role operation `done`,
   distinguish them from observed assignments and the caller's effective
   actions. In a write-only workflow, report the acknowledgement and leave
   access unverified.
   For a stopped recursive write or an uncertain response, preserve progress and
   reconcile using scoped authorized reads before any new mutation.

## Capability stops

Treat an unsupported request as a valid stopping outcome. State the boundary
clearly; do not improvise another API surface.

Use `client.capabilities["connectors"]` and
`client.capabilities["dataset_sources"]` for data factories. For charts, select
the family first, then use
`client.capabilities["chart_factories"][family]` as the authoritative factory
list for the configured client, where `family` is `"wizard"`, `"ql"`, or
`"editor"`.

| Stop when | Required response |
|---|---|
| A data factory is absent from its capability mapping, or a chart factory is absent from `client.capabilities["chart_factories"][family]` | Report that it is unavailable on the selected installation; do not invent a factory or setter |
| The relevant chart matrix marks an operation unsupported | Use a documented alternative only when one exists; otherwise report the limitation and stop |
| The request is about browsing the web UI, embedding, or interpreting business metric values | Say that it is outside this SDK skill's scope and stop; do not disguise it as SDK automation |
| Completion would require raw HTTP, a private import, or a hand-built payload | Stop at the public SDK boundary; do not bypass it |

### Which chart family?

Honor an explicit chart family or renderer first. For an existing chart, use
its current family. An Editor chart can take a dataset or a SQL connection as
its source while staying in the Editor family.

- **Wizard** — the default for a declarative chart when a dataset can supply
  the data.
- **QL** — a chart directly over a SQL query against a connection. Use for
  ad hoc charts that need a direct query.
- **Editor** — for an explicitly requested Editor chart or a task that needs
  custom JavaScript or a specialized renderer. Check the installation's
  renderer capabilities.

Each chart-family directory has an `_index.md` routing table. For every Editor
task, read the index. Read one renderer leaf when creating a chart or touching
its tabs; also read the common lifecycle reference when reading or mutating an
existing chart.

## Errors in brief

All SDK exceptions derive from `DataLensError`.

- **Client-side** (`DataLensValidationError`, `DataLensConfigurationError`,
  `NotSupportedError`): your code or setup is wrong — fix it, never retry.
- **Empty dashboard create**: add at least one `DashboardTab` with
  `.add_tab(...)` before `.build()`; otherwise `DataLensValidationError` is
  raised before HTTP.
- **Partial recursive ACL write** (`RecursivePermissionsError`): report the
  folder, stopped page, phase, acknowledged receipts and any request ID.
  [Reconcile the affected ACLs](references/permissions.md#reconcile-a-stopped-recursive-write).
- **Server-side** (`DataLensAPIError` and typed subclasses:
  `UnauthorizedError` 401, `ForbiddenError` 403, `NotFoundError` 404,
  `ConflictError` (usually 409; unique-name conflicts may retain legacy 400),
  `LockedError` 423, `RateLimitError` 429,
  `ServerError` 5xx): inspect `e.context` — it has `status_code`, `code`,
  `message`, `details`, `request_url`, `request_id`, `request_method`, and
  `attempts`.

Decision trees per error: [references/troubleshooting.md](references/troubleshooting.md).

## Environment variables

| Variable                  | Installation | Meaning                                                            |
|---------------------------|--------------|--------------------------------------------------------------------|
| `DATALENS_OAUTH_TOKEN`    | enterprise   | OAuth token for deployments that use OAuth auth (secret; read by `OAuthAuthProvider`) |
| `DATALENS_BASE_URL`       | enterprise   | API endpoint, passed as `base_url=`                                |
| `DATALENS_INSTALLATION`   | all          | explicit installation choice: `yc` / `enterprise`                  |
| `DATALENS_ORG_ID`         | yc           | organization id for static IAM auth and fallback for `YCIAMAuthProvider` |
| `DATALENS_IAM_TOKEN`      | yc           | IAM token for static auth (secret; otherwise the `yc` CLI is used) |
| `DATALENS_YC_BIN`         | yc           | `yc` executable name or path used by `YCIAMAuthProvider` and preflight |
| `DATALENS_YC_PROFILE`     | yc           | `yc` profile used by `YCIAMAuthProvider`                           |

Explicit `OAuthAuthProvider(token=...)` and `YCIAMAuthProvider(org_id=...,
profile=...)` arguments take precedence over environment values. Empty
environment values are treated as unset.

`.env` rules: the user writes secrets; never execute or reveal the file.
Use the non-executing allowlisted reader from [references/setup.md](references/setup.md) in every process that needs its values.

## Reference map

| File                                            | Read when                                                                                          |
|-------------------------------------------------|----------------------------------------------------------------------------------------------------|
| `references/setup.md`                           | configuring the installation, interpreting preflight output, anything about auth or tokens          |
| `references/core-concepts.md`                   | you need the object model: namespaces, lifecycle, field references, retries, pagination, sentinels |
| `references/connections.md`                     | creating or editing connections to the databases                                                   |
| `references/html-pages.md`                      | standalone HTML-page CRUD, revision modes, metadata reads, preview URLs, and authoring-skill link            |
| `references/sql-queries.md`                     | Yandex Cloud saved SQL-query lifecycle, parameters, run results, and authorization                  |
| `references/datasets.md`                        | dataset creation, the fields update DSL, joins, parameters, RLS, formulas                          |
| `references/formulas/_index.md`                 | official formula documentation routing plus SDK ownership, persistence, and validation boundaries  |
| `references/wizard-charts/_index.md`            | routing to one of the wizard chart types; read before any wizard work                              |
| `references/wizard-charts/common-operations.md` | wizard lifecycle and operations shared by all wizard types                                         |
| `references/wizard-charts/operation-recipes.md` | cross-cutting wizard how-tos (filters, palettes, local fields)                                     |
| `references/wizard-charts/chart-<type>.md`      | exactly the one visualization you are building/updating                                            |
| `references/ql-charts/_index.md`                | routing to one of the types of QL visualizations                                                   |
| `references/ql-charts/common-operations.md`     | QL lifecycle: queries, params, columns                                                             |
| `references/ql-charts/chart-<type>.md`          | the one QL visualization at hand                                                                   |
| `references/editor-charts/_index.md`            | Editor mental model, exact SDK surface, and renderer routing                                         |
| `references/editor-charts/common-operations.md` | Editor lifecycle, tab replacement, serialization, and persisted-but-not-rendered diagnosis          |
| `references/editor-charts/<renderer>.md`        | one minimal working payload, the renderer's SDK contract, and exact runtime-documentation sections  |
| `references/parameters.md`                      | parameter definitions, override precedence, selectors, global/widget/action params                 |
| `references/dashboards.md`                      | building or editing dashboards; discovering existing item, selector, and chart-tab ids             |
| `references/permissions.md` | ACL edits/copy, workbook/collection roles, shared originals, identity, inheritance, effective checks and write receipts |
| `references/chart-data.md`                      | chart tables, typed results, runtime params, execution by ID, limits, and result-handling permission |
| `references/screenshots.md`                     | server-rendered PNG of a chart or dashboard, result-handling rule, tab and params, temporary link  |
| `references/dashboard-state.md`                 | saved dashboard states: format, prefixes, orphans, builder rules, `params_for`/`effects`, `url()` |
| `references/navigation.md`                      | finding, listing, and moving entries, entry relations, revision history, collections, workbooks, and folders |
| `references/rest-catalogs.md`                   | Yandex Cloud REST catalog listing and Trino catalog membership references                                           |
| `references/trino-clusters.md`                  | Yandex Cloud managed Trino clusters, resource presets, lifecycle, and catalog membership                           |
| `references/spark-clusters.md`                  | Yandex Cloud managed Spark clusters, resource presets, driver/executor pools, and lifecycle                        |
| `references/spark-applications.md`               | Yandex Cloud Spark application reads, logs, submission, and cancellation                                           |
| `references/lakehouse-jobs.md`                  | Yandex Cloud Job submission from YAML, local files, Python modules, and typed results |
| `references/lakehouse-operations.md`            | Yandex Cloud Job, Trino, Spark, and REST catalog operations, explicit refresh/wait, errors, and timeouts |
| `references/serialization.md`                   | export/import/clone via `to_file` and `client.raw`                                                 |
| `references/troubleshooting.md`                 | any API error; before retrying anything                                                            |
| `references/design-guide.md`                    | choosing visual encodings or polishing look and feel                                               |

## Bundled examples

Runnable end-to-end scripts in `examples/` (each is self-contained; run
with the root-bootstrap-resolved `PYTHON`, config via env per the table above):

- `end_to_end_dashboard.py` — connection → source → dataset → chart →
  dashboard, including the re-get-after-build step. Read it when you need
  the full sequencing.
- `dataset_fields_and_join.py` — the dataset update DSL and a two-table join.
- `advanced_dashboard_layout.py` — two-tab composition with shared selectors,
  pinned content, chart groups, layout helpers, ignore edges, preview, and
  structural plus remote-reference validation.
- `serialization_roundtrip.py` — export an entity to a file and clone it
  back via `client.raw`.
- `adopt_or_create.py` — the semantic conflict-adoption pattern (hard rule 7)
  as executable code.
