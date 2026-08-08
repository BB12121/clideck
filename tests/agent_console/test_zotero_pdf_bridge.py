from __future__ import annotations

import json
import socket
import zipfile
from pathlib import Path

import pytest

import agent_console.zotero_pdf_bridge as zotero_pdf_bridge
from agent_console.zotero_pdf_bridge import (
    PLUGIN_VERSION,
    LocalZoteroPdfBridge,
    OpenAlexPdfSourceResolver,
    SafePdfDownloader,
    ZoteroPdfBridgeHttpTransport,
)


def make_profiles(root: Path) -> Path:
    profile = root / "Profiles" / "test.default"
    (profile / "extensions").mkdir(parents=True)
    (root / "profiles.ini").write_text(
        "[Profile0]\nName=default\nIsRelative=1\nPath=Profiles/test.default\nDefault=1\n",
        encoding="utf-8",
    )
    return profile


def test_install_prepares_xpi_without_claiming_zotero_registered_it(tmp_path: Path):
    make_profiles(tmp_path / "zotero")
    transport = FakeTransport(running=False)
    bridge = LocalZoteroPdfBridge(
        config_path=tmp_path / "local" / "zotero-bridge.json",
        profiles_root=tmp_path / "zotero",
        transport=transport,
        downloader=FakeDownloader(),
    )

    report = bridge.install_plugin()

    plugin = tmp_path / "local" / "plugins" / "clideck-bridge@local.xpi"
    assert plugin.is_file()
    with zipfile.ZipFile(plugin) as archive:
        assert set(archive.namelist()) == {"manifest.json", "bootstrap.js"}
        manifest = json.loads(archive.read("manifest.json"))
        bootstrap = archive.read("bootstrap.js").decode("utf-8")
    assert manifest["applications"]["zotero"]["id"] == "clideck-bridge@local"
    assert manifest["applications"]["zotero"]["update_url"].startswith("https://")
    assert manifest["version"] == PLUGIN_VERSION
    assert f'BRIDGE_VERSION = "{PLUGIN_VERSION}"' in bootstrap
    # Zotero 9 dispatches endpoint protocols by init.length. The status
    # endpoint must accept one argument so its returned promise is awaited.
    assert "async init(_requestData)" in bootstrap
    assert 'const SYNC_PATH = "/clideck-bridge/sync"' in bootstrap
    assert "Zotero.Collections.getByLibrary" in bootstrap
    assert "Zotero.Items.getAll" in bootstrap
    assert "new Zotero.Collection" in bootstrap
    assert 'new Zotero.Item("journalArticle")' in bootstrap
    assert "addToCollection" in bootstrap
    assert "Zotero.Attachments.linkFromFile" in bootstrap
    assert "zotero.sqlite" not in bootstrap
    assert report["package_ready"] is True
    assert report["manual_install_required"] is True
    assert report["installed"] is False
    assert report["restart_required"] is False
    assert bridge.plugin_package() == plugin.resolve()
    settings = json.loads((tmp_path / "local" / "zotero-bridge.json").read_text(encoding="utf-8"))
    assert len(settings["token"]) >= 32
    assert settings["token"] not in repr(report)


