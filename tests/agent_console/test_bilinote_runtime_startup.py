from pathlib import Path

from agent_console.bilinote import _dependency_status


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
