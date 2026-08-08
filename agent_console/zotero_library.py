from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class ZoteroReader(Protocol):
    mode: str

    def available(self) -> bool: ...

    def catalog(self) -> "ZoteroCatalog": ...


@dataclass(frozen=True)
class ZoteroCatalog:
    mode: str
    running: bool
    items: list[dict[str, Any]]
    collections: list[dict[str, Any]]
    item_count: int
    attachment_count: int
    fulltext_count: int
    database_path: str = ""
    stale_possible: bool = False


class LocalZoteroLibrary:
    """Read a local Zotero library and match it against normalized papers.

    The module prefers Zotero's supported Local API while the desktop app is
    running, then falls back to an immutable SQLite snapshot. Both adapters are
    read-only; callers never need to know Zotero's schema or transport details.
    """

    def __init__(
        self,
        api_reader: ZoteroReader | None = None,
        sqlite_reader: ZoteroReader | None = None,
        *,
        cache_seconds: float = 8.0,
    ) -> None:
        self.api_reader = api_reader or ZoteroLocalApiReader()
        self.sqlite_reader = sqlite_reader or ZoteroSqliteReader()
        self.cache_seconds = max(0.0, float(cache_seconds))
        self._cached: ZoteroCatalog | None = None
        self._cache_deadline = 0.0
        self._lock = threading.RLock()

    @classmethod
    def from_environment(cls) -> "LocalZoteroLibrary":
        api_base = os.environ.get("CLIDECK_ZOTERO_LOCAL_API") or "http://127.0.0.1:23119"
        db_value = os.environ.get("CLIDECK_ZOTERO_DB") or os.environ.get("ZOTERO_DB_PATH")
        db_path = Path(db_value).expanduser() if db_value else None
        return cls(ZoteroLocalApiReader(api_base), ZoteroSqliteReader(db_path))

    def snapshot(self, papers: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
        rows = list(papers)
        try:
            catalog = self._read_catalog()
        except (OSError, RuntimeError, sqlite3.Error, ValueError) as exc:
            return self.unavailable_snapshot(len(rows), str(exc))

        matches = self._match_papers(rows, catalog.items)
        matched_ids = {int(item["article_id"]) for item in matches}
        return {
            "available": True,
            "mode": catalog.mode,
            "running": catalog.running,
            "reason": "",
            "database_path": catalog.database_path,
            "stale_possible": catalog.stale_possible,
            "item_count": catalog.item_count,
            "attachment_count": catalog.attachment_count,
            "fulltext_count": catalog.fulltext_count,
            "collection_count": len(catalog.collections),
            "collections": catalog.collections,
            "paper_count": len(rows),
            "matched_count": len(matched_ids),
            "missing_count": max(0, len(rows) - len(matched_ids)),
            "matches": matches,
            "write_mode": "bibtex_import",
            "can_write": False,
        }

    def invalidate(self) -> None:
        with self._lock:
            self._cached = None
            self._cache_deadline = 0.0

    @staticmethod
    def unavailable_snapshot(paper_count: int = 0, reason: str = "未找到本地 Zotero 资料库。") -> dict[str, Any]:
        return {
            "available": False,
            "mode": "unavailable",
            "running": False,
            "reason": reason,
            "database_path": "",
            "stale_possible": False,
            "item_count": 0,
            "attachment_count": 0,
            "fulltext_count": 0,
            "collection_count": 0,
            "collections": [],
            "paper_count": int(paper_count),
            "matched_count": 0,
            "missing_count": int(paper_count),
            "matches": [],
            "write_mode": "bibtex_import",
            "can_write": False,
        }

    def _read_catalog(self) -> ZoteroCatalog:
        now = time.monotonic()
        with self._lock:
            if self._cached is not None and now < self._cache_deadline:
                return self._cached
            catalog: ZoteroCatalog | None = None
            if self.api_reader.available():
                try:
                    catalog = self.api_reader.catalog()
                except (OSError, RuntimeError, HTTPError, URLError, ValueError):
                    catalog = None
            if catalog is None and self.sqlite_reader.available():
                catalog = self.sqlite_reader.catalog()
            if catalog is None:
                raise RuntimeError("未找到可读取的 Zotero Local API 或 zotero.sqlite。")
            self._cached = catalog
            self._cache_deadline = now + self.cache_seconds
            return catalog

    @classmethod
    def _match_papers(
        cls,
        papers: list[dict[str, Any]],
        zotero_items: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        doi_index: dict[str, list[dict[str, Any]]] = {}
        arxiv_index: dict[str, list[dict[str, Any]]] = {}
        title_index: dict[str, list[dict[str, Any]]] = {}
        for item in zotero_items:
            doi = cls._normalize_doi(item.get("doi"))
            arxiv = cls._arxiv_id(item)
            title = cls._normalize_title(item.get("title"))
            if doi:
                doi_index.setdefault(doi, []).append(item)
            if arxiv:
                arxiv_index.setdefault(arxiv, []).append(item)
            if title:
                title_index.setdefault(title, []).append(item)

        matches: list[dict[str, Any]] = []
        for paper in papers:
            candidates: list[dict[str, Any]] = []
            match_kind = ""
            doi = cls._normalize_doi(paper.get("doi"))
            arxiv = cls._arxiv_id(paper)
            title = cls._normalize_title(paper.get("title"))
            if doi and doi in doi_index:
                candidates = doi_index[doi]
                match_kind = "doi"
            elif arxiv and arxiv in arxiv_index:
                candidates = arxiv_index[arxiv]
                match_kind = "arxiv"
            elif title and title in title_index:
                candidates = title_index[title]
                match_kind = "title"
            if not candidates:
                continue
            selected = max(candidates, key=lambda item: (bool(item.get("has_fulltext")), bool(item.get("has_pdf"))))
            matches.append(
                {
                    "linked": True,
                    "article_id": int(paper.get("id") or 0),
                    "key": str(selected.get("key") or ""),
                    "title": str(selected.get("title") or ""),
                    "match_kind": match_kind,
                    "zotero_uri": cls._zotero_uri(selected),
                    "has_pdf": bool(selected.get("has_pdf")),
                    "has_fulltext": bool(selected.get("has_fulltext")),
                    "library_type": str(selected.get("library_type") or "user"),
                    "library_remote_id": selected.get("library_remote_id"),
                }
            )
        return matches

    @classmethod
    def _arxiv_id(cls, value: dict[str, Any]) -> str:
        direct = str(value.get("arxiv_id") or "").strip()
        haystack = " ".join(
            str(value.get(key) or "")
            for key in ("doi", "url", "extra", "source_paper_id", "arxiv_id")
        )
        match = re.search(
            r"(?:arxiv[:./\s]|arxiv\.org/(?:abs|pdf)/)(\d{4}\.\d{4,5}(?:v\d+)?)",
            haystack,
            flags=re.IGNORECASE,
        )
        result = direct or (match.group(1) if match else "")
        return re.sub(r"v\d+$", "", result.lower()).removesuffix(".pdf")

    @staticmethod
    def _normalize_doi(value: Any) -> str:
        text = str(value or "").strip().lower()
        text = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", text)
        return text.rstrip(" .")

    @staticmethod
    def _normalize_title(value: Any) -> str:
        text = unicodedata.normalize("NFKC", str(value or "")).casefold()
        return " ".join(re.findall(r"[\w]+", text, flags=re.UNICODE))

    @staticmethod
    def _zotero_uri(item: dict[str, Any]) -> str:
        key = str(item.get("key") or "")
        library_type = str(item.get("library_type") or "user")
        library_remote_id = item.get("library_remote_id")
        if library_type == "group" and library_remote_id:
            return f"zotero://select/groups/{library_remote_id}/items/{key}"
        return f"zotero://select/library/items/{key}"


class ZoteroLocalApiReader:
    mode = "local_api"

    def __init__(self, base_url: str = "http://127.0.0.1:23119", *, timeout: float = 1.2) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = float(timeout)

    def available(self) -> bool:
        try:
            payload, _headers = self._get_json("/api/users/0/items/top?limit=1")
            return isinstance(payload, list)
        except (OSError, HTTPError, URLError, ValueError):
            return False

    def catalog(self) -> ZoteroCatalog:
        items = [self._normalize_item(item) for item in self._paginated("/api/users/0/items/top")]
        collections = [self._normalize_collection(item) for item in self._paginated("/api/users/0/collections")]
        attachments = self._paginated("/api/users/0/items?itemType=attachment")
        by_key = {str(item.get("key") or ""): item for item in items if str(item.get("key") or "")}
        for attachment in attachments:
            data = attachment.get("data") if isinstance(attachment.get("data"), dict) else attachment
            parent = by_key.get(str(data.get("parentItem") or ""))
            if parent is None:
                continue
            link_mode = str(data.get("linkMode") or "")
            content_type = str(data.get("contentType") or "").lower()
            filename = str(data.get("filename") or data.get("title") or "").lower()
            has_local_pdf = link_mode in {"imported_file", "imported_url", "linked_file"} and (
                content_type == "application/pdf" or filename.endswith(".pdf")
            )
            parent["has_pdf"] = bool(parent.get("has_pdf") or has_local_pdf)
        return ZoteroCatalog(
            mode=self.mode,
            running=True,
            items=items,
            collections=collections,
            item_count=len(items),
            attachment_count=len(attachments),
            fulltext_count=0,
        )

    def _paginated(self, path: str, *, page_size: int = 100) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        start = 0
        while True:
            separator = "&" if "?" in path else "?"
            payload, headers = self._get_json(f"{path}{separator}{urlencode({'limit': page_size, 'start': start})}")
            page = payload if isinstance(payload, list) else []
            result.extend(item for item in page if isinstance(item, dict))
            total = self._header_int(headers, "Total-Results")
            if len(page) < page_size or (total and len(result) >= total) or len(result) >= 20_000:
                break
            start += len(page)
        return result

    def _total(self, path: str) -> int:
        payload, headers = self._get_json(path)
        return self._header_int(headers, "Total-Results") or (len(payload) if isinstance(payload, list) else 0)

    def _get_json(self, path: str) -> tuple[Any, Any]:
        request = Request(
            f"{self.base_url}{path}",
            headers={"Zotero-API-Version": "3", "User-Agent": "CliDeck/0.1"},
        )
        with urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8")), response.headers

    @staticmethod
    def _header_int(headers: Any, name: str) -> int:
        try:
            return int(headers.get(name) or 0)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _normalize_item(item: dict[str, Any]) -> dict[str, Any]:
        data = item.get("data") if isinstance(item.get("data"), dict) else item
        creators = data.get("creators") if isinstance(data.get("creators"), list) else []
        return {
            "key": str(data.get("key") or item.get("key") or ""),
            "title": str(data.get("title") or ""),
            "doi": str(data.get("DOI") or ""),
            "url": str(data.get("url") or ""),
            "extra": str(data.get("extra") or ""),
            "date": str(data.get("date") or ""),
            "authors": [
                str(value.get("name") or " ".join(filter(None, [value.get("firstName"), value.get("lastName")]))).strip()
                for value in creators
                if isinstance(value, dict)
            ],
            "item_type": str(data.get("itemType") or ""),
            "library_type": "group" if (item.get("library") or {}).get("type") == "group" else "user",
            "library_remote_id": (item.get("library") or {}).get("id"),
            "has_pdf": False,
            "has_fulltext": False,
        }

    @staticmethod
    def _normalize_collection(item: dict[str, Any]) -> dict[str, Any]:
        data = item.get("data") if isinstance(item.get("data"), dict) else item
        return {
            "key": str(data.get("key") or item.get("key") or ""),
            "name": str(data.get("name") or ""),
            "parent_key": str(data.get("parentCollection") or ""),
            "item_count": 0,
        }


class ZoteroSqliteReader:
    mode = "sqlite_snapshot"

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path).expanduser().resolve() if db_path else self._find_database()

    def available(self) -> bool:
        return bool(self.db_path and self.db_path.is_file())

    def catalog(self) -> ZoteroCatalog:
        if not self.available() or self.db_path is None:
            raise RuntimeError("未找到 zotero.sqlite。")
        uri = self.db_path.as_uri() + "?immutable=1"
        with sqlite3.connect(uri, uri=True) as connection:
            connection.row_factory = sqlite3.Row
            items = self._items(connection)
            collections = self._collections(connection)
            attachment_count = self._scalar(connection, "SELECT COUNT(*) FROM itemAttachments")
            fulltext_count = self._scalar(connection, "SELECT COUNT(*) FROM fulltextItems")
        wal = Path(str(self.db_path) + "-wal")
        return ZoteroCatalog(
            mode=self.mode,
            running=False,
            items=items,
            collections=collections,
            item_count=len(items),
            attachment_count=attachment_count,
            fulltext_count=fulltext_count,
            database_path=str(self.db_path),
            stale_possible=wal.exists() and wal.stat().st_size > 0,
        )

    @staticmethod
    def _items(connection: sqlite3.Connection) -> list[dict[str, Any]]:
        rows = connection.execute(
            """
            SELECT i.itemID, i.key, i.libraryID, it.typeName AS item_type,
                   MAX(CASE WHEN f.fieldName = 'title' THEN v.value END) AS title,
                   MAX(CASE WHEN f.fieldName = 'DOI' THEN v.value END) AS doi,
                   MAX(CASE WHEN f.fieldName = 'url' THEN v.value END) AS url,
                   MAX(CASE WHEN f.fieldName = 'extra' THEN v.value END) AS extra,
                   MAX(CASE WHEN f.fieldName = 'date' THEN v.value END) AS date
            FROM items i
            JOIN itemTypes it ON it.itemTypeID = i.itemTypeID
            LEFT JOIN itemData d ON d.itemID = i.itemID
            LEFT JOIN fieldsCombined f ON f.fieldID = d.fieldID
            LEFT JOIN itemDataValues v ON v.valueID = d.valueID
            LEFT JOIN deletedItems deleted ON deleted.itemID = i.itemID
            WHERE deleted.itemID IS NULL
              AND it.typeName NOT IN ('attachment', 'note', 'annotation')
            GROUP BY i.itemID, i.key, i.libraryID, it.typeName
            """
        ).fetchall()
        item_ids = {int(row["itemID"]) for row in rows}
        creators: dict[int, list[str]] = {}
        for row in connection.execute(
            """
            SELECT ic.itemID, c.firstName, c.lastName
            FROM itemCreators ic
            JOIN creators c ON c.creatorID = ic.creatorID
            JOIN items i ON i.itemID = ic.itemID
            JOIN itemTypes it ON it.itemTypeID = i.itemTypeID
            LEFT JOIN deletedItems deleted ON deleted.itemID = i.itemID
            WHERE deleted.itemID IS NULL
              AND it.typeName NOT IN ('attachment', 'note', 'annotation')
            ORDER BY ic.itemID, ic.orderIndex
            """
        ):
            item_id = int(row["itemID"])
            if item_id in item_ids:
                name = " ".join(filter(None, [str(row["firstName"] or "").strip(), str(row["lastName"] or "").strip()]))
                if name:
                    creators.setdefault(item_id, []).append(name)

        attachments: dict[int, dict[str, bool]] = {}
        for row in connection.execute(
            """
            SELECT ia.parentItemID,
                   MAX(CASE WHEN ia.contentType = 'application/pdf' OR ia.path LIKE '%.pdf' THEN 1 ELSE 0 END) AS has_pdf,
                   MAX(CASE WHEN ft.itemID IS NOT NULL THEN 1 ELSE 0 END) AS has_fulltext
            FROM itemAttachments ia
            LEFT JOIN fulltextItems ft ON ft.itemID = ia.itemID
            WHERE ia.parentItemID IS NOT NULL
            GROUP BY ia.parentItemID
            """
        ):
            attachments[int(row["parentItemID"])] = {
                "has_pdf": bool(row["has_pdf"]),
                "has_fulltext": bool(row["has_fulltext"]),
            }

        group_ids = {
            int(row["libraryID"]): int(row["groupID"])
            for row in connection.execute("SELECT libraryID, groupID FROM groups")
        }
        result = []
        for row in rows:
            item_id = int(row["itemID"])
            library_id = int(row["libraryID"])
            attachment = attachments.get(item_id, {})
            result.append(
                {
                    "key": str(row["key"] or ""),
                    "title": str(row["title"] or ""),
                    "doi": str(row["doi"] or ""),
                    "url": str(row["url"] or ""),
                    "extra": str(row["extra"] or ""),
                    "date": str(row["date"] or ""),
                    "authors": creators.get(item_id, []),
                    "item_type": str(row["item_type"] or ""),
                    "library_type": "group" if library_id in group_ids else "user",
                    "library_remote_id": group_ids.get(library_id),
                    "has_pdf": bool(attachment.get("has_pdf")),
                    "has_fulltext": bool(attachment.get("has_fulltext")),
                }
            )
        return result

    @staticmethod
    def _collections(connection: sqlite3.Connection) -> list[dict[str, Any]]:
        rows = connection.execute(
            """
            SELECT c.key, c.collectionName AS name, parent.key AS parent_key,
                   COUNT(ci.itemID) AS item_count
            FROM collections c
            LEFT JOIN collections parent ON parent.collectionID = c.parentCollectionID
            LEFT JOIN collectionItems ci ON ci.collectionID = c.collectionID
            LEFT JOIN deletedCollections deleted ON deleted.collectionID = c.collectionID
            WHERE deleted.collectionID IS NULL
            GROUP BY c.collectionID, c.key, c.collectionName, parent.key
            ORDER BY c.collectionName COLLATE NOCASE
            """
        ).fetchall()
        return [
            {
                "key": str(row["key"] or ""),
                "name": str(row["name"] or ""),
                "parent_key": str(row["parent_key"] or ""),
                "item_count": int(row["item_count"] or 0),
            }
            for row in rows
        ]

    @staticmethod
    def _scalar(connection: sqlite3.Connection, query: str) -> int:
        row = connection.execute(query).fetchone()
        return int(row[0] or 0) if row else 0

    @staticmethod
    def _find_database() -> Path | None:
        home = Path.home()
        candidates = [
            home / "Zotero" / "zotero.sqlite",
            home / "zotero" / "zotero.sqlite",
        ]
        return next((path.resolve() for path in candidates if path.is_file()), None)