def test_status_distinguishes_registered_plugin_from_prepared_package(tmp_path: Path):
    profile = make_profiles(tmp_path / "zotero")
    bridge = LocalZoteroPdfBridge(
        config_path=tmp_path / "local" / "zotero-bridge.json",
        profiles_root=tmp_path / "zotero",
        transport=FakeTransport(running=False),
        downloader=FakeDownloader(),
    )
    bridge.install_plugin()
    (profile / "extensions.json").write_text(
        json.dumps(
            {
                "addons": [
                    {
                        "id": "clideck-bridge@local",
                        "version": "0.1.0",
                        "active": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    report = bridge.status()

    assert report["installed"] is True
    assert report["registered"] is True
    assert report["enabled"] is True
    assert report["manual_install_required"] is False
    assert report["restart_required"] is True


def test_preview_and_confirm_create_local_collection_items_and_link_pdfs(tmp_path: Path):
    make_profiles(tmp_path / "zotero")
    transport = FakeTransport()
    downloader = FakeDownloader()
    bridge = LocalZoteroPdfBridge(
        config_path=tmp_path / "local" / "zotero-bridge.json",
        profiles_root=tmp_path / "zotero",
        transport=transport,
        downloader=downloader,
    )
    download_root = tmp_path / "papers"
    bridge.configure(download_root)
    papers = [
        {"id": 1, "title": "Needs / PDF", "pdf_url": "https://papers.test/one.pdf"},
        {"id": 2, "title": "Already local", "pdf_url": "https://papers.test/two.pdf"},
        {"id": 3, "title": "Not in Zotero", "pdf_url": "https://papers.test/three.pdf"},
        {"id": 4, "title": "No PDF", "pdf_url": ""},
    ]
    matches = [
        {"article_id": 1, "key": "PARENT01", "library_type": "user", "has_pdf": False},
        {"article_id": 2, "key": "PARENT02", "library_type": "user", "has_pdf": True},
    ]

    preview = bridge.sync(
        {"library_id": "memory", "display_name": "Memory / Agents"},
        papers,
        local_matches=matches,
        dry_run=True,
    )

    assert preview["pdf_source_count"] == 3
    assert preview["matched_item_count"] == 2
    assert preview["create_item_count"] == 2
    assert preview["add_to_collection_count"] == 4
    assert preview["already_has_pdf_count"] == 1
    assert preview["to_download_count"] == 2
    assert preview["missing_pdf_source_count"] == 1
    assert downloader.calls == []
    assert len(transport.syncs) == 1
    preview_payload = transport.syncs[0][1]
    assert preview_payload["dry_run"] is True
    assert preview_payload["collection_name"] == "Memory / Agents"
    assert [paper["article_id"] for paper in preview_payload["papers"]] == [1, 2, 3, 4]
    assert preview_payload["papers"][0]["parent_key"] == "PARENT01"
    assert preview_payload["papers"][2]["parent_key"] == ""
    assert preview_payload["papers"][2]["pdf_path"].endswith("0003-clideck-Not in Zotero.pdf")

    result = bridge.sync(
        {"library_id": "memory", "display_name": "Memory / Agents"},
        papers,
        local_matches=matches,
        dry_run=False,
    )

    assert result["downloaded_count"] == 2
    assert result["created_item_count"] == 2
    assert result["added_to_collection_count"] == 4
    assert result["linked_count"] == 2
    assert result["failed_count"] == 0
    assert result["complete"] is True
    assert len(downloader.calls) == 2
    downloaded_path = downloader.calls[0][1]
    assert download_root in downloaded_path.parents
    assert downloaded_path.name == "0001-PARENT01-Needs PDF.pdf"
    execute_payload = transport.syncs[1][1]
    assert execute_payload["dry_run"] is False
    assert execute_payload["papers"][0]["parent_key"] == "PARENT01"
    assert execute_payload["papers"][0]["pdf_path"] == str(downloaded_path)
    assert execute_payload["papers"][2]["pdf_path"] == str(downloader.calls[1][1])
    assert execute_payload["papers"][3]["pdf_path"] == ""


def test_existing_download_is_reused_and_plugin_dedup_is_reported(tmp_path: Path):
    make_profiles(tmp_path / "zotero")
    transport = FakeTransport(already_linked=True)
    downloader = FakeDownloader()
    bridge = LocalZoteroPdfBridge(
        config_path=tmp_path / "local" / "zotero-bridge.json",
        profiles_root=tmp_path / "zotero",
        transport=transport,
        downloader=downloader,
    )
    bridge.configure(tmp_path / "papers")
    paper = {"id": 7, "title": "Reusable", "pdf_url": "https://papers.test/reusable.pdf"}
    match = {"article_id": 7, "key": "PARENT07", "library_type": "user", "has_pdf": False}
    first = bridge.sync({"library_id": "reuse", "display_name": "Reuse"}, [paper], local_matches=[match], dry_run=False)
    second = bridge.sync({"library_id": "reuse", "display_name": "Reuse"}, [paper], local_matches=[match], dry_run=False)

    assert first["downloaded_count"] == 1
    assert second["downloaded_count"] == 0
    assert second["reused_file_count"] == 1
    assert second["already_linked_count"] == 1
    assert len(downloader.calls) == 1


def test_failed_primary_pdf_uses_resolved_open_access_source(tmp_path: Path):
    make_profiles(tmp_path / "zotero")
    transport = FakeTransport()
    downloader = FallbackDownloader()
    resolver = FakeResolver(["https://repository.test/open-access.pdf"])
    bridge = LocalZoteroPdfBridge(
        config_path=tmp_path / "local" / "zotero-bridge.json",
        profiles_root=tmp_path / "zotero",
        transport=transport,
        downloader=downloader,
        pdf_resolver=resolver,
    )
    bridge.configure(tmp_path / "papers")
    paper = {
        "id": 9,
        "title": "Open access fallback",
        "doi": "https://doi.org/10.1000/example",
        "pdf_url": "https://doi.org/10.1000/example",
    }
    match = {"article_id": 9, "key": "PARENT09", "library_type": "user", "has_pdf": False}

    result = bridge.sync(
        {"library_id": "fallback", "display_name": "Fallback"},
        [paper],
        local_matches=[match],
        dry_run=False,
    )

    assert [call[0] for call in downloader.calls] == [
        "https://doi.org/10.1000/example",
        "https://repository.test/open-access.pdf",
    ]
    assert resolver.calls == [paper]
    assert result["downloaded_count"] == 1
    assert result["fallback_download_count"] == 1
    assert result["failed_count"] == 0
    assert transport.syncs[-1][1]["papers"][0]["pdf_source_url"] == "https://repository.test/open-access.pdf"


def test_codex_recovery_plan_writes_a_bounded_manifest_for_missing_pdfs(tmp_path: Path):
    make_profiles(tmp_path / "zotero")
    bridge = LocalZoteroPdfBridge(
        config_path=tmp_path / "local" / "zotero-bridge.json",
        profiles_root=tmp_path / "zotero",
        transport=FakeTransport(),
        downloader=FakeDownloader(),
    )
    bridge.configure(tmp_path / "papers")
    library = {"library_id": "recovery", "display_name": "Recovery Shelf"}
    papers = [
        {
            "id": 1,
            "title": "A missing open paper",
            "authors": ["Ada Lovelace"],
            "year": 2025,
            "doi": "10.1000/example",
            "pdf_url": "https://publisher.test/landing",
        },
        {"id": 2, "title": "Already local"},
    ]
    matches = [
        {"article_id": 1, "key": "PARENT01", "library_type": "user", "has_pdf": False},
        {"article_id": 2, "key": "PARENT02", "library_type": "user", "has_pdf": True},
    ]

    preview = bridge.prepare_recovery(library, papers, local_matches=matches, dry_run=True)

    assert preview["recovery_count"] == 1
    assert preview["already_has_pdf_count"] == 1
    assert not Path(preview["manifest_path"]).exists()

    prepared = bridge.prepare_recovery(library, papers, local_matches=matches, dry_run=False)
    manifest_path = Path(prepared["manifest_path"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    destination = Path(manifest["papers"][0]["destination"])

    assert manifest["schema"] == "clideck.pdf-recovery/v1"
    assert manifest["library_id"] == "recovery"
    assert manifest["result_path"] == prepared["result_path"]
    assert len(manifest["papers"]) == 1
    assert destination.parent == Path(prepared["working_directory"])
    assert destination.name.startswith("0001-codex-")
    assert manifest["papers"][0]["doi"] == "10.1000/example"
    assert manifest_path.name in prepared["prompt"]
    assert "Do not call update_plan" in prepared["prompt"]
    assert "不要绕过付费墙" in prepared["prompt"]


def test_sync_reuses_a_codex_recovery_pdf_even_without_an_original_source(tmp_path: Path):
    make_profiles(tmp_path / "zotero")
    transport = FakeTransport()
    downloader = FakeDownloader()
    bridge = LocalZoteroPdfBridge(
        config_path=tmp_path / "local" / "zotero-bridge.json",
        profiles_root=tmp_path / "zotero",
        transport=transport,
        downloader=downloader,
    )
    bridge.configure(tmp_path / "papers")
    library = {"library_id": "recovery", "display_name": "Recovery Shelf"}
    paper = {"id": 3, "title": "Recovered without source", "authors": ["Grace Hopper"]}
    match = {"article_id": 3, "key": "PARENT03", "library_type": "user", "has_pdf": False}
    prepared = bridge.prepare_recovery(library, [paper], local_matches=[match], dry_run=False)
    manifest = json.loads(Path(prepared["manifest_path"]).read_text(encoding="utf-8"))
    recovery_pdf = Path(manifest["papers"][0]["destination"])
    recovery_pdf.write_bytes(b"%PDF-1.7\nrecovered")

    result = bridge.sync(library, [paper], local_matches=[match], dry_run=False)

    assert downloader.calls == []
    assert result["to_download_count"] == 0
    assert result["recovery_ready_count"] == 1
    assert result["reused_file_count"] == 1
    assert result["linked_count"] == 1
    assert result["missing_pdf_source_count"] == 0
    assert transport.syncs[-1][1]["papers"][0]["pdf_path"] == str(recovery_pdf)


def test_download_root_rejects_dangerously_broad_paths(tmp_path: Path):
    make_profiles(tmp_path / "zotero")
    bridge = LocalZoteroPdfBridge(
        config_path=tmp_path / "config.json",
        profiles_root=tmp_path / "zotero",
        transport=FakeTransport(),
        downloader=FakeDownloader(),
    )

    with pytest.raises(ValueError, match="磁盘根目录"):
        bridge.configure(Path(tmp_path.anchor))


def test_safe_downloader_rejects_loopback_urls():
    with pytest.raises(RuntimeError, match="本机或内网"):
        SafePdfDownloader._validate_public_url("http://127.0.0.1/private.pdf")


def test_safe_downloader_accepts_clash_fake_ip_only_through_configured_proxy(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.91", 443)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fdfe:dcba:9876::55", 443, 0, 0)),
        ],
    )
    monkeypatch.setattr(zotero_pdf_bridge, "getproxies", lambda: {"https": "http://127.0.0.1:7897"})
    monkeypatch.setattr(zotero_pdf_bridge, "proxy_bypass", lambda _host: False)

    SafePdfDownloader._validate_public_url("https://arxiv.org/paper.pdf")

    monkeypatch.setattr(zotero_pdf_bridge, "getproxies", lambda: {})
    with pytest.raises(RuntimeError, match="本机或内网"):
        SafePdfDownloader._validate_public_url("https://arxiv.org/paper.pdf")


def test_safe_downloader_does_not_let_proxy_bypass_private_targets(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.9", 443)),
        ],
    )
    monkeypatch.setattr(zotero_pdf_bridge, "getproxies", lambda: {"https": "http://127.0.0.1:7897"})
    monkeypatch.setattr(zotero_pdf_bridge, "proxy_bypass", lambda _host: False)

    with pytest.raises(RuntimeError, match="本机或内网"):
        SafePdfDownloader._validate_public_url("https://private.example/paper.pdf")
    with pytest.raises(RuntimeError, match="本机或内网"):
        SafePdfDownloader._validate_public_url("https://198.18.0.91/paper.pdf")


def test_http_transport_keeps_status_fast_but_allows_long_syncs(monkeypatch):
    timeouts = []

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self):
            return b"{}"

    class FakeOpener:
        def open(self, _request, *, timeout):
            timeouts.append(timeout)
            return FakeResponse()

    monkeypatch.setattr(zotero_pdf_bridge, "build_opener", lambda *_handlers: FakeOpener())
    transport = ZoteroPdfBridgeHttpTransport(timeout=3, sync_timeout=180)

    transport.status()
    transport.sync("token", {"papers": []})

    assert timeouts == [3, 180]


def test_openalex_resolver_returns_unique_pdf_locations(monkeypatch):
    open_count = 0
    payload = {
        "results": [
            {
                "best_oa_location": {"pdf_url": "https://publisher.test/paper.pdf"},
                "primary_location": {"pdf_url": None},
                "locations": [
                    {"pdf_url": "https://publisher.test/paper.pdf"},
                    {"pdf_url": "https://repository.test/paper.pdf"},
                    {"pdf_url": "javascript:alert(1)"},
                ],
            }
        ]
    }

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self):
            return json.dumps(payload).encode("utf-8")

    class FakeOpener:
        def open(self, request, *, timeout):
            nonlocal open_count
            open_count += 1
            assert "filter=doi%3A10.1000%2Fexample" in request.full_url
            assert timeout == 4
            return FakeResponse()

    monkeypatch.setattr(zotero_pdf_bridge, "build_opener", lambda *_handlers: FakeOpener())

    resolver = OpenAlexPdfSourceResolver(timeout=4)
    paper = {"doi": "https://doi.org/10.1000/EXAMPLE"}
    candidates = resolver.candidates(paper)

    assert candidates == [
        "https://publisher.test/paper.pdf",
        "https://repository.test/paper.pdf",
    ]
    assert resolver.candidates(paper) == candidates
    assert open_count == 1


def test_openalex_resolver_uses_only_exact_title_matches_without_a_doi(monkeypatch):
    payload = {
        "results": [
            {
                "title": "A related but different paper",
                "locations": [{"pdf_url": "https://wrong.test/paper.pdf"}],
            },
            {
                "title": "HypER: Literature-grounded Hypothesis Generation &amp; Distillation with Provenance",
                "locations": [{"pdf_url": "https://arxiv.org/pdf/2506.12937"}],
            },
        ]
    }

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self):
            return json.dumps(payload).encode("utf-8")

    class FakeOpener:
        def open(self, request, *, timeout):
            assert "search=HypER" in request.full_url
            assert timeout == 5
            return FakeResponse()

    monkeypatch.setattr(zotero_pdf_bridge, "build_opener", lambda *_handlers: FakeOpener())

    candidates = OpenAlexPdfSourceResolver(timeout=5).candidates(
        {"title": "HypER: Literature-grounded Hypothesis Generation & Distillation with Provenance"}
    )

    assert candidates == ["https://arxiv.org/pdf/2506.12937"]


