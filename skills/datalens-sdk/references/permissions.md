# Permissions

Use `client.permissions` for explicit access operations by ID. Select the
resource's access model before choosing an API:

| Target | API |
|---|---|
| Folder-model entry, including a folder or dashboard | `entry_acl.get/modify/copy/suggest_subjects` |
| Ordinary workbook content | `workbook.list/modify` on its **workbook ID** |
| Collection roles | `collection.list/modify` |
| Roles on a shared original | Read-only through `shared_entry.list` on the original entry ID |
| Shared-object bindings and delegation | Inspect the source–target binding with [`client.shared_entries`](shared-entries.md) |
| Authenticated caller's effective actions | `effective.get_entries/get_bulk/get_root_collection` |
| Installation identity directory | `list_subjects` |

Check availability and behavior for the selected installation. Use verified
principal and role IDs from that installation. For RLS, publication, embedding,
and service roles use their own workflows. Follow the base skill's
[result-handling rule](../SKILL.md#hard-rules) before any read.

## Product documentation and SDK contract

See the Yandex Cloud [access overview](https://yandex.cloud/ru/docs/datalens/security/)
and [workbook and collection access model](https://yandex.cloud/ru/docs/datalens/security/workbooks-access).
The RPC documentation linked below describes the available payload fields.
Use the installed YaTeam overlay for its rules. For Enterprise, verify the
contract and role mapping against the intended installation.

## Resolve the permission target explicitly

An entry's type and an ACL 404 do not identify its access model or prove
deletion. ACL methods operate on the ID supplied. Reuse an `EntrySummary`
obtained for this ID and installation, or run an authorized
`client.navigation.get_entries(ids=(entry_id,))` lookup. Require **one exact
ID match**. Zero or multiple matches leave the container unknown.

| Verified metadata | Management target |
|---|---|
| `entry.workbook_id is not None` | `permissions.workbook` on that workbook ID |
| No workbook or collection ID, and a folder `entry.key` | `permissions.entry_acl` on the entry ID |
| `collection_id` without `workbook_id`, or unresolved location | Establish the model separately; do not guess an API |

A workbook grant covers the workbook. Even Limited Viewer reaches sibling
charts and dashboards in that workbook. If the user asks for only one
dashboard, explain the wider grant and stop before the workbook write. Use
verified metadata without another lookup when the target is already known.
For Yandex Cloud, see the [workbook role scope](https://yandex.cloud/ru/docs/datalens/security/roles#workbooks-roles).

A workbook's parent collection can be resolved with an authorized
`client.get.workbook(by_id=entry.workbook_id).collection_id` read when
needed. An absent `entry.collection_id` leaves the parent unknown.
Collection grants can reach nested collections and workbooks. Obtain
authorization for the entire scope before writing on an ancestor. Apply the
same check before recursive folder changes and before granting on linked
dependencies. Resolve installation-specific role and subject values separately
from the target.

On the folder model, creation or copying inherits the parent's ACL **at that
time**. Moving an entry does not refresh its ACL. Read and change the moved
entry's ACL separately if the requested outcome requires it. A folder-only
write leaves existing descendants' ACLs in place.

### Diagnose an ACL 404 without replacing the original error

After an ACL `NotFoundError`, reuse verified target metadata when available.
An authorized exact-ID navigation lookup can diagnose an unknown container.
Preserve and re-raise the original ACL exception, including status, code,
message, details, URL, and request ID. Keep the metadata or lookup failure
separate. Use the user's approved destination for the diagnostic. Permission
to inspect metadata in code allows keeping it in a variable. Displaying it
requires permission to display the result.

The example assumes the ACL read is authorized. Set
`metadata_lookup_authorized` from the user's scope. A failed lookup leaves the
container unknown. `copy` reads source and target ACLs before computing a diff,
so either read failure stops the copy. A role mutation requires a separately
verified target and authorization for its scope.

```python
from datalens_sdk import DataLensError, NotFoundError

entry_metadata = None
metadata_lookup_error = None

try:
    acl = client.permissions.entry_acl.get(entry_id=entry_id)
except NotFoundError:
    if metadata_lookup_authorized:
        try:
            matches = [entry for entry in client.navigation.get_entries(ids=(entry_id,)) if entry.id == entry_id]
            if len(matches) != 1:
                raise LookupError(f"Expected one exact ID match. Found {len(matches)}.")
            entry_metadata = matches[0]
        except (DataLensError, LookupError) as error:
            metadata_lookup_error = error
    raise  # Preserve the original ACL error and its request ID.
```

## Read and change an entry ACL

```python
acl = client.permissions.entry_acl.get(entry_id=entry_id)
can_edit = acl.editable
granted = acl.permissions.acl_view
pending = acl.pending_permissions.acl_view
```

Use the following write example for an authorized grant with a verified ACL
write ID. The write requires no ACL or directory enumeration.

```python
from datalens_sdk import EntryPermissionGrant, EntryPermissionsDiff

# Supply a verified ACL subject ID for this installation.
change = EntryPermissionsDiff(
    added=(EntryPermissionGrant(subject=verified_acl_subject, grant_type="acl_view"),),
)
receipt = client.permissions.entry_acl.modify(entry_id=entry_id, diff=change)
```

The four groups are `acl_view`, `acl_execute`, `acl_edit`, and
`acl_adm`. The product documents Execute only for **connections and
datasets**; verify the target kind before granting it. Server acceptance on
another kind does not prove a usable action.

Missing groups are empty tuples. `permissions` contains
`EntryPermissionParticipant`; `pending_permissions` contains
`PendingEntryPermissionParticipant`. Each retains `name`, `kind`,
`description`, `subject`, `requester`, `approver`, and `extras`.
Participant `name` is the ACL write ID; optional `subject.name` can be
absent. Subject metadata includes parent/cloud fields, `rls_id`, and
`source`. Pending `approver` is always `None`. Omitted granted participant
metadata (`description`, `extras`, `requester`, and `approver`) is exposed as
`None`. Supplied values and pending participants remain validated. This read is
unpaged and does not expand groups or compute
effective inherited access; navigation permission booleans are access checks,
not participant lists.

`EntryPermissionsDiff` also accepts `removed` grants and `modified`
`EntryPermissionModification` values. For a modification, `grant_type`
identifies the existing group and `new_grant_type` its replacement; keep
`new_subject=subject` to change only the level. `comment=None` omits it,
whereas `""` sends an empty comment; read-side `description` is distinct.
Each request sends one diff, including an empty `diff` object when given no
changes. A recursive traversal sends the same diff once per page. The high-level
write omits `checkType` and relies on an undocumented
server default. `nested` is the separate choice of write scope. See the
[Cloud folder write RPC](https://yandex.cloud/ru/docs/datalens/api-ref/Folder/rpcmodifyPermissions-post)
and [access request workflow](https://yandex.cloud/ru/docs/datalens/operations/permission/request).

## Change a folder and its descendants

With `nested=False`, the default, `entry_acl.modify` changes only the
specified entry. Verify the ID and model first. A recursive write uses the
same diff on the folder and its existing descendants, at every depth.
Related objects outside that folder require their own authorized grants. For
Yandex Cloud, compare [folder-only and recursive grants](https://yandex.cloud/ru/docs/datalens/operations/permission/grant#grant-folder).

### Continue a recursive write

For an authorized whole-tree grant, use `nested=True` and omit `page` and
`page_size` to use the server's default size. The SDK follows strictly advancing
ASCII decimal tokens and returns its final receipt when the response omits the
token (`next_page_token is None`).
An empty or unusable token stops traversal with the receipts gathered so far.
This example reuses the `change` defined above.

```python
receipt = client.permissions.entry_acl.modify(entry_id=folder_id, diff=change, nested=True)
```

If the installation supports a custom size and the operation calls for it,
pass a verified positive integer as `page_size`. When the call omits `page`,
the SDK follows every page at that size.

```python
receipt = client.permissions.entry_acl.modify(
    entry_id=folder_id, diff=change, nested=True, page_size=verified_page_size
)
```

For an explicitly authorized **one-page** change, pass `page`. The following
call selects the first page at the server's default size. To choose a custom
size for that single page, also pass `page_size`.

```python
receipt = client.permissions.entry_acl.modify(entry_id=folder_id, diff=change, nested=True, page=0)
```

`page` accepts a non-negative integer.
The receipt preserves `next_page_token`. `continuation_required` is true
whenever the token is present, including an empty string. A one-page receipt
acknowledges that page only. For an authorized manual traversal, start at
`page=0` and check each receipt. For a strictly advancing ASCII decimal token,
send `page=int(next_page_token)` with the same folder, diff, and page-size
setting. An omitted token completes that traversal. An unusable token calls for
reconciliation. Workbook and collection role lists use a separate string-token
flow.

### Reconcile a stopped recursive write

`RecursivePermissionsError` reports the folder `entry_id`, stopped `page`
(`None` for the initial automatic request), `phase`, earlier
`acknowledged` receipts, and the original `error`. Use the wrapper's typed
`request_id` when available. Report the cause type and any safe SDK
diagnostics. An application-defined exception can contain arbitrary text.

- In phase `page`, the write or response for that page failed. An HTTP
  error, timeout, or malformed receipt can follow a persisted change.
- In phase `continuation`, the current page returned a receipt. It is included
  in `acknowledged`. The next page was never dispatched.
- In manual mode, keep the earlier receipts yourself. The current request
  raises its ordinary error or returns a receipt whose token you must check.

Report what each receipt acknowledges. Use scoped, authorized ACL reads to
identify affected entries and reconcile outstanding changes. Reuse an existing
authorization if it covers those reads. Proceed with a new mutation only after
reconciliation and an explicit next write plan. See
[troubleshooting](troubleshooting.md#recursivepermissionserror-in-folder-writes).

## Copy permissions between entries

Clarify an unspecified copy request. `mode="replace"` computes the changes
between the source and target granted ACL snapshots, including removal of
target-only grants such as administrators. Require explicit replace intent.
`mode="merge"` adds missing source grants without explicit removals. Both
are best-effort snapshot operations: the service can normalize stored levels
and concurrent changes can affect the result.

Both modes read the source and target ACLs before a possible write. Stop
before calling `copy` if either read is outside the authorized scope. The
SDK rejects identical IDs before HTTP. By default a copy to a folder covers
only the target folder entry, in the same installation and organization.

With explicit authorization for the entire target folder tree, pass `nested=True`.
The SDK computes one diff from the two snapshots and sends it once per page
to the target folder and its descendants using the same
[pagination](#continue-a-recursive-write) as `modify()`.
Descendant-only grants are outside the comparison. A descendant that
lacks the old grant needed for a level change can cause a partial write.
`copy()` returns an `EntryPermissionsCopyResult`. Its `.modification`
contains the final receipt if the write completes. An empty diff yields
`.modification is None` and sends no write. Validation and snapshot-read
errors propagate normally. A failure during recursive write traversal raises
`RecursivePermissionsError` with the receipts acknowledged so far.

```python
result = client.permissions.entry_acl.copy(
    source_entry_id=source_entry_id,
    target_entry_id=target_entry_id,
    mode="merge",  # Use for an explicitly additive request with both reads authorized.
    nested=True,  # Include descendants when the entire target folder tree is authorized.
)
if result.modification is None:
    copy_summary = "The folder diff was empty. No ACL write was sent."
else:
    copy_summary = f"Final write receipt reported {result.modification.result!r}."
```

The comparison uses stored pairs of participant `name` and ACL level.
Pending requests and participant descriptions/comments are excluded.
Replace pairs levels for the same subject in ACL field order (`acl_view`,
`acl_execute`, `acl_edit`, `acl_adm`) and sends surplus additions and removals.
Identical root ACLs produce an empty diff even when descendant ACLs differ.
A merge can also produce an empty diff when the target folder already has all
source grants plus additional grants. The result describes the computed diff
and the write receipt. Exact descendant ACLs require separate verification.

Exact equality or preservation of every stored grant pair requires a
verified achievable plan. Use authorized snapshots to define the expected
pairs before writing. If a known normalization conflicts with the requested
pairs, stop before the write and explain the conflict. After the write,
compare the expected pairs to authorized readbacks of every relevant target,
including every relevant grant level for each subject. Report the
observed comparison. A mismatch or failed or unauthorized readback leaves
the exact outcome unresolved. An acknowledgement can coexist with different
stored grants. See the installed overlay for the YaTeam normalization rules.

## Resolve identities and role IDs

`entry_acl.suggest_subjects(search_text=...)` returns ACL candidates.
For role identities, `list_subjects(search=..., subject_type=..., language=...,
filter=..., page_size=...)` returns a lazy `Pager[DirectorySubject]` over the
installation directory, not resource membership. `filter` has
server-specific syntax; use only verified expressions. `None`
omits a parameter while `""` sends it.

Binding `subject_claims`, directory subjects, and write
`RoleSubject(id=..., type=...)` have different type vocabularies. Never
lowercase read enums, use display names/email as IDs, or automatically convert
a read identity to a write identity. Obtain the exact write ID/type **and
resource-specific role ID** from a verified installation mapping or explicit
verified caller input. A read role's occurrence does not define its meaning on
another resource.

For an ACL grant with a verified write ID, pass that opaque ID unchanged.
If validating it with an authorized `suggest_subjects` call, require one
candidate whose nonempty `name` exactly matches the verified ID. For a login,
corroborate a single suggestion against a trusted installation mapping or
obtain the verified ACL write ID from the caller. A login and ACL write ID
can differ. A matching display `title`, similar login, or uncorroborated
candidate leaves the identity unresolved. Ask for the verified value and stop
before writing. Keep the ACL `name` distinct from a role's write
`RoleSubject` ID/type.

Yandex Cloud documents `datalens.workbooks.limitedViewer` for charts,
dashboards, and reports, and `datalens.workbooks.viewer` for all workbook
objects. Choose the needed scope; these product labels do not verify RPC role
IDs, especially on another installation. A Yandex Cloud service role is a
separate prerequisite to object access. Confirm it through an authorized
source or report it unverified. An object grant alone does not prove usable
service access. Yandex Cloud recommends assigning workbook and collection
roles only through the DataLens UI. For an authorized SDK workflow, use the
verified RPC role and subject values for the target installation. See the
[Yandex Cloud role documentation](https://yandex.cloud/ru/docs/datalens/security/roles#workbooks-roles).

## List and change workbook or collection roles

```python
assignments = tuple(
    client.permissions.workbook.list(
        workbook_id=workbook_id,
        include_inherited=True,
    )
)
```

Use the write example after verifying scope and write inputs. Use only the
write example when the user has authorized the grant and supplied the inputs.

```python
from datalens_sdk import RoleBindingDelta, RoleSubject

receipt = client.permissions.workbook.modify(
    workbook_id=workbook_id,
    deltas=(
        RoleBindingDelta(
            action="ADD",
            role_id=verified_role_id,
            subject=RoleSubject(id=verified_subject_id, type=verified_subject_type),
        ),
    ),
)
```

Use `collection.list/modify(collection_id=...)` for collections. See the
[Cloud workbook write RPC](https://yandex.cloud/ru/docs/datalens/api-ref/Workbook/rpcupdateWorkbookAccessBindings-post)
and [Cloud collection write RPC](https://yandex.cloud/ru/docs/datalens/api-ref/Collection/rpcupdateCollectionAccessBindings-post).

Use `shared_entry.list(entry_id=...)` with the original ID to read its roles.
The SDK surface for original-object roles is read-only. Stop before any
mutation when asked to change them. A separately authorized change to a
binding or delegation uses `client.shared_entries` with the verified source
and the verified target, including the consuming workbook ID for a workbook
binding. See the
[Cloud shared-object rules](https://yandex.cloud/ru/docs/datalens/security/workbooks-access-advanced).
Use the
[shared entries guide](shared-entries.md#access-and-delegation) to inspect
whether a workbook uses the original through a delegated binding. List items
retain `subject_claims`, direct `access_bindings`, and
`inherited_access_bindings`. Each binding has a `role_id` and nullable
`inherited_from`; an absent origin is unknown, and a present one may be a
distant ancestor. Changing that ancestor requires authority for its wider
scope. `include_inherited=None` omits the field; `False` explicitly sends
it.

Run the listing example only with authorization to handle those assignments.
Keep unrelated subjects out of the report.

These lists use lazy pagers. Constructing the pager makes no HTTP call.
Iterate the pager for individual assignments or advance one `.pages()`
iterator for page-level processing. Each page exposes its string
`next_page_token` for diagnostics, and the SDK passes it to the next request.
An empty page can have a successor. Each new traversal starts from the first
page. Resuming from a saved token is unavailable through these methods.

Report a later-page error with its original diagnostics and mark the audit
incomplete. Listing does not give an atomic snapshot or expand groups. Use
the server default or a verified practical integer `page_size` for audits.
`page_size=1` is useful for pagination tests but can mean one RPC per subject.
The SDK imposes no local page-size range.

For removal, use `action="REMOVE"` with the exact direct binding subject
and role. Deltas retain order and duplicates. Removing a direct grant need
not revoke inherited, group, or shared access. Do not modify an ancestor to
remove a child's inherited row without authority for that ancestor.

`DataLensOperation` retains `id`, `description`, `created_by`,
`created_at`, `modified_at`, opaque `metadata`, and `done`; timestamps
retain string `seconds` and optional `nanos`. `done=False` reports unfinished and `done=True` reports completed.
The schema carries no separate success or failure result. When reporting the
receipt, distinguish its state from directly observed assignments and from
inherited, group, or delegated access. An authorized readback can check the
intended binding. A write-only workflow reports the acknowledgement and
leaves access unverified.

## Effective actions, dependencies, and write outcomes

`effective.get_entries(entry_ids=...)`, `get_bulk(entry_ids=...,
workbook_ids=..., collection_ids=...)`, and `get_root_collection()` report
actions for the **authenticated caller**. See the
[Cloud effective permissions RPC](https://yandex.cloud/ru/docs/datalens/api-ref/Permissions/rpcgetPermissionsBulk-post).
Bulk results keep
separate `entries`, `workbooks`, and `collections` maps even for equal
IDs. Distinguish an `EffectivePermissionError` such as explicit
`NOT_FOUND`, an omitted ID, a present projection without `permissions`
(or an entry projection without `full_permissions`), and an actual `False` flag.
A bulk entry's `full_permissions` retains the returned shape. Inspect
`FullEntryEffectivePermissions` for shared-entry actions such as `view` and
`SharedObjectEffectivePermissions` for shared-object actions such as `get` and
`use`. The entry, workbook, and collection effective projections that expose
copy use `copy_`, with the wire field `copy`. For example, when the caller
has authorized this check:

```python
from datalens_sdk import (
    BulkEntryEffectivePermissionResult,
    CollectionEffectivePermissionResult,
    FullEntryEffectivePermissions,
    WorkbookEffectivePermissionResult,
)

bulk = client.permissions.effective.get_bulk(
    entry_ids=(entry_id,), workbook_ids=(workbook_id,), collection_ids=(collection_id,)
)
entry_result = bulk.entries.get(entry_id)
workbook_result = bulk.workbooks.get(workbook_id)
collection_result = bulk.collections.get(collection_id)
if isinstance(entry_result, BulkEntryEffectivePermissionResult) and isinstance(
    entry_result.full_permissions, FullEntryEffectivePermissions
):
    entry_copy = entry_result.full_permissions.copy_
if isinstance(workbook_result, WorkbookEffectivePermissionResult) and workbook_result.permissions is not None:
    workbook_copy = workbook_result.permissions.copy_
if isinstance(collection_result, CollectionEffectivePermissionResult) and collection_result.permissions is not None:
    collection_copy = collection_result.permissions.copy_
```

The SDK does not derive effective actions from ACLs or bindings. Each supplied
bulk ID list must have 1–1000 IDs; `None` omits it. Omitting all three sends
`{}` but promises no useful result. `get_entries` accepts an empty list and
returns `{}` locally. It has no such bulk limit.
For a collection, `browse` reports whether the caller can traverse it as a
transit node; `view` separately reports whether the collection itself can be
viewed. Preserve the distinction when deciding whether to navigate to a
descendant.

[Recursive ACL writes](#change-a-folder-and-its-descendants) follow folder
containment. Dashboard access may require separate rights to charts, datasets,
and connections. Use already verified links or authorized
`dashboard.get_relations(link_direction="from")` results. A linked chart in
another folder lies outside recursive scope. Check authority for each target
and issue only separately authorized grants.
Report acknowledged direct changes and unresolved dependencies or pending requests.

For a shared connection or dataset, check the relationship and its delegation
in the [shared entries guide](shared-entries.md#access-and-delegation). Check
the role assignments on the original only where the access path requires them.

Attempt each permission write once. A post-dispatch timeout, malformed HTTP
200, or opaque 5xx can leave the outcome unknown: preserve error details,
reconcile with authorized reads, and stop further writes until the result is
reconciled and a new write plan is explicit. A user request to verify in code
permits the minimal ACL or binding readback in that form. Reuse authorization
that already covers reconciliation. Report each operation and observation
separately and omit unrelated assignments and directory entries. Bound any
read-propagation retry to valid stale states. A 403, validation error,
malformed response, or 500 leaves the read incomplete.
Invalid arguments raise `DataLensValidationError` before HTTP. DTO validation
failures in `entry_acl.get()` and `.modify()` raise `InvalidResponseError`.
DTO validation failures in `entry_acl.suggest_subjects()` and other permission
operations raise `DTOValidationError`. When `effective.get_entries()` requests
one or more IDs, an empty body, JSON `null`, or any other non-object body
raises `InvalidResponseError`. A literal `{}` is a valid result. These
errors use synthetic 502 status. With SDK transport,
`context.response_status_code` preserves the original HTTP status. The
context includes the request URL and any supplied request ID. With an
injected client, report only metadata available to the SDK. See
[troubleshooting](troubleshooting.md).
