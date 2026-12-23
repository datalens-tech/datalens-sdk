# Public Editor charts

Confirm the requested factory in
`client.capabilities["chart_factories"]["editor"]`.

## Stable mental model

1. Select a factory for a new chart; use `chart.wire_type` for an existing
   chart. An update cannot change the renderer.
2. Editor tab setters accept complete tab sources. A setter replaces that tab;
   preserve every untouched or unknown tab.
3. Tab code runs on the server. Functions wrapped with `Editor.wrapFn` run in a
   restricted browser sandbox and cannot close over surrounding variables.
4. Use the SDK matrix below to check which tabs the typed SDK can write for
   each renderer and installation. If a documented tab is absent from the
   matrix for the selected renderer and installation, report that the SDK
   cannot write it. Do not invent a setter or a raw request. Follow the
   runtime documentation for JavaScript format and behavior.
5. Re-fetching verifies stored tab text only. Without UI or browser evidence,
   report "persisted; rendering not verified".

## Format tab content

Use the documented format of every tab you create or edit. Apply these
JavaScript conventions to all code tabs supported by the renderer, including
`Sources`, `Prepare`, `Params`, `Controls`, `Activities`, and
renderer-specific tabs such as `Config`.

Use four spaces per indentation level, single quotes, semicolons, and one
statement per line for new JavaScript tabs. Expand nontrivial nested objects
and arrays. Use descriptive names and separate imports, transformations, and
exports with blank lines. Keep simple literals such as `module.exports = {};`
compact. Match the tab's conventions on a narrow edit. If Prettier is already
available, format the JavaScript with `tabWidth: 4`, `singleQuote: true`, and
`semi: true`.

Pass the formatted tab content to the SDK with real line breaks, including
when it is embedded in Python. Keep `Meta` as valid JSON and indent nontrivial
nested structures for readability. Use the renderer reference for required
exports and empty placeholders.

## Choose a source

Use `buildSource` from `libs/dataset/v2` for rows whenever an existing dataset
can supply the required data. Avoid internal DataLens backend URLs for dataset
row requests. Consider SQL only if documented dataset features cannot
express the required query and a compatible database connection is available.
Explain which requirement the dataset cannot meet before choosing SQL.

