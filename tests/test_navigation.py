from __future__ import annotations

import json
from typing import get_args

import httpx
import pytest

import datalens_sdk as dl
from datalens_sdk._generated.dto import (
    CollectionContentResultDTO,
    EntryRelationsResultDTO,
    EntrySummaryReadDTO,
    GetEntriesResultDTO,
    ListDirectoryResultDTO,
    StructureEntrySummaryReadDTO,
    WorkbookEntriesResultDTO,
)
from datalens_sdk.converter.navigation import NavigationConverter
from datalens_sdk.domain.collection import Collection
from datalens_sdk.domain.dashboard import Dashboard
from datalens_sdk.domain.dataset import Dataset
from datalens_sdk.domain.folder import Folder
from datalens_sdk.domain.navigation import CollectionSummary, EntryScope, EntrySummary, WorkbookSummary
from datalens_sdk.domain.wizard_chart import WizardChart
from datalens_sdk.domain.workbook import Workbook
from datalens_sdk.errors import DataLensConfigurationError

_RELATIONS_RPC = "/rpc/getEntriesRelations"


class RecordedTransport:
    def __init__(self, routes: dict[str, list[httpx.Response] | httpx.Response]) -> None:
        self.requests: list[httpx.Request] = []
        self._routes = {
            path: list(response) if isinstance(response, list) else [response] for path, response in routes.items()
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        responses = self._routes.get(request.url.path)
        if not responses:
            return httpx.Response(404, json={"message": f"Unexpected {request.url.path}"})
        response = responses.pop(0)
        response.request = request
        return response

    def bodies(self, path: str) -> list[dict[str, object]]:
        return [json.loads(request.content) for request in self.requests if request.url.path == path]


def _client(recorder: RecordedTransport) -> dl.DataLensClientYC:
    return dl.DataLensClientYC(
        auth=None,
        base_url="https://datalens.test",
        transport=httpx.MockTransport(recorder.handler),
    )


def _entry(entry_id: str, *, name: str = "Entry", type: str = "chart_node") -> dict[str, object]:
    return {
        "entryId": entry_id,
        "scope": "widget",
        "type": type,
        "name": name,
        "key": f"folder/{name}",
    }


def _relation_page(*relations: tuple[str, str], token: str | None = None) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "relations": [
                {"entryId": entry_id, "scope": scope, "type": "", "workbookId": "workbook-1"}
                for entry_id, scope in relations
            ],
            "nextPageToken": token,
        },
    )


@pytest.mark.parametrize(
    "scope",
    [
        "dash",
        "report",
        "widget",
        "dataset",
        "folder",
        "connection",
        "compute",
        "artifact",
        "sql_query",
        "future_scope",
    ],
)
def test_entry_relation_reads_preserve_open_scope(scope: str) -> None:
    raw = {
        "relations": [{"entryId": f"{scope}-1", "scope": scope, "type": "relation"}],
        "nextPageToken": "relations-2",
    }

    dto = EntryRelationsResultDTO.model_validate(raw)
    relations, next_page_token = NavigationConverter.relations_result(raw)

    assert dto.relations[0].scope == scope
    assert relations[0].scope == scope
    assert relations[0].raw["scope"] == scope
    assert next_page_token == "relations-2"


def test_entry_summary_reads_preserve_unknown_scope_across_list_results() -> None:
    raw = {**_entry("future-1"), "scope": "future_scope"}
    collection_result = CollectionContentResultDTO.model_validate({"items": [{**raw, "entity": "entry"}]})
    collection_entry = collection_result.items[0]
    assert isinstance(collection_entry, StructureEntrySummaryReadDTO)

    entries = (
        EntrySummaryReadDTO.model_validate(raw),
        GetEntriesResultDTO.model_validate({"entries": [raw]}).entries[0],
        ListDirectoryResultDTO.model_validate({"entries": [raw], "breadCrumbs": [], "hasNextPage": False}).entries[0],
        WorkbookEntriesResultDTO.model_validate({"entries": [raw]}).entries[0],
        collection_entry,
    )

    for entry in entries:
        assert entry.scope == "future_scope"
        assert entry.raw["scope"] == "future_scope"

    domain_entries, next_page_token = NavigationConverter.get_entries_result({"entries": [raw]})
    assert domain_entries[0].scope == "future_scope"
    assert domain_entries[0].raw["scope"] == "future_scope"
    assert next_page_token is None


