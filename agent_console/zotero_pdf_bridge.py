from __future__ import annotations

import configparser
import html
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, getproxies, proxy_bypass


PLUGIN_ID = "clideck-bridge@local"
PLUGIN_VERSION = "0.2.0"
_CLASH_FAKE_IPV4_NETWORK = ipaddress.ip_network("198.18.0.0/15")
_IPV6_UNIQUE_LOCAL_NETWORK = ipaddress.ip_network("fc00::/7")


class ZoteroPdfBridgeTransport(Protocol):
    def status(self) -> dict[str, Any]: ...

    def attach(self, token: str, payload: Mapping[str, Any]) -> dict[str, Any]: ...

    def sync(self, token: str, payload: Mapping[str, Any]) -> dict[str, Any]: ...


class PdfDownloader(Protocol):
    def download(self, url: str, destination: Path) -> dict[str, Any]: ...


class PdfSourceResolver(Protocol):
    def candidates(self, paper: Mapping[str, Any]) -> list[str]: ...


class OpenAlexPdfSourceResolver:
    """Resolve legitimate open-access PDF mirrors for a paper DOI."""

    def __init__(self, *, timeout: float = 15.0) -> None:
        self.timeout = float(timeout)
        self._cache: dict[str, list[str]] = {}
        self._blocked_until = 0.0

    def candidates(self, paper: Mapping[str, Any]) -> list[str]:
        doi = self._normalize_doi(paper.get("doi"))
        title = str(paper.get("title") or "").strip()
        if doi:
            parameters = {"filter": f"doi:{doi}", "per-page": 1}
        elif title:
            parameters = {"search": title, "per-page": 5}
        else:
            return []
        cache_key = f"doi:{doi}" if doi else f"title:{self._normalize_title(title)}"
        if cache_key in self._cache:
            return list(self._cache[cache_key])
        if time.monotonic() < self._blocked_until:
            return []
        parameters["select"] = "title,best_oa_location,primary_location,locations"
        query = urlencode(parameters)
        request = Request(
            f"https://api.openalex.org/works?{query}",
            headers={"Accept": "application/json", "User-Agent": "CliDeck/0.1 (+local Zotero PDF bridge)"},
        )
        try:
            with build_opener().open(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if exc.code == 429:
                try:
                    retry_after = max(1.0, float(exc.headers.get("Retry-After") or 60))
                except (TypeError, ValueError):
                    retry_after = 60.0
                self._blocked_until = time.monotonic() + retry_after
            return []
        except (URLError, OSError, ValueError, RuntimeError, json.JSONDecodeError):
            return []
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list):
            return []
        works = [work for work in results if isinstance(work, dict)]
        if not doi:
            normalized_title = self._normalize_title(title)
            works = [
                work
                for work in works
                if normalized_title and self._normalize_title(work.get("title")) == normalized_title
            ]
        locations = []
        for work in works:
            locations.extend([work.get("best_oa_location"), work.get("primary_location")])
            if isinstance(work.get("locations"), list):
                locations.extend(work["locations"])
        candidates: list[str] = []
        for location in locations:
            if not isinstance(location, dict):
                continue
            value = str(location.get("pdf_url") or "").strip()
            try:
                parsed = urlsplit(value)
            except ValueError:
                continue
            if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname or value in candidates:
                continue
            candidates.append(value)
        self._cache[cache_key] = list(candidates)
        return candidates

    @staticmethod
    def _normalize_doi(value: Any) -> str:
        doi = str(value or "").strip()
        doi = re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", doi, flags=re.IGNORECASE).strip()
        return doi.lower() if doi.lower().startswith("10.") and "/" in doi else ""

    @staticmethod
    def _normalize_title(value: Any) -> str:
        title = html.unescape(str(value or "")).casefold()
        return " ".join(re.sub(r"[^\w]+", " ", title, flags=re.UNICODE).split())


@dataclass(frozen=True)
class ZoteroPdfBridgeConfig:
    token: str
    allowed_root: Path


