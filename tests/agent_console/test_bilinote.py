from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient

from agent_console.bilinote import BiliNoteBridge
from agent_console.server import create_app


def make_project(root: Path) -> None:
    (root / "backend" / "note_results").mkdir(parents=True)
    (root / "backend" / "main.py").write_text("", encoding="utf-8")
    frontend = root / "BillNote_frontend"
    (frontend / "node_modules").mkdir(parents=True)
    (frontend / "package.json").write_text("{}", encoding="utf-8")
    (root / ".env").write_text(
        "BACKEND_PORT=8483 # backend\nVITE_FRONTEND_PORT=3015\nNOTE_OUTPUT_DIR=note_results\n",
        encoding="utf-8",
    )


def test_status_reports_local_capabilities_and_valid_history(tmp_path: Path) -> None:
    make_project(tmp_path)
    results = tmp_path / "backend" / "note_results"
    (results / "valid.json").write_text(
        json.dumps({"markdown": "# Note", "audio_meta": {}, "transcript": []}),
        encoding="utf-8",
    )
    (results / "task.status.json").write_text("{}", encoding="utf-8")
    (results / "broken.json").write_text("not json", encoding="utf-8")

    bridge = BiliNoteBridge(
        tmp_path,
        probe=lambda url: url.endswith(":3015"),
        command_finder=lambda command: "pnpm.cmd" if command.startswith("pnpm") else None,
        log_root=tmp_path / "logs",
    )

    status = bridge.status()

    assert status["available"] is True
    assert status["backend_running"] is False
    assert status["frontend_running"] is True
    assert status["ready"] is False
    assert status["starting"] is True
    assert status["history_count"] == 1
    assert "mind_map" in status["capabilities"]
    assert status["note_output_dir"] == str(results.resolve())


def test_start_launches_only_missing_processes(tmp_path: Path) -> None:
    make_project(tmp_path)
    launches: list[tuple[list[str], str]] = []

    def launch(command, **kwargs):
        launches.append((command, kwargs["cwd"]))
        return Mock()

    bridge = BiliNoteBridge(
        tmp_path,
        probe=lambda url: url.endswith(":3015"),
        launcher=launch,
        command_finder=lambda command: "C:\\tools\\pnpm.cmd" if command.startswith("pnpm") else None,
        python_executable="python-test",
        log_root=tmp_path / "logs",
    )

    report = bridge.start()

    assert report["launched"] == ["backend"]
    assert launches == [(["python-test", "main.py"], str((tmp_path / "backend").resolve()))]
    assert (tmp_path / "logs" / "backend.log").is_file()


def test_environment_configuration_prefers_project_python(tmp_path: Path) -> None:
    make_project(tmp_path)
    project_python = tmp_path / ".venv" / "Scripts" / "python.exe"
    project_python.parent.mkdir(parents=True)
    project_python.write_text("", encoding="utf-8")

    bridge = BiliNoteBridge.from_environment({"CLIDECK_BILINOTE_ROOT": str(tmp_path)})

    assert bridge.status()["python_executable"] == str(project_python.resolve())


def test_video_notes_routes_delegate_to_bridge() -> None:
    app = create_app()
    bridge = Mock()
    bridge.status.return_value = {"available": True, "ready": False}
    bridge.start.return_value = {"available": True, "ready": True}
    app.state.bilinote = bridge
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 42000))

    assert client.get("/api/video-notes/status").json() == {
        "module": {"available": True, "ready": False}
    }
    assert client.post("/api/video-notes/start").json() == {
        "module": {"available": True, "ready": True}
    }
    assert client.get("/video-notes").status_code == 200
    bridge.status.assert_called_once_with()
    bridge.start.assert_called_once_with()
