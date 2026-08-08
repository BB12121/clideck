from __future__ import annotations

from typing import Any

import pytest

from agent_console.zotero_sync import ZoteroCollectionSync, ZoteroWebConfig


def web_config() -> ZoteroWebConfig:
    return ZoteroWebConfig(
        library_type="user",
        library_id="12345",
        api_key="secret-for-test",
        base_url="https://api.zotero.test",
    )


def remote_item(
    key: str,
    title: str,
    *,
    doi: str = "",
    collections: list[str] | None = None,
    version: int = 1,
) -> dict[str, Any]:
    return {
        "key": key,
        "version": version,
        "library": {"type": "user", "id": 12345},
        "data": {
            "key": key,
            "version": version,
            "itemType": "journalArticle",
            "title": title,
            "DOI": doi,
            "url": "",
            "extra": "",
            "creators": [],
            "collections": collections or [],
        },
    }


def remote_attachment(key: str, parent_key: str, url: str) -> dict[str, Any]:
    return {
        "key": key,
        "version": 1,
        "data": {
            "key": key,
            "version": 1,
            "itemType": "attachment",
            "parentItem": parent_key,
            "linkMode": "linked_url",
            "title": "PDF 原文",
            "url": url,
            "contentType": "application/pdf",
        },
    }


def test_unconfigured_sync_reports_safe_bibtex_fallback():
    sync = ZoteroCollectionSync(ZoteroWebConfig(), RecordingTransport())

    status = sync.status()

    assert status["can_write"] is False
    assert status["write_mode"] == "bibtex_import"
    assert "页面中填写" in status["write_reason"]
    with pytest.raises(RuntimeError, match="User ID"):
        sync.sync({}, [])


def test_frontend_credentials_are_verified_persisted_and_can_be_cleared(monkeypatch):
    monkeypatch.delenv("CLIDECK_ZOTERO_USER_ID", raising=False)
    monkeypatch.delenv("CLIDECK_ZOTERO_LIBRARY_ID", raising=False)
    monkeypatch.delenv("CLIDECK_ZOTERO_API_KEY", raising=False)
    transport = RecordingTransport()
    store = MemoryCredentialStore()
    sync = ZoteroCollectionSync(ZoteroWebConfig(), transport, store)

    configured = sync.configure("20039969", "private-key-123456")

    assert configured["can_write"] is True
    assert configured["web_library_id"] == "20039969"
    assert configured["credential_source"] == "local_settings"
    assert configured["credential_protection"] == "memory_test"
    assert configured["credentials_persisted"] is True
    assert "private-key-123456" not in repr(configured)
    assert store.value["api_key"] == "private-key-123456"
    assert transport.calls[0][:2] == ("GET", "/items/top?limit=1")

    cleared = sync.clear_credentials()
    assert cleared["can_write"] is False
    assert store.value == {}


def test_preview_reuses_collection_and_deduplicates_remote_and_local_items():
    transport = RecordingTransport(
        collections=[
            {
                "key": "COLL1234",
                "data": {"key": "COLL1234", "name": "Agent Memory", "parentCollection": False},
            }
        ],
        items=[
            remote_item("INCOLL01", "Already filed", doi="10.1/filed", collections=["COLL1234"]),
            remote_item("TOADD001", "Remote paper", doi="10.1/remote"),
        ],
        attachments=[remote_attachment("PDF00001", "INCOLL01", "https://papers.test/filed.pdf")],
    )
    sync = ZoteroCollectionSync(web_config(), transport)
    papers = [
        {"id": 1, "title": "Already filed", "doi": "10.1/filed", "pdf_url": "https://papers.test/filed.pdf#page=1"},
        {"id": 2, "title": "Remote paper", "doi": "10.1/remote", "pdf_url": "https://papers.test/remote.pdf"},
        {"id": 3, "title": "Local-only paper", "doi": "10.1/local", "pdf_url": "https://papers.test/local.pdf"},
        {"id": 4, "title": "Brand-new paper", "doi": "10.1/new"},
    ]

    report = sync.sync(
        {"library_id": "agent-memory", "display_name": "Agent Memory"},
        papers,
        local_matches=[
            {
                "article_id": 3,
                "key": "LOCAL001",
                "library_type": "user",
                "library_remote_id": None,
            }
        ],
        dry_run=True,
    )

    assert report["collection_key"] == "COLL1234"
    assert report["will_create_collection"] is False
    assert report["matched_remote_count"] == 2
    assert report["matched_local_only_count"] == 1
    assert report["unchanged_count"] == 1
    assert report["add_existing_count"] == 1
    assert report["create_count"] == 1
    assert report["pdf_source_count"] == 3
    assert report["pdf_already_linked_count"] == 1
    assert report["pdf_to_link_count"] == 1
    assert report["pdf_deferred_count"] == 1
    assert report["pdf_missing_count"] == 1
    assert report["complete"] is False
    assert {method for method, _resource, _payload in transport.calls} == {"GET"}