def test_get_entries_is_lazy_typed_and_reiterable() -> None:
    responses = [
        httpx.Response(
            200,
            json={
                "entries": [
                    {
                        **_entry("entry-1"),
                        "data": {"visualization": "line"},
                        "links": {"self": "/entries/entry-1"},
                    }
                ],
                "nextPageToken": "next-1",
            },
        ),
        httpx.Response(200, json={"entries": [_entry("entry-2")]}),
        httpx.Response(200, json={"entries": [_entry("entry-1")], "nextPageToken": "next-1"}),
        httpx.Response(200, json={"entries": [_entry("entry-2")]}),
    ]
    recorder = RecordedTransport({"/rpc/getEntries": responses})
    pager = _client(recorder).navigation.get_entries(
        ids=["entry-1", "entry-2"],
        created_by=["user-1"],
        name="Entry",
        exclude_locked=True,
        ignore_shared_entries=False,
        ignore_workbook_entries=True,
        include_data=False,
        include_links=True,
        include_permissions_info=True,
        order_by="created_at",
        order_direction="desc",
        page_size=2,
        scope="widget",
        type="chart_node",
    )

    assert recorder.requests == []
    first_traversal = list(pager)
    second_traversal = list(pager)
    assert [entry.id for entry in first_traversal] == ["entry-1", "entry-2"]
    assert [entry.id for entry in second_traversal] == ["entry-1", "entry-2"]
    assert all(isinstance(entry, EntrySummary) for entry in first_traversal)
    assert first_traversal[0].data == {"visualization": "line"}
    assert first_traversal[0].links == {"self": "/entries/entry-1"}
    assert recorder.bodies("/rpc/getEntries")[:2] == [
        {
            "pageSize": 2,
            "ids": ["entry-1", "entry-2"],
            "createdBy": ["user-1"],
            "filters": {"name": "Entry"},
            "excludeLocked": True,
            "ignoreSharedEntries": False,
            "ignoreWorkbookEntries": True,
            "includeData": False,
            "includeLinks": True,
            "includePermissionsInfo": True,
            "orderBy": {"field": "createdAt", "direction": "desc"},
            "scope": "widget",
            "type": "chart_node",
        },
        {
            "pageSize": 2,
            "ids": ["entry-1", "entry-2"],
            "createdBy": ["user-1"],
            "filters": {"name": "Entry"},
            "excludeLocked": True,
            "ignoreSharedEntries": False,
            "ignoreWorkbookEntries": True,
            "includeData": False,
            "includeLinks": True,
            "includePermissionsInfo": True,
            "orderBy": {"field": "createdAt", "direction": "desc"},
            "pageToken": "next-1",
            "scope": "widget",
            "type": "chart_node",
        },
    ]


def test_folder_list_entries_exposes_directory_pages_and_breadcrumbs() -> None:
    recorder = RecordedTransport(
        {
            "/rpc/listDirectory": [
                httpx.Response(
                    200,
                    json={
                        "entries": [_entry("entry-1")],
                        "breadCrumbs": [
                            {
                                "entryId": "folder-1",
                                "title": "Folder",
                                "path": "folder/",
                                "isLocked": False,
                                "permissions": {"read": True},
                            }
                        ],
                        "hasNextPage": True,
                    },
                ),
                httpx.Response(
                    200,
                    json={"entries": [_entry("entry-2")], "breadCrumbs": [], "hasNextPage": False},
                ),
            ]
        }
    )
    client = _client(recorder)
    folder = Folder(
        id="folder-1",
        name="Folder",
        key="folder/",
        installation="yacloud",
        _operations=client._folder_service,
    )

    pages = list(
        folder.list_entries(
            name="Entry",
            order_by="name",
            page_size=1,
            scope=("dataset", "sql_query"),
        ).pages()
    )

    assert [[entry.id for entry in page.items] for page in pages] == [["entry-1"], ["entry-2"]]
    assert pages[0].breadcrumbs[0].name == "Folder"
    assert recorder.bodies("/rpc/listDirectory") == [
        {
            "path": "folder/",
            "page": 0,
            "pageSize": 1,
            "filters": {"name": "Entry"},
            "orderBy": {"field": "name", "direction": "asc"},
            "scope": ["dataset", "sql_query"],
        },
        {
            "path": "folder/",
            "page": 1,
            "pageSize": 1,
            "filters": {"name": "Entry"},
            "orderBy": {"field": "name", "direction": "asc"},
            "scope": ["dataset", "sql_query"],
        },
    ]


