from __future__ import annotations

import asyncio
import base64
import calendar
import concurrent.futures
import fnmatch
import hashlib
import inspect
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import threading
import time
from copy import deepcopy
from contextlib import asynccontextmanager
from dataclasses import replace
from functools import wraps
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import UUID

from fastapi import Body, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from agent_console.app_server import APP_SERVER_TIMEOUT_SECONDS, AppServerResult, CodexAppServerClient
from agent_console.bilinote import BiliNoteBridge
from agent_console.bilinote_settings import BiliNoteSettingsService
from agent_console.video_learning import VideoLearningError, VideoLearningService
from agent_console.collectors.local import collect_local_snapshot
from agent_console.collectors.ssh import (
    collect_ssh_artifacts,
    collect_ssh_snapshot,
    deploy_ssh_managed_snapshot,
    discover_ssh_research_inventory,
    inspect_ssh_research_project,
    probe_ssh_research_resources,
    read_ssh_worker_lifecycle,
    read_ssh_screen_capture,
    read_ssh_timeline,
    send_ssh_screen_approval,
    send_ssh_screen_input,
    start_ssh_screen_session,
)
from agent_console.config import HostConfig, delete_host, discover_ssh_hosts, load_hosts, save_host
from agent_console.idea_scout import IdeaScoutBridge
from agent_console.mobile import (
    MobileSettings,
    build_pairing_payload,
    is_loopback_host,
    load_mobile_settings,
    qr_svg_data_uri,
    validate_mobile_token,
)
from agent_console.models import CollectorError, HostSnapshot, build_session_key, now_ms
from agent_console.resource_binding import (
    ProjectServerBinding,
    build_resource_candidate_packet,
    select_deterministic_binding,
)
from agent_console.research import (
    ACTIVE_SHARD_STATUSES,
    ARIS_MANAGER_ACCESS_MODES,
    ARIS_MANAGER_APPROVAL_POLICIES,
    DEFAULT_ARTIFACT_PATTERNS,
    DEFAULT_EXCLUDE_PATTERNS,
    RUNS_DIR,
    SYNC_POLICIES,
    LocalWorkspace,
    OvernightPolicy,
    OvernightSession,
    PlanPatch,
    ProjectEvent,
    ResearchAction,
    ResearchProject,
    ResourceRequest,
    ResearchRun,
    ResearchServer,
    SchedulerDecision,
    ServerInventorySnapshot,
    ServerReadiness,
    ResearchShard,
    append_research_message,
    append_project_event,
    active_shard_count,
    active_code_snapshot_for_project,
    code_snapshot_managed_relative_dir,
    code_snapshot_patch_relative_dir,
    apply_plan_patch,
    build_aris_workflow_state,
    build_research_loop_engine,
    build_research_plan_preview,
    build_research_project_memory,
    build_research_loop_status,
    build_research_next_actions,
    create_code_snapshot,
    create_managed_code_snapshot,
    create_setup_shard,
    dataset_plan_from_payload,
    delete_research_server,
    delete_dataset_plan,
    effective_permission,
    effective_server_permission_ceiling,
    generate_research_summary,
    generate_plan_patch_from_event,
    infer_chat_action_intents,
    import_research_server_from_host,
    inspect_workspace_path,
    load_code_snapshots,
    load_dataset_plans,
    load_local_workspaces,
    load_overnight_policy,
    load_overnight_sessions,
    load_or_create_research_project,
    load_project_actions,
    load_project_events,
    load_plan_patches,
    load_project_server_bindings,
    load_research_projects,
    load_research_messages,
    latest_resource_snapshots,
    load_resource_snapshots,
    load_research_runs,
    load_research_servers,
    load_research_shards,
    load_server_readiness,
    load_server_inventories,
    mark_readiness_stale_for_snapshot,
    project_event_id,
    render_shard_prompt,
    resource_snapshot_from_probe_payload,
    research_project_run_from_chat_payload,
    research_run_from_payload,
    research_screen_name,
    research_server_from_payload,
    research_server_to_host_config,
    required_skills_for_phase,
    save_resource_snapshot,
    save_server_inventory,
    server_readiness_block,
    save_code_snapshot,
    save_dataset_plan,
    save_local_workspace,
    save_overnight_policy,
    save_overnight_session,
    save_plan_patch,
    save_project_action,
    save_project_server_binding,
    save_research_project,
    save_research_run,
    save_research_server,
    save_research_shards,
    save_server_readiness,
    schedule_research_shards,
    slugify,
    now_iso,
    orchestration_mode_from_payload,
    permission_profile_from_payload,
    plan_patch_id,
    research_action_id,
    validate_plan_patch,
    workspace_id,
    write_collected_artifacts,
)


HERE = Path(__file__).parent
STATIC_DIR = HERE / "static"
INDEX_FILE = STATIC_DIR / "index.html"
APP_INDEX_FILE = STATIC_DIR / "app" / "index.html"
MAX_TIMELINE_EVENTS = 500
SCREEN_ASSIGNMENTS_FILE = Path("agent-console-state.json")
NOTIFICATION_POLL_SECONDS = 15
COMPLETED_STATUS = "completed"
LOCAL_CODEX_EXEC_TIMEOUT_SECONDS = 900
PAIRING_COOKIE_NAME = "clideck_pairing"
PAIRING_COOKIE_MAX_AGE_SECONDS = 120
DEFAULT_RESEARCH_INVENTORY_ROOTS = (
    "/workspace",
    "/workspaces",
    "/data",
    "/datasets",
    "/mnt",
    "/volumes",
    "/root",
    "/home",
)
RESEARCH_MANAGER_SUPPLEMENTAL_MODELS = (
    {
        "id": "gpt-5.6-sol",
        "model": "gpt-5.6-sol",
        "displayName": "GPT-5.6 SOL",
        "description": "Provider-verified supplemental model",
        "isDefault": False,
        "defaultReasoningEffort": "medium",
        "supportedReasoningEfforts": [
            {"reasoningEffort": effort, "description": ""}
            for effort in ("low", "medium", "high", "xhigh")
        ],
    },
)
RESEARCH_MANAGER_DELIVERY_LOCK = threading.RLock()
RESEARCH_MANAGER_PROJECT_LOCKS_GUARD = threading.Lock()
RESEARCH_MANAGER_PROJECT_LOCKS: dict[str, threading.RLock] = {}
RESEARCH_PROJECT_REQUEST_BUSY_DETAIL = "research project request already in progress"
ARIS_MANAGER_PROMPT_MAX_CHARS = 40_000
ARIS_MANAGER_USER_MESSAGE_MAX_CHARS = 8_000
ARIS_MANAGER_TEXT_MAX_CHARS = 600
ARIS_MANAGER_COLLECTION_MAX_ITEMS = 20
ARIS_MANAGER_RESOURCE_CANDIDATES_PER_KIND = 3
ARIS_MANAGER_SENSITIVE_KEY = re.compile(r"(?:password|passwd|token|secret|api[_-]?key|credential)", re.IGNORECASE)
ARIS_MANAGER_SECRET_ASSIGNMENT = re.compile(
    r"\b(?:password|passwd|token|secret|api[_-]?key)\s*[:=]\s*[^\s,;]+",
    re.IGNORECASE,
)
ARIS_MANAGER_CREDENTIAL_URL = re.compile(r"https?://[^\s/@]+(?::[^\s/@]*)?@[^\s]+", re.IGNORECASE)
ARIS_MANAGER_AUTHORIZATION = re.compile(r"\bAuthorization\s*:\s*Bearer\s+[^\s,;]+", re.IGNORECASE)
ARIS_MANAGER_TOKEN_VALUE = re.compile(r"\b(?:ghp|github_pat|sk)-[A-Za-z0-9_-]+|\bghp_[A-Za-z0-9_]+", re.IGNORECASE)
ARIS_MANAGER_WINDOWS_PATH = re.compile(r"(?<!\w)[A-Za-z]:[\\/][^\s,;\"']+")
ARIS_MANAGER_UNC_PATH = re.compile(r"(?<!\\)\\\\[^\\\s]+\\[^\s,;\"']+")
ARIS_MANAGER_POSIX_PATH = re.compile(r"(?<![\w:/])/(?!/)[^\s,;\"']+")
ARIS_MANAGER_ACTIONS = {
    "confirm_resource_binding",
    "probe_resources",
    "prepare_server",
    "schedule",
    "monitor",
    "collect_artifacts",
    "analyze_results",
    "plan_followups",
}
ANALYSIS_ARTIFACT_SNIPPET_CHARS = 800
ANALYSIS_MAX_ARTIFACTS = 8
RESEARCH_MANAGER_ORPHANED_TURN_GRACE_SECONDS = 60
RESEARCH_RESOURCE_SNAPSHOT_TTL_SECONDS = 600


class SnapshotState:
    def __init__(self) -> None:
        self.snapshots: list[HostSnapshot] = []
        self.last_refresh_ms: int | None = None
        self.notification_task: asyncio.Task | None = None
        self.research_overnight_task: asyncio.Task | None = None
        self.research_overnight_busy: set[str] = set()
        self.known_session_statuses: dict[str, str] = {}
        self.notified_completed_keys: set[str] = set()
        self.codex_app_server: CodexAppServerClient | None = None
        self.local_codex_processes: dict[str, subprocess.Popen[bytes]] = {}
        self.pairing_nonces: dict[str, tuple[str, int]] = {}
        self.research_servers_path: Path | None = None
        self.research_state_path: Path | None = None
        self.research_runs_dir: Path | None = None


def _research_manager_project_lock(project_id: str) -> threading.RLock:
    with RESEARCH_MANAGER_PROJECT_LOCKS_GUARD:
        return RESEARCH_MANAGER_PROJECT_LOCKS.setdefault(project_id, threading.RLock())


def _serialize_research_manager_project_request(handler=None, *, project_id_resolver=None):
    if handler is None:
        return lambda resolved_handler: _serialize_research_manager_project_request(
            resolved_handler,
            project_id_resolver=project_id_resolver,
        )

    signature = inspect.signature(handler)

    @wraps(handler)
    def serialized(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        project_id = bound.arguments.get("project_id")
        if project_id_resolver is not None:
            project_id = project_id_resolver(bound.arguments)
        if not isinstance(project_id, str):
            payload = bound.arguments.get("payload")
            project_id = payload.get("project_id") if isinstance(payload, dict) else None
        normalized_project_id = project_id.strip() if isinstance(project_id, str) and project_id.strip() else "current"
        lock = _research_manager_project_lock(normalized_project_id)
        if not lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail=RESEARCH_PROJECT_REQUEST_BUSY_DETAIL)
        try:
            return handler(*args, **kwargs)
        finally:
            lock.release()

    return serialized


def collect_host(host: HostConfig) -> HostSnapshot:
    if host.type == "ssh":
        if not host.ssh:
            raise ValueError(f"SSH host {host.id!r} requires an ssh target")
        return collect_ssh_snapshot(
            host.id,
            host.label,
            host.ssh,
            password=host.password,
            timeout_seconds=host.command_timeout_seconds,
        )

    return collect_local_snapshot(host.id, host.label)


def collect_all_hosts_once() -> list[HostSnapshot]:
    hosts = load_hosts()
    if not hosts:
        return []

    def collect_one(host: HostConfig) -> HostSnapshot:
        try:
            return collect_host(host)
        except Exception as exc:
            return _error_snapshot(host, exc)

    max_workers = min(len(hosts), 8)
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="clideck-host") as executor:
        return list(executor.map(collect_one, hosts))


def refresh_snapshots(app: FastAPI) -> list[HostSnapshot]:
    snapshots = collect_all_hosts_once()
    _apply_screen_assignments(snapshots)
    state = _state(app)
    state.snapshots = snapshots
    state.last_refresh_ms = now_ms()
    return _snapshot_runtime_view(app, snapshots)


def _snapshot_runtime_view(app: FastAPI, snapshots: list[HostSnapshot]) -> list[HostSnapshot]:
    client = _state(app).codex_app_server
    if client is None or not hasattr(client, "pending_approvals"):
        return snapshots

    waiting_keys: set[str] = set()
    for host in snapshots:
        if host.host_id != "local":
            continue
        for session in host.sessions:
            if session.platform != "codex" or not session.session_id:
                continue
            try:
                approvals = client.pending_approvals(session.session_id)
            except Exception:
                continue
            if approvals:
                waiting_keys.add(session.key)
    if not waiting_keys:
        return snapshots

    runtime_snapshots = deepcopy(snapshots)
    for host in runtime_snapshots:
        for session in host.sessions:
            if session.key not in waiting_keys:
                continue
            session.status = "waiting"
            session.confidence = "high"
            if "app_server_approval" not in session.evidence:
                session.evidence.append("app_server_approval")
    return runtime_snapshots


def start_notification_monitor(app: FastAPI) -> None:
    state = _state(app)
    if state.notification_task and not state.notification_task.done():
        return
    state.notification_task = asyncio.create_task(_notification_monitor(app))


def start_research_overnight_monitor(app: FastAPI) -> None:
    state = _state(app)
    if state.research_overnight_task and not state.research_overnight_task.done():
        return
    state.research_overnight_task = asyncio.create_task(_research_overnight_monitor(app))


async def stop_notification_monitor(app: FastAPI) -> None:
    state = _state(app)
    task = state.notification_task
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    state.notification_task = None


async def stop_research_overnight_monitor(app: FastAPI) -> None:
    state = _state(app)
    task = state.research_overnight_task
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    state.research_overnight_task = None
    state.research_overnight_busy.clear()


async def _notification_monitor(app: FastAPI) -> None:
    while True:
        try:
            if _load_desktop_notifications_enabled():
                snapshots = await asyncio.to_thread(refresh_snapshots, app)
                for item in _completed_transitions(app, snapshots):
                    _show_desktop_notification(item["title"], item["body"])
        except Exception as exc:
            print(f"[agent-console-notify] error: {exc}")
        await asyncio.sleep(NOTIFICATION_POLL_SECONDS)


async def _research_overnight_monitor(app: FastAPI) -> None:
    while True:
        try:
            sessions = load_overnight_sessions(_research_state_path(app))
            for session in sessions:
                if session.status != "running" or not _overnight_session_due(session):
                    continue
                state = _state(app)
                if session.id in state.research_overnight_busy:
                    continue
                state.research_overnight_busy.add(session.id)
                try:
                    await asyncio.to_thread(_run_overnight_tick_serialized, app, session)
                finally:
                    state.research_overnight_busy.discard(session.id)
        except Exception as exc:
            print(f"[research-overnight] monitor error: {exc}")
        await asyncio.sleep(5)


def _overnight_session_due(session: OvernightSession) -> bool:
    if session.last_tick_at is None:
        return True
    return time.time() - _iso_epoch(session.last_tick_at) >= session.policy.poll_interval_seconds


def _run_overnight_tick_serialized(app: FastAPI, session: OvernightSession) -> bool:
    lock = _research_manager_project_lock(session.project_id)
    if not lock.acquire(blocking=False):
        return False
    try:
        try:
            _run_overnight_tick(app, session)
        except Exception as exc:
            _record_overnight_worker_failure(app, session, exc)
        return True
    finally:
        lock.release()


def _record_overnight_worker_failure(app: FastAPI, session: OvernightSession, exc: Exception) -> OvernightSession:
    latest = _overnight_session_by_id(app, session.id) or session
    if latest.status != "running":
        return latest
    failures = latest.consecutive_failures + 1
    saved = save_overnight_session(
        replace(
            latest,
            consecutive_failures=failures,
            last_error=str(exc),
            last_tick_at=now_iso(),
        ),
        _research_state_path(app),
    )
    if failures >= saved.policy.max_consecutive_failures:
        return _finish_overnight_session(app, saved, "failed", "consecutive_failure_limit_reached")
    return saved


def _completed_transitions(app: FastAPI, snapshots: list[HostSnapshot]) -> list[dict[str, str]]:
    state = _state(app)
    current: dict[str, tuple[str, HostSnapshot, Any]] = {}
    for host in snapshots:
        for session in host.sessions:
            current[session.key] = (session.status or "", host, session)

    completed: list[dict[str, str]] = []
    for key, (status, host, session) in current.items():
        previous = state.known_session_statuses.get(key)
        if status != COMPLETED_STATUS:
            state.notified_completed_keys.discard(key)
        if (
            previous
            and previous != COMPLETED_STATUS
            and status == COMPLETED_STATUS
            and key not in state.notified_completed_keys
        ):
            state.notified_completed_keys.add(key)
            title = "Agent task completed"
            project = session.project_name or session.cwd or session.session_id or session.key
            body = f"{host.host_label or host.host_id} | {project}"
            completed.append({"title": title, "body": body})

    failed_host_prefixes = {_session_key_host_prefix(host.host_id) for host in snapshots if host.errors and not host.sessions}
    next_known = {key: value[0] for key, value in current.items()}
    for key, previous_status in state.known_session_statuses.items():
        if key not in next_known and any(key.startswith(f"{prefix}-") for prefix in failed_host_prefixes):
            next_known[key] = previous_status
    state.known_session_statuses = next_known
    return completed


def _session_key_host_prefix(host_id: str) -> str:
    return "".join(char if char.isalnum() or char in "-_" else "-" for char in host_id).strip("-") or "unknown"


def _show_desktop_notification(title: str, body: str) -> None:
    if platform.system() == "Windows":
        balloon_script = "\n".join(
            [
                "Add-Type -AssemblyName System.Windows.Forms",
                "Add-Type -AssemblyName System.Drawing",
                "$n = New-Object System.Windows.Forms.NotifyIcon",
                "$n.Icon = [System.Drawing.SystemIcons]::Information",
                f"$n.BalloonTipTitle = {_powershell_single_quote(title)}",
                f"$n.BalloonTipText = {_powershell_single_quote(body[:240])}",
                "$n.Visible = $true",
                "$n.ShowBalloonTip(8000)",
                "Start-Sleep -Seconds 9",
                "$n.Dispose()",
            ]
        )
        subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", balloon_script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        popup_script = (
            "$shell = New-Object -ComObject WScript.Shell; "
            f"$null = $shell.Popup({_powershell_single_quote(body[:500])}, 12, {_powershell_single_quote(title)}, 64)"
        )
        encoded_popup = base64.b64encode(popup_script.encode("utf-16le")).decode("ascii")
        subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-EncodedCommand", encoded_popup],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return

    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", title, body], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        start_research_overnight_monitor(app)
        try:
            yield
        finally:
            await stop_research_overnight_monitor(app)
            client = _state(app).codex_app_server
            if client is not None:
                client.close()

    app = FastAPI(title="CliDeck", lifespan=lifespan)
    mobile_settings = load_mobile_settings()
    app.state.mobile_settings = mobile_settings
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(mobile_settings.capacitor_origins),
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Accept", "Authorization", "Content-Type"],
        allow_credentials=False,
    )
    app.state.agent_console = SnapshotState()
    app.state.idea_scout = IdeaScoutBridge.from_environment()
    app.state.bilinote = BiliNoteBridge.from_environment()
    app.state.bilinote_settings = BiliNoteSettingsService(app.state.bilinote)
    app.state.video_learning = VideoLearningService(app.state.bilinote)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="agent-console-static")

    @app.middleware("http")
    async def mobile_api_auth(request: Request, call_next):
        if request.method == "OPTIONS":
            return await call_next(request)
        request_path = _request_app_path(request)
        if not request_path.startswith("/api/"):
            return await call_next(request)
        client_host = request.client.host if request.client else None
        if is_loopback_host(client_host):
            if not is_loopback_host(request.url.hostname):
                return JSONResponse(
                    {"detail": "loopback API requests require a loopback Host"},
                    status_code=403,
                )
            return await call_next(request)
        settings = _mobile_settings(app)
        if validate_mobile_token(settings, request.headers.get("authorization")):
            return await call_next(request)
        if request_path == "/api/mobile/pairing" and _request_has_pairing_cookie_access(app, request):
            return await call_next(request)
        if settings.token:
            detail = "mobile token required" if request.headers.get("authorization") is None else "invalid mobile token"
            status_code = 401 if request.headers.get("authorization") is None else 403
            return JSONResponse({"detail": detail}, status_code=status_code)
        return JSONResponse({"detail": "mobile auth is not enabled"}, status_code=403)

    def classic_index() -> HTMLResponse:
        if INDEX_FILE.exists():
            return HTMLResponse(INDEX_FILE.read_text(encoding="utf-8"))
        return HTMLResponse(
            "<!doctype html><html><head><title>CliDeck</title></head>"
            "<body><h1>CliDeck</h1></body></html>"
        )

    def app_index(request: Request) -> HTMLResponse:
        if not APP_INDEX_FILE.exists():
            return classic_index()
        root_path = str(request.scope.get("root_path", "")).rstrip("/")
        html = APP_INDEX_FILE.read_text(encoding="utf-8").replace(
            "/__CLIDECK_RUNTIME_BASE__",
            root_path,
        )
        return HTMLResponse(html)

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request) -> HTMLResponse:
        return app_index(request)

    @app.get("/classic", response_class=HTMLResponse)
    def classic_page() -> HTMLResponse:
        return classic_index()

    @app.get("/infrastructure", response_class=HTMLResponse)
    def infrastructure_page(request: Request) -> HTMLResponse:
        return app_index(request)

    @app.get("/research", response_class=HTMLResponse)
    def research_page(request: Request) -> HTMLResponse:
        return app_index(request)

    @app.get("/research/{project_id:path}", response_class=HTMLResponse)
    def research_project_page(request: Request, project_id: str) -> HTMLResponse:
        return app_index(request)

    @app.get("/idea-scout", response_class=HTMLResponse)
    def idea_scout_page(request: Request) -> HTMLResponse:
        return app_index(request)

    @app.get("/idea-scout/{library_id:path}", response_class=HTMLResponse)
    def idea_scout_library_page(request: Request, library_id: str) -> HTMLResponse:
        return app_index(request)

    @app.get("/video-notes", response_class=HTMLResponse)
    def video_notes_page(request: Request) -> HTMLResponse:
        return app_index(request)

    @app.get("/sessions/{key:path}", response_class=HTMLResponse)
    def session_page(request: Request, key: str) -> HTMLResponse:
        return app_index(request)

    @app.get("/pair", response_class=HTMLResponse)
    def pair_page(request: Request) -> HTMLResponse:
        if not _request_has_pairing_access(app, request):
            return HTMLResponse(
                "<!doctype html><html><head><title>CliDeck Mobile Pairing</title></head>"
                "<body><h1>CliDeck Mobile Pairing</h1><p>Open this page from the computer running CliDeck, or authenticate first.</p></body></html>",
                status_code=401,
            )
        response = HTMLResponse(
            """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>CliDeck Mobile Pairing</title>
  <style>
    :root { color-scheme: light dark; font-family: Inter, Segoe UI, sans-serif; }
    body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: #111827; color: #f9fafb; }
    main { width: min(760px, calc(100vw - 32px)); display: grid; gap: 18px; }
    .panel { border: 1px solid #374151; background: #1f2937; border-radius: 8px; padding: 20px; }
    h1 { margin: 0; font-size: clamp(28px, 7vw, 46px); letter-spacing: 0; }
    p { margin: 0; color: #d1d5db; line-height: 1.5; }
    dl { display: grid; grid-template-columns: max-content 1fr; gap: 10px 14px; margin: 0; }
    dt { color: #9ca3af; }
    dd { margin: 0; overflow-wrap: anywhere; }
    img { width: min(320px, 90vw); background: white; padding: 12px; border-radius: 8px; }
    code { overflow-wrap: anywhere; }
    .error { color: #fecaca; }
  </style>
</head>
<body>
  <main>
    <section>
      <h1>CliDeck Mobile Pairing</h1>
      <p>Scan this QR code from the CliDeck Android app. Anyone with this token can control CliDeck on this LAN.</p>
    </section>
    <section class="panel">
      <div id="qr-code"></div>
      <dl>
        <dt>Computer</dt><dd id="pair-name">-</dd>
        <dt>LAN host</dt><dd><code id="pair-host">-</code></dd>
        <dt>Port</dt><dd><code id="pair-port">-</code></dd>
        <dt>Token</dt><dd><code id="pair-token">-</code></dd>
      </dl>
      <p id="pair-error" class="error"></p>
    </section>
  </main>
  <script>
    async function loadPairing() {
      const response = await fetch("./api/mobile/pairing", { headers: { "Accept": "application/json" } });
      if (!response.ok) {
        let detail = "";
        try {
          const payload = await response.json();
          detail = typeof payload.detail === "string" ? payload.detail : "";
        } catch (error) {
          detail = "";
        }
        throw new Error(detail ? `Pairing failed: ${response.status} ${detail}` : `Pairing failed: ${response.status}`);
      }
      return response.json();
    }
    loadPairing().then((data) => {
      document.getElementById("qr-code").innerHTML = `<img alt="CliDeck pairing QR code" src="${data.qr_svg}">`;
      document.getElementById("pair-name").textContent = data.name || "CliDeck";
      document.getElementById("pair-host").textContent = data.host;
      document.getElementById("pair-port").textContent = data.port;
      document.getElementById("pair-token").textContent = data.token_preview || "";
    }).catch((error) => {
      document.getElementById("pair-error").textContent = error.message;
    });
  </script>
</body>
</html>"""
        )
        if not is_loopback_host(request.client.host if request.client else None):
            _set_pairing_cookie(app, request, response)
        return response

    @app.get("/api/snapshot")
    def api_snapshot(refresh: bool = False) -> dict:
        hosts = refresh_snapshots(app) if refresh else _snapshots(app, collect_if_empty=True)
        return {
            "hosts": [_host_snapshot_dict(host) for host in hosts],
            "counts": _counts(hosts),
            "last_refresh_ms": _state(app).last_refresh_ms,
        }

    @app.get("/api/hosts")
    def api_hosts() -> dict:
        return {"hosts": [_host_metadata(host) for host in load_hosts()]}

    @app.get("/api/vscode-hosts")
    def api_vscode_hosts() -> dict:
        configured = {host.ssh for host in load_hosts() if host.ssh}
        candidates = []
        for row in discover_ssh_hosts():
            candidate = dict(row)
            candidate["configured"] = candidate.get("ssh") in configured
            candidates.append(candidate)
        return {"hosts": candidates}

    @app.get("/api/settings")
    def api_settings() -> dict:
        return {"desktop_notifications_enabled": _load_desktop_notifications_enabled()}

    @app.get("/api/video-notes/status")
    def api_video_notes_status() -> dict:
        return {"module": app.state.bilinote.status()}

    @app.post("/api/video-notes/start")
    def api_start_video_notes() -> dict:
        try:
            return {"module": app.state.bilinote.start()}
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/video-learning/generation/start")
    def api_start_video_learning_engine() -> dict:
        try:
            return {"module": app.state.bilinote.start_engine()}
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/video-learning/settings")
    def api_video_learning_settings() -> dict:
        return {"settings": app.state.bilinote_settings.snapshot()}

    @app.put("/api/video-learning/settings/runtime")
    def api_video_learning_update_runtime(payload: dict[str, Any] = Body(default_factory=dict)) -> dict:
        try:
            result = app.state.bilinote_settings.update_runtime(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not result.get("ok"):
            raise HTTPException(status_code=400, detail=str(result.get("reason") or "运行目录无效。"))
        return {"runtime": result}

    @app.post("/api/video-learning/settings/providers")
    def api_video_learning_save_provider(payload: dict[str, Any] = Body(default_factory=dict)) -> dict:
        try:
            return {"provider": app.state.bilinote_settings.save_provider(payload)}
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/video-learning/settings/providers/test")
    def api_video_learning_test_provider(payload: dict[str, Any] = Body(default_factory=dict)) -> dict:
        try:
            return {"test": app.state.bilinote_settings.test_provider(payload)}
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/video-learning/settings/providers/{provider_id}")
    def api_video_learning_delete_provider(provider_id: str) -> dict:
        try:
            return {"provider": app.state.bilinote_settings.delete_provider(provider_id)}
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/video-learning/settings/models")
    def api_video_learning_create_model(payload: dict[str, Any] = Body(default_factory=dict)) -> dict:
        try:
            return {"model": app.state.bilinote_settings.create_model(payload)}
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/video-learning/settings/models/{model_id}")
    def api_video_learning_delete_model(model_id: str) -> dict:
        try:
            return {"model": app.state.bilinote_settings.delete_model(model_id)}
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/video-learning/settings/cookies/{platform}")
    def api_video_learning_get_cookie(platform: str) -> dict:
        try:
            return {"cookie": app.state.bilinote_settings.get_cookie(platform)}
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/video-learning/settings/cookies/{platform}")
    def api_video_learning_set_cookie(platform: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict:
        try:
            return {"cookie": app.state.bilinote_settings.set_cookie(platform, str(payload.get("cookie") or ""))}
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/video-learning/settings/health")
    def api_video_learning_settings_health() -> dict:
        snapshot = app.state.bilinote_settings.snapshot()
        return {"health": snapshot.get("health", {})}

    @app.get("/api/video-learning/generation/options")
    def api_video_learning_generation_options() -> dict:
        try:
            return {"options": app.state.bilinote.generation_options()}
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/video-learning/generation/upload")
    async def api_video_learning_generation_upload(file: UploadFile = File(...)) -> dict:
        try:
            content = await file.read()
            if not content:
                raise RuntimeError("上传的视频文件为空。")
            return {"upload": app.state.bilinote.save_generation_upload(file.filename or "video.mp4", content)}
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            await file.close()

    @app.post("/api/video-learning/generation/tasks")
    def api_video_learning_create_generation_task(payload: dict[str, Any] = Body(default_factory=dict)) -> dict:
        try:
            return {"task": app.state.bilinote.create_generation_task(payload)}
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/video-learning/generation/tasks/{task_id}")
    def api_video_learning_generation_task(task_id: str) -> dict:
        try:
            return {"task": app.state.bilinote.generation_task(task_id)}
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/video-learning/generation/tasks/{task_id}/retry")
    def api_video_learning_retry_generation_task(
        task_id: str,
        payload: dict[str, Any] = Body(default_factory=dict),
    ) -> dict:
        try:
            return {"task": app.state.bilinote.create_generation_task({**payload, "task_id": task_id})}
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/video-learning/library")
    def api_video_learning_library() -> dict:
        return app.state.video_learning.library()

    @app.get("/api/video-learning/sessions/{session_id}")
    def api_video_learning_session(session_id: str, version_id: str = Query("")) -> dict:
        try:
            return {"session": app.state.video_learning.session(session_id, version_id=version_id)}
        except VideoLearningError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/video-learning/sessions/{session_id}/context")
    def api_video_learning_context(
        session_id: str,
        at_seconds: float = Query(0, ge=0),
        version_id: str = Query(""),
    ) -> dict:
        try:
            return {"context": app.state.video_learning.context(session_id, at_seconds, version_id=version_id)}
        except VideoLearningError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/video-learning/sessions/{session_id}/media")
    def api_video_learning_media(session_id: str) -> FileResponse:
        try:
            path, _ = app.state.video_learning.media_path(session_id)
        except VideoLearningError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return FileResponse(path)

    @app.get("/api/video-learning/sessions/{session_id}/frames/{frame_id}")
    def api_video_learning_frame(session_id: str, frame_id: str) -> FileResponse:
        try:
            path = app.state.video_learning.frame_path(session_id, frame_id)
        except VideoLearningError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return FileResponse(path, media_type="image/jpeg")

    @app.post("/api/video-learning/sessions/{session_id}/chat")
    def api_video_learning_chat(session_id: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict:
        try:
            return app.state.video_learning.ask(
                session_id,
                at_seconds=float(payload.get("at_seconds") or 0),
                question=str(payload.get("question") or ""),
                include_frame=bool(payload.get("include_frame", True)),
                provider_id=str(payload.get("provider_id") or ""),
                model_name=str(payload.get("model_name") or ""),
                version_id=str(payload.get("version_id") or ""),
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="时间点格式无效。") from exc
        except VideoLearningError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/video-learning/sessions/{session_id}/revisions/{revision_id}/apply")
    def api_video_learning_apply_revision(session_id: str, revision_id: str) -> dict:
        try:
            return app.state.video_learning.apply_revision(session_id, revision_id)
        except VideoLearningError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/video-learning/sessions/{session_id}/revisions/{revision_id}/dismiss")
    def api_video_learning_dismiss_revision(session_id: str, revision_id: str) -> dict:
        try:
            return app.state.video_learning.dismiss_revision(session_id, revision_id)
        except VideoLearningError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/idea-scout/workspace")
    def api_idea_scout_workspace(
        library_id: str = Query(""),
        q: str = Query(""),
        priority: str = Query(""),
        sort: str = Query("rank_score"),
        topic: str = Query(""),
        limit: int = Query(60, ge=1, le=1000),
    ) -> dict:
        try:
            return app.state.idea_scout.workspace(
                library_id=library_id,
                query=q,
                priority=priority,
                sort=sort,
                topic=topic,
                limit=limit,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/idea-scout/zotero/settings")
    def api_idea_scout_zotero_settings() -> dict:
        return {"settings": app.state.idea_scout.zotero_settings()}

    @app.post("/api/idea-scout/zotero/settings")
    def api_save_idea_scout_zotero_settings(payload: dict[str, Any] = Body(...)) -> dict:
        try:
            return {"settings": app.state.idea_scout.configure_zotero(payload)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.delete("/api/idea-scout/zotero/settings")
    def api_clear_idea_scout_zotero_settings() -> dict:
        try:
            return {"settings": app.state.idea_scout.clear_zotero_settings()}
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/idea-scout/zotero/local-pdf")
    def api_idea_scout_zotero_local_pdf_status() -> dict:
        return {"bridge": app.state.idea_scout.zotero_pdf_bridge_status()}

    @app.post("/api/idea-scout/zotero/local-pdf/settings")
    def api_configure_idea_scout_zotero_local_pdf(payload: dict[str, Any] = Body(...)) -> dict:
        try:
            return {"bridge": app.state.idea_scout.configure_zotero_pdf_bridge(payload)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/idea-scout/zotero/local-pdf/install")
    def api_install_idea_scout_zotero_local_pdf() -> dict:
        try:
            return {"bridge": app.state.idea_scout.install_zotero_pdf_bridge()}
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/idea-scout/zotero/local-pdf/plugin.xpi")
    def api_download_idea_scout_zotero_local_pdf_plugin() -> FileResponse:
        try:
            package = app.state.idea_scout.zotero_pdf_bridge_plugin_package()
        except RuntimeError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return FileResponse(
            package,
            media_type="application/x-xpinstall",
            filename="clideck-local-pdf-bridge.xpi",
        )

    @app.post("/api/idea-scout/jobs")
    def api_start_idea_scout_job(payload: dict[str, Any] = Body(...)) -> dict:
        try:
            return {"job": app.state.idea_scout.start_job(payload)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/idea-scout/jobs/{job_id}")
    def api_idea_scout_job(job_id: str) -> dict:
        try:
            return {"job": app.state.idea_scout.job(job_id)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="IdeaScout job not found") from exc

    @app.get("/api/idea-scout/libraries/{library_id}/articles/{article_id}")
    def api_idea_scout_article(library_id: str, article_id: int) -> dict:
        try:
            return {"paper": app.state.idea_scout.article(library_id, article_id)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="IdeaScout paper not found") from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/idea-scout/libraries/{library_id}/articles/{article_id}/knowledge.md")
    def api_export_idea_scout_article_knowledge(library_id: str, article_id: int) -> Response:
        try:
            exported = app.state.idea_scout.article_knowledge_export(library_id, article_id, "markdown")
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="IdeaScout paper not found") from exc
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return Response(
            content=exported.content,
            media_type=exported.media_type,
            headers={"Content-Disposition": f'attachment; filename="{exported.filename}"'},
        )

    @app.post("/api/idea-scout/libraries/{library_id}/articles/{article_id}/analysis")
    def api_analyze_idea_scout_article(
        library_id: str,
        article_id: int,
        force: bool = Query(False),
    ) -> dict:
        try:
            return {"job": app.state.idea_scout.analyze(library_id, article_id, force=force)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="IdeaScout paper not found") from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/idea-scout/libraries/{library_id}/topic-map")
    def api_idea_scout_topic_map(library_id: str, force: bool = Query(False)) -> dict:
        try:
            return app.state.idea_scout.topic_map(library_id, force=force)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="IdeaScout library not found") from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/idea-scout/libraries/{library_id}/citation-map")
    def api_idea_scout_citation_map(library_id: str, force: bool = Query(False)) -> dict:
        try:
            return app.state.idea_scout.citation_map(library_id, force=force)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="IdeaScout library not found") from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/idea-scout/libraries/{library_id}/export.json")
    def api_export_idea_scout_library(library_id: str) -> JSONResponse:
        try:
            payload = app.state.idea_scout.export_library(library_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="IdeaScout library not found") from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return JSONResponse(
            payload,
            headers={"Content-Disposition": f'attachment; filename="{library_id}.json"'},
        )

    @app.get("/api/idea-scout/libraries/{library_id}/knowledge/export.zip")
    def api_export_idea_scout_knowledge_bundle(library_id: str) -> Response:
        return _idea_scout_knowledge_response(app, library_id, "bundle")

    @app.get("/api/idea-scout/libraries/{library_id}/knowledge/zotero.bib")
    def api_export_idea_scout_zotero_bibtex(library_id: str) -> Response:
        return _idea_scout_knowledge_response(app, library_id, "bibtex")

    @app.get("/api/idea-scout/libraries/{library_id}/knowledge/zotero-missing.bib")
    def api_export_idea_scout_zotero_missing_bibtex(library_id: str) -> Response:
        try:
            exported = app.state.idea_scout.zotero_missing_export(library_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="IdeaScout library not found") from exc
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return Response(
            content=exported.content,
            media_type=exported.media_type,
            headers={"Content-Disposition": f'attachment; filename="{exported.filename}"'},
        )

    @app.post("/api/idea-scout/libraries/{library_id}/knowledge/zotero-sync")
    def api_sync_idea_scout_zotero_collection(
        library_id: str,
        payload: dict[str, Any] = Body(...),
    ) -> dict:
        try:
            report = app.state.idea_scout.sync_zotero_collection(
                library_id,
                collection_name=str(payload.get("collection_name") or ""),
                dry_run=payload.get("confirm") is not True,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="IdeaScout library not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"sync": report}

    @app.post("/api/idea-scout/libraries/{library_id}/knowledge/zotero-local-pdf")
    def api_sync_idea_scout_zotero_local_pdfs(
        library_id: str,
        payload: dict[str, Any] = Body(...),
    ) -> dict:
        try:
            report = app.state.idea_scout.sync_zotero_local_pdfs(
                library_id,
                dry_run=payload.get("confirm") is not True,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="IdeaScout library not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"sync": report}

    @app.post("/api/idea-scout/libraries/{library_id}/knowledge/codex-pdf-recovery")
    def api_start_idea_scout_codex_pdf_recovery(
        library_id: str,
        payload: dict[str, Any] = Body(...),
    ) -> dict:
        confirmed = payload.get("confirm") is True
        try:
            task = app.state.idea_scout.prepare_zotero_pdf_recovery(
                library_id,
                dry_run=not confirmed,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="IdeaScout library not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

        public_task = {key: value for key, value in task.items() if key != "prompt"}
        public_task["launched"] = False
        if not confirmed or int(task.get("recovery_count") or 0) <= 0:
            return {"task": public_task}

        working_directory = str(task.get("working_directory") or "").strip()
        prompt = str(task.get("prompt") or "").strip()
        if not working_directory or not prompt:
            raise HTTPException(status_code=502, detail="Codex PDF recovery task is incomplete")

        result, error = _start_local_codex_exec_task(
            prompt,
            cwd=working_directory,
            process_registry=_state(app).local_codex_processes,
        )
        if error or result is None:
            raise HTTPException(status_code=502, detail=error or "Unable to start Codex PDF recovery")

        _state(app).snapshots = []
        _state(app).last_refresh_ms = None
        public_task.update(
            {
                "launched": True,
                "thread_id": result.thread_id,
                "turn_id": result.turn_id,
                "session_key": build_session_key("local", "codex", session_id=result.thread_id),
            }
        )
        return {"task": public_task}

    @app.get("/api/idea-scout/libraries/{library_id}/knowledge/references.csl.json")
    def api_export_idea_scout_csl_json(library_id: str) -> Response:
        return _idea_scout_knowledge_response(app, library_id, "csl-json")

    @app.get("/api/mobile/ping")
    def api_mobile_ping() -> dict:
        settings = _mobile_settings(app)
        return {
            "ok": True,
            "app": "CliDeck",
            "server_name": settings.server_name,
            "mobile_auth": "token" if settings.token else "unsafe-disabled",
            "host": settings.host,
            "port": settings.port,
        }

    @app.get("/api/mobile/config")
    def api_mobile_config() -> dict:
        settings = _mobile_settings(app)
        return {
            "app": "CliDeck",
            "server_name": settings.server_name,
            "features": {
                "manual_pairing": True,
                "qr_pairing": True,
                "snapshot": True,
                "timeline": True,
                "local_codex_prompt": True,
                "local_tmux_input": True,
                "remote_screen_input": True,
                "approvals": True,
            },
        }

    @app.get("/api/mobile/pairing")
    def api_mobile_pairing(request: Request) -> dict:
        if not (_request_has_pairing_access(app, request) or _request_has_pairing_cookie_access(app, request)):
            status_code = 401 if request.headers.get("authorization") is None else 403
            detail = "mobile token required" if status_code == 401 else "invalid mobile token"
            raise HTTPException(status_code=status_code, detail=detail)
        settings = _mobile_settings(app)
        try:
            payload = build_pairing_payload(settings)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {**payload, "qr_svg": qr_svg_data_uri(str(payload["uri"]))}

    @app.post("/api/settings")
    def api_save_settings(payload: dict[str, Any] = Body(...)) -> dict:
        enabled = payload.get("desktop_notifications_enabled")
        if not isinstance(enabled, bool):
            raise HTTPException(status_code=400, detail="desktop_notifications_enabled must be a boolean")
        _save_desktop_notifications_enabled(enabled)
        return {"desktop_notifications_enabled": enabled}

    @app.post("/api/notifications/test")
    def api_test_notification() -> dict:
        _show_desktop_notification("CliDeck test", "Desktop notifications are working.")
        return {"sent": True}

    @app.post("/api/hosts")
    def api_save_host(payload: dict[str, Any] = Body(...)) -> dict:
        host = _host_from_payload(payload)
        host = _preserve_existing_password(host)
        hosts = save_host(host)
        _state(app).snapshots = []
        _state(app).last_refresh_ms = None
        return {
            "host": _host_metadata(host),
            "hosts": [_host_metadata(row) for row in hosts],
        }

    @app.delete("/api/hosts/{host_id}")
    def api_delete_host(host_id: str) -> dict:
        try:
            hosts = delete_host(host_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _state(app).snapshots = []
        _state(app).last_refresh_ms = None
        return {"hosts": [_host_metadata(row) for row in hosts]}

    @app.post("/api/hosts/{host_id}/screen-session")
    def api_start_screen_session(host_id: str, payload: dict[str, Any] = Body(...)) -> dict:
        host_config = _host_config_by_id(host_id)
        if host_config is None:
            raise HTTPException(status_code=404, detail="host not found")
        if not host_config.enable_actions:
            raise HTTPException(status_code=403, detail="session actions are disabled for this host")
        if host_config.type != "ssh" or not host_config.ssh:
            raise HTTPException(status_code=409, detail="screen sessions can only be created on SSH hosts")
        cwd = _payload_optional_text(payload, "cwd") or "~"
        screen_name = _payload_optional_text(payload, "screen_name")
        result, error = start_ssh_screen_session(
            host_config.ssh,
            cwd=cwd,
            screen_name=screen_name,
            command="codex",
            password=host_config.password,
            timeout_seconds=host_config.command_timeout_seconds,
        )
        if error:
            raise HTTPException(status_code=502, detail=error)
        _state(app).snapshots = []
        _state(app).last_refresh_ms = None
        return {"started": True, "host": _host_metadata(host_config), "screen": result}

    @app.get("/api/research/servers")
    def api_research_servers() -> dict:
        return {"servers": [row.to_public_dict() for row in load_research_servers(_research_servers_path(app))]}

    @app.post("/api/research/servers")
    def api_save_research_server(payload: dict[str, Any] = Body(...)) -> dict:
        existing = _research_server_by_id(app, str(payload.get("id", "")))
        try:
            research_server = research_server_from_payload(payload, existing=existing)
            servers = save_research_server(research_server, _research_servers_path(app))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"server": research_server.to_public_dict(), "servers": [row.to_public_dict() for row in servers]}

    @app.delete("/api/research/servers/{server_id}")
    def api_delete_research_server(server_id: str) -> dict:
        servers = delete_research_server(server_id, _research_servers_path(app))
        return {"servers": [row.to_public_dict() for row in servers]}

    @app.post("/api/research/servers/import-host")
    def api_import_research_server(payload: dict[str, Any] = Body(...)) -> dict:
        host_id = _payload_text(payload, "host_id")
        host = _host_config_by_id(host_id)
        if host is None:
            raise HTTPException(status_code=404, detail="host not found")
        try:
            research_server = import_research_server_from_host(host, payload)
            servers = save_research_server(research_server, _research_servers_path(app))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"server": research_server.to_public_dict(), "servers": [row.to_public_dict() for row in servers]}

    @app.post("/api/research/servers/probe")
    @_serialize_research_manager_project_request
    def api_probe_research_servers(payload: dict[str, Any] = Body(default={})) -> dict:
        return _probe_research_servers_payload(app, payload)

    @app.get("/api/research/servers/resources")
    def api_research_server_resources() -> dict:
        return {"snapshots": [snapshot.to_dict() for snapshot in load_resource_snapshots(_research_state_path(app))]}

    @app.get("/api/research/servers/inventories")
    def api_research_server_inventories() -> dict:
        return {"inventories": [row.to_dict() for row in load_server_inventories(_research_state_path(app))]}

    @app.post("/api/research/servers/{server_id}/inventory")
    @_serialize_research_manager_project_request
    def api_discover_research_server_inventory(
        server_id: str,
        payload: dict[str, Any] = Body(default={}),
    ) -> dict:
        research_server = _research_server_by_id(app, server_id)
        if research_server is None:
            raise HTTPException(status_code=404, detail="research server not found")
        requested_roots = payload.get("roots")
        roots = [research_server.remote_cwd, *DEFAULT_RESEARCH_INVENTORY_ROOTS]
        if isinstance(requested_roots, list):
            roots = [research_server.remote_cwd, *[str(item).strip() for item in requested_roots if str(item).strip()]]
        roots = list(dict.fromkeys(roots))
        discovered, error = discover_ssh_research_inventory(
            research_server.ssh,
            roots,
            password=research_server.password,
            timeout_seconds=research_server.command_timeout_seconds,
        )
        row = dict(discovered)
        row.update(
            {
                "server_id": research_server.id,
                "server_label": research_server.label,
                "roots": row.get("roots") if isinstance(row.get("roots"), list) else roots,
                "probe_status": "failed" if error else row.get("probe_status", "ok"),
                "observed_at": now_iso(),
                "error": error or row.get("error"),
            }
        )
        inventory = save_server_inventory(ServerInventorySnapshot.from_dict(row), _research_state_path(app))
        project_id = _payload_optional_text(payload, "project_id")
        if project_id:
            project = _research_project_by_id(app, project_id)
            if project is not None:
                append_project_event(
                    ProjectEvent(
                        id=project_event_id(),
                        project_id=project.id,
                        run_id=project.active_run_id,
                        type="server_inventory",
                        source="inventory",
                        subject_id=research_server.id,
                        payload={
                            "probe_status": inventory.probe_status,
                            "code_candidates": len(inventory.code_candidates),
                            "dataset_candidates": len(inventory.dataset_candidates),
                            "environments": len(inventory.environments),
                        },
                    ),
                    _research_state_path(app),
                )
        return {"inventory": inventory.to_dict()}

    @app.get("/api/research/manager/models")
    def api_research_manager_models() -> dict:
        try:
            models = _codex_app_server(app).list_models()
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"models": _research_manager_models_payload(models)}

    @app.get("/api/research/projects")
    def api_research_projects() -> dict:
        workspaces = {row.project_id: row for row in load_local_workspaces(_research_state_path(app))}
        return {
            "projects": [
                {
                    **project.to_dict(),
                    "workspace": workspaces[project.id].to_dict() if project.id in workspaces else None,
                }
                for project in load_research_projects(_research_state_path(app))
            ]
        }

    @app.post("/api/research/projects")
    def api_create_research_project(payload: dict[str, Any] = Body(...)) -> dict:
        local_root_text = _payload_optional_text(payload, "local_root")
        if not local_root_text:
            raise HTTPException(status_code=400, detail="local_root is required")
        local_root = Path(local_root_text).expanduser().resolve()
        if not local_root.exists():
            raise HTTPException(status_code=400, detail=f"local_root does not exist: {local_root}")
        if not local_root.is_dir():
            raise HTTPException(status_code=400, detail=f"local_root is not a directory: {local_root}")
        root_key = os.path.normcase(str(local_root))
        projects = load_research_projects(_research_state_path(app))
        for workspace in load_local_workspaces(_research_state_path(app)):
            if os.path.normcase(str(Path(workspace.local_root).expanduser().resolve())) != root_key:
                continue
            project = next((row for row in projects if row.id == workspace.project_id), None)
            if project is not None:
                return {"project": project.to_dict(), "workspace": workspace.to_dict(), "created": False}
        title = _payload_optional_text(payload, "title") or local_root.name or "Research project"
        requested_id = _payload_optional_text(payload, "id")
        digest = hashlib.sha256(root_key.encode("utf-8")).hexdigest()[:8]
        project_id = requested_id or f"{slugify(title, 'research')}-{digest}"
        existing = next((row for row in projects if row.id == project_id), None)
        if existing is not None:
            raise HTTPException(status_code=409, detail="research project id already exists for another workspace")
        workspace = save_local_workspace(
            inspect_workspace_path(project_id, str(local_root)),
            _research_state_path(app),
        )
        project = save_research_project(
            ResearchProject(
                id=project_id,
                title=title,
                local_workspace_id=workspace.id,
                orchestration_mode="auto_safe",
            ),
            _research_state_path(app),
        )
        return {"project": project.to_dict(), "workspace": workspace.to_dict(), "created": True}

    @app.get("/api/research/projects/{project_id}/bindings")
    def api_research_project_bindings(project_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        return _project_resource_binding_payload(app, project)

    @app.post("/api/research/projects/{project_id}/bindings/recompute")
    @_serialize_research_manager_project_request
    def api_recompute_research_project_bindings(
        project_id: str,
        payload: dict[str, Any] = Body(default={}),
    ) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        requested_ids = payload.get("server_ids")
        server_ids = (
            [str(item).strip() for item in requested_ids if str(item).strip()]
            if isinstance(requested_ids, list)
            else None
        )
        idempotency_key = _payload_optional_text(payload, "idempotency_key")
        if idempotency_key:
            for event in reversed(load_project_events(project.id, _research_state_path(app))):
                if event.type != "resource_binding_recomputed" or event.payload.get("idempotency_key") != idempotency_key:
                    continue
                result = event.payload.get("result")
                if isinstance(result, dict):
                    return result
        result = _recompute_project_resource_bindings(app, project, server_ids)
        append_project_event(
            ProjectEvent(
                id=project_event_id(),
                project_id=project.id,
                run_id=project.active_run_id,
                type="resource_binding_recomputed",
                source="resource_binding",
                payload={"idempotency_key": idempotency_key, "result": result},
            ),
            _research_state_path(app),
        )
        return result

    @app.get("/api/research/projects/{project_id}")
    def api_research_project_detail(project_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        if project.active_run_id:
            return _research_project_action_payload(app, project, [])
        workspace = _local_workspace_for_project(app, project)
        return {
            "project": project.to_dict(),
            "run": None,
            "messages": [],
            "preview": None,
            "intent": project.intent.to_dict(),
            "events": [],
            "patch": None,
            "shards": [],
            "resource_snapshots": [],
            "dispatch_decisions": [],
            "workspace": workspace.to_dict() if workspace else None,
            "code_snapshot": None,
            "code_snapshots": [],
            "dataset_plans": [],
            "readiness": [],
            "memory": None,
            "next_actions": [],
            "actions": [],
            "pending_actions": [],
            "action_results": [],
        }

    @app.get("/api/research/overnight/defaults")
    def api_research_overnight_defaults() -> dict:
        return {"policy": load_overnight_policy(_research_state_path(app)).to_dict()}

    @app.post("/api/research/overnight/defaults")
    def api_save_research_overnight_defaults(payload: dict[str, Any] = Body(...)) -> dict:
        try:
            policy = save_overnight_policy(OvernightPolicy.from_dict(payload), _research_state_path(app))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"policy": policy.to_dict()}

    @app.get("/api/research/projects/{project_id}/overnight")
    def api_research_project_overnight(project_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        session = _latest_overnight_session(app, project_id)
        return {
            "project": project.to_dict(),
            "policy": load_overnight_policy(_research_state_path(app)).to_dict(),
            "session": session.to_dict() if session else None,
        }

    @app.post("/api/research/projects/{project_id}/overnight/start")
    @_serialize_research_manager_project_request
    def api_start_research_project_overnight(project_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        if not project.active_run_id:
            raise HTTPException(status_code=409, detail="start the project conversation before overnight mode")
        active = _latest_overnight_session(app, project_id)
        if active is not None and active.status in {"running", "paused"}:
            raise HTTPException(status_code=409, detail="an overnight session is already active")
        try:
            base = load_overnight_policy(_research_state_path(app)).to_dict()
            requested = payload.get("policy") if isinstance(payload.get("policy"), dict) else payload
            policy = OvernightPolicy.from_dict({**base, **requested})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        run = _research_run_or_404(app, project.active_run_id)
        save_research_run(replace(run, permission_profile="full_auto_within_budget"), _research_state_path(app))
        project = save_research_project(replace(project, orchestration_mode="budgeted_auto"), _research_state_path(app))
        session = save_overnight_session(
            OvernightSession(
                id=_overnight_session_id(project.id),
                project_id=project.id,
                status="running",
                policy=policy,
                started_at=now_iso(),
                ends_at=_iso_after_hours(policy.duration_hours),
            ),
            _research_state_path(app),
        )
        append_project_event(
            ProjectEvent(
                id=project_event_id(),
                project_id=project.id,
                run_id=project.active_run_id,
                type="overnight_started",
                source="overnight_worker",
                subject_id=session.id,
                payload={"policy": policy.to_dict(), "ends_at": session.ends_at},
            ),
            _research_state_path(app),
        )
        return {"project": project.to_dict(), "session": session.to_dict()}

    @app.post("/api/research/projects/{project_id}/overnight/stop")
    @_serialize_research_manager_project_request
    def api_stop_research_project_overnight(project_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        session = _latest_overnight_session(app, project_id)
        if session is None:
            raise HTTPException(status_code=404, detail="overnight session not found")
        stopped = save_overnight_session(
            replace(session, status="stopped", stop_reason="stopped_by_user"),
            _research_state_path(app),
        )
        append_project_event(
            ProjectEvent(
                id=project_event_id(),
                project_id=project.id,
                run_id=project.active_run_id,
                type="overnight_stopped",
                source="overnight_worker",
                subject_id=stopped.id,
                payload={"reason": stopped.stop_reason, "iteration": stopped.iteration},
            ),
            _research_state_path(app),
        )
        return {"project": project.to_dict(), "session": stopped.to_dict()}

    @app.post("/api/research/projects/{project_id}/overnight/pause")
    @_serialize_research_manager_project_request
    def api_pause_research_project_overnight(project_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        session = _latest_overnight_session(app, project_id)
        if session is None or session.status != "running":
            raise HTTPException(status_code=409, detail="overnight session is not running")
        paused = save_overnight_session(
            replace(session, status="paused", stop_reason="paused_by_user"),
            _research_state_path(app),
        )
        return {"project": project.to_dict(), "session": paused.to_dict()}

    @app.post("/api/research/projects/{project_id}/overnight/resume")
    @_serialize_research_manager_project_request
    def api_resume_research_project_overnight(project_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        session = _latest_overnight_session(app, project_id)
        if session is None or session.status != "paused":
            raise HTTPException(status_code=409, detail="overnight session is not paused")
        ends_at = session.ends_at
        if _iso_epoch(ends_at) <= time.time():
            ends_at = _iso_after_hours(session.policy.duration_hours)
        resumed = save_overnight_session(
            replace(session, status="running", stop_reason=None, ends_at=ends_at, last_tick_at=None),
            _research_state_path(app),
        )
        return {"project": project.to_dict(), "session": resumed.to_dict()}

    @app.get("/api/research/runs")
    def api_research_runs() -> dict:
        return {"runs": [run.to_dict() for run in load_research_runs(_research_state_path(app))]}

    @app.post("/api/research/runs")
    def api_create_research_run(payload: dict[str, Any] = Body(...)) -> dict:
        try:
            run = research_run_from_payload(payload)
            saved = save_research_run(run, _research_state_path(app))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "run": saved.to_dict(),
            "messages": load_research_messages(saved.id, _research_runs_dir(app)),
            "shards": [],
        }

    @app.get("/api/research/runs/{run_id}")
    def api_research_run_detail(run_id: str) -> dict:
        run = _research_run_or_404(app, run_id)
        return {
            "run": run.to_dict(),
            "messages": load_research_messages(run.id, _research_runs_dir(app)),
            "shards": [shard.to_dict() for shard in load_research_shards(run.id, _research_state_path(app))],
        }

    @app.post("/api/research/runs/{run_id}/chat")
    @_serialize_research_manager_project_request(
        project_id_resolver=lambda arguments: _research_project_request_id_for_run(app, arguments.get("run_id"))
    )
    def api_research_chat(run_id: str, payload: dict[str, Any] = Body(...)) -> dict:
        run = _research_run_or_404(app, run_id)
        text = _screen_input_text(payload)
        try:
            append_research_message(run.id, "user", text, _research_runs_dir(app))
            preview = build_research_plan_preview(run, load_research_servers(_research_servers_path(app)), _aris_inventory())
            append_research_message(
                run.id,
                "assistant",
                f"Drafted {len(preview['shards'])} Research Terminal shards. Review the plan preview before dispatch.",
                _research_runs_dir(app),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "run": run.to_dict(),
            "messages": load_research_messages(run.id, _research_runs_dir(app)),
            "preview": preview,
        }

    @app.get("/api/research/projects/{project_id}/workspace")
    def api_research_project_workspace(project_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            project = load_or_create_research_project(
                project_id,
                "Current workspace research",
                None,
                _research_state_path(app),
            )
        return _project_workspace_payload(app, project)

    @app.post("/api/research/projects/{project_id}/workspace")
    @_serialize_research_manager_project_request
    def api_save_research_project_workspace(project_id: str, payload: dict[str, Any] = Body(...)) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            project = load_or_create_research_project(
                project_id,
                _payload_optional_text(payload, "title") or "Current workspace research",
                None,
                _research_state_path(app),
            )
        local_root = _payload_optional_text(payload, "local_root")
        if not local_root:
            raise HTTPException(status_code=400, detail="local_root is required")
        workspace = save_local_workspace(
            LocalWorkspace(
                id=workspace_id(project.id),
                project_id=project.id,
                local_root=local_root,
            ),
            _research_state_path(app),
        )
        saved_project = save_research_project(
            replace(project, local_workspace_id=workspace.id, active_code_snapshot_id=None),
            _research_state_path(app),
        )
        append_project_event(
            ProjectEvent(
                id=project_event_id(),
                project_id=saved_project.id,
                run_id=saved_project.active_run_id,
                type="workspace_bound",
                source="workspace",
                payload={"workspace_id": workspace.id},
            ),
            _research_state_path(app),
        )
        return _project_workspace_payload(app, saved_project)

    @app.post("/api/research/projects/{project_id}/workspace/inspect")
    @_serialize_research_manager_project_request
    def api_inspect_research_project_workspace(
        project_id: str,
        payload: dict[str, Any] = Body(default={}),
    ) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            project = load_or_create_research_project(
                project_id,
                "Current workspace research",
                None,
                _research_state_path(app),
            )
        local_root = _payload_optional_text(payload, "local_root")
        workspace = _local_workspace_for_project(app, project)
        if local_root is None and workspace is not None:
            local_root = workspace.local_root
        if not local_root:
            raise HTTPException(status_code=400, detail="local_root is required")
        inspected = save_local_workspace(
            inspect_workspace_path(project.id, local_root),
            _research_state_path(app),
        )
        saved_project = save_research_project(
            replace(project, local_workspace_id=inspected.id),
            _research_state_path(app),
        )
        append_project_event(
            ProjectEvent(
                id=project_event_id(),
                project_id=saved_project.id,
                run_id=saved_project.active_run_id,
                type="workspace_inspected",
                source="workspace",
                payload={
                    "workspace_id": inspected.id,
                    "git_remote": inspected.git_remote,
                    "git_branch": inspected.git_branch,
                    "git_commit": inspected.git_commit,
                    "dirty": inspected.dirty,
                    "inspection_ok": inspected.inspection_error is None,
                },
            ),
            _research_state_path(app),
        )
        return _project_workspace_payload(app, saved_project)

    @app.post("/api/research/projects/{project_id}/code-snapshots")
    @_serialize_research_manager_project_request
    def api_create_research_code_snapshot(project_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        workspace = _local_workspace_for_project(app, project)
        if workspace is None:
            raise HTTPException(status_code=409, detail="research project has no local workspace")
        try:
            sync_policy = _payload_optional_text(payload, "sync_policy") or "git_only"
            if sync_policy not in SYNC_POLICIES:
                raise ValueError(f"sync_policy must be one of {', '.join(sorted(SYNC_POLICIES))}")
            event_id = project_event_id()
            runs_dir = _research_runs_dir(app)
            inspected = inspect_workspace_path(project.id, workspace.local_root)
            inspected = save_local_workspace(replace(inspected, id=workspace.id), _research_state_path(app))
            git_ready = bool(inspected.git_remote and inspected.git_commit and inspected.inspection_error is None)
            patches_dir = runs_dir / code_snapshot_patch_relative_dir(project.id) if runs_dir is not None else None
            managed_dir = runs_dir / code_snapshot_managed_relative_dir(project.id) if runs_dir is not None else None
            if not git_ready and managed_dir is None:
                raise ValueError("managed code snapshots require a research runs directory")
            created_snapshot = (
                create_code_snapshot(
                    project.id,
                    inspected,
                    sync_policy=sync_policy,
                    patches_dir=patches_dir,
                    created_by_event_id=event_id,
                )
                if git_ready
                else create_managed_code_snapshot(
                    project.id,
                    inspected,
                    snapshots_dir=managed_dir,
                    created_by_event_id=event_id,
                )
            )
            snapshot = save_code_snapshot(
                created_snapshot,
                _research_state_path(app),
            )
            append_project_event(
                ProjectEvent(
                    id=event_id,
                    project_id=project.id,
                    run_id=project.active_run_id,
                    type="code_snapshot_created",
                    source="workspace",
                    subject_id=snapshot.id,
                    payload={
                        "workspace_id": snapshot.workspace_id,
                        "code_snapshot_id": snapshot.id,
                        "sync_policy": snapshot.sync_policy,
                    },
                ),
                _research_state_path(app),
            )
            saved_project = save_research_project(
                replace(project, active_code_snapshot_id=snapshot.id),
                _research_state_path(app),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _project_workspace_payload(app, saved_project)

    @app.get("/api/research/projects/{project_id}/datasets")
    def api_research_project_datasets(project_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            project = load_or_create_research_project(
                project_id,
                "Current workspace research",
                None,
                _research_state_path(app),
            )
        return _project_dataset_payload(app, project)

    @app.post("/api/research/projects/{project_id}/datasets")
    @_serialize_research_manager_project_request
    def api_save_research_project_dataset(project_id: str, payload: dict[str, Any] = Body(...)) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            project = load_or_create_research_project(
                project_id,
                _payload_optional_text(payload, "title") or "Current workspace research",
                None,
                _research_state_path(app),
            )
        existing = None
        requested_id = _payload_optional_text(payload, "id")
        if requested_id:
            existing = next(
                (plan for plan in load_dataset_plans(project.id, _research_state_path(app)) if plan.id == requested_id),
                None,
            )
        try:
            plan = save_dataset_plan(dataset_plan_from_payload(project.id, payload, existing), _research_state_path(app))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        ids = [item for item in project.dataset_plan_ids if item != plan.id]
        ids.append(plan.id)
        saved_project = save_research_project(replace(project, dataset_plan_ids=ids), _research_state_path(app))
        return {**_project_dataset_payload(app, saved_project), "dataset_plan": plan.to_dict()}

    @app.delete("/api/research/projects/{project_id}/datasets/{dataset_id}")
    @_serialize_research_manager_project_request
    def api_delete_research_project_dataset(project_id: str, dataset_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        delete_dataset_plan(project.id, dataset_id, _research_state_path(app))
        updated = _research_project_by_id(app, project.id) or project
        return _project_dataset_payload(app, updated)

    @app.get("/api/research/projects/{project_id}/readiness")
    def api_research_project_readiness(project_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            project = load_or_create_research_project(
                project_id,
                "Current workspace research",
                None,
                _research_state_path(app),
            )
        return _project_readiness_payload(app, project)

    @app.get("/api/research/projects/{project_id}/memory")
    def api_research_project_memory(project_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            project = load_or_create_research_project(
                project_id,
                "Current workspace research",
                None,
                _research_state_path(app),
            )
        return _project_memory_payload(app, project)

    @app.get("/api/research/projects/{project_id}/manager")
    def api_research_project_manager(project_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            project = load_or_create_research_project(
                project_id,
                "Current workspace research",
                None,
                _research_state_path(app),
            )
        project = _ensure_research_manager_thread(app, project)
        return {
            "project": project.to_dict(),
            "manager": _research_manager_payload(app, project),
        }

    @app.post("/api/research/projects/{project_id}/manager/settings")
    @_serialize_research_manager_project_request
    def api_save_research_project_manager_settings(
        project_id: str,
        payload: dict[str, Any] = Body(...),
    ) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        model = project.aris_manager_model
        effort = project.aris_manager_effort
        access_mode = project.aris_manager_access_mode
        approval_policy = project.aris_manager_approval_policy
        if "model" in payload:
            model = (_payload_optional_text(payload, "model") or "").strip() or None
        if "effort" in payload:
            effort = (_payload_optional_text(payload, "effort") or "").strip() or None
        if "access_mode" in payload:
            access_mode = _payload_text(payload, "access_mode")
        if "approval_policy" in payload:
            approval_policy = _payload_text(payload, "approval_policy")
        if model and (len(model) > 128 or any(ord(char) < 32 for char in model)):
            raise HTTPException(status_code=400, detail="model must be at most 128 printable characters")
        if effort and (
            len(effort) > 32
            or not effort.replace("_", "").replace("-", "").isalnum()
        ):
            raise HTTPException(status_code=400, detail="effort must be a short identifier")
        if access_mode not in ARIS_MANAGER_ACCESS_MODES:
            raise HTTPException(
                status_code=400,
                detail=f"access_mode must be one of {', '.join(sorted(ARIS_MANAGER_ACCESS_MODES))}",
            )
        if approval_policy not in ARIS_MANAGER_APPROVAL_POLICIES:
            raise HTTPException(
                status_code=400,
                detail=f"approval_policy must be one of {', '.join(sorted(ARIS_MANAGER_APPROVAL_POLICIES))}",
            )
        if access_mode == "full_access" or approval_policy == "never":
            if payload.get("confirm_privileged") is not True:
                raise HTTPException(
                    status_code=400,
                    detail="confirm_privileged must be true for full_access or never",
                )
        saved_project = save_research_project(
            replace(
                project,
                aris_manager_model=model,
                aris_manager_effort=effort,
                aris_manager_access_mode=access_mode,
                aris_manager_approval_policy=approval_policy,
            ),
            _research_state_path(app),
        )
        append_project_event(
            ProjectEvent(
                id=project_event_id(),
                project_id=saved_project.id,
                run_id=saved_project.active_run_id,
                type="manager_settings_updated",
                source="manager_settings",
                subject_id=saved_project.id,
                payload={"access_mode": access_mode, "approval_policy": approval_policy},
            ),
            _research_state_path(app),
        )
        saved_project = _research_project_by_id(app, saved_project.id) or saved_project
        return {
            "project": saved_project.to_dict(),
            "manager": _research_manager_payload(app, saved_project),
        }

    @app.get("/api/research/projects/{project_id}/manager/approvals")
    def api_research_project_manager_approvals(project_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        project = _ensure_research_manager_thread(app, project)
        approvals = _research_manager_approvals(app, _research_manager_thread_id(project))
        return {
            "project": project.to_dict(),
            "approvals": approvals,
            "manager": _research_manager_payload(app, project, approvals=approvals),
        }

    @app.get("/api/research/projects/{project_id}/manager/timeline")
    def api_research_project_manager_timeline(project_id: str, limit: int = 50) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        project = _ensure_research_manager_thread(app, project)
        timeline = _research_manager_timeline(app, _research_manager_thread_id(project), limit=limit)
        return {
            "project": project.to_dict(),
            "timeline": timeline,
            "manager": _research_manager_payload(app, project, timeline=timeline),
        }

    @app.post("/api/research/projects/{project_id}/manager/reconcile")
    @_serialize_research_manager_project_request
    def api_reconcile_research_project_manager(project_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        project = _ensure_research_manager_thread(app, project)
        run = _project_active_run_or_create_for_reconcile(app, project)
        project = _research_project_by_id(app, project.id) or replace(project, active_run_id=run.id)
        existing_action_ids = {
            action.id for action in load_project_actions(project.id, _research_state_path(app))
        }
        try:
            result = _reconcile_research_manager(app, project, run)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        refreshed_project = _research_project_by_id(app, project.id) or project
        summary_delivered = _deliver_reconciled_manager_summary(app, refreshed_project, run, result)
        resolved_summary = result.get("assistant_summary") or _latest_reconciled_manager_summary(app, refreshed_project)
        manager_payload = _research_manager_payload(app, refreshed_project)
        result_status = result.get("status")
        if result_status == "failed":
            manager_payload = {
                **manager_payload,
                "status": "failed",
                "error": result.get("terminal_error"),
            }
        elif result_status == "pending_reconcile":
            manager_payload = {**manager_payload, "status": "pending_reconcile"}
        elif isinstance(resolved_summary, str) and resolved_summary.strip():
            manager_payload = {**manager_payload, "status": "reconciled"}
        new_actions = [
            action
            for action in load_project_actions(refreshed_project.id, _research_state_path(app), include_terminal=False)
            if action.id not in existing_action_ids
        ]
        action_results = _auto_execute_safe_project_actions(app, refreshed_project, new_actions)
        refreshed_project = _research_project_by_id(app, refreshed_project.id) or refreshed_project
        payload = _research_project_action_payload(app, refreshed_project, action_results)
        patch = result.get("patch")
        payload.update(
            {
                "patch": patch.to_dict() if isinstance(patch, PlanPatch) else None,
                "manager": manager_payload,
                "reconciled": result["reconciled"],
                "skipped": result["skipped"],
                "manager_summary_delivered": summary_delivered,
            }
        )
        return payload

    @app.post("/api/research/projects/{project_id}/manager/approvals/{approval_id}")
    @_serialize_research_manager_project_request
    def api_resolve_research_project_manager_approval(
        project_id: str,
        approval_id: str,
        payload: dict[str, Any] = Body(...),
    ) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        project = _ensure_research_manager_thread(app, project)
        client = _state(app).codex_app_server
        if client is None:
            raise HTTPException(status_code=404, detail="no app-server approval requests are pending")
        decision = _approval_decision(payload)
        content = payload.get("content") if isinstance(payload.get("content"), dict) else None
        thread_id = _research_manager_thread_id(project)
        if not any(row.get("id") == approval_id for row in client.pending_approvals(thread_id)):
            raise HTTPException(status_code=404, detail="approval request is not pending for this project manager")
        try:
            result = client.resolve_approval(approval_id, decision, content=content)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        approvals = _research_manager_approvals(app, thread_id)
        return {
            **result,
            "project": project.to_dict(),
            "approvals": approvals,
            "manager": _research_manager_payload(app, project, approvals=approvals),
        }

    @app.post("/api/research/projects/{project_id}/manager/resume")
    @_serialize_research_manager_project_request
    def api_resume_research_project_manager(project_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        project = _ensure_research_manager_thread(app, project)
        manager = _research_manager_payload(app, project)
        command = _payload_optional_text(manager, "resume_command")
        if not command:
            raise HTTPException(status_code=409, detail="research project manager has no resume command")
        error = _launch_local_resume(command)
        if error:
            raise HTTPException(status_code=502, detail=error)
        return {
            "launched": True,
            "project": project.to_dict(),
            "manager": manager,
            "command": command,
        }

    @app.post("/api/research/projects/{project_id}/manager/interrupt")
    def api_interrupt_research_project_manager(project_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        project = _ensure_research_manager_thread(app, project)
        client = _state(app).codex_app_server
        if client is None or not hasattr(client, "active_turn"):
            raise HTTPException(status_code=409, detail="research project manager has no active turn")
        thread_id = _research_manager_thread_id(project)
        try:
            turn_id = client.active_turn(thread_id)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        if not turn_id:
            raise HTTPException(status_code=409, detail="research project manager has no active turn")
        try:
            result = client.interrupt_turn(thread_id, turn_id)
        except KeyError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {
            "interrupted": True,
            "thread_id": result["thread_id"],
            "turn_id": result["turn_id"],
            "project": project.to_dict(),
            "manager": _research_manager_payload(app, project),
        }

    @app.post("/api/research/projects/{project_id}/monitor")
    @_serialize_research_manager_project_request
    def api_monitor_research_project(project_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        server_id = _payload_optional_text(payload, "server_id")
        result = _monitor_research_project(app, project, server_id)
        refreshed_project = _research_project_by_id(app, project.id) or project
        return _research_project_action_payload(
            app,
            refreshed_project,
            action_results=[{"action": "monitor", "status": "completed", **result}],
        )

    @app.post("/api/research/projects/{project_id}/servers/{server_id}/inspect")
    @_serialize_research_manager_project_request
    def api_inspect_research_project_server(project_id: str, server_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        research_server = _research_server_by_id(app, server_id)
        if research_server is None or not research_server.enabled:
            raise HTTPException(status_code=404, detail="research server not found")
        return _inspect_research_project_server(app, project, research_server)

    @app.post("/api/research/projects/{project_id}/servers/{server_id}/prepare")
    @_serialize_research_manager_project_request
    def api_prepare_research_project_server(project_id: str, server_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        research_server = _research_server_by_id(app, server_id)
        if research_server is None or not research_server.enabled:
            raise HTTPException(status_code=404, detail="research server not found")
        try:
            result = _prepare_research_project_server(app, project, research_server, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result

    @app.post("/api/research/projects/{project_id}/prepare")
    @_serialize_research_manager_project_request
    def api_prepare_research_project(project_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        requested_ids = payload.get("server_ids")
        selected_ids = set(item for item in requested_ids if isinstance(item, str) and item.strip()) if isinstance(requested_ids, list) else None
        servers = [
            research_server
            for research_server in load_research_servers(_research_servers_path(app))
            if research_server.enabled and (selected_ids is None or research_server.id in selected_ids)
        ]
        if selected_ids and len(servers) != len(selected_ids):
            raise HTTPException(status_code=404, detail="one or more research servers were not found")
        results = []
        try:
            for research_server in servers:
                results.append(_prepare_research_project_server(app, project, research_server, payload))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        refreshed_project = _research_project_by_id(app, project.id) or project
        return {**_project_readiness_payload(app, refreshed_project), "results": results}

    @app.post("/api/research/projects/{project_id}/actions/confirm")
    @_serialize_research_manager_project_request
    def api_confirm_research_project_action(project_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        action_row = _research_action_from_payload(app, project, payload)
        if action_row.status != "pending":
            raise HTTPException(status_code=409, detail="research action is not pending")
        if project.active_run_id:
            _update_research_run_permission_from_payload(app, _research_run_or_404(app, project.active_run_id), payload)
        completed, action_result = _execute_research_chat_action(app, project, action_row, payload)
        refreshed_project = _research_project_by_id(app, project.id) or project
        return _research_project_action_payload(
            app,
            refreshed_project,
            action_results=[{"action_id": completed.id, "action": completed.action, "status": completed.status, **action_result}],
        )

    @app.post("/api/research/projects/chat")
    @_serialize_research_manager_project_request
    def api_research_project_chat(payload: dict[str, Any] = Body(...)) -> dict:
        project_id = _payload_optional_text(payload, "project_id") or "current"
        run_id = _payload_optional_text(payload, "run_id")
        message = _screen_input_text({"text": payload.get("message")})
        project_title = _payload_optional_text(payload, "title") or "Current workspace research"
        existing_project = next(
            (project for project in load_research_projects(_research_state_path(app)) if project.id == project_id),
            None,
        )
        if run_id:
            run = _update_research_run_permission_from_payload(app, _research_run_or_404(app, run_id), payload)
        elif existing_project and existing_project.active_run_id:
            run = _update_research_run_permission_from_payload(app, _research_run_or_404(app, existing_project.active_run_id), payload)
        else:
            try:
                run = save_research_run(research_project_run_from_chat_payload(payload), _research_state_path(app))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            project = load_or_create_research_project(project_id, project_title, run.id, _research_state_path(app))
            requested_mode = payload.get("orchestration_mode")
            if requested_mode is not None:
                project = save_research_project(
                    replace(project, orchestration_mode=orchestration_mode_from_payload(requested_mode, project.orchestration_mode)),
                    _research_state_path(app),
                )
            manager_requested = _payload_bool(payload, "use_aris_manager", False) or (
                os.environ.get("CLIDECK_RESEARCH_ARIS_MANAGER") or ""
            ).strip().casefold() in {"1", "true", "yes", "on"}
            active_manager_turn = _research_manager_active_turn_id(app, project) if manager_requested else None
            if active_manager_turn:
                raise HTTPException(
                    status_code=409,
                    detail=f"ARIS Manager turn {active_manager_turn} is already running; interrupt it or wait for completion.",
                )
            user_message = append_research_message(run.id, "user", message, _research_runs_dir(app))
            user_event = append_project_event(
                ProjectEvent(
                    id=project_event_id(),
                    project_id=project.id,
                    run_id=run.id,
                    type="user_message",
                    source="chat",
                    payload={"message": message, "message_created_at": user_message["created_at"]},
                ),
                _research_state_path(app),
            )
            existing_shards = load_research_shards(run.id, _research_state_path(app))
            auto_reconcile_manager = _payload_bool(payload, "auto_reconcile_manager", False)
            manager_payload, manager_error = _run_aris_manager_planner(
                app,
                project,
                run,
                user_event,
                message,
                enabled=_payload_bool(payload, "use_aris_manager", False),
            )
            manager_status = "fallback"
            manager_stage = None
            manager_thread_id = _aris_manager_thread_id(project)
            manager_turn_id = project.aris_manager_last_turn_id
            manager_actions: list[dict[str, Any]] = []
            manager_binding_result: dict[str, Any] | None = None
            manager_summary = None
            patch: PlanPatch | None = None
            manager_auto_reconcile: dict[str, Any] | None = None
            if manager_payload is not None:
                try:
                    manager_summary = _manager_summary_from_payload(manager_payload)
                    manager_stage = _payload_optional_text(manager_payload, "manager_stage")
                    manager_thread_id = _payload_optional_text(manager_payload, "_manager_thread_id") or manager_thread_id
                    manager_turn_id = _payload_optional_text(manager_payload, "_manager_turn_id") or manager_turn_id
                    if manager_payload.get("_pending_reconcile") is True:
                        manager_status = "pending_reconcile"
                        manager_error = None
                        operations = []
                    else:
                        operations = manager_payload.get("plan_operations")
                        if not isinstance(operations, list):
                            raise ValueError("ARIS manager plan_operations must be a list")
                        manager_status = "used"
                    if operations:
                        patch = _plan_patch_from_manager_payload(project, run, user_event, manager_payload)
                    manager_actions = _chat_action_intents_from_manager_payload(manager_payload)
                    manager_error = None
                except ValueError as exc:
                    manager_error = str(exc)
                    manager_status = "fallback"
                    patch = generate_plan_patch_from_event(project, run, user_event, existing_shards)
            elif auto_reconcile_manager:
                manager_status = "pending_reconcile"
            else:
                patch = generate_plan_patch_from_event(project, run, user_event, existing_shards)
            if patch is None:
                updated_project = replace(
                    project,
                    aris_manager_thread_id=manager_thread_id,
                    aris_manager_last_turn_id=manager_turn_id,
                )
                saved_project = save_research_project(updated_project, _research_state_path(app))
                project = saved_project
                saved_run = save_research_run(run, _research_state_path(app))
                saved_shards = existing_shards
                saved_patch: PlanPatch | None = None
            else:
                updated_project, updated_run, updated_shards, applied_patch = apply_plan_patch(project, run, existing_shards, patch)
                updated_project = replace(
                    updated_project,
                    aris_manager_thread_id=manager_thread_id,
                    aris_manager_last_turn_id=manager_turn_id,
                )
                saved_project = save_research_project(updated_project, _research_state_path(app))
                project = saved_project
                saved_run = save_research_run(updated_run, _research_state_path(app))
                saved_shards = save_research_shards(saved_run.id, updated_shards, _research_state_path(app))
                saved_patch = save_plan_patch(applied_patch, _research_state_path(app))
            if manager_payload is not None and manager_status == "used":
                try:
                    manager_binding_result = _apply_manager_resource_binding_decisions(
                        app,
                        saved_project,
                        manager_payload,
                    )
                except ValueError as exc:
                    manager_binding_result = {
                        "accepted": 0,
                        "pending": 0,
                        "rejected": [{"error": str(exc)}],
                        "bindings": [],
                    }
            research_servers = load_research_servers(_research_servers_path(app))
            pre_action_memory = _project_memory_payload(app, saved_project)["memory"]
            loop_engine = pre_action_memory.get("loop_engine") if isinstance(pre_action_memory.get("loop_engine"), dict) else {}
            loop_engine_actions = loop_engine.get("standard_actions") if isinstance(loop_engine.get("standard_actions"), list) else []
            requested_gate_actions = loop_engine_actions if _chat_requests_gate_progress(message) else []
            action_intents = _merge_chat_action_intents(
                manager_actions,
                infer_chat_action_intents(message),
                requested_gate_actions,
            )
            saved_actions = _record_chat_actions(saved_project, saved_run.id, user_event.id, action_intents, _research_state_path(app))
            if manager_status == "used" and manager_turn_id:
                append_project_event(
                    ProjectEvent(
                        id=project_event_id(),
                        project_id=saved_project.id,
                        run_id=saved_run.id,
                        type="manager_reconciled",
                        source="codex_controller",
                        subject_id=manager_turn_id,
                        payload={
                            "controller_event_id": manager_turn_id,
                            "thread_id": manager_thread_id,
                            "turn_id": manager_turn_id,
                            "manager_stage": manager_stage,
                            "assistant_summary": manager_summary,
                            "patch_id": saved_patch.id if saved_patch is not None else None,
                            "action_ids": [action.id for action in saved_actions],
                            "action_count": len(saved_actions),
                            "resource_binding_decisions": manager_binding_result,
                        },
                    ),
                    _research_state_path(app),
                )
            if auto_reconcile_manager and manager_status == "pending_reconcile":
                reconcile_result = _reconcile_research_manager(app, saved_project, saved_run)
                manager_auto_reconcile = {
                    "reconciled": reconcile_result["reconciled"],
                    "skipped": reconcile_result["skipped"],
                }
                if reconcile_result["reconciled"]:
                    saved_project = _research_project_by_id(app, saved_project.id) or saved_project
                    saved_run = _research_run_or_404(app, saved_run.id)
                    saved_shards = load_research_shards(saved_run.id, _research_state_path(app))
                    saved_patch = reconcile_result["patch"] if isinstance(reconcile_result.get("patch"), PlanPatch) else saved_patch
                    manager_status = "reconciled"
                    manager_summary = _payload_optional_text(reconcile_result, "assistant_summary") or manager_summary
                    manager_stage = _payload_optional_text(reconcile_result, "manager_stage") or manager_stage
                    manager_error = None
                    manager_thread_id = _research_manager_thread_id(saved_project)
                    manager_turn_id = saved_project.aris_manager_last_turn_id
                else:
                    manager_status = "pending_reconcile" if manager_turn_id else "fallback"
            if manager_summary and saved_patch is not None:
                assistant_text = (
                    f"{manager_summary} "
                    "I recorded these as plan/action suggestions; nothing was dispatched automatically."
                )
            elif manager_summary:
                assistant_text = f"{manager_summary} Nothing was dispatched automatically."
            elif manager_status == "pending_reconcile":
                assistant_text = None
            elif saved_patch is not None:
                assistant_text = (
                    f"Updated the project intent and applied {len(saved_patch.operations)} plan changes. "
                    "I will suggest next dispatches after resource probes; nothing was dispatched automatically."
                )
            else:
                assistant_text = (
                    "No plan changes were recorded from this turn. Nothing was dispatched automatically."
                )
            if assistant_text is not None:
                assistant_message = append_research_message(saved_run.id, "assistant", assistant_text, _research_runs_dir(app))
                append_project_event(
                    ProjectEvent(
                        id=project_event_id(),
                        project_id=saved_project.id,
                        run_id=saved_run.id,
                        type="assistant_message",
                        source="orchestrator",
                        payload={
                            "message": assistant_text,
                            "message_created_at": assistant_message["created_at"],
                            "patch_id": saved_patch.id if saved_patch is not None else None,
                            "manager": {
                                "mode": "codex_app_server"
                                if manager_status in {"used", "reconciled", "pending_reconcile"}
                                else "fallback_rules",
                                "status": manager_status,
                                "stage": manager_stage,
                                "error": manager_error,
                                "thread_id": manager_thread_id,
                                "turn_id": manager_turn_id,
                                "auto_reconcile": manager_auto_reconcile,
                            },
                        },
                    ),
                    _research_state_path(app),
                )
            preview = build_research_plan_preview(saved_run, research_servers, _aris_inventory())
            action_results = _auto_execute_safe_project_actions(app, saved_project, saved_actions)
            snapshots = latest_resource_snapshots(
                _research_state_path(app),
                ttl_seconds=RESEARCH_RESOURCE_SNAPSHOT_TTL_SECONDS,
            )
            decisions = schedule_research_shards(
                saved_run,
                saved_shards,
                research_servers,
                snapshots,
                load_server_readiness(saved_project.id, _research_state_path(app)),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        workspace = _local_workspace_for_project(app, saved_project)
        active_snapshot = active_code_snapshot_for_project(saved_project, _research_state_path(app))
        dataset_plans = load_dataset_plans(saved_project.id, _research_state_path(app))
        readiness = load_server_readiness(saved_project.id, _research_state_path(app))
        memory_payload = _project_memory_payload(app, saved_project)
        project_memory = memory_payload["memory"]
        if loop_engine_actions:
            current_loop_engine = project_memory.get("loop_engine") if isinstance(project_memory.get("loop_engine"), dict) else {}
            project_memory["loop_engine"] = {**current_loop_engine, "standard_actions": loop_engine_actions}
        next_actions = build_research_next_actions(
            project=saved_project,
            run=saved_run,
            shards=saved_shards,
            servers=research_servers,
            resource_snapshots=snapshots,
            readiness=readiness,
            dispatch_decisions=decisions,
            analysis_memory=project_memory.get("analysis_memory") if isinstance(project_memory.get("analysis_memory"), list) else [],
        )
        return {
            "project": saved_project.to_dict(),
            "run": saved_run.to_dict(),
            "messages": load_research_messages(saved_run.id, _research_runs_dir(app)),
            "preview": preview,
            "intent": saved_project.intent.to_dict(),
            "events": [event.to_dict() for event in load_project_events(saved_project.id, _research_state_path(app))],
            "patch": saved_patch.to_dict() if saved_patch is not None else None,
            "shards": [shard.to_dict() for shard in saved_shards],
            "resource_snapshots": [snapshot.to_dict() for snapshot in snapshots],
            "dispatch_decisions": [decision.to_dict() for decision in decisions],
            "workspace": workspace.to_dict() if workspace else None,
            "code_snapshot": active_snapshot.to_dict() if active_snapshot else None,
            "code_snapshots": [
                snapshot.to_dict() for snapshot in load_code_snapshots(saved_project.id, _research_state_path(app))
            ],
            "dataset_plans": [plan.to_dict() for plan in dataset_plans],
            "readiness": [row.to_dict() for row in readiness],
            "memory": project_memory,
            "next_actions": next_actions,
            "actions": [action.to_dict() for action in load_project_actions(saved_project.id, _research_state_path(app))],
            "pending_actions": _pending_chat_actions(saved_project, load_project_actions(saved_project.id, _research_state_path(app), include_terminal=False)),
            "action_results": action_results,
            "manager": {
                **_research_manager_payload(app, saved_project),
                "mode": "codex_app_server" if manager_status in {"used", "reconciled", "pending_reconcile"} else "fallback_rules",
                "status": manager_status,
                "stage": manager_stage,
                "error": manager_error,
                "thread_id": manager_thread_id,
                "turn_id": manager_turn_id,
                "auto_reconcile": manager_auto_reconcile,
            },
        }

    @app.post("/api/research/runs/{run_id}/plan")
    @_serialize_research_manager_project_request(
        project_id_resolver=lambda arguments: _research_project_request_id_for_run(app, arguments.get("run_id"))
    )
    def api_research_plan(run_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        run = _update_research_run_permission_from_payload(app, _research_run_or_404(app, run_id), payload)
        try:
            preview = build_research_plan_preview(run, load_research_servers(_research_servers_path(app)), _aris_inventory())
            shards = [ResearchShard.from_dict(row) for row in preview["shards"]]
            saved_shards = save_research_shards(run.id, shards, _research_state_path(app))
            saved_run = save_research_run(replace(run, status="planned"), _research_state_path(app))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "run": saved_run.to_dict(),
            "preview": preview,
            "shards": [shard.to_dict() for shard in saved_shards],
        }

    @app.post("/api/research/runs/{run_id}/schedule")
    @_serialize_research_manager_project_request(
        project_id_resolver=lambda arguments: _research_project_request_id_for_run(app, arguments.get("run_id"))
    )
    def api_research_schedule(run_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        run = _update_research_run_permission_from_payload(app, _research_run_or_404(app, run_id), payload)
        shards = load_research_shards(run.id, _research_state_path(app))
        snapshots = latest_resource_snapshots(
            _research_state_path(app),
            ttl_seconds=RESEARCH_RESOURCE_SNAPSHOT_TTL_SECONDS,
        )
        readiness = _server_readiness_for_run(app, run.id) or []
        research_servers = load_research_servers(_research_servers_path(app))
        project = _primary_research_project_for_run(app, run) or ResearchProject(
            id=f"run-{slugify(run.id, 'run')}",
            title=run.title,
            active_run_id=run.id,
        )
        decisions = schedule_research_shards(
            run,
            shards,
            research_servers,
            snapshots,
            readiness,
        )
        shards = _apply_research_schedule_assignments(app, run, shards, research_servers, decisions)
        return {
            "run": run.to_dict(),
            "resource_snapshots": [snapshot.to_dict() for snapshot in snapshots],
            "readiness": [row.to_dict() for row in readiness],
            "dispatch_decisions": [decision.to_dict() for decision in decisions],
            "next_actions": build_research_next_actions(
                project=project,
                run=run,
                shards=shards,
                servers=research_servers,
                resource_snapshots=snapshots,
                readiness=readiness,
                dispatch_decisions=decisions,
                analysis_memory=(
                    _project_memory_payload(app, project)["memory"].get("analysis_memory")
                    if project.active_run_id
                    else []
                ),
            ),
            "shards": [shard.to_dict() for shard in shards],
        }

    @app.post("/api/research/runs/{run_id}/dispatch")
    @_serialize_research_manager_project_request(
        project_id_resolver=lambda arguments: _research_project_request_id_for_run(app, arguments.get("run_id"))
    )
    def api_research_dispatch(run_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        run = _update_research_run_permission_from_payload(app, _research_run_or_404(app, run_id), payload)
        shards = load_research_shards(run.id, _research_state_path(app))
        results = [_dispatch_research_shard(app, run, shard.id, payload) for shard in shards]
        saved_run = save_research_run(replace(run, status="running"), _research_state_path(app))
        return {
            "run": saved_run.to_dict(),
            "results": results,
            "shards": [shard.to_dict() for shard in load_research_shards(run.id, _research_state_path(app))],
        }

    @app.post("/api/research/runs/{run_id}/shards/{shard_id}/dispatch")
    @_serialize_research_manager_project_request(
        project_id_resolver=lambda arguments: _research_project_request_id_for_run(app, arguments.get("run_id"))
    )
    def api_research_shard_dispatch(run_id: str, shard_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        run = _update_research_run_permission_from_payload(app, _research_run_or_404(app, run_id), payload)
        return _dispatch_research_shard(app, run, shard_id, payload)

    @app.get("/api/research/runs/{run_id}/snapshot")
    def api_research_snapshot(run_id: str) -> dict:
        run = _research_run_or_404(app, run_id)
        snapshots = []
        for research_server in load_research_servers(_research_servers_path(app)):
            if not research_server.enabled:
                continue
            host = research_server_to_host_config(research_server)
            snapshots.append(
                collect_ssh_snapshot(
                    host.id,
                    host.label,
                    host.ssh,
                    password=host.password,
                    timeout_seconds=host.command_timeout_seconds,
                ).to_dict()
            )
        return {
            "run": run.to_dict(),
            "hosts": snapshots,
            "shards": [shard.to_dict() for shard in load_research_shards(run.id, _research_state_path(app))],
        }

    @app.post("/api/research/runs/{run_id}/shards/{shard_id}/collect")
    @_serialize_research_manager_project_request(
        project_id_resolver=lambda arguments: _research_project_request_id_for_run(app, arguments.get("run_id"))
    )
    def api_research_collect(run_id: str, shard_id: str) -> dict:
        run = _research_run_or_404(app, run_id)
        shards = load_research_shards(run.id, _research_state_path(app))
        shard = _research_shard_or_404(shards, shard_id)
        return _collect_research_shard_artifacts(app, run, shards, shard)

    @app.post("/api/research/runs/{run_id}/summarize")
    @_serialize_research_manager_project_request(
        project_id_resolver=lambda arguments: _research_project_request_id_for_run(app, arguments.get("run_id"))
    )
    def api_research_summarize(run_id: str) -> dict:
        run = _research_run_or_404(app, run_id)
        shards = load_research_shards(run.id, _research_state_path(app))
        summary = generate_research_summary(run, shards, _research_runs_dir(app))
        saved_run = save_research_run(replace(run, status="summarized"), _research_state_path(app))
        for project in _research_projects_for_run(app, run.id):
            append_project_event(
                ProjectEvent(
                    id=project_event_id(),
                    project_id=project.id,
                    run_id=run.id,
                    type="summary_created",
                    source="summarizer",
                    payload={"summary_path": "summary/RESEARCH_RUN_SUMMARY.md"},
                ),
                _research_state_path(app),
            )
        return {"run": saved_run.to_dict(), "summary": summary}

    @app.get("/api/search")
    def api_search(q: str = "") -> dict:
        query = q.strip()
        if not query:
            return {"q": q, "matches": []}
        matches = _search_sessions(_snapshots(app, collect_if_empty=True), query)
        return {"q": q, "matches": matches}

    @app.get("/api/sessions/{key}/timeline")
    def api_session_timeline(key: str, limit: int = MAX_TIMELINE_EVENTS, before: int | None = None) -> dict:
        session, host = _find_session_or_404(app, key)
        bounded_limit = max(0, min(limit, MAX_TIMELINE_EVENTS))
        bounded_before = max(0, before) if before is not None else None
        host_config = _host_config_by_id(host.host_id)
        timeline, error, next_before, has_more = _read_timeline(
            session.transcript_path,
            bounded_limit,
            host_config,
            before=bounded_before,
            allow_missing=session.source == "screen" and not session.transcript_path,
        )
        terminal_capture, terminal_error = _read_screen_capture(session, host_config)
        return {
            "session": session.to_dict(),
            "host": _snapshot_host_context(host),
            "timeline": timeline,
            "error": error,
            "next_before": next_before,
            "has_more": has_more,
            "terminal_capture": terminal_capture,
            "terminal_error": terminal_error,
        }

    @app.post("/api/sessions/{key}/resume-command")
    def api_resume_command(key: str) -> dict:
        session, host = _find_session_or_404(app, key)
        return {
            "session": session.to_dict(),
            "host": _snapshot_host_context(host),
            "command": session.resume_command,
        }

    @app.post("/api/sessions/{key}/kill")
    def api_kill(key: str) -> dict:
        session, _host = _find_session_or_404(app, key)
        host_config = _host_config_by_id(session.host_id)
        if host_config is None or not host_config.enable_actions:
            raise HTTPException(status_code=403, detail="session actions are disabled for this host")
        raise HTTPException(status_code=501, detail="kill action is not implemented")

    @app.post("/api/sessions/{key}/screen-input")
    def api_screen_input(key: str, payload: dict[str, Any] = Body(...)) -> dict:
        session, host = _find_session_or_404(app, key)
        host_config = _host_config_by_id(host.host_id)
        if host_config is None or not host_config.enable_actions:
            raise HTTPException(status_code=403, detail="session actions are disabled for this host")
        if host_config.type != "ssh" or not host_config.ssh:
            raise HTTPException(status_code=409, detail="screen input is only available for SSH hosts")
        if not session.screen_session:
            raise HTTPException(status_code=409, detail="session is not attached to a screen session")
        text = _screen_input_text(payload)
        error = send_ssh_screen_input(
            host_config.ssh,
            session.screen_session,
            text,
            password=host_config.password,
            timeout_seconds=host_config.command_timeout_seconds,
            enter=True,
        )
        if error:
            raise HTTPException(status_code=502, detail=error)
        return {
            "sent": True,
            "session": session.to_dict(),
            "host": _snapshot_host_context(host),
            "screen_session": session.screen_session,
        }

    @app.post("/api/sessions/{key}/screen-key")
    def api_screen_key(key: str, payload: dict[str, Any] = Body(...)) -> dict:
        session, host = _find_session_or_404(app, key)
        host_config = _host_config_by_id(host.host_id)
        if host_config is None or not host_config.enable_actions:
            raise HTTPException(status_code=403, detail="session actions are disabled for this host")
        if host_config.type != "ssh" or not host_config.ssh:
            raise HTTPException(status_code=409, detail="screen key input is only available for SSH hosts")
        if not session.screen_session:
            raise HTTPException(status_code=409, detail="session is not attached to a screen session")
        text = _screen_key_text(payload)
        action = payload.get("action")
        approval_action = action in {"accept", "acceptForSession", "decline", "cancel"}
        pending_confirmation = False
        confirmation_error = None
        if approval_action:
            approval_result, approval_error = send_ssh_screen_approval(
                host_config.ssh,
                session.screen_session,
                text,
                password=host_config.password,
                timeout_seconds=host_config.command_timeout_seconds,
            )
            if approval_error or approval_result is None:
                raise HTTPException(status_code=502, detail=approval_error or "远程 Screen 审批失败")
            approval_state = approval_result.get("state")
            if approval_state == "no_prompt":
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "检测到记录中的待处理调用，但当前 Screen 没有显示审批界面。"
                        "会话可能已经离开该请求，或绑定到了其他 Screen；已停止发送按键以避免误输入。"
                    ),
                )
            if approval_state == "unconfirmed":
                # The key has already reached Screen. Treat this as accepted but
                # still settling so the UI does not encourage a duplicate click.
                if approval_result.get("sent") is not True:
                    raise HTTPException(status_code=502, detail="远程 Screen 未能发送审批按键")
                pending_confirmation = True
                confirmation_error = approval_result.get("error")
                confirmed = False
            elif approval_state != "confirmed" or approval_result.get("confirmed") is not True:
                detail = approval_result.get("error") or "远程 Screen 未能处理审批操作"
                raise HTTPException(status_code=502, detail=detail)
            else:
                confirmed = True
        else:
            error = send_ssh_screen_input(
                host_config.ssh,
                session.screen_session,
                text,
                password=host_config.password,
                timeout_seconds=host_config.command_timeout_seconds,
                enter=False,
            )
            if error:
                raise HTTPException(status_code=502, detail=error)
            confirmed = True
        # Force the next timeline request to re-read the transcript and current
        # Screen footer. New Agent/tool output should retire the approval card.
        _state(app).snapshots = []
        _state(app).last_refresh_ms = None
        return {
            "sent": True,
            "confirmed": confirmed,
            "pending_confirmation": pending_confirmation,
            "confirmation_error": confirmation_error,
            "session": session.to_dict(),
            "host": _snapshot_host_context(host),
            "screen_session": session.screen_session,
            "action": payload.get("action"),
        }

    @app.post("/api/sessions/{key}/interrupt")
    def api_interrupt_session(key: str) -> dict:
        session, host = _find_session_or_404(app, key)
        if host.host_id != "local":
            host_config = _host_config_by_id(host.host_id)
            if host_config is None or not host_config.enable_actions:
                raise HTTPException(status_code=403, detail="session actions are disabled for this host")
            if host_config.type != "ssh" or not host_config.ssh:
                raise HTTPException(status_code=409, detail="interrupt is only available for SSH screen sessions")
            if not session.screen_session:
                raise HTTPException(status_code=409, detail="session is not attached to a screen session")
            error = send_ssh_screen_input(
                host_config.ssh,
                session.screen_session,
                "\x03",
                password=host_config.password,
                timeout_seconds=host_config.command_timeout_seconds,
                enter=False,
            )
            if error:
                raise HTTPException(status_code=502, detail=error)
            return {
                "interrupted": True,
                "mode": "screen",
                "session": session.to_dict(),
                "host": _snapshot_host_context(host),
                "screen_session": session.screen_session,
            }

        client = _state(app).codex_app_server
        if session.platform == "codex" and session.session_id and client is not None and hasattr(client, "active_turn"):
            try:
                turn_id = client.active_turn(session.session_id)
                if turn_id:
                    result = client.interrupt_turn(session.session_id, turn_id)
                    return {
                        "interrupted": True,
                        "mode": "app-server",
                        "thread_id": result["thread_id"],
                        "turn_id": result["turn_id"],
                        "session": session.to_dict(),
                        "host": _snapshot_host_context(host),
                    }
            except KeyError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except Exception as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc

        if session.session_id:
            process = _state(app).local_codex_processes.get(session.session_id)
            if process is not None and process.poll() is None:
                try:
                    process.terminate()
                except OSError as exc:
                    raise HTTPException(status_code=502, detail=str(exc)) from exc
                return {
                    "interrupted": True,
                    "mode": "exec-resume",
                    "session": session.to_dict(),
                    "host": _snapshot_host_context(host),
                }

        if session.tmux_pane:
            error = _send_local_tmux_interrupt(session.tmux_pane)
            if error:
                raise HTTPException(status_code=502, detail=error)
            return {
                "interrupted": True,
                "mode": "tmux",
                "session": session.to_dict(),
                "host": _snapshot_host_context(host),
                "tmux_pane": session.tmux_pane,
            }
        raise HTTPException(status_code=409, detail="session has no active Codex turn or local tmux pane")

    @app.post("/api/sessions/{key}/local-input")
    def api_local_input(key: str, payload: dict[str, Any] = Body(...)) -> dict:
        session, host = _find_session_or_404(app, key)
        if host.host_id != "local":
            raise HTTPException(status_code=409, detail="local input is only available for the local host")
        if not session.tmux_pane:
            raise HTTPException(status_code=409, detail="session is not attached to a local tmux pane")
        text = _screen_input_text(payload)
        error = _send_local_tmux_input(session.tmux_pane, text, enter=True)
        if error:
            raise HTTPException(status_code=502, detail=error)
        return {
            "sent": True,
            "session": session.to_dict(),
            "host": _snapshot_host_context(host),
            "tmux_pane": session.tmux_pane,
        }

    @app.post("/api/sessions/{key}/local-codex-prompt")
    def api_local_codex_prompt(key: str, payload: dict[str, Any] = Body(...)) -> dict:
        session, host = _find_session_or_404(app, key)
        if host.host_id != "local":
            raise HTTPException(status_code=409, detail="local Codex prompt is only available for the local host")
        if session.platform != "codex":
            raise HTTPException(status_code=409, detail="local Codex prompt is only available for Codex sessions")
        if not session.session_id:
            raise HTTPException(status_code=409, detail="session has no Codex session id")
        text = _screen_input_text(payload)
        result, error = _send_local_codex_app_server_prompt(
            app,
            session.session_id,
            text,
            cwd=session.cwd,
            path=session.transcript_path,
        )
        if error:
            result, error = _send_local_codex_prompt(
                session.session_id,
                text,
                cwd=session.cwd,
                process_registry=_state(app).local_codex_processes,
            )
            if error:
                raise HTTPException(status_code=502, detail=error)
            _state(app).snapshots = []
            _state(app).last_refresh_ms = None
            return {
                "sent": True,
                "mode": "exec-resume",
                "session": session.to_dict(),
                "host": _snapshot_host_context(host),
                "stdout": result.stdout[-4000:],
                "stderr": result.stderr[-4000:],
            }
        _state(app).snapshots = []
        _state(app).last_refresh_ms = None
        return {
            "sent": True,
            "mode": result.mode,
            "turn_id": result.turn_id,
            "session": session.to_dict(),
            "host": _snapshot_host_context(host),
        }

    @app.get("/api/sessions/{key}/approvals")
    def api_session_approvals(key: str) -> dict:
        session, host = _find_session_or_404(app, key)
        if host.host_id != "local":
            raise HTTPException(status_code=409, detail="app-server approvals are only available for local Codex")
        if session.platform != "codex" or not session.session_id:
            raise HTTPException(status_code=409, detail="session has no local Codex session id")
        client = _state(app).codex_app_server
        approvals = client.pending_approvals(session.session_id) if client is not None else []
        return {
            "session": session.to_dict(),
            "host": _snapshot_host_context(host),
            "approvals": approvals,
        }

    @app.post("/api/sessions/{key}/approvals/{approval_id}")
    def api_resolve_session_approval(
        key: str,
        approval_id: str,
        payload: dict[str, Any] = Body(...),
    ) -> dict:
        session, host = _find_session_or_404(app, key)
        if host.host_id != "local":
            raise HTTPException(status_code=409, detail="app-server approvals are only available for local Codex")
        if session.platform != "codex" or not session.session_id:
            raise HTTPException(status_code=409, detail="session has no local Codex session id")
        client = _state(app).codex_app_server
        if client is None:
            raise HTTPException(status_code=404, detail="no app-server approval requests are pending")
        decision = _approval_decision(payload)
        content = payload.get("content") if isinstance(payload.get("content"), dict) else None
        if not any(row.get("id") == approval_id for row in client.pending_approvals(session.session_id)):
            raise HTTPException(status_code=404, detail="approval request is not pending for this session")
        try:
            result = client.resolve_approval(approval_id, decision, content=content)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            **result,
            "session": session.to_dict(),
            "host": _snapshot_host_context(host),
        }

    @app.post("/api/sessions/{key}/local-resume")
    def api_local_resume(key: str) -> dict:
        session, host = _find_session_or_404(app, key)
        if host.host_id != "local":
            raise HTTPException(status_code=409, detail="local resume is only available for the local host")
        if not session.resume_command:
            raise HTTPException(status_code=409, detail="session has no resume command")
        error = _launch_local_resume(session.resume_command)
        if error:
            raise HTTPException(status_code=502, detail=error)
        return {
            "launched": True,
            "session": session.to_dict(),
            "host": _snapshot_host_context(host),
            "command": session.resume_command,
        }

    @app.post("/api/sessions/{key}/remote-resume")
    def api_remote_resume(key: str) -> dict:
        session, host = _find_session_or_404(app, key)
        host_config = _host_config_by_id(host.host_id)
        if host_config is None or not host_config.enable_actions:
            raise HTTPException(status_code=403, detail="session actions are disabled for this host")
        if host_config.type != "ssh" or not host_config.ssh:
            raise HTTPException(status_code=409, detail="remote resume is only available for SSH hosts")
        if session.platform != "codex" or not session.session_id:
            raise HTTPException(status_code=409, detail="session is not a resumable Codex session")
        if session.screen_session:
            raise HTTPException(status_code=409, detail="session is already attached to a Screen")
        screen_name = f"codex-resume-{session.session_id[-5:]}-{now_ms()}"
        result, error = start_ssh_screen_session(
            host_config.ssh,
            cwd=session.cwd or "~",
            screen_name=screen_name,
            command="codex",
            initial_prompt=None,
            password=host_config.password,
            timeout_seconds=host_config.command_timeout_seconds,
            full_access=False,
            resume_session_id=session.session_id,
        )
        if error:
            raise HTTPException(status_code=502, detail=error)
        _state(app).snapshots = []
        _state(app).last_refresh_ms = None
        return {
            "started": True,
            "session": session.to_dict(),
            "host": _snapshot_host_context(host),
            "screen": result,
        }

    @app.post("/api/sessions/{key}/screen-assignment")
    def api_screen_assignment(key: str, payload: dict[str, Any] = Body(...)) -> dict:
        session, host = _find_session_or_404(app, key)
        screen_session = _screen_assignment_value(payload)
        if screen_session and not _host_has_screen(host, screen_session):
            raise HTTPException(status_code=400, detail="screen_session is not available on this host")
        owner = _screen_owner(host, screen_session, exclude_key=key) if screen_session else None
        if owner is not None:
            raise HTTPException(
                status_code=409,
                detail=f"该 Screen 当前属于另一个会话：{owner.key}",
            )
        _save_screen_assignment(key, screen_session)
        session.screen_session = screen_session
        return {
            "session": session.to_dict(),
            "host": _snapshot_host_context(host),
            "screen_session": screen_session,
        }

    return app


def _idea_scout_knowledge_response(app: FastAPI, library_id: str, export_format: str) -> Response:
    try:
        exported = app.state.idea_scout.knowledge_export(library_id, export_format)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="IdeaScout library not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return Response(
        content=exported.content,
        media_type=exported.media_type,
        headers={"Content-Disposition": f'attachment; filename="{exported.filename}"'},
    )


def _state(app: FastAPI) -> SnapshotState:
    state = getattr(app.state, "agent_console", None)
    if isinstance(state, SnapshotState):
        return state
    state = SnapshotState()
    app.state.agent_console = state
    return state


def _research_servers_path(app: FastAPI) -> Path | None:
    return _state(app).research_servers_path


def _research_state_path(app: FastAPI) -> Path | None:
    return _state(app).research_state_path


def _research_runs_dir(app: FastAPI) -> Path:
    return _state(app).research_runs_dir or RUNS_DIR


def _mobile_settings(app: FastAPI) -> MobileSettings:
    settings = getattr(app.state, "mobile_settings", None)
    if isinstance(settings, MobileSettings):
        return settings
    settings = load_mobile_settings()
    app.state.mobile_settings = settings
    return settings


def _request_app_path(request: Request) -> str:
    request_path = request.url.path
    root_path = str(request.scope.get("root_path") or "").rstrip("/")
    if root_path and (request_path == root_path or request_path.startswith(f"{root_path}/")):
        return request_path[len(root_path):] or "/"
    return request_path


def _request_mounted_path(request: Request, app_path: str) -> str:
    root_path = str(request.scope.get("root_path") or "").rstrip("/")
    return f"{root_path}{app_path}" if root_path else app_path


def _request_has_pairing_access(app: FastAPI, request: Request) -> bool:
    client_host = request.client.host if request.client else None
    if is_loopback_host(client_host):
        return True
    settings = _mobile_settings(app)
    return bool(settings.token) and validate_mobile_token(settings, request.headers.get("authorization"))


def _request_has_pairing_cookie_access(app: FastAPI, request: Request) -> bool:
    client_host = request.client.host if request.client else None
    if not client_host:
        return False
    nonce = request.cookies.get(PAIRING_COOKIE_NAME)
    if not nonce:
        return False
    _prune_pairing_nonces(app)
    pairing = _state(app).pairing_nonces.get(nonce)
    if pairing is None:
        return False
    allowed_host, expires_at_ms = pairing
    if expires_at_ms <= now_ms():
        _state(app).pairing_nonces.pop(nonce, None)
        return False
    return allowed_host == client_host


def _set_pairing_cookie(app: FastAPI, request: Request, response: HTMLResponse) -> None:
    client_host = request.client.host if request.client else None
    if not client_host:
        return
    _prune_pairing_nonces(app)
    nonce = base64.urlsafe_b64encode(os.urandom(24)).decode("ascii").rstrip("=")
    expires_at_ms = now_ms() + (PAIRING_COOKIE_MAX_AGE_SECONDS * 1000)
    _state(app).pairing_nonces[nonce] = (client_host, expires_at_ms)
    response.set_cookie(
        PAIRING_COOKIE_NAME,
        nonce,
        max_age=PAIRING_COOKIE_MAX_AGE_SECONDS,
        httponly=True,
        samesite="strict",
        path=_request_mounted_path(request, "/api/mobile/pairing"),
    )


def _prune_pairing_nonces(app: FastAPI) -> None:
    cutoff_ms = now_ms()
    state = _state(app)
    expired = [nonce for nonce, (_, expires_at_ms) in state.pairing_nonces.items() if expires_at_ms <= cutoff_ms]
    for nonce in expired:
        state.pairing_nonces.pop(nonce, None)


def _snapshots(app: FastAPI, *, collect_if_empty: bool) -> list[HostSnapshot]:
    state = _state(app)
    if collect_if_empty and not state.snapshots:
        return refresh_snapshots(app)
    return _snapshot_runtime_view(app, state.snapshots)


def _host_metadata(host: HostConfig) -> dict[str, Any]:
    return {
        "id": host.id,
        "label": host.label,
        "type": host.type,
        "ssh": host.ssh,
        "root": host.root,
        "has_password": bool(host.password),
        "enable_actions": host.enable_actions,
        "poll_interval_seconds": host.poll_interval_seconds,
        "connect_timeout_seconds": host.connect_timeout_seconds,
        "command_timeout_seconds": host.command_timeout_seconds,
    }


def _host_from_payload(payload: dict[str, Any]) -> HostConfig:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="request body must be an object")
    host_id = _payload_text(payload, "id")
    label = _payload_text(payload, "label", host_id)
    ssh_target = _payload_text(payload, "ssh")
    return HostConfig(
        id=host_id,
        label=label,
        type="ssh",
        ssh=ssh_target,
        password=_payload_optional_text(payload, "password"),
        root=_payload_optional_text(payload, "root"),
        poll_interval_seconds=_payload_positive_int(payload, "poll_interval_seconds", 10),
        connect_timeout_seconds=_payload_positive_int(payload, "connect_timeout_seconds", 5),
        command_timeout_seconds=_payload_positive_int(payload, "command_timeout_seconds", 15),
        enable_actions=_payload_bool(payload, "enable_actions", False),
    )


def _preserve_existing_password(host: HostConfig) -> HostConfig:
    if host.password:
        return host
    for existing in load_hosts():
        if existing.id == host.id and existing.password:
            return HostConfig(
                id=host.id,
                label=host.label,
                type=host.type,
                ssh=host.ssh,
                password=existing.password,
                root=host.root,
                poll_interval_seconds=host.poll_interval_seconds,
                connect_timeout_seconds=host.connect_timeout_seconds,
                command_timeout_seconds=host.command_timeout_seconds,
                enable_actions=host.enable_actions,
            )
    return host


def _payload_text(payload: dict[str, Any], field: str, default: str | None = None) -> str:
    value = payload.get(field, default)
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(status_code=400, detail=f"{field} must be a non-empty string")
    return value.strip()


def _payload_optional_text(payload: dict[str, Any], field: str) -> str | None:
    value = payload.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail=f"{field} must be a string")
    return value


def _payload_positive_int(payload: dict[str, Any], field: str, default: int) -> int:
    value = payload.get(field, default)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise HTTPException(status_code=400, detail=f"{field} must be a positive integer")
    return value


def _payload_bool(payload: dict[str, Any], field: str, default: bool) -> bool:
    value = payload.get(field, default)
    if not isinstance(value, bool):
        raise HTTPException(status_code=400, detail=f"{field} must be a boolean")
    return value


def _screen_input_text(payload: dict[str, Any]) -> str:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="request body must be an object")
    value = payload.get("text")
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(status_code=400, detail="text must be a non-empty string")
    if len(value) > 8000:
        raise HTTPException(status_code=400, detail="text must be at most 8000 characters")
    return value


def _screen_key_text(payload: dict[str, Any]) -> str:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="request body must be an object")
    action = payload.get("action")
    if not isinstance(action, str):
        raise HTTPException(status_code=400, detail="action must be a string")
    mapping = {
        "enter": "\r",
        "escape": "\x1b",
        "up": "\x1b[A",
        "down": "\x1b[B",
        "left": "\x1b[D",
        "right": "\x1b[C",
        "ctrl_c": "\x03",
        "accept": "y",
        "acceptForSession": "a",
        "decline": "d",
        "cancel": "\x03",
    }
    if action not in mapping:
        raise HTTPException(status_code=400, detail="unsupported screen key action")
    return mapping[action]


def _approval_decision(payload: dict[str, Any]) -> str:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="request body must be an object")
    decision = payload.get("decision")
    if decision not in {"accept", "acceptForSession", "decline", "cancel"}:
        raise HTTPException(status_code=400, detail="unsupported approval decision")
    return decision


def _screen_assignment_value(payload: dict[str, Any]) -> str | None:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="request body must be an object")
    value = payload.get("screen_session")
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(status_code=400, detail="screen_session must be a string")
    return value.strip()


def _send_local_tmux_input(tmux_pane: str, text: str, *, enter: bool = True) -> str | None:
    payload = text + ("\n" if enter else "")
    try:
        load = subprocess.run(
            ["tmux", "load-buffer", "-"],
            input=payload,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if load.returncode != 0:
            return (load.stderr or load.stdout or "tmux load-buffer failed").strip()
        paste = subprocess.run(
            ["tmux", "paste-buffer", "-t", tmux_pane],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if paste.returncode != 0:
            return (paste.stderr or paste.stdout or "tmux paste-buffer failed").strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return str(exc)
    return None


def _send_local_tmux_interrupt(tmux_pane: str) -> str | None:
    try:
        result = subprocess.run(
            ["tmux", "send-keys", "-t", tmux_pane, "C-c"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return (result.stderr or result.stdout or "tmux send-keys failed").strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return str(exc)
    return None


def _send_local_codex_app_server_prompt(
    app: FastAPI,
    session_id: str,
    text: str,
    *,
    cwd: str | None = None,
    path: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    approval_policy: str | None = None,
    sandbox_policy: dict[str, Any] | None = None,
    output_schema: dict[str, Any] | None = None,
    require_cwd: bool = False,
    create_thread_if_invalid: bool = False,
    resume: bool | None = None,
) -> tuple[AppServerResult | None, str | None]:
    try:
        resolved_cwd = _resolved_local_codex_cwd(cwd, require_cwd=require_cwd)
        client = _codex_app_server(app)
        created_thread = False
        if create_thread_if_invalid and not _is_codex_thread_id(session_id):
            session_id = client.start_thread(cwd=resolved_cwd, model=model)
            created_thread = True
        turn_options: dict[str, Any] = {
            "cwd": resolved_cwd,
            "path": path if path and Path(path).exists() else None,
        }
        if created_thread:
            turn_options["resume"] = False
        elif resume is not None:
            turn_options["resume"] = resume
        if model:
            turn_options["model"] = model
        if effort:
            turn_options["effort"] = effort
        if approval_policy is not None:
            turn_options["approval_policy"] = approval_policy
        if sandbox_policy is not None:
            turn_options["sandbox_policy"] = deepcopy(sandbox_policy)
        if output_schema is not None:
            turn_options["output_schema"] = deepcopy(output_schema)
        return client.start_turn(session_id, text, **turn_options), None
    except Exception as exc:
        return None, str(exc)


def _start_local_codex_exec_task(
    text: str,
    *,
    cwd: str,
    process_registry: dict[str, subprocess.Popen[bytes] | subprocess.Popen[str]],
) -> tuple[AppServerResult | None, str | None]:
    codex = shutil.which("codex.cmd") or shutil.which("codex.exe") or shutil.which("codex")
    if not codex:
        return None, "codex CLI was not found on PATH"
    try:
        working_directory = _resolved_local_codex_cwd(cwd, require_cwd=True)
    except ValueError as exc:
        return None, str(exc)

    log_suffix = f"{int(time.time() * 1000)}-{os.getpid()}"
    stdout_path = Path(working_directory) / f".clideck-codex-recovery-{log_suffix}.jsonl"
    stderr_path = Path(working_directory) / f".clideck-codex-recovery-{log_suffix}.err.log"
    command = [
        codex,
        "exec",
        "--skip-git-repo-check",
        "--sandbox",
        "workspace-write",
        "-c",
        "sandbox_workspace_write.network_access=true",
        "--json",
        "-C",
        working_directory,
        "-",
    ]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=working_directory,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
    except OSError as exc:
        return None, str(exc)

    started = threading.Event()
    task_state: dict[str, str] = {}

    def drain_stdout() -> None:
        stream = process.stdout
        if stream is None:
            return
        with stdout_path.open("w", encoding="utf-8") as log:
            for line in stream:
                log.write(line)
                log.flush()
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                thread_id = event.get("thread_id") if event.get("type") == "thread.started" else None
                if isinstance(thread_id, str) and thread_id:
                    task_state["thread_id"] = thread_id
                    started.set()

    def drain_stderr() -> None:
        stream = process.stderr
        if stream is None:
            return
        with stderr_path.open("w", encoding="utf-8") as log:
            for line in stream:
                log.write(line)
                log.flush()

    stdout_reader = threading.Thread(target=drain_stdout, daemon=True, name="clideck-codex-exec-stdout")
    stderr_reader = threading.Thread(target=drain_stderr, daemon=True, name="clideck-codex-exec-stderr")
    stdout_reader.start()
    stderr_reader.start()
    try:
        if process.stdin is None:
            raise OSError("codex exec stdin is unavailable")
        process.stdin.write(text)
        process.stdin.close()
    except OSError as exc:
        process.terminate()
        return None, f"Unable to send Codex recovery prompt: {exc}"

    deadline = time.monotonic() + APP_SERVER_TIMEOUT_SECONDS
    while not started.is_set() and process.poll() is None and time.monotonic() < deadline:
        started.wait(timeout=0.05)
    thread_id = task_state.get("thread_id")
    if not thread_id:
        if process.poll() is None:
            process.terminate()
        stderr_reader.join(timeout=1)
        detail = ""
        try:
            detail = stderr_path.read_text(encoding="utf-8", errors="replace")[-2000:].strip()
        except OSError:
            pass
        return None, detail or "Codex exec did not report a thread id"

    process_registry[thread_id] = process

    def release_process() -> None:
        process.wait()
        if process_registry.get(thread_id) is process:
            process_registry.pop(thread_id, None)

    threading.Thread(target=release_process, daemon=True, name="clideck-codex-exec-wait").start()
    return (
        AppServerResult(
            mode="exec",
            thread_id=thread_id,
            response={"stdout_path": str(stdout_path), "stderr_path": str(stderr_path)},
        ),
        None,
    )


def _resolved_local_codex_cwd(cwd: str | None, *, require_cwd: bool) -> str | None:
    if not require_cwd:
        return cwd if cwd and Path(cwd).exists() else None
    if not isinstance(cwd, str) or not cwd.strip():
        raise ValueError("Codex cwd must remain an existing absolute directory")
    configured_root = Path(cwd).expanduser()
    if not configured_root.is_absolute():
        raise ValueError("Codex cwd must remain an existing absolute directory")
    try:
        resolved_root = configured_root.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("Codex cwd must remain an existing absolute directory") from exc
    if not resolved_root.is_dir():
        raise ValueError("Codex cwd must remain an existing absolute directory")
    return str(resolved_root)


def _is_codex_thread_id(value: str | None) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        UUID(value.strip())
    except ValueError:
        return False
    return True


def _codex_app_server(app: FastAPI) -> CodexAppServerClient:
    state = _state(app)
    if state.codex_app_server is None:
        state.codex_app_server = CodexAppServerClient()
    return state.codex_app_server


def _codex_thread_missing_error(error: Exception) -> bool:
    text = str(error).casefold()
    return any(
        marker in text
        for marker in (
            "invalid session id",
            "thread not found",
            "unknown thread",
            "no thread found",
        )
    )


def _prepare_local_codex_app_server_thread(
    app: FastAPI,
    session_id: str,
    *,
    cwd: str | None,
    model: str | None,
    require_cwd: bool = False,
) -> tuple[str | None, str | None, str | None]:
    try:
        resolved_cwd = _resolved_local_codex_cwd(cwd, require_cwd=require_cwd)
    except ValueError as exc:
        return None, None, str(exc)
    client = _codex_app_server(app)
    if _is_codex_thread_id(session_id):
        try:
            return client.resume_thread(session_id, cwd=resolved_cwd), "resumed", None
        except Exception as exc:
            if not _codex_thread_missing_error(exc):
                return None, None, str(exc)
        try:
            return client.start_thread(cwd=resolved_cwd, model=model), "recreated", None
        except Exception as exc:
            return None, None, str(exc)
    try:
        return client.start_thread(cwd=resolved_cwd, model=model), "created", None
    except Exception as exc:
        return None, None, str(exc)


def _run_aris_manager_planner(
    app: FastAPI,
    project: ResearchProject,
    run: ResearchRun,
    event: ProjectEvent,
    message: str,
    *,
    enabled: bool = False,
) -> tuple[dict[str, Any] | None, str | None]:
    env_enabled = (os.environ.get("CLIDECK_RESEARCH_ARIS_MANAGER") or "").strip().casefold() in {"1", "true", "yes", "on"}
    if not enabled and not env_enabled:
        return None, None
    workspace = _local_workspace_for_project(app, project)
    try:
        effective = _research_manager_effective_policy(project, workspace)
    except ValueError as exc:
        return None, str(exc)
    cwd = effective["cwd"]
    controller_policy = _research_manager_controller_policy(project, effective)
    output_schema = _aris_manager_output_schema(run.id)
    stored_thread_id = _research_manager_thread_id(project)
    previous_terminal = _research_manager_terminal_state(app, stored_thread_id, project.aris_manager_last_turn_id)
    if isinstance(previous_terminal, dict) and previous_terminal.get("codex_error_info") in {
        "contextWindowExceeded",
        "missingAssistantResponse",
        "orphanedTurn",
    }:
        try:
            strict_cwd = _resolved_local_codex_cwd(cwd, require_cwd=True)
            thread_id = _codex_app_server(app).start_thread(
                cwd=strict_cwd,
                model=project.aris_manager_model,
            )
            transport_mode = "recreated"
            prepare_error = None
        except Exception as exc:
            thread_id, transport_mode, prepare_error = None, None, str(exc)
    else:
        thread_id, transport_mode, prepare_error = _prepare_local_codex_app_server_thread(
            app,
            stored_thread_id,
            cwd=cwd,
            model=project.aris_manager_model,
            require_cwd=True,
        )
    if prepare_error or not thread_id or not transport_mode:
        return None, prepare_error or "ARIS manager could not prepare a Codex thread"
    current_state = _compact_aris_manager_state(app, project, run)
    state_digest = _aris_manager_state_digest(current_state)
    if transport_mode in {"created", "recreated"}:
        prompt_kind = "bootstrap"
        prompt = _build_aris_manager_bootstrap_prompt(project, run, message, current_state)
    else:
        prompt_kind = "incremental"
        previous_state = _latest_aris_manager_state_snapshot(app, project.id, thread_id)
        prompt = _build_aris_manager_turn_prompt(
            project,
            run,
            message,
            state_digest=state_digest,
            state_delta=_aris_manager_state_delta(previous_state, current_state),
        )
    result, error = _send_local_codex_app_server_prompt(
        app,
        thread_id,
        prompt,
        cwd=cwd,
        model=project.aris_manager_model,
        effort=project.aris_manager_effort,
        approval_policy=effective["approval_policy"],
        sandbox_policy=deepcopy(effective["sandbox_policy"]),
        output_schema=deepcopy(output_schema),
        require_cwd=True,
        resume=False,
    )
    if error:
        return None, error
    if result is not None:
        result.mode = transport_mode
        saved_thread_id = result.thread_id or thread_id
        save_research_project(
            replace(
                project,
                aris_manager_thread_id=saved_thread_id,
                aris_manager_last_turn_id=result.turn_id or project.aris_manager_last_turn_id,
            ),
            _research_state_path(app),
        )
        if result.turn_id:
            append_project_event(
                ProjectEvent(
                    id=project_event_id(),
                    project_id=project.id,
                    run_id=run.id,
                    type="manager_turn_started",
                    source="codex_controller",
                    subject_id=result.turn_id,
                    payload={
                        "source_user_event_id": event.id,
                        "message": message,
                        "thread_id": saved_thread_id,
                        "turn_id": result.turn_id,
                        "transport_mode": transport_mode,
                        "prompt_kind": prompt_kind,
                        "state_digest": state_digest,
                        "state_snapshot": current_state,
                        "controller_policy": deepcopy(controller_policy),
                        "recovery_attempt": 0,
                    },
                ),
                _research_state_path(app),
            )
    text = _app_server_result_text(result)
    if not text:
        if result is not None and (result.thread_id or result.turn_id):
            return {
                "_pending_reconcile": True,
                "_manager_thread_id": result.thread_id,
                "_manager_turn_id": result.turn_id,
                "plan_operations": [],
                "actions": [],
            }, None
        return None, "ARIS manager returned no readable response"
    try:
        payload = _extract_manager_json_payload(text)
        if result is not None:
            payload["_manager_thread_id"] = result.thread_id
            payload["_manager_turn_id"] = result.turn_id
        return payload, None
    except ValueError as exc:
        return None, str(exc)


def _bounded_aris_manager_text(value: Any, limit: int = ARIS_MANAGER_TEXT_MAX_CHARS) -> str:
    text = str(value or "")
    if len(text) <= limit:
        return text
    marker = "...[truncated]"
    return text[: max(0, limit - len(marker))] + marker


def _sanitize_aris_manager_state_text(value: Any) -> str:
    text = str(value or "")
    text = ARIS_MANAGER_CREDENTIAL_URL.sub("[redacted]", text)
    text = ARIS_MANAGER_AUTHORIZATION.sub("[redacted]", text)
    text = ARIS_MANAGER_SECRET_ASSIGNMENT.sub("[redacted]", text)
    text = ARIS_MANAGER_TOKEN_VALUE.sub("[redacted]", text)
    text = ARIS_MANAGER_WINDOWS_PATH.sub("[path]", text)
    text = ARIS_MANAGER_UNC_PATH.sub("[path]", text)
    text = ARIS_MANAGER_POSIX_PATH.sub("[path]", text)
    return text


def _bounded_aris_manager_value(value: Any, *, depth: int = 0) -> Any:
    if depth >= 6:
        return "[truncated]"
    if isinstance(value, dict):
        bounded = {}
        for key, item in list(sorted(value.items(), key=lambda row: str(row[0])))[:ARIS_MANAGER_COLLECTION_MAX_ITEMS]:
            bounded_key = _bounded_aris_manager_text(key, 100)
            bounded[bounded_key] = (
                "[redacted]"
                if ARIS_MANAGER_SENSITIVE_KEY.search(bounded_key)
                else _bounded_aris_manager_value(item, depth=depth + 1)
            )
        return bounded
    if isinstance(value, list):
        return [
            _bounded_aris_manager_value(item, depth=depth + 1)
            for item in value[:ARIS_MANAGER_COLLECTION_MAX_ITEMS]
        ]
    if isinstance(value, str):
        return _bounded_aris_manager_text(_sanitize_aris_manager_state_text(value))
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    return _bounded_aris_manager_text(value)


def _aris_manager_state_digest(state: dict[str, Any]) -> str:
    encoded = json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _aris_manager_state_delta(previous: Any, current: Any) -> Any:
    if previous == current:
        return {}
    if isinstance(previous, dict) and isinstance(current, dict):
        delta: dict[str, Any] = {}
        for key in sorted(set(previous) | set(current)):
            if key not in current:
                delta[key] = None
                continue
            if key not in previous:
                delta[key] = current[key]
                continue
            changed = _aris_manager_state_delta(previous[key], current[key])
            if changed != {}:
                delta[key] = changed
        return delta
    return current


def _compact_aris_manager_resource_candidates(packets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for packet in packets:
        if not isinstance(packet, dict):
            continue
        server_id = _bounded_aris_manager_text(packet.get("server_id"), 120)
        inventory_revision = _bounded_aris_manager_text(packet.get("inventory_revision"), 160)
        for packet_key, default_kind in (
            ("code_candidates", "code"),
            ("environment_candidates", "environment"),
            ("dataset_candidates", "dataset"),
        ):
            rows = packet.get(packet_key)
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                    continue
                kind = _bounded_aris_manager_text(row.get("kind") or default_kind, 40)
                score = row.get("score")
                score_value = float(score) if isinstance(score, (int, float)) else 0.0
                evidence = row.get("evidence") if isinstance(row.get("evidence"), list) else []
                candidates.append(
                    {
                        "id": _bounded_aris_manager_text(row["id"], 160),
                        "kind": kind,
                        "server_id": server_id,
                        "inventory_revision": inventory_revision,
                        "score": score_value,
                        "display_name": _bounded_aris_manager_text(
                            row.get("display_name") or row.get("name") or row.get("label") or row["id"],
                            160,
                        ),
                        "evidence": [
                            _bounded_aris_manager_text(_sanitize_aris_manager_state_text(item), 180)
                            for item in evidence[:2]
                        ],
                    }
                )
    selected: list[dict[str, Any]] = []
    for kind in sorted({row["kind"] for row in candidates}):
        rows = [row for row in candidates if row["kind"] == kind]
        rows.sort(key=lambda row: (-row["score"], row["id"]))
        selected.extend(rows[:ARIS_MANAGER_RESOURCE_CANDIDATES_PER_KIND])
    return selected


def _compact_aris_manager_rows(
    rows: Any,
    fields: tuple[str, ...],
    *,
    limit: int = 12,
) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        return []
    projected = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        item = {
            field: _bounded_aris_manager_value(row[field])
            for field in fields
            if field in row and row[field] not in (None, "", [])
        }
        if item:
            projected.append(item)
    return projected[-limit:]


def _compact_aris_manager_state(
    app: FastAPI,
    project: ResearchProject,
    run: ResearchRun,
) -> dict[str, Any]:
    memory = _project_memory_payload(app, project)["memory"]
    action_rows = memory.get("action_ledger") if isinstance(memory.get("action_ledger"), list) else []
    pending_actions = [row for row in action_rows if isinstance(row, dict) and row.get("status") == "pending"]
    running_actions = [row for row in action_rows if isinstance(row, dict) and row.get("status") == "running"]
    bindings = _compact_aris_manager_rows(
        memory.get("resource_bindings"),
        (
            "server_id",
            "status",
            "version",
            "code_candidate_id",
            "environment_candidate_id",
            "dataset_candidate_ids",
            "confidence",
            "reason",
        ),
    )
    state = {
        "project": {"id": project.id, "title": project.title},
        "run": {"id": run.id, "title": run.title, "objective": run.objective, "status": run.status},
        "intent": project.intent.to_dict(),
        "workflow": _bounded_aris_manager_value(memory.get("aris_workflow") or {}),
        "loop_status": _bounded_aris_manager_value(memory.get("loop_status") or {}),
        "pending_actions": _compact_aris_manager_rows(
            pending_actions,
            ("id", "action", "title", "reason", "server_id", "shard_id", "risk", "status"),
        ),
        "running_actions": _compact_aris_manager_rows(
            running_actions,
            (
                "id",
                "action",
                "title",
                "reason",
                "server_id",
                "shard_id",
                "risk",
                "status",
                "overnight_attempt_id",
            ),
        ),
        "server_readiness": _compact_aris_manager_rows(
            memory.get("server_memory"),
            ("server_id", "label", "online", "status", "code_status", "data_status", "env_status", "smoke_status", "last_error"),
        ),
        "resource_planning": {
            "ready_servers": _compact_aris_manager_rows(
                (memory.get("resource_planning") or {}).get("ready_servers")
                if isinstance(memory.get("resource_planning"), dict)
                else [],
                ("server_id", "label", "status", "gpu_count", "gpu_free_mb", "disk_free_gb"),
                limit=8,
            ),
            "blocked_servers": _compact_aris_manager_rows(
                (memory.get("resource_planning") or {}).get("blocked_servers")
                if isinstance(memory.get("resource_planning"), dict)
                else [],
                ("server_id", "label", "status", "reason", "code_status", "data_status", "env_status", "smoke_status"),
                limit=8,
            ),
        },
        "resource_bindings": bindings,
        "resource_candidates": _compact_aris_manager_resource_candidates(
            memory.get("resource_candidate_packets")
            if isinstance(memory.get("resource_candidate_packets"), list)
            else []
        ),
        "analysis": _compact_aris_manager_rows(
            memory.get("analysis_memory"),
            ("shard_id", "summary", "status", "claim_supported", "recommended_next_step"),
            limit=6,
        ),
        "completions": _compact_aris_manager_rows(
            memory.get("completion_memory"),
            ("shard_id", "title", "status", "artifact_status", "summary"),
            limit=6,
        ),
    }
    return _bounded_aris_manager_value(state)


def _latest_aris_manager_state_snapshot(
    app: FastAPI,
    project_id: str,
    thread_id: str,
) -> dict[str, Any]:
    for event in reversed(load_project_events(project_id, _research_state_path(app))):
        if event.type != "manager_turn_started":
            continue
        if event.payload.get("thread_id") != thread_id:
            continue
        snapshot = event.payload.get("state_snapshot")
        if isinstance(snapshot, dict):
            return snapshot
    return {}


def _aris_manager_response_schema(run_id: str) -> dict[str, Any]:
    return {
        "assistant_summary": "short user-facing response",
        "manager_stage": "project_status | paper_understanding | baseline_reproduction | idea_discovery | experiment_planning | running | analysis",
        "workflow_phase": "current or next ARIS workflow phase",
        "workflow_gate": "current or next ARIS workflow gate",
        "resource_binding_decisions": [
            {
                "server_id": "listed server id",
                "code_candidate_id": "listed candidate id or null",
                "environment_candidate_id": "listed candidate id or null",
                "dataset_candidate_ids": [],
                "confidence": 0.0,
                "reason": "short reason",
            }
        ],
        "plan_operations": [
            {"op": "update_intent", "path": "/direction", "value": "research direction"},
            {
                "op": "create_or_update_shard",
                "shard": {
                    "id": "stable-shard-id",
                    "run_id": run_id,
                    "title": "worker task title",
                    "phase": "research_lit | idea_discovery | experiment_plan | experiment_bridge | analysis",
                    "status": "draft",
                    "risk": "low | medium | high",
                    "server_id": None,
                    "screen_session": None,
                    "remote_cwd": None,
                    "prompt": "concrete ARIS/Codex worker instructions",
                    "expected_artifacts": ["path/to/report.md"],
                    "depends_on": [],
                    "resource_request": {
                        "kind": "experiment",
                        "gpu": "none | preferred | required",
                        "min_vram_gb": None,
                        "estimated_hours": None,
                        "exclusive_gpu": False,
                        "preferred_tags": [],
                        "avoid_tags": [],
                        "min_disk_free_gb": 5,
                    },
                    "artifact_status": None,
                    "last_error": None,
                    "permission_profile": None,
                    "hard_confirmations": [],
                },
            },
        ],
        "actions": [
            {
                "action": "probe_resources | prepare_server | schedule | monitor | collect_artifacts | analyze_results | plan_followups",
                "title": "action title",
                "reason": "short reason",
                "server_id": None,
                "shard_id": None,
                "risk": "low | medium | high",
                "requires_confirmation": True,
                "safe_auto": False,
                "plan_operations": [],
            }
        ],
        "local_work": None,
    }


def _aris_manager_output_schema(run_id: str) -> dict[str, Any]:
    resource_request = {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "maxLength": 120},
            "gpu": {"type": "string", "enum": ["none", "preferred", "required"]},
            "min_vram_gb": {"type": ["integer", "null"], "minimum": 1},
            "estimated_hours": {"type": ["number", "null"], "exclusiveMinimum": 0},
            "exclusive_gpu": {"type": "boolean"},
            "preferred_tags": {
                "type": "array",
                "maxItems": 30,
                "items": {"type": "string", "maxLength": 120},
            },
            "avoid_tags": {
                "type": "array",
                "maxItems": 30,
                "items": {"type": "string", "maxLength": 120},
            },
            "min_disk_free_gb": {"type": "integer", "minimum": 1},
        },
        "required": [
            "kind",
            "gpu",
            "min_vram_gb",
            "estimated_hours",
            "exclusive_gpu",
            "preferred_tags",
            "avoid_tags",
            "min_disk_free_gb",
        ],
        "additionalProperties": False,
    }
    shard = {
        "type": "object",
        "properties": {
            "id": {"type": "string", "maxLength": 200},
            "run_id": {"type": "string", "const": run_id},
            "title": {"type": "string", "maxLength": 500},
            "phase": {"type": "string", "maxLength": 120},
            "status": {"type": "string", "maxLength": 80},
            "risk": {"type": "string", "enum": ["low", "medium", "high"]},
            "server_id": {"type": ["string", "null"], "maxLength": 200},
            "screen_session": {"type": ["string", "null"], "maxLength": 300},
            "remote_cwd": {"type": ["string", "null"], "maxLength": 500},
            "prompt": {"type": "string", "maxLength": 12000},
            "expected_artifacts": {
                "type": "array",
                "maxItems": 50,
                "items": {"type": "string", "maxLength": 500},
            },
            "depends_on": {
                "type": "array",
                "maxItems": 50,
                "items": {"type": "string", "maxLength": 200},
            },
            "resource_request": resource_request,
            "artifact_status": {"type": ["string", "null"], "maxLength": 80},
            "last_error": {"type": ["string", "null"], "maxLength": 2000},
            "permission_profile": {"type": ["string", "null"], "maxLength": 120},
            "hard_confirmations": {
                "type": "array",
                "maxItems": 30,
                "items": {"type": "string", "maxLength": 500},
            },
        },
        "required": [
            "id",
            "run_id",
            "title",
            "phase",
            "status",
            "risk",
            "server_id",
            "screen_session",
            "remote_cwd",
            "prompt",
            "expected_artifacts",
            "depends_on",
            "resource_request",
            "artifact_status",
            "last_error",
            "permission_profile",
            "hard_confirmations",
        ],
        "additionalProperties": False,
    }
    plan_operation = {
        "anyOf": [
            {
                "type": "object",
                "properties": {
                    "op": {"type": "string", "const": "update_intent"},
                    "path": {
                        "type": "string",
                        "enum": ["/direction", "/constraints/-", "/preferred_workflows/-", "/open_questions/-"],
                    },
                    "value": {"type": "string", "maxLength": 4000},
                },
                "required": ["op", "path", "value"],
                "additionalProperties": False,
            },
            {
                "type": "object",
                "properties": {
                    "op": {"type": "string", "const": "create_or_update_shard"},
                    "shard": shard,
                },
                "required": ["op", "shard"],
                "additionalProperties": False,
            },
        ],
    }
    action = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": sorted(ARIS_MANAGER_ACTIONS)},
            "title": {"type": "string", "maxLength": 500},
            "reason": {"type": "string", "maxLength": 2000},
            "server_id": {"type": ["string", "null"], "maxLength": 200},
            "shard_id": {"type": ["string", "null"], "maxLength": 200},
            "risk": {"type": "string", "enum": ["low", "medium", "high"]},
            "requires_confirmation": {"type": "boolean"},
            "safe_auto": {"type": "boolean"},
            "plan_operations": {
                "type": "array",
                "maxItems": 100,
                "items": plan_operation,
            },
        },
        "required": [
            "action",
            "title",
            "reason",
            "server_id",
            "shard_id",
            "risk",
            "requires_confirmation",
            "safe_auto",
            "plan_operations",
        ],
        "additionalProperties": False,
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {
            "assistant_summary": {"type": "string", "maxLength": 4000},
            "manager_stage": {"type": "string", "maxLength": 120},
            "workflow_phase": {"type": "string", "maxLength": 200},
            "workflow_gate": {"type": "string", "maxLength": 200},
            "resource_binding_decisions": {
                "type": "array",
                "maxItems": 100,
                "items": {
                    "type": "object",
                    "properties": {
                        "server_id": {"type": "string", "maxLength": 200},
                        "code_candidate_id": {"type": ["string", "null"], "maxLength": 300},
                        "environment_candidate_id": {"type": ["string", "null"], "maxLength": 300},
                        "dataset_candidate_ids": {
                            "type": "array",
                            "maxItems": 50,
                            "items": {"type": "string", "maxLength": 300},
                        },
                        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                        "reason": {"type": "string", "maxLength": 2000},
                    },
                    "required": [
                        "server_id",
                        "code_candidate_id",
                        "environment_candidate_id",
                        "dataset_candidate_ids",
                        "confidence",
                        "reason",
                    ],
                    "additionalProperties": False,
                },
            },
            "plan_operations": {
                "type": "array",
                "maxItems": 100,
                "items": plan_operation,
            },
            "actions": {"type": "array", "maxItems": 100, "items": action},
            "local_work": {
                "type": ["object", "null"],
                "properties": {
                    "summary": {"type": "string", "maxLength": 2000},
                    "files_changed": {
                        "type": "array",
                        "maxItems": 50,
                        "items": {"type": "string", "maxLength": 300},
                    },
                    "checks_run": {
                        "type": "array",
                        "maxItems": 30,
                        "items": {"type": "string", "maxLength": 500},
                    },
                    "next_remote_work": {
                        "type": "array",
                        "maxItems": 20,
                        "items": {"type": "string", "maxLength": 160},
                    },
                },
                "required": ["summary", "files_changed", "checks_run", "next_remote_work"],
                "additionalProperties": False,
            },
        },
        "required": [
            "assistant_summary",
            "manager_stage",
            "workflow_phase",
            "workflow_gate",
            "resource_binding_decisions",
            "plan_operations",
            "actions",
            "local_work",
        ],
        "additionalProperties": False,
    }


def _aris_manager_prompt_payload(
    project: ResearchProject,
    run: ResearchRun,
    message: str,
    **context: Any,
) -> dict[str, Any]:
    return {
        "project_id": _bounded_aris_manager_text(project.id, 160),
        "project_title": _bounded_aris_manager_text(project.title, 240),
        "run_id": _bounded_aris_manager_text(run.id, 160),
        "run_title": _bounded_aris_manager_text(run.title, 240),
        "user_message": _bounded_aris_manager_text(message, ARIS_MANAGER_USER_MESSAGE_MAX_CHARS),
        **context,
    }


def _render_bounded_aris_manager_prompt(parts: list[str], payload: dict[str, Any]) -> str:
    prompt = "\n".join([*parts, json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)])
    if len(prompt) > ARIS_MANAGER_PROMPT_MAX_CHARS:
        raise ValueError(
            f"ARIS manager prompt exceeds {ARIS_MANAGER_PROMPT_MAX_CHARS} characters after deterministic compaction"
        )
    return prompt


def _build_aris_manager_bootstrap_prompt(
    project: ResearchProject,
    run: ResearchRun,
    message: str,
    state_snapshot: dict[str, Any],
    *,
    effective_access_mode: str | None = None,
) -> str:
    bounded_state = _bounded_aris_manager_value(state_snapshot)
    payload = _aris_manager_prompt_payload(
        project,
        run,
        message,
        state_digest=_aris_manager_state_digest(bounded_state),
        state_snapshot=bounded_state,
    )
    local_policy = (
        "Under the current Codex policy, you may read, edit, and run bounded local checks in the bound workspace "
        "as permitted by that policy."
    )
    remote_policy = (
        "Route GPU training or evaluation, large dataset work, long-running jobs, and parallel experiments to "
        "structured CliDeck shards/actions; never launch remote work directly."
    )
    full_access_policy = (
        "For full_access, server-only routing is advisory at the enforcement layer, but you must still follow it "
        "behaviorally."
    )
    policy_lines = [local_policy, remote_policy]
    access_mode = effective_access_mode or project.aris_manager_access_mode
    if access_mode == "full_access":
        policy_lines.append(full_access_policy)
    return _render_bounded_aris_manager_prompt(
        [
            "You are the ARIS Manager for a CliDeck Research Terminal project.",
            "Act as the persistent research-process controller across paper understanding, baseline reproduction, idea discovery, experiments, analysis, and replanning.",
            "Use ARIS workflows when useful: research-lit, idea-discovery, research-refine, experiment-plan, experiment-bridge, experiment-queue, monitor-experiment, analyze-results, result-to-claim, research-review.",
            "Treat CliDeck orchestration state as authoritative.",
            *policy_lines,
            "Return candidate IDs exactly as supplied; do not invent IDs, expose raw paths, dispatch work directly, or claim scientific success.",
            "An accepted resource binding is already resolved. Do not ask the user to reconfirm its code or environment location unless CliDeck marks it stale, ambiguous, or unavailable.",
            "Do not duplicate actions listed in running_actions; wait for their current overnight_attempt_id to finish or fail.",
            "For status or clarification questions, answer naturally in assistant_summary and leave plan_operations empty unless project state must change.",
            "Return only raw JSON, or one json fenced block, matching this schema:",
            json.dumps(_aris_manager_response_schema(run.id), ensure_ascii=False, indent=2),
            "Bootstrap context:",
        ],
        payload,
    )


def _build_aris_manager_turn_prompt(
    project: ResearchProject,
    run: ResearchRun,
    message: str,
    *,
    state_digest: str,
    state_delta: dict[str, Any],
) -> str:
    payload = _aris_manager_prompt_payload(
        project,
        run,
        message,
        state_digest=_bounded_aris_manager_text(state_digest, 128),
        state_delta=_bounded_aris_manager_value(state_delta),
    )
    policy_lines = [
        "Under the current Codex policy, you may read, edit, and run bounded local checks in the bound workspace as permitted by that policy.",
        "Route GPU training or evaluation, large dataset work, long-running jobs, and parallel experiments to structured CliDeck shards/actions; never launch remote work directly.",
    ]
    if project.aris_manager_access_mode == "full_access":
        policy_lines.append(
            "For full_access, server-only routing is advisory at the enforcement layer, but you must still follow it behaviorally."
        )
    return _render_bounded_aris_manager_prompt(
        [
            "Continue the same CliDeck research conversation.",
            "Apply only the supplied authoritative state delta, then return the established structured JSON envelope.",
            *policy_lines,
            "Treat accepted resource bindings as resolved; do not ask the user to reconfirm them unless CliDeck marks them stale, ambiguous, or unavailable.",
            "Do not duplicate actions listed in running_actions; wait for their current overnight_attempt_id to finish or fail.",
            "Do not invent resource candidate IDs or dispatch work directly.",
            "Current turn:",
        ],
        payload,
    )


def _build_aris_manager_prompt(
    app: FastAPI,
    project: ResearchProject,
    run: ResearchRun,
    event: ProjectEvent,
    message: str,
) -> str:
    memory = _project_memory_payload(app, project)["memory"]
    controller_context = _aris_manager_controller_context(app, project, memory)
    context = {
        "project": project.to_dict(),
        "run": run.to_dict(),
        "event": event.to_dict(),
        "message": message,
        "memory": memory,
        "controller_context": controller_context,
        "enabled_servers": [server.to_public_dict() for server in load_research_servers(_research_servers_path(app)) if server.enabled],
        "aris_inventory": _aris_inventory(),
    }
    schema = {
        "assistant_summary": "short user-facing response",
        "manager_stage": "project_status | paper_understanding | baseline_reproduction | idea_discovery | experiment_planning | running | analysis",
        "workflow_phase": "copy or refine controller_context.aris_workflow.phase",
        "workflow_gate": "copy or refine controller_context.aris_workflow.gate",
        "resource_binding_decisions": [
            {
                "server_id": "listed server id",
                "code_candidate_id": "candidate id from controller_context.resource_candidate_packets",
                "environment_candidate_id": "optional listed environment candidate id",
                "dataset_candidate_ids": ["optional listed dataset candidate ids"],
                "confidence": 0.0,
                "reason": "why these listed candidates fit this project",
            }
        ],
        "plan_operations": [
            {"op": "update_intent", "path": "/direction", "value": "research direction"},
            {"op": "update_intent", "path": "/constraints/-", "value": "constraint"},
            {"op": "update_intent", "path": "/preferred_workflows/-", "value": "research-pipeline"},
            {"op": "update_intent", "path": "/open_questions/-", "value": "open question"},
            {
                "op": "create_or_update_shard",
                "shard": {
                    "id": "stable-shard-id",
                    "run_id": run.id,
                    "title": "worker task title",
                    "phase": "research_lit | idea_discovery | experiment_plan | experiment_bridge | analysis",
                    "status": "draft",
                    "risk": "low | medium | high",
                    "prompt": "concrete ARIS/Codex worker instructions",
                    "expected_artifacts": ["path/to/report.md"],
                    "depends_on": [],
                    "resource_request": {
                        "kind": "literature | idea | experiment | analysis",
                        "gpu": "none | preferred | required",
                        "estimated_hours": 1,
                        "preferred_tags": [],
                        "avoid_tags": [],
                        "min_disk_free_gb": 5,
                    },
                },
            },
        ],
        "actions": [
            {
                "action": "probe_resources | prepare_server | schedule | monitor | collect_artifacts | analyze_results | plan_followups",
                "title": "action title",
                "reason": "why this is the next orchestration action",
                "server_id": "optional server id",
                "shard_id": "optional shard id",
                "risk": "low | medium | high",
                "requires_confirmation": True,
                "plan_operations": "optional for plan_followups; same objects as top-level plan_operations, applied only after confirmation",
            }
        ],
    }
    return "\n".join(
        [
            "You are the ARIS Manager for a CliDeck Research Terminal project.",
            "Manage the research process as the local controller: understand papers/repos, plan baseline reproduction, discover ideas, refine experiments, monitor workers, collect artifacts, and decide next safe orchestration intents.",
            "Use ARIS workflow names when useful: research-lit, idea-discovery, research-refine, experiment-plan, experiment-bridge, experiment-queue, monitor-experiment, analyze-results, result-to-claim, research-review.",
            "Keep the project aligned to controller_context.aris_workflow: return workflow_phase and workflow_gate, and make plan/actions advance that ARIS phase instead of skipping gates.",
            "This is a normal multi-turn project conversation. If the user asks for status, explanation, or clarification, answer in assistant_summary and return plan_operations: [] unless a concrete project state change is needed.",
            "Use actions only as orchestration intents for CliDeck to show or confirm. Allowed actions are probe_resources, prepare_server, schedule, monitor, collect_artifacts, analyze_results, and plan_followups.",
            "For plan_followups actions, you may include action.plan_operations with proposed follow-up shards derived from analysis_memory; CliDeck applies them only after the user confirms the action.",
            "Resource-aware follow-up planning: before proposing experiment shards, inspect controller_context.resource_planning, prefer ready_servers for concrete server_id assignments, use blocked_servers for repair/prepare actions, and leave server_id empty when fit is uncertain.",
            "Resource binding: inspect controller_context.resource_bindings and controller_context.resource_candidate_packets. Return candidate IDs from those packets when recommending a match. Do not return raw resource paths or invent candidates; CliDeck resolves and validates every candidate ID.",
            "You may inspect the bound local workspace with read-only file and search commands when the user asks you to understand the project, code, paper, or current research direction.",
            "Do not mutate files or project state during inspection, dispatch jobs directly, run mutating commands, or claim scientific success. CliDeck will validate your JSON and enforce permissions.",
            "An accepted resource binding is already resolved. Do not ask the user to reconfirm its code or environment location unless CliDeck marks it stale, ambiguous, or unavailable.",
            "Return only raw JSON, or a single ```json fenced block, matching this schema:",
            json.dumps(schema, ensure_ascii=False, indent=2),
            "Current project context:",
            json.dumps(context, ensure_ascii=False, indent=2),
        ]
    )


def _aris_manager_controller_context(app: FastAPI, project: ResearchProject, memory: dict[str, Any]) -> dict[str, Any]:
    thread_id = _research_manager_thread_id(project)
    action_rows = memory.get("action_ledger") if isinstance(memory.get("action_ledger"), list) else []
    dispatch_rows = memory.get("dispatch_ledger") if isinstance(memory.get("dispatch_ledger"), list) else []
    completion_rows = memory.get("completion_memory") if isinstance(memory.get("completion_memory"), list) else []
    suggested_next_actions = _aris_manager_suggested_next_actions(app, project)
    pending_actions = [
        row for row in action_rows if isinstance(row, dict) and row.get("status") == "pending"
    ]
    running_actions = [
        row for row in action_rows if isinstance(row, dict) and row.get("status") == "running"
    ]
    blocked_or_uncollected = [
        row
        for row in dispatch_rows
        if isinstance(row, dict)
        and (
            row.get("status") in {"blocked", "failed", "completed"}
            or row.get("artifact_status") in {"not_collected", "failed", "partial"}
        )
    ]
    return {
        "recent_messages": memory.get("recent_messages") if isinstance(memory.get("recent_messages"), list) else [],
        "recent_events": memory.get("recent_events") if isinstance(memory.get("recent_events"), list) else [],
        "pending_actions": pending_actions[-20:],
        "running_actions": running_actions[-20:],
        "blocked_or_uncollected_shards": blocked_or_uncollected[-20:],
        "server_memory": memory.get("server_memory") if isinstance(memory.get("server_memory"), list) else [],
        "resource_planning": memory.get("resource_planning") if isinstance(memory.get("resource_planning"), dict) else {},
        "resource_bindings": memory.get("resource_bindings") if isinstance(memory.get("resource_bindings"), list) else [],
        "resource_candidate_packets": memory.get("resource_candidate_packets")
        if isinstance(memory.get("resource_candidate_packets"), list)
        else [],
        "dataset_memory": memory.get("dataset_memory") if isinstance(memory.get("dataset_memory"), list) else [],
        "artifact_memory": memory.get("artifact_memory") if isinstance(memory.get("artifact_memory"), list) else [],
        "analysis_memory": memory.get("analysis_memory") if isinstance(memory.get("analysis_memory"), list) else [],
        "completion_memory": completion_rows[-20:],
        "loop_status": memory.get("loop_status") if isinstance(memory.get("loop_status"), dict) else {},
        "aris_workflow": memory.get("aris_workflow") if isinstance(memory.get("aris_workflow"), dict) else {},
        "suggested_next_actions": suggested_next_actions[:10],
        "approvals": _research_manager_approvals(app, thread_id),
        "timeline": _research_manager_timeline(app, thread_id, limit=20),
    }


def _aris_manager_suggested_next_actions(app: FastAPI, project: ResearchProject) -> list[dict[str, Any]]:
    if not project.active_run_id:
        return []
    run = next((row for row in load_research_runs(_research_state_path(app)) if row.id == project.active_run_id), None)
    if run is None:
        return []
    shards = load_research_shards(run.id, _research_state_path(app))
    research_servers = load_research_servers(_research_servers_path(app))
    snapshots = latest_resource_snapshots(
        _research_state_path(app),
        ttl_seconds=RESEARCH_RESOURCE_SNAPSHOT_TTL_SECONDS,
    )
    readiness = load_server_readiness(project.id, _research_state_path(app))
    decisions = schedule_research_shards(run, shards, research_servers, snapshots, readiness)
    memory = _project_memory_payload(app, project)["memory"]
    return build_research_next_actions(
        project=project,
        run=run,
        shards=shards,
        servers=research_servers,
        resource_snapshots=snapshots,
        readiness=readiness,
        dispatch_decisions=decisions,
        analysis_memory=memory.get("analysis_memory") if isinstance(memory.get("analysis_memory"), list) else [],
    )


def _aris_manager_thread_id(project: ResearchProject) -> str:
    return f"research-manager-{slugify(project.id, 'project')}"


def _ensure_research_manager_thread(app: FastAPI, project: ResearchProject) -> ResearchProject:
    thread_id = project.aris_manager_thread_id or _aris_manager_thread_id(project)
    if project.aris_manager_thread_id == thread_id:
        return project
    return save_research_project(
        replace(project, aris_manager_thread_id=thread_id),
        _research_state_path(app),
    )


def _research_manager_thread_id(project: ResearchProject) -> str:
    return project.aris_manager_thread_id or _aris_manager_thread_id(project)


def _research_manager_payload(
    app: FastAPI,
    project: ResearchProject,
    *,
    approvals: list[dict[str, Any]] | None = None,
    timeline: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    thread_id = _research_manager_thread_id(project)
    workspace = _local_workspace_for_project(app, project)
    cwd = workspace.local_root if workspace else None
    active_turn_id = _research_manager_active_turn_id(app, project)
    approvals_payload = _research_manager_approvals(app, thread_id) if approvals is None else approvals
    manager_status = "running" if active_turn_id else "ready"
    if not active_turn_id and project.aris_manager_last_turn_id:
        terminal = _research_manager_terminal_state(app, thread_id, project.aris_manager_last_turn_id)
        if _manager_failure_event(app, project.id, thread_id, project.aris_manager_last_turn_id) is not None:
            manager_status = "failed"
        elif _manager_turn_was_reconciled(app, project.id, thread_id, project.aris_manager_last_turn_id):
            manager_status = "reconciled"
        elif isinstance(terminal, dict):
            terminal_status = str(terminal.get("status") or "")
            manager_status = {
                "inProgress": "running",
                "completed": "pending_reconcile",
                "interrupted": "interrupted",
                "failed": "failed",
            }.get(terminal_status, manager_status)
    if approvals_payload:
        manager_status = "waiting_approval"
    return {
        "mode": "codex_app_server",
        "thread_id": thread_id,
        "last_turn_id": project.aris_manager_last_turn_id,
        "model": project.aris_manager_model,
        "effort": project.aris_manager_effort,
        "active": bool(active_turn_id),
        "active_turn_id": active_turn_id,
        "status": manager_status,
        "cwd": cwd,
        "resume_command": _render_local_codex_resume_command(cwd, thread_id),
        "approvals": approvals_payload,
        "timeline": _research_manager_timeline(app, thread_id, limit=20) if timeline is None else timeline,
    }


def _research_manager_effective_policy(
    project: ResearchProject,
    workspace: LocalWorkspace | None,
) -> dict[str, Any]:
    if workspace is None:
        raise ValueError("select a valid local project before starting the research manager")
    configured_root = Path(workspace.local_root).expanduser()
    if not configured_root.is_absolute():
        raise ValueError("select a valid local project with an existing absolute directory")
    try:
        resolved_root = configured_root.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("select a valid local project with an existing absolute directory") from exc
    if not resolved_root.is_dir():
        raise ValueError("select a valid local project with an existing absolute directory")
    normalized_root = Path(os.path.abspath(os.fspath(configured_root)))
    if os.path.normcase(str(normalized_root)) != os.path.normcase(str(resolved_root)):
        raise ValueError("select a project directory that is not redirected by a symbolic link or junction")

    sandbox_by_access_mode = {
        "read_only": {"type": "readOnly", "networkAccess": False},
        "workspace_write": {
            "type": "workspaceWrite",
            "writableRoots": [str(resolved_root)],
            "networkAccess": False,
            "excludeTmpdirEnvVar": True,
            "excludeSlashTmp": True,
        },
        "full_access": {"type": "dangerFullAccess"},
    }
    approval_by_policy = {
        "untrusted": "untrusted",
        "on_request": "on-request",
        "never": "never",
    }
    try:
        return {
            "cwd": str(resolved_root),
            "approval_policy": approval_by_policy[project.aris_manager_approval_policy],
            "sandbox_policy": deepcopy(sandbox_by_access_mode[project.aris_manager_access_mode]),
        }
    except KeyError as exc:
        raise ValueError("research manager access_mode or approval_policy is invalid") from exc


def _research_manager_controller_policy(
    project: ResearchProject,
    effective: dict[str, Any],
) -> dict[str, Any]:
    return {
        "access_mode": project.aris_manager_access_mode,
        "approval_policy": project.aris_manager_approval_policy,
        "cwd": effective["cwd"],
        "sandbox_policy": deepcopy(effective["sandbox_policy"]),
        "app_server_approval_policy": deepcopy(effective["approval_policy"]),
    }


def _research_manager_recovery_policy(
    app: FastAPI,
    project: ResearchProject,
    started_event: ProjectEvent,
) -> dict[str, Any]:
    recorded = started_event.payload.get("controller_policy")
    if isinstance(recorded, dict):
        policy = deepcopy(recorded)
        cwd = policy.get("cwd")
        if not isinstance(cwd, str) or not cwd.strip():
            raise ValueError("recorded cwd is missing")
        configured_root = Path(cwd).expanduser()
        if not configured_root.is_absolute():
            raise ValueError("recorded cwd must be an absolute existing directory")
        try:
            resolved_root = configured_root.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ValueError("recorded cwd must be an absolute existing directory") from exc
        if not resolved_root.is_dir():
            raise ValueError("recorded cwd must be an absolute existing directory")
        if not isinstance(policy.get("sandbox_policy"), dict):
            raise ValueError("recorded controller policy is missing sandbox_policy")
        approval_policy = policy.get("app_server_approval_policy")
        if not isinstance(approval_policy, (str, dict)):
            raise ValueError("recorded controller policy is missing app_server_approval_policy")
        return policy

    workspace = _local_workspace_for_project(app, project)
    effective = _research_manager_effective_policy(project, workspace)
    return _research_manager_controller_policy(project, effective)


def _research_manager_turn_started_epoch(
    app: FastAPI,
    project_id: str,
    thread_id: str,
    turn_id: str,
) -> float:
    for event in reversed(load_project_events(project_id, _research_state_path(app))):
        if event.type != "manager_turn_started" or event.subject_id != turn_id:
            continue
        event_thread_id = event.payload.get("thread_id")
        if isinstance(event_thread_id, str) and event_thread_id != thread_id:
            continue
        return _iso_epoch(event.created_at)
    return 0.0


def _research_manager_turn_has_notifications(client: Any, thread_id: str, turn_id: str) -> bool:
    if not hasattr(client, "notifications"):
        return True
    try:
        notifications = client.notifications()
    except Exception:
        return True
    for notification in notifications:
        if not isinstance(notification, dict):
            continue
        params = notification.get("params") if isinstance(notification.get("params"), dict) else {}
        if params.get("threadId") != thread_id:
            continue
        turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
        notification_turn_id = params.get("turnId") or turn.get("id")
        if notification_turn_id == turn_id:
            return True
    return False


def _research_manager_active_turn_id(app: FastAPI, project: ResearchProject) -> str | None:
    client = _state(app).codex_app_server
    if client is None:
        try:
            client = _codex_app_server(app)
            if _state(app).codex_app_server is None:
                _state(app).codex_app_server = client
        except Exception:
            client = None
    active_turn_id = None
    if client is not None and hasattr(client, "active_turn"):
        try:
            active_turn_id = client.active_turn(_research_manager_thread_id(project))
        except Exception:
            active_turn_id = None
    last_turn_id = project.aris_manager_last_turn_id
    thread_id = _research_manager_thread_id(project)
    persisted = _research_manager_terminal_state(app, thread_id, last_turn_id)
    persisted_status = persisted.get("status") if isinstance(persisted, dict) else None
    if persisted_status == "inProgress":
        return last_turn_id
    if (
        active_turn_id in {None, last_turn_id}
        and persisted is None
        and isinstance(last_turn_id, str)
        and hasattr(client, "mark_turn_failed")
        and not _research_manager_turn_has_notifications(client, thread_id, last_turn_id)
    ):
        started_at = _research_manager_turn_started_epoch(app, project.id, thread_id, last_turn_id)
        if started_at and time.time() - started_at >= RESEARCH_MANAGER_ORPHANED_TURN_GRACE_SECONDS:
            client.mark_turn_failed(
                thread_id,
                last_turn_id,
                message="Codex app-server lost the active turn before it produced any events.",
                codex_error_info="orphanedTurn",
            )
            return None
    authoritative_terminal = persisted_status in {"interrupted", "failed"} or (
        persisted_status == "completed"
        and bool(_research_manager_rows_from_turn_state(thread_id, last_turn_id, persisted))
    )
    if (
        isinstance(active_turn_id, str)
        and active_turn_id
        and not (active_turn_id == last_turn_id and authoritative_terminal)
    ):
        return active_turn_id
    return None


def _research_manager_model_payload(row: dict[str, Any]) -> dict[str, Any]:
    supported = row.get("supportedReasoningEfforts")
    efforts = []
    if isinstance(supported, list):
        for option in supported:
            if not isinstance(option, dict):
                continue
            effort = option.get("reasoningEffort")
            if not isinstance(effort, str) or not effort:
                continue
            description = option.get("description")
            efforts.append(
                {
                    "effort": effort,
                    "description": description if isinstance(description, str) else "",
                }
            )
    model = row.get("model")
    model_id = row.get("id")
    display_name = row.get("displayName")
    description = row.get("description")
    default_effort = row.get("defaultReasoningEffort")
    return {
        "id": model_id if isinstance(model_id, str) else "",
        "model": model if isinstance(model, str) else "",
        "display_name": display_name if isinstance(display_name, str) else "",
        "description": description if isinstance(description, str) else "",
        "is_default": row.get("isDefault") is True,
        "default_effort": default_effort if isinstance(default_effort, str) else "",
        "supported_efforts": efforts,
    }


def _research_manager_models_payload(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    models = []
    seen = set()
    for row in [*rows, *RESEARCH_MANAGER_SUPPLEMENTAL_MODELS]:
        payload = _research_manager_model_payload(row)
        model = payload["model"] or payload["id"]
        if not model or model in seen:
            continue
        seen.add(model)
        models.append(payload)
    return models


def _research_manager_approvals(app: FastAPI, thread_id: str) -> list[dict[str, Any]]:
    client = _state(app).codex_app_server
    if client is None:
        return []
    return client.pending_approvals(thread_id)


def _research_manager_timeline(app: FastAPI, thread_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    client = _state(app).codex_app_server
    if client is None or not hasattr(client, "notifications"):
        return []
    try:
        notifications = client.notifications()
    except Exception:
        return []
    rows = [
        row
        for row in (_research_manager_timeline_row(item) for item in notifications)
        if row is not None and row.get("thread_id") == thread_id
    ]
    safe_limit = max(1, min(int(limit or 50), 200))
    return rows[-safe_limit:]


def _research_manager_completed_item_terminal(
    client: Any,
    thread_id: str,
    turn_id: str,
) -> dict[str, Any] | None:
    if not hasattr(client, "notifications"):
        return None
    if hasattr(client, "pending_approvals"):
        try:
            if client.pending_approvals(thread_id):
                return None
        except Exception:
            return None
    try:
        notifications = client.notifications()
    except Exception:
        return None
    for message in reversed(notifications):
        row = _research_manager_timeline_row(message)
        if (
            row is None
            or row.get("method") != "item/completed"
            or row.get("kind") != "assistant"
            or row.get("thread_id") != thread_id
            or row.get("turn_id") != turn_id
        ):
            continue
        text = row.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        item_id = row.get("item_id") if isinstance(row.get("item_id"), str) else f"{turn_id}:agent"
        return {
            "thread_id": thread_id,
            "turn_id": turn_id,
            "status": "completed",
            "message": "",
            "codex_error_info": None,
            "items": [{"id": item_id, "type": "agentMessage", "text": text}],
        }
    return None


def _research_manager_terminal_state(
    app: FastAPI,
    thread_id: str,
    turn_id: str | None,
) -> dict[str, Any] | None:
    if not turn_id:
        return None
    client = _state(app).codex_app_server
    if client is None:
        try:
            client = _codex_app_server(app)
        except Exception:
            return None
    completed_terminal: dict[str, Any] | None = None
    if hasattr(client, "terminal_turn"):
        try:
            terminal = client.terminal_turn(thread_id, turn_id)
        except Exception:
            terminal = None
        if isinstance(terminal, dict):
            if terminal.get("status") != "completed" or _research_manager_rows_from_turn_state(
                thread_id,
                turn_id,
                terminal,
            ):
                return terminal
            completed_terminal = terminal
    if hasattr(client, "read_turn"):
        try:
            terminal = client.read_turn(thread_id, turn_id)
        except Exception:
            return completed_terminal
        if isinstance(terminal, dict):
            if terminal.get("status") == "inProgress":
                if _research_manager_rows_from_turn_state(thread_id, turn_id, terminal):
                    return {**terminal, "status": "completed"}
                completed_item = _research_manager_completed_item_terminal(client, thread_id, turn_id)
                if completed_item is not None:
                    return completed_item
            return terminal
    return completed_terminal


def _manager_turn_started_event(
    app: FastAPI,
    project_id: str,
    thread_id: str,
    turn_id: str,
) -> ProjectEvent | None:
    for event in reversed(load_project_events(project_id, _research_state_path(app))):
        if event.type != "manager_turn_started":
            continue
        if event.payload.get("thread_id") == thread_id and event.payload.get("turn_id") == turn_id:
            return event
    return None


def _manager_failure_event(
    app: FastAPI,
    project_id: str,
    thread_id: str,
    turn_id: str,
) -> ProjectEvent | None:
    for event in reversed(load_project_events(project_id, _research_state_path(app))):
        if event.type != "manager_turn_failed":
            continue
        if event.payload.get("thread_id") == thread_id and event.payload.get("turn_id") == turn_id:
            return event
    return None


def _record_manager_terminal_failure(
    app: FastAPI,
    project: ResearchProject,
    run: ResearchRun,
    terminal: dict[str, Any],
    *,
    source_user_event_id: str | None,
    deliver: bool,
) -> dict[str, Any]:
    thread_id = str(terminal.get("thread_id") or _research_manager_thread_id(project))
    turn_id = str(terminal.get("turn_id") or project.aris_manager_last_turn_id or "unknown")
    existing = _manager_failure_event(app, project.id, thread_id, turn_id)
    if existing is not None:
        return {
            "status": "failed",
            "reconciled": 0,
            "skipped": 1,
            "patch": None,
            "assistant_summary": None,
            "manager_stage": None,
            "terminal_error": existing.payload.get("assistant_error") or existing.payload.get("message"),
        }
    message = str(terminal.get("message") or "Codex controller turn failed").strip()
    codex_error_info = terminal.get("codex_error_info")
    assistant_error = f"ARIS Manager stopped: {message}"
    if codex_error_info:
        assistant_error += f" ({codex_error_info})"
    delivered = False
    if deliver:
        append_research_message(
            run.id,
            "assistant",
            assistant_error,
            _research_runs_dir(app),
            message_id=_manager_delivery_message_id(thread_id, turn_id, "error"),
        )
        delivered = True
    append_project_event(
        ProjectEvent(
            id=project_event_id(),
            project_id=project.id,
            run_id=run.id,
            type="manager_turn_failed",
            source="codex_controller",
            subject_id=turn_id,
            payload={
                "source_user_event_id": source_user_event_id,
                "thread_id": thread_id,
                "turn_id": turn_id,
                "message": message,
                "codex_error_info": codex_error_info,
                "assistant_error": assistant_error if deliver else None,
                "delivered": delivered,
            },
        ),
        _research_state_path(app),
    )
    return {
        "status": "failed",
        "reconciled": 0,
        "skipped": 0,
        "patch": None,
        "assistant_summary": None,
        "manager_stage": None,
        "terminal_error": assistant_error if deliver else message,
    }


def _recover_research_manager_context_window(
    app: FastAPI,
    project: ResearchProject,
    run: ResearchRun,
    terminal: dict[str, Any],
    started_event: ProjectEvent,
) -> dict[str, Any]:
    source_user_event_id = started_event.payload.get("source_user_event_id")
    recovery_attempt = int(started_event.payload.get("recovery_attempt") or 0)
    if recovery_attempt >= 1:
        return _record_manager_terminal_failure(
            app,
            project,
            run,
            terminal,
            source_user_event_id=source_user_event_id if isinstance(source_user_event_id, str) else None,
            deliver=True,
        )
    events = load_project_events(project.id, _research_state_path(app))
    existing_claim = next(
        (
            event
            for event in reversed(events)
            if event.type == "manager_recovery_claimed"
            and event.payload.get("failed_thread_id") == terminal.get("thread_id")
            and event.payload.get("failed_turn_id") == terminal.get("turn_id")
        ),
        None,
    )
    if existing_claim is not None:
        restart = next(
            (
                event
                for event in reversed(events)
                if event.type == "manager_restarted"
                and event.payload.get("failed_thread_id") == terminal.get("thread_id")
                and event.payload.get("failed_turn_id") == terminal.get("turn_id")
            ),
            None,
        )
        if restart is None:
            orphaned = {
                "thread_id": str(terminal.get("thread_id") or "recovery"),
                "turn_id": f"recovery-claim:{existing_claim.id}",
                "status": "failed",
                "message": "Context recovery was interrupted after it was claimed and before a replacement turn was recorded.",
                "codex_error_info": "recoveryInterrupted",
            }
            return _record_manager_terminal_failure(
                app,
                project,
                run,
                orphaned,
                source_user_event_id=source_user_event_id if isinstance(source_user_event_id, str) else None,
                deliver=True,
            )
        new_thread_id = restart.payload.get("new_thread_id")
        new_turn_id = restart.payload.get("new_turn_id")
        if isinstance(new_thread_id, str) and isinstance(new_turn_id, str):
            save_research_project(
                replace(project, aris_manager_thread_id=new_thread_id, aris_manager_last_turn_id=new_turn_id),
                _research_state_path(app),
            )
        return {
            "status": "pending_reconcile",
            "reconciled": 0,
            "skipped": 1,
            "patch": None,
            "assistant_summary": None,
            "manager_stage": None,
        }
    try:
        controller_policy = _research_manager_recovery_policy(app, project, started_event)
    except ValueError as exc:
        recovery_terminal = {
            "thread_id": str(terminal.get("thread_id") or "recovery"),
            "turn_id": f"recovery-policy:{terminal.get('turn_id') or 'unknown'}",
            "status": "failed",
            "message": f"Context recovery could not start because the {exc}.",
            "codex_error_info": "recoveryPolicyInvalid",
        }
        return _record_manager_terminal_failure(
            app,
            project,
            run,
            recovery_terminal,
            source_user_event_id=source_user_event_id if isinstance(source_user_event_id, str) else None,
            deliver=True,
        )
    cwd = controller_policy["cwd"]
    sandbox_policy = deepcopy(controller_policy["sandbox_policy"])
    approval_policy = deepcopy(controller_policy["app_server_approval_policy"])
    output_schema = _aris_manager_output_schema(run.id)
    _record_manager_terminal_failure(
        app,
        project,
        run,
        terminal,
        source_user_event_id=source_user_event_id if isinstance(source_user_event_id, str) else None,
        deliver=False,
    )
    claim = append_project_event(
        ProjectEvent(
            id=project_event_id(),
            project_id=project.id,
            run_id=run.id,
            type="manager_recovery_claimed",
            source="codex_controller",
            subject_id=str(terminal.get("turn_id") or ""),
            payload={
                "source_user_event_id": source_user_event_id,
                "failed_thread_id": terminal.get("thread_id"),
                "failed_turn_id": terminal.get("turn_id"),
                "controller_policy": deepcopy(controller_policy),
                "recovery_attempt": 1,
            },
        ),
        _research_state_path(app),
    )
    message = started_event.payload.get("message")
    if not isinstance(message, str) or not message:
        message = "Continue the interrupted research-manager turn."
    state_snapshot = _compact_aris_manager_state(app, project, run)
    prompt = _build_aris_manager_bootstrap_prompt(
        project,
        run,
        message,
        state_snapshot,
        effective_access_mode=str(controller_policy.get("access_mode") or project.aris_manager_access_mode),
    )
    try:
        strict_cwd = _resolved_local_codex_cwd(cwd, require_cwd=True)
        client = _codex_app_server(app)
        new_thread_id = client.start_thread(cwd=strict_cwd, model=project.aris_manager_model)
        retry = client.start_turn(
            new_thread_id,
            prompt,
            cwd=strict_cwd,
            model=project.aris_manager_model,
            effort=project.aris_manager_effort,
            approval_policy=deepcopy(approval_policy),
            sandbox_policy=deepcopy(sandbox_policy),
            output_schema=deepcopy(output_schema),
            resume=False,
        )
    except Exception as exc:
        recovery_terminal = {
            "thread_id": str(terminal.get("thread_id") or "recovery"),
            "turn_id": f"recovery-start:{terminal.get('turn_id') or 'unknown'}",
            "status": "failed",
            "message": f"Context recovery could not start: {exc}",
            "codex_error_info": "recoveryStartFailed",
        }
        return _record_manager_terminal_failure(
            app,
            project,
            run,
            recovery_terminal,
            source_user_event_id=source_user_event_id if isinstance(source_user_event_id, str) else None,
            deliver=True,
        )
    saved_project = save_research_project(
        replace(project, aris_manager_thread_id=new_thread_id, aris_manager_last_turn_id=retry.turn_id),
        _research_state_path(app),
    )
    append_project_event(
        ProjectEvent(
            id=project_event_id(),
            project_id=project.id,
            run_id=run.id,
            type="manager_turn_started",
            source="codex_controller",
            subject_id=retry.turn_id,
            payload={
                "source_user_event_id": source_user_event_id,
                "message": message,
                "thread_id": new_thread_id,
                "turn_id": retry.turn_id,
                "transport_mode": "recreated",
                "prompt_kind": "bootstrap",
                "state_digest": _aris_manager_state_digest(state_snapshot),
                "state_snapshot": state_snapshot,
                "controller_policy": deepcopy(controller_policy),
                "recovery_attempt": 1,
                "recovery_claim_event_id": claim.id,
            },
        ),
        _research_state_path(app),
    )
    append_project_event(
        ProjectEvent(
            id=project_event_id(),
            project_id=project.id,
            run_id=run.id,
            type="manager_restarted",
            source="codex_controller",
            subject_id=retry.turn_id,
            payload={
                "source_user_event_id": source_user_event_id,
                "failed_thread_id": terminal.get("thread_id"),
                "failed_turn_id": terminal.get("turn_id"),
                "new_thread_id": new_thread_id,
                "new_turn_id": retry.turn_id,
                "project_id": saved_project.id,
            },
        ),
        _research_state_path(app),
    )
    return {
        "status": "pending_reconcile",
        "reconciled": 0,
        "skipped": 0,
        "patch": None,
        "assistant_summary": None,
        "manager_stage": None,
        "recovered": True,
        "thread_id": new_thread_id,
        "turn_id": retry.turn_id,
    }


def _reconcile_research_manager(app: FastAPI, project: ResearchProject, run: ResearchRun) -> dict[str, Any]:
    state_path = _research_state_path(app)
    thread_id = _research_manager_thread_id(project)
    target_turn_id = project.aris_manager_last_turn_id
    terminal = _research_manager_terminal_state(app, thread_id, target_turn_id)
    if isinstance(terminal, dict) and terminal.get("status") == "inProgress":
        return {
            "status": "pending_reconcile",
            "reconciled": 0,
            "skipped": 0,
            "patch": None,
            "assistant_summary": None,
            "manager_stage": None,
            "thread_id": thread_id,
            "turn_id": target_turn_id,
        }
    if isinstance(terminal, dict) and terminal.get("status") == "failed" and target_turn_id:
        started_event = _manager_turn_started_event(app, project.id, thread_id, target_turn_id)
        source_user_event_id = (
            started_event.payload.get("source_user_event_id")
            if started_event is not None and isinstance(started_event.payload, dict)
            else None
        )
        if (
            terminal.get("status") == "failed"
            and terminal.get("codex_error_info") in {"contextWindowExceeded", "orphanedTurn"}
            and started_event is not None
        ):
            return _recover_research_manager_context_window(app, project, run, terminal, started_event)
        return _record_manager_terminal_failure(
            app,
            project,
            run,
            terminal,
            source_user_event_id=source_user_event_id if isinstance(source_user_event_id, str) else None,
            deliver=True,
        )
    reconciled_rows = _research_manager_rows_from_turn_state(thread_id, target_turn_id, terminal)
    reconciled_ids = _reconciled_manager_item_ids(app, project)
    skipped = 0
    reconciled = 0
    latest_patch: PlanPatch | None = None
    latest_summary: str | None = None
    latest_stage: str | None = None
    latest_binding_result: dict[str, Any] | None = None
    latest_turn_id: str | None = None
    saved_project = project
    saved_run = run
    for row in reconciled_rows:
        row_kind = str(row.get("kind") or "")
        if row_kind not in {"assistant", "system"}:
            continue
        row_id = str(row.get("id") or "")
        text = row.get("text")
        if not row_id or not isinstance(text, str) or not text.strip():
            continue
        try:
            manager_payload = _extract_manager_json_payload(text)
        except ValueError:
            continue
        if "plan_operations" not in manager_payload:
            continue
        row_turn_id = row.get("turn_id") if isinstance(row.get("turn_id"), str) else None
        resolved_turn_id = row_turn_id or target_turn_id
        validated_local_work = _validated_manager_local_work(manager_payload.get("local_work"))
        if (
            row_id in reconciled_ids
            or (row_turn_id is not None and row_turn_id in reconciled_ids)
            or _manager_turn_was_reconciled(app, project.id, thread_id, row_turn_id)
        ):
            if validated_local_work is not None and resolved_turn_id:
                _append_manager_local_work_event(
                    app,
                    project_id=project.id,
                    run_id=saved_run.id,
                    thread_id=thread_id,
                    turn_id=resolved_turn_id,
                    local_work=validated_local_work,
                )
            skipped += 1
            continue
        saved_project = _research_project_by_id(app, saved_project.id) or saved_project
        latest_turn_id = resolved_turn_id
        latest_summary = _manager_summary_from_payload(manager_payload)
        latest_stage = _payload_optional_text(manager_payload, "manager_stage")
        event = ProjectEvent(
            id=project_event_id(),
            project_id=saved_project.id,
            run_id=saved_run.id,
            type="manager_reconciled",
            source="codex_controller",
            subject_id=row_id,
            payload={
                "controller_event_id": row_id,
                "timeline_id": row_id,
                "thread_id": thread_id,
                "turn_id": row_turn_id,
                "manager_stage": latest_stage,
                "assistant_summary": latest_summary,
            },
        )
        action_intents = _chat_action_intents_from_manager_payload(manager_payload)
        try:
            latest_binding_result = _apply_manager_resource_binding_decisions(
                app,
                saved_project,
                manager_payload,
                source_event_id=event.id,
            )
        except ValueError as exc:
            latest_binding_result = {
                "accepted": 0,
                "pending": 0,
                "rejected": [{"error": str(exc)}],
                "bindings": [],
            }
        operations = manager_payload.get("plan_operations")
        if not isinstance(operations, list):
            raise ValueError("ARIS manager plan_operations must be a list")
        if operations:
            patch = _plan_patch_from_manager_payload(saved_project, saved_run, event, manager_payload)
            existing_shards = load_research_shards(saved_run.id, state_path)
            updated_project, updated_run, updated_shards, applied_patch = apply_plan_patch(
                saved_project,
                saved_run,
                existing_shards,
                patch,
            )
            updated_project = replace(
                updated_project,
                aris_manager_thread_id=thread_id,
                aris_manager_last_turn_id=resolved_turn_id or saved_project.aris_manager_last_turn_id,
            )
            saved_project = save_research_project(updated_project, state_path)
            saved_run = save_research_run(updated_run, state_path)
            save_research_shards(saved_run.id, updated_shards, state_path)
            latest_patch = save_plan_patch(applied_patch, state_path)
        else:
            saved_project = save_research_project(
                replace(
                    saved_project,
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id=resolved_turn_id or saved_project.aris_manager_last_turn_id,
                ),
                state_path,
            )
        saved_actions = _record_chat_actions(saved_project, saved_run.id, event.id, action_intents, state_path)
        append_project_event(
            replace(
                event,
                payload={
                    **event.payload,
                    "patch_id": latest_patch.id if latest_patch is not None else None,
                    "action_ids": [action.id for action in saved_actions],
                    "action_count": len(saved_actions),
                    "resource_binding_decisions": latest_binding_result,
                },
            ),
            state_path,
        )
        if validated_local_work is not None and resolved_turn_id:
            _append_manager_local_work_event(
                app,
                project_id=saved_project.id,
                run_id=saved_run.id,
                thread_id=thread_id,
                turn_id=resolved_turn_id,
                local_work=validated_local_work,
            )
        reconciled_ids.add(row_id)
        reconciled += 1
    current_turn_reconciled = _manager_turn_was_reconciled(
        app,
        saved_project.id,
        thread_id,
        target_turn_id,
    )
    if (
        isinstance(terminal, dict)
        and terminal.get("status") in {"completed", "interrupted"}
        and target_turn_id
        and not reconciled
        and not current_turn_reconciled
    ):
        started_event = _manager_turn_started_event(app, project.id, thread_id, target_turn_id)
        source_user_event_id = (
            started_event.payload.get("source_user_event_id")
            if started_event is not None and isinstance(started_event.payload, dict)
            else None
        )
        terminal_status = str(terminal.get("status") or "completed")
        message = (
            str(terminal.get("message") or "Codex controller turn was interrupted")
            if terminal_status == "interrupted"
            else "Codex controller turn completed without a valid structured ARIS response"
        )
        return _record_manager_terminal_failure(
            app,
            project,
            run,
            {
                **terminal,
                "status": "failed",
                "message": message,
            },
            source_user_event_id=source_user_event_id if isinstance(source_user_event_id, str) else None,
            deliver=True,
        )
    return {
        "status": "reconciled" if reconciled or current_turn_reconciled else "pending_reconcile",
        "reconciled": reconciled,
        "skipped": skipped,
        "patch": latest_patch,
        "assistant_summary": latest_summary,
        "manager_stage": latest_stage,
        "resource_binding_decisions": latest_binding_result,
        "thread_id": thread_id,
        "turn_id": latest_turn_id or project.aris_manager_last_turn_id,
    }


def _research_manager_rows_from_turn_state(
    thread_id: str,
    turn_id: str | None,
    state: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if not turn_id or not isinstance(state, dict):
        return []
    items = state.get("items") if isinstance(state.get("items"), list) else []
    selected_item: dict[str, Any] | None = None
    for item in items:
        if not isinstance(item, dict) or item.get("type") not in {"agentMessage", "assistantMessage"}:
            continue
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        selected_item = item
    if selected_item is None:
        return []
    item_id = selected_item.get("id") if isinstance(selected_item.get("id"), str) else f"{turn_id}:agent"
    return [
        {
            "id": item_id,
            "method": "thread/read",
            "kind": "assistant",
            "thread_id": thread_id,
            "turn_id": turn_id,
            "item_id": item_id,
            "title": "Codex Controller",
            "text": selected_item["text"],
            "payload": selected_item,
        }
    ]


def _validated_manager_local_work(payload: Any) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    allowed_fields = {"summary", "files_changed", "checks_run", "next_remote_work"}
    if any(key not in allowed_fields for key in payload):
        return None
    validated: dict[str, Any] = {}
    summary = payload.get("summary")
    if summary is not None:
        if not isinstance(summary, str) or len(summary) > 2000:
            return None
        normalized_summary = summary.strip()
        if normalized_summary:
            validated["summary"] = normalized_summary
    for field, max_items, max_length in (
        ("files_changed", 50, 300),
        ("checks_run", 30, 500),
        ("next_remote_work", 20, 160),
    ):
        value = payload.get(field)
        if value is None:
            continue
        if not isinstance(value, list) or len(value) > max_items:
            return None
        normalized_items: list[str] = []
        for item in value:
            if not isinstance(item, str):
                return None
            normalized_item = item.strip()
            if not normalized_item or len(normalized_item) > max_length:
                return None
            if field == "files_changed":
                normalized_item = _validated_manager_local_work_path(normalized_item)
                if normalized_item is None:
                    return None
            normalized_items.append(normalized_item)
        validated[field] = normalized_items
    return validated or None


def _validated_manager_local_work_path(value: str) -> str | None:
    normalized = value.strip().replace("\\", "/")
    if not normalized or re.match(r"^[A-Za-z]:/", normalized) or normalized.startswith("//"):
        return None
    path = PurePosixPath(normalized)
    if path.is_absolute() or any(part == ".." for part in path.parts):
        return None
    normalized_path = path.as_posix()
    if normalized_path in {"", "."}:
        return None
    return normalized_path


def _manager_local_work_event_id(thread_id: str, turn_id: str) -> str:
    digest = hashlib.sha256(f"{thread_id}\0{turn_id}".encode()).hexdigest()[:24]
    return f"manager-local-work-{digest}"


def _append_manager_local_work_event(
    app: FastAPI,
    *,
    project_id: str,
    run_id: str | None,
    thread_id: str,
    turn_id: str,
    local_work: dict[str, Any],
) -> bool:
    state_path = _research_state_path(app)
    event_id = _manager_local_work_event_id(thread_id, turn_id)
    if any(event.id == event_id for event in load_project_events(project_id, state_path)):
        return False
    append_project_event(
        ProjectEvent(
            id=event_id,
            project_id=project_id,
            run_id=run_id,
            type="manager_local_work",
            source="codex_controller",
            subject_id=turn_id,
            payload={
                "thread_id": thread_id,
                "turn_id": turn_id,
                "reported": local_work,
                "verified": False,
            },
        ),
        state_path,
    )
    return True


def _deliver_reconciled_manager_summary(
    app: FastAPI,
    project: ResearchProject,
    run: ResearchRun,
    result: dict[str, Any],
) -> bool:
    summary = result.get("assistant_summary")
    if not isinstance(summary, str) or not summary.strip():
        summary = _latest_reconciled_manager_summary(app, project)
    if not isinstance(summary, str) or not summary.strip():
        return False
    summary = summary.strip()
    thread_id = result.get("thread_id") if isinstance(result.get("thread_id"), str) else _research_manager_thread_id(project)
    turn_id = result.get("turn_id") if isinstance(result.get("turn_id"), str) else project.aris_manager_last_turn_id
    if not turn_id:
        turn_id = f"legacy:{hashlib.sha256(summary.encode('utf-8')).hexdigest()[:16]}"
    with RESEARCH_MANAGER_DELIVERY_LOCK:
        already_delivered = _manager_summary_was_delivered(app, project.id, thread_id, turn_id)
        if already_delivered:
            return False
        message_id = _manager_delivery_message_id(thread_id, turn_id, "summary")
        existing_messages = load_research_messages(run.id, _research_runs_dir(app))
        message_already_written = any(row.get("id") == message_id for row in existing_messages)
        assistant_message = append_research_message(
            run.id,
            "assistant",
            summary,
            _research_runs_dir(app),
            message_id=message_id,
        )
        append_project_event(
            ProjectEvent(
                id=project_event_id(),
                project_id=project.id,
                run_id=run.id,
                type="assistant_message",
                source="codex_controller",
                subject_id=turn_id,
                payload={
                    "message": summary,
                    "message_created_at": assistant_message["created_at"],
                    "delivery_kind": "manager_summary",
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                },
            ),
            _research_state_path(app),
        )
    return not message_already_written


def _manager_delivery_message_id(thread_id: str, turn_id: str, kind: str) -> str:
    digest = hashlib.sha256(f"{thread_id}\0{turn_id}\0{kind}".encode("utf-8")).hexdigest()[:24]
    return f"manager-{kind}-{digest}"


def _manager_summary_was_delivered(
    app: FastAPI,
    project_id: str,
    thread_id: str,
    turn_id: str,
) -> bool:
    for event in load_project_events(project_id, _research_state_path(app)):
        if event.type != "assistant_message":
            continue
        payload_thread_id = event.payload.get("thread_id")
        payload_turn_id = event.payload.get("turn_id")
        manager = event.payload.get("manager") if isinstance(event.payload.get("manager"), dict) else {}
        payload_thread_id = payload_thread_id or manager.get("thread_id")
        payload_turn_id = payload_turn_id or manager.get("turn_id")
        if payload_thread_id == thread_id and payload_turn_id == turn_id:
            return True
    return False


def _manager_turn_was_reconciled(
    app: FastAPI,
    project_id: str,
    thread_id: str,
    turn_id: str | None,
) -> bool:
    if not turn_id:
        return False
    return any(
        event.type == "manager_reconciled"
        and event.payload.get("turn_id") == turn_id
        and event.payload.get("thread_id") in {None, thread_id}
        for event in load_project_events(project_id, _research_state_path(app))
    )


def _latest_reconciled_manager_summary(app: FastAPI, project: ResearchProject) -> str | None:
    target_turn_id = project.aris_manager_last_turn_id
    for event in reversed(load_project_events(project.id, _research_state_path(app))):
        if event.type != "manager_reconciled" or not isinstance(event.payload, dict):
            continue
        event_turn_id = event.payload.get("turn_id")
        if target_turn_id and event_turn_id and event_turn_id != target_turn_id:
            continue
        summary = event.payload.get("assistant_summary")
        if isinstance(summary, str) and summary.strip():
            return summary.strip()
    return None


def _reconciled_manager_item_ids(app: FastAPI, project: ResearchProject) -> set[str]:
    ids: set[str] = set()
    for event in load_project_events(project.id, _research_state_path(app)):
        if event.type != "manager_reconciled":
            continue
        if event.subject_id:
            ids.add(event.subject_id)
        for key in ("controller_event_id", "timeline_id", "turn_id"):
            value = event.payload.get(key) if isinstance(event.payload, dict) else None
            if isinstance(value, str) and value:
                ids.add(value)
    return ids


def _research_manager_timeline_row(message: Any) -> dict[str, Any] | None:
    if not isinstance(message, dict):
        return None
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    event = params.get("event") if isinstance(params.get("event"), dict) else {}
    method = str(message.get("method") or event.get("type") or params.get("type") or "notification")
    completed_item = params.get("item") if method == "item/completed" and isinstance(params.get("item"), dict) else None
    if completed_item is not None:
        payload = {
            **completed_item,
            "threadId": params.get("threadId"),
            "turnId": params.get("turnId"),
            "itemId": completed_item.get("id"),
        }
    else:
        payload = event or params
    thread_id = _first_text_from_dicts("threadId", "conversationId", "thread_id", "conversation_id", payload, params)
    if not thread_id:
        return None
    kind = _research_manager_timeline_kind(method, payload)
    text = _research_manager_timeline_text(method, payload)
    return {
        "id": str(message.get("id") or payload.get("id") or f"{method}:{len(json.dumps(message, sort_keys=True, default=str))}"),
        "method": method,
        "kind": kind,
        "thread_id": thread_id,
        "turn_id": _first_text_from_dicts("turnId", "turn_id", payload, params),
        "item_id": _first_text_from_dicts("itemId", "callId", "item_id", "call_id", payload, params),
        "title": _research_manager_timeline_title(method, payload, kind),
        "text": text,
        "payload": payload,
    }


def _research_manager_timeline_kind(method: str, payload: dict[str, Any]) -> str:
    role = str(payload.get("role") or "").strip().casefold()
    event_type = str(payload.get("type") or "").strip().casefold()
    if "requestapproval" in method.casefold() or "approval" in method.casefold():
        return "approval"
    if role == "user":
        return "user"
    if role == "assistant" or event_type in {"agentmessage", "agent_message", "assistant_message", "message"}:
        return "assistant" if role != "user" else "user"
    if "command" in method.casefold() or "tool" in event_type:
        return "tool"
    return "system"


def _research_manager_timeline_title(method: str, payload: dict[str, Any], kind: str) -> str:
    if kind == "user":
        return "You"
    if kind == "assistant":
        return "Codex Controller"
    if kind == "approval":
        return "Approval requested"
    return str(payload.get("type") or method or "Event")


def _research_manager_timeline_text(method: str, payload: dict[str, Any]) -> str:
    if "requestApproval" in method or "Approval" in method or "approval" in method:
        command = payload.get("command")
        if isinstance(command, list):
            base = " ".join(str(part) for part in command)
        elif isinstance(command, str):
            base = command
        else:
            base = _first_text_from_dicts("reason", "message", "detail", payload) or "Approval requested"
        reason = _first_text_from_dicts("reason", payload)
        return f"{base} | {reason}" if reason and reason not in base else base
    text = _first_text_from_dicts("text", "content", "message", "summary", "output", "last_agent_message", payload)
    if text:
        return text
    value = payload.get("message")
    if isinstance(value, dict):
        nested = _first_text_from_dicts("text", "content", "summary", value)
        if nested:
            return nested
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)[:4000]


def _first_text_from_dicts(*items: Any) -> str | None:
    keys: list[str] = []
    dicts: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, str):
            keys.append(item)
        elif isinstance(item, dict):
            dicts.append(item)
    for data in dicts:
        for key in keys:
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _render_local_codex_resume_command(cwd: str | None, thread_id: str | None) -> str | None:
    if not cwd or not thread_id:
        return None
    if os.name == "nt":
        return (
            f"Set-Location -LiteralPath {_powershell_single_quote(cwd)}; "
            f"codex resume {_powershell_single_quote(thread_id)}"
        )
    return f"cd {shlex.quote(cwd)} && codex resume {shlex.quote(thread_id)}"


def _app_server_result_text(result: AppServerResult | None) -> str:
    if result is None:
        return ""
    return _first_response_text(result.response)


def _first_response_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = [_first_response_text(item) for item in value]
        return "\n".join(part for part in parts if part)
    if isinstance(value, dict):
        for key in ("text", "output_text", "content", "message", "assistant_response", "response"):
            text = _first_response_text(value.get(key))
            if text:
                return text
    return ""


def _extract_manager_json_payload(text: str) -> dict[str, Any]:
    for candidate in _manager_json_candidates(text):
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    raise ValueError("ARIS manager did not return a JSON object")


def _manager_json_candidates(text: str) -> list[str]:
    stripped = text.strip()
    candidates = [stripped]
    search_from = 0
    while True:
        fence_start = stripped.find("```", search_from)
        if fence_start < 0:
            break
        content_start = stripped.find("\n", fence_start + 3)
        if content_start < 0:
            break
        fence_end = stripped.find("```", content_start + 1)
        if fence_end < 0:
            break
        candidates.append(stripped[content_start + 1 : fence_end].strip())
        search_from = fence_end + 3
    object_start = stripped.find("{")
    object_end = stripped.rfind("}")
    if object_start >= 0 and object_end > object_start:
        candidates.append(stripped[object_start : object_end + 1])
    return candidates


def _plan_patch_from_manager_payload(
    project: ResearchProject,
    run: ResearchRun,
    event: ProjectEvent,
    payload: dict[str, Any],
) -> PlanPatch:
    operations = payload.get("plan_operations")
    if not isinstance(operations, list):
        raise ValueError("ARIS manager plan_operations must be a list")
    normalized: list[dict[str, Any]] = []
    for operation in operations:
        if not isinstance(operation, dict):
            raise ValueError("ARIS manager plan operation must be an object")
        row = dict(operation)
        if row.get("op") == "create_or_update_shard":
            shard = row.get("shard")
            if not isinstance(shard, dict):
                raise ValueError("ARIS manager create_or_update_shard requires shard object")
            row["shard"] = _normalize_manager_shard_payload(shard, run.id)
        normalized.append(row)
    patch = PlanPatch(
        id=plan_patch_id(),
        project_id=project.id,
        run_id=run.id,
        source_event_id=event.id,
        operations=normalized,
    )
    validate_plan_patch(patch)
    return patch


def _normalize_manager_shard_payload(shard: dict[str, Any], run_id: str) -> dict[str, Any]:
    normalized = {**shard, "run_id": run_id}
    resource_request = normalized.get("resource_request")
    if isinstance(resource_request, dict):
        request = dict(resource_request)
        gpu = request.get("gpu")
        if isinstance(gpu, str):
            request["gpu"] = {
                "optional": "preferred",
                "single": "required",
                "multi": "required",
                "gpu": "required",
            }.get(gpu.strip().casefold(), gpu)
        normalized["resource_request"] = request
    return normalized


def _chat_action_intents_from_manager_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows = payload.get("actions")
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise ValueError("ARIS manager actions must be a list")
    intents: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("ARIS manager action must be an object")
        action = str(row.get("action") or "").strip()
        if action not in ARIS_MANAGER_ACTIONS:
            raise ValueError(f"unsupported ARIS manager action: {action}")
        risk = str(row.get("risk") or "low").strip()
        if risk not in {"low", "medium", "high"}:
            raise ValueError(f"unsupported ARIS manager action risk: {risk}")
        safe_auto = action in {"probe_resources", "monitor"} and bool(row.get("safe_auto", True))
        intent: dict[str, Any] = {
            "action": action,
            "title": str(row.get("title") or action.replace("_", " ").title()),
            "reason": str(row.get("reason") or "ARIS Manager suggested this orchestration action"),
            "safe_auto": safe_auto,
            "requires_confirmation": True,
            "risk": risk,
        }
        if isinstance(row.get("server_id"), str):
            intent["server_id"] = row["server_id"]
        if isinstance(row.get("shard_id"), str):
            intent["shard_id"] = row["shard_id"]
        for key, value in row.items():
            if key not in intent and key not in {"requires_confirmation", "safe_auto"}:
                intent[key] = value
        intents.append(intent)
    return intents


def _manager_summary_from_payload(payload: dict[str, Any]) -> str | None:
    value = payload.get("assistant_summary")
    if not isinstance(value, str):
        return None
    summary = value.strip()
    return summary[:4000] if summary else None


def _chat_requests_gate_progress(message: str) -> bool:
    normalized = " ".join(message.strip().casefold().split())
    if normalized in {
        "continue",
        "proceed",
        "advance",
        "keep going",
        "继续",
        "继续吧",
        "继续推进",
    }:
        return True
    markers = (
        "continue with",
        "proceed with",
        "take the next step",
        "start the next step",
        "继续推进",
        "继续做",
        "好的，继续",
        "按这个推进",
        "按这个做",
        "开始下一步",
        "执行下一步",
    )
    return any(marker in normalized for marker in markers)


def _chat_is_read_only_status_query(message: str) -> bool:
    normalized = " ".join(message.strip().casefold().split())
    if not normalized or _chat_requests_gate_progress(normalized):
        return False
    if infer_chat_action_intents(normalized):
        return False
    status_markers = (
        "current progress",
        "research progress",
        "project status",
        "where are we",
        "目前",
        "当前",
        "进度",
        "方向",
        "状态",
        "做到哪",
        "推进到哪",
    )
    return any(marker in normalized for marker in status_markers)


def _merge_chat_action_intents(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, str | None, str | None]] = set()
    for group in groups:
        for intent in group:
            if not isinstance(intent, dict):
                continue
            key = (
                str(intent.get("action") or ""),
                intent.get("server_id") if isinstance(intent.get("server_id"), str) else None,
                intent.get("shard_id") if isinstance(intent.get("shard_id"), str) else None,
            )
            if key[0] and key not in seen:
                seen.add(key)
                merged.append(intent)
    generic_by_action = {
        str(intent.get("action") or ""): intent
        for intent in merged
        if isinstance(intent, dict)
        and str(intent.get("action") or "")
        and not isinstance(intent.get("server_id"), str)
        and not isinstance(intent.get("shard_id"), str)
    }
    specific_actions = {
        str(intent.get("action") or "")
        for intent in merged
        if isinstance(intent, dict)
        and str(intent.get("action") or "")
        and (isinstance(intent.get("server_id"), str) or isinstance(intent.get("shard_id"), str))
    }
    result: list[dict[str, Any]] = []
    for intent in merged:
        action = str(intent.get("action") or "")
        is_specific = isinstance(intent.get("server_id"), str) or isinstance(intent.get("shard_id"), str)
        if action in specific_actions and not is_specific:
            continue
        if action in generic_by_action and is_specific:
            merged_intent = dict(generic_by_action[action])
            merged_intent.update(intent)
            result.append(merged_intent)
            continue
        result.append(intent)
    return result


def _send_local_codex_prompt(
    session_id: str,
    text: str,
    *,
    cwd: str | None = None,
    process_registry: dict[str, subprocess.Popen[bytes]] | None = None,
) -> tuple[subprocess.CompletedProcess[str], str | None]:
    codex = shutil.which("codex.cmd") or shutil.which("codex.exe") or shutil.which("codex")
    if not codex:
        empty = subprocess.CompletedProcess(args=["codex"], returncode=127, stdout="", stderr="")
        return empty, "codex CLI was not found on PATH"
    workdir = cwd if cwd and Path(cwd).exists() else None
    command = [
        codex,
        "exec",
        "resume",
        "--skip-git-repo-check",
        session_id,
        "-",
    ]
    try:
        if process_registry is None:
            raw_result = subprocess.run(
                command,
                input=text.encode("utf-8"),
                capture_output=True,
                cwd=workdir,
                timeout=LOCAL_CODEX_EXEC_TIMEOUT_SECONDS,
            )
        else:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=workdir,
            )
            process_registry[session_id] = process
            try:
                stdout, stderr = process.communicate(
                    input=text.encode("utf-8"),
                    timeout=LOCAL_CODEX_EXEC_TIMEOUT_SECONDS,
                )
                raw_result = subprocess.CompletedProcess(
                    args=process.args,
                    returncode=process.returncode,
                    stdout=stdout,
                    stderr=stderr,
                )
            except subprocess.TimeoutExpired as exc:
                process.kill()
                stdout, stderr = process.communicate()
                exc.stdout = stdout
                exc.stderr = stderr
                raise
            finally:
                if process_registry.get(session_id) is process:
                    process_registry.pop(session_id, None)
        result = subprocess.CompletedProcess(
            args=raw_result.args,
            returncode=raw_result.returncode,
            stdout=_decode_process_output(raw_result.stdout),
            stderr=_decode_process_output(raw_result.stderr),
        )
    except subprocess.TimeoutExpired as exc:
        empty = subprocess.CompletedProcess(
            args=command,
            returncode=124,
            stdout=_decode_process_output(exc.stdout),
            stderr=_decode_process_output(exc.stderr),
        )
        return empty, f"codex exec resume timed out after {LOCAL_CODEX_EXEC_TIMEOUT_SECONDS} seconds"
    except OSError as exc:
        empty = subprocess.CompletedProcess(args=command, returncode=1, stdout="", stderr="")
        return empty, str(exc)
    if result.returncode != 0:
        return result, (result.stderr or result.stdout or "codex exec resume failed").strip()
    return result, None


def _decode_process_output(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.decode("utf-8", errors="replace")


def _launch_local_resume(command: str) -> str | None:
    try:
        if os.name == "nt":
            subprocess.Popen(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Start-Process powershell -ArgumentList @('-NoExit','-Command',"
                    f"{_powershell_single_quote(command)})",
                ]
            )
        else:
            shell_command = shlex.quote(command)
            subprocess.Popen(["sh", "-lc", f"x-terminal-emulator -e sh -lc {shell_command} >/dev/null 2>&1 &"])
    except OSError as exc:
        return str(exc)
    return None


def _powershell_single_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _host_has_screen(host: HostSnapshot, screen_session: str) -> bool:
    return any(row.get("screen_session") == screen_session for row in host.screen_sessions)


def _screen_owner(host: HostSnapshot, screen_session: str, *, exclude_key: str | None = None):
    for session in host.sessions:
        if session.key == exclude_key:
            continue
        if session.screen_session != screen_session:
            continue
        if session.platform == "screen" and session.source == "screen":
            continue
        return session
    return None


def _load_console_state(path: Path | None = None) -> dict[str, Any]:
    state_path = SCREEN_ASSIGNMENTS_FILE if path is None else path
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_console_state(data: dict[str, Any], path: Path | None = None) -> None:
    state_path = SCREEN_ASSIGNMENTS_FILE if path is None else path
    state_path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")


def _load_screen_assignments(path: Path | None = None) -> dict[str, str]:
    data = _load_console_state(path)
    assignments = data.get("screen_assignments")
    if not isinstance(assignments, dict):
        return {}
    return {key: value for key, value in assignments.items() if isinstance(key, str) and isinstance(value, str)}


def _save_screen_assignment(key: str, screen_session: str | None, path: Path | None = None) -> None:
    state_path = SCREEN_ASSIGNMENTS_FILE if path is None else path
    payload = _load_console_state(state_path)
    assignments = _load_screen_assignments(state_path)
    if screen_session:
        assignments[key] = screen_session
    else:
        assignments.pop(key, None)
    payload["screen_assignments"] = assignments
    _write_console_state(payload, state_path)


def _load_desktop_notifications_enabled(path: Path | None = None) -> bool:
    return _load_console_state(path).get("desktop_notifications_enabled") is True


def _save_desktop_notifications_enabled(enabled: bool, path: Path | None = None) -> None:
    payload = _load_console_state(path)
    payload["desktop_notifications_enabled"] = enabled
    _write_console_state(payload, path)


def _apply_screen_assignments(hosts: list[HostSnapshot]) -> None:
    assignments = _load_screen_assignments()
    for host in hosts:
        available = {row.get("screen_session") for row in host.screen_sessions}
        occupied_by_screen = {
            session.screen_session: session.key
            for session in host.sessions
            if session.screen_session and not (session.platform == "screen" and session.source == "screen")
        }
        if assignments:
            for session in host.sessions:
                assigned = assignments.get(session.key)
                owner_key = occupied_by_screen.get(assigned) if assigned else None
                if assigned and assigned in available and (owner_key is None or owner_key == session.key):
                    session.screen_session = assigned
                    occupied_by_screen[assigned] = session.key
        occupied = {
            session.screen_session
            for session in host.sessions
            if session.screen_session and not (session.platform == "screen" and session.source == "screen")
        }
        if occupied:
            host.sessions = [
                session
                for session in host.sessions
                if not (
                    session.platform == "screen"
                    and session.source == "screen"
                    and session.screen_session in occupied
                )
            ]


def _snapshot_host_context(host: HostSnapshot) -> dict[str, Any]:
    return {
        "id": host.host_id,
        "label": host.host_label,
    }


def _host_snapshot_dict(host: HostSnapshot) -> dict[str, Any]:
    data = host.to_dict()
    host_config = _host_config_by_id(host.host_id)
    data["enable_actions"] = bool(host_config and host_config.enable_actions)
    return data


def _host_config_by_id(host_id: str) -> HostConfig | None:
    for host in load_hosts():
        if host.id == host_id:
            return host
    return None


def _research_server_by_id(app: FastAPI, server_id: str):
    for server in load_research_servers(_research_servers_path(app)):
        if server.id == server_id:
            return server
    return None


def _research_run_or_404(app: FastAPI, run_id: str) -> ResearchRun:
    for run in load_research_runs(_research_state_path(app)):
        if run.id == run_id:
            return run
    raise HTTPException(status_code=404, detail="research run not found")


def _research_project_request_id_for_run(app: FastAPI, run_id: Any) -> str:
    if not isinstance(run_id, str) or not run_id.strip():
        return "current"
    run = _research_run_or_404(app, run_id)
    project = _primary_research_project_for_run(app, run)
    return project.id if project is not None else f"run:{run.id}"


def _research_projects_for_run(app: FastAPI, run_id: str) -> list[ResearchProject]:
    state_path = _research_state_path(app)
    matches = []
    for project in load_research_projects(state_path):
        if project.active_run_id == run_id or any(
            event.run_id == run_id for event in load_project_events(project.id, state_path)
        ):
            matches.append(project)
    return matches


def _research_project_by_id(app: FastAPI, project_id: str) -> ResearchProject | None:
    for project in load_research_projects(_research_state_path(app)):
        if project.id == project_id:
            return project
    return None


def _latest_overnight_session(app: FastAPI, project_id: str) -> OvernightSession | None:
    sessions = [
        session
        for session in load_overnight_sessions(_research_state_path(app))
        if session.project_id == project_id
    ]
    return sessions[-1] if sessions else None


def _overnight_session_by_id(app: FastAPI, session_id: str) -> OvernightSession | None:
    return next(
        (
            session
            for session in load_overnight_sessions(_research_state_path(app))
            if session.id == session_id
        ),
        None,
    )


def _overnight_session_id(project_id: str) -> str:
    return f"night-{slugify(project_id, 'project')}-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 100000:05d}"


def _iso_after_hours(hours: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + hours * 3600))


def _iso_epoch(value: str) -> float:
    try:
        return float(calendar.timegm(time.strptime(value, "%Y-%m-%dT%H:%M:%SZ")))
    except (TypeError, ValueError):
        return 0.0


def _overnight_manager_message() -> str:
    return (
        "Continue this same research conversation autonomously. Review the newest authoritative "
        "project state and evidence, then return the next ARIS plan and CliDeck actions. "
        "Do not wait for the user to say continue."
    )


def _unresolved_overnight_manager_request(
    app: FastAPI,
    project_id: str,
) -> ProjectEvent | None:
    events = load_project_events(project_id, _research_state_path(app))
    resolved_request_ids = {
        source_event_id
        for event in events
        if event.type == "manager_turn_started"
        for source_event_id in [event.payload.get("source_user_event_id")]
        if isinstance(source_event_id, str)
    }
    resolved_request_ids.update(
        request_event_id
        for event in events
        if event.type == "overnight_manager_turn_start_failed"
        for request_event_id in [event.payload.get("request_event_id")]
        if isinstance(request_event_id, str)
    )
    return next(
        (
            event
            for event in reversed(events)
            if event.type == "overnight_manager_turn_requested"
            and event.id not in resolved_request_ids
        ),
        None,
    )


def _record_overnight_manager_start_failure(
    app: FastAPI,
    project: ResearchProject,
    run: ResearchRun,
    session: OvernightSession,
    request_event: ProjectEvent,
    error: str,
) -> None:
    append_project_event(
        ProjectEvent(
            id=project_event_id(),
            project_id=project.id,
            run_id=run.id,
            type="overnight_manager_turn_start_failed",
            source="overnight_worker",
            subject_id=request_event.id,
            payload={
                "request_event_id": request_event.id,
                "session_id": session.id,
                "error": error,
            },
        ),
        _research_state_path(app),
    )


def _start_overnight_manager_turn(
    app: FastAPI,
    project: ResearchProject,
    run: ResearchRun,
    session: OvernightSession,
) -> tuple[str, str | None]:
    unresolved = _unresolved_overnight_manager_request(app, project.id)
    if unresolved is not None:
        return (
            "failed",
            "A prior autonomous ARIS Manager turn request has no recorded start result; "
            "its outcome is unknown and requires reconciliation before another turn can start",
        )
    event = append_project_event(
        ProjectEvent(
            id=project_event_id(),
            project_id=project.id,
            run_id=run.id,
            type="overnight_manager_turn_requested",
            source="overnight_worker",
            subject_id=session.id,
            payload={"message": _overnight_manager_message(), "session_id": session.id},
        ),
        _research_state_path(app),
    )
    payload, error = _run_aris_manager_planner(
        app,
        project,
        run,
        event,
        _overnight_manager_message(),
        enabled=True,
    )
    if error:
        _record_overnight_manager_start_failure(app, project, run, session, event, error)
        return "failed", error
    turn_started = any(
        candidate.type == "manager_turn_started"
        and candidate.source == "codex_controller"
        and candidate.payload.get("source_user_event_id") == event.id
        for candidate in load_project_events(project.id, _research_state_path(app))
    )
    if not turn_started:
        error = "ARIS Manager did not start an asynchronous continuation turn"
        _record_overnight_manager_start_failure(app, project, run, session, event, error)
        return "failed", error
    return "started", None


def _overnight_manager_round_claim_event(
    app: FastAPI,
    project_id: str,
    thread_id: str,
    turn_id: str,
) -> ProjectEvent | None:
    return next(
        (
            event
            for event in reversed(load_project_events(project_id, _research_state_path(app)))
            if event.type == "overnight_manager_round_completed"
            and event.payload.get("thread_id") == thread_id
            and event.payload.get("turn_id") == turn_id
        ),
        None,
    )


def _manager_turn_was_requested_by_overnight(
    app: FastAPI,
    project_id: str,
    thread_id: str,
    turn_id: str,
) -> bool:
    events = load_project_events(project_id, _research_state_path(app))
    source_event_id = next(
        (
            event.payload.get("source_user_event_id")
            for event in reversed(events)
            if event.type == "manager_turn_started"
            and event.source == "codex_controller"
            and event.payload.get("thread_id") == thread_id
            and event.payload.get("turn_id") == turn_id
        ),
        None,
    )
    return isinstance(source_event_id, str) and any(
        event.id == source_event_id
        and event.type == "overnight_manager_turn_requested"
        and event.source == "overnight_worker"
        for event in events
    )


def _restore_overnight_session_from_round_claim(
    app: FastAPI,
    session: OvernightSession,
    claim: ProjectEvent | None,
) -> OvernightSession:
    if claim is None or claim.payload.get("session_id") != session.id:
        return session
    resulting_iteration = claim.payload.get("resulting_iteration")
    resulting_failures = claim.payload.get("resulting_consecutive_failures")
    resulting_no_progress = claim.payload.get("resulting_no_progress_rounds")
    if not isinstance(resulting_iteration, int) or not isinstance(resulting_failures, int):
        return session
    if not isinstance(resulting_no_progress, int):
        resulting_no_progress = session.no_progress_rounds
    should_restore = resulting_iteration > session.iteration or (
        resulting_iteration == session.iteration
        and resulting_failures > session.consecutive_failures
    ) or resulting_no_progress > session.no_progress_rounds
    if not should_restore:
        return session
    return save_overnight_session(
        replace(
            session,
            iteration=resulting_iteration,
            consecutive_failures=resulting_failures,
            no_progress_rounds=resulting_no_progress,
            last_action="aris_manager",
            last_error=claim.payload.get("resulting_last_error")
            if isinstance(claim.payload.get("resulting_last_error"), str)
            else None,
            last_tick_at=claim.created_at,
        ),
        _research_state_path(app),
    )


def _claim_overnight_manager_round(
    app: FastAPI,
    project: ResearchProject,
    session: OvernightSession,
    *,
    thread_id: str,
    turn_id: str,
    status: str,
    resulting_iteration: int,
    resulting_consecutive_failures: int,
    resulting_no_progress_rounds: int,
    resulting_last_error: str | None,
) -> None:
    append_project_event(
        ProjectEvent(
            id=project_event_id(),
            project_id=project.id,
            run_id=project.active_run_id,
            type="overnight_manager_round_completed",
            source="overnight_worker",
            subject_id=turn_id,
            payload={
                "session_id": session.id,
                "thread_id": thread_id,
                "turn_id": turn_id,
                "status": status,
                "resulting_iteration": resulting_iteration,
                "resulting_consecutive_failures": resulting_consecutive_failures,
                "resulting_no_progress_rounds": resulting_no_progress_rounds,
                "resulting_last_error": resulting_last_error,
            },
        ),
        _research_state_path(app),
    )


def _pending_overnight_actions(app: FastAPI, project: ResearchProject) -> list[ResearchAction]:
    events_by_id = {
        event.id: event
        for event in load_project_events(project.id, _research_state_path(app))
    }
    return [
        action
        for action in load_project_actions(project.id, _research_state_path(app), include_terminal=False)
        if action.action in ARIS_MANAGER_ACTIONS
        and action.source_event_id in events_by_id
        and events_by_id[action.source_event_id].type == "manager_reconciled"
        and events_by_id[action.source_event_id].source == "codex_controller"
    ]


def _overnight_action_shard_ids(
    app: FastAPI,
    project: ResearchProject,
    action: ResearchAction,
) -> set[str]:
    allowed = {action.shard_id} if action.shard_id else set()
    source_event = next(
        (
            event
            for event in load_project_events(project.id, _research_state_path(app))
            if event.id == action.source_event_id
            and event.type == "manager_reconciled"
            and event.source == "codex_controller"
        ),
        None,
    )
    if source_event is None:
        return allowed
    patch_id = source_event.payload.get("patch_id")
    patch = next(
        (
            row
            for row in load_plan_patches(project.id, _research_state_path(app))
            if row.id == patch_id and row.source_event_id == source_event.id
        ),
        None,
    )
    operations = list(patch.operations) if patch is not None else []
    action_operations = action.payload.get("plan_operations")
    if isinstance(action_operations, list):
        operations.extend(row for row in action_operations if isinstance(row, dict))
    for operation in operations:
        if operation.get("op") != "create_or_update_shard":
            continue
        shard = operation.get("shard")
        shard_id = shard.get("id") if isinstance(shard, dict) else None
        if isinstance(shard_id, str) and shard_id:
            allowed.add(shard_id)
    return allowed


def _execute_overnight_actions(
    app: FastAPI,
    project: ResearchProject,
    session: OvernightSession,
    actions: list[ResearchAction],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for action in actions[: session.policy.max_actions_per_tick]:
        if action.action == "plan_followups" and not (
            isinstance(action.payload.get("plan_operations"), list)
            and action.payload.get("plan_operations")
        ):
            error = "ARIS Manager plan_operations are required for overnight follow-up planning"
            failed = save_project_action(
                replace(action, status="failed", error=error, result={"error": error}),
                _research_state_path(app),
            )
            results.append(
                {
                    "action_id": failed.id,
                    "action": failed.action,
                    "status": failed.status,
                    "error": error,
                }
            )
            continue
        attempt_id = str(action.payload.get("overnight_attempt_id") or f"{session.id}:{action.id}")
        claimed = save_project_action(
            replace(
                action,
                status="running",
                payload={**action.payload, "overnight_attempt_id": attempt_id},
            ),
            _research_state_path(app),
        )
        try:
            execution_payload: dict[str, Any] = {}
            if claimed.action == "confirm_resource_binding":
                selected_candidate_id = claimed.payload.get("selected_candidate_id")
                if isinstance(selected_candidate_id, str) and selected_candidate_id:
                    execution_payload = {
                        "code_candidate_id": selected_candidate_id,
                        "confirmation_source": "codex_controller",
                    }
            completed, result = _execute_research_chat_action(app, project, claimed, execution_payload)
            dispatches = (
                _auto_dispatch_overnight_shards(
                    app,
                    project,
                    session,
                    allowed_shard_ids=_overnight_action_shard_ids(app, project, action),
                )
                if completed.status == "completed"
                else []
            )
            results.append(
                {
                    "action_id": completed.id,
                    "action": completed.action,
                    "status": completed.status,
                    "result": result,
                    "dispatches": dispatches,
                }
            )
            if dispatches:
                break
        except Exception as exc:
            failed = save_project_action(
                replace(claimed, status="failed", error=str(exc), result={"error": str(exc)}),
                _research_state_path(app),
            )
            results.append(
                {
                    "action_id": failed.id,
                    "action": failed.action,
                    "status": failed.status,
                    "error": str(exc),
                }
            )
            break
    return results


def _record_overnight_tick_event(
    app: FastAPI,
    project: ResearchProject,
    session: OvernightSession,
    **payload: Any,
) -> None:
    append_project_event(
        ProjectEvent(
            id=project_event_id(),
            project_id=project.id,
            run_id=project.active_run_id,
            type="overnight_tick",
            source="overnight_worker",
            subject_id=session.id,
            payload={"iteration": session.iteration, **payload},
        ),
        _research_state_path(app),
    )


def _overnight_manager_terminal_failure(
    app: FastAPI,
    project: ResearchProject,
    run: ResearchRun,
    thread_id: str,
    turn_id: str,
    *,
    validation_error: str | None = None,
) -> dict[str, Any] | None:
    terminal = _research_manager_terminal_state(app, thread_id, turn_id)
    if not isinstance(terminal, dict) or terminal.get("status") not in {"completed", "interrupted"}:
        return None
    started_event = _manager_turn_started_event(app, project.id, thread_id, turn_id)
    source_user_event_id = (
        started_event.payload.get("source_user_event_id")
        if started_event is not None and isinstance(started_event.payload, dict)
        else None
    )
    status = str(terminal.get("status") or "completed")
    if validation_error:
        message = f"Codex controller turn {status} without a valid structured ARIS response: {validation_error}"
    else:
        message = f"Codex controller turn {status} without a valid structured ARIS response"
    return _record_manager_terminal_failure(
        app,
        project,
        run,
        {**terminal, "status": "failed", "message": message},
        source_user_event_id=source_user_event_id if isinstance(source_user_event_id, str) else None,
        deliver=True,
    )


def _overnight_manager_round_made_progress(
    app: FastAPI,
    project_id: str,
    thread_id: str,
    turn_id: str,
    result: dict[str, Any],
) -> bool:
    if result.get("patch") is not None:
        return True
    binding_result = result.get("resource_binding_decisions")
    if isinstance(binding_result, dict) and any(
        isinstance(binding_result.get(key), int) and binding_result[key] > 0
        for key in ("accepted", "pending")
    ):
        return True
    for event in load_project_events(project_id, _research_state_path(app)):
        if event.payload.get("turn_id") != turn_id:
            continue
        if event.payload.get("thread_id") not in {None, thread_id}:
            continue
        if event.type == "manager_local_work":
            return True
        if event.type == "manager_reconciled" and (
            event.payload.get("patch_id")
            or (isinstance(event.payload.get("action_count"), int) and event.payload["action_count"] > 0)
        ):
            return True
    return False


def _run_overnight_tick(app: FastAPI, session: OvernightSession) -> OvernightSession:
    session = _overnight_session_by_id(app, session.id) or session
    if session.status != "running":
        return session
    if _iso_epoch(session.ends_at) <= time.time():
        return _finish_overnight_session(app, session, "completed", "time_limit_reached")
    project = _research_project_by_id(app, session.project_id)
    if project is None or not project.active_run_id:
        return _finish_overnight_session(app, session, "failed", "project_or_active_run_missing")
    run = _research_run_or_404(app, project.active_run_id)
    thread_id = _research_manager_thread_id(project)
    turn_id = project.aris_manager_last_turn_id
    if turn_id:
        _research_manager_active_turn_id(app, project)
    round_claim = (
        _overnight_manager_round_claim_event(app, project.id, thread_id, turn_id)
        if turn_id
        else None
    )
    session = _restore_overnight_session_from_round_claim(app, session, round_claim)
    if session.consecutive_failures >= session.policy.max_consecutive_failures:
        return _finish_overnight_session(app, session, "failed", "consecutive_failure_limit_reached")
    if session.no_progress_rounds >= session.policy.max_no_progress_rounds:
        return _finish_overnight_session(app, session, "completed", "no_progress_limit_reached")

    if turn_id and round_claim is None:
        try:
            result = _reconcile_research_manager(app, project, run)
        except ValueError as exc:
            result = _overnight_manager_terminal_failure(
                app,
                project,
                run,
                thread_id,
                turn_id,
                validation_error=str(exc),
            )
            if result is None:
                raise
        result_status = str(result.get("status") or "pending_reconcile")
        if result_status == "pending_reconcile":
            terminal_failure = _overnight_manager_terminal_failure(
                app,
                project,
                run,
                thread_id,
                turn_id,
            )
            if terminal_failure is None:
                _record_overnight_tick_event(app, project, session, manager_status="waiting", turn_id=turn_id)
                return save_overnight_session(
                    replace(session, last_action="aris_manager", last_error=None, last_tick_at=now_iso()),
                    _research_state_path(app),
                )
            result = terminal_failure
            result_status = "failed"

        if result_status == "failed":
            error = str(result.get("terminal_error") or "ARIS Manager turn failed")
            resulting_failures = session.consecutive_failures + 1
            _claim_overnight_manager_round(
                app,
                project,
                session,
                thread_id=thread_id,
                turn_id=turn_id,
                status="failed",
                resulting_iteration=session.iteration,
                resulting_consecutive_failures=resulting_failures,
                resulting_no_progress_rounds=session.no_progress_rounds,
                resulting_last_error=error,
            )
            updated = save_overnight_session(
                replace(
                    session,
                    consecutive_failures=resulting_failures,
                    last_action="aris_manager",
                    last_error=error,
                    last_tick_at=now_iso(),
                ),
                _research_state_path(app),
            )
            _record_overnight_tick_event(app, project, updated, manager_status="failed", turn_id=turn_id, error=error)
            if updated.consecutive_failures >= updated.policy.max_consecutive_failures:
                return _finish_overnight_session(app, updated, "failed", "consecutive_failure_limit_reached")
            return updated

        refreshed_project = _research_project_by_id(app, project.id) or project
        _deliver_reconciled_manager_summary(app, refreshed_project, run, result)
        was_overnight_round = _manager_turn_was_requested_by_overnight(
            app,
            project.id,
            thread_id,
            turn_id,
        )
        resulting_iteration = session.iteration + int(was_overnight_round)
        resulting_no_progress = session.no_progress_rounds
        if was_overnight_round:
            resulting_no_progress = (
                0
                if _overnight_manager_round_made_progress(
                    app,
                    project.id,
                    thread_id,
                    turn_id,
                    result,
                )
                else session.no_progress_rounds + 1
            )
        _claim_overnight_manager_round(
            app,
            refreshed_project,
            session,
            thread_id=thread_id,
            turn_id=turn_id,
            status="reconciled",
            resulting_iteration=resulting_iteration,
            resulting_consecutive_failures=0,
            resulting_no_progress_rounds=resulting_no_progress,
            resulting_last_error=None,
        )
        updated = save_overnight_session(
            replace(
                session,
                iteration=resulting_iteration,
                consecutive_failures=0,
                no_progress_rounds=resulting_no_progress,
                last_action="aris_manager",
                last_error=None,
                last_tick_at=now_iso(),
            ),
            _research_state_path(app),
        )
        _record_overnight_tick_event(
            app,
            refreshed_project,
            updated,
            manager_status="reconciled",
            turn_id=turn_id,
            reconciled=result.get("reconciled", 0),
        )
        if updated.no_progress_rounds >= updated.policy.max_no_progress_rounds:
            return _finish_overnight_session(app, updated, "completed", "no_progress_limit_reached")
        return updated

    active_shards = [
        shard
        for shard in load_research_shards(run.id, _research_state_path(app))
        if shard.status in ACTIVE_SHARD_STATUSES
    ]
    if active_shards:
        monitor_result = _monitor_research_project(app, project, None)
        remaining = [
            shard
            for shard in load_research_shards(run.id, _research_state_path(app))
            if shard.status in ACTIVE_SHARD_STATUSES
        ]
        if remaining:
            updated = save_overnight_session(
                replace(
                    session,
                    last_action="monitor",
                    last_error=None,
                    last_tick_at=now_iso(),
                ),
                _research_state_path(app),
            )
            _record_overnight_tick_event(
                app,
                project,
                updated,
                manager_status="waiting_for_active_shards",
                active_shard_ids=[shard.id for shard in remaining],
                monitor=monitor_result,
            )
            return updated

    pending_actions = _pending_overnight_actions(app, project)
    if pending_actions:
        action_results = _execute_overnight_actions(app, project, session, pending_actions)
        failures = sum(1 for row in action_results if row.get("status") == "failed")
        progressed = any(row.get("status") == "completed" for row in action_results)
        updated = save_overnight_session(
            replace(
                session,
                consecutive_failures=session.consecutive_failures + failures if failures else 0,
                no_progress_rounds=0 if progressed else session.no_progress_rounds,
                last_action=str(action_results[-1].get("action") or session.last_action) if action_results else session.last_action,
                last_error=next((str(row.get("error")) for row in reversed(action_results) if row.get("error")), None),
                last_tick_at=now_iso(),
            ),
            _research_state_path(app),
        )
        _record_overnight_tick_event(app, project, updated, manager_status="actions_executed", actions=action_results)
        if updated.consecutive_failures >= updated.policy.max_consecutive_failures:
            return _finish_overnight_session(app, updated, "failed", "consecutive_failure_limit_reached")
        return updated

    if session.iteration >= session.policy.max_iterations:
        return _finish_overnight_session(app, session, "completed", "max_iterations_reached")

    checkpoint = _create_overnight_code_checkpoint(app, project, session) if session.policy.snapshot_each_round else None
    manager_status, manager_error = _start_overnight_manager_turn(app, project, run, session)
    failures = 1 if manager_error else 0
    updated = save_overnight_session(
        replace(
            session,
            consecutive_failures=session.consecutive_failures + failures,
            last_action="aris_manager",
            last_error=manager_error,
            last_tick_at=now_iso(),
        ),
        _research_state_path(app),
    )
    _record_overnight_tick_event(
        app,
        project,
        updated,
        checkpoint=checkpoint,
        manager_status=manager_status,
        manager_error=manager_error,
    )
    if updated.consecutive_failures >= updated.policy.max_consecutive_failures:
        return _finish_overnight_session(app, updated, "failed", "consecutive_failure_limit_reached")
    return updated


def _overnight_progress_summary(iteration: int, results: list[dict[str, Any]], no_progress_rounds: int) -> str:
    if not results:
        return f"Night mode iteration {iteration}: no executable ARIS gate action; idle round {no_progress_rounds}."
    completed = [str(row.get("action") or "action") for row in results if row.get("status") == "completed"]
    failed = [str(row.get("action") or "action") for row in results if row.get("status") == "failed"]
    parts = [f"Night mode iteration {iteration}."]
    if completed:
        parts.append("Completed: " + ", ".join(completed) + ".")
    if failed:
        parts.append("Failed: " + ", ".join(failed) + ".")
    return " ".join(parts)


def _create_overnight_code_checkpoint(
    app: FastAPI,
    project: ResearchProject,
    session: OvernightSession,
) -> dict[str, Any] | None:
    workspace = _local_workspace_for_project(app, project)
    if workspace is None:
        return None
    inspected = inspect_workspace_path(project.id, workspace.local_root)
    inspected = save_local_workspace(replace(inspected, id=workspace.id), _research_state_path(app))
    if inspected.inspection_error:
        return {"status": "skipped", "error": inspected.inspection_error}
    active = active_code_snapshot_for_project(project, _research_state_path(app))
    if active is not None and active.commit == inspected.git_commit and not inspected.dirty:
        return {"status": "unchanged", "snapshot_id": active.id}
    try:
        event_id = project_event_id()
        patches_dir = (
            _research_runs_dir(app) / code_snapshot_patch_relative_dir(project.id)
            if _research_runs_dir(app) is not None
            else None
        )
        snapshot = create_code_snapshot(
            project.id,
            inspected,
            "git_plus_patch" if inspected.dirty else "git_only",
            patches_dir=patches_dir,
            created_by_event_id=event_id,
        )
        if (
            active is not None
            and active.commit == snapshot.commit
            and active.dirty_patch_sha256 == snapshot.dirty_patch_sha256
        ):
            return {"status": "unchanged", "snapshot_id": active.id}
        snapshot = save_code_snapshot(snapshot, _research_state_path(app))
        save_research_project(
            replace(project, active_code_snapshot_id=snapshot.id),
            _research_state_path(app),
        )
        mark_readiness_stale_for_snapshot(project.id, snapshot.id, _research_state_path(app))
        append_project_event(
            ProjectEvent(
                id=event_id,
                project_id=project.id,
                run_id=project.active_run_id,
                type="code_snapshot_created",
                source="overnight_worker",
                subject_id=snapshot.id,
                payload={"session_id": session.id, "iteration": session.iteration + 1},
            ),
            _research_state_path(app),
        )
        return {"status": "created", "snapshot_id": snapshot.id, "sync_policy": snapshot.sync_policy}
    except (OSError, ValueError) as exc:
        return {"status": "skipped", "error": str(exc)}


def _finish_overnight_session(
    app: FastAPI,
    session: OvernightSession,
    status: str,
    reason: str,
) -> OvernightSession:
    saved = save_overnight_session(
        replace(session, status=status, stop_reason=reason, last_tick_at=now_iso()),
        _research_state_path(app),
    )
    project = _research_project_by_id(app, session.project_id)
    if project is not None:
        append_project_event(
            ProjectEvent(
                id=project_event_id(),
                project_id=project.id,
                run_id=project.active_run_id,
                type="overnight_stopped",
                source="overnight_worker",
                subject_id=session.id,
                payload={"status": status, "reason": reason, "iteration": session.iteration},
            ),
            _research_state_path(app),
        )
    return saved


def _auto_dispatch_overnight_shards(
    app: FastAPI,
    project: ResearchProject,
    session: OvernightSession,
    *,
    allowed_shard_ids: set[str],
) -> list[dict[str, Any]]:
    if not project.active_run_id or not allowed_shard_ids:
        return []
    run = _research_run_or_404(app, project.active_run_id)
    shards = load_research_shards(run.id, _research_state_path(app))
    servers = load_research_servers(_research_servers_path(app))
    decisions = schedule_research_shards(
        run,
        shards,
        servers,
        latest_resource_snapshots(
            _research_state_path(app),
            ttl_seconds=RESEARCH_RESOURCE_SNAPSHOT_TTL_SECONDS,
        ),
        load_server_readiness(project.id, _research_state_path(app)),
    )
    server_by_id = {server.id: server for server in servers}
    results: list[dict[str, Any]] = []
    dispatched_shard_ids: set[str] = set()

    for shard in shards:
        if (
            shard.id not in allowed_shard_ids
            or shard.status != "ready"
            or not shard.server_id
        ):
            continue
        server = server_by_id.get(shard.server_id)
        if server is None:
            continue
        try:
            result = _dispatch_research_shard(
                app,
                run,
                shard.id,
                {"approved": True},
                overnight_full_access=session.policy.auto_full_access,
            )
            results.append({"shard_id": shard.id, "server_id": server.id, "status": "dispatched", **result})
        except Exception as exc:
            results.append({"shard_id": shard.id, "server_id": server.id, "status": "failed", "error": str(exc)})
        dispatched_shard_ids.add(shard.id)

    for decision in decisions:
        if decision.shard_id not in allowed_shard_ids or decision.shard_id in dispatched_shard_ids:
            continue
        if decision.decision not in {"ready", "ask"} or not decision.server_id:
            continue
        current_shards = load_research_shards(run.id, _research_state_path(app))
        shard = next((row for row in current_shards if row.id == decision.shard_id), None)
        server = server_by_id.get(decision.server_id)
        if shard is None or server is None:
            continue
        assigned = replace(shard, server_id=server.id, remote_cwd=shard.remote_cwd or server.remote_cwd, status="ready")
        _replace_research_shard(run.id, current_shards, assigned, app)
        try:
            result = _dispatch_research_shard(
                app,
                run,
                assigned.id,
                {"approved": True},
                overnight_full_access=session.policy.auto_full_access,
            )
            results.append({"shard_id": assigned.id, "server_id": server.id, "status": "dispatched", **result})
        except Exception as exc:
            results.append({"shard_id": assigned.id, "server_id": server.id, "status": "failed", "error": str(exc)})
    return results


def _probe_research_servers_payload(app: FastAPI, payload: dict[str, Any]) -> dict[str, Any]:
    requested_id = _payload_optional_text(payload, "server_id")
    requested_project_id = _payload_optional_text(payload, "project_id")
    servers = load_research_servers(_research_servers_path(app))
    selected = [server for server in servers if server.enabled and (requested_id is None or server.id == requested_id)]
    if requested_id and not selected:
        raise HTTPException(status_code=404, detail="research server not found")
    project = _research_project_by_id(app, requested_project_id) if requested_project_id else _research_project_by_id(app, "current")
    snapshots = []
    events = []
    for research_server in selected:
        probe_payload, error = probe_ssh_research_resources(
            research_server.ssh,
            research_server.remote_cwd,
            password=research_server.password,
            timeout_seconds=research_server.command_timeout_seconds,
        )
        snapshot = resource_snapshot_from_probe_payload(research_server, probe_payload, error)
        saved = save_resource_snapshot(snapshot, _research_state_path(app))
        snapshots.append(saved.to_dict())
        if project is not None:
            event = append_project_event(
                ProjectEvent(
                    id=project_event_id(),
                    project_id=project.id,
                    run_id=project.active_run_id,
                    type="resource_snapshot",
                    source="probe",
                    subject_id=research_server.id,
                    payload={
                        "server_id": saved.server_id,
                        "probe_status": saved.probe_status,
                        "online": saved.online,
                        "remote_cwd_ok": saved.remote_cwd_ok,
                        "error": saved.error,
                        "observed_at": saved.observed_at,
                    },
                ),
                _research_state_path(app),
            )
            events.append(event.to_dict())
    return {"snapshots": snapshots, "events": events}


def _confirm_probe_resources_action(
    app: FastAPI,
    project: ResearchProject,
    action_row: ResearchAction,
) -> tuple[ResearchAction, dict[str, Any]]:
    probe_result = _probe_research_servers_payload(
        app,
        {"project_id": project.id, "server_id": action_row.server_id} if action_row.server_id else {"project_id": project.id},
    )
    result = {
        "snapshots": probe_result["snapshots"],
        "events": probe_result["events"],
    }
    completed = save_project_action(
        replace(action_row, status="completed", result=result),
        _research_state_path(app),
    )
    return completed, result


def _execute_research_chat_action(
    app: FastAPI,
    project: ResearchProject,
    action_row: ResearchAction,
    payload: dict[str, Any],
) -> tuple[ResearchAction, dict[str, Any]]:
    if action_row.action == "confirm_resource_binding":
        return _confirm_resource_binding_action(app, project, action_row, payload)
    if action_row.action == "probe_resources":
        return _confirm_probe_resources_action(app, project, action_row)
    if action_row.action == "prepare_server":
        return _confirm_prepare_server_action(app, project, action_row, payload)
    if action_row.action == "schedule":
        return _confirm_schedule_action(app, project, action_row)
    if action_row.action == "monitor":
        return _confirm_monitor_action(app, project, action_row)
    if action_row.action == "collect_artifacts":
        return _confirm_collect_artifacts_action(app, project, action_row)
    if action_row.action == "analyze_results":
        return _confirm_analyze_results_action(app, project, action_row)
    if action_row.action == "plan_followups":
        return _confirm_plan_followups_action(app, project, action_row)
    raise HTTPException(status_code=400, detail=f"research action {action_row.action} cannot be confirmed yet")


def _auto_execute_safe_project_actions(
    app: FastAPI,
    project: ResearchProject,
    actions: list[ResearchAction],
) -> list[dict[str, Any]]:
    if project.orchestration_mode != "auto_safe":
        return []
    results: list[dict[str, Any]] = []
    for action_row in actions:
        if (
            action_row.status != "pending"
            or action_row.action not in {"probe_resources", "monitor"}
            or action_row.safe_auto is not True
        ):
            continue
        completed, action_result = _execute_research_chat_action(app, project, action_row, {})
        results.append(
            {"action_id": completed.id, "action": completed.action, "status": completed.status, **action_result}
        )
    return results


def _confirm_resource_binding_action(
    app: FastAPI,
    project: ResearchProject,
    action_row: ResearchAction,
    payload: dict[str, Any],
) -> tuple[ResearchAction, dict[str, Any]]:
    state_path = _research_state_path(app)
    current = next(
        (
            binding
            for binding in load_project_server_bindings(project.id, state_path)
            if binding.server_id == action_row.server_id
        ),
        None,
    )
    if current is None:
        raise HTTPException(status_code=409, detail="resource binding no longer exists")
    expected_version = action_row.payload.get("expected_binding_version")
    expected_revision = action_row.payload.get("expected_inventory_revision")
    requested_version = payload.get("expected_binding_version", expected_version)
    requested_revision = payload.get("expected_inventory_revision", expected_revision)
    if (
        current.version != expected_version
        or current.inventory_revision != expected_revision
        or requested_version != expected_version
        or requested_revision != expected_revision
    ):
        raise HTTPException(status_code=409, detail="resource binding confirmation is stale; recompute matches")
    candidate_id = _payload_text(payload, "code_candidate_id")
    packet = action_row.payload.get("candidate_packet")
    candidates = packet.get("code_candidates") if isinstance(packet, dict) else None
    selected = next(
        (
            row
            for row in candidates or []
            if isinstance(row, dict) and row.get("id") == candidate_id
        ),
        None,
    )
    if selected is None:
        raise HTTPException(status_code=400, detail="code candidate is not part of this binding action")
    metadata = selected.get("metadata") if isinstance(selected.get("metadata"), dict) else {}
    mode = str(metadata.get("mode") or "")
    if mode not in {"reuse_existing", "managed_deploy"}:
        raise HTTPException(status_code=400, detail="code candidate has an invalid binding mode")
    delegated = payload.get("confirmation_source") == "codex_controller"
    confirmation_evidence = (
        "ARIS Manager confirmed this listed server resource candidate under overnight autonomy"
        if delegated
        else "user confirmed this listed server resource candidate"
    )
    decision_source = "codex_manager_confirmation" if delegated else "user_confirmation"
    accepted = save_project_server_binding(
        ProjectServerBinding(
            project_id=current.project_id,
            server_id=current.server_id,
            inventory_revision=current.inventory_revision,
            version=current.version + 1,
            status="accepted",
            code_mode=mode,
            code_candidate_id=candidate_id,
            code_path=_payload_optional_text(selected, "path"),
            code_fingerprint=dict(metadata) if mode == "reuse_existing" else {},
            dataset_bindings=current.dataset_bindings,
            environment_candidate_id=current.environment_candidate_id,
            environment_path=current.environment_path,
            environment_kind=current.environment_kind,
            confidence=float(selected.get("score", current.confidence)),
            evidence=[
                *[str(item) for item in selected.get("evidence", []) if str(item).strip()],
                confirmation_evidence,
            ],
            decision_source=decision_source,
        ),
        state_path,
    )
    completed = save_project_action(
        replace(
            action_row,
            status="completed",
            result={"binding": accepted.to_dict(), "selected_candidate_id": candidate_id},
        ),
        state_path,
    )
    append_project_event(
        ProjectEvent(
            id=project_event_id(),
            project_id=project.id,
            run_id=project.active_run_id,
            type="resource_binding_updated",
            source=decision_source,
            subject_id=current.server_id,
            payload={
                "binding_version": accepted.version,
                "inventory_revision": accepted.inventory_revision,
                "status": accepted.status,
                "code_mode": accepted.code_mode,
            },
        ),
        state_path,
    )
    return completed, {"binding": accepted.to_dict(), "selected_candidate_id": candidate_id}


def _confirm_prepare_server_action(
    app: FastAPI,
    project: ResearchProject,
    action_row: ResearchAction,
    payload: dict[str, Any],
) -> tuple[ResearchAction, dict[str, Any]]:
    requested_ids = [action_row.server_id] if action_row.server_id else None
    if requested_ids is None and isinstance(payload.get("server_ids"), list):
        requested_ids = [item for item in payload["server_ids"] if isinstance(item, str) and item.strip()]
    selected_ids = set(requested_ids) if requested_ids else None
    servers = [
        research_server
        for research_server in load_research_servers(_research_servers_path(app))
        if research_server.enabled and (selected_ids is None or research_server.id in selected_ids)
    ]
    if selected_ids and len(servers) != len(selected_ids):
        raise HTTPException(status_code=404, detail="one or more research servers were not found")
    results = []
    try:
        for research_server in servers:
            results.append(_prepare_research_project_server(app, project, research_server, payload))
    except ValueError as exc:
        failed = save_project_action(
            replace(action_row, status="failed", error=str(exc), result={"prepared": len(results), "results": results}),
            _research_state_path(app),
        )
        return failed, {"prepared": len(results), "results": results, "error": str(exc)}
    result = {"prepared": len(results), "results": results}
    completed = save_project_action(
        replace(action_row, status="completed", result=result),
        _research_state_path(app),
    )
    return completed, result


def _confirm_monitor_action(
    app: FastAPI,
    project: ResearchProject,
    action_row: ResearchAction,
) -> tuple[ResearchAction, dict[str, Any]]:
    result = _monitor_research_project(app, project, action_row.server_id)
    completed = save_project_action(
        replace(action_row, status="completed", result=result),
        _research_state_path(app),
    )
    return completed, result


def _monitor_research_project(app: FastAPI, project: ResearchProject, server_id: str | None = None) -> dict[str, Any]:
    snapshots = _monitor_research_servers(app, project, server_id)
    result = _monitor_result_from_snapshots(snapshots)
    reconciliation = _reconcile_research_shards_from_monitor(app, project, snapshots)
    result.update(reconciliation)
    return result


def _monitor_research_servers(app: FastAPI, project: ResearchProject, server_id: str | None = None) -> list[dict[str, Any]]:
    servers = [
        research_server
        for research_server in load_research_servers(_research_servers_path(app))
        if research_server.enabled and (server_id is None or research_server.id == server_id)
    ]
    if server_id and not servers:
        raise HTTPException(status_code=404, detail="research server not found")
    snapshots = []
    for research_server in servers:
        snapshot = collect_ssh_snapshot(
            research_server.id,
            research_server.label,
            research_server.ssh,
            password=research_server.password,
            timeout_seconds=research_server.command_timeout_seconds,
        )
        snapshots.append(snapshot.to_dict())
    result = _monitor_result_from_snapshots(snapshots)
    append_project_event(
        ProjectEvent(
            id=project_event_id(),
            project_id=project.id,
            run_id=project.active_run_id,
            type="monitor_snapshot",
            source="monitor",
            subject_id=server_id,
            payload=result,
        ),
        _research_state_path(app),
    )
    return snapshots


def _monitor_result_from_snapshots(snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    statuses: dict[str, int] = {}
    sessions = 0
    screen_sessions = 0
    errors = 0
    hosts = []
    for snapshot in snapshots:
        host_sessions = snapshot.get("sessions") if isinstance(snapshot.get("sessions"), list) else []
        host_screen_sessions = snapshot.get("screen_sessions") if isinstance(snapshot.get("screen_sessions"), list) else []
        host_errors = snapshot.get("errors") if isinstance(snapshot.get("errors"), list) else []
        sessions += len(host_sessions)
        screen_sessions += len(host_screen_sessions)
        errors += len(host_errors)
        status_counts: dict[str, int] = {}
        for session in host_sessions:
            if not isinstance(session, dict):
                continue
            status = str(session.get("status") or "unknown")
            statuses[status] = statuses.get(status, 0) + 1
            status_counts[status] = status_counts.get(status, 0) + 1
        hosts.append(
            {
                "host_id": snapshot.get("host_id"),
                "host_label": snapshot.get("host_label"),
                "sessions": len(host_sessions),
                "screen_sessions": len(host_screen_sessions),
                "errors": len(host_errors),
                "statuses": status_counts,
            }
        )
    result = {
        "servers": len(snapshots),
        "sessions": sessions,
        "screen_sessions": screen_sessions,
        "errors": errors,
        "hosts": hosts,
    }
    for status, count in statuses.items():
        result[status] = count
    return result


def _reconcile_research_shards_from_monitor(
    app: FastAPI,
    project: ResearchProject,
    snapshots: list[dict[str, Any]],
) -> dict[str, Any]:
    if not project.active_run_id:
        return {"reconciled_shards": 0, "completed_shards": 0, "failed_shards": 0, "waiting_shards": 0}
    shards = load_research_shards(project.active_run_id, _research_state_path(app))
    sessions_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for snapshot in snapshots:
        host_id = snapshot.get("host_id")
        if not isinstance(host_id, str) or not host_id:
            continue
        sessions = snapshot.get("sessions") if isinstance(snapshot.get("sessions"), list) else []
        for session in sessions:
            if not isinstance(session, dict):
                continue
            screen_session = session.get("screen_session")
            if isinstance(screen_session, str) and screen_session:
                sessions_by_key[(host_id, screen_session)] = session
    servers_by_id = {
        research_server.id: research_server
        for research_server in load_research_servers(_research_servers_path(app))
    }

    updated_shards: list[ResearchShard] = []
    reconciled = 0
    completed = 0
    failed = 0
    waiting = 0
    terminal_statuses = {"completed", "failed", "collected"}
    active_statuses = {"dispatching", "running", "waiting", "collecting"}
    for shard in shards:
        if not shard.server_id or shard.status in terminal_statuses or shard.status not in active_statuses:
            updated_shards.append(shard)
            continue
        session = None
        if shard.worker_lifecycle_path:
            research_server = servers_by_id.get(shard.server_id)
            if research_server is not None:
                lifecycle, lifecycle_error = read_ssh_worker_lifecycle(
                    research_server.ssh,
                    shard.worker_lifecycle_path,
                    password=research_server.password,
                    timeout_seconds=research_server.command_timeout_seconds,
                )
                if lifecycle is not None:
                    session = _session_from_worker_lifecycle(shard, lifecycle)
                elif lifecycle_error and not shard.screen_session:
                    session = {
                        "status": "failed",
                        "error": lifecycle_error,
                        "last_event": "worker_lifecycle_error",
                    }
        if session is None and shard.screen_session:
            session = sessions_by_key.get((shard.server_id, shard.screen_session))
        if session is None:
            updated_shards.append(shard)
            continue
        session_status = str(session.get("status") or "").strip().lower()
        next_status = _research_shard_status_from_session(session_status)
        if next_status is None:
            updated_shards.append(shard)
            continue
        last_error = _session_error_text(session) if next_status == "failed" else None
        updated = replace(shard, status=next_status, last_error=last_error)
        updated_shards.append(updated)
        if updated.status == shard.status and updated.last_error == shard.last_error:
            continue
        reconciled += 1
        if next_status == "completed":
            completed += 1
            _append_reconciled_shard_event(app, project, updated, session, "shard_completed")
        elif next_status == "failed":
            failed += 1
            _append_reconciled_shard_event(app, project, updated, session, "shard_failed")
        elif next_status == "waiting":
            waiting += 1

    if reconciled:
        save_research_shards(project.active_run_id, updated_shards, _research_state_path(app))
    return {
        "reconciled_shards": reconciled,
        "completed_shards": completed,
        "failed_shards": failed,
        "waiting_shards": waiting,
    }


def _session_from_worker_lifecycle(shard: ResearchShard, lifecycle: dict[str, Any]) -> dict[str, Any]:
    status = str(lifecycle.get("status") or "").strip().lower()
    if status in {"timed_out", "interrupted"}:
        status = "failed"
    return {
        "status": status,
        "source": "worker_lifecycle",
        "screen_session": shard.screen_session,
        "last_event": "worker_lifecycle",
        "last_response": lifecycle.get("final_message"),
        "error": lifecycle.get("error"),
        "exit_code": lifecycle.get("exit_code"),
        "started_at": lifecycle.get("started_at"),
        "ended_at": lifecycle.get("ended_at"),
    }


def _research_shard_status_from_session(session_status: str) -> str | None:
    if session_status == "completed":
        return "completed"
    if session_status == "failed":
        return "failed"
    if session_status == "waiting":
        return "waiting"
    if session_status == "running":
        return "running"
    return None


def _session_error_text(session: dict[str, Any]) -> str:
    error = session.get("error")
    if isinstance(error, str) and error.strip():
        return error.strip()
    response = session.get("last_response")
    if isinstance(response, str) and response.strip():
        return response.strip()
    event = session.get("last_event")
    if isinstance(event, str) and event.strip():
        return event.strip()
    return "remote session reported failed"


def _append_reconciled_shard_event(
    app: FastAPI,
    project: ResearchProject,
    shard: ResearchShard,
    session: dict[str, Any],
    event_type: str,
) -> None:
    append_project_event(
        ProjectEvent(
            id=project_event_id(),
            project_id=project.id,
            run_id=project.active_run_id,
            type=event_type,
            source="monitor",
            subject_id=shard.id,
            payload={
                "server_id": shard.server_id,
                "screen_session": shard.screen_session,
                "session_status": session.get("status"),
                "last_event": session.get("last_event"),
                "last_response": session.get("last_response"),
                "exit_code": session.get("exit_code"),
                "started_at": session.get("started_at"),
                "ended_at": session.get("ended_at"),
            },
        ),
        _research_state_path(app),
    )


def _confirm_collect_artifacts_action(
    app: FastAPI,
    project: ResearchProject,
    action_row: ResearchAction,
) -> tuple[ResearchAction, dict[str, Any]]:
    if not project.active_run_id:
        raise HTTPException(status_code=400, detail="research project has no active run")
    run = _research_run_or_404(app, project.active_run_id)
    shards = load_research_shards(run.id, _research_state_path(app))
    targets = _collect_artifact_targets(shards, action_row.shard_id)
    results = []
    for shard in targets:
        collected = _collect_research_shard_artifacts(app, run, load_research_shards(run.id, _research_state_path(app)), shard)
        result = {
            "shard_id": collected["shard"]["id"],
            "artifact_status": collected["shard"]["artifact_status"],
            "collected_count": collected["manifest"].get("collected_count"),
            "skipped_count": collected["manifest"].get("skipped_count"),
            "error": collected.get("error"),
        }
        results.append(result)
    summary = {
        "attempted": len(targets),
        "collected": sum(1 for result in results if result["artifact_status"] == "collected"),
        "partial": sum(1 for result in results if result["artifact_status"] == "partial"),
        "failed": sum(1 for result in results if result["artifact_status"] == "failed"),
        "results": results,
    }
    completed = save_project_action(
        replace(action_row, status="completed", result=summary),
        _research_state_path(app),
    )
    return completed, summary


def _collect_artifact_targets(shards: list[ResearchShard], shard_id: str | None) -> list[ResearchShard]:
    if shard_id:
        shard = _research_shard_or_404(shards, shard_id)
        return [shard]
    return [
        shard
        for shard in shards
        if shard.status in {"completed", "failed"} and shard.artifact_status in {"not_collected", "failed", "partial"}
    ]


def _confirm_analyze_results_action(
    app: FastAPI,
    project: ResearchProject,
    action_row: ResearchAction,
) -> tuple[ResearchAction, dict[str, Any]]:
    if not project.active_run_id:
        raise HTTPException(status_code=400, detail="research project has no active run")
    run = _research_run_or_404(app, project.active_run_id)
    shards = load_research_shards(run.id, _research_state_path(app))
    targets = _analysis_targets(shards, action_row.shard_id)
    reports = [_analyze_collected_shard(app, project, run, shard) for shard in targets]
    artifact_paths = []
    for report in reports:
        artifact_paths.extend(report.get("artifact_paths", []))
    summary = {
        "analyzed_shards": len(reports),
        "artifact_paths": artifact_paths,
        "reports": reports,
    }
    completed = save_project_action(
        replace(action_row, status="completed", result=summary),
        _research_state_path(app),
    )
    return completed, summary


def _analysis_targets(shards: list[ResearchShard], shard_id: str | None) -> list[ResearchShard]:
    if shard_id:
        shard = _research_shard_or_404(shards, shard_id)
        if shard.artifact_status != "collected":
            raise HTTPException(status_code=409, detail="research shard artifacts are not collected")
        return [shard]
    return [shard for shard in shards if shard.artifact_status == "collected"]


def _analyze_collected_shard(
    app: FastAPI,
    project: ResearchProject,
    run: ResearchRun,
    shard: ResearchShard,
) -> dict[str, Any]:
    artifacts = _read_collected_artifact_snippets(run.id, shard.id, _research_runs_dir(app))
    artifact_paths = [artifact["path"] for artifact in artifacts]
    snippets = [
        f"{artifact['path']}: {artifact['snippet']}"
        for artifact in artifacts
        if artifact.get("snippet")
    ]
    summary = _analysis_summary_text(shard, artifact_paths, snippets)
    result_to_claim = _result_to_claim_from_analysis(shard, artifact_paths, snippets)
    iteration_policy = _iteration_policy_from_result_to_claim(result_to_claim)
    next_recommendation = (
        "Review this operational analysis in the project chat, then decide whether to run ablations, "
        "repair failures, or invoke ARIS result-to-claim before making scientific claims."
    )
    payload = {
        "summary": summary,
        "artifact_paths": artifact_paths,
        "artifacts": artifacts,
        "result_to_claim": result_to_claim,
        "iteration_policy": iteration_policy,
        "next_recommendation": next_recommendation,
    }
    event = append_project_event(
        ProjectEvent(
            id=project_event_id(),
            project_id=project.id,
            run_id=run.id,
            type="analysis_created",
            source="analyzer",
            subject_id=shard.id,
            payload=payload,
        ),
        _research_state_path(app),
    )
    return {
        "event_id": event.id,
        "shard_id": shard.id,
        "summary": summary,
        "artifact_paths": artifact_paths,
        "result_to_claim": result_to_claim,
        "iteration_policy": iteration_policy,
        "next_recommendation": next_recommendation,
    }


def _read_collected_artifact_snippets(run_id: str, shard_id: str, runs_dir: Path | None) -> list[dict[str, Any]]:
    root = (runs_dir or Path("research-runs")) / slugify(run_id, "run") / "shards" / slugify(shard_id, "shard")
    manifest_path = root / "artifact-manifest.json"
    if not manifest_path.is_file():
        return []
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    files = manifest.get("files")
    if not isinstance(files, list):
        return []
    artifacts = []
    artifact_root = root / "artifacts"
    for row in files[:ANALYSIS_MAX_ARTIFACTS]:
        if not isinstance(row, dict):
            continue
        path = row.get("path")
        if not isinstance(path, str) or not path.strip():
            continue
        try:
            relative = _safe_collected_artifact_path(path)
        except ValueError:
            continue
        target = artifact_root / relative
        snippet = ""
        if target.is_file():
            try:
                snippet = target.read_text(encoding="utf-8", errors="replace")[:ANALYSIS_ARTIFACT_SNIPPET_CHARS]
            except OSError:
                snippet = ""
        artifacts.append({"path": relative.as_posix(), "size": row.get("size"), "snippet": snippet})
    return artifacts


def _safe_collected_artifact_path(value: str) -> Path:
    path = Path(value.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("artifact path must stay inside collected artifact root")
    return path


def _analysis_summary_text(shard: ResearchShard, artifact_paths: list[str], snippets: list[str]) -> str:
    if not artifact_paths:
        return f"No readable collected artifact manifest was found for {shard.id}."
    text = f"Collected {len(artifact_paths)} artifact files from {shard.id}: " + ", ".join(artifact_paths) + "."
    if snippets:
        text += " Key snippets: " + " | ".join(snippets)[:1200]
    return text


def _result_to_claim_from_analysis(shard: ResearchShard, artifact_paths: list[str], snippets: list[str]) -> dict[str, Any]:
    combined = "\n".join(snippets).lower()
    if not artifact_paths:
        return {
            "verdict": "failed_setup",
            "claim_supported": "no",
            "failure_mode": "artifact_missing",
            "confidence": "medium",
            "supported_claims": [],
            "missing_evidence": ["readable artifact manifest", "experiment metrics", "execution log"],
            "source": "heuristic_analyzer",
        }
    failure_markers = ["oom", "out of memory", "traceback", "runtimeerror", "nan", "crash", "exception", "failed"]
    negative_markers = ["no improvement", "worse", "regression", "below baseline", "not improve", "negative"]
    positive_markers = ["improvement", "better", "beats baseline", "outperform", "higher accuracy", "lower loss", "passed"]
    if any(marker in combined for marker in failure_markers):
        return {
            "verdict": "failed_setup",
            "claim_supported": "no",
            "failure_mode": "runtime_or_metric_failure",
            "confidence": "medium",
            "supported_claims": [],
            "missing_evidence": ["clean rerun", "failure diagnosis", "sanity check"],
            "source": "heuristic_analyzer",
        }
    if any(marker in combined for marker in negative_markers):
        return {
            "verdict": "negative",
            "claim_supported": "no",
            "failure_mode": "method_signal",
            "confidence": "medium",
            "supported_claims": [],
            "missing_evidence": ["sanity check", "bounded repair sweep", "baseline comparison table"],
            "source": "heuristic_analyzer",
        }
    if any(marker in combined for marker in positive_markers):
        return {
            "verdict": "weak_positive",
            "claim_supported": "partial",
            "failure_mode": "",
            "confidence": "low",
            "supported_claims": [f"{shard.id} may contain a promising signal"],
            "missing_evidence": ["replication", "ablation", "result-to-claim review"],
            "source": "heuristic_analyzer",
        }
    return {
        "verdict": "inconclusive",
        "claim_supported": "partial",
        "failure_mode": "insufficient_signal",
        "confidence": "low",
        "supported_claims": [],
        "missing_evidence": ["structured metrics", "baseline comparison", "result-to-claim review"],
        "source": "heuristic_analyzer",
    }


def _iteration_policy_from_result_to_claim(result_to_claim: dict[str, Any]) -> dict[str, Any]:
    verdict = str(result_to_claim.get("verdict") or "").strip()
    claim_supported = str(result_to_claim.get("claim_supported") or "").strip()
    if verdict == "failed_setup":
        return {
            "next_step": "repair_or_collect",
            "rationale": "the current evidence is blocked by missing or failed execution artifacts",
            "recommended_shards": ["sanity_check", "repair_setup"],
        }
    if verdict == "negative" or claim_supported == "no":
        return {
            "next_step": "repair_or_sweep",
            "rationale": "negative evidence should trigger a bounded sanity check and repair sweep before pivoting",
            "recommended_shards": ["sanity_check", "repair_sweep"],
        }
    if verdict == "weak_positive":
        return {
            "next_step": "ablate_or_replicate",
            "rationale": "a weak positive signal needs replication and ablation before any stronger claim",
            "recommended_shards": ["claim_review", "ablation"],
        }
    return {
        "next_step": "clarify_evidence",
        "rationale": "the evidence is not structured enough to decide a scientific claim",
        "recommended_shards": ["claim_review", "small_probe"],
    }


def _confirm_plan_followups_action(
    app: FastAPI,
    project: ResearchProject,
    action_row: ResearchAction,
) -> tuple[ResearchAction, dict[str, Any]]:
    if not project.active_run_id:
        raise HTTPException(status_code=400, detail="research project has no active run")
    run = _research_run_or_404(app, project.active_run_id)
    shards = load_research_shards(run.id, _research_state_path(app))
    analysis_event = _analysis_event_for_followup(app, project, action_row.shard_id)
    patch = _followup_plan_patch_from_action_payload(project, run, analysis_event, action_row)
    patch_source = "manager_action" if patch is not None else "fallback_template"
    if patch is None:
        patch = _followup_plan_patch_from_analysis(project, run, analysis_event, shards)
    updated_project, updated_run, updated_shards, applied_patch = apply_plan_patch(project, run, shards, patch)
    saved_project = save_research_project(updated_project, _research_state_path(app))
    saved_run = save_research_run(updated_run, _research_state_path(app))
    saved_shards = save_research_shards(saved_run.id, updated_shards, _research_state_path(app))
    saved_patch = save_plan_patch(applied_patch, _research_state_path(app))
    new_ids = {
        operation["shard"]["id"]
        for operation in saved_patch.operations
        if operation.get("op") == "create_or_update_shard" and isinstance(operation.get("shard"), dict)
    }
    resource_preview = _followup_resource_preview(app, saved_project, saved_run, saved_shards, new_ids)
    result = {
        "project_id": saved_project.id,
        "run_id": saved_run.id,
        "patch_id": saved_patch.id,
        "analysis_event_id": analysis_event.id,
        "patch_source": patch_source,
        "created_shards": sum(1 for shard in saved_shards if shard.id in new_ids),
        "shard_ids": sorted(new_ids),
        "resource_preview": resource_preview,
    }
    completed = save_project_action(
        replace(action_row, status="completed", result=result),
        _research_state_path(app),
    )
    return completed, result


def _followup_resource_preview(
    app: FastAPI,
    project: ResearchProject,
    run: ResearchRun,
    shards: list[ResearchShard],
    shard_ids: set[str],
) -> list[dict[str, Any]]:
    if not shard_ids:
        return []
    snapshots = latest_resource_snapshots(
        _research_state_path(app),
        ttl_seconds=RESEARCH_RESOURCE_SNAPSHOT_TTL_SECONDS,
    )
    readiness = load_server_readiness(project.id, _research_state_path(app))
    decisions = schedule_research_shards(
        run,
        shards,
        load_research_servers(_research_servers_path(app)),
        snapshots,
        readiness,
    )
    return [decision.to_dict() for decision in decisions if decision.shard_id in shard_ids]


def _analysis_event_for_followup(app: FastAPI, project: ResearchProject, shard_id: str | None) -> ProjectEvent:
    events = [
        event
        for event in load_project_events(project.id, _research_state_path(app))
        if event.type == "analysis_created" and (shard_id is None or event.subject_id == shard_id)
    ]
    if not events:
        raise HTTPException(status_code=409, detail="no analysis memory is available for follow-up planning")
    return events[-1]


def _followup_plan_patch_from_action_payload(
    project: ResearchProject,
    run: ResearchRun,
    analysis_event: ProjectEvent,
    action_row: ResearchAction,
) -> PlanPatch | None:
    operations = action_row.payload.get("plan_operations") if isinstance(action_row.payload, dict) else None
    if operations is None:
        return None
    if not isinstance(operations, list):
        raise HTTPException(status_code=400, detail="plan_followups action payload plan_operations must be a list")
    if not operations:
        return None
    try:
        return _plan_patch_from_manager_payload(
            project,
            run,
            analysis_event,
            {"plan_operations": operations},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _followup_plan_patch_from_analysis(
    project: ResearchProject,
    run: ResearchRun,
    event: ProjectEvent,
    shards: list[ResearchShard],
) -> PlanPatch:
    source_shard_id = event.subject_id or "analysis"
    payload = event.payload if isinstance(event.payload, dict) else {}
    summary = str(payload.get("summary") or "").strip()
    result_to_claim = payload.get("result_to_claim") if isinstance(payload.get("result_to_claim"), dict) else {}
    iteration_policy = payload.get("iteration_policy") if isinstance(payload.get("iteration_policy"), dict) else {}
    base_id = slugify(source_shard_id, "analysis")
    existing_ids = {shard.id for shard in shards}
    operations: list[dict[str, Any]] = [
        {
            "op": "update_intent",
            "path": "/open_questions/-",
            "value": f"Plan follow-up experiments from {source_shard_id}: {summary[:180] or 'analysis is ready.'}",
        }
    ]
    for shard in _followup_shard_specs(run, source_shard_id, base_id, summary, result_to_claim, iteration_policy):
        if shard["id"] not in existing_ids:
            operations.append({"op": "create_or_update_shard", "shard": shard})
    patch = PlanPatch(
        id=plan_patch_id(),
        project_id=project.id,
        run_id=run.id,
        source_event_id=event.id,
        operations=operations,
    )
    return patch


def _followup_shard_specs(
    run: ResearchRun,
    source_shard_id: str,
    base_id: str,
    summary: str,
    result_to_claim: dict[str, Any] | None = None,
    iteration_policy: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    objective = run.objective or "research follow-up"
    result_to_claim = result_to_claim if isinstance(result_to_claim, dict) else {}
    iteration_policy = iteration_policy if isinstance(iteration_policy, dict) else {}
    verdict = str(result_to_claim.get("verdict") or "").strip()
    next_step = str(iteration_policy.get("next_step") or "").strip()
    if next_step in {"repair_or_sweep", "repair_or_collect"} or verdict in {"negative", "failed_setup"}:
        sanity_assignment = (
            "Use ARIS analyze-results and result-to-claim to perform a focused sanity and failure-mode check before any new claim. "
            f"Source shard: {source_shard_id}. Objective: {objective}. Analysis summary: {summary or 'No summary text was recorded.'} "
            f"Current result-to-claim verdict: {verdict or 'unknown'}; policy: {next_step or 'repair_or_sweep'}. "
            "Check whether the baseline, data path, metric direction, seed, and environment are valid. "
            "Write a concise diagnosis and list exactly what must be repaired or swept next."
        )
        repair_assignment = (
            "Use ARIS experiment-plan to run a bounded repair sweep driven by the latest result-to-claim decision. "
            f"Source shard: {source_shard_id}. Objective: {objective}. Analysis summary: {summary or 'No summary text was recorded.'} "
            f"Current result-to-claim verdict: {verdict or 'unknown'}; policy: {next_step or 'repair_or_sweep'}. "
            "Try the smallest set of fixes or parameter sweeps that could distinguish implementation failure from a real negative signal. "
            "Keep compute bounded, log metrics against the baseline, and stop with a clear pivot/continue recommendation."
        )
        return [
            _server_shard_spec(
                run,
                f"followup-{base_id}-sanity",
                "Sanity and failure-mode check",
                "analysis",
                "low",
                sanity_assignment,
                ["analysis/SANITY_CHECK.md", "analysis/RESULT_TO_CLAIM.md", "refine-logs/EXPERIMENT_RESULTS.md"],
                ResourceRequest(kind="analysis", gpu="none", estimated_hours=0.5, min_disk_free_gb=5),
                depends_on=[source_shard_id],
            ),
            _server_shard_spec(
                run,
                f"followup-{base_id}-repair-sweep",
                "Repair sweep for negative result",
                "experiment_plan",
                "medium",
                repair_assignment,
                ["refine-logs/EXPERIMENT_PLAN.md", "refine-logs/EXPERIMENT_TRACKER.md", "refine-logs/EXPERIMENT_RESULTS.md"],
                ResourceRequest(kind="experiment", gpu="preferred", estimated_hours=2, preferred_tags=["4090", "cheap"], min_disk_free_gb=20),
                depends_on=[source_shard_id],
            ),
        ]
    analysis_assignment = (
        "Use ARIS analyze-results and result-to-claim to turn the collected artifacts into a cautious evidence table. "
        f"Source shard: {source_shard_id}. Analysis summary: {summary or 'No summary text was recorded.'} "
        "Do not claim final scientific success; list supported, unsupported, and missing evidence."
    )
    ablation_assignment = (
        "Use ARIS experiment-plan to propose and implement the smallest follow-up ablation or repair experiment implied by the analysis. "
        f"Source shard: {source_shard_id}. Analysis summary: {summary or 'No summary text was recorded.'} "
        "Keep the run small, log metrics, and write concise result artifacts."
    )
    return [
        _server_shard_spec(
            run,
            f"followup-{base_id}-claim",
            "Evidence and claim review",
            "analysis",
            "low",
            analysis_assignment,
            ["refine-logs/EXPERIMENT_RESULTS.md", "review-stage/AUTO_REVIEW.md"],
            ResourceRequest(kind="analysis", gpu="none", estimated_hours=0.5, min_disk_free_gb=5),
            depends_on=[source_shard_id],
        ),
        _server_shard_spec(
            run,
            f"followup-{base_id}-ablation",
            "Follow-up ablation or repair experiment",
            "experiment_plan",
            "medium",
            ablation_assignment,
            ["refine-logs/EXPERIMENT_PLAN.md", "refine-logs/EXPERIMENT_TRACKER.md", "refine-logs/EXPERIMENT_RESULTS.md"],
            ResourceRequest(kind="experiment", gpu="preferred", estimated_hours=2, preferred_tags=["4090", "cheap"], min_disk_free_gb=20),
            depends_on=[source_shard_id],
        ),
    ]


def _server_shard_spec(
    run: ResearchRun,
    shard_id: str,
    title: str,
    phase: str,
    risk: str,
    assignment: str,
    artifacts: list[str],
    request: ResourceRequest,
    *,
    depends_on: list[str] | None = None,
) -> dict[str, Any]:
    shard = ResearchShard(
        id=shard_id,
        run_id=run.id,
        title=title,
        phase=phase,
        status="draft",
        risk=risk,
        expected_artifacts=artifacts,
        depends_on=depends_on or [],
        resource_request=request,
    )
    shard.prompt = render_shard_prompt(run, shard, assignment=assignment)
    return shard.to_dict()


def _collect_research_shard_artifacts(
    app: FastAPI,
    run: ResearchRun,
    shards: list[ResearchShard],
    shard: ResearchShard,
) -> dict[str, Any]:
    research_server = _research_server_by_id(app, shard.server_id or "")
    if research_server is None:
        raise HTTPException(status_code=409, detail="research shard has no available server")
    artifact_patterns = list(shard.expected_artifacts) if shard.expected_artifacts else list(DEFAULT_ARTIFACT_PATTERNS)
    collection_cwd = shard.remote_cwd or research_server.remote_cwd
    files, skipped, error = collect_ssh_artifacts(
        research_server.ssh,
        collection_cwd,
        artifact_patterns,
        DEFAULT_EXCLUDE_PATTERNS,
        password=research_server.password,
        timeout_seconds=research_server.command_timeout_seconds,
    )
    binding_cwd = _research_shard_dispatch_cwd(app, run, shard, research_server)
    if not files and not error and binding_cwd != collection_cwd:
        files, skipped, error = collect_ssh_artifacts(
            research_server.ssh,
            binding_cwd,
            artifact_patterns,
            DEFAULT_EXCLUDE_PATTERNS,
            password=research_server.password,
            timeout_seconds=research_server.command_timeout_seconds,
        )
        if files:
            shard = replace(shard, remote_cwd=binding_cwd)
    missing_expected = _missing_expected_artifacts(shard.expected_artifacts, files)
    if missing_expected:
        missing_error = "missing expected artifacts: " + ", ".join(missing_expected)
        error = f"{error}; {missing_error}" if error else missing_error
    manifest = write_collected_artifacts(run.id, shard.id, files, skipped, _research_runs_dir(app))
    status = "collected" if files and not error else "partial" if files else "failed"
    updated = replace(
        shard,
        artifact_status=status,
        status="collected" if status == "collected" else shard.status,
        last_error=error,
    )
    _replace_research_shard(run.id, shards, updated, app)
    readiness_updates = _update_readiness_from_setup_collection(app, run, updated, files)
    for project in _research_projects_for_run(app, run.id):
        append_project_event(
            ProjectEvent(
                id=project_event_id(),
                project_id=project.id,
                run_id=run.id,
                type="artifact_collected",
                source="collector",
                subject_id=shard.id,
                payload={
                    "artifact_status": status,
                    "collected_count": manifest.get("collected_count"),
                    "skipped_count": manifest.get("skipped_count"),
                    "error": error,
                },
            ),
            _research_state_path(app),
        )
    return {
        "run": run.to_dict(),
        "shard": updated.to_dict(),
        "manifest": manifest,
        "error": error,
        "readiness": [row.to_dict() for row in readiness_updates],
    }


def _missing_expected_artifacts(expected: list[str], files: list[dict[str, Any]]) -> list[str]:
    collected_paths = [
        str(item.get("path") or "").replace("\\", "/")
        for item in files
        if isinstance(item, dict) and str(item.get("path") or "").strip()
    ]
    return [
        pattern
        for pattern in expected
        if not any(fnmatch.fnmatchcase(path, pattern) for path in collected_paths)
    ]


def _confirm_schedule_action(
    app: FastAPI,
    project: ResearchProject,
    action_row: ResearchAction,
) -> tuple[ResearchAction, dict[str, Any]]:
    if not project.active_run_id:
        raise HTTPException(status_code=400, detail="research project has no active run")
    run = _research_run_or_404(app, project.active_run_id)
    shards = load_research_shards(run.id, _research_state_path(app))
    snapshots = latest_resource_snapshots(
        _research_state_path(app),
        ttl_seconds=RESEARCH_RESOURCE_SNAPSHOT_TTL_SECONDS,
    )
    readiness = _server_readiness_for_run(app, run.id) or []
    decisions = schedule_research_shards(
        run,
        shards,
        load_research_servers(_research_servers_path(app)),
        snapshots,
        readiness,
    )
    servers = load_research_servers(_research_servers_path(app))
    assigned_shards = _apply_research_schedule_assignments(app, run, shards, servers, decisions)
    result = {
        "decisions": len(decisions),
        "ready": sum(1 for decision in decisions if decision.decision == "ready"),
        "ask": sum(1 for decision in decisions if decision.decision == "ask"),
        "blocked": sum(1 for decision in decisions if decision.decision == "blocked"),
        "hold": sum(1 for decision in decisions if decision.decision == "hold"),
        "assigned": sum(1 for shard in assigned_shards if shard.status == "ready" and shard.server_id),
    }
    completed = save_project_action(
        replace(action_row, status="completed", result=result),
        _research_state_path(app),
    )
    return completed, result


def _record_chat_actions(
    project: ResearchProject,
    run_id: str,
    source_event_id: str,
    action_intents: list[dict[str, Any]],
    path: Path | None,
) -> list[ResearchAction]:
    saved = []
    for intent in action_intents:
        status = "pending"
        if project.orchestration_mode == "manual":
            status = "skipped"
        action = ResearchAction(
            id=research_action_id(str(intent.get("action") or "action"), project.id),
            project_id=project.id,
            run_id=run_id,
            action=str(intent.get("action") or ""),
            title=str(intent.get("title") or intent.get("action") or "Research action"),
            reason=str(intent.get("reason") or ""),
            status=status,
            safe_auto=bool(intent.get("safe_auto") is True),
            requires_confirmation=bool(intent.get("requires_confirmation", True)),
            risk=str(intent.get("risk") or "low"),
            source_event_id=source_event_id,
            server_id=intent.get("server_id") if isinstance(intent.get("server_id"), str) else None,
            shard_id=intent.get("shard_id") if isinstance(intent.get("shard_id"), str) else None,
            payload={key: value for key, value in intent.items() if key not in {"action", "title", "reason", "safe_auto", "requires_confirmation", "risk"}},
        )
        saved.append(save_project_action(action, path))
    return saved


def _pending_chat_actions(project: ResearchProject, actions: list[ResearchAction]) -> list[dict[str, Any]]:
    if project.orchestration_mode == "manual":
        return []
    pending = []
    for action in actions:
        if action.status != "pending":
            continue
        pending.append(action.to_dict())
    return pending


def _research_action_scopes_overlap(older: ResearchAction, newer: ResearchAction) -> bool:
    if older.action != newer.action:
        return False
    if older.action != "schedule":
        return older.server_id == newer.server_id and older.shard_id == newer.shard_id
    server_overlap = older.server_id == newer.server_id or not older.server_id or not newer.server_id
    shard_overlap = older.shard_id == newer.shard_id or not older.shard_id or not newer.shard_id
    return server_overlap and shard_overlap


def _stale_project_action_reason(
    action: ResearchAction,
    newer_actions: list[ResearchAction],
    shards_by_id: dict[str, ResearchShard],
) -> str | None:
    replacement = next(
        (candidate for candidate in newer_actions if _research_action_scopes_overlap(action, candidate)),
        None,
    )
    if replacement is not None:
        return f"superseded by newer {replacement.action} action {replacement.id}"
    if not action.shard_id:
        return None
    shard = shards_by_id.get(action.shard_id)
    if shard is None:
        return "target shard no longer exists"
    if action.action == "collect_artifacts":
        if shard.artifact_status == "collected":
            return "artifacts for target shard are already collected"
        if shard.artifact_status == "failed":
            return "artifact collection for target shard already finished with failed status"
    if action.action == "schedule" and shard.status in {"completed", "collected", "failed"}:
        return f"target shard is already {shard.status}"
    return None


def _reconcile_stale_project_actions(
    app: FastAPI,
    project: ResearchProject,
    shards: list[ResearchShard],
) -> list[ResearchAction]:
    state_path = _research_state_path(app)
    actions = load_project_actions(project.id, state_path)
    shards_by_id = {shard.id: shard for shard in shards}
    events_by_id = {event.id: event for event in load_project_events(project.id, state_path)}
    changed = False
    for index, action in enumerate(actions):
        if action.status != "pending":
            continue
        reason = None
        if action.payload.get("source") == "gate_router" and action.source_event_id:
            source_event = events_by_id.get(action.source_event_id)
            source_message = source_event.payload.get("message") if source_event is not None else None
            if isinstance(source_message, str) and _chat_is_read_only_status_query(source_message):
                reason = "gate action was created from a read-only status query"
        if reason is None:
            reason = _stale_project_action_reason(action, actions[index + 1 :], shards_by_id)
        if reason is None:
            continue
        save_project_action(replace(action, status="rejected", error=reason), state_path)
        changed = True
    return load_project_actions(project.id, state_path) if changed else actions


def _research_action_from_payload(app: FastAPI, project: ResearchProject, payload: dict[str, Any]) -> ResearchAction:
    requested_id = _payload_optional_text(payload, "action_id")
    if requested_id:
        for action in load_project_actions(project.id, _research_state_path(app)):
            if action.id == requested_id:
                return action
        raise HTTPException(status_code=404, detail="research action not found")
    requested_action = _payload_text(payload, "action")
    for action in load_project_actions(project.id, _research_state_path(app), include_terminal=False):
        if action.action == requested_action:
            return action
    return ResearchAction(
        id=research_action_id(requested_action, project.id),
        project_id=project.id,
        run_id=project.active_run_id,
        action=requested_action,
        title=requested_action.replace("_", " ").title(),
        reason="manual confirmation request",
        status="pending",
        safe_auto=requested_action == "probe_resources",
        requires_confirmation=True,
    )


def _primary_research_project_for_run(app: FastAPI, run: ResearchRun) -> ResearchProject | None:
    projects = _research_projects_for_run(app, run.id)
    return projects[0] if projects else None


def _server_readiness_for_run(app: FastAPI, run_id: str):
    projects = _research_projects_for_run(app, run_id)
    if not projects:
        return None
    rows = []
    seen: set[tuple[str, str]] = set()
    for project in projects:
        for row in load_server_readiness(project.id, _research_state_path(app)):
            key = (row.project_id, row.server_id)
            if key not in seen:
                rows.append(row)
                seen.add(key)
    return rows


def _local_workspace_for_project(app: FastAPI, project: ResearchProject) -> LocalWorkspace | None:
    if not project.local_workspace_id:
        return None
    for workspace in load_local_workspaces(_research_state_path(app)):
        if workspace.id == project.local_workspace_id and workspace.project_id == project.id:
            return workspace
    return None


def _project_resource_binding_context(
    app: FastAPI,
    project: ResearchProject,
    server_ids: list[str] | None = None,
) -> tuple[list, list, list]:
    selected = set(server_ids) if server_ids else None
    servers = [
        row
        for row in load_research_servers(_research_servers_path(app))
        if row.enabled and (selected is None or row.id in selected)
    ]
    if selected and {row.id for row in servers} != selected:
        raise HTTPException(status_code=404, detail="one or more research servers were not found")
    inventory_by_server = {
        row.server_id: row for row in load_server_inventories(_research_state_path(app))
    }
    workspace = _local_workspace_for_project(app, project)
    snapshot = active_code_snapshot_for_project(project, _research_state_path(app))
    dataset_plans = load_dataset_plans(project.id, _research_state_path(app))
    packets = []
    for research_server in servers:
        inventory = inventory_by_server.get(research_server.id)
        if inventory is None:
            continue
        packets.append(
            build_resource_candidate_packet(
                project,
                workspace,
                snapshot,
                dataset_plans,
                inventory,
                next(
                    (
                        binding
                        for binding in load_project_server_bindings(project.id, _research_state_path(app))
                        if binding.server_id == research_server.id
                    ),
                    None,
                ),
            )
        )
    return servers, list(inventory_by_server.values()), packets


def _project_resource_binding_payload(app: FastAPI, project: ResearchProject) -> dict[str, Any]:
    _, _, packets = _project_resource_binding_context(app, project)
    return {
        "project": project.to_dict(),
        "bindings": [
            row.to_dict()
            for row in load_project_server_bindings(project.id, _research_state_path(app))
        ],
        "candidate_packets": [packet.to_dict() for packet in packets],
    }


def _recompute_project_resource_bindings(
    app: FastAPI,
    project: ResearchProject,
    server_ids: list[str] | None = None,
) -> dict[str, Any]:
    servers, inventories, packets = _project_resource_binding_context(app, project, server_ids)
    inventory_ids = {row.server_id for row in inventories}
    packet_by_server = {packet.server_id: packet for packet in packets}
    previous_by_server = {
        row.server_id: row
        for row in load_project_server_bindings(project.id, _research_state_path(app))
    }
    saved_bindings = []
    for research_server in servers:
        previous = previous_by_server.get(research_server.id)
        packet = packet_by_server.get(research_server.id)
        if packet is None or research_server.id not in inventory_ids:
            binding = ProjectServerBinding(
                project_id=project.id,
                server_id=research_server.id,
                inventory_revision="missing",
                version=(previous.version + 1) if previous else 1,
                status="needs_inventory",
                evidence=["server inventory is required before resource matching"],
            )
        else:
            binding = select_deterministic_binding(packet, previous)
        saved = save_project_server_binding(binding, _research_state_path(app))
        saved_bindings.append(saved)
        _sync_resource_binding_confirmation_action(app, project, saved, packet)
        append_project_event(
            ProjectEvent(
                id=project_event_id(),
                project_id=project.id,
                run_id=project.active_run_id,
                type="resource_binding_updated",
                source="resource_binding",
                subject_id=research_server.id,
                payload={
                    "binding_version": saved.version,
                    "inventory_revision": saved.inventory_revision,
                    "status": saved.status,
                    "code_mode": saved.code_mode,
                },
            ),
            _research_state_path(app),
        )
    return {
        "project": project.to_dict(),
        "bindings": [row.to_dict() for row in saved_bindings],
        "candidate_packets": [packet.to_dict() for packet in packets],
        "pending_actions": _pending_chat_actions(
            project,
            load_project_actions(project.id, _research_state_path(app), include_terminal=False),
        ),
    }


def _sync_resource_binding_confirmation_action(
    app: FastAPI,
    project: ResearchProject,
    binding: ProjectServerBinding,
    packet,
    *,
    source_event_id: str | None = None,
) -> None:
    state_path = _research_state_path(app)
    existing = [
        action
        for action in load_project_actions(project.id, state_path, include_terminal=False)
        if action.action == "confirm_resource_binding" and action.server_id == binding.server_id
    ]
    for action in existing:
        save_project_action(
            replace(action, status="rejected", error="superseded by a newer resource binding"),
            state_path,
        )
    if binding.status not in {"needs_confirmation", "needs_inspection"} or packet is None:
        return
    packet_data = packet.to_dict()
    choices = [
        {
            "id": row.get("id"),
            "path": row.get("path"),
            "score": row.get("score"),
            "evidence": row.get("evidence", []),
            "mode": (row.get("metadata") or {}).get("mode"),
        }
        for row in packet_data.get("code_candidates", [])[:5]
        if isinstance(row, dict)
    ]
    save_project_action(
        ResearchAction(
            id=research_action_id("confirm-resource-binding", project.id),
            project_id=project.id,
            run_id=project.active_run_id,
            action="confirm_resource_binding",
            title="Confirm server resource match",
            reason="multiple plausible server resources were found" if binding.status == "needs_confirmation" else "the best existing code path needs confirmation",
            status="pending",
            safe_auto=False,
            requires_confirmation=True,
            risk="low",
            source_event_id=source_event_id,
            server_id=binding.server_id,
            payload={
                "expected_binding_version": binding.version,
                "expected_inventory_revision": binding.inventory_revision,
                "selected_candidate_id": binding.code_candidate_id,
                "choices": choices,
                "candidate_packet": packet_data,
            },
        ),
        state_path,
    )


def _apply_manager_resource_binding_decisions(
    app: FastAPI,
    project: ResearchProject,
    payload: dict[str, Any],
    *,
    source_event_id: str | None = None,
) -> dict[str, Any]:
    rows = payload.get("resource_binding_decisions")
    if rows is None:
        return {"accepted": 0, "pending": 0, "rejected": [], "bindings": []}
    if not isinstance(rows, list):
        raise ValueError("ARIS manager resource_binding_decisions must be a list")
    _, _, packets = _project_resource_binding_context(app, project)
    packet_by_server = {packet.server_id: packet for packet in packets}
    current_by_server = {
        binding.server_id: binding
        for binding in load_project_server_bindings(project.id, _research_state_path(app))
    }
    accepted_count = 0
    pending_count = 0
    rejected: list[dict[str, Any]] = []
    saved_rows: list[dict[str, Any]] = []
    seen_decision_keys: set[tuple[str, str, str, str, str]] = set()
    for decision in rows:
        if not isinstance(decision, dict):
            rejected.append({"error": "resource binding decision must be an object"})
            continue
        server_id = _payload_optional_text(decision, "server_id")
        packet = packet_by_server.get(server_id or "")
        if packet is None:
            rejected.append({"server_id": server_id, "error": "unknown server or inventory revision"})
            continue
        code_candidate_id = _payload_optional_text(decision, "code_candidate_id")
        code_candidate = next(
            (row for row in packet.code_candidates if row.id == code_candidate_id),
            None,
        )
        if code_candidate is None:
            rejected.append({"server_id": server_id, "error": "unknown code candidate id"})
            continue
        environment_was_provided = "environment_candidate_id" in decision
        environment_id = _payload_optional_text(decision, "environment_candidate_id")
        environment = None
        if environment_id:
            environment = next(
                (row for row in packet.environment_candidates if row.id == environment_id),
                None,
            )
            if environment is None:
                rejected.append({"server_id": server_id, "error": "unknown environment candidate id"})
                continue
        dataset_ids = decision.get("dataset_candidate_ids")
        if dataset_ids is not None and not isinstance(dataset_ids, list):
            rejected.append({"server_id": server_id, "error": "dataset_candidate_ids must be a list"})
            continue
        if dataset_ids is not None and any(
            not isinstance(item, str) or not item.strip()
            for item in dataset_ids
        ):
            rejected.append({"server_id": server_id, "error": "dataset_candidate_ids must contain strings"})
            continue
        dataset_id_set = {item.strip() for item in dataset_ids} if dataset_ids is not None else set()
        dataset_candidates = [
            row for row in packet.dataset_candidates if row.id in dataset_id_set
        ]
        if len(dataset_candidates) != len(dataset_id_set):
            rejected.append({"server_id": server_id, "error": "unknown dataset candidate id"})
            continue

        previous = current_by_server.get(packet.server_id)
        base = previous or select_deterministic_binding(packet)
        selected_environment = environment
        if (
            not environment_was_provided
            and selected_environment is None
            and (base.environment_candidate_id or base.environment_path)
        ):
            selected_environment = next(
                (
                    row
                    for row in packet.environment_candidates
                    if row.id == base.environment_candidate_id
                    or (base.environment_path is not None and row.path == base.environment_path)
                ),
                None,
            )
        selected_environment_id = selected_environment.id if selected_environment else None
        if dataset_ids is None:
            inherited_dataset_ids = {
                str(row.get("candidate_id"))
                for row in base.dataset_bindings
                if isinstance(row, dict) and row.get("candidate_id")
            }
            inherited_dataset_paths = {
                str(row.get("target_path"))
                for row in base.dataset_bindings
                if isinstance(row, dict) and row.get("candidate_id") and row.get("target_path")
            }
            dataset_candidates = [
                row
                for row in packet.dataset_candidates
                if row.id in inherited_dataset_ids or (row.path is not None and row.path in inherited_dataset_paths)
            ]
        selected_dataset_bindings: list[dict[str, Any]] = []
        assigned_dataset_ids: set[str] = set()
        for plan in packet.dataset_plans:
            matching = next(
                (
                    row
                    for row in dataset_candidates
                    if plan["id"] in row.metadata.get("matching_plan_ids", [])
                ),
                None,
            )
            if matching is not None:
                assigned_dataset_ids.add(matching.id)
                selected_dataset_bindings.append(
                    {
                        "plan_id": plan["id"],
                        "state": "existing",
                        "candidate_id": matching.id,
                        "target_path": matching.path,
                        "confidence": matching.score,
                    }
                )
            elif plan.get("download_available"):
                selected_dataset_bindings.append(
                    {
                        "plan_id": plan["id"],
                        "state": "download_required",
                        "candidate_id": None,
                        "target_path": plan.get("target_path"),
                        "confidence": 0.8,
                    }
                )
            else:
                selected_dataset_bindings.append(
                    {
                        "plan_id": plan["id"],
                        "state": "unavailable",
                        "candidate_id": None,
                        "target_path": plan.get("target_path"),
                        "confidence": 0.0,
                    }
                )
        for row in dataset_candidates:
            if row.id in assigned_dataset_ids:
                continue
            selected_dataset_bindings.append(
                {
                    "plan_id": None,
                    "state": "existing",
                    "candidate_id": row.id,
                    "target_path": row.path,
                    "confidence": row.score,
                }
            )
        decision_key = (
            packet.server_id,
            packet.inventory_revision,
            code_candidate.id,
            selected_environment_id or "",
            json.dumps(selected_dataset_bindings, ensure_ascii=True, sort_keys=True, separators=(",", ":")),
        )
        if decision_key in seen_decision_keys:
            current = current_by_server.get(packet.server_id)
            if current is not None:
                saved_rows.append(current.to_dict())
                if current.status == "accepted":
                    accepted_count += 1
                else:
                    pending_count += 1
            continue
        mode = str(code_candidate.metadata.get("mode") or "")
        fingerprint_valid = bool(code_candidate.metadata.get("fingerprint_valid"))
        candidate_still_accepted = bool(
            previous is not None
            and (
                previous.decision_source in {"user_confirmation", "codex_manager_confirmation"}
                or mode == "managed_deploy"
                or fingerprint_valid
            )
        )
        if (
            previous is not None
            and previous.status == "accepted"
            and previous.inventory_revision == packet.inventory_revision
            and previous.code_candidate_id == code_candidate.id
            and previous.environment_candidate_id == selected_environment_id
            and previous.dataset_bindings == selected_dataset_bindings
            and candidate_still_accepted
        ):
            seen_decision_keys.add(decision_key)
            accepted_count += 1
            saved_rows.append(previous.to_dict())
            continue
        status = "accepted" if mode == "managed_deploy" or fingerprint_valid else "needs_inspection"
        code_mode = mode if status == "accepted" else "inspect_needed"
        confidence_value = decision.get("confidence", code_candidate.score)
        confidence = (
            max(0.0, min(1.0, float(confidence_value)))
            if isinstance(confidence_value, (int, float)) and not isinstance(confidence_value, bool)
            else code_candidate.score
        )
        reason = _payload_optional_text(decision, "reason")
        evidence = [*code_candidate.evidence]
        if reason:
            evidence.append(f"ARIS Manager: {reason}")
        if dataset_candidates:
            evidence.append(
                "ARIS Manager selected dataset candidates: "
                + ", ".join(row.id for row in dataset_candidates)
            )
        saved = save_project_server_binding(
            ProjectServerBinding(
                project_id=project.id,
                server_id=packet.server_id,
                inventory_revision=packet.inventory_revision,
                version=(previous.version + 1) if previous else 1,
                status=status,
                code_mode=code_mode,
                code_candidate_id=code_candidate.id,
                code_path=code_candidate.path,
                code_fingerprint=dict(code_candidate.metadata) if fingerprint_valid else {},
                dataset_bindings=selected_dataset_bindings,
                environment_candidate_id=selected_environment.id if selected_environment else None,
                environment_path=selected_environment.path if selected_environment else None,
                environment_kind=str(selected_environment.metadata.get("kind")) if selected_environment else None,
                confidence=confidence,
                evidence=evidence,
                decision_source="codex_manager",
            ),
            _research_state_path(app),
        )
        current_by_server[packet.server_id] = saved
        seen_decision_keys.add(decision_key)
        _sync_resource_binding_confirmation_action(
            app,
            project,
            saved,
            packet,
            source_event_id=source_event_id,
        )
        append_project_event(
            ProjectEvent(
                id=project_event_id(),
                project_id=project.id,
                run_id=project.active_run_id,
                type="resource_binding_updated",
                source="codex_manager",
                subject_id=packet.server_id,
                payload={
                    "binding_version": saved.version,
                    "inventory_revision": saved.inventory_revision,
                    "status": saved.status,
                    "code_candidate_id": saved.code_candidate_id,
                },
            ),
            _research_state_path(app),
        )
        saved_rows.append(saved.to_dict())
        if saved.status == "accepted":
            accepted_count += 1
        else:
            pending_count += 1
    return {
        "accepted": accepted_count,
        "pending": pending_count,
        "rejected": rejected,
        "bindings": saved_rows,
    }


def _project_workspace_payload(app: FastAPI, project: ResearchProject) -> dict[str, Any]:
    workspace = _local_workspace_for_project(app, project)
    active_snapshot = active_code_snapshot_for_project(project, _research_state_path(app))
    return {
        "project": project.to_dict(),
        "workspace": workspace.to_dict() if workspace else None,
        "code_snapshot": active_snapshot.to_dict() if active_snapshot else None,
        "code_snapshots": [
            snapshot.to_dict() for snapshot in load_code_snapshots(project.id, _research_state_path(app))
        ],
    }


def _project_dataset_payload(app: FastAPI, project: ResearchProject) -> dict[str, Any]:
    plans = load_dataset_plans(project.id, _research_state_path(app))
    return {
        "project": project.to_dict(),
        "dataset_plans": [plan.to_dict() for plan in plans],
    }


def _project_readiness_payload(app: FastAPI, project: ResearchProject) -> dict[str, Any]:
    return {
        "project": project.to_dict(),
        "readiness": [
            row.to_dict() for row in load_server_readiness(project.id, _research_state_path(app))
        ],
    }


def _project_memory_payload(app: FastAPI, project: ResearchProject) -> dict[str, Any]:
    runs = [run for run in load_research_runs(_research_state_path(app)) if run.id == project.active_run_id]
    shards: list[ResearchShard] = []
    messages_by_run: dict[str, list[dict[str, Any]]] = {}
    for run in runs:
        shards.extend(load_research_shards(run.id, _research_state_path(app)))
        messages_by_run[run.id] = load_research_messages(run.id, _research_runs_dir(app))
    _reconcile_stale_project_actions(app, project, shards)
    dataset_plans = load_dataset_plans(project.id, _research_state_path(app))
    readiness = load_server_readiness(project.id, _research_state_path(app))
    resource_snapshots = load_resource_snapshots(_research_state_path(app))
    actions = load_project_actions(project.id, _research_state_path(app))
    research_servers = load_research_servers(_research_servers_path(app))
    events = load_project_events(project.id, _research_state_path(app))
    memory = build_research_project_memory(
        project=project,
        runs=runs,
        shards=shards,
        messages_by_run=messages_by_run,
        events=events,
        actions=actions,
        dataset_plans=dataset_plans,
        readiness=readiness,
        resource_snapshots=resource_snapshots,
    )
    binding_payload = _project_resource_binding_payload(app, project)
    memory["resource_bindings"] = binding_payload["bindings"]
    memory["resource_candidate_packets"] = binding_payload["candidate_packets"]
    run = runs[0] if runs else None
    if run is not None:
        fresh_snapshots = latest_resource_snapshots(
            _research_state_path(app),
            ttl_seconds=RESEARCH_RESOURCE_SNAPSHOT_TTL_SECONDS,
        )
        decisions = schedule_research_shards(
            run,
            shards,
            research_servers,
            fresh_snapshots,
            readiness,
        )
        next_actions = build_research_next_actions(
            project=project,
            run=run,
            shards=shards,
            servers=research_servers,
            resource_snapshots=fresh_snapshots,
            readiness=readiness,
            dispatch_decisions=decisions,
            analysis_memory=memory.get("analysis_memory") if isinstance(memory.get("analysis_memory"), list) else [],
        )
    else:
        next_actions = []
    memory["loop_status"] = build_research_loop_status(
        project=project,
        run=run,
        workspace=_local_workspace_for_project(app, project),
        code_snapshot=active_code_snapshot_for_project(project, _research_state_path(app)),
        dataset_plans=dataset_plans,
        readiness=readiness,
        shards=shards,
        servers=research_servers,
        next_actions=next_actions,
        resource_bindings=load_project_server_bindings(project.id, _research_state_path(app)),
        analysis_memory=memory.get("analysis_memory") if isinstance(memory.get("analysis_memory"), list) else [],
        pending_actions=load_project_actions(project.id, _research_state_path(app), include_terminal=False),
    )
    memory["aris_workflow"] = build_aris_workflow_state(
        project=project,
        run=run,
        shards=shards,
        events=events,
        analysis_memory=memory.get("analysis_memory") if isinstance(memory.get("analysis_memory"), list) else [],
        loop_status=memory["loop_status"],
    )
    memory["loop_engine"] = build_research_loop_engine(
        project=project,
        run=run,
        shards=shards,
        aris_workflow=memory["aris_workflow"],
        loop_status=memory["loop_status"],
        analysis_memory=memory.get("analysis_memory") if isinstance(memory.get("analysis_memory"), list) else [],
        pending_actions=load_project_actions(project.id, _research_state_path(app), include_terminal=False),
    )
    return {"project": project.to_dict(), "memory": memory}


def _research_project_action_payload(
    app: FastAPI,
    project: ResearchProject,
    action_results: list[dict[str, Any]],
) -> dict[str, Any]:
    if not project.active_run_id:
        raise HTTPException(status_code=400, detail="research project has no active run")
    run = _research_run_or_404(app, project.active_run_id)
    shards = load_research_shards(run.id, _research_state_path(app))
    research_servers = load_research_servers(_research_servers_path(app))
    snapshots = latest_resource_snapshots(
        _research_state_path(app),
        ttl_seconds=RESEARCH_RESOURCE_SNAPSHOT_TTL_SECONDS,
    )
    readiness = load_server_readiness(project.id, _research_state_path(app))
    decisions = schedule_research_shards(run, shards, research_servers, snapshots, readiness)
    workspace = _local_workspace_for_project(app, project)
    active_snapshot = active_code_snapshot_for_project(project, _research_state_path(app))
    dataset_plans = load_dataset_plans(project.id, _research_state_path(app))
    memory_payload = _project_memory_payload(app, project)
    actions = load_project_actions(project.id, _research_state_path(app))
    project_memory = memory_payload["memory"]
    return {
        "project": project.to_dict(),
        "run": run.to_dict(),
        "messages": load_research_messages(run.id, _research_runs_dir(app)),
        "preview": build_research_plan_preview(run, research_servers, _aris_inventory()),
        "intent": project.intent.to_dict(),
        "events": [event.to_dict() for event in load_project_events(project.id, _research_state_path(app))],
        "patch": None,
        "shards": [shard.to_dict() for shard in shards],
        "resource_snapshots": [snapshot.to_dict() for snapshot in snapshots],
        "dispatch_decisions": [decision.to_dict() for decision in decisions],
        "workspace": workspace.to_dict() if workspace else None,
        "code_snapshot": active_snapshot.to_dict() if active_snapshot else None,
        "code_snapshots": [
            snapshot.to_dict() for snapshot in load_code_snapshots(project.id, _research_state_path(app))
        ],
        "dataset_plans": [plan.to_dict() for plan in dataset_plans],
        "readiness": [row.to_dict() for row in readiness],
        "memory": project_memory,
        "next_actions": build_research_next_actions(
            project=project,
            run=run,
            shards=shards,
            servers=research_servers,
            resource_snapshots=snapshots,
            readiness=readiness,
            dispatch_decisions=decisions,
            analysis_memory=project_memory.get("analysis_memory") if isinstance(project_memory.get("analysis_memory"), list) else [],
        ),
        "actions": [action.to_dict() for action in actions],
        "pending_actions": _pending_chat_actions(project, load_project_actions(project.id, _research_state_path(app), include_terminal=False)),
        "action_results": action_results,
    }


def _prepare_research_project_server(
    app: FastAPI,
    project: ResearchProject,
    research_server,
    payload: dict[str, Any],
) -> dict[str, Any]:
    run = _project_active_run_or_create(app, project, payload)
    code_snapshot = active_code_snapshot_for_project(project, _research_state_path(app))
    plans = load_dataset_plans(project.id, _research_state_path(app))
    workspace = _local_workspace_for_project(app, project)
    binding = next(
        (
            row
            for row in load_project_server_bindings(project.id, _research_state_path(app))
            if row.server_id == research_server.id
        ),
        None,
    )
    if binding is not None and binding.status != "accepted":
        raise HTTPException(status_code=409, detail="server resource binding must be accepted before preparation")
    reuses_existing_code = bool(
        binding is not None
        and binding.status == "accepted"
        and binding.code_mode == "reuse_existing"
        and binding.code_path
    )
    if code_snapshot is None and not reuses_existing_code:
        raise ValueError("research project has no active code snapshot or accepted existing-code binding")
    if code_snapshot is not None:
        mark_readiness_stale_for_snapshot(project.id, code_snapshot.id, _research_state_path(app))
    deployment = None
    prepared_server = research_server
    if binding is not None and binding.code_mode == "reuse_existing":
        if not binding.code_path:
            raise HTTPException(status_code=409, detail="accepted existing-code binding has no remote path")
        prepared_server = replace(research_server, remote_cwd=binding.code_path)
        deployment = {
            "source_kind": "existing_binding",
            "remote_workspace": binding.code_path,
            "binding_version": binding.version,
            "inventory_revision": binding.inventory_revision,
        }
    elif code_snapshot is not None and code_snapshot.source_kind == "managed_archive":
        runs_dir = _research_runs_dir(app)
        if runs_dir is None or not code_snapshot.archive_path or not code_snapshot.manifest_path or not code_snapshot.archive_sha256:
            raise ValueError("managed code snapshot files are unavailable")
        deployment, deployment_error = deploy_ssh_managed_snapshot(
            research_server.ssh,
            runs_dir / Path(code_snapshot.archive_path),
            runs_dir / Path(code_snapshot.manifest_path),
            remote_root=research_server.remote_cwd,
            project_id=project.id,
            snapshot_id=code_snapshot.id,
            archive_sha256=code_snapshot.archive_sha256,
            password=research_server.password,
            timeout_seconds=max(30, research_server.command_timeout_seconds),
        )
        if deployment_error:
            raise ValueError(f"managed snapshot deployment failed: {deployment_error}")
        remote_workspace = _payload_optional_text(deployment, "remote_workspace")
        if not remote_workspace:
            raise ValueError("managed snapshot deployment did not return a remote workspace")
        prepared_server = replace(research_server, remote_cwd=remote_workspace)
    shard, readiness = create_setup_shard(
        project_id=project.id,
        run=run,
        server=prepared_server,
        code_snapshot=code_snapshot,
        dataset_plans=plans,
        local_workspace_root=workspace.local_root if workspace else None,
    )
    existing = [candidate for candidate in load_research_shards(run.id, _research_state_path(app)) if candidate.id != shard.id]
    saved_shards = save_research_shards(run.id, [*existing, shard], _research_state_path(app))
    saved_readiness = save_server_readiness(readiness, _research_state_path(app))
    append_project_event(
        ProjectEvent(
            id=project_event_id(),
            project_id=project.id,
            run_id=run.id,
            type="shard_started",
            source="prepare",
            subject_id=shard.id,
            payload={
                "server_id": research_server.id,
                "phase": "setup",
                "dispatched": False,
                "code_snapshot_id": code_snapshot.id if code_snapshot else None,
                "dataset_plan_ids": [plan.id for plan in plans],
                "deployment": deployment,
            },
        ),
        _research_state_path(app),
    )
    return {
        "run": run.to_dict(),
        "shard": next(row for row in saved_shards if row.id == shard.id).to_dict(),
        "readiness": saved_readiness.to_dict(),
        "queued": True,
        "dispatched": False,
        "deployment": deployment,
    }


def _inspect_research_project_server(
    app: FastAPI,
    project: ResearchProject,
    research_server,
) -> dict[str, Any]:
    state_path = _research_state_path(app)
    code_snapshot = active_code_snapshot_for_project(project, state_path)
    dataset_plans = load_dataset_plans(project.id, state_path)
    datasets = [
        {
            "id": plan.id,
            "label": plan.label,
            "target_path": plan.target_path,
            "check_command": plan.check_command,
        }
        for plan in dataset_plans
    ]
    inspection, error = inspect_ssh_research_project(
        research_server.ssh,
        research_server.remote_cwd,
        datasets,
        code_snapshot.commit if code_snapshot else None,
        password=research_server.password,
        timeout_seconds=research_server.command_timeout_seconds,
    )
    existing = next(
        (
            row
            for row in load_server_readiness(project.id, state_path)
            if row.server_id == research_server.id
        ),
        None,
    )
    status = "failed" if error else _readiness_value(
        inspection,
        "status",
        {"unknown", "preparing", "ready", "failed", "stale"},
        "unknown",
    )
    if status == "unknown" and not error and inspection:
        status = _derive_inspection_readiness_status(inspection)
    observed_at = now_iso()
    remote_workspace = _inspection_remote_workspace(inspection, research_server, existing)
    last_error = error or _payload_optional_text(inspection, "error")
    readiness = save_server_readiness(
        ServerReadiness(
            project_id=project.id,
            server_id=research_server.id,
            remote_workspace=remote_workspace,
            code_snapshot_id=code_snapshot.id if code_snapshot else None,
            dataset_plan_ids=[plan.id for plan in dataset_plans],
            status=status,
            code_status=_readiness_value(inspection, "code_status", {"unknown", "ready", "failed", "stale"}, "failed" if error else "unknown"),
            data_status=_readiness_value(inspection, "data_status", {"unknown", "ready", "failed", "partial"}, "failed" if error else "unknown"),
            env_status=_readiness_value(inspection, "env_status", {"unknown", "ready", "failed"}, "failed" if error else "unknown"),
            smoke_status=_readiness_value(inspection, "smoke_status", {"unknown", "passed", "failed", "skipped"}, "unknown"),
            last_setup_shard_id=existing.last_setup_shard_id if existing else None,
            last_probe_at=observed_at,
            last_ready_at=observed_at if status == "ready" else existing.last_ready_at if existing else None,
            last_error=last_error,
        ),
        state_path,
    )
    append_project_event(
        ProjectEvent(
            id=project_event_id(),
            project_id=project.id,
            run_id=project.active_run_id,
            type="resource_snapshot",
            source="inspect",
            subject_id=research_server.id,
            payload={
                "server_id": research_server.id,
                "readiness_status": readiness.status,
                "code_status": readiness.code_status,
                "data_status": readiness.data_status,
                "env_status": readiness.env_status,
                "smoke_status": readiness.smoke_status,
                "remote_workspace": readiness.remote_workspace,
                "code_snapshot_id": readiness.code_snapshot_id,
                "dataset_plan_ids": readiness.dataset_plan_ids,
                "git": inspection.get("git") if isinstance(inspection.get("git"), dict) else {},
                "datasets": inspection.get("datasets") if isinstance(inspection.get("datasets"), list) else [],
                "error": last_error,
            },
        ),
        state_path,
    )
    refreshed_project = _research_project_by_id(app, project.id) or project
    return {
        "project": refreshed_project.to_dict(),
        "readiness": readiness.to_dict(),
        "inspection": inspection,
        "error": error,
        "memory": _project_memory_payload(app, refreshed_project)["memory"],
    }


def _inspection_remote_workspace(payload: dict[str, Any], research_server, existing: ServerReadiness | None) -> str:
    for candidate in (
        _payload_optional_text(payload, "remote_workspace"),
        research_server.remote_cwd,
        existing.remote_workspace if existing else None,
    ):
        if isinstance(candidate, str):
            normalized = candidate.strip().replace("\\", "/")
            if normalized.startswith("/") and "/../" not in f"{normalized}/" and not normalized.endswith("/.."):
                return normalized.rstrip("/") or "/"
    return "/"


def _derive_inspection_readiness_status(payload: dict[str, Any]) -> str:
    statuses = [
        _readiness_value(payload, "code_status", {"unknown", "ready", "failed", "stale"}, "unknown"),
        _readiness_value(payload, "data_status", {"unknown", "ready", "failed", "partial"}, "unknown"),
        _readiness_value(payload, "env_status", {"unknown", "ready", "failed"}, "unknown"),
    ]
    smoke_status = _readiness_value(payload, "smoke_status", {"unknown", "passed", "failed", "skipped"}, "unknown")
    if "failed" in statuses or smoke_status == "failed":
        return "failed"
    if "stale" in statuses:
        return "stale"
    if "partial" in statuses:
        return "failed"
    if all(status == "ready" for status in statuses) and smoke_status in {"passed", "skipped", "unknown"}:
        return "ready"
    return "unknown"


def _project_active_run_or_create(app: FastAPI, project: ResearchProject, payload: dict[str, Any]) -> ResearchRun:
    if project.active_run_id:
        return _update_research_run_permission_from_payload(app, _research_run_or_404(app, project.active_run_id), payload)
    title = _payload_optional_text(payload, "title") or project.title or "Current workspace research"
    objective = _payload_optional_text(payload, "objective") or project.intent.direction or title
    run = save_research_run(
        ResearchRun(
            id=_payload_optional_text(payload, "run_id") or f"rt-{slugify(project.id, 'project')}",
            title=title,
            objective=objective,
            permission_profile=_payload_optional_text(payload, "permission_profile") or "ask_before_dispatch",
        ),
        _research_state_path(app),
    )
    save_research_project(replace(project, active_run_id=run.id), _research_state_path(app))
    return run


def _update_research_run_permission_from_payload(app: FastAPI, run: ResearchRun, payload: dict[str, Any]) -> ResearchRun:
    if "permission_profile" not in payload:
        return run
    try:
        permission_profile = permission_profile_from_payload(payload.get("permission_profile"), run.permission_profile)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if permission_profile == run.permission_profile:
        return run
    return save_research_run(replace(run, permission_profile=permission_profile), _research_state_path(app))


def _project_active_run_or_create_for_reconcile(app: FastAPI, project: ResearchProject) -> ResearchRun:
    if project.active_run_id:
        existing = next((run for run in load_research_runs(_research_state_path(app)) if run.id == project.active_run_id), None)
        if existing is not None:
            return existing
    run = save_research_run(
        ResearchRun(
            id=project.active_run_id or f"rt-{slugify(project.id, 'project')}",
            title=project.title or "Current workspace research",
            objective=project.intent.direction or project.title or "Current workspace research",
            permission_profile="ask_before_dispatch",
        ),
        _research_state_path(app),
    )
    save_research_project(replace(project, active_run_id=run.id), _research_state_path(app))
    return run


def _update_readiness_from_setup_collection(
    app: FastAPI,
    run: ResearchRun,
    shard: ResearchShard,
    files: list[dict[str, Any]],
) -> list:
    if shard.phase != "setup" or not shard.server_id:
        return []
    status_file = next((item for item in files if item.get("path") == "setup/status.json"), None)
    if status_file is None:
        return []
    try:
        status_payload = json.loads(str(status_file.get("content") or "{}"))
    except json.JSONDecodeError:
        status_payload = {"status": "failed", "error": "setup/status.json is not valid JSON"}
    updates = []
    for project in _research_projects_for_run(app, run.id):
        matching = next(
            (
                row
                for row in load_server_readiness(project.id, _research_state_path(app))
                if row.server_id == shard.server_id and row.last_setup_shard_id == shard.id
            ),
            None,
        )
        if matching is None:
            continue
        status = str(status_payload.get("status") or "failed")
        if status not in {"ready", "failed"}:
            status = "failed"
        updated = save_server_readiness(
            replace(
                matching,
                status=status,
                code_status=_readiness_value(status_payload, "code_status", {"unknown", "ready", "failed", "stale"}, "unknown"),
                data_status=_readiness_value(status_payload, "data_status", {"unknown", "ready", "failed", "partial"}, "unknown"),
                env_status=_readiness_value(status_payload, "env_status", {"unknown", "ready", "failed"}, "unknown"),
                smoke_status=_readiness_value(status_payload, "smoke_status", {"unknown", "passed", "failed", "skipped"}, "unknown"),
                last_ready_at=now_iso() if status == "ready" else matching.last_ready_at,
                last_error=_payload_optional_text(status_payload, "error"),
            ),
            _research_state_path(app),
        )
        updates.append(updated)
    return updates


def _readiness_value(payload: dict[str, Any], key: str, choices: set[str], default: str) -> str:
    value = payload.get(key)
    return value if isinstance(value, str) and value in choices else default


def _research_shard_or_404(shards: list[ResearchShard], shard_id: str) -> ResearchShard:
    for shard in shards:
        if shard.id == shard_id:
            return shard
    raise HTTPException(status_code=404, detail="research shard not found")


def _replace_research_shard(run_id: str, shards: list[ResearchShard], updated: ResearchShard, app: FastAPI) -> list[ResearchShard]:
    next_shards = [updated if shard.id == updated.id else shard for shard in shards]
    return save_research_shards(run_id, next_shards, _research_state_path(app))


def _apply_research_schedule_assignments(
    app: FastAPI,
    run: ResearchRun,
    shards: list[ResearchShard],
    servers: list[ResearchServer],
    decisions: list[SchedulerDecision],
) -> list[ResearchShard]:
    decision_by_shard = {
        decision.shard_id: decision
        for decision in decisions
        if decision.decision in {"ready", "ask"} and decision.server_id
    }
    if not decision_by_shard:
        return shards
    server_by_id = {server.id: server for server in servers}
    changed = False
    assigned: list[ResearchShard] = []
    for shard in shards:
        decision = decision_by_shard.get(shard.id)
        server = server_by_id.get(decision.server_id) if decision is not None else None
        if decision is None or server is None:
            assigned.append(shard)
            continue
        updated = replace(
            shard,
            server_id=server.id,
            remote_cwd=shard.remote_cwd or server.remote_cwd,
            status="ready",
            permission_profile=decision.permission_profile or shard.permission_profile,
            hard_confirmations=list(dict.fromkeys([*shard.hard_confirmations, *decision.hard_confirmations])),
            last_error=None,
        )
        assigned.append(updated)
        changed = changed or updated != shard
    return save_research_shards(run.id, assigned, _research_state_path(app)) if changed else shards


def _research_shard_dispatch_cwd(app: FastAPI, run: ResearchRun, shard: ResearchShard, research_server) -> str:
    state_path = _research_state_path(app)
    for project in _research_projects_for_run(app, run.id):
        binding = next(
            (
                row
                for row in load_project_server_bindings(project.id, state_path)
                if row.server_id == research_server.id and row.status == "accepted"
            ),
            None,
        )
        if binding is None:
            continue
        if binding.code_mode == "reuse_existing" and binding.code_path:
            return binding.code_path
        if binding.code_mode == "managed_deploy":
            readiness = next(
                (
                    row
                    for row in load_server_readiness(project.id, state_path)
                    if row.server_id == research_server.id and row.status == "ready"
                ),
                None,
            )
            if readiness is not None and readiness.remote_workspace:
                return readiness.remote_workspace
    return shard.remote_cwd or research_server.remote_cwd


def _research_shard_dispatch_prompt(run: ResearchRun, shard: ResearchShard, remote_cwd: str) -> str:
    prompt = shard.prompt or render_shard_prompt(run, shard)
    marker = "Remote working directory:\n"
    if marker in prompt:
        prefix, current = prompt.split(marker, 1)
        _, separator, suffix = current.partition("\n")
        return f"{prefix}{marker}{remote_cwd}{separator}{suffix}"
    return render_shard_prompt(run, replace(shard, remote_cwd=remote_cwd), assignment=prompt)


def _research_worker_timeout_seconds(shard: ResearchShard) -> int:
    estimated_hours = shard.resource_request.estimated_hours
    hours = float(estimated_hours) if isinstance(estimated_hours, (int, float)) else 1.0
    return min(7 * 24 * 3600, max(300, int(max(0.05, hours) * 3600 * 1.5)))


def _dispatch_research_shard(
    app: FastAPI,
    run: ResearchRun,
    shard_id: str,
    payload: dict[str, Any],
    *,
    overnight_full_access: bool = False,
) -> dict:
    shards = load_research_shards(run.id, _research_state_path(app))
    shard = _research_shard_or_404(shards, shard_id)
    shard_by_id = {candidate.id: candidate for candidate in shards}
    dependency_blocks = [
        f"dependency {dep_id} is incomplete"
        for dep_id in shard.depends_on
        if shard_by_id.get(dep_id) is None or shard_by_id[dep_id].status not in {"completed", "collected"}
    ]
    if dependency_blocks:
        updated = replace(shard, status="blocked", last_error="; ".join(dependency_blocks))
        _replace_research_shard(run.id, shards, updated, app)
        return {"shard": updated.to_dict(), "queued": True, "blocked": True}
    research_server = _research_server_by_id(app, shard.server_id or "")
    if research_server is None or not research_server.enabled:
        updated = replace(shard, status="queued", last_error="research server is unavailable")
        _replace_research_shard(run.id, shards, updated, app)
        return {"shard": updated.to_dict(), "queued": True}
    readiness = _server_readiness_for_run(app, run.id)
    if readiness is not None:
        readiness_block = server_readiness_block(
            shard,
            research_server,
            {row.server_id: row for row in readiness},
        )
        if readiness_block:
            updated = replace(shard, status="blocked", last_error=readiness_block)
            _replace_research_shard(run.id, shards, updated, app)
            return {"shard": updated.to_dict(), "queued": True, "blocked": True}
    full_auto_requested = run.permission_profile == "full_auto_within_budget"
    configured_full_access = research_server.codex_command == "codex --dangerously-bypass-approvals-and-sandbox"
    launch_full_access = bool(
        research_server.allow_full_access_codex
        and (overnight_full_access or full_auto_requested or configured_full_access)
    )
    decision = effective_permission(
        run.permission_profile,
        effective_server_permission_ceiling(run.permission_profile, research_server),
        shard.risk,
        research_server,
        launch_full_access=launch_full_access,
    )
    approved = bool(payload.get("approved"))
    full_auto_preauthorized = full_auto_requested and decision.effective_profile == "full_auto_within_budget"
    overnight_preauthorized = overnight_full_access and full_auto_requested
    preauthorized = overnight_preauthorized or full_auto_preauthorized
    if decision.requires_approval and not approved and not preauthorized:
        raise HTTPException(status_code=403, detail="research shard requires approval before dispatch")
    if not decision.allowed_to_dispatch and not preauthorized:
        raise HTTPException(status_code=403, detail="research shard is blocked by permission policy")
    if active_shard_count(research_server.id, shards) >= research_server.max_concurrent_shards:
        updated = replace(shard, status="queued", last_error=None)
        _replace_research_shard(run.id, shards, updated, app)
        return {"shard": updated.to_dict(), "queued": True}
    dispatch_cwd = _research_shard_dispatch_cwd(app, run, shard, research_server)
    prompt = _research_shard_dispatch_prompt(run, shard, dispatch_cwd)
    screen_name = research_screen_name(run.id, shard.id)
    result, error = start_ssh_screen_session(
        research_server.ssh,
        cwd=dispatch_cwd,
        screen_name=screen_name,
        command="codex",
        initial_prompt=prompt,
        password=research_server.password,
        timeout_seconds=research_server.command_timeout_seconds,
        full_access=launch_full_access,
        required_skills=shard.required_skills or required_skills_for_phase(shard.phase),
        worker_mode=True,
        worker_timeout_seconds=_research_worker_timeout_seconds(shard),
    )
    if error:
        if isinstance(result, dict) and result.get("preflight_failed") is True:
            updated = replace(shard, status="blocked", last_error=error)
            _replace_research_shard(run.id, shards, updated, app)
            return {
                "shard": updated.to_dict(),
                "queued": True,
                "blocked": True,
                "preflight": result.get("skill_manifest"),
            }
        updated = replace(shard, status="failed", last_error=error)
        _replace_research_shard(run.id, shards, updated, app)
        raise HTTPException(status_code=502, detail=error)
    updated = replace(
        shard,
        status="running",
        screen_session=str(result.get("screen_session") or screen_name),
        remote_cwd=str(result.get("cwd") or dispatch_cwd),
        worker_lifecycle_path=(
            str(result.get("worker_lifecycle_path"))
            if result.get("worker_lifecycle_path")
            else shard.worker_lifecycle_path
        ),
        prompt=prompt,
        last_error=None,
    )
    _replace_research_shard(run.id, shards, updated, app)
    return {"shard": updated.to_dict(), "screen": result, "queued": False}


def _aris_inventory(root: Path | None = None) -> list[str]:
    base = root or Path.cwd()
    candidates = [
        "RESEARCH_BRIEF.md",
        "idea-stage/IDEA_REPORT.md",
        "idea-stage/IDEA_CANDIDATES.md",
        "refine-logs/FINAL_PROPOSAL.md",
        "refine-logs/EXPERIMENT_PLAN.md",
        "refine-logs/EXPERIMENT_TRACKER.md",
        "refine-logs/EXPERIMENT_RESULTS.md",
        "EXPERIMENT_LOG.md",
        "NARRATIVE_REPORT.md",
        "review-stage/AUTO_REVIEW.md",
        "research-wiki/query_pack.md",
    ]
    found = [path for path in candidates if (base / path).exists()]
    aris_dir = base / ".aris" / "runs"
    if aris_dir.exists():
        found.extend(str(path.relative_to(base)).replace("\\", "/") for path in aris_dir.glob("*.json"))
    return sorted(found)


def _find_session_or_404(app: FastAPI, key: str):
    for host in _snapshots(app, collect_if_empty=True):
        for session in host.sessions:
            if session.key == key:
                return session, host
    raise HTTPException(status_code=404, detail="session not found")


def _search_sessions(hosts: list[HostSnapshot], query: str) -> list[dict[str, Any]]:
    needle = query.casefold()
    matches: list[dict[str, Any]] = []
    for host in hosts:
        host_context = _snapshot_host_context(host)
        for session in host.sessions:
            haystack = _session_search_text(session, host)
            if needle in haystack.casefold():
                matches.append(
                    {
                        "host": host_context,
                        "session": session.to_dict(),
                    }
                )
    return matches


def _session_search_text(session, host: HostSnapshot) -> str:
    fields: list[Any] = [
        host.host_id,
        host.host_label,
        session.key,
        session.host_id,
        session.platform,
        session.source,
        session.status,
        session.confidence,
        session.session_id,
        session.cwd,
        session.project_name,
        session.last_event,
        session.last_prompt,
        session.last_response,
        session.model,
        session.tty,
        session.tmux_session,
        session.tmux_window,
        session.tmux_pane,
        session.screen_session,
        session.transcript_path,
        session.resume_command,
    ]
    fields.extend(session.evidence)
    return "\n".join(str(value) for value in fields if value is not None)


def _read_timeline(
    transcript_path: str | None,
    limit: int,
    host_config: HostConfig | None = None,
    *,
    before: int | None = None,
    allow_missing: bool = False,
) -> tuple[list[dict[str, Any]], str | None, int | None, bool]:
    if not transcript_path:
        return [], None if allow_missing else "session has no transcript path", None, False
    if limit <= 0:
        return [], None, before, bool(before)
    path = Path(transcript_path)
    if host_config and host_config.type == "ssh" and host_config.ssh:
        return read_ssh_timeline(
            host_config.ssh,
            transcript_path,
            password=host_config.password,
            timeout_seconds=host_config.command_timeout_seconds,
            limit=limit,
            before=before,
        )
    if not path.is_absolute() or not path.is_file():
        return [], "transcript is not locally readable", None, False

    events: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict) and row.get("type") != "session_meta":
                    events.append(row)
    except OSError as exc:
        return [], f"transcript is not locally readable: {exc}", None, False
    end = min(max(0, before), len(events)) if before is not None else len(events)
    start = max(0, end - limit)
    return events[start:end], None, start, start > 0


def _read_screen_capture(session, host_config: HostConfig | None) -> tuple[str, str | None]:
    if not session.screen_session:
        return "", None
    if host_config is None or host_config.type != "ssh" or not host_config.ssh:
        return "", None
    return read_ssh_screen_capture(
        host_config.ssh,
        session.screen_session,
        password=host_config.password,
        timeout_seconds=host_config.command_timeout_seconds,
        limit=160,
    )


def _counts(hosts: list[HostSnapshot]) -> dict[str, int]:
    counts = {
        "total": 0,
        "running": 0,
        "waiting": 0,
        "idle": 0,
        "stale": 0,
        "completed": 0,
    }
    for host in hosts:
        for session in host.sessions:
            counts["total"] += 1
            if session.status in counts:
                counts[session.status] += 1
    return counts


def _error_snapshot(host: HostConfig, exc: Exception) -> HostSnapshot:
    return HostSnapshot(
        host_id=host.id,
        host_label=host.label,
        collected_at_ms=now_ms(),
        sessions=[],
        errors=[
            CollectorError(
                host_id=host.id,
                kind=exc.__class__.__name__,
                message=str(exc),
            )
        ],
    )
