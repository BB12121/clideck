from pathlib import Path


VENDOR = Path(__file__).parents[2] / "agent_console" / "vendor" / "bilinote_backend"


def test_bundled_bilinote_backend_contains_runtime_entrypoints() -> None:
    assert (VENDOR / "main.py").is_file()
    assert (VENDOR / "app" / "__init__.py").is_file()
    assert (VENDOR / "events" / "__init__.py").is_file()
    assert (VENDOR / "ffmpeg_helper.py").is_file()
    assert (VENDOR / "LICENSE").is_file()


def test_vendor_tree_does_not_include_runtime_payloads() -> None:
    forbidden = {"node_modules", "uploads", "logs", "note_results", "data", ".venv"}
    assert not any(path.name in forbidden for path in VENDOR.rglob("*"))