def test_folder_list_entries_preserves_single_scope_filter() -> None:
    recorder = RecordedTransport(
        {"/rpc/listDirectory": httpx.Response(200, json={"entries": [], "breadCrumbs": [], "hasNextPage": False})}
    )
    folder = Folder(
        id="folder-1",
        name="Folder",
        key="folder/",
        installation="yacloud",
        _operations=_client(recorder)._folder_service,
    )

    assert list(folder.list_entries(scope="artifact")) == []
    assert recorder.bodies("/rpc/listDirectory") == [
        {"path": "folder/", "page": 0, "pageSize": 100, "scope": "artifact"}
    ]


def test_empty_directory_and_workbook_filter_sequences_are_omitted() -> None:
    recorder = RecordedTransport(
        {
            "/rpc/listDirectory": httpx.Response(
                200,
                json={"entries": [], "breadCrumbs": [], "hasNextPage": False},
            ),
            "/rpc/getWorkbookEntries": httpx.Response(200, json={"entries": []}),
        }
    )
    client = _client(recorder)
    folder = Folder(
        id="folder-1",
        name="Folder",
        key="folder/",
        installation="yacloud",
        _operations=client._folder_service,
    )
    workbook = Workbook(
        id="workbook-1",
        name="Workbook",
        installation="yacloud",
        _operations=client._workbook_service,
    )

    assert list(folder.list_entries(created_by=[], scope=[])) == []
    assert list(workbook.list_entries(scope=())) == []
    assert recorder.bodies("/rpc/listDirectory") == [{"path": "folder/", "page": 0, "pageSize": 100}]
    assert recorder.bodies("/rpc/getWorkbookEntries") == [{"workbookId": "workbook-1", "page": 0, "pageSize": 100}]


def test_collection_and_workbook_list_entries_return_canonical_summaries() -> None:
    recorder = RecordedTransport(
        {
            "/rpc/getCollectionContent": httpx.Response(
                200,
                json={
                    "items": [
                        {"entity": "collection", "collectionId": "collection-2", "title": "Child"},
                        {
                            "entity": "workbook",
                            "workbookId": "workbook-2",
                            "collectionId": "collection-1",
                            "title": "Workbook",
                        },
                        {
                            "entity": "entry",
                            "entryId": "entry-1",
                            "scope": "dataset",
                            "type": "dataset",
                            "title": "Dataset",
                        },
                    ]
                },
            ),
            "/rpc/getWorkbookEntries": httpx.Response(
                200,
                json={"entries": [_entry("entry-2", name="Workbook chart")]},
            ),
        }
    )
    client = _client(recorder)
    collection = Collection(
        id="collection-1",
        name="Collection",
        installation="yacloud",
        _operations=client._collection_service,
    )
    workbook = Workbook(
        id="workbook-1",
        name="Workbook",
        installation="yacloud",
        _operations=client._workbook_service,
    )

    collection_items = list(
        collection.list_entries(
            filter_string="report",
            mode="all",
            order_by="name",
            order_direction="desc",
            page_size=25,
        )
    )
    workbook_items = list(workbook.list_entries(scope=["widget", "dataset"], page_size=10))

    assert [type(item) for item in collection_items] == [CollectionSummary, WorkbookSummary, EntrySummary]
    assert collection_items[0].name == "Child"
    assert workbook_items[0].name == "Workbook chart"
    assert recorder.bodies("/rpc/getCollectionContent") == [
        {
            "collectionId": "collection-1",
            "mode": "all",
            "pageSize": 25,
            "filterString": "report",
            "orderField": "title",
            "orderDirection": "desc",
        }
    ]
    assert recorder.bodies("/rpc/getWorkbookEntries") == [
        {
            "workbookId": "workbook-1",
            "page": 0,
            "pageSize": 10,
            "scope": ["widget", "dataset"],
        }
    ]


