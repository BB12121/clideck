import sqlite3
from pathlib import Path

from agent_console.zotero_library import (
    LocalZoteroLibrary,
    ZoteroCatalog,
    ZoteroLocalApiReader,
    ZoteroSqliteReader,
)


def build_zotero_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE itemTypes (itemTypeID INTEGER PRIMARY KEY, typeName TEXT);
            CREATE TABLE items (itemID INTEGER PRIMARY KEY, itemTypeID INTEGER, libraryID INTEGER, key TEXT);
            CREATE TABLE fieldsCombined (fieldID INTEGER PRIMARY KEY, fieldName TEXT);
            CREATE TABLE itemDataValues (valueID INTEGER PRIMARY KEY, value TEXT);
            CREATE TABLE itemData (itemID INTEGER, fieldID INTEGER, valueID INTEGER);
            CREATE TABLE deletedItems (itemID INTEGER PRIMARY KEY);
            CREATE TABLE creators (creatorID INTEGER PRIMARY KEY, firstName TEXT, lastName TEXT);
            CREATE TABLE itemCreators (itemID INTEGER, creatorID INTEGER, orderIndex INTEGER);
            CREATE TABLE itemAttachments (itemID INTEGER PRIMARY KEY, parentItemID INTEGER, contentType TEXT, path TEXT);
            CREATE TABLE fulltextItems (itemID INTEGER PRIMARY KEY);
            CREATE TABLE groups (libraryID INTEGER, groupID INTEGER);
            CREATE TABLE collections (collectionID INTEGER PRIMARY KEY, collectionName TEXT, parentCollectionID INTEGER, key TEXT);
            CREATE TABLE collectionItems (collectionID INTEGER, itemID INTEGER);
            CREATE TABLE deletedCollections (collectionID INTEGER PRIMARY KEY);

            INSERT INTO itemTypes VALUES (1, 'journalArticle'), (2, 'attachment');
            INSERT INTO items VALUES (10, 1, 1, 'PAPER123'), (20, 2, 1, 'PDF12345');
            INSERT INTO fieldsCombined VALUES (1, 'title'), (2, 'DOI'), (3, 'url'), (4, 'extra'), (5, 'date');
            INSERT INTO itemDataValues VALUES
                (1, 'Memory Agents'),
                (2, '10.1000/memory'),
                (3, 'https://example.com/memory'),
                (4, 'arXiv: 2601.01234'),
                (5, '2026');
            INSERT INTO itemData VALUES (10, 1, 1), (10, 2, 2), (10, 3, 3), (10, 4, 4), (10, 5, 5);
            INSERT INTO creators VALUES (1, 'Ada', 'Lovelace');
            INSERT INTO itemCreators VALUES (10, 1, 0);
            INSERT INTO itemAttachments VALUES (20, 10, 'application/pdf', 'storage:memory.pdf');
            INSERT INTO fulltextItems VALUES (20);
            INSERT INTO collections VALUES (1, 'Agent papers', NULL, 'COLL1234');
            INSERT INTO collectionItems VALUES (1, 10);
            """
        )


def test_sqlite_adapter_matches_idea_scout_papers_without_writing(tmp_path: Path):
    db_path = tmp_path / "zotero.sqlite"
    build_zotero_database(db_path)
    library = LocalZoteroLibrary(
        api_reader=UnavailableReader(),
        sqlite_reader=ZoteroSqliteReader(db_path),
        cache_seconds=0,
    )

    snapshot = library.snapshot(
        [
            {
                "id": 7,
                "title": "Memory Agents",
                "doi": "https://doi.org/10.1000/MEMORY",
                "arxiv_id": "2601.01234v2",
            }
        ]
    )

    assert snapshot["available"] is True
    assert snapshot["mode"] == "sqlite_snapshot"
    assert snapshot["item_count"] == 1
    assert snapshot["attachment_count"] == 1
    assert snapshot["fulltext_count"] == 1
    assert snapshot["matched_count"] == 1
    assert snapshot["missing_count"] == 0
    assert snapshot["collections"] == [
        {"key": "COLL1234", "name": "Agent papers", "parent_key": "", "item_count": 1}
    ]
    assert snapshot["matches"][0]["match_kind"] == "doi"
    assert snapshot["matches"][0]["has_pdf"] is True
    assert snapshot["matches"][0]["has_fulltext"] is True
    assert snapshot["matches"][0]["zotero_uri"] == "zotero://select/library/items/PAPER123"


def test_local_api_adapter_is_preferred_when_available():
    api = CatalogReader(
        ZoteroCatalog(
            mode="local_api",
            running=True,
            items=[
                {
                    "key": "LIVE1234",
                    "title": "Live Zotero Paper",
                    "doi": "",
                    "url": "",
                    "extra": "",
                    "library_type": "user",
                    "has_pdf": False,
                    "has_fulltext": False,
                }
            ],
            collections=[],
            item_count=1,
            attachment_count=0,
            fulltext_count=0,
        )
    )
    sqlite = ExplodingReader()

    snapshot = LocalZoteroLibrary(api, sqlite, cache_seconds=0).snapshot(
        [{"id": 9, "title": "Live Zotero Paper", "doi": "", "arxiv_id": ""}]
    )

    assert snapshot["mode"] == "local_api"
    assert snapshot["running"] is True
    assert snapshot["matched_count"] == 1
    assert sqlite.called is False


def test_local_api_marks_file_pdfs_but_not_linked_urls(monkeypatch):
    reader = ZoteroLocalApiReader()
    pages = {
        "/api/users/0/items/top": [
            {"key": "FILEP001", "data": {"key": "FILEP001", "title": "File PDF", "itemType": "journalArticle"}},
            {"key": "URLP0001", "data": {"key": "URLP0001", "title": "URL PDF", "itemType": "journalArticle"}},
        ],
        "/api/users/0/collections": [],
        "/api/users/0/items?itemType=attachment": [
            {
                "key": "ATTACH01",
                "data": {
                    "key": "ATTACH01",
                    "itemType": "attachment",
                    "parentItem": "FILEP001",
                    "linkMode": "linked_file",
                    "contentType": "application/pdf",
                    "filename": "paper.pdf",
                },
            },
            {
                "key": "ATTACH02",
                "data": {
                    "key": "ATTACH02",
                    "itemType": "attachment",
                    "parentItem": "URLP0001",
                    "linkMode": "linked_url",
                    "contentType": "application/pdf",
                    "url": "https://example.com/paper.pdf",
                },
            },
        ],
    }
    monkeypatch.setattr(reader, "_paginated", lambda path: pages[path])

    catalog = reader.catalog()

    assert catalog.attachment_count == 2
    assert catalog.items[0]["has_pdf"] is True
    assert catalog.items[1]["has_pdf"] is False


class UnavailableReader:
    mode = "unavailable"

    def available(self) -> bool:
        return False

    def catalog(self):
        raise AssertionError("catalog should not be called")


class CatalogReader:
    mode = "local_api"

    def __init__(self, value: ZoteroCatalog):
        self.value = value

    def available(self) -> bool:
        return True

    def catalog(self) -> ZoteroCatalog:
        return self.value


class ExplodingReader:
    mode = "sqlite_snapshot"

    def __init__(self):
        self.called = False

    def available(self) -> bool:
        self.called = True
        raise AssertionError("SQLite fallback should not be inspected")

    def catalog(self):
        raise AssertionError("SQLite fallback should not be read")
