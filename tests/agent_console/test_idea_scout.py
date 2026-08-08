import io
import json
import sqlite3
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from agent_console.idea_scout import IdeaScoutBridge
from agent_console.app_server import AppServerResult
from agent_console.paper_library import KnowledgeExport
from agent_console.server import create_app


def build_library(root: Path) -> str:
    (root / "idea_scout").mkdir(parents=True)
    web = root / "web"
    libraries = web / "libraries"
    libraries.mkdir(parents=True)
    db_path = libraries / "memory_agents.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE articles (
                id INTEGER PRIMARY KEY,
                title TEXT,
                abstract TEXT,
                venue TEXT,
                year INTEGER,
                url TEXT,
                authors TEXT,
                priority TEXT,
                profile_name TEXT,
                idea_core TEXT,
                transferable_mechanism TEXT,
                fit_reason TEXT,
                risk_or_limitation TEXT,
                rank_score REAL,
                score_overall_fit REAL,
                score_theory_novelty REAL,
                scores_json TEXT,
                analysis_status TEXT,
                research_fields_json TEXT,
                raw_json TEXT
            )
            """
        )
        connection.executemany(
            "INSERT INTO articles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    1,
                    "Memory Agents",
                    "English abstract",
                    "ICLR",
                    2026,
                    "https://example.com/paper",
                    json.dumps(["Ada Lovelace"]),
                    "keep",
                    "agent_memory",
                    "English idea",
                    "English mechanism",
                    "English fit",
                    "",
                    9.1,
                    8.8,
                    8.4,
                    "{}",
                    "ready",
                    json.dumps({"zh": {"core_problem": "记忆保持"}}),
                    json.dumps({
                        "abstract_zh": "中文摘要",
                        "idea_core_zh": "中文核心想法",
                        "pdf_url": "https://example.com/paper.pdf",
                    }),
                ),
                (
                    2,
                    "Generic Chatbot",
                    "A baseline",
                    "Workshop",
                    2024,
                    "",
                    "[]",
                    "drop",
                    "agent_memory",
                    "Baseline",
                    "",
                    "",
                    "",
                    3.2,
                    3.0,
                    2.0,
                    "{}",
                    "",
                    "{}",
                    "{}",
                ),
            ],
        )
    (web / "library_registry.json").write_text(
        json.dumps(
            [
                {
                    "library_id": "memory-agents",
                    "display_name": "Agent Memory",
                    "description": "Find reusable memory mechanisms.",
                    "created_at": "2026-07-27 10:00:00",
                    "profile_name": "agent_memory",
                    "preset": "balanced",
                    "sources": ["openalex", "arxiv"],
                    "article_count": 2,
                    "keep_count": 1,
                    "db_path": str(db_path),
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return "memory-agents"


def test_workspace_reads_registered_library_without_mutating_it(tmp_path: Path):
    library_id = build_library(tmp_path)
    bridge = IdeaScoutBridge(tmp_path)

    workspace = bridge.workspace(library_id=library_id, query="中文", priority="keep")

    assert workspace["available"] is True
    assert workspace["counts"] == {
        "total": 2,
        "keep": 1,
        "shown": 1,
        "matched": 1,
        "average_rank": 6.15,
        "top_rank": 9.1,
    }
    assert workspace["papers"][0]["title"] == "Memory Agents"
    assert workspace["papers"][0]["abstract"] == "中文摘要"
    assert workspace["papers"][0]["idea_core"] == "中文核心想法"
    assert workspace["knowledge"]["coverage"]["ai_ready"] == 2
    assert workspace["knowledge"]["coverage"]["zotero_ready"] == 1
    assert workspace["knowledge"]["coverage"]["pdf_source"] == 1
    assert workspace["papers"][0]["knowledge"]["ai_ready"] is True
    assert bridge.article(library_id, 1)["research_fields"] == {"core_problem": "记忆保持"}


def test_knowledge_library_exports_ai_and_zotero_assets(tmp_path: Path):
    library_id = build_library(tmp_path)
    bridge = IdeaScoutBridge(tmp_path)

    markdown = bridge.article_knowledge_export(library_id, 1)
    bibtex = bridge.knowledge_export(library_id, "bibtex")
    csl = bridge.knowledge_export(library_id, "csl-json")
    bundle = bridge.knowledge_export(library_id, "bundle")

    assert markdown.filename == "paper-1.md"
    assert "schema: \"clideck.paper-knowledge/v1\"" in markdown.content.decode("utf-8")
    assert "# Memory Agents" in markdown.content.decode("utf-8")
    assert "@article{" in bibtex.content.decode("utf-8")
    assert json.loads(csl.content)[0]["title"] == "Memory Agents"
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        assert {"README.md", "manifest.json", "references.bib", "references.csl.json"}.issubset(archive.namelist())
        assert "papers/0001.md" in archive.namelist()
        assert json.loads(archive.read("manifest.json"))["summary"]["paper_count"] == 2


def test_bridge_exposes_web_write_status_and_syncs_the_whole_library(tmp_path: Path):
    library_id = build_library(tmp_path)
    captured = {}

    class FakeSync:
        @staticmethod
        def status():
            return {"write_mode": "web_api", "can_write": True, "write_configured": True}

        @staticmethod
        def sync(library, papers, *, local_matches, collection_name, dry_run):
            captured.update(
                {
                    "library": library,
                    "papers": papers,
                    "local_matches": local_matches,
                    "collection_name": collection_name,
                    "dry_run": dry_run,
                }
            )
            return {"collection_name": collection_name, "paper_count": len(papers), "dry_run": dry_run}

    bridge = IdeaScoutBridge(tmp_path, zotero_sync=FakeSync())

    workspace = bridge.workspace(library_id=library_id)
    report = bridge.sync_zotero_collection(
        library_id,
        collection_name="Agent Memory Papers",
        dry_run=False,
    )

    assert workspace["zotero"]["can_write"] is True
    assert report == {"collection_name": "Agent Memory Papers", "paper_count": 2, "dry_run": False}
    assert captured["library"]["library_id"] == library_id
    assert [paper["id"] for paper in captured["papers"]] == [1, 2]
    assert captured["local_matches"] == []


def test_bridge_prepares_codex_pdf_recovery_for_the_whole_library(tmp_path: Path):
    library_id = build_library(tmp_path)
    captured = {}

    class FakePdfBridge:
        @staticmethod
        def status():
            return {"available": True}

        @staticmethod
        def prepare_recovery(library, papers, *, local_matches, dry_run):
            captured.update(
                {
                    "library": library,
                    "papers": papers,
                    "local_matches": local_matches,
                    "dry_run": dry_run,
                }
            )
            return {"library_id": library["library_id"], "recovery_count": len(papers), "dry_run": dry_run}

    bridge = IdeaScoutBridge(tmp_path, zotero_pdf_bridge=FakePdfBridge())

    report = bridge.prepare_zotero_pdf_recovery(library_id, dry_run=False)

    assert report == {"library_id": library_id, "recovery_count": 2, "dry_run": False}
    assert captured["library"]["library_id"] == library_id
    assert [paper["id"] for paper in captured["papers"]] == [1, 2]
    assert captured["local_matches"] == []


def test_start_job_forces_results_back_into_the_portal(tmp_path: Path):
    build_library(tmp_path)
    bridge = IdeaScoutBridge(tmp_path)
    captured = {}

    class FakePortal:
        @staticmethod
        def scout_options_from_payload(payload):
            captured.update(payload)
            return payload

        @staticmethod
        def start_scout_job(_options):
            return {"job_id": "job-1", "status": "queued", "created_at": "now"}

        @staticmethod
        def serialize_job(job):
            return job

    bridge._portal_module = FakePortal()
    job = bridge.start_job(
        {
            "description": "agent memory",
            "sources": ["openalex", "cvf", "acl", "invalid"],
            "profile_llm": False,
            "dynamic_anchors": False,
            "fulltext_rerank": True,
            "fulltext_rerank_top_k": 23,
            "ai_concurrency": 4,
        }
    )

    assert job["job_id"] == "job-1"
    assert captured["sources"] == ["openalex", "cvf", "acl"]
    assert captured["import_portal"] is True
    assert captured["translate"] is True
    assert captured["profile_llm"] is False
    assert captured["dynamic_anchors"] is False
    assert captured["fulltext_rerank"] is True
    assert captured["fulltext_rerank_top_k"] == 23
    assert captured["ai_concurrency"] == 4


def test_workspace_exposes_topic_map_and_filters_by_cluster(tmp_path: Path):
    library_id = build_library(tmp_path)
    bridge = IdeaScoutBridge(tmp_path)

    topic_map = {
        "summary": "Two research constellations",
        "clusters": [
            {"id": "memory", "label": "Memory", "article_ids": [1]},
            {"id": "baseline", "label": "Baselines", "article_ids": [2]},
        ],
        "paper_points": [],
        "paper_links": [],
    }

    class FakePortal:
        @staticmethod
        def recent_jobs():
            return []

        @staticmethod
        def source_configuration_status():
            return {}

        @staticmethod
        def read_topic_map(_library_id):
            return topic_map

        @staticmethod
        def read_citation_map(_library_id):
            return None

        @staticmethod
        def fetch_all_articles(_db_path):
            return []

        @staticmethod
        def localized_topic_map(raw, _articles, _lang, _citation_map):
            return raw

    bridge._portal_module = FakePortal()
    workspace = bridge.workspace(library_id=library_id, topic="memory")

    assert workspace["topic_map"]["summary"] == "Two research constellations"
    assert workspace["counts"]["matched"] == 1
    assert [paper["id"] for paper in workspace["papers"]] == [1]


def test_server_exposes_idea_scout_as_an_injected_module():
    class FakeBridge:
        def workspace(self, **kwargs):
            return {"available": True, "query": kwargs["query"], "papers": []}

        def start_job(self, payload):
            return {"job_id": "job-2", "status": "queued", "description": payload["description"]}

        def job(self, job_id):
            return {"job_id": job_id, "status": "running"}

        def article(self, library_id, article_id):
            return {"id": article_id, "library_id": library_id, "title": "Memory Agents"}

        def analyze(self, library_id, article_id, *, force=False):
            return {"job_id": "analysis-1", "library_id": library_id, "article_id": article_id, "force": force}

        def topic_map(self, library_id, *, force=False):
            return {"cached": not force, "topic_map": {"library_id": library_id, "clusters": []}}

        def citation_map(self, library_id, *, force=False):
            return {"cached": not force, "citation_map": {"library_id": library_id, "edges": []}}

        def export_library(self, library_id):
            return {"library": {"library_id": library_id}, "articles": []}

        def article_knowledge_export(self, library_id, article_id, export_format):
            return KnowledgeExport(f"paper-{article_id}.md", "text/markdown", f"# {library_id}:{article_id}".encode())

        def knowledge_export(self, library_id, export_format):
            extensions = {"bundle": "zip", "bibtex": "bib", "csl-json": "json"}
            return KnowledgeExport(
                f"{library_id}.{extensions[export_format]}",
                "application/octet-stream",
                f"{library_id}:{export_format}".encode(),
            )

        def zotero_missing_export(self, library_id):
            return KnowledgeExport(
                f"{library_id}-missing.bib",
                "application/x-bibtex",
                f"{library_id}:zotero-missing".encode(),
            )

        def sync_zotero_collection(self, library_id, *, collection_name="", dry_run=True):
            return {
                "library_id": library_id,
                "collection_name": collection_name,
                "dry_run": dry_run,
            }

        @staticmethod
        def zotero_settings():
            return {"can_write": False, "write_configured": False, "web_library_id": ""}

        @staticmethod
        def configure_zotero(payload):
            return {
                "can_write": True,
                "write_configured": True,
                "web_library_id": str(payload.get("library_id") or ""),
            }

        @staticmethod
        def clear_zotero_settings():
            return {"can_write": False, "write_configured": False, "web_library_id": ""}

        @staticmethod
        def zotero_pdf_bridge_status():
            return {"available": False, "installed": False, "download_root": "C:/Papers"}

        @staticmethod
        def configure_zotero_pdf_bridge(payload):
            return {"available": False, "installed": False, "download_root": payload["download_root"]}

        @staticmethod
        def install_zotero_pdf_bridge():
            return {"available": False, "installed": True, "restart_required": True}

        @staticmethod
        def sync_zotero_local_pdfs(library_id, *, dry_run=True):
            return {"library_id": library_id, "dry_run": dry_run, "to_download_count": 3}

    app = create_app()
    app.state.idea_scout = FakeBridge()
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 42000))

    workspace = client.get("/api/idea-scout/workspace?q=memory")
    zotero_settings = client.get("/api/idea-scout/zotero/settings")
    zotero_settings_saved = client.post(
        "/api/idea-scout/zotero/settings",
        json={"library_id": "20039969", "api_key": "private-key"},
    )
    zotero_settings_cleared = client.delete("/api/idea-scout/zotero/settings")
    zotero_pdf_status = client.get("/api/idea-scout/zotero/local-pdf")
    zotero_pdf_settings = client.post(
        "/api/idea-scout/zotero/local-pdf/settings",
        json={"download_root": "D:/Papers"},
    )
    zotero_pdf_install = client.post("/api/idea-scout/zotero/local-pdf/install")
    started = client.post("/api/idea-scout/jobs", json={"description": "agent memory"})
    job = client.get("/api/idea-scout/jobs/job-2")
    paper = client.get("/api/idea-scout/libraries/library-1/articles/7")
    analysis = client.post("/api/idea-scout/libraries/library-1/articles/7/analysis?force=true")
    topic_map = client.post("/api/idea-scout/libraries/library-1/topic-map?force=true")
    citation_map = client.post("/api/idea-scout/libraries/library-1/citation-map")
    exported = client.get("/api/idea-scout/libraries/library-1/export.json")
    knowledge_card = client.get("/api/idea-scout/libraries/library-1/articles/7/knowledge.md")
    knowledge_bundle = client.get("/api/idea-scout/libraries/library-1/knowledge/export.zip")
    zotero = client.get("/api/idea-scout/libraries/library-1/knowledge/zotero.bib")
    zotero_missing = client.get("/api/idea-scout/libraries/library-1/knowledge/zotero-missing.bib")
    zotero_preview = client.post(
        "/api/idea-scout/libraries/library-1/knowledge/zotero-sync",
        json={"collection_name": "Agent Memory", "confirm": False},
    )
    zotero_sync = client.post(
        "/api/idea-scout/libraries/library-1/knowledge/zotero-sync",
        json={"collection_name": "Agent Memory", "confirm": True},
    )
    zotero_pdf_preview = client.post(
        "/api/idea-scout/libraries/library-1/knowledge/zotero-local-pdf",
        json={"confirm": False},
    )
    zotero_pdf_sync = client.post(
        "/api/idea-scout/libraries/library-1/knowledge/zotero-local-pdf",
        json={"confirm": True},
    )
    csl = client.get("/api/idea-scout/libraries/library-1/knowledge/references.csl.json")

    assert workspace.status_code == 200
    assert workspace.json()["query"] == "memory"
    assert zotero_settings.json()["settings"]["can_write"] is False
    assert zotero_settings_saved.json()["settings"]["web_library_id"] == "20039969"
    assert "private-key" not in zotero_settings_saved.text
    assert zotero_settings_cleared.json()["settings"]["can_write"] is False
    assert zotero_pdf_status.json()["bridge"]["installed"] is False
    assert zotero_pdf_settings.json()["bridge"]["download_root"] == "D:/Papers"
    assert zotero_pdf_install.json()["bridge"]["restart_required"] is True
    assert started.json()["job"]["description"] == "agent memory"
    assert job.json()["job"]["status"] == "running"
    assert paper.json()["paper"]["title"] == "Memory Agents"
    assert analysis.json()["job"]["force"] is True
    assert topic_map.json()["cached"] is False
    assert topic_map.json()["topic_map"]["library_id"] == "library-1"
    assert citation_map.json()["cached"] is True
    assert exported.json()["library"]["library_id"] == "library-1"
    assert "attachment" in exported.headers["content-disposition"]
    assert knowledge_card.text == "# library-1:7"
    assert knowledge_bundle.content == b"library-1:bundle"
    assert zotero.content == b"library-1:bibtex"
    assert zotero_missing.content == b"library-1:zotero-missing"
    assert zotero_preview.json()["sync"]["dry_run"] is True
    assert zotero_sync.json()["sync"] == {
        "library_id": "library-1",
        "collection_name": "Agent Memory",
        "dry_run": False,
    }
    assert zotero_pdf_preview.json()["sync"]["dry_run"] is True
    assert zotero_pdf_sync.json()["sync"] == {
        "library_id": "library-1",
        "dry_run": False,
        "to_download_count": 3,
    }
    assert csl.content == b"library-1:csl-json"


def test_idea_scout_frontend_route_serves_the_react_application():
    response = TestClient(
        create_app(),
        base_url="http://127.0.0.1",
        client=("127.0.0.1", 42000),
    ).get("/idea-scout/library-1")

    assert response.status_code == 200
    assert "clideck-console" in response.text or "CliDeck" in response.text


def test_codex_pdf_recovery_route_previews_then_starts_a_bounded_local_turn(tmp_path: Path):
    calls = []

    class FakeBridge:
        @staticmethod
        def prepare_zotero_pdf_recovery(library_id, *, dry_run=True):
            calls.append((library_id, dry_run))
            return {
                "dry_run": dry_run,
                "library_id": library_id,
                "library_name": "Recovery Shelf",
                "recovery_count": 4,
                "already_has_pdf_count": 2,
                "ready_on_disk_count": 1,
                "working_directory": str(tmp_path),
                "manifest_path": str(tmp_path / ".clideck-pdf-recovery.json"),
                "result_path": str(tmp_path / ".clideck-pdf-recovery-result.json"),
                "prompt": "download the verified open PDFs",
            }

    app = create_app()
    app.state.idea_scout = FakeBridge()
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 42000))
    started_turn = AppServerResult(
        mode="exec",
        thread_id="019fa2a8-1234-7000-8000-0000000c1a5b",
        turn_id="turn-recovery",
    )

    with patch(
        "agent_console.server._start_local_codex_exec_task",
        return_value=(started_turn, None),
    ) as start:
        preview = client.post(
            "/api/idea-scout/libraries/library-1/knowledge/codex-pdf-recovery",
            json={"confirm": False},
        )
        launched = client.post(
            "/api/idea-scout/libraries/library-1/knowledge/codex-pdf-recovery",
            json={"confirm": True},
        )

    assert preview.status_code == 200
    assert preview.json()["task"]["recovery_count"] == 4
    assert preview.json()["task"]["launched"] is False
    assert "prompt" not in preview.text
    assert launched.status_code == 200
    assert launched.json()["task"]["launched"] is True
    assert launched.json()["task"]["thread_id"] == started_turn.thread_id
    assert launched.json()["task"]["turn_id"] == "turn-recovery"
    assert launched.json()["task"]["session_key"].startswith("local-codex-session-")
    assert "prompt" not in launched.text
    assert calls == [("library-1", True), ("library-1", False)]
    start.assert_called_once()
    assert start.call_args.args[0] == "download the verified open PDFs"
    assert start.call_args.kwargs["cwd"] == str(tmp_path)
    assert start.call_args.kwargs["process_registry"] is app.state.agent_console.local_codex_processes
