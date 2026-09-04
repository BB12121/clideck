from __future__ import annotations

import json
import importlib.util
import os
import shutil
import subprocess
import sys
import threading
import re
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from agent_console.bilinote_runtime import BiliNoteRuntimePaths, resolve_python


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
        runtime: BiliNoteRuntimePaths | None = None,
    ) -> None:
        self.root = Path(root).expanduser().resolve()
        self.runtime = runtime or BiliNoteRuntimePaths.from_root(self.root)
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
        runtime = BiliNoteRuntimePaths.from_environment(values, Path(__file__).resolve().parent)
        root = runtime.code_root
        configured_python = str(values.get("CLIDECK_BILINOTE_PYTHON") or "").strip()
        project_env = _read_project_env(root / ".env") if runtime.runtime_mode == "external" else {}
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
            python_executable=resolve_python(
                runtime.package_root.parent if runtime.runtime_mode == "bundled" else root,
                configured_python,
            ),
            runtime=runtime,
        )

    def status(self) -> dict[str, Any]:
        backend_dir = self.runtime.backend_root
        frontend_dir = self.runtime.frontend_root
        root_exists = self.runtime.code_root.is_dir()
        backend_ready = (backend_dir / "main.py").is_file()
        frontend_ready = (frontend_dir / "package.json").is_file()
        dependencies_ready = (frontend_dir / "node_modules").is_dir()
        frontend_command = self._frontend_command()
        backend_url = f"http://127.0.0.1:{self.backend_port}"
        frontend_url = f"http://127.0.0.1:{self.frontend_port}"
        backend_running = backend_ready and self._probe(f"{backend_url}/api/sys_check")
        frontend_running = frontend_ready and self._probe(frontend_url)
        frontend_required = self.runtime.runtime_mode == "external" and frontend_ready
        ready = backend_running and (frontend_running if frontend_required else True)
        reason = ""
        if not root_exists:
            reason = f"未找到 BiliNote 项目：{self.root}"
        elif not backend_ready:
            reason = "BiliNote 项目结构不完整，缺少后端入口。"
        elif self.runtime.runtime_mode == "external" and not frontend_ready and not backend_running:
            reason = "BiliNote 项目结构不完整，缺少后端入口或前端工程。"
        elif self.runtime.runtime_mode == "external" and not dependencies_ready and frontend_ready:
            reason = "BiliNote 前端依赖尚未安装，请先在 BillNote_frontend 中运行 pnpm install。"
        elif self.runtime.runtime_mode == "external" and frontend_command is None and frontend_ready:
            reason = "未找到 pnpm 或 npm，无法启动 BiliNote 前端。"
        elif not ready:
            reason = "视频笔记引擎尚未启动。"
        dependency_status = _dependency_status(self.runtime.data_root, self.backend_port)
        if dependency_status["missing_python_packages"] and self.runtime.runtime_mode == "bundled":
            reason = "BiliNote 后端缺少 Python 依赖：" + ", ".join(dependency_status["missing_python_packages"])
        return {
            "engine_available": bool(root_exists and backend_ready),
            "engine_ready": backend_running,
            "available": bool(root_exists and backend_ready),
            "ready": ready,
            "running": backend_running or frontend_running,
            "starting": (backend_running or frontend_running) and not ready,
            "backend_running": backend_running,
            "frontend_running": frontend_running,
            "root": str(self.root),
            "runtime_mode": self.runtime.runtime_mode,
            "code_root": str(self.runtime.code_root),
            "data_root": str(self.runtime.data_root),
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
                "native_generation",
            ],
            "reason": reason,
            "dependency_status": dependency_status,
            "logs": {
                "backend": str(self._log_root / "backend.log"),
                "frontend": str(self._log_root / "frontend.log"),
            },
        }

    def start_engine(self) -> dict[str, Any]:
        """Start only the BiliNote backend used by CliDeck's native experience."""
        with self._lock:
            before = self.status()
            if not before["engine_available"]:
                raise RuntimeError(f"未找到可用的 BiliNote 后端：{self.runtime.backend_root}")
            missing = before.get("dependency_status", {}).get("missing_python_packages", [])
            if missing and self.runtime.runtime_mode == "bundled":
                raise RuntimeError("BiliNote 后端缺少 Python 依赖：" + ", ".join(str(item) for item in missing))
            launched: list[str] = []
            if not before["backend_running"]:
                self._start_process(
                    "backend",
                    [self._python, "main.py"] if self.runtime.runtime_mode == "external" else [self._python, str(self.runtime.backend_root / "main.py")],
                    self.runtime.backend_root if self.runtime.runtime_mode == "external" else self.runtime.data_root,
                )
                launched.append("backend")
            report = self.status()
            report["launched"] = launched
            report["starting"] = bool(launched) and not report["backend_running"]
            return report

    def start(self) -> dict[str, Any]:
        with self._lock:
            before = self.status()
            if not before["engine_available"]:
                raise RuntimeError(before["reason"] or "BiliNote 当前不可启动。")
            launched: list[str] = []
            if not before["backend_running"]:
                self._start_process(
                    "backend",
                    [self._python, "main.py"] if self.runtime.runtime_mode == "external" else [self._python, str(self.runtime.backend_root / "main.py")],
                    self.runtime.backend_root if self.runtime.runtime_mode == "external" else self.runtime.data_root,
                )
                launched.append("backend")
            if self.runtime.runtime_mode == "external" and not before["frontend_running"]:
                command = self._frontend_command()
                if command is None:
                    raise RuntimeError("未找到 pnpm 或 npm，无法启动 BiliNote 前端。")
                self._start_process("frontend", command, self.root / "BillNote_frontend")
                launched.append("frontend")
            report = self.status()
            report["launched"] = launched
            report["starting"] = bool(launched) and not report["ready"]
            return report

    def stop_engine(self) -> dict[str, Any]:
        """Stop only BiliNote processes started by this bridge instance."""
        stopped: list[str] = []
        with self._lock:
            for name, process in list(self._processes.items()):
                try:
                    if hasattr(process, "poll") and process.poll() is not None:
                        continue
                    if hasattr(process, "terminate"):
                        process.terminate()
                    stopped.append(name)
                except OSError:
                    continue
            self._processes.clear()
        return {"stopped": stopped}

    def note_output_dir(self) -> Path:
        """Return the resolved BiliNote result directory for local adapters."""
        return self._note_output_dir()

    def study_options(self) -> list[dict[str, str]]:
        payload = self._backend_json("/api/study_options")
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        models = data.get("models", []) if isinstance(data, dict) else []
        if not isinstance(models, list):
            return []
        return [
            {
                "provider_id": str(item.get("provider_id") or ""),
                "provider_name": str(item.get("provider_name") or ""),
                "model_name": str(item.get("model_name") or ""),
            }
            for item in models
            if isinstance(item, dict) and item.get("provider_id") and item.get("model_name")
        ]

    def generation_options(self) -> dict[str, Any]:
        """Expose BiliNote generation choices through a stable CliDeck contract."""
        models = sorted(
            self.study_options(),
            key=lambda item: (
                0 if "openai" in str(item.get("provider_name") or "").lower()
                or str(item.get("model_name") or "").lower().startswith("gpt") else 1,
                str(item.get("provider_name") or "").lower(),
                str(item.get("model_name") or "").lower(),
            ),
        )
        return {
            "platforms": [
                {"value": "bilibili", "label": "哔哩哔哩", "hint": "视频、课程与收藏夹单集"},
                {"value": "youtube", "label": "YouTube", "hint": "公开视频链接"},
                {"value": "douyin", "label": "抖音", "hint": "公开视频分享链接"},
                {"value": "kuaishou", "label": "快手", "hint": "公开视频分享链接"},
                {"value": "local", "label": "本地视频", "hint": "上传文件或填写本机路径"},
            ],
            "qualities": [
                {"value": "fast", "label": "快速", "hint": "优先速度，适合先快速整理"},
                {"value": "medium", "label": "平衡", "hint": "速度与素材质量平衡"},
                {"value": "slow", "label": "高质量", "hint": "优先素材质量，耗时更长"},
            ],
            "styles": [
                {"value": "minimal", "label": "精简", "hint": "只保留核心观点"},
                {"value": "detailed", "label": "详细", "hint": "尽可能完整记录内容"},
                {"value": "tutorial", "label": "教程", "hint": "突出步骤、方法和关键结论"},
                {"value": "academic", "label": "学术", "hint": "正式、结构化的研究笔记"},
                {"value": "xiaohongshu", "label": "小红书", "hint": "更活泼的传播型表达"},
                {"value": "life_journal", "label": "生活日志", "hint": "偏感受与个人记录"},
                {"value": "task_oriented", "label": "任务导向", "hint": "突出目标、行动和待办"},
                {"value": "business", "label": "商业", "hint": "正式、精确的业务表达"},
                {"value": "meeting_minutes", "label": "会议纪要", "hint": "结论、决定与行动项"},
            ],
            "formats": [
                {"value": "toc", "label": "目录", "hint": "根据章节生成导航目录"},
                {"value": "link", "label": "原片跳转", "hint": "为章节保留时间点"},
                {"value": "screenshot", "label": "原片截图", "hint": "在相关内容中插入画面"},
                {"value": "summary", "label": "AI 总结", "hint": "在末尾生成精炼总结"},
            ],
            "models": models,
            "defaults": {
                "platform": "bilibili",
                "quality": "medium",
                "style": "minimal",
                "format": ["toc", "link", "summary"],
                "video_understanding": False,
                "video_interval": 4,
                "grid_size": [3, 3],
            },
        }

    def create_generation_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        request_payload = self._normalize_generation_payload(payload)
        response = self._backend_json("/api/generate_note", request_payload)
        data = self._response_data(response, "无法提交视频笔记生成任务。")
        task_id = str(data.get("task_id") or "") if isinstance(data, dict) else ""
        if not task_id:
            raise RuntimeError("BiliNote 未返回生成任务编号。")
        return {"task_id": task_id, "status": "PENDING", "request": request_payload}

    def generation_task(self, task_id: str) -> dict[str, Any]:
        safe_task_id = self._safe_task_id(task_id)
        response = self._backend_json(f"/api/task_status/{safe_task_id}")
        code = int(response.get("code") or 0)
        if code != 0:
            return {
                "task_id": safe_task_id,
                "status": "FAILED",
                "message": str(response.get("msg") or "笔记生成失败。"),
                "result": None,
            }
        data = response.get("data") if isinstance(response.get("data"), dict) else {}
        status = str(data.get("status") or "PENDING").upper()
        if status == "FAILD":
            status = "FAILED"
        return {
            "task_id": safe_task_id,
            "status": status,
            "message": str(data.get("message") or ""),
            "result": data.get("result") if isinstance(data.get("result"), dict) else None,
        }

    def save_generation_upload(self, filename: str, content: bytes) -> dict[str, Any]:
        original = Path(str(filename or "video.mp4")).name
        stem = re.sub(r"[^A-Za-z0-9._-]+", "-", original).strip(".-") or "video.mp4"
        suffix = Path(stem).suffix[:12]
        base = Path(stem).stem[:80] or "video"
        target_name = f"{base}-{uuid.uuid4().hex[:10]}{suffix}"
        upload_dir = self.runtime.uploads_dir.resolve()
        upload_dir.mkdir(parents=True, exist_ok=True)
        target = (upload_dir / target_name).resolve()
        if target.parent != upload_dir:
            raise RuntimeError("本地视频文件名无效。")
        target.write_bytes(content)
        return {
            "url": f"/uploads/{target_name}",
            "filename": original,
            "stored_name": target_name,
            "size": len(content),
        }

    @staticmethod
    def _response_data(response: dict[str, Any], fallback: str) -> Any:
        if int(response.get("code") or 0) != 0:
            raise RuntimeError(str(response.get("msg") or fallback))
        return response.get("data")

    @staticmethod
    def _safe_task_id(task_id: str) -> str:
        value = str(task_id or "").strip()
        if not value or not re.fullmatch(r"[A-Za-z0-9._-]{1,160}", value):
            raise RuntimeError("生成任务编号无效。")
        return value

    @staticmethod
    def _normalize_generation_payload(payload: dict[str, Any]) -> dict[str, Any]:
        platform = str(payload.get("platform") or "bilibili")
        if platform not in {"bilibili", "youtube", "douyin", "kuaishou", "local"}:
            raise RuntimeError("暂不支持这个视频平台。")
        video_url = str(payload.get("video_url") or "").strip()
        if not video_url:
            raise RuntimeError("请提供视频链接、本机路径或已上传文件。")
        quality = str(payload.get("quality") or "medium")
        if quality not in {"fast", "medium", "slow"}:
            quality = "medium"
        formats = [
            str(item) for item in (payload.get("format") or [])
            if str(item) in {"toc", "link", "screenshot", "summary"}
        ]
        video_understanding = bool(payload.get("video_understanding"))
        if not video_understanding:
            formats = [item for item in formats if item != "screenshot"]
        try:
            video_interval = max(1, min(30, int(payload.get("video_interval") or 4)))
        except (TypeError, ValueError):
            video_interval = 4
        grid = payload.get("grid_size") or [3, 3]
        if not isinstance(grid, list) or len(grid) != 2:
            grid = [3, 3]
        try:
            grid_size = [max(1, min(10, int(grid[0]))), max(1, min(10, int(grid[1])))]
        except (TypeError, ValueError):
            grid_size = [3, 3]
        model_name = str(payload.get("model_name") or "").strip()
        provider_id = str(payload.get("provider_id") or "").strip()
        if not model_name or not provider_id:
            raise RuntimeError("请先选择一个已配置的 GPT 模型。")
        normalized = {
            "video_url": video_url,
            "platform": platform,
            "quality": quality,
            "screenshot": "screenshot" in formats,
            "link": "link" in formats,
            "model_name": model_name,
            "provider_id": provider_id,
            "format": formats,
            "style": str(payload.get("style") or "minimal"),
            "extras": str(payload.get("extras") or "").strip(),
            "video_understanding": video_understanding,
            "video_interval": video_interval,
            "grid_size": grid_size,
        }
        task_id = str(payload.get("task_id") or "").strip()
        if task_id:
            normalized["task_id"] = BiliNoteBridge._safe_task_id(task_id)
        return normalized

    def study_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._backend_json("/api/study_chat", payload)
        if int(response.get("code") or 0) != 0:
            raise RuntimeError(str(response.get("msg") or "BiliNote 学习助手请求失败。"))
        data = response.get("data") if isinstance(response.get("data"), dict) else response
        if not isinstance(data, dict):
            raise RuntimeError("BiliNote 学习助手返回了无效数据。")
        return data

    def study_frame(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = self._backend_json("/api/study_frame", payload)
        if int(response.get("code") or 0) != 0:
            raise RuntimeError(str(response.get("msg") or "无法取得当前时间点画面。"))
        data = response.get("data") if isinstance(response.get("data"), dict) else response
        if not isinstance(data, dict):
            raise RuntimeError("BiliNote 截帧接口返回了无效数据。")
        return data

    def list_providers(self) -> list[dict[str, Any]]:
        data = self._response_data(self._backend_json("/api/get_all_providers"), "无法读取模型供应商。")
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def get_provider(self, provider_id: str) -> dict[str, Any] | None:
        data = self._response_data(
            self._backend_json(f"/api/get_provider_by_id/{self._safe_path_value(provider_id)}"),
            "无法读取模型供应商。",
        )
        return data if isinstance(data, dict) else None

    def save_provider(self, payload: dict[str, Any]) -> Any:
        endpoint = "/api/update_provider" if str(payload.get("id") or "").strip() else "/api/add_provider"
        return self._response_data(self._backend_json(endpoint, payload), "无法保存模型供应商。")

    def test_provider(self, payload: dict[str, Any]) -> Any:
        return self._response_data(self._backend_json("/api/connect_test", payload), "模型供应商连接失败。")

    def delete_provider(self, provider_id: str) -> Any:
        return self._response_data(
            self._backend_json(f"/api/delete_provider/{self._safe_path_value(provider_id)}", method="DELETE"),
            "无法删除模型供应商。",
        )

    def list_models(self) -> list[dict[str, Any]]:
        data = self._response_data(self._backend_json("/api/model_list"), "无法读取模型列表。")
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def create_model(self, payload: dict[str, Any]) -> Any:
        return self._response_data(self._backend_json("/api/models", payload), "无法添加模型。")

    def delete_model(self, model_id: int | str) -> Any:
        safe_id = str(model_id or "").strip()
        if not re.fullmatch(r"\d+", safe_id):
            raise RuntimeError("模型编号无效。")
        return self._response_data(self._backend_json(f"/api/models/delete/{safe_id}"), "无法删除模型。")

    def enabled_models(self, provider_id: str) -> list[dict[str, Any]]:
        data = self._response_data(
            self._backend_json(f"/api/model_enable/{self._safe_path_value(provider_id)}"),
            "无法读取已启用模型。",
        )
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def get_cookie(self, platform: str) -> dict[str, Any]:
        data = self._response_data(
            self._backend_json(f"/api/get_downloader_cookie/{self._safe_path_value(platform)}"),
            "无法读取下载 Cookie。",
        )
        return data if isinstance(data, dict) else {"platform": platform, "cookie": ""}

    def set_cookie(self, platform: str, cookie: str) -> Any:
        return self._response_data(
            self._backend_json("/api/update_downloader_cookie", {"platform": platform, "cookie": cookie}),
            "无法保存下载 Cookie。",
        )

    def system_health(self) -> Any:
        return self._response_data(self._backend_json("/api/sys_health"), "BiliNote 系统检查失败。")

    @staticmethod
    def _safe_path_value(value: str) -> str:
        clean = str(value or "").strip()
        if not clean or not re.fullmatch(r"[A-Za-z0-9._-]{1,160}", clean):
            raise RuntimeError("请求参数无效。")
        return clean

    def _backend_json(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        method: str | None = None,
    ) -> dict[str, Any]:
        url = f"http://127.0.0.1:{self.backend_port}{path}"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        request = Request(
            url,
            data=body,
            method=method or ("POST" if payload is not None else "GET"),
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "CliDeck/0.2",
            },
        )
        try:
            with urlopen(request, timeout=120 if payload is not None else 2) as response:
                result = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"BiliNote API {exc.code}: {detail or exc.reason}") from exc
        except (URLError, OSError, TimeoutError) as exc:
            raise RuntimeError("BiliNote 后端尚未运行，启动后才能使用时间点问答。") from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("BiliNote 后端返回了无法解析的响应。") from exc
        if not isinstance(result, dict):
            raise RuntimeError("BiliNote 后端返回了无效响应。")
        return result

    def _start_process(self, name: str, command: list[str], cwd: Path) -> None:
        self._log_root.mkdir(parents=True, exist_ok=True)
        log_path = self._log_root / f"{name}.log"
        creationflags = 0
        if os.name == "nt":
            creationflags = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) | int(
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
        environment = self.runtime.environment(os.environ.copy(), backend_port=self.backend_port)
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
        return self.runtime.note_output_dir.resolve()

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


def _dependency_status(data_root: Path, backend_port: int) -> dict[str, Any]:
    required_modules = {
        "fastapi": "fastapi",
        "yt-dlp": "yt_dlp",
        "faster-whisper": "faster_whisper",
        "python-dotenv": "dotenv",
    }
    missing = [package for package, module in required_modules.items() if importlib.util.find_spec(module) is None]
    ffmpeg_available = bool(shutil.which("ffmpeg"))
    port_available = _port_available(backend_port)
    actions: list[str] = []
    if missing:
        actions.append("运行启动脚本安装 requirements-bilinote.txt")
    if not ffmpeg_available:
        actions.append("安装 FFmpeg 并加入 PATH")
    if not port_available:
        actions.append(f"检查端口 {backend_port} 是否已被其他程序占用")
    return {
        "missing_python_packages": missing,
        "ffmpeg_available": ffmpeg_available,
        "port_available": port_available,
        "action": "；".join(actions),
        "data_root": str(data_root),
    }


def _port_available(port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", int(port))) != 0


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
