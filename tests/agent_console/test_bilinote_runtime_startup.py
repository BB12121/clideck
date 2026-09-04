from pathlib import Path

import json

from agent_console.bilinote import _dependency_status
from agent_console.bilinote_runtime import BiliNoteRuntimePaths, runtime_state_path


def test_dependency_status_is_actionable_and_non_throwing(tmp_path: Path) -> None:
    report = _dependency_status(tmp_path, 59_999)

    assert set(report) >= {
        "missing_python_packages",
        "ffmpeg_available",
        "port_available",
        "action",
    }
    assert report["port_available"] is True
    assert isinstance(report["missing_python_packages"], list)
    assert isinstance(report["action"], str)


def test_bundled_runtime_reads_persisted_data_root_after_restart(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    persisted = tmp_path / "persisted-data"
    config = runtime_state_path()
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({"data_root": str(persisted)}), encoding="utf-8")

    paths = BiliNoteRuntimePaths.from_environment({}, tmp_path / "package")

    assert paths.data_root == persisted.resolve()