class LocalZoteroPdfBridge:
    """Create a local Zotero collection and link locally downloaded PDFs.

    Callers see only status/configuration/install/sync/recovery preparation.
    Profile discovery, secret exchange, metadata normalization, path
    containment, deterministic filenames, HTTP safety, Zotero deduplication
    and partial failures stay behind this interface.
    """

    def __init__(
        self,
        *,
        config_path: Path | str | None = None,
        plugin_source: Path | str | None = None,
        profiles_root: Path | str | None = None,
        transport: ZoteroPdfBridgeTransport | None = None,
        downloader: PdfDownloader | None = None,
        pdf_resolver: PdfSourceResolver | None = None,
    ) -> None:
        self.config_path = Path(config_path).expanduser().resolve() if config_path else self._default_config_path()
        self.plugin_source = (
            Path(plugin_source).expanduser().resolve()
            if plugin_source
            else Path(__file__).with_name("zotero_plugin").resolve()
        )
        self.profiles_root = (
            Path(profiles_root).expanduser().resolve()
            if profiles_root
            else self._default_profiles_root()
        )
        self.transport = transport or ZoteroPdfBridgeHttpTransport()
        self.downloader = downloader or SafePdfDownloader()
        self.pdf_resolver = pdf_resolver or OpenAlexPdfSourceResolver()

    @classmethod
    def from_environment(cls) -> "LocalZoteroPdfBridge":
        return cls()

    def status(self) -> dict[str, Any]:
        config = self._ensure_config()
        package_path = self._package_path()
        package_ready = package_path.is_file()
        registered_addon = self._registered_addon()
        plugin: dict[str, Any] = {}
        reason = ""
        try:
            plugin = self.transport.status()
        except (HTTPError, URLError, OSError, ValueError, RuntimeError) as exc:
            reason = str(exc)
        running = bool(plugin.get("available"))
        configured = bool(plugin.get("configured"))
        registered = bool(registered_addon) or running
        enabled = running or bool(registered_addon and registered_addon.get("active"))
        if running and configured:
            status_reason = ""
        elif running:
            status_reason = str(plugin.get("reason") or "插件已运行，但尚未读取到 CliDeck 本地配置。")
        elif registered and not enabled:
            status_reason = "插件已安装但未启用，请在 Zotero 的插件管理器中启用它。"
        elif registered:
            status_reason = reason or "插件已登记但尚未运行；请重启 Zotero 后重新检测。"
        elif package_ready:
            status_reason = (
                "安装包已准备。请在 Zotero 中打开“工具 → 插件”，点击齿轮并选择“从文件安装”，"
                "然后选择下方安装包。"
            )
        else:
            status_reason = "尚未准备 CliDeck Local PDF Bridge 安装包。"
        return {
            "available": running and configured,
            "running": running,
            "configured": configured,
            "installed": registered,
            "registered": registered,
            "enabled": enabled,
            "package_ready": package_ready,
            "manual_install_required": package_ready and not registered,
            "restart_required": registered and enabled and not running,
            "version": str(plugin.get("version") or (registered_addon or {}).get("version") or PLUGIN_VERSION),
            "capabilities": [str(value) for value in (plugin.get("capabilities") or []) if str(value)],
            "download_root": str(config.allowed_root),
            "user_library_id": int(plugin.get("user_library_id") or 1),
            "plugin_path": str(package_path) if package_ready else "",
            "reason": status_reason,
        }

    def configure(self, download_root: Path | str) -> dict[str, Any]:
        current = self._ensure_config()
        root = self._validate_root(download_root)
        self._write_config(ZoteroPdfBridgeConfig(token=current.token, allowed_root=root))
        return self.status()

    def install_plugin(self) -> dict[str, Any]:
        self._ensure_config()
        destination = self._package_path()
        destination.parent.mkdir(parents=True, exist_ok=True)
        manifest = self.plugin_source / "manifest.json"
        bootstrap = self.plugin_source / "bootstrap.js"
        if not manifest.is_file() or not bootstrap.is_file():
            raise RuntimeError("CliDeck Zotero 插件源码不完整。")
        destination.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary_name = tempfile.mkstemp(prefix="clideck-bridge-", suffix=".xpi", dir=destination.parent)
        os.close(handle)
        temporary = Path(temporary_name)
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
                archive.write(manifest, "manifest.json")
                archive.write(bootstrap, "bootstrap.js")
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        report = self.status()
        report.update({"package_ready": True, "plugin_path": str(destination)})
        return report

    def plugin_package(self) -> Path:
        """Return the prepared XPI without exposing profile internals or secrets."""

        package = self._package_path()
        if not package.is_file():
            raise RuntimeError("CliDeck Zotero 插件安装包尚未准备。")
        return package

    def prepare_recovery(
        self,
        library: Mapping[str, Any],
        papers: Iterable[dict[str, Any]],
        *,
        local_matches: Iterable[dict[str, Any]] = (),
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Prepare a bounded, machine-readable PDF recovery task for Codex."""

        rows = [dict(paper) for paper in papers]
        config = self._ensure_config()
        local_by_article = self._local_matches_by_article(local_matches)
        library_dir = self._library_directory(config, library)
        manifest_path = library_dir / ".clideck-pdf-recovery.json"
        result_path = library_dir / ".clideck-pdf-recovery-result.json"
        already_has_pdf_count = 0
        ready_on_disk_count = 0
        entries: list[dict[str, Any]] = []
        for paper in rows:
            article_id = int(paper.get("id") or 0)
            local_match = local_by_article.get(article_id, {})
            if bool(local_match.get("has_pdf")):
                already_has_pdf_count += 1
                continue
            parent_key = str(local_match.get("key") or "")
            if self._existing_pdf_path(library_dir, paper, parent_key):
                ready_on_disk_count += 1
                continue
            destination = library_dir / self._pdf_filename(paper, "codex")
            entries.append(
                {
                    "article_id": article_id,
                    "title": str(paper.get("title") or "Untitled paper").strip()[:1000],
                    "authors": [
                        str(author).strip()[:500]
                        for author in (paper.get("authors") or [])
                        if str(author).strip()
                    ][:100],
                    "year": str(paper.get("year") or "").strip()[:32],
                    "venue": str(paper.get("venue") or "").strip()[:1000],
                    "doi": str(paper.get("doi") or "").strip()[:500],
                    "arxiv_id": str(paper.get("arxiv_id") or "").strip()[:200],
                    "landing_url": str(paper.get("url") or "").strip()[:8000],
                    "current_pdf_url": str(paper.get("pdf_url") or "").strip()[:8000],
                    "destination": str(destination),
                }
            )
        manifest = {
            "schema": "clideck.pdf-recovery/v1",
            "library_id": str(library.get("library_id") or ""),
            "library_name": str(library.get("display_name") or library.get("library_id") or "Idea Scout")[:200],
            "working_directory": str(library_dir),
            "result_path": str(result_path),
            "papers": entries,
        }
        prompt = self._recovery_prompt(manifest_path, result_path)
        if not dry_run and entries:
            library_dir.mkdir(parents=True, exist_ok=True)
            temporary = manifest_path.with_suffix(manifest_path.suffix + ".tmp")
            temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, manifest_path)
        return {
            "dry_run": bool(dry_run),
            "library_id": manifest["library_id"],
            "library_name": manifest["library_name"],
            "paper_count": len(rows),
            "already_has_pdf_count": already_has_pdf_count,
            "ready_on_disk_count": ready_on_disk_count,
            "recovery_count": len(entries),
            "working_directory": str(library_dir),
            "manifest_path": str(manifest_path),
            "result_path": str(result_path),
            "prompt": prompt,
        }

    def sync(
        self,
        library: Mapping[str, Any],
        papers: Iterable[dict[str, Any]],
        *,
        local_matches: Iterable[dict[str, Any]] = (),
        dry_run: bool = True,
    ) -> dict[str, Any]:
        rows = [dict(paper) for paper in papers]
        config = self._ensure_config()
        bridge_status = self.status()
        local_by_article = self._local_matches_by_article(local_matches)
        library_dir = self._library_directory(config, library)
        pdf_rows = [paper for paper in rows if self._valid_pdf_url(paper.get("pdf_url"))]
        matched_rows = [paper for paper in rows if int(paper.get("id") or 0) in local_by_article]
        already_rows = [
            paper
            for paper in rows
            if int(paper.get("id") or 0) in local_by_article
            if bool(local_by_article[int(paper.get("id") or 0)].get("has_pdf"))
        ]
        existing_paths: dict[int, Path] = {}
        for paper in rows:
            article_id = int(paper.get("id") or 0)
            if bool(local_by_article.get(article_id, {}).get("has_pdf")):
                continue
            parent_key = str(local_by_article.get(article_id, {}).get("key") or "")
            existing_path = self._existing_pdf_path(library_dir, paper, parent_key)
            if existing_path:
                existing_paths[article_id] = existing_path
        targets = [
            paper
            for paper in rows
            if not bool(local_by_article.get(int(paper.get("id") or 0), {}).get("has_pdf"))
            if self._valid_pdf_url(paper.get("pdf_url")) or int(paper.get("id") or 0) in existing_paths
        ]
        download_targets = [
            paper for paper in targets if int(paper.get("id") or 0) not in existing_paths
        ]
        proposed_paths: dict[int, Path] = {}
        for paper in targets:
            article_id = int(paper.get("id") or 0)
            parent_key = str(local_by_article.get(article_id, {}).get("key") or "")
            proposed_paths[article_id] = existing_paths.get(article_id) or library_dir / self._pdf_filename(paper, parent_key)
        collection_name = str(library.get("display_name") or library.get("library_id") or "Idea Scout").strip()[:200]
        plugin_papers = [
            self._plugin_paper(
                paper,
                source_library_id=str(library.get("library_id") or ""),
                parent_key=str(local_by_article.get(int(paper.get("id") or 0), {}).get("key") or ""),
                pdf_path=str(proposed_paths.get(int(paper.get("id") or 0), "")),
            )
            for paper in rows
        ]
        report: dict[str, Any] = {
            **bridge_status,
            "dry_run": bool(dry_run),
            "library_id": str(library.get("library_id") or ""),
            "library_name": collection_name,
            "collection_name": collection_name,
            "collection_key": "",
            "collection_uri": "",
            "will_create_collection": False,
            "created_collection": False,
            "paper_count": len(rows),
            "matched_item_count": len(matched_rows),
            "create_item_count": len(rows) - len(matched_rows),
            "add_to_collection_count": len(rows),
            "unchanged_item_count": 0,
            "created_item_count": 0,
            "added_to_collection_count": 0,
            "pdf_source_count": len(pdf_rows),
            "already_has_pdf_count": len(already_rows),
            "to_download_count": len(download_targets),
            "recovery_ready_count": len(existing_paths),
            "missing_pdf_source_count": sum(
                1
                for paper in rows
                if not self._valid_pdf_url(paper.get("pdf_url"))
                and int(paper.get("id") or 0) not in existing_paths
            ),
            "downloaded_count": 0,
            "fallback_download_count": 0,
            "reused_file_count": 0,
            "linked_count": 0,
            "already_linked_count": 0,
            "failed_count": 0,
            "failures": [],
            "download_root": str(config.allowed_root),
            "library_directory": str(library_dir),
            "complete": False,
        }
        if not bridge_status["available"]:
            raise RuntimeError(bridge_status["reason"] or "CliDeck Zotero 插件尚未连接。")

        failures: list[dict[str, Any]] = []
        if not dry_run:
            library_dir.mkdir(parents=True, exist_ok=True)
            by_article = {int(paper["article_id"]): paper for paper in plugin_papers}
            for paper in targets:
                article_id = int(paper.get("id") or 0)
                destination = proposed_paths[article_id]
                try:
                    if self._is_pdf_file(destination):
                        report["reused_file_count"] += 1
                    else:
                        primary_url = str(paper.get("pdf_url") or "").strip()
                        try:
                            self.downloader.download(primary_url, destination)
                            report["downloaded_count"] += 1
                        except (HTTPError, URLError, OSError, ValueError, RuntimeError) as primary_error:
                            errors = [str(primary_error)]
                            resolved = False
                            try:
                                alternatives = self.pdf_resolver.candidates(paper)
                            except (HTTPError, URLError, OSError, ValueError, RuntimeError):
                                alternatives = []
                            seen = {primary_url}
                            for alternative in alternatives:
                                alternative = str(alternative or "").strip()
                                if alternative in seen or not self._valid_pdf_url(alternative):
                                    continue
                                seen.add(alternative)
                                try:
                                    self.downloader.download(alternative, destination)
                                except (HTTPError, URLError, OSError, ValueError, RuntimeError) as fallback_error:
                                    errors.append(str(fallback_error))
                                    continue
                                report["downloaded_count"] += 1
                                report["fallback_download_count"] += 1
                                by_article[article_id]["pdf_source_url"] = alternative
                                resolved = True
                                break
                            if not resolved:
                                distinct_errors = list(dict.fromkeys(error for error in errors if error))
                                if len(seen) > 1:
                                    detail = "；".join(distinct_errors[:3])
                                    raise RuntimeError(f"所有 {len(seen)} 个 PDF 来源均失败：{detail}") from primary_error
                                raise
                except (HTTPError, URLError, OSError, ValueError, RuntimeError) as exc:
                    by_article[article_id]["pdf_path"] = ""
                    failures.append({"article_id": article_id, "stage": "download", "message": str(exc)[:1000]})

        plugin_report = self.transport.sync(
            config.token,
            {
                "library_id": int(bridge_status.get("user_library_id") or 1),
                "source_library_id": str(library.get("library_id") or ""),
                "collection_name": collection_name,
                "dry_run": bool(dry_run),
                "papers": plugin_papers,
            },
        )
        plugin_failures = plugin_report.get("failures")
        if isinstance(plugin_failures, list):
            failures.extend(dict(failure) for failure in plugin_failures if isinstance(failure, dict))
        report.update(plugin_report)
        report.update(
            {
                "failed_count": len(failures),
                "failures": failures,
                "complete": bool(plugin_report.get("complete")) and not failures,
            }
        )
        return report

    @staticmethod
    def _local_matches_by_article(local_matches: Iterable[dict[str, Any]]) -> dict[int, dict[str, Any]]:
        return {
            int(match.get("article_id") or 0): dict(match)
            for match in local_matches
            if isinstance(match, dict)
            and int(match.get("article_id") or 0)
            and str(match.get("library_type") or "user") == "user"
        }

    def _library_directory(
        self,
        config: ZoteroPdfBridgeConfig,
        library: Mapping[str, Any],
    ) -> Path:
        library_dir = (
            config.allowed_root / self._safe_name(library.get("display_name") or library.get("library_id"))
        ).resolve()
        if config.allowed_root not in library_dir.parents:
            raise RuntimeError("本地 PDF 资料库路径无效。")
        return library_dir

    def _existing_pdf_path(
        self,
        library_dir: Path,
        paper: Mapping[str, Any],
        parent_key: str,
    ) -> Path | None:
        candidates = [
            library_dir / self._pdf_filename(paper, parent_key),
            library_dir / self._pdf_filename(paper, "codex"),
        ]
        for candidate in dict.fromkeys(candidates):
            if self._is_pdf_file(candidate):
                return candidate
        return None

    @staticmethod
    def _recovery_prompt(manifest_path: Path, result_path: Path) -> str:
        return f"""Do not call update_plan. This batch is already fully specified; immediately read the manifest and begin the work.

你正在为 CliDeck 的本地科研论文库补全开放 PDF。

工作清单：{manifest_path.name}
结果清单：{result_path.name}

请完整读取工作清单，并逐篇执行：
1. 优先使用清单中的 arXiv ID；否则按标题、作者、年份和 DOI 搜索 arXiv 的同一论文预印本。
2. arXiv 没有时，再查 ACL Anthology、CVF Open Access、PMC/Europe PMC、作者主页或机构仓库。
3. 只有在标题与作者/DOI/年份能够确认是同一篇论文时才下载；不要下载相似标题的其他论文。
4. 不要绕过付费墙、验证码、浏览器安全挑战或登录限制。没有合法开放副本时记录 needs_manual 并继续下一篇。
5. 只能写入清单给出的 destination。先下载到同目录的 .part 临时文件，确认文件以 %PDF- 开头且不超过 100 MB，再原子重命名到 destination。
6. 不要修改 Idea Scout 数据库、Zotero 数据库、项目代码或工作清单之外的现有文件。
7. 将每篇的 article_id、status、source_url、destination、message 写入 {result_path.name}；status 只能是 downloaded、already_present、needs_manual 或 failed。

完成后汇总 downloaded / already_present / needs_manual / failed 数量，并提醒用户回到 CliDeck 点击“导入专题和 PDF”以挂接新文件。"""

    @classmethod
    def _plugin_paper(
        cls,
        paper: Mapping[str, Any],
        *,
        source_library_id: str,
        parent_key: str,
        pdf_path: str,
    ) -> dict[str, Any]:
        topics = paper.get("topics") if isinstance(paper.get("topics"), list) else []
        tags = []
        for topic in topics[:12]:
            value = topic.get("label") if isinstance(topic, dict) else topic
            text = str(value or "").strip()
            if text and text not in tags:
                tags.append(text[:200])
        identifiers = {
            "doi": str(paper.get("doi") or "").strip()[:500],
            "arxiv_id": str(paper.get("arxiv_id") or "").strip()[:200],
        }
        return {
            "article_id": int(paper.get("id") or 0),
            "source_library_id": source_library_id[:300],
            "parent_key": parent_key[:32],
            "title": str(paper.get("title") or "Untitled paper").strip()[:1000],
            "authors": [str(author).strip()[:500] for author in (paper.get("authors") or []) if str(author).strip()][:100],
            "year": str(paper.get("year") or "").strip()[:32],
            "venue": str(paper.get("venue") or "").strip()[:1000],
            "doi": identifiers["doi"],
            "arxiv_id": identifiers["arxiv_id"],
            "url": str(paper.get("url") or "").strip()[:8000],
            "abstract": str(paper.get("abstract") or paper.get("idea_core") or "").strip()[:30000],
            "tags": tags,
            "pdf_path": pdf_path,
            "pdf_source_url": str(paper.get("pdf_url") or "").strip()[:8000],
        }

    def _ensure_config(self) -> ZoteroPdfBridgeConfig:
        if self.config_path.is_file():
            try:
                payload = json.loads(self.config_path.read_text(encoding="utf-8"))
                token = str(payload.get("token") or "") if isinstance(payload, dict) else ""
                root = Path(str(payload.get("allowed_root") or "")).expanduser().resolve() if isinstance(payload, dict) else None
                if len(token) >= 32 and root:
                    return ZoteroPdfBridgeConfig(token=token, allowed_root=root)
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        config = ZoteroPdfBridgeConfig(token=secrets.token_urlsafe(32), allowed_root=self._default_download_root())
        self._write_config(config)
        return config

    def _write_config(self, config: ZoteroPdfBridgeConfig) -> None:
        config.allowed_root.mkdir(parents=True, exist_ok=True)
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.config_path.with_suffix(self.config_path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(
                {"version": 1, "token": config.token, "allowed_root": str(config.allowed_root)},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, self.config_path)

    def _validate_root(self, value: Path | str) -> Path:
        text = str(value or "").strip()
        if not text:
            raise ValueError("本地 PDF 目录不能为空。")
        root = Path(text).expanduser().resolve()
        if root == Path(root.anchor) or root == Path.home().resolve():
            raise ValueError("请选择主目录下的专用子目录，不能使用磁盘根目录或整个用户目录。")
        if root.exists() and not root.is_dir():
            raise ValueError("本地 PDF 路径不是目录。")
        root.mkdir(parents=True, exist_ok=True)
        return root

    def _package_path(self) -> Path:
        return (self.config_path.parent / "plugins" / f"{PLUGIN_ID}.xpi").resolve()

    def _registered_addon(self) -> dict[str, Any] | None:
        try:
            database = self._active_profile() / "extensions.json"
            if not database.is_file():
                return None
            payload = json.loads(database.read_text(encoding="utf-8"))
            addons = payload.get("addons") if isinstance(payload, dict) else None
            if not isinstance(addons, list):
                return None
            for addon in addons:
                if isinstance(addon, dict) and str(addon.get("id") or "") == PLUGIN_ID:
                    return addon
        except (OSError, RuntimeError, ValueError, json.JSONDecodeError):
            return None
        return None

    def _active_profile(self) -> Path:
        profiles_ini = self.profiles_root / "profiles.ini"
        if profiles_ini.is_file():
            parser = configparser.ConfigParser()
            parser.read(profiles_ini, encoding="utf-8")
            choices = []
            for section in parser.sections():
                if not section.lower().startswith("profile"):
                    continue
                value = parser.get(section, "Path", fallback="").strip()
                if not value:
                    continue
                profile = (self.profiles_root / value).resolve() if parser.getboolean(section, "IsRelative", fallback=True) else Path(value).resolve()
                choices.append((parser.getboolean(section, "Default", fallback=False), profile))
            existing = [profile for default, profile in sorted(choices, key=lambda row: not row[0]) if profile.is_dir()]
            if existing:
                return existing[0]
        candidates = [path for path in self.profiles_root.glob("Profiles/*") if path.is_dir()]
        if candidates:
            return max(candidates, key=lambda path: path.stat().st_mtime)
        raise RuntimeError("未找到可安装插件的 Zotero 用户配置。")

    @staticmethod
    def _safe_name(value: Any) -> str:
        text = re.sub(r"[^\w\-. ]+", " ", str(value or "").strip(), flags=re.UNICODE)
        return " ".join(text.split()).strip(" .")[:80] or "Idea Scout"

    @classmethod
    def _pdf_filename(cls, paper: Mapping[str, Any], parent_key: str) -> str:
        article_id = int(paper.get("id") or 0)
        title = cls._safe_name(paper.get("title"))[:70]
        key = re.sub(r"[^A-Za-z0-9]", "", parent_key)[:12] or "clideck"
        return f"{article_id:04d}-{key}-{title}.pdf"

    @staticmethod
    def _valid_pdf_url(value: Any) -> bool:
        try:
            parsed = urlsplit(str(value or "").strip())
            return parsed.scheme.lower() in {"http", "https"} and bool(parsed.hostname)
        except ValueError:
            return False

    @staticmethod
    def _is_pdf_file(path: Path) -> bool:
        try:
            if not path.is_file() or path.stat().st_size <= 4:
                return False
            with path.open("rb") as source:
                return source.read(5) == b"%PDF-"
        except OSError:
            return False

    @staticmethod
    def _default_config_path() -> Path:
        if sys.platform == "win32":
            root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
            return (root / "CliDeck" / "zotero-bridge.json").resolve()
        return (Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "clideck" / "zotero-bridge.json").resolve()

    @staticmethod
    def _default_download_root() -> Path:
        configured = str(os.environ.get("CLIDECK_ZOTERO_PDF_DIR") or "").strip()
        return Path(configured).expanduser().resolve() if configured else (Path.home() / "Documents" / "CliDeck Papers").resolve()

    @staticmethod
    def _default_profiles_root() -> Path:
        if sys.platform == "win32":
            return (Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Zotero" / "Zotero").resolve()
        return (Path.home() / ".zotero" / "zotero").resolve()


class ZoteroPdfBridgeHttpTransport:
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:23119",
        *,
        timeout: float = 10.0,
        sync_timeout: float = 180.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = float(timeout)
        self.sync_timeout = float(sync_timeout)

    def status(self) -> dict[str, Any]:
        return self._json(Request(f"{self.base_url}/clideck-bridge/status", headers=self._headers()))

    def attach(self, token: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        body = json.dumps(dict(payload), ensure_ascii=False).encode("utf-8")
        headers = {**self._headers(), "Content-Type": "application/json", "X-CliDeck-Token": token}
        return self._json(Request(f"{self.base_url}/clideck-bridge/attach", data=body, headers=headers, method="POST"))

    def sync(self, token: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        body = json.dumps(dict(payload), ensure_ascii=False).encode("utf-8")
        headers = {**self._headers(), "Content-Type": "application/json", "X-CliDeck-Token": token}
        return self._json(
            Request(f"{self.base_url}/clideck-bridge/sync", data=body, headers=headers, method="POST"),
            timeout=self.sync_timeout,
        )

    def _json(self, request: Request, *, timeout: float | None = None) -> dict[str, Any]:
        try:
            with build_opener().open(request, timeout=self.timeout if timeout is None else timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8")).get("error")
            except (ValueError, json.JSONDecodeError, AttributeError):
                detail = ""
            raise RuntimeError(str(detail or f"Zotero bridge HTTP {exc.code}")) from exc
        if not isinstance(payload, dict):
            raise RuntimeError("Zotero 插件返回了无法识别的响应。")
        return payload

    @staticmethod
    def _headers() -> dict[str, str]:
        return {
            "Accept": "application/json",
            "User-Agent": "CliDeck/0.1",
            "X-Zotero-Connector-API-Version": "3",
            "X-Zotero-Version": "7.0",
        }


class SafePdfDownloader:
    def __init__(self, *, timeout: float = 45.0, max_bytes: int = 100 * 1024 * 1024) -> None:
        self.timeout = float(timeout)
        self.max_bytes = int(max_bytes)

    def download(self, url: str, destination: Path) -> dict[str, Any]:
        self._validate_public_url(url)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(destination.suffix + ".part")
        request = Request(
            url,
            headers={"Accept": "application/pdf", "User-Agent": "CliDeck/0.1 (+local Zotero PDF bridge)"},
        )
        opener = build_opener(_SafeRedirectHandler(self._validate_public_url))
        size = 0
        first = b""
        try:
            with opener.open(request, timeout=self.timeout) as response, temporary.open("wb") as target:
                content_length = int(response.headers.get("Content-Length") or 0)
                if content_length > self.max_bytes:
                    raise RuntimeError("PDF 超过 100 MB 安全上限。")
                while True:
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    if not first:
                        first = chunk[:1024]
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise RuntimeError("PDF 超过 100 MB 安全上限。")
                    target.write(chunk)
            if b"%PDF-" not in first[:1024]:
                raise RuntimeError("下载内容不是有效的 PDF 文件。")
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        return {"path": str(destination), "bytes": size}

    @staticmethod
    def _validate_public_url(value: str) -> None:
        try:
            parsed = urlsplit(str(value or "").strip())
            if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
                raise RuntimeError("PDF 地址必须是 HTTP(S) URL。")
            port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
        except ValueError as exc:
            raise RuntimeError("PDF 地址无效。") from exc
        try:
            literal_address = ipaddress.ip_address(parsed.hostname)
        except ValueError:
            literal_address = None
        if literal_address is not None and not literal_address.is_global:
            raise RuntimeError("PDF 下载地址不能指向本机或内网。")
        try:
            addresses = {
                ipaddress.ip_address(row[4][0])
                for row in socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
            }
        except OSError as exc:
            raise RuntimeError("无法解析 PDF 下载地址。") from exc
        if not addresses:
            raise RuntimeError("PDF 下载地址不能指向本机或内网。")
        if all(address.is_global for address in addresses):
            return
        proxy = str(getproxies().get(parsed.scheme.lower()) or "").strip()
        uses_proxy = bool(proxy) and not proxy_bypass(parsed.hostname)
        has_clash_fake_ip = any(
            address.version == 4 and address in _CLASH_FAKE_IPV4_NETWORK
            for address in addresses
        )
        safe_proxy_addresses = all(
            address.is_global
            or (address.version == 4 and address in _CLASH_FAKE_IPV4_NETWORK)
            or (address.version == 6 and address in _IPV6_UNIQUE_LOCAL_NETWORK)
            for address in addresses
        )
        if uses_proxy and has_clash_fake_ip and safe_proxy_addresses:
            return
        raise RuntimeError("PDF 下载地址不能指向本机或内网。")


class _SafeRedirectHandler(HTTPRedirectHandler):
    def __init__(self, validator) -> None:
        super().__init__()
        self.validator = validator

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.validator(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)
