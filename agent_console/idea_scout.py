from __future__ import annotations

import importlib
import json
import os
import sqlite3
import sys
import threading
from pathlib import Path
from typing import Any

from agent_console.paper_library import KnowledgeExport, PaperKnowledgeLibrary
from agent_console.zotero_library import LocalZoteroLibrary
from agent_console.zotero_pdf_bridge import LocalZoteroPdfBridge
from agent_console.zotero_sync import ZoteroCollectionSync


IDEA_SCOUT_SOURCE_KEYS = {
    "openalex",
    "openreview",
    "cvf",
    "acl",
    "dblp",
    "crossref",
    "semanticscholar",
    "arxiv",
}
IDEA_SCOUT_PRESETS = {"frugal", "balanced", "exploratory"}
IDEA_SCOUT_SORTS = {"rank_score", "year", "overall", "novelty"}


class IdeaScoutBridge:
    """A small, stable interface over the independently maintained IdeaScout project."""

    def __init__(
        self,
        root: Path | str | None = None,
        knowledge_library: PaperKnowledgeLibrary | None = None,
        zotero_library: LocalZoteroLibrary | None = None,
        zotero_sync: ZoteroCollectionSync | None = None,
        zotero_pdf_bridge: LocalZoteroPdfBridge | None = None,
    ) -> None:
        self.root = Path(root).expanduser().resolve() if root else self._default_root()
        self._knowledge_library = knowledge_library or PaperKnowledgeLibrary()
        self._zotero_library = zotero_library
        self._zotero_sync = zotero_sync
        self._zotero_pdf_bridge = zotero_pdf_bridge
        self._portal_module: Any | None = None
        self._portal_lock = threading.RLock()

    @classmethod
    def from_environment(cls) -> "IdeaScoutBridge":
        configured = os.environ.get("CLIDECK_IDEA_SCOUT_ROOT") or os.environ.get("IDEA_SCOUT_ROOT")
        return cls(
            configured or None,
            zotero_library=LocalZoteroLibrary.from_environment(),
            zotero_sync=ZoteroCollectionSync.from_environment(),
            zotero_pdf_bridge=LocalZoteroPdfBridge.from_environment(),
        )

    def workspace(
        self,
        *,
        library_id: str = "",
        query: str = "",
        priority: str = "",
        sort: str = "rank_score",
        topic: str = "",
        limit: int = 60,
    ) -> dict[str, Any]:
        status = self.status()
        if not status["available"]:
            return {
                **status,
                "libraries": [],
                "library": None,
                "papers": [],
                "jobs": [],
                "source_status": {},
                "search_options": self._fallback_search_options(),
                "topic_map": None,
                "knowledge": self._knowledge_library.summarize({}, []),
                "zotero": self._zotero_snapshot([]),
                "counts": {"total": 0, "keep": 0, "shown": 0, "matched": 0},
            }

        libraries = self._libraries()
        selected = next((item for item in libraries if item["library_id"] == library_id), None)
        if selected is None:
            selected = libraries[0] if libraries else None

        jobs, source_status, search_options = self._runtime_status()
        if selected is None:
            return {
                **status,
                "libraries": [],
                "library": None,
                "papers": [],
                "jobs": jobs,
                "source_status": source_status,
                "search_options": search_options,
                "topic_map": None,
                "knowledge": self._knowledge_library.summarize({}, []),
                "zotero": self._zotero_snapshot([]),
                "counts": {"total": 0, "keep": 0, "shown": 0},
            }

        rows = self._read_articles(Path(selected["db_path"]))
        papers = [self._paper_from_row(row) for row in rows]
        for paper in papers:
            paper["knowledge"] = self._knowledge_library.paper_status(paper)
        all_papers = papers
        zotero = self._attach_zotero(all_papers)
        total = len(papers)
        keep = sum(1 for paper in papers if paper["priority"] == "keep")
        avg_rank = sum(float(paper["rank_score"] or 0) for paper in papers) / total if total else 0.0
        top_rank = max((float(paper["rank_score"] or 0) for paper in papers), default=0.0)
        topic_map = self._localized_topic_map(selected)
        topic_labels: dict[int, list[dict[str, str]]] = {}
        for cluster in (topic_map or {}).get("clusters", []):
            label = str(cluster.get("label") or "")
            cluster_id = str(cluster.get("id") or "")
            for value in cluster.get("article_ids", []):
                try:
                    article_id = int(value)
                except (TypeError, ValueError):
                    continue
                topic_labels.setdefault(article_id, []).append({"id": cluster_id, "label": label})
        for paper in papers:
            paper["topics"] = topic_labels.get(paper["id"], [])
        topic_ids = self._topic_article_ids(topic_map, topic)
        if topic and topic_ids is not None:
            papers = [paper for paper in papers if paper["id"] in topic_ids]
        filtered = self._filter_papers(papers, query=query, priority=priority, sort=sort)
        bounded_limit = max(1, min(int(limit or 60), 1000))

        return {
            **status,
            "libraries": libraries,
            "library": selected,
            "papers": filtered[:bounded_limit],
            "jobs": jobs,
            "source_status": source_status,
            "search_options": search_options,
            "topic_map": topic_map,
            "knowledge": self._knowledge_library.summarize(selected, all_papers),
            "zotero": zotero,
            "counts": {
                "total": total,
                "keep": keep,
                "shown": min(len(filtered), bounded_limit),
                "matched": len(filtered),
                "average_rank": round(avg_rank, 2),
                "top_rank": round(top_rank, 2),
            },
        }

    def topic_map(self, library_id: str, *, force: bool = False) -> dict[str, Any]:
        portal = self._portal()
        library = self._library(library_id)
        db_path = Path(library["db_path"])
        articles = portal.fetch_all_articles(db_path)
        topic_map = None if force else portal.read_topic_map(library_id)
        cached = topic_map is not None
        if topic_map is None:
            topic_map = portal.generate_topic_map(library_id, library, articles)
            portal.write_topic_map(library_id, topic_map)
        localized = portal.localized_topic_map(
            topic_map,
            [portal.localize_article(article, "zh") for article in articles],
            "zh",
            portal.read_citation_map(library_id),
        )
        return {"cached": cached, "topic_map": localized}

    def citation_map(self, library_id: str, *, force: bool = False) -> dict[str, Any]:
        portal = self._portal()
        library = self._library(library_id)
        db_path = Path(library["db_path"])
        articles = portal.fetch_all_articles(db_path)
        citation_map = None if force else portal.read_citation_map(library_id)
        cached = citation_map is not None
        if citation_map is None:
            citation_map = portal.generate_citation_map(library_id, articles)
            portal.write_citation_map(library_id, citation_map)
        topic_map = portal.read_topic_map(library_id)
        localized = portal.localized_topic_map(
            topic_map,
            [portal.localize_article(article, "zh") for article in articles],
            "zh",
            citation_map,
        )
        return {"cached": cached, "citation_map": citation_map, "topic_map": localized}

    def export_library(self, library_id: str) -> dict[str, Any]:
        portal = self._portal()
        library = self._library(library_id)
        articles = portal.fetch_all_articles(Path(library["db_path"]))
        return portal.build_library_export(library, articles)

    def start_job(self, payload: dict[str, Any]) -> dict[str, Any]:
        portal = self._portal()
        normalized = dict(payload)
        normalized["preset"] = self._preset(payload.get("preset"))
        normalized["sources"] = self._sources(payload.get("sources"))
        normalized["translate"] = self._boolean(payload.get("translate"), True)
        normalized["import_portal"] = True
        normalized["citation_expansion"] = self._boolean(payload.get("citation_expansion"), False)
        normalized["fulltext_analysis"] = self._boolean(payload.get("fulltext_analysis"), False)
        try:
            options = portal.scout_options_from_payload(normalized)
            job = portal.start_scout_job(options)
        except ValueError:
            raise
        except Exception as exc:
            raise RuntimeError(f"IdeaScout could not start the paper search: {exc}") from exc
        return self._public_job(portal.serialize_job(job))

    def article(self, library_id: str, article_id: int) -> dict[str, Any]:
        library = next((item for item in self._libraries() if item["library_id"] == library_id), None)
        if library is None:
            raise KeyError(library_id)
        row = self._read_article(Path(library["db_path"]), int(article_id))
        if row is None:
            raise KeyError(f"{library_id}:{article_id}")
        paper = self._paper_detail_from_row(row)
        self._attach_zotero([paper])
        return paper

    def knowledge_export(self, library_id: str, export_format: str) -> KnowledgeExport:
        library = self._library(library_id)
        rows = self._read_articles(Path(library["db_path"]))
        papers = [self._paper_detail_from_row(row) for row in rows]
        return self._knowledge_library.export(library, papers, export_format)

    def zotero_missing_export(self, library_id: str) -> KnowledgeExport:
        library = self._library(library_id)
        rows = self._read_articles(Path(library["db_path"]))
        papers = [self._paper_detail_from_row(row) for row in rows]
        zotero = self._zotero_snapshot(papers)
        matched_ids = {int(item.get("article_id") or 0) for item in zotero.get("matches", [])}
        missing = [paper for paper in papers if int(paper.get("id") or 0) not in matched_ids]
        return self._knowledge_library.export(library, missing, "bibtex")

    def sync_zotero_collection(
        self,
        library_id: str,
        *,
        collection_name: str = "",
        dry_run: bool = True,
    ) -> dict[str, Any]:
        if self._zotero_sync is None:
            raise RuntimeError("Zotero Web API 同步模块不可用。")
        library = self._library(library_id)
        rows = self._read_articles(Path(library["db_path"]))
        papers = [self._paper_detail_from_row(row) for row in rows]
        local = self._zotero_snapshot(papers)
        return self._zotero_sync.sync(
            library,
            papers,
            local_matches=local.get("matches", []),
            collection_name=collection_name,
            dry_run=dry_run,
        )

    def zotero_settings(self) -> dict[str, Any]:
        if self._zotero_sync is None:
            return {
                "write_mode": "bibtex_import",
                "can_write": False,
                "write_configured": False,
                "write_reason": "Zotero Web API 同步模块不可用。",
            }
        return self._zotero_sync.status()

    def configure_zotero(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._zotero_sync is None:
            raise RuntimeError("Zotero Web API 同步模块不可用。")
        return self._zotero_sync.configure(
            str(payload.get("library_id") or payload.get("user_id") or ""),
            str(payload.get("api_key") or ""),
            library_type=str(payload.get("library_type") or "user"),
        )

    def clear_zotero_settings(self) -> dict[str, Any]:
        if self._zotero_sync is None:
            raise RuntimeError("Zotero Web API 同步模块不可用。")
        return self._zotero_sync.clear_credentials()

    def zotero_pdf_bridge_status(self) -> dict[str, Any]:
        if self._zotero_pdf_bridge is None:
            return {
                "available": False,
                "running": False,
                "configured": False,
                "installed": False,
                "registered": False,
                "enabled": False,
                "package_ready": False,
                "manual_install_required": False,
                "restart_required": False,
                "plugin_path": "",
                "reason": "本地 PDF 桥接模块不可用。",
            }
        return self._zotero_pdf_bridge.status()

    def configure_zotero_pdf_bridge(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._zotero_pdf_bridge is None:
            raise RuntimeError("本地 PDF 桥接模块不可用。")
        return self._zotero_pdf_bridge.configure(str(payload.get("download_root") or ""))

    def install_zotero_pdf_bridge(self) -> dict[str, Any]:
        if self._zotero_pdf_bridge is None:
            raise RuntimeError("本地 PDF 桥接模块不可用。")
        return self._zotero_pdf_bridge.install_plugin()

    def zotero_pdf_bridge_plugin_package(self) -> Path:
        if self._zotero_pdf_bridge is None:
            raise RuntimeError("本地 PDF 桥接模块不可用。")
        return self._zotero_pdf_bridge.plugin_package()

    def sync_zotero_local_pdfs(self, library_id: str, *, dry_run: bool = True) -> dict[str, Any]:
        if self._zotero_pdf_bridge is None:
            raise RuntimeError("本地 PDF 桥接模块不可用。")
        library = self._library(library_id)
        rows = self._read_articles(Path(library["db_path"]))
        papers = [self._paper_detail_from_row(row) for row in rows]
        local = self._zotero_snapshot(papers)
        report = self._zotero_pdf_bridge.sync(
            library,
            papers,
            local_matches=local.get("matches", []),
            dry_run=dry_run,
        )
        if not dry_run and self._zotero_library is not None:
            self._zotero_library.invalidate()
        return report

    def prepare_zotero_pdf_recovery(self, library_id: str, *, dry_run: bool = True) -> dict[str, Any]:
        if self._zotero_pdf_bridge is None:
            raise RuntimeError("本地 PDF 桥接模块不可用。")
        library = self._library(library_id)
        rows = self._read_articles(Path(library["db_path"]))
        papers = [self._paper_detail_from_row(row) for row in rows]
        local = self._zotero_snapshot(papers)
        return self._zotero_pdf_bridge.prepare_recovery(
            library,
            papers,
            local_matches=local.get("matches", []),
            dry_run=dry_run,
        )

    def article_knowledge_export(
        self,
        library_id: str,
        article_id: int,
        export_format: str = "markdown",
    ) -> KnowledgeExport:
        library = self._library(library_id)
        row = self._read_article(Path(library["db_path"]), int(article_id))
        if row is None:
            raise KeyError(f"{library_id}:{article_id}")
        paper = self._paper_detail_from_row(row)
        return self._knowledge_library.export(library, [paper], export_format, paper=paper)

    def job(self, job_id: str) -> dict[str, Any]:
        portal = self._portal()
        try:
            payload = portal.get_scout_job(job_id)
        except Exception as exc:
            if getattr(exc, "status_code", None) == 404:
                raise KeyError(job_id) from exc
            raise
        return self._public_job(payload)

    def analyze(self, library_id: str, article_id: int, *, force: bool = False) -> dict[str, Any]:
        portal = self._portal()
        try:
            library, db_path, _article = portal.validate_paper_analysis_target(library_id, int(article_id))
            job = portal.start_paper_analysis_job(library, db_path, int(article_id), bool(force))
        except Exception as exc:
            if getattr(exc, "status_code", None) == 404:
                raise KeyError(f"{library_id}:{article_id}") from exc
            raise
        return self._public_job(portal.serialize_job(job))

    def status(self) -> dict[str, Any]:
        if self.root is None:
            return {"available": False, "root": "", "reason": "未找到 IdeaScout 项目目录。"}
        required = [self.root / "idea_scout", self.root / "web" / "library_registry.json"]
        if not self.root.exists():
            return {"available": False, "root": str(self.root), "reason": "IdeaScout 项目目录不存在。"}
        if not required[0].is_dir():
            return {"available": False, "root": str(self.root), "reason": "目录中没有 idea_scout Python 模块。"}
        if not required[1].is_file():
            return {"available": False, "root": str(self.root), "reason": "还没有可读取的论文资料库。"}
        return {"available": True, "root": str(self.root), "reason": ""}

    def _zotero_snapshot(self, papers: list[dict[str, Any]]) -> dict[str, Any]:
        if self._zotero_library is None:
            snapshot = LocalZoteroLibrary.unavailable_snapshot(len(papers))
        else:
            snapshot = self._zotero_library.snapshot(papers)
        if self._zotero_sync is not None:
            snapshot.update(self._zotero_sync.status())
        if self._zotero_pdf_bridge is not None:
            snapshot["local_pdf_bridge"] = self._zotero_pdf_bridge.status()
        return snapshot

    def _attach_zotero(self, papers: list[dict[str, Any]]) -> dict[str, Any]:
        snapshot = self._zotero_snapshot(papers)
        by_article_id = {
            int(item.get("article_id") or 0): item
            for item in snapshot.get("matches", [])
            if isinstance(item, dict)
        }
        for paper in papers:
            paper["zotero"] = by_article_id.get(
                int(paper.get("id") or 0),
                {"linked": False, "article_id": int(paper.get("id") or 0)},
            )
        return snapshot

    @staticmethod
    def _default_root() -> Path | None:
        candidates = [Path("D:/research-idea-scout"), Path.home() / "research-idea-scout"]
        return next((candidate.resolve() for candidate in candidates if candidate.exists()), None)

    def _portal(self) -> Any:
        if self.root is None or not self.root.exists():
            raise RuntimeError("IdeaScout project is unavailable")
        with self._portal_lock:
            if self._portal_module is not None:
                return self._portal_module
            root_text = str(self.root)
            if root_text not in sys.path:
                sys.path.insert(0, root_text)
            importlib.invalidate_caches()
            module = importlib.import_module("web.app.main")
            module_root = Path(getattr(module, "ROOT_DIR", "")).resolve()
            if module_root != self.root:
                raise RuntimeError(f"another web.app.main module is already loaded from {module_root}")
            self._portal_module = module
            return module

    def _libraries(self) -> list[dict[str, Any]]:
        if self.root is None:
            return []
        registry_path = self.root / "web" / "library_registry.json"
        try:
            raw = json.loads(registry_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        if not isinstance(raw, list):
            return []
        libraries: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            db_path = self._registered_db_path(item)
            library_id = str(item.get("library_id") or "").strip()
            if not library_id or db_path is None:
                continue
            diagnostics = item.get("diagnostics") if isinstance(item.get("diagnostics"), dict) else {}
            libraries.append(
                {
                    "library_id": library_id,
                    "display_name": str(item.get("display_name") or item.get("profile_name") or library_id),
                    "description": str(item.get("description") or ""),
                    "created_at": str(item.get("created_at") or ""),
                    "profile_name": str(item.get("profile_name") or ""),
                    "preset": str(item.get("preset") or ""),
                    "sources": [str(value) for value in item.get("sources", []) if str(value)],
                    "article_count": int(item.get("article_count") or 0),
                    "keep_count": int(item.get("keep_count") or 0),
                    "db_path": str(db_path),
                    "diagnostics": {
                        "raw_rows": diagnostics.get("raw_rows"),
                        "deduped_rows": diagnostics.get("deduped_rows"),
                        "kept": diagnostics.get("kept"),
                        "by_source": diagnostics.get("by_source") if isinstance(diagnostics.get("by_source"), dict) else {},
                        "citation_expansion": diagnostics.get("citation_expansion") if isinstance(diagnostics.get("citation_expansion"), dict) else {},
                    },
                }
            )
        return libraries

    def _library(self, library_id: str) -> dict[str, Any]:
        library = next((item for item in self._libraries() if item["library_id"] == library_id), None)
        if library is None:
            raise KeyError(library_id)
        return library

    def _registered_db_path(self, item: dict[str, Any]) -> Path | None:
        if self.root is None:
            return None
        value = str(item.get("db_path") or "").strip()
        if not value:
            return None
        try:
            path = Path(value).expanduser().resolve()
            path.relative_to(self.root)
        except (OSError, RuntimeError, ValueError):
            return None
        return path if path.is_file() else None

    @staticmethod
    def _read_articles(db_path: Path) -> list[dict[str, Any]]:
        uri = db_path.resolve().as_uri() + "?mode=ro"
        try:
            with sqlite3.connect(uri, uri=True) as connection:
                connection.row_factory = sqlite3.Row
                rows = connection.execute("SELECT * FROM articles").fetchall()
        except sqlite3.Error as exc:
            raise RuntimeError(f"无法读取 IdeaScout 资料库：{exc}") from exc
        return [dict(row) for row in rows]

    @staticmethod
    def _read_article(db_path: Path, article_id: int) -> dict[str, Any] | None:
        uri = db_path.resolve().as_uri() + "?mode=ro"
        try:
            with sqlite3.connect(uri, uri=True) as connection:
                connection.row_factory = sqlite3.Row
                row = connection.execute("SELECT * FROM articles WHERE id = ?", (int(article_id),)).fetchone()
        except sqlite3.Error as exc:
            raise RuntimeError(f"无法读取 IdeaScout 论文：{exc}") from exc
        return dict(row) if row is not None else None

    def _paper_detail_from_row(self, row: dict[str, Any]) -> dict[str, Any]:
        paper = self._paper_from_row(row)
        paper["reports_markdown"] = {
            "paper_analysis_zh": str(row.get("paper_analysis_zh_md") or ""),
            "paper_analysis_en": str(row.get("paper_analysis_en_md") or ""),
            "deep_analysis_zh": str(row.get("deep_analysis_zh_md") or ""),
            "deep_analysis_en": str(row.get("deep_analysis_en_md") or ""),
        }
        paper["knowledge"] = self._knowledge_library.paper_status(paper)
        return paper

    @classmethod
    def _paper_from_row(cls, row: dict[str, Any]) -> dict[str, Any]:
        raw = cls._json_object(row.get("raw_json"))
        scores = cls._json_object(row.get("scores_json"))
        research_fields = cls._json_object(row.get("research_fields_json"))
        analysis_components = cls._json_object(row.get("analysis_components_json"))
        fulltext_review = cls._json_object(row.get("fulltext_review_zh_json")) or cls._json_object(row.get("fulltext_review_json"))

        def localized(name: str) -> str:
            return str(raw.get(f"{name}_zh") or row.get(name) or raw.get(name) or "").strip()

        authors = row.get("authors")
        if isinstance(authors, str):
            try:
                authors = json.loads(authors)
            except json.JSONDecodeError:
                authors = [authors] if authors else []
        if not isinstance(authors, list):
            authors = []
        normalized_authors = []
        for author in authors:
            if isinstance(author, dict):
                normalized_authors.append(str(author.get("name") or author.get("display_name") or "").strip())
            else:
                normalized_authors.append(str(author).strip())

        reports = {
            "paper_analysis_zh": bool(str(row.get("paper_analysis_zh_md") or "").strip()),
            "paper_analysis_en": bool(str(row.get("paper_analysis_en_md") or "").strip()),
            "deep_analysis_zh": bool(str(row.get("deep_analysis_zh_md") or "").strip()),
            "deep_analysis_en": bool(str(row.get("deep_analysis_en_md") or "").strip()),
        }
        return {
            "id": int(row.get("id") or 0),
            "title": str(row.get("title") or raw.get("title") or "Untitled paper"),
            "abstract": localized("abstract"),
            "authors": [name for name in normalized_authors if name],
            "year": row.get("year") or raw.get("year"),
            "venue": str(row.get("venue") or raw.get("venue") or ""),
            "url": str(row.get("url") or raw.get("url") or raw.get("pdf_url") or ""),
            "pdf_url": str(raw.get("pdf_url") or ""),
            "doi": str(raw.get("doi") or ""),
            "arxiv_id": str(raw.get("arxiv_id") or ""),
            "source_paper_id": str(raw.get("paper_id") or ""),
            "source": str(raw.get("source") or ""),
            "source_query": str(raw.get("source_query") or ""),
            "discovery_method": str(raw.get("discovery_method") or ""),
            "provenance": [item for item in raw.get("provenance", []) if isinstance(item, dict)]
            if isinstance(raw.get("provenance"), list)
            else [],
            "citation_count": cls._number(raw.get("citation_count")),
            "priority": str(row.get("priority") or "maybe").lower(),
            "profile_name": str(row.get("profile_name") or raw.get("profile_name") or ""),
            "idea_core": localized("idea_core"),
            "transferable_mechanism": localized("transferable_mechanism"),
            "fit_reason": localized("fit_reason"),
            "risk_or_limitation": localized("risk_or_limitation"),
            "rank_score": cls._number(row.get("rank_score")),
            "score_overall_fit": cls._number(row.get("score_overall_fit")),
            "score_theory_novelty": cls._number(row.get("score_theory_novelty")),
            "scores": scores,
            "topics": [],
            "fulltext_status": str(row.get("fulltext_status") or ""),
            "fulltext_source_type": str(row.get("fulltext_source_type") or ""),
            "fulltext_source_url": str(row.get("fulltext_source_url") or ""),
            "fulltext_evidence_depth": str(row.get("fulltext_evidence_depth") or ""),
            "fulltext_error": str(row.get("fulltext_error") or ""),
            "screening_basis": str(row.get("screening_basis") or ""),
            "abstract_rank_score": cls._number(row.get("abstract_rank_score")),
            "fulltext_rank_score": cls._number(row.get("fulltext_rank_score")),
            "fulltext_score_delta": cls._number(row.get("fulltext_score_delta")),
            "fulltext_review_status": str(row.get("fulltext_review_status") or ""),
            "fulltext_review_source_type": str(row.get("fulltext_review_source_type") or ""),
            "fulltext_review_evidence_depth": str(row.get("fulltext_review_evidence_depth") or ""),
            "fulltext_review_error": str(row.get("fulltext_review_error") or ""),
            "fulltext_review": fulltext_review,
            "analysis_status": str(row.get("analysis_status") or "not_requested"),
            "analysis_generated_at": str(row.get("analysis_generated_at") or ""),
            "analysis_components": analysis_components,
            "research_fields": research_fields.get("zh") if isinstance(research_fields.get("zh"), dict) else {},
            "reports": reports,
        }

    @staticmethod
    def _filter_papers(
        papers: list[dict[str, Any]],
        *,
        query: str,
        priority: str,
        sort: str,
    ) -> list[dict[str, Any]]:
        needle = str(query or "").strip().lower()
        normalized_priority = str(priority or "").strip().lower()
        result = []
        for paper in papers:
            if normalized_priority and paper["priority"] != normalized_priority:
                continue
            if needle:
                text = " ".join(
                    str(paper.get(key) or "")
                    for key in ("title", "abstract", "venue", "idea_core", "transferable_mechanism", "fit_reason", "risk_or_limitation")
                ).lower()
                if needle not in text:
                    continue
            result.append(paper)
        normalized_sort = sort if sort in IDEA_SCOUT_SORTS else "rank_score"
        sort_key = {
            "rank_score": "rank_score",
            "year": "year",
            "overall": "score_overall_fit",
            "novelty": "score_theory_novelty",
        }[normalized_sort]
        result.sort(key=lambda paper: IdeaScoutBridge._number(paper.get(sort_key)), reverse=True)
        return result

    def _runtime_status(self) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
        try:
            portal = self._portal()
            jobs = [self._public_job(job) for job in portal.recent_jobs()]
            source_status = portal.source_configuration_status()
            return (
                jobs,
                source_status if isinstance(source_status, dict) else {},
                self._search_options(portal),
            )
        except Exception:
            return [], {}, self._fallback_search_options()

    def _localized_topic_map(self, library: dict[str, Any]) -> dict[str, Any] | None:
        try:
            portal = self._portal()
            raw = portal.read_topic_map(library["library_id"])
            if raw is None:
                return None
            articles = portal.fetch_all_articles(Path(library["db_path"]))
            localized = [portal.localize_article(article, "zh") for article in articles]
            return portal.localized_topic_map(
                raw,
                localized,
                "zh",
                portal.read_citation_map(library["library_id"]),
            )
        except Exception:
            return None

    @staticmethod
    def _topic_article_ids(topic_map: dict[str, Any] | None, topic: str) -> set[int] | None:
        if not topic:
            return None
        for cluster in (topic_map or {}).get("clusters", []):
            if str(cluster.get("id") or "") != topic:
                continue
            ids: set[int] = set()
            for value in cluster.get("article_ids", []):
                try:
                    ids.add(int(value))
                except (TypeError, ValueError):
                    continue
            return ids
        return set()

    @staticmethod
    def _search_options(portal: Any) -> dict[str, Any]:
        fallback = IdeaScoutBridge._fallback_search_options()
        try:
            fallback.update(
                {
                    "source_presets": portal.source_presets("zh"),
                    "source_items": portal.source_status_items("zh"),
                    "preset_limits": portal.preset_limit_defaults(),
                    "codex_models": portal.codex_model_options("zh"),
                    "default_codex_cmd": portal.default_codex_cmd(),
                    "max_seed_file_mb": int(getattr(portal, "MAX_SEED_FILE_MB", 12)),
                }
            )
        except Exception:
            pass
        return fallback

    @staticmethod
    def _fallback_search_options() -> dict[str, Any]:
        return {
            "source_presets": [
                {"label": "快速默认", "description": "覆盖广、速度快，适合先跑通。", "sources": ["openalex", "arxiv"]},
                {"label": "AI 会议增强", "description": "补充常用 AI 会议与元数据来源。", "sources": ["openalex", "arxiv", "openreview", "dblp", "crossref"]},
                {"label": "全量探索", "description": "加入慢速补充来源，耗时更长。", "sources": ["openalex", "arxiv", "openreview", "cvf", "acl", "dblp", "crossref", "semanticscholar"]},
            ],
            "source_items": [],
            "preset_limits": {},
            "codex_models": [{"value": "", "label": "使用 Codex 默认模型"}],
            "default_codex_cmd": "codex exec",
            "max_seed_file_mb": 12,
        }

    @staticmethod
    def _public_job(job: dict[str, Any]) -> dict[str, Any]:
        manifest = job.get("manifest") if isinstance(job.get("manifest"), dict) else {}
        library = manifest.get("library") if isinstance(manifest.get("library"), dict) else {}
        return {
            "job_id": str(job.get("job_id") or ""),
            "kind": str(job.get("kind") or "scout"),
            "status": str(job.get("status") or "unknown"),
            "created_at": str(job.get("created_at") or ""),
            "started_at": str(job.get("started_at") or ""),
            "finished_at": str(job.get("finished_at") or ""),
            "error": str(job.get("error") or ""),
            "log_tail": str(job.get("log_tail") or "")[-8000:],
            "library_id": str(job.get("library_id") or library.get("library_id") or ""),
            "article_id": job.get("article_id"),
        }

    @staticmethod
    def _json_object(value: Any) -> dict[str, Any]:
        if isinstance(value, dict):
            return value
        if not isinstance(value, str) or not value.strip():
            return {}
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    @staticmethod
    def _number(value: Any) -> float:
        try:
            return float(value or 0)
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _boolean(value: Any, default: bool) -> bool:
        if value is None:
            return default
        if isinstance(value, str):
            return value.strip().lower() not in {"", "0", "false", "no", "off"}
        return bool(value)

    @staticmethod
    def _preset(value: Any) -> str:
        normalized = str(value or "frugal").lower()
        return normalized if normalized in IDEA_SCOUT_PRESETS else "frugal"

    @staticmethod
    def _sources(value: Any) -> list[str]:
        rows = value if isinstance(value, list) else []
        normalized = [str(item).lower() for item in rows if str(item).lower() in IDEA_SCOUT_SOURCE_KEYS]
        return normalized or ["openalex", "arxiv"]
