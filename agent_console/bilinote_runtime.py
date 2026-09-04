from __future__ import annotations

import os
import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True)
class BiliNoteRuntimePaths:
    """Resolved code/data seam for a BiliNote child process.

    ``code_root`` is immutable source (the bundled snapshot or an explicitly
    configured external checkout). ``data_root`` contains all mutable files.
    """

    code_root: Path
    data_root: Path
    package_root: Path
    runtime_mode: str

    @property
    def backend_root(self) -> Path:
        candidate = self.code_root / "backend"
        return candidate if (candidate / "main.py").is_file() else self.code_root

    @property
    def frontend_root(self) -> Path:
        return self.code_root / "BillNote_frontend"

    @property
    def note_output_dir(self) -> Path:
        return self.data_root / "note_results"

    @property
    def uploads_dir(self) -> Path:
        return self.data_root / "uploads"

    @property
    def video_cache_dir(self) -> Path:
        return self.data_root / "data" / "video-cache"

    @property
    def screenshot_dir(self) -> Path:
        return self.data_root / "static" / "screenshots"

    @property
    def database_path(self) -> Path:
        return self.data_root / "bili_note.db"

    @property
    def cookies_path(self) -> Path:
        return self.data_root / "cookies.txt"

    @classmethod
    def from_environment(
        cls,
        env: Mapping[str, str] | None = None,
        package_root: Path | str | None = None,
    ) -> "BiliNoteRuntimePaths":
        values = os.environ if env is None else env
        package = Path(package_root or Path(__file__).resolve().parent).expanduser().resolve()
        configured_root = str(values.get("CLIDECK_BILINOTE_ROOT") or "").strip()
        if configured_root:
            code_root = Path(configured_root).expanduser().resolve()
            backend_root = code_root / "backend" if (code_root / "backend" / "main.py").is_file() else code_root
            configured_data = str(values.get("CLIDECK_BILINOTE_DATA_ROOT") or "").strip()
            data_root = (
                Path(configured_data).expanduser().resolve()
                if configured_data
                else backend_root.resolve()
            )
            return cls(code_root, data_root, package, "external")

        code_root = (package / "vendor" / "bilinote_backend").resolve()
        configured_data = str(values.get("CLIDECK_BILINOTE_DATA_ROOT") or "").strip()
        if not configured_data:
            configured_data = _read_persisted_data_root()
        data_root = (
            Path(configured_data).expanduser().resolve()
            if configured_data
            else _default_data_root()
        )
        return cls(code_root, data_root, package, "bundled")

    @classmethod
    def from_root(
        cls,
        root: Path | str,
        *,
        data_root: Path | str | None = None,
        package_root: Path | str | None = None,
    ) -> "BiliNoteRuntimePaths":
        code_root = Path(root).expanduser().resolve()
        backend_root = code_root / "backend" if (code_root / "backend" / "main.py").is_file() else code_root
        resolved_data = Path(data_root).expanduser().resolve() if data_root else backend_root.resolve()
        package = Path(package_root or Path(__file__).resolve().parent).expanduser().resolve()
        return cls(code_root, resolved_data, package, "external")

    def prepare_data_dirs(self) -> None:
        for directory in (
            self.data_root,
            self.note_output_dir,
            self.uploads_dir,
            self.video_cache_dir,
            self.screenshot_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

    def environment(self, base: Mapping[str, str] | None = None, *, backend_port: int = 8483) -> dict[str, str]:
        values = dict(os.environ if base is None else base)
        self.prepare_data_dirs()
        values.update(
            {
                "BACKEND_HOST": "127.0.0.1",
                "BACKEND_PORT": str(int(backend_port)),
                "DATA_DIR": str(self.data_root),
                "BILINOTE_DATA_DIR": str(self.data_root),
                "NOTE_OUTPUT_DIR": str(self.note_output_dir),
                "OUT_DIR": str(self.screenshot_dir),
                "IMAGE_BASE_URL": "/static/screenshots",
                "STATIC": "/static",
                "DATABASE_URL": f"sqlite:///{self.database_path.as_posix()}",
                "BILIBILI_COOKIES_FILE": str(self.cookies_path),
                "PYTHONUNBUFFERED": "1",
            }
        )
        source = str(self.code_root)
        existing_pythonpath = values.get("PYTHONPATH", "")
        values["PYTHONPATH"] = os.pathsep.join(item for item in (source, existing_pythonpath) if item)
        return values


def _default_data_root() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return (base / "CliDeck" / "bilinote").resolve()


def runtime_state_path() -> Path:
    """Return the stable user config file used across data-root changes."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return (base / "CliDeck" / "bilinote-runtime.json").resolve()


def _read_persisted_data_root() -> str:
    path = runtime_state_path()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return ""
    value = payload.get("data_root") if isinstance(payload, dict) else ""
    return str(value or "").strip()


def resolve_python(root: Path, configured: str = "") -> str:
    if configured:
        return str(Path(configured).expanduser())
    candidates = (
        root / ".venv" / "Scripts" / "python.exe",
        root / "venv" / "Scripts" / "python.exe",
        root / ".venv" / "bin" / "python",
        root / "venv" / "bin" / "python",
    )
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate.resolve())
    return shutil.which("python") or sys.executable
