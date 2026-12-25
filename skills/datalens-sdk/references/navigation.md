# Navigation

Read this when you need to find, list, link to, move, or rename entities,
follow their relations, inspect their revision history, or manage collections,
workbooks, and folders.

For shared connections and datasets and their bindings to workbooks, read [shared-entries.md](shared-entries.md).

For ACL participants, roles and effective checks, use the
[permission-target resolution guide](permissions.md#resolve-the-permission-target-explicitly).
It reuses an existing `EntrySummary` or explicitly calls
`navigation.get_entries(ids=(entry_id,))`, checks for one exact match, and
selects a management target from container metadata. Ordinary workbook contents
use the actual `workbook_id`; shared-object roles target the original entry.
Neither an ACL 404 nor an entry class proves its access model. Permission
methods do not perform hidden metadata lookups or redirect writes.

## The container model

Two organizational schemes coexist, per installation:

- **Collections and workbooks** — a collection tree holds workbooks; a workbook holds entries (connections, datasets, charts, dashboards).
- **Folders** — a path-based directory tree (`Users/someone/reports`) that holds entries directly. Only installations with a directory tree have usable folders; check `client.capabilities["namespaces"]` before relying on them, and see [core-concepts.md](core-concepts.md) for `NotSupportedError` gating.

`Collection`, `Workbook`, and `Folder` objects are all `EntryLocation`s — pass them directly as `location=` / `collection=` / `parent=` to any create builder or `move()`, no id plumbing.

## Object links

When sharing a saved object, use its display name or ID as the link text.
Use the confirmed object ID (`.id` on the SDK object, `EntrySummary`, or
`EntryRelation`) and the route for its type. The route accepts the ID alone.

Use the browser-facing UI base URL of the selected DataLens installation.
Yandex Cloud defaults to `https://datalens.ru`. Installation overlays can
supply their own default. Use the UI base supplied for the installation when
one is known, including a configured `ui_base_url`. Trim the trailing slash
from the base and append the appropriate path.

| Object | UI path |
|---|---|
| Dashboard | `/{id}` |
| Wizard chart | `/wizard/{id}` |
| QL chart | `/ql/{id}` |
| Editor chart | `/editor/{id}` |
| Dataset | `/datasets/{id}` |
| Connection | `/connections/{id}` |
| Folder (where folder navigation is available) | `/navigation/{id}` |
| Workbook | `/workbooks/{id}` |
| Collection | `/collections/{id}` |
| Standalone HTML page | `/pages/{id}` |

For entries with `scope="widget"`, use the typed chart or its known entry
subtype to choose the chart route. If the chart family or UI base is unknown,
report the ID and use a clickable link once both are known. For a link to a
specific dashboard tab with saved selector values, use
[`state.url()`](dashboard-state.md#links-and-ui_base_url).

## Global listing: `client.navigation.get_entries()`

Returns a `Pager[EntrySummary]` over every entry visible to you, with server-side filters:

```python
pager = client.navigation.get_entries(
    ids=[...],  # exact ids
    created_by=[...],  # author filter
    name="Sales",  # name filter (narrows; do exact match client-side)
    scope="dataset",  # one EntryScope (single value; see the complete list below)
    type=None,  # entry subtype, e.g. "graph_wizard_node"
    exclude_locked=True,
    ignore_shared_entries=None,
    ignore_workbook_entries=None,  # skip entries that live inside workbooks
    include_data=None,  # populate .data
    include_links=None,  # populate .links
    include_permissions_info=None,  # populate .permissions
    order_by="name",  # "name" | "created_at"
    order_direction="asc",  # "asc" | "desc"
    page_size=100,  # default 100
)
for entry in pager:  # EntrySummary
    print(entry.id, entry.scope, entry.name, entry.workbook_id)
```

`EntrySummary` carries `.id`, `.scope`, `.type`, `.name`, `.key` (path, on folder installations), `.workbook_id`, `.collection_id`, `.created_by`/`.created_at`, `.updated_by`/`.updated_at`, `.saved_id`/`.published_id`, `.hidden`, `.is_favorite`, `.is_locked`, plus `.data`/`.links`/`.permissions` (populated only when the matching `include_*` flag is on) and `.raw`. Some listing endpoints return a path-qualified `.name` such as `Folder/Sales`; derive the display leaf with `entry.name.rsplit("/", 1)[-1]` when matching by the user-visible name.

`entry.workbook_id` identifies the workbook containing the entry. To find
that workbook's parent collection when needed, explicitly fetch
`client.get.workbook(by_id=entry.workbook_id).collection_id`. A missing
`entry.collection_id` does not mean the workbook has no parent collection.
Locating the workbook's parent does not make that collection the target of
the requested permission change.
Use metadata already obtained in this task when it establishes the target;
iterating the original pager again issues new requests.

`EntryScope` accepts `"dash"`, `"report"`, `"widget"`, `"dataset"`,
`"folder"`, `"connection"`, `"compute"`, `"artifact"`, and `"sql_query"`.
Write-side scope filters are closed to this set: an unsupported value raises
`DataLensValidationError` before a pager is created or HTTP is sent. Read-side
`.scope` remains a string so newer backend values can still be inspected.

### Pager semantics — lazy and re-iterable

A `Pager` holds a loader, not results:

- Nothing is fetched until you iterate.
- Each iteration **replays the query from page 1** with fresh HTTP calls — cheap to pass around, but not a cache; materialize with `list(pager)` if you iterate twice over live data.
- `pager.pages()` yields `Page` objects (`.items`, `.next_page_token`) when you need page granularity:

```python
for page in pager.pages():
    print(len(page.items), page.next_page_token)
```

## Listing inside a container

Each container object lists its own contents; same lazy-pager semantics:

| Call | Returns | Items |
|---|---|---|
| `folder.list_entries(...)` | `DirectoryPager[EntrySummary]` | entries in the directory |
| `collection.list_entries(...)` | `Pager[StructureSummary]` | mixed `CollectionSummary` \| `WorkbookSummary` \| `EntrySummary` |
| `workbook.list_entries(...)` | `Pager[EntrySummary]` | entries in the workbook |

```python
wb = client.get.workbook(by_id=workbook_id)
for entry in wb.list_entries(scope=["widget", "dataset"], name="Sales", order_by="name"):
    print(entry.id, entry.scope, entry.name)
# workbook filters: created_by=, name=, include_permissions_info=, order_by=,
#                   order_direction=, page_size=, scope= (EntryScope or sequence)

col = client.get.collection(by_id=collection_id)
from datalens_sdk import CollectionSummary, WorkbookSummary

for item in col.list_entries(mode="all"):  # "all" | "collections" | "workbooks" | "entries"
    kind = (
        "collection"
        if isinstance(item, CollectionSummary)
        else "workbook"
        if isinstance(item, WorkbookSummary)
        else "entry"
    )
    print(kind, item.id, item.name)
# collection filters: filter_string=, only_my=, include_permissions_info=,
#                     order_by= ("name" | "created_at" | "updated_at"), order_direction=, page_size=
```

`Folder.list_entries()` is the one that returns a `DirectoryPager`: its `.pages()` yields `DirectoryPage` objects that add `.breadcrumbs` — the chain of `DirectoryBreadcrumb` (`.id`, `.name`, `.path`) from the root down to this directory:

```python
folder = client.get.folder(by_path="Users/someone/reports")
for page in folder.list_entries(scope=("dataset", "widget"), order_by="name").pages():
    print(" > ".join(crumb.name for crumb in page.breadcrumbs))
    for entry in page.items:
        print(" ", entry.id, entry.name)
```

Folder filters are `created_by=`, `name=`, `include_permissions_info=`,
`order_by=`, `order_direction=`, `page_size=`, and `scope=` (one `EntryScope`
or a sequence of them). For both folder and workbook listings, an empty scope
sequence omits the filter.

## Finding an entity by name

Entity getters are id-only (`client.get.folder(by_path=...)` is the single path-based exception), so find-by-name is always list-then-get. The server `name=` filter narrows the listing; compare exactly on the client, then `get` by the id you found:

```python
def display_name(entry):
    return entry.name.rsplit("/", 1)[-1] if entry.name is not None else None


matches = [
    entry for entry in client.navigation.get_entries(scope="dataset", name="Sales") if display_name(entry) == "Sales"
]
if not matches:
    raise LookupError("dataset 'Sales' not found")
if len(matches) > 1:
    raise LookupError(f"{len(matches)} datasets named 'Sales'; disambiguate by workbook_id or id")
ds = client.get.dataset(by_id=matches[0].id)
```

Scope the search when you can: inside a known workbook use `wb.list_entries(name=..., scope="dataset")` instead of the global listing. The server-side `name=` filter only narrows candidates; always compare the derived display leaf exactly. This is also the adopt-on-`ConflictError` lookup (hard rule 7).

## Entry relations

Use `client.navigation.get_relations(entry_ids=[...])` to follow links from
one or more known IDs without loading the entries. An `EntrySummary` or
`EntryRelation` supplies the ID via `.id`. Pass a nonempty sequence of
nonempty strings, even for one ID. The SDK copies the IDs at call time
and removes repeats in first-seen order. Skip the call for an empty list.

Follow [hard rule 12](../SKILL.md#hard-rules) before calling the method
or consuming its results. The examples below assume authorized handling.
The returned `Pager[EntryRelation]` is lazy. Each iteration starts a fresh
traversal and sends new requests.

- Use `link_direction="from"` for dependencies of the starting entries.
- Use `link_direction="to"` for entries that use them, for example when
  assessing the impact of deleting a shared dataset.
- Omit the direction to let the server choose on each request.

```python
# Direct dependencies of one dashboard, starting from its ID
dependencies = client.navigation.get_relations(
    entry_ids=[dashboard_id],
    link_direction="from",
)

# Dashboards that use either dataset, including through intermediate charts
dashboards = client.navigation.get_relations(
    entry_ids=[sales_dataset_id, costs_dataset_id],
    link_direction="to",
    scope="dash",
    max_depth="all",
    include_permissions_info=False,
)
```

**A batch returns one combined list of related entries.** Each
`EntryRelation.id` identifies the related entry. The response provides
no starting ID or path for it. In the example, a dashboard may use sales,
costs, or both. To report results separately for each dataset, run a
lookup with one ID per dataset. To reconstruct individual edges, query each
source separately at `max_depth=1`. Result order cannot establish those edges.

### Depth and filtering

- **Direct neighbors** (default `max_depth=1`). The server applies `scope`.
  The pager preserves server order, duplicates and page tokens within each
  batch. A shared neighbor can appear in more than one batch.
- **Recursive traversal** (`max_depth=2` or greater, or `"all"`). The SDK
  starts from all IDs together and follows links breadth first. A depth
  limit counts links from the nearest starting entry. All starting IDs are
  excluded, even on cycles. Each other ID is visited at most once across
  all batches. `scope` filters only the output, so `scope="dash"` can find
  dashboards through charts. Use `max_depth=2` for up to two links or
  `"all"` to continue until no unseen entries remain.

### Request count and pagination

The SDK groups up to 100 input IDs per request at each depth. This is
an SDK batching choice. `page_size` (default 100) limits **results** per
request. `include_permissions_info` applies to every request.

A direct lookup of two IDs takes one request when the result fits on one
page. With 101 distinct IDs, the SDK sends two batches, each with its own
pagination. Recursive reads also request each new level. For example, if
the two datasets lead to charts, then dashboards with no dependents,
`max_depth="all"` takes three requests when each level fits in one batch
and one page. The last request checks the dashboards for further links.

Iterate the pager or `.pages()` to exhaustion. A direct page with
`next_page_token=None` can still be followed by another batch. Recursive
pages contain only matching entries, skip empty pages and always have
`next_page_token=None`.

A loaded `Connection`, `Dataset`, `Dashboard`, or chart bound to a client
supplies its own ID. Use `dashboard.get_relations(link_direction="from")`
or `connection.get_relations(link_direction="to", scope="dash", max_depth=3)`
without `entry_ids`. On each result, `scope` is the category and `type` is
the subtype, which can be empty. For a `Folder`, `Collection`, or `Workbook`,
use `list_entries()` to browse its contents.

## Revision history on an entry

`Connection`, `Dataset`, `Dashboard`, `HtmlPage`, and every chart family (Wizard, QL,
Editor, including `client.get.chart(...)`) expose `get_revisions()`. The
object supplies its entry id; it must be bound to a client and have an id.
`Folder`, `Collection`, `Workbook`, and navigation `EntrySummary` do not
expose this operation. If starting from a listing, use the matching ordinary
getter to obtain the object first.

After the user authorizes the result handling, list metadata without loading
every revision's contents:

```python
from datalens_sdk.domain import EntryRevision, Pager

dataset = client.get.dataset(by_id=dataset_id)
revisions: Pager[EntryRevision] = dataset.get_revisions(page_size=100)
for revision in revisions:
    print(
        revision.rev_id,
        revision.updated_at,
        revision.updated_by,
        revision.is_saved,
        revision.is_published,
    )
```

Each immutable `EntryRevision` has five required fields: `rev_id`,
`updated_at`, `updated_by`, `is_saved`, and `is_published`. The timestamp stays
an unparsed string from the API. Saved and published are independent server
flags; both can be true. Do not infer those flags from the response order.
The API does not promise sorting, a total count, or a consistent snapshot
across requests.

`get_revisions(*, page_size=200, page_token=None, rev_ids=None)` returns a
lazy, re-iterable `Pager`: constructing it sends no request, and every new
iteration starts at the configured starting token with fresh requests.
`page_size` must be an integer from 1 to 200. To filter, pass a sequence of
1–1000 strings as `rev_ids` (a single string is invalid); omit it to list the
whole history. The SDK copies that sequence when constructing the pager and
sends the same filter with each page.

The published OpenAPI specification and checked-in raw schemas currently
declare a default and maximum of `1000`. This is a known specification error:
YaTeam production has been observed to reject values above `200` with
`VALIDATION_ERROR`. Until the specification is corrected, the SDK deliberately
uses `200` as its default and maximum across installations. This server limit
has not been verified for Yandex Cloud or Enterprise; the separate `rev_ids`
limit remains 1000.

Use `.pages()` when saving progress. A page's `next_page_token` can resume a
later call using the same page size and filters:

```python
filters = ("revision-a", "revision-b")
pager = dataset.get_revisions(page_size=100, rev_ids=filters)
page = next(pager.pages())  # read one page, then pause
process(page.items)  # the user's chosen result handling
next_token = page.next_page_token
save_checkpoint(next_token)

# Resume later only when the saved next_token is non-empty:
if next_token:
    remaining = dataset.get_revisions(
        page_size=100,
        page_token=next_token,
        rev_ids=filters,
    )
```

Treat tokens as opaque strings. `None` or an empty string marks the end;
an empty page can still have a non-empty continuation token. The pager yields
a received page before checking its continuation token. If the token repeats
or forms a cycle, continuing iteration raises an SDK invalid-response error
before another request is sent. Malformed responses and API errors also remain
errors rather than becoming empty history.

Read a selected revision's contents with the existing getter:

```python
historical = client.get.dataset(by_id=dataset.id, rev_id=selected_revision_id)
# Likewise: connection, dashboard, html_page, wizard_chart, ql_chart, editor_chart, or chart.
```

Calling `historical.get_revisions()` still lists the entry's history; the
historical object's `rev_id` does not limit it. Reading a revision does not
restore or publish it.

## Collections, workbooks, folders: CRUD

```python
from datalens_sdk import EntryLocation

# create — builders, terminal .build()
col = client.create.collection(name="Team", parent=parent_col).description("...").build()
wb = client.create.workbook(name="Q3", collection=col).description("...").build()
fld = client.create.folder(name="reports", location=EntryLocation.path("Users/me")).build()
# parent= / collection= accept a Collection object, EntryLocation.collection(id), or None (root);
# folder location= accepts a Folder object or EntryLocation.path(dir_path)

# get
col = client.get.collection(by_id=col.id)
wb = client.get.workbook(by_id=wb.id)
fld = client.get.folder(by_path=fld.key)  # the one path-based getter; .key is the full path

# rename / update — rename() returns the renamed object; update needs .execute()
col = col.rename("Team 2026")
col = col.update.description("...").execute()  # workbook: same; folder update: .name() only

# delete — children first; hard rule 6 for anything you did not create this session
fld.delete()
wb.delete()
col.delete()
```

Key attributes: `Collection.parent_id`, `Workbook.collection_id`, `Folder.key` (full path) — use them to verify a create or move landed where you expected.

## Moving, and atomic move-and-rename

Containers and path-located entries expose typed move operations:

| Object | `.move()` | Destination kind |
|---|---|---|
| `Collection` | `move(location, *, name=None)` | a collection (`Collection` object or `EntryLocation.collection(id)`), or `None` for the root |
| `Workbook` | `move(location, *, name=None)` | a collection, or `None` for the root |
| `Folder` | `move(location, *, name=None)` | a path (`Folder` object or `EntryLocation.path(dir)`) |
| `Connection`, `Dataset`, charts, `Dashboard` | `move(location, *, name=None)` | a path (`Folder` object or `EntryLocation.path(dir)`) |

`name=` makes the move-and-rename atomic — one API call, no window where the object sits at the destination under the old name:

```python
wb = wb.move(target_collection, name="Q3 archived")  # move + rename in one call
fld = fld.move(EntryLocation.path("Users/me/archive"))  # keep the name
```

Every `move()` returns the updated object — rebind the variable, and verify via `parent_id` / `collection_id` / `key`. Ordinary entries keep their id and may be renamed atomically while moving between paths. Moving an ordinary entry into or out of a workbook is unsupported and raises `NotSupportedError`; use the export/clone workflow when crossing that boundary, and remember the copy gets a new id. Other wrong destination kinds raise `DataLensValidationError`, and a destination from another installation raises `NotSupportedError`.

In the folder model, an object receives its parent folder's ACL when created
or copied. [Moving it later does not automatically update that ACL](https://yandex.cloud/ru/docs/datalens/security/manage-access).
Verifying the new path therefore does not verify access. If the task requires
the destination's access policy, read the moved object's ACL, make a separate
authorized change using [permissions](permissions.md), and verify what the
server acknowledged. Do not assume the destination folder's ACL now applies.

For a path-located create or move, `name` must not contain `/` — the directory goes in the location, the leaf name in `name=`.

## Related references

- [core-concepts.md](core-concepts.md) — `EntryLocation`, `client.capabilities`, `NotSupportedError`, pagination and retry behavior
- [serialization.md](serialization.md) — export, import, and clone when entries must cross workbook or folder boundaries
- [troubleshooting.md](troubleshooting.md) — 404 on lookups, conflicts on creates, permission errors while listing
