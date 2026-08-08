from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen

from agent_console.zotero_credentials import LocalZoteroCredentialStore, ZoteroCredentialStore
from agent_console.zotero_library import LocalZoteroLibrary, ZoteroLocalApiReader


class ZoteroWriteTransport(Protocol):
    """The internal seam between Zotero sync logic and a remote write adapter."""

    def request(self, method: str, resource: str, payload: Any | None = None) -> Any: ...


@dataclass(frozen=True)
class ZoteroWebConfig:
    library_type: str = "user"
    library_id: str = ""
    api_key: str = ""
    base_url: str = "https://api.zotero.org"
    source: str = ""

    @classmethod
    def from_environment(cls, stored: Mapping[str, Any] | None = None) -> "ZoteroWebConfig":
        saved = stored or {}
        environment_id = str(
            os.environ.get("CLIDECK_ZOTERO_LIBRARY_ID")
            or os.environ.get("CLIDECK_ZOTERO_USER_ID")
            or ""
        ).strip()
        environment_key = str(os.environ.get("CLIDECK_ZOTERO_API_KEY") or "").strip()
        library_type = str(
            os.environ.get("CLIDECK_ZOTERO_LIBRARY_TYPE")
            or saved.get("library_type")
            or "user"
        ).strip().lower()
        if library_type not in {"user", "group"}:
            library_type = "user"
        library_id = str(
            environment_id
            or saved.get("library_id")
            or ""
        ).strip()
        api_key = environment_key or str(saved.get("api_key") or "").strip()
        source = "environment" if environment_id and environment_key else "local_settings" if library_id and api_key else ""
        return cls(
            library_type=library_type,
            library_id=library_id,
            api_key=api_key,
            base_url=str(os.environ.get("CLIDECK_ZOTERO_WEB_API") or "https://api.zotero.org").strip(),
            source=source,
        )

    @property
    def configured(self) -> bool:
        return bool(self.library_id and self.api_key)

    @property
    def library_resource(self) -> str:
        noun = "groups" if self.library_type == "group" else "users"
        return f"/{noun}/{self.library_id}"