def test_navigation_get_relations_traverses_shared_neighbors_once_and_excludes_all_roots() -> None:
    recorder = RecordedTransport(
        {
            _RELATIONS_RPC: [
                _relation_page(("chart-a", "widget"), ("chart-b", "widget"), ("chart-a", "widget")),
                _relation_page(("dashboard-a", "dash"), ("dashboard-b", "dash")),
                _relation_page(("dataset-a", "dataset"), ("dataset-b", "dataset")),
            ]
        }
    )
    pager = _client(recorder).navigation.get_relations(
        entry_ids=("dataset-a", "dataset-b"),
        link_direction="to",
        max_depth="all",
        include_permissions_info=False,
        page_size=20,
        scope="dash",
    )

    assert recorder.requests == []
    assert [item.id for item in pager] == ["dashboard-a", "dashboard-b"]
    assert [request.url.path for request in recorder.requests] == [_RELATIONS_RPC] * 3
    options = {"linkDirection": "to", "limit": 20, "includePermissionsInfo": False}
    assert recorder.bodies(_RELATIONS_RPC) == [
        {"entryIds": ["dataset-a", "dataset-b"], **options},
        {"entryIds": ["chart-a", "chart-b"], **options},
        {"entryIds": ["dashboard-a", "dashboard-b"], **options},
    ]


def test_navigation_get_relations_snapshots_unique_ids_in_first_seen_order() -> None:
    recorder = RecordedTransport({_RELATIONS_RPC: [_relation_page(("dataset", "dataset")) for _ in range(2)]})
    entry_ids = ["chart-b", "chart-a", "chart-b"]
    pager = _client(recorder).navigation.get_relations(entry_ids=entry_ids, scope="dataset")
    entry_ids.clear()

    assert recorder.requests == []
    payload = {"entryIds": ["chart-b", "chart-a"], "limit": 100, "scope": "dataset"}
    assert [item.id for item in pager] == ["dataset"]
    assert recorder.bodies(_RELATIONS_RPC) == [payload]
    assert [item.id for item in pager] == ["dataset"]
    assert recorder.bodies(_RELATIONS_RPC) == [payload, payload]


def test_navigation_get_relations_preserves_direct_pages_across_batches() -> None:
    entry_ids = [f"chart-{index}" for index in range(101)]
    recorder = RecordedTransport(
        {
            _RELATIONS_RPC: [
                _relation_page(("shared", "dataset"), token="next"),
                _relation_page(("a", "dataset")),
                _relation_page(("shared", "dataset"), token="next"),
                _relation_page(("b", "dataset")),
            ]
        }
    )

    pages = list(_client(recorder).navigation.get_relations(entry_ids=entry_ids, page_size=1).pages())

    assert [[item.id for item in page.items] for page in pages] == [["shared"], ["a"], ["shared"], ["b"]]
    assert [page.next_page_token for page in pages] == ["next", None, "next", None]
    first = {"entryIds": entry_ids[:100], "limit": 1}
    second = {"entryIds": entry_ids[100:], "limit": 1}
    assert recorder.bodies(_RELATIONS_RPC) == [
        first,
        {**first, "pageToken": "next"},
        second,
        {**second, "pageToken": "next"},
    ]


def test_navigation_get_relations_defaults_to_direct_neighbors() -> None:
    recorder = RecordedTransport({_RELATIONS_RPC: _relation_page(("dataset", "dataset"))})
    relation = dl.EntryRelation(id="chart", scope="widget", type="")

    (neighbor,) = _client(recorder).navigation.get_relations(entry_ids=[relation.id])

    assert isinstance(neighbor, dl.EntryRelation)
    assert neighbor.id == "dataset"
    assert recorder.bodies(_RELATIONS_RPC) == [{"entryIds": ["chart"], "limit": 100}]


@pytest.mark.parametrize("entry_ids", [None, 123, "chart", b"chart", {"chart"}, [], ["chart", ""], ["chart", 123]])
def test_navigation_get_relations_rejects_invalid_ids_before_request(entry_ids: object) -> None:
    recorder = RecordedTransport({})

    with pytest.raises(dl.DataLensValidationError, match="entry_ids"):
        _client(recorder).navigation.get_relations(entry_ids=entry_ids)  # type: ignore[arg-type]

    assert recorder.requests == []


