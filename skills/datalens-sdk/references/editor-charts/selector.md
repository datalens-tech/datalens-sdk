# Public Selector

Factory: `client.create.editor_chart.selector`.
`chart.wire_type`: `control_node`.
Supported create/update tab methods: `activities(str | None)`, `controls(str)`, `meta(str)`,
`params(str)`, `sources(str)`. There is no `prepare` setter.

## Minimal payload

```python
from datalens_sdk import EntryLocation

EMPTY = "module.exports = {};\n"
PARAMS = "module.exports = {region: ['North']};\n"
CONTROLS = """\
const regions = ['North', 'West', 'South', 'East'];

module.exports = {
    controls: [
        {
            type: 'select',
            param: 'region',
            label: 'Region',
            content: regions.map((value) => ({title: value, value})),
            multiselect: false,
            searchable: false,
            width: '100%',
        },
    ],
};
"""


def build_minimal(client, *, location: EntryLocation):
    return (
        client.create.editor_chart.selector(name="Selector", location=location)
        .sources(EMPTY)
        .params(PARAMS)
        .controls(CONTROLS)
        .description("Selector Editor chart")
        .build()
    )
```

Literal values need no linked object, so this smoke test omits `meta`. Route
control variants to [Controls](https://yandex.cloud/ru/docs/datalens/charts/editor/widgets/controls#controls)
and [common fields](https://yandex.cloud/ru/docs/datalens/charts/editor/widgets/controls#common-fields).

Every setter replaces a complete tab. Re-fetching verifies stored text.
See [_index.md](_index.md) and [common-operations.md](common-operations.md).

For Activities code and execution restrictions, follow the
[Activities documentation](https://yandex.cloud/ru/docs/datalens/charts/editor/tabs#activities).

## Dataset-backed controls

Follow the [linked dataset workflow](_index.md#linked-datasets) to configure
`Meta` and `Sources`. In `Controls`, read the named response with
`Editor.getLoadedData()[sourceKey]`. Follow the documented
[dataset response shape](https://yandex.cloud/ru/docs/datalens/charts/editor/methods#get-loaded-data)
and map the values to select options with string `title` and `value`.
On a controls-only refresh with `updateControlsOnChange`, set `ui: true` on
the sources that must refresh.
[Controls contract](https://yandex.cloud/ru/docs/datalens/charts/editor/widgets/controls#common-fields)