class ZoteroCollectionSync:
    """Synchronize one normalized paper library into one Zotero collection.

    The small public interface hides remote pagination, duplicate detection,
    collection reuse, optimistic item versions, batching, and partial failures.
    Local Zotero matches are accepted as a duplicate guard, but all writes go
    through the supported Zotero Web API.
    """

    def __init__(
        self,
        config: ZoteroWebConfig | None = None,
        transport: ZoteroWriteTransport | None = None,
        credential_store: ZoteroCredentialStore | None = None,
    ) -> None:
        self.credential_store = credential_store or LocalZoteroCredentialStore.from_environment()
        self.config = config or ZoteroWebConfig.from_environment(self.credential_store.load())
        self._owns_transport = transport is None
        self.transport = transport or ZoteroWebApiTransport(self.config)

    @classmethod
    def from_environment(cls) -> "ZoteroCollectionSync":
        store = LocalZoteroCredentialStore.from_environment()
        config = ZoteroWebConfig.from_environment(store.load())
        return cls(config, credential_store=store)

    def status(self) -> dict[str, Any]:
        configured = self.config.configured
        return {
            "write_mode": "web_api" if configured else "bibtex_import",
            "can_write": configured,
            "write_configured": configured,
            "write_reason": "" if configured else (
                "在页面中填写 Zotero User ID 和 API Key 后，可一键同步到专题集合。"
            ),
            "web_library_type": self.config.library_type,
            "web_library_id": self.config.library_id,
            "credential_source": self.config.source,
            "credential_protection": (
                "environment" if self.config.source == "environment" else self.credential_store.protection
            ),
            "credentials_persisted": self.config.source == "local_settings",
        }

    def configure(
        self,
        library_id: str,
        api_key: str = "",
        *,
        library_type: str = "user",
    ) -> dict[str, Any]:
        normalized_type = str(library_type or "user").strip().lower()
        if normalized_type not in {"user", "group"}:
            raise ValueError("Zotero 资料库类型只能是 user 或 group。")
        normalized_id = str(library_id or "").strip()
        if not re.fullmatch(r"\d+", normalized_id):
            raise ValueError("Zotero User ID 必须是数字。")
        normalized_key = str(api_key or "").strip() or self.config.api_key
        if len(normalized_key) < 12:
            raise ValueError("Zotero API Key 无效或过短。")
        candidate = ZoteroWebConfig(
            library_type=normalized_type,
            library_id=normalized_id,
            api_key=normalized_key,
            base_url=self.config.base_url,
            source="local_settings",
        )
        candidate_transport = ZoteroWebApiTransport(candidate) if self._owns_transport else self.transport
        try:
            candidate_transport.request("GET", "/items/top?limit=1")
        except (HTTPError, URLError, OSError, ValueError, RuntimeError) as exc:
            raise RuntimeError(f"Zotero 凭据验证失败：{exc}") from exc
        self.credential_store.save(
            {
                "library_type": candidate.library_type,
                "library_id": candidate.library_id,
                "api_key": candidate.api_key,
            }
        )
        self.config = candidate
        self.transport = candidate_transport
        return self.status()

    def clear_credentials(self) -> dict[str, Any]:
        self.credential_store.clear()
        self.config = ZoteroWebConfig.from_environment()
        if self._owns_transport:
            self.transport = ZoteroWebApiTransport(self.config)
        return self.status()

    def sync(
        self,
        library: Mapping[str, Any],
        papers: Iterable[dict[str, Any]],
        *,
        local_matches: Iterable[dict[str, Any]] = (),
        collection_name: str = "",
        dry_run: bool = True,
    ) -> dict[str, Any]:
        if not self.config.configured:
            raise RuntimeError(self.status()["write_reason"])

        rows = [dict(paper) for paper in papers]
        pdf_sources = {}
        for paper in rows:
            article_id = int(paper.get("id") or 0)
            pdf_url = self._pdf_url(paper.get("pdf_url"))
            if article_id and pdf_url:
                pdf_sources[article_id] = pdf_url
        name = self._collection_name(collection_name, library)
        try:
            collections = self._paginated("/collections")
            remote_items = self._remote_items()
            remote_attachments = self._remote_attachments() if pdf_sources else []
        except (HTTPError, URLError, OSError, ValueError, RuntimeError) as exc:
            raise RuntimeError(f"无法读取 Zotero Web 资料库：{exc}") from exc

        collection = next(
            (
                item
                for item in collections
                if self._normalized_name(self._data(item).get("name")) == self._normalized_name(name)
                and not self._data(item).get("parentCollection")
            ),
            None,
        )
        collection_key = self._item_key(collection) if collection else ""
        remote_matches = LocalZoteroLibrary._match_papers(rows, remote_items)
        remote_by_article = {
            int(item.get("article_id") or 0): item
            for item in remote_matches
            if int(item.get("article_id") or 0)
        }
        local_by_article = {
            int(item.get("article_id") or 0): item
            for item in local_matches
            if isinstance(item, dict)
            and int(item.get("article_id") or 0)
            and self._same_target_library(item)
        }
        remote_item_by_key = {self._item_key(item): item for item in remote_items if self._item_key(item)}
        remote_attachment_urls = {
            (
                str(self._data(item).get("parentItem") or ""),
                self._normalized_url(self._data(item).get("url")),
            )
            for item in remote_attachments
            if str(self._data(item).get("parentItem") or "")
            and self._normalized_url(self._data(item).get("url"))
        }

        matched_remote_ids = set(remote_by_article)
        local_only_ids = set(local_by_article) - matched_remote_ids
        missing_rows = [
            paper
            for paper in rows
            if int(paper.get("id") or 0) not in matched_remote_ids | local_only_ids
        ]
        existing_to_add = []
        parent_key_by_article: dict[int, str] = {}
        unchanged = 0
        for article_id, match in remote_by_article.items():
            item = remote_item_by_key.get(str(match.get("key") or ""))
            if item is None:
                continue
            parent_key_by_article[article_id] = self._item_key(item)
            item_collections = self._string_list(self._data(item).get("collections"))
            if collection_key and collection_key in item_collections:
                unchanged += 1
            else:
                existing_to_add.append((article_id, item))

        pdf_already_linked = 0
        pdf_to_link: list[tuple[int, str]] = []
        pdf_deferred = 0
        creatable_ids = {
            int(paper.get("id") or 0)
            for paper in missing_rows
            if str(paper.get("title") or "").strip()
        }
        for article_id, pdf_url in pdf_sources.items():
            parent_key = parent_key_by_article.get(article_id, "")
            if parent_key and (parent_key, self._normalized_url(pdf_url)) in remote_attachment_urls:
                pdf_already_linked += 1
            elif parent_key or article_id in creatable_ids:
                pdf_to_link.append((article_id, pdf_url))
            else:
                pdf_deferred += 1

        report = {
            **self.status(),
            "dry_run": bool(dry_run),
            "collection_name": name,
            "collection_key": collection_key,
            "collection_uri": self._collection_uri(collection_key),
            "will_create_collection": not bool(collection_key),
            "created_collection": False,
            "paper_count": len(rows),
            "matched_remote_count": len(matched_remote_ids),
            "matched_local_only_count": len(local_only_ids),
            "add_existing_count": len(existing_to_add),
            "create_count": len(missing_rows),
            "unchanged_count": unchanged,
            "updated_item_count": 0,
            "created_item_count": 0,
            "pdf_source_count": len(pdf_sources),
            "pdf_already_linked_count": pdf_already_linked,
            "pdf_to_link_count": len(pdf_to_link),
            "pdf_linked_count": 0,
            "pdf_missing_count": len(rows) - len(pdf_sources),
            "pdf_deferred_count": pdf_deferred,
            "pdf_failed_count": 0,
            "failed_count": 0,
            "failures": [],
            "complete": False,
        }
        if dry_run:
            report["complete"] = not local_only_ids
            return report

        try:
            if not collection_key:
                collection_key = self._create_collection(name)
                report.update(
                    {
                        "collection_key": collection_key,
                        "collection_uri": self._collection_uri(collection_key),
                        "created_collection": True,
                    }
                )

            update_payloads = [
                self._with_collection(item, collection_key)
                for _article_id, item in existing_to_add
            ]
            update_result = self._write_items(update_payloads)
            create_rows = [paper for paper in missing_rows if str(paper.get("title") or "").strip()]
            create_payloads = [self._paper_item(library, paper, collection_key) for paper in create_rows]
            create_result = self._write_items(create_payloads)

            for index, created in create_result["items_by_index"].items():
                if index >= len(create_rows):
                    continue
                article_id = int(create_rows[index].get("id") or 0)
                parent_key = self._item_key(created)
                if article_id and parent_key:
                    parent_key_by_article[article_id] = parent_key

            attachment_payloads = []
            attachment_source_indexes: list[int] = []
            attachment_parent_failures = []
            for article_id, pdf_url in pdf_to_link:
                parent_key = parent_key_by_article.get(article_id, "")
                if not parent_key:
                    attachment_parent_failures.append(
                        {
                            "index": article_id,
                            "message": "论文条目未成功创建，暂时无法挂接 PDF 原文入口。",
                        }
                    )
                    continue
                attachment_source_indexes.append(article_id)
                attachment_payloads.append(self._pdf_attachment(parent_key, pdf_url))
            attachment_result = self._write_items(attachment_payloads)
            attachment_failures = [
                {
                    "index": attachment_source_indexes[int(failure.get("index") or 0)]
                    if int(failure.get("index") or 0) < len(attachment_source_indexes)
                    else int(failure.get("index") or 0),
                    "message": failure.get("message") or "PDF 原文入口写入失败。",
                }
                for failure in attachment_result["failures"]
            ]
        except (HTTPError, URLError, OSError, ValueError, RuntimeError) as exc:
            raise RuntimeError(f"Zotero 专题集合已停止同步：{exc}") from exc

        pdf_failures = [*attachment_parent_failures, *attachment_failures]
        failures = [*update_result["failures"], *create_result["failures"], *pdf_failures]
        report.update(
            {
                "updated_item_count": update_result["success_count"],
                "created_item_count": create_result["success_count"],
                "pdf_linked_count": attachment_result["success_count"],
                "pdf_failed_count": len(pdf_failures),
                "failed_count": len(failures),
                "failures": failures,
                "complete": not failures and not local_only_ids,
            }
        )
        return report

    def _paginated(self, resource: str, page_size: int = 100) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        start = 0
        while True:
            separator = "&" if "?" in resource else "?"
            payload = self.transport.request(
                "GET",
                f"{resource}{separator}limit={page_size}&start={start}",
            )
            page = payload if isinstance(payload, list) else []
            result.extend(item for item in page if isinstance(item, dict))
            if len(page) < page_size or len(result) >= 20_000:
                return result
            start += len(page)

    def _remote_items(self) -> list[dict[str, Any]]:
        items = self._paginated("/items/top")
        result = []
        for item in items:
            data = self._data(item)
            normalized = {
                **ZoteroLocalApiReader._normalize_item(item),
                "collections": self._string_list(data.get("collections")),
                "version": int(data.get("version") or item.get("version") or 0),
                "_zotero_data": dict(data),
            }
            result.append(normalized)
        return result

    def _remote_attachments(self) -> list[dict[str, Any]]:
        return self._paginated("/items?itemType=attachment")

    def _create_collection(self, name: str) -> str:
        payload = self.transport.request(
            "POST",
            "/collections",
            [{"name": name, "parentCollection": False}],
        )
        created = self._first_batch_success(payload)
        key = self._item_key(created)
        if not key:
            raise RuntimeError(self._batch_error(payload, "Zotero 没有返回新集合标识。"))
        return key

    def _write_items(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        success_count = 0
        items_by_index: dict[int, dict[str, Any]] = {}
        failures: list[dict[str, Any]] = []
        for offset in range(0, len(items), 50):
            chunk = items[offset : offset + 50]
            payload = self.transport.request("POST", "/items", chunk)
            if not isinstance(payload, dict):
                failures.append({"index": offset, "message": "Zotero 返回了无法识别的批量写入结果。"})
                continue
            successful = payload.get("successful") if isinstance(payload.get("successful"), dict) else {}
            unchanged = payload.get("unchanged") if isinstance(payload.get("unchanged"), dict) else {}
            success_count += len(successful) + len(unchanged)
            for raw_index, item in {**unchanged, **successful}.items():
                if not isinstance(item, dict):
                    continue
                try:
                    index = offset + int(raw_index)
                except (TypeError, ValueError):
                    continue
                items_by_index[index] = item
            failed = payload.get("failed") if isinstance(payload.get("failed"), dict) else {}
            for raw_index, detail in failed.items():
                try:
                    index = offset + int(raw_index)
                except (TypeError, ValueError):
                    index = offset
                failures.append({"index": index, "message": self._failure_message(detail)})
        return {"success_count": success_count, "items_by_index": items_by_index, "failures": failures}

    @classmethod
    def _with_collection(cls, item: dict[str, Any], collection_key: str) -> dict[str, Any]:
        data = item.get("_zotero_data") if isinstance(item.get("_zotero_data"), dict) else {}
        payload = dict(data)
        payload["key"] = str(data.get("key") or item.get("key") or "")
        payload["version"] = int(data.get("version") or item.get("version") or 0)
        payload["collections"] = list(dict.fromkeys([*cls._string_list(data.get("collections")), collection_key]))
        return payload

    @classmethod
    def _paper_item(
        cls,
        library: Mapping[str, Any],
        paper: Mapping[str, Any],
        collection_key: str,
    ) -> dict[str, Any]:
        creators = [cls._creator(name) for name in cls._string_list(paper.get("authors")) if str(name).strip()]
        extra = []
        arxiv_id = str(paper.get("arxiv_id") or "").strip()
        if arxiv_id:
            extra.append(f"arXiv: {arxiv_id}")
        extra.extend(
            [
                "Imported from CliDeck Idea Scout",
                f"Idea Scout library: {str(library.get('library_id') or '')}",
            ]
        )
        return {
            "itemType": "journalArticle",
            "title": cls._trim(paper.get("title"), 500),
            "creators": creators,
            "abstractNote": cls._trim(paper.get("abstract"), 250_000),
            "publicationTitle": cls._trim(paper.get("venue"), 500),
            "date": cls._trim(paper.get("year"), 32),
            "DOI": LocalZoteroLibrary._normalize_doi(paper.get("doi")),
            "url": cls._trim(paper.get("url"), 2_000),
            "extra": "\n".join(extra),
            "tags": [{"tag": "Idea Scout"}],
            "collections": [collection_key],
        }

    @classmethod
    def _pdf_attachment(cls, parent_key: str, pdf_url: str) -> dict[str, Any]:
        return {
            "itemType": "attachment",
            "parentItem": parent_key,
            "linkMode": "linked_url",
            "title": "PDF 原文",
            "url": cls._trim(pdf_url, 8_000),
            "contentType": "application/pdf",
            "tags": [{"tag": "Idea Scout PDF"}],
        }

    @staticmethod
    def _creator(value: str) -> dict[str, str]:
        name = str(value or "").strip()
        if "," in name:
            last, first = (part.strip() for part in name.split(",", 1))
            return {"creatorType": "author", "firstName": first, "lastName": last}
        parts = name.split()
        if len(parts) > 1:
            return {"creatorType": "author", "firstName": " ".join(parts[:-1]), "lastName": parts[-1]}
        return {"creatorType": "author", "name": name}

    @staticmethod
    def _collection_name(value: str, library: Mapping[str, Any]) -> str:
        name = " ".join(str(value or library.get("display_name") or library.get("library_id") or "Idea Scout").split())
        if not name:
            raise ValueError("Zotero 专题集合名称不能为空。")
        return name[:255]

    def _collection_uri(self, key: str) -> str:
        if not key:
            return ""
        if self.config.library_type == "group":
            return f"zotero://select/groups/{self.config.library_id}/collections/{key}"
        return f"zotero://select/library/collections/{key}"

    def _same_target_library(self, match: Mapping[str, Any]) -> bool:
        match_type = str(match.get("library_type") or "user")
        if match_type != self.config.library_type:
            return False
        if match_type != "group":
            return True
        return str(match.get("library_remote_id") or "") == self.config.library_id

    @staticmethod
    def _data(item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            return {}
        data = item.get("data")
        return data if isinstance(data, dict) else item

    @classmethod
    def _item_key(cls, item: Any) -> str:
        if not isinstance(item, dict):
            return ""
        return str(item.get("key") or cls._data(item).get("key") or "")

    @staticmethod
    def _string_list(value: Any) -> list[str]:
        rows = value if isinstance(value, (list, tuple, set)) else []
        return [str(item).strip() for item in rows if str(item).strip()]

    @staticmethod
    def _normalized_name(value: Any) -> str:
        text = unicodedata.normalize("NFKC", str(value or "")).casefold()
        return " ".join(text.split())

    @staticmethod
    def _pdf_url(value: Any) -> str:
        text = str(value or "").strip()
        try:
            parsed = urlsplit(text)
        except ValueError:
            return ""
        return text if parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc) else ""

    @staticmethod
    def _normalized_url(value: Any) -> str:
        text = str(value or "").strip()
        try:
            parsed = urlsplit(text)
        except ValueError:
            return ""
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            return ""
        host = parsed.hostname.casefold() if parsed.hostname else ""
        try:
            port = parsed.port
        except ValueError:
            return ""
        default_port = (parsed.scheme.lower() == "http" and port == 80) or (
            parsed.scheme.lower() == "https" and port == 443
        )
        netloc = host if default_port or port is None else f"{host}:{port}"
        path = parsed.path.rstrip("/") or "/"
        return urlunsplit((parsed.scheme.lower(), netloc, path, parsed.query, ""))

    @staticmethod
    def _trim(value: Any, limit: int) -> str:
        return str(value or "").strip()[:limit]

    @classmethod
    def _first_batch_success(cls, payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            return {}
        for field in ("successful", "unchanged"):
            rows = payload.get(field)
            if isinstance(rows, dict) and rows:
                item = next(iter(rows.values()))
                return item if isinstance(item, dict) else {}
        return {}

    @classmethod
    def _batch_error(cls, payload: Any, fallback: str) -> str:
        if not isinstance(payload, dict):
            return fallback
        failed = payload.get("failed")
        if isinstance(failed, dict) and failed:
            return cls._failure_message(next(iter(failed.values())))
        return fallback

    @staticmethod
    def _failure_message(detail: Any) -> str:
        if isinstance(detail, dict):
            return str(detail.get("message") or detail.get("error") or json.dumps(detail, ensure_ascii=False))[:1000]
        return str(detail or "未知 Zotero 写入错误")[:1000]


class ZoteroWebApiTransport:
    """Production adapter for the supported Zotero Web API write surface."""

    def __init__(self, config: ZoteroWebConfig, *, timeout: float = 20.0) -> None:
        self.config = config
        self.timeout = float(timeout)

    def request(self, method: str, resource: str, payload: Any | None = None) -> Any:
        if not self.config.configured:
            raise RuntimeError("Zotero Web API 尚未配置。")
        body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        url = f"{self.config.base_url.rstrip('/')}{self.config.library_resource}{resource}"
        headers = {
            "Accept": "application/json",
            "Zotero-API-Key": self.config.api_key,
            "Zotero-API-Version": "3",
            "User-Agent": "CliDeck/0.1",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(url, data=body, headers=headers, method=method.upper())
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:1000]
            except OSError:
                detail = ""
            message = detail or str(exc.reason or exc)
            raise RuntimeError(f"Zotero Web API {exc.code}: {message}") from exc
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("Zotero Web API 返回了无法解析的响应。") from exc