def test_confirmed_sync_creates_collection_files_existing_and_creates_missing():
    transport = RecordingTransport(
        items=[remote_item("REMOTE01", "Existing remote", doi="10.2/existing", version=7)],
        created_collection_key="NEWCOLL1",
    )
    sync = ZoteroCollectionSync(web_config(), transport)

    report = sync.sync(
        {"library_id": "memory-agents", "display_name": "Memory Agents"},
        [
            {"id": 1, "title": "Existing remote", "doi": "10.2/existing", "authors": ["Ada Lovelace"]},
            {
                "id": 2,
                "title": "New memory paper",
                "doi": "https://doi.org/10.2/NEW",
                "authors": ["Grace Hopper", "Research Group"],
                "year": 2026,
                "venue": "ICLR",
                "url": "https://example.com/new",
                "abstract": "A reusable memory mechanism.",
                "arxiv_id": "2607.01234",
                "pdf_url": "https://arxiv.org/pdf/2607.01234",
            },
        ],
        dry_run=False,
    )

    assert report["created_collection"] is True
    assert report["collection_key"] == "NEWCOLL1"
    assert report["collection_uri"] == "zotero://select/library/collections/NEWCOLL1"
    assert report["updated_item_count"] == 1
    assert report["created_item_count"] == 1
    assert report["pdf_source_count"] == 1
    assert report["pdf_linked_count"] == 1
    assert report["pdf_failed_count"] == 0
    assert report["failed_count"] == 0
    assert report["complete"] is True

    collection_write = next(call for call in transport.calls if call[:2] == ("POST", "/collections"))
    assert collection_write[2] == [{"name": "Memory Agents", "parentCollection": False}]
    item_writes = [call[2] for call in transport.calls if call[:2] == ("POST", "/items")]
    assert item_writes[0][0]["key"] == "REMOTE01"
    assert item_writes[0][0]["version"] == 7
    assert item_writes[0][0]["collections"] == ["NEWCOLL1"]
    assert item_writes[1][0]["title"] == "New memory paper"
    assert item_writes[1][0]["DOI"] == "10.2/new"
    assert item_writes[1][0]["collections"] == ["NEWCOLL1"]
    assert item_writes[1][0]["tags"] == [{"tag": "Idea Scout"}]
    assert "Idea Scout library: memory-agents" in item_writes[1][0]["extra"]
    assert item_writes[2] == [
        {
            "itemType": "attachment",
            "parentItem": "CREATED0",
            "linkMode": "linked_url",
            "title": "PDF 原文",
            "url": "https://arxiv.org/pdf/2607.01234",
            "contentType": "application/pdf",
            "tags": [{"tag": "Idea Scout PDF"}],
        }
    ]
    assert not any("filename" in item or "path" in item for batch in item_writes for item in batch)


def test_pdf_links_are_deduplicated_per_parent_and_url():
    transport = RecordingTransport(
        collections=[
            {"key": "PDFCOLL1", "data": {"key": "PDFCOLL1", "name": "PDF Shelf", "parentCollection": False}}
        ],
        items=[remote_item("PARENT01", "Existing PDF", doi="10.3/pdf", collections=["PDFCOLL1"])],
        attachments=[remote_attachment("ATTACH01", "PARENT01", "https://EXAMPLE.com/paper.pdf")],
    )
    sync = ZoteroCollectionSync(web_config(), transport)

    report = sync.sync(
        {"library_id": "pdf-shelf", "display_name": "PDF Shelf"},
        [{"id": 1, "title": "Existing PDF", "doi": "10.3/pdf", "pdf_url": "https://example.com/paper.pdf#reader"}],
        dry_run=False,
    )

    assert report["pdf_already_linked_count"] == 1
    assert report["pdf_to_link_count"] == 0
    assert report["pdf_linked_count"] == 0
    assert not [call for call in transport.calls if call[:2] == ("POST", "/items")]


def test_new_items_are_written_in_zotero_sized_batches():
    transport = RecordingTransport(created_collection_key="BATCHCOL")
    sync = ZoteroCollectionSync(web_config(), transport)
    papers = [{"id": index, "title": f"Paper {index}"} for index in range(1, 53)]

    report = sync.sync(
        {"library_id": "batch", "display_name": "Batch Library"},
        papers,
        dry_run=False,
    )

    item_writes = [call[2] for call in transport.calls if call[:2] == ("POST", "/items")]
    assert [len(batch) for batch in item_writes] == [50, 2]
    assert report["created_item_count"] == 52


class RecordingTransport:
    def __init__(
        self,
        *,
        collections: list[dict[str, Any]] | None = None,
        items: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        created_collection_key: str = "COLLTEST",
    ) -> None:
        self.collections = collections or []
        self.items = items or []
        self.attachments = attachments or []
        self.created_collection_key = created_collection_key
        self.calls: list[tuple[str, str, Any | None]] = []

    def request(self, method: str, resource: str, payload: Any | None = None) -> Any:
        self.calls.append((method, resource, payload))
        if method == "GET" and resource.startswith("/collections?"):
            return self.collections
        if method == "GET" and resource.startswith("/items/top?"):
            return self.items
        if method == "GET" and resource.startswith("/items?itemType=attachment"):
            return self.attachments
        if method == "POST" and resource == "/collections":
            return {
                "successful": {
                    "0": {
                        "key": self.created_collection_key,
                        "data": {"key": self.created_collection_key, **payload[0]},
                    }
                }
            }
        if method == "POST" and resource == "/items":
            return {
                "successful": {
                    str(index): {"key": item.get("key") or f"CREATED{index}"}
                    for index, item in enumerate(payload or [])
                }
            }
        raise AssertionError(f"unexpected Zotero request: {method} {resource}")


class MemoryCredentialStore:
    protection = "memory_test"

    def __init__(self) -> None:
        self.value: dict[str, str] = {}

    def load(self) -> dict[str, str]:
        return dict(self.value)

    def save(self, value) -> None:
        self.value = dict(value)

    def clear(self) -> None:
        self.value = {}