| Input | What to write in `Sources` |
|---|---|
| Literal or static content | Use the renderer leaf's empty-source value. |
| Existing dataset rows | Use `buildSource` with the linked dataset ID and the exact titles of the needed fields. [Dataset source](https://yandex.cloud/ru/docs/datalens/charts/editor/tabs#sources-dataset) |
| Query beyond documented dataset features, with a compatible database connection | Use `qlConnectionId` and `data.sql_query`. Follow the SQL example for the response shape. [SQL source](https://yandex.cloud/ru/docs/datalens/charts/editor/tabs#sources-database), [SQL quickstart](https://yandex.cloud/ru/docs/datalens/charts/editor/quickstart/from-database) |
| Existing API Connector | Use `apiConnectionId`, a relative `path`, and the documented method and body. Follow the connector example for the response shape. [API Connector source](https://yandex.cloud/ru/docs/datalens/charts/editor/tabs#sources-api-connector), [API Connector quickstart](https://yandex.cloud/ru/docs/datalens/charts/editor/quickstart/from-api-connector) |

Declare each linked dataset or connection in `Meta.links` and resolve its
alias with `Editor.getId(alias)` in `Sources`. Omit `meta` when there are no
linked DataLens objects. Export each source under a named key. Use the source
sections above for declarations. For SQL and API Connector responses, read
`Editor.getLoadedData()[sourceKey]` and follow the source-specific shape in
the quickstart. Use the
[`Editor.getLoadedData()` reference](https://yandex.cloud/ru/docs/datalens/charts/editor/methods#get-loaded-data)
for loaded response shapes.

### Linked datasets

For example, set `Meta` to `{"links": {"salesDataset": "ds-sales"}}`, using the
actual dataset ID. Here `salesDataset` identifies the link and `sales` names
the query result. Read the dataset definition if the field titles are unknown.

```javascript
const {buildSource} = require('libs/dataset/v2');

module.exports = {
    sales: buildSource({
        datasetId: Editor.getId('salesDataset'),
        columns: ['Region', 'Revenue'],
    }),
};
```

In a chart's `Prepare` tab, load `const Dataset = require('libs/dataset/v2');`
and use `Dataset.getDatasetRows({datasetName: 'sales'})`. Pass the exported
`Sources` key as `datasetName`, then map the rows to the renderer's export.
For a dataset-backed selector, consume the named source in
[`Controls`](selector.md#dataset-backed-controls).
Use the [dataset quickstart](https://yandex.cloud/ru/docs/datalens/charts/editor/quickstart/from-dataset)
for the complete chart example.

When editing `Sources`, keep source keys, linked objects, and query behavior
unless the task calls for changing them. Check every consumer, including
`Prepare` and `Controls`. If the response shape changes, including during a
migration from a legacy dataset URL to `buildSource`, update affected consumers
in the same saved revision.

## Route the task

| Task | Read |
|---|---|
| Create a chart | its leaf in the matrix below |
| Update or publish tab content | [common-operations.md](common-operations.md), then its leaf selected by `chart.wire_type` |
| Publish an existing revision | [common-operations.md](common-operations.md#revision-modes-and-publication) |
| Read, rename, relate, delete, export, or diagnose | [common-operations.md](common-operations.md) |

## SDK renderer matrix

Every listed tab method is available on both create and update for that
`wire_type`. All accept `str`. Pass `None` to `activities` to omit that tab
from the replacement payload.

| Factory | `chart.wire_type` | Use for | SDK tab methods on both installations | Additional tabs on Yandex Cloud and Enterprise 26.11.0 | Renderer leaf |
|---|---|---|---|---|---|
| `advanced_chart` | `advanced-chart_node` | custom HTML or SVG | `controls`, `meta`, `params`, `prepare`, `sources` | `activities` | [advanced-chart.md](advanced-chart.md) |
| `gravity_charts` | `d3_node` | general charts | `activities`, `config`, `controls`, `meta`, `params`, `prepare`, `sources` | | [gravity-charts.md](gravity-charts.md) |
| `markdown` | `markdown_node` | formatted text | `controls`, `meta`, `params`, `prepare`, `sources` | | [markdown.md](markdown.md) |
| `selector` | `control_node` | parameter controls | `activities`, `controls`, `meta`, `params`, `sources` | | [selector.md](selector.md) |
| `table` | `table_node` | explicit tables | `activities`, `config`, `controls`, `meta`, `params`, `prepare`, `sources` | | [table.md](table.md) |

Use the renderer requested by the user or identified by `chart.wire_type`.
Never translate a payload or migrate a chart to another renderer silently;
create a separate chart only with the user's agreement.

## Runtime documentation router

| Need | Authoritative section |
|---|---|
| Tab order and server/browser execution | [Editor tabs](https://yandex.cloud/ru/docs/datalens/charts/editor/tabs) |
| Linked object aliases | [Meta](https://yandex.cloud/ru/docs/datalens/charts/editor/tabs#meta) |
| Defaults and overrides | [Params](https://yandex.cloud/ru/docs/datalens/charts/editor/tabs#params) |
| Dataset, SQL, or API Connector data | [Sources](https://yandex.cloud/ru/docs/datalens/charts/editor/tabs#sources) |
| Data transformation | [Prepare](https://yandex.cloud/ru/docs/datalens/charts/editor/tabs#prepare) |
| Chart-local controls | [Controls](https://yandex.cloud/ru/docs/datalens/charts/editor/tabs#controls) |
| Activities | [Activities](https://yandex.cloud/ru/docs/datalens/charts/editor/tabs#activities) |
| Read loaded data | [`Editor.getLoadedData()`](https://yandex.cloud/ru/docs/datalens/charts/editor/methods#get-loaded-data) |
| Read parameters | [`Editor.getParams()`](https://yandex.cloud/ru/docs/datalens/charts/editor/methods#get-params) |
| Browser handlers and sandbox | [`Editor.wrapFn`](https://yandex.cloud/ru/docs/datalens/charts/editor/methods#wrap) |
| Source size and execution limits | [Editor data sources](https://yandex.cloud/ru/docs/datalens/charts/editor/sources#limits) |

Public Editor charts have no typed create, read, or update `secrets` field.
Manage secret bindings in the DataLens UI.
