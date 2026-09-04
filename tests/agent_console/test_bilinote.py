from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient

from agent_console.bilinote import BiliNoteBridge
from agent_console.bilinote_runtime import BiliNoteRuntimePaths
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


def test_default_runtime_uses_bundled_code_and_user_data(tmp_path: Path) -> None:
    paths = BiliNoteRuntimePaths.from_environment({}, tmp_path / "package")
    assert paths.code_root == (tmp_path / "package" / "vendor" / "bilinote_backend").resolve()
    assert paths.data_root.name == "bilinote"
    assert paths.note_output_dir == paths.data_root / "note_results"


def test_external_root_is_explicit_compatibility_override(tmp_path: Path) -> None:
    external = tmp_path / "BiliNote"
    paths = BiliNoteRuntimePaths.from_environment(
        {"CLIDECK_BILINOTE_ROOT": str(external), "CLIDECK_BILINOTE_DATA_ROOT": str(tmp_path / "data")},
        tmp_path / "package",
    )
    assert paths.code_root == external.resolve()
    assert paths.data_root == (tmp_path / "data").resolve()


def test_environment_injects_absolute_bilinote_paths(tmp_path: Path) -> None:
    paths = BiliNoteRuntimePaths.from_environment({}, tmp_path / "package")
    env = paths.environment({"PATH": "x"})
    assert env["NOTE_OUTPUT_DIR"] == str(paths.note_output_dir)
    assert env["OUT_DIR"] == str(paths.screenshot_dir)
    assert env["DATA_DIR"] == str(paths.data_root)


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


def test_native_engine_start_does_not_launch_legacy_frontend(tmp_path: Path) -> None:
    make_project(tmp_path)
    launches: list[tuple[list[str], str]] = []

    def launch(command, **kwargs):
        launches.append((command, kwargs["cwd"]))
        return Mock()

    bridge = BiliNoteBridge(
        tmp_path,
        probe=lambda _url: False,
        launcher=launch,
        command_finder=lambda command: "pnpm.cmd" if command.startswith("pnpm") else None,
        python_executable="python-test",
        log_root=tmp_path / "logs",
    )

    report = bridge.start_engine()

    assert report["launched"] == ["backend"]
    assert launches == [(["python-test", "main.py"], str((tmp_path / "backend").resolve()))]


def test_native_generation_contract_preserves_bilinote_options(tmp_path: Path) -> None:
    make_project(tmp_path)
    bridge = BiliNoteBridge(
        tmp_path,
        probe=lambda _url: True,
        command_finder=lambda command: "pnpm.cmd" if command.startswith("pnpm") else None,
    )
    bridge.study_options = Mock(return_value=[{
        "provider_id": "7",
        "provider_name": "openai",
        "model_name": "gpt-5",
    }])
    bridge._backend_json = Mock(side_effect=[
        {"code": 0, "data": {"task_id": "task-native"}},
        {"code": 0, "data": {"task_id": "task-native", "status": "SUMMARIZING", "message": ""}},
    ])

    options = bridge.generation_options()
    task = bridge.create_generation_task({
        "video_url": "https://www.bilibili.com/video/BV1TEST",
        "platform": "bilibili",
        "quality": "slow",
        "model_name": "gpt-5",
        "provider_id": "7",
        "format": ["toc", "link", "screenshot", "summary"],
        "style": "academic",
        "extras": "保留公式",
        "video_understanding": True,
        "video_interval": 6,
        "grid_size": [4, 3],
    })
    status = bridge.generation_task("task-native")

    assert {item["value"] for item in options["platforms"]} == {
        "bilibili", "youtube", "douyin", "kuaishou", "local"
    }
    assert options["models"][0]["model_name"] == "gpt-5"
    assert task["task_id"] == "task-native"
    submitted = bridge._backend_json.call_args_list[0].args[1]
    assert submitted["link"] is True
    assert submitted["screenshot"] is True
    assert submitted["video_understanding"] is True
    assert submitted["grid_size"] == [4, 3]
    assert status["status"] == "SUMMARIZING"


def test_native_upload_is_saved_inside_bilinote_backend(tmp_path: Path) -> None:
    make_project(tmp_path)
    bridge = BiliNoteBridge(tmp_path)

    uploaded = bridge.save_generation_upload("课程 01.mp4", b"video-bytes")

    stored = tmp_path / "backend" / "uploads" / uploaded["stored_name"]
    assert stored.read_bytes() == b"video-bytes"
    assert uploaded["url"].startswith("/uploads/")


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
    bridge.start_engine.return_value = {"engine_available": True, "backend_running": True}
    bridge.generation_options.return_value = {"models": []}
    bridge.create_generation_task.return_value = {"task_id": "native-task", "status": "PENDING"}
    bridge.generation_task.return_value = {"task_id": "native-task", "status": "PARSING"}
    bridge.save_generation_upload.return_value = {"url": "/uploads/video.mp4"}
    app.state.bilinote = bridge
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 42000))

    assert client.get("/api/video-notes/status").json() == {
        "module": {"available": True, "ready": False}
    }
    assert client.post("/api/video-notes/start").json() == {
        "module": {"available": True, "ready": True}
    }
    assert client.post("/api/video-learning/generation/start").json()["module"]["backend_running"] is True
    assert client.get("/api/video-learning/generation/options").json() == {"options": {"models": []}}
    assert client.post("/api/video-learning/generation/tasks", json={"video_url": "https://example.com"}).json() == {
        "task": {"task_id": "native-task", "status": "PENDING"}
    }
    assert client.get("/api/video-learning/generation/tasks/native-task").json()["task"]["status"] == "PARSING"
    assert client.post(
        "/api/video-learning/generation/upload",
        files={"file": ("video.mp4", b"content", "video/mp4")},
    ).json() == {"upload": {"url": "/uploads/video.mp4"}}
    assert client.get("/video-notes").status_code == 200
    bridge.status.assert_called_once_with()
    bridge.start.assert_called_once_with()
    bridge.start_engine.assert_called_once_with()
    bridge.save_generation_upload.assert_called_once_with("video.mp4", b"content")