def test_entry_objects_get_paginated_relations() -> None:
    first_page_scopes = ("dataset", "sql_query", "future_scope")
    recorder = RecordedTransport(
        {
            "/rpc/getEntriesRelations": [
                httpx.Response(
                    200,
                    json={
                        "relations": [
                            {
                                "entryId": f"{scope}-1",
                                "scope": scope,
                                "type": "relation",
                                "key": f"folder/{scope}",
                            }
                            for scope in first_page_scopes
                        ],
                        "nextPageToken": "relations-2",
                    },
                ),
                httpx.Response(200, json={"relations": []}),
            ]
        }
    )
    connection = _client(recorder).domain_connection(id="connection-1", type="postgres")

    pages = list(
        connection.get_relations(
            include_permissions_info=True,
            link_direction="from",
            page_size=20,
            scope="dataset",
        ).pages()
    )

    assert [[relation.scope for relation in page.items] for page in pages] == [list(first_page_scopes), []]
    assert [page.next_page_token for page in pages] == ["relations-2", None]
    assert [relation.raw["scope"] for relation in pages[0].items] == list(first_page_scopes)
    assert recorder.bodies("/rpc/getEntriesRelations") == [
        {
            "entryIds": ["connection-1"],
            "limit": 20,
            "includePermissionsInfo": True,
            "linkDirection": "from",
            "scope": "dataset",
        },
        {
            "entryIds": ["connection-1"],
            "limit": 20,
            "includePermissionsInfo": True,
            "linkDirection": "from",
            "pageToken": "relations-2",
            "scope": "dataset",
        },
    ]


def test_recursive_relations_use_shortest_depth_and_visit_ids_once() -> None:
    recorder = RecordedTransport(
        {
            _RELATIONS_RPC: [
                _relation_page(("dashboard", "dash"), ("chart-a", "widget"), token="next"),
                _relation_page(("chart-b", "widget"), ("dataset", "dataset")),
                _relation_page(("dataset", "dataset"), ("dashboard", "dash"), ("chart-b", "widget"), token="next"),
                _relation_page(("connection", "connection")),
            ]
        }
    )
    client = _client(recorder)
    dashboard = Dashboard(id="dashboard", data={}, _operations=client._dashboard_service)
    pager = dashboard.get_relations(link_direction="from", max_depth=2, page_size=3, include_permissions_info=True)

    pages = list(pager.pages())

    assert [[item.id for item in page.items] for page in pages] == [["chart-a"], ["chart-b", "dataset"], ["connection"]]
    assert [page.next_page_token for page in pages] == [None, None, None]
    options = {"linkDirection": "from", "limit": 3, "includePermissionsInfo": True}
    assert recorder.bodies(_RELATIONS_RPC) == [
        {"entryIds": ["dashboard"], **options},
        {"entryIds": ["dashboard"], "pageToken": "next", **options},
        {"entryIds": ["chart-a", "chart-b", "dataset"], **options},
        {"entryIds": ["chart-a", "chart-b", "dataset"], "pageToken": "next", **options},
    ]


def test_recursive_relations_filter_output_and_follow_empty_and_filtered_pages() -> None:
    recorder = RecordedTransport(
        {
            _RELATIONS_RPC: [
                _relation_page(token="next"),
                _relation_page(("dataset", "dataset")),
                _relation_page(("intermediate", "future_scope"), token="next"),
                _relation_page(),
                _relation_page(("chart", "widget")),
                _relation_page(("dashboard", "dash")),
                _relation_page(),
            ]
        }
    )
    connection = _client(recorder).domain_connection(id="connection", type="postgres")

    pages = list(connection.get_relations(link_direction="to", max_depth="all", scope="dash").pages())

    assert [[(item.id, item.scope, item.type, item.workbook_id) for item in page.items] for page in pages] == [
        [("dashboard", "dash", "", "workbook-1")]
    ]
    options = {"linkDirection": "to", "limit": 100}
    assert recorder.bodies(_RELATIONS_RPC) == [
        {"entryIds": ["connection"], **options},
        {"entryIds": ["connection"], "pageToken": "next", **options},
        {"entryIds": ["dataset"], **options},
        {"entryIds": ["dataset"], "pageToken": "next", **options},
        {"entryIds": ["intermediate"], **options},
        {"entryIds": ["chart"], **options},
        {"entryIds": ["dashboard"], **options},
    ]


def test_depth_one_relations_are_lazy_and_preserve_server_pages() -> None:
    recorder = RecordedTransport(
        {
            _RELATIONS_RPC: [
                _relation_page(("chart-a", "widget"), token="next"),
                _relation_page(("chart-a", "widget"), token="next"),
                _relation_page(("chart-a", "widget"), ("connection", "connection")),
            ]
        }
    )
    connection = _client(recorder).domain_connection(id="connection", type="postgres")
    pager = connection.get_relations(link_direction="to", max_depth=1, page_size=2)
    first = pager.pages()

    assert recorder.requests == []
    first_page = next(first)
    assert [item.id for item in first_page.items] == ["chart-a"]
    assert first_page.next_page_token == "next"
    root_payload = {"entryIds": ["connection"], "linkDirection": "to", "limit": 2}
    assert recorder.bodies(_RELATIONS_RPC) == [root_payload]

    assert [item.id for item in pager] == ["chart-a", "chart-a", "connection"]
    assert recorder.bodies(_RELATIONS_RPC) == [root_payload, root_payload, {**root_payload, "pageToken": "next"}]


