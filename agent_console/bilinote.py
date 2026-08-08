from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.request import Request, urlopen


Probe = Callable[[str], bool]
ProcessLauncher = Callable[..., Any]
CommandFinder = Callable[[str], str | None]


class BiliNoteBridge:
    """Own the local BiliNote runtime behind a small CliDeck interface."""

    def __init__(
        self,
        root: Path | str,
        *,
        backend_port: int = 8483,
        frontend_port: int = 3015,
        probe: Probe | None = None,
        launcher: ProcessLauncher | None = None,
        command_finder: CommandFinder | None = None,
        python_executable: str | None = None,
        log_root: Path | str | None = None,
    ) -> None:
        self.root = Path(root).expanduser().resolve()
        self.backend_port = int(backend_port)
        self.frontend_port = int(frontend_port)
        self._probe = probe or _probe_url
        self._launcher = launcher or subprocess.Popen
        self._command_finder = command_finder or shutil.which
        self._python = str(python_executable or sys.executable)
        self._log_root = Path(log_root).expanduser().resolve() if log_root else _default_log_root()
        self._lock = threading.Lock()
        self._processes: dict[str, Any] = {}

    @classmethod
    def from_environment(cls, env: Mapping[str, str] | None = None) -> "BiliNoteBridge":
        values = os.environ if env is None else env
        configured_root = str(values.get("CLIDECK_BILINOTE_ROOT") or "").strip()
        root = Path(configured_root).expanduser() if configured_root else Path.home() / "Desktop" / "BiliNote"
        configured_python = str(values.get("CLIDECK_BILINOTE_PYTHON") or "").strip()
        project_env = _read_project_env(root / ".env")
        backend_port = _safe_port(
            values.get("CLIDECK_BILINOTE_BACKEND_PORT") or project_env.get("BACKEND_PORT"),
            8483,
        )
        frontend_port = _safe_port(
            values.get("CLIDECK_BILINOTE_FRONTEND_PORT") or project_env.get("VITE_FRONTEND_PORT"),
            3015,
        )
        return cls(
            root,
            backend_port=backend_port,
            frontend_port=frontend_port,
            python_executable=_resolve_python(root, configured_python),
        )

    def status(self) -> dict[str, Any]:
        backend_dir = self.root / "backend"
        frontend_dir = self.root / "BillNote_frontend"
        root_exists = self.root.is_dir()
        backend_ready = (backend_dir / "main.py").is_file()
        frontend_ready = (frontend_dir / "package.json").is_file()
        dependencies_ready = (frontend_dir / "node_modules").is_dir()
        frontend_command = self._frontend_command()
        backend_url = f"http://127.0.0.1:{self.backend_port}"
        frontend_url = f"http://127.0.0.1:{self.frontend_port}"
        backend_running = backend_ready and self._probe(f"{backend_url}/api/sys_check")
        frontend_running = frontend_ready and self._probe(frontend_url)
        ready = backend_running and frontend_running
        reason = ""
        if not root_exists:
            reason = f"未找到 BiliNote 项目：{self.root}"
        elif not backend_ready or not frontend_ready:
            reason = "BiliNote 项目结构不完整，缺少后端入口或前端工程。"
        elif not dependencies_ready:
            reason = "BiliNote 前端依赖尚未安装，请先在 BillNote_frontend 中运行 pnpm install。"
        elif frontend_command is None:
            reason = "未找到 pnpm 或 npm，无法启动 BiliNote 前端。"
        elif not ready:
            reason = "视频笔记引擎尚未启动。"
        return {
            "available": bool(root_exists and backend_ready and frontend_ready and dependencies_ready and frontend_command),
            "ready": ready,
            "running": backend_running or frontend_running,
            "starting": (backend_running or frontend_running) and not ready,
            "backend_running": backend_running,
            "frontend_running": frontend_running,
            "root": str(self.root),
            "backend_url": backend_url,
            "frontend_url": frontend_url,
            "backend_port": self.backend_port,
            "frontend_port": self.frontend_port,
            "python_executable": self._python,
            "history_count": self._history_count(),
            "note_output_dir": str(self._note_output_dir()),
            "capabilities": [
                "multi_platform_video",
                "local_video",
                "speech_transcription",
                "ai_markdown_notes",
                "screenshots",
                "source_timestamps",
                "mind_map",
                "history",
                "model_settings",
            ],
            "reason": reason,
            "logs": {
                "backend": str(self._log_root / "backend.log"),
                "frontend": str(self._log_root / "frontend.log"),
            },
        }

    def start(self) -> dict[str, Any]:
        with self._lock:
            before = self.status()
            if not before["available"]:
                raise RuntimeError(before["reason"] or "BiliNote 当前不可启动。")
            launched: list[str] = []
            if not before["backend_running"]:
                self._start_process(
                    "backend",
                    [self._python, "main.py"],
                    self.root / "backend",
                )
                launched.append("backend")
            if not before["frontend_running"]:
                command = self._frontend_command()
                if command is None:
                    raise RuntimeError("未找到 pnpm 或 npm，无法启动 BiliNote 前端。")
                self._start_process("frontend", command, self.root / "BillNote_frontend")
                launched.append("frontend")
            report = self.status()
            report["launched"] = launched
            report["starting"] = bool(launched) and not report["ready"]
            return report

    def _start_process(self, name: str, command: list[str], cwd: Path) -> None:
        self._log_root.mkdir(parents=True, exist_ok=True)
        log_path = self._log_root / f"{name}.log"
        creationflags = 0
        if os.name == "nt":
            creationflags = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) | int(
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
        environment = os.environ.copy()
        environment.setdefault("PYTHONUNBUFFERED", "1")
        with log_path.open("ab") as output:
            process = self._launcher(
                command,
                cwd=str(cwd),
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
        self._processes[name] = process

    def _frontend_command(self) -> list[str] | None:
        pnpm = self._command_finder("pnpm.cmd") or self._command_finder("pnpm")
        if pnpm:
            return [pnpm, "dev"]
        npm = self._command_finder("npm.cmd") or self._command_finder("npm")
        if npm:
            return [npm, "run", "dev"]
        return None

    def _note_output_dir(self) -> Path:
        project_env = _read_project_env(self.root / ".env")
        configured = str(project_env.get("NOTE_OUTPUT_DIR") or "note_results").strip()
        path = Path(configured).expanduser()
        return path.resolve() if path.is_absolute() else (self.root / "backend" / path).resolve()

    def _history_count(self) -> int:
        note_dir = self._note_output_dir()
        if not note_dir.is_dir():
            return 0
        count = 0
        for path in note_dir.glob("*.json"):
            if path.name.endswith(".status.json") or path.name.endswith("_audio.json") or path.name.endswith("_transcript.json"):
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            if isinstance(payload, dict) and "markdown" in payload and "audio_meta" in payload:
                count += 1
        return count


def _probe_url(url: str) -> bool:
    try:
        request = Request(url, headers={"Accept": "application/json,text/html", "User-Agent": "CliDeck/0.2"})
        with urlopen(request, timeout=0.8) as response:
            return 200 <= int(getattr(response, "status", 200)) < 400
    except (OSError, ValueError):
        return False


def _read_project_env(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        if " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key:
            values[key] = value
    return values


def _safe_port(value: Any, fallback: int) -> int:
    try:
        port = int(str(value or "").split("#", 1)[0].strip())
    except (TypeError, ValueError):
        return fallback
    return port if 1 <= port <= 65535 else fallback


def _resolve_python(root: Path, configured: str = "") -> str:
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


def _default_log_root() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return (base / "CliDeck" / "bilinote").resolve()
