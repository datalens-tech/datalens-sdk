# Shared entries

Connections and datasets created in a collection are shared entries. Use their existing create and get methods, passing `EntryLocation.collection(collection_id)` when creating them.

## Access and delegation

| What to inspect | SDK method |
|---|---|
| Which dataset or workbook uses a shared source and whether the binding delegates access | `client.shared_entries.list()` or `.get_delegation()` |
| Direct and inherited role assignments on the original shared object | `client.permissions.shared_entry.list(entry_id=original_id, include_inherited=True)` |
| Role assignments on the consuming workbook | `client.permissions.workbook.list(workbook_id=workbook_id, include_inherited=True)` |
| Actions the authenticated caller can take | [`client.permissions.effective`](permissions.md#effective-actions-dependencies-and-write-outcomes) |

A binding identifies the source–target relationship. With delegation enabled,
the original object's access check is skipped for use through that binding in
the target context. With delegation disabled, the recipient also needs access
to the original. Access to the consuming workbook is still required. Changing
delegation affects use through that binding. It does not change role
assignments on either object.

For a workbook that uses a shared dataset backed by a shared connection,
inspect both the dataset-to-workbook binding and the connection-to-dataset
binding. For the latter, pass `binded_workbook_id=workbook_id` to
`get_delegation()` when checking the workbook context.

```python
dataset_use = client.shared_entries.get_delegation(
    source_id=dataset_id,
    target_id=workbook_id,
)
connection_use = client.shared_entries.get_delegation(
    source_id=connection_id,
    target_id=dataset_id,
    binded_workbook_id=workbook_id,
)
```

Inspect `.is_delegated` for each edge. If an edge requires access to the
original, read role assignments for that edge's source ID. The SDK exposes
role reads on the original. A binding, its delegation flag, and a role
assignment each describe part of the access path. Use the
[permissions guide](permissions.md) for role changes and effective access
checks. Obtain separate authorization before changing a binding or delegation
as part of an access request.

## Manage bindings

Use `client.shared_entries` to bind a shared connection to a shared dataset, or a shared connection or dataset to a workbook:

```python
binding = client.shared_entries.bind(
    source_id=connection.id,
    target_id=workbook.id,
    delegation=True,
)
assert binding.is_delegated
```

### List bindings

Run this example when the user has authorized reading and displaying the bindings.
Follow [hard rule 12](../SKILL.md#hard-rules) when handling the results.

```python
for target in client.shared_entries.list(entry_id=connection.id, entry_as="source"):
    print(target)
```

### Update delegation

```python
client.shared_entries.update(source_id=connection.id, target_id=workbook.id, delegation=False)
```

### Remove a binding

```python
client.shared_entries.unbind(source_id=connection.id, target_id=workbook.id)
```

`list` accepts `entry_as="source"` or `"target"`, `mode="all"`, `"workbooks"`, or `"entries"`, an optional `filter_string`, and `page_size` from 1 to 200.

Pass `include_permissions_info=True` to `list` to request the action flags
returned for each entry or workbook in the listing. An entry has
`SharedEntryBindingEntryPermissions`, and a workbook has
`SharedEntryBindingWorkbookPermissions`. Both expose Boolean attributes such
as `copy_` (JSON `copy`) and `view`. Entries also expose
`create_entry_binding`, and workbooks expose `publish`. `permissions` is
`None` when the API omits it. Use the role namespaces above to list assignees and
the origins of inherited grants.