@pytest.mark.parametrize("max_depth", [1, 2])
def test_relation_pagers_reject_a_repeated_cursor_on_one_entry(max_depth: int) -> None:
    recorder = RecordedTransport(
        {
            _RELATIONS_RPC: [
                _relation_page(("chart-a", "widget"), token="next"),
                _relation_page(("chart-b", "widget"), token="next"),
            ]
        }
    )
    connection = _client(recorder).domain_connection(id="connection", type="postgres")
    pages = connection.get_relations(link_direction="to", max_depth=max_depth).pages()

    assert [next(pages).items[0].id for _ in range(2)] == ["chart-a", "chart-b"]
    with pytest.raises(dl.InvalidResponseError, match=r"getEntriesRelations.*repeated nextPageToken"):
        next(pages)

    root_payload = {"entryIds": ["connection"], "linkDirection": "to", "limit": 100}
    assert recorder.bodies(_RELATIONS_RPC) == [root_payload, {**root_payload, "pageToken": "next"}]


def test_recursive_relations_propagate_child_api_errors_with_context() -> None:
    recorder = RecordedTransport(
        {
            _RELATIONS_RPC: [
                _relation_page(("dataset", "dataset")),
                httpx.Response(
                    403,
                    json={"code": "ERR.US.PERMISSION_DENIED", "message": "Access denied"},
                    headers={"x-request-id": "relations-request"},
                ),
            ]
        }
    )
    connection = _client(recorder).domain_connection(id="connection", type="postgres")
    relations = iter(connection.get_relations(max_depth="all"))

    assert next(relations).id == "dataset"
    with pytest.raises(dl.ForbiddenError) as error:
        next(relations)
    assert error.value.context.code == "ERR.US.PERMISSION_DENIED"
    assert error.value.context.request_id == "relations-request"
    assert recorder.bodies(_RELATIONS_RPC) == [
        {"entryIds": ["connection"], "limit": 100},
        {"entryIds": ["dataset"], "limit": 100},
    ]


def test_recursive_relations_batch_wide_levels_with_independent_cursors() -> None:
    chart_ids = [f"chart-{index}" for index in range(101)]
    recorder = RecordedTransport(
        {
            _RELATIONS_RPC: [
                _relation_page(*((entry_id, "widget") for entry_id in chart_ids[:100]), token="next"),
                _relation_page((chart_ids[100], "widget")),
                _relation_page(("shared-dashboard", "dash"), token="next"),
                _relation_page(("dashboard-a", "dash")),
                _relation_page(("shared-dashboard", "dash"), token="next"),
                _relation_page(("dashboard-b", "dash")),
            ]
        }
    )
    connection = _client(recorder).domain_connection(id="connection", type="postgres")
    relations = iter(connection.get_relations(max_depth=2))

    assert not recorder.requests
    assert next(relations).id == chart_ids[0]
    options = {"limit": 100}
    root_payload = {"entryIds": ["connection"], **options}
    assert recorder.bodies(_RELATIONS_RPC) == [root_payload]

    assert [item.id for item in relations] == [*chart_ids[1:], "shared-dashboard", "dashboard-a", "dashboard-b"]
    first_batch = {"entryIds": chart_ids[:100], **options}
    second_batch = {"entryIds": chart_ids[100:], **options}
    assert recorder.bodies(_RELATIONS_RPC) == [
        root_payload,
        {**root_payload, "pageToken": "next"},
        first_batch,
        {**first_batch, "pageToken": "next"},
        second_batch,
        {**second_batch, "pageToken": "next"},
    ]


@pytest.mark.parametrize("depth", [None, 0, -1, True, False, 1.0, "1", "unlimited"])
def test_relation_pagers_reject_invalid_depth_eagerly(depth: object) -> None:
    recorder = RecordedTransport({})
    connection = _client(recorder).domain_connection(id="connection", type="postgres")

    with pytest.raises(dl.DataLensValidationError, match="max_depth"):
        connection.get_relations(max_depth=depth)  # type: ignore[arg-type]

    assert recorder.requests == []