class FakeTransport:
    def __init__(self, *, running: bool = True, already_linked: bool = False) -> None:
        self.running = running
        self.already_linked = already_linked
        self.syncs: list[tuple[str, dict]] = []

    def status(self):
        if not self.running:
            raise OSError("plugin offline")
        return {
            "available": True,
            "configured": True,
            "version": "0.1.0",
            "allowed_root": "test",
            "user_library_id": 1,
        }

    def attach(self, token, payload):
        return {"linked": True, "already_linked": self.already_linked, "attachment_key": "ATTACH01"}

    def sync(self, token, payload):
        payload = json.loads(json.dumps(payload))
        self.syncs.append((token, payload))
        papers = payload["papers"]
        matched = sum(bool(paper.get("parent_key")) for paper in papers)
        pdf_paths = sum(bool(paper.get("pdf_path")) for paper in papers)
        dry_run = bool(payload.get("dry_run"))
        return {
            "dry_run": dry_run,
            "collection_name": payload["collection_name"],
            "collection_key": "" if dry_run else "COLLECTION01",
            "collection_uri": "" if dry_run else "zotero://select/library/collections/COLLECTION01",
            "will_create_collection": True,
            "created_collection": not dry_run,
            "paper_count": len(papers),
            "matched_item_count": matched,
            "create_item_count": len(papers) - matched,
            "add_to_collection_count": len(papers),
            "unchanged_item_count": 0,
            "created_item_count": 0 if dry_run else len(papers) - matched,
            "added_to_collection_count": 0 if dry_run else len(papers),
            "pdf_to_link_count": pdf_paths,
            "linked_count": 0 if dry_run or self.already_linked else pdf_paths,
            "already_linked_count": 0 if dry_run or not self.already_linked else pdf_paths,
            "failed_count": 0,
            "failures": [],
            "complete": not dry_run,
        }


class FakeDownloader:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Path]] = []

    def download(self, url: str, destination: Path):
        self.calls.append((url, destination))
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"%PDF-1.7\ntest")
        return {"path": str(destination), "bytes": destination.stat().st_size}


class FallbackDownloader(FakeDownloader):
    def download(self, url: str, destination: Path):
        self.calls.append((url, destination))
        if url.startswith("https://doi.org/"):
            raise RuntimeError("download content is not a PDF")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"%PDF-1.7\ntest")
        return {"path": str(destination), "bytes": destination.stat().st_size}


class FakeResolver:
    def __init__(self, candidates):
        self._candidates = candidates
        self.calls = []

    def candidates(self, paper):
        self.calls.append(dict(paper))
        return list(self._candidates)