def test_relation_traversal_rejects_invalid_direction_eagerly() -> None:
    recorder = RecordedTransport({})
    connection = _client(recorder).domain_connection(id="connection", type="postgres")

    with pytest.raises(dl.DataLensValidationError, match="link_direction"):
        connection.get_relations(link_direction="both", max_depth=2)  # type: ignore[arg-type]

    assert recorder.requests == []


@pytest.mark.parametrize("scope", get_args(EntryScope))
def test_entry_relation_filters_preserve_supported_scope_payload(scope: EntryScope) -> None:
    recorder = RecordedTransport({"/rpc/getEntriesRelations": httpx.Response(200, json={"relations": []})})
    connection = _client(recorder).domain_connection(id="connection-1", type="postgres")

    assert list(connection.get_relations(scope=scope)) == []
    assert recorder.bodies("/rpc/getEntriesRelations") == [{"entryIds": ["connection-1"], "limit": 100, "scope": scope}]


def test_navigation_write_filters_reject_invalid_scopes_eagerly() -> None:
    recorder = RecordedTransport({})
    client = _client(recorder)
    folder = Folder(
        id="folder-1",
        name="Folder",
        key="folder/",
        installation="yacloud",
        _operations=client._folder_service,
    )
    workbook = Workbook(
        id="workbook-1",
        name="Workbook",
        installation="yacloud",
        _operations=client._workbook_service,
    )
    connection = client.domain_connection(id="connection-1", type="postgres")

    with pytest.raises(dl.DataLensValidationError, match="scope must be one of"):
        client.navigation.get_entries(scope="chart")  # type: ignore[arg-type]
    with pytest.raises(dl.DataLensValidationError, match="scope must be one of"):
        client.navigation.get_entries(scope=["dataset"])  # type: ignore[arg-type]
    with pytest.raises(dl.DataLensValidationError, match="scope must be one of"):
        folder.list_entries(scope=("dataset", "charts"))  # type: ignore[arg-type]
    with pytest.raises(dl.DataLensValidationError, match="scope must be one of"):
        folder.list_entries(scope=(None,))  # type: ignore[arg-type]
    with pytest.raises(dl.DataLensValidationError, match="scope must be one of"):
        workbook.list_entries(scope=["future_scope"])  # type: ignore[list-item]
    with pytest.raises(dl.DataLensValidationError, match="scope must be one of"):
        workbook.list_entries(scope=1)  # type: ignore[arg-type]
    with pytest.raises(dl.DataLensValidationError, match="scope must be one of"):
        connection.get_relations(scope="future_scope")  # type: ignore[arg-type]

    assert recorder.requests == []


@pytest.mark.parametrize("use_defaults", [True, False])
def test_supported_entry_objects_bind_relations_to_navigation(use_defaults: bool) -> None:
    recorder = RecordedTransport({_RELATIONS_RPC: [_relation_page() for _ in range(4)]})
    client = _client(recorder)
    objects = (
        client.domain_connection(id="connection-1", type="postgres"),
        Dataset(id="dataset-1", installation="yacloud", _operations=client._dataset_service),
        WizardChart(id="chart-1", installation="yacloud", _operations=client._chart_service),
        Dashboard(id="dashboard-1", data={}, _operations=client._dashboard_service),
    )

    for entry in objects:
        if use_defaults:
            assert list(entry.get_relations()) == []
        else:
            assert list(entry.get_relations(link_direction="from", scope="widget", max_depth=3)) == []

    options = {"limit": 100} if use_defaults else {"limit": 100, "linkDirection": "from"}
    assert recorder.bodies(_RELATIONS_RPC) == [
        {"entryIds": ["connection-1"], **options},
        {"entryIds": ["dataset-1"], **options},
        {"entryIds": ["chart-1"], **options},
        {"entryIds": ["dashboard-1"], **options},
    ]


def test_unbound_domain_navigation_fails_before_request() -> None:
    folder = Folder(id="folder-1", name="Folder", key="folder/")
    collection = Collection(id="collection-1", name="Collection")
    workbook = Workbook(id="workbook-1", name="Workbook")

    with pytest.raises(DataLensConfigurationError):
        folder.list_entries()
    with pytest.raises(DataLensConfigurationError):
        collection.list_entries()
    with pytest.raises(DataLensConfigurationError):
        workbook.list_entries()
