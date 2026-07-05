from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import json
import os
import platform
import shlex
import shutil
import subprocess
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from agent_console.app_server import AppServerResult, CodexAppServerClient
from agent_console.collectors.local import collect_local_snapshot
from agent_console.collectors.ssh import (
    collect_ssh_artifacts,
    collect_ssh_snapshot,
    inspect_ssh_research_project,
    probe_ssh_research_resources,
    read_ssh_screen_capture,
    read_ssh_timeline,
    send_ssh_screen_input,
    start_ssh_screen_session,
)
from agent_console.config import HostConfig, delete_host, discover_ssh_hosts, load_hosts, save_host
from agent_console.mobile import (
    MobileSettings,
    build_pairing_payload,
    is_loopback_host,
    load_mobile_settings,
    qr_svg_data_uri,
    validate_mobile_token,
)
from agent_console.models import CollectorError, HostSnapshot, now_ms
from agent_console.research import (
    DEFAULT_ARTIFACT_PATTERNS,
    DEFAULT_EXCLUDE_PATTERNS,
    LocalWorkspace,
    ProjectEvent,
    ResearchAction,
    ResearchProject,
    ResearchRun,
    ServerReadiness,
    ResearchShard,
    append_research_message,
    append_project_event,
    active_shard_count,
    active_code_snapshot_for_project,
    code_snapshot_patch_relative_dir,
    apply_plan_patch,
    build_research_plan_preview,
    build_research_project_memory,
    build_research_next_actions,
    create_code_snapshot,
    create_setup_shard,
    dataset_plan_from_payload,
    delete_research_server,
    delete_dataset_plan,
    effective_permission,
    generate_research_summary,
    generate_plan_patch_from_event,
    infer_chat_action_intents,
    import_research_server_from_host,
    inspect_workspace_path,
    load_code_snapshots,
    load_dataset_plans,
    load_local_workspaces,
    load_or_create_research_project,
    load_project_actions,
    load_project_events,
    load_research_projects,
    load_research_messages,
    latest_resource_snapshots,
    load_resource_snapshots,
    load_research_runs,
    load_research_servers,
    load_research_shards,
    load_server_readiness,
    mark_readiness_stale_for_snapshot,
    project_event_id,
    render_shard_prompt,
    resource_snapshot_from_probe_payload,
    research_project_run_from_chat_payload,
    research_run_from_payload,
    research_screen_name,
    research_server_from_payload,
    research_server_to_host_config,
    save_resource_snapshot,
    server_readiness_block,
    save_code_snapshot,
    save_dataset_plan,
    save_local_workspace,
    save_plan_patch,
    save_project_action,
    save_research_project,
    save_research_run,
    save_research_server,
    save_research_shards,
    save_server_readiness,
    schedule_research_shards,
    slugify,
    now_iso,
    orchestration_mode_from_payload,
    research_action_id,
    workspace_id,
    write_collected_artifacts,
)


HERE = Path(__file__).parent
STATIC_DIR = HERE / "static"
INDEX_FILE = STATIC_DIR / "index.html"
MAX_TIMELINE_EVENTS = 500
SCREEN_ASSIGNMENTS_FILE = Path("agent-console-state.json")
NOTIFICATION_POLL_SECONDS = 15
COMPLETED_STATUS = "completed"
LOCAL_CODEX_EXEC_TIMEOUT_SECONDS = 900
PAIRING_COOKIE_NAME = "clideck_pairing"
PAIRING_COOKIE_MAX_AGE_SECONDS = 120


class SnapshotState:
    def __init__(self) -> None:
        self.snapshots: list[HostSnapshot] = []
        self.last_refresh_ms: int | None = None
        self.notification_task: asyncio.Task | None = None
        self.known_session_statuses: dict[str, str] = {}
        self.notified_completed_keys: set[str] = set()
        self.codex_app_server: CodexAppServerClient | None = None
        self.pairing_nonces: dict[str, tuple[str, int]] = {}
        self.research_servers_path: Path | None = None
        self.research_state_path: Path | None = None
        self.research_runs_dir: Path | None = None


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
    return snapshots


def start_notification_monitor(app: FastAPI) -> None:
    state = _state(app)
    if state.notification_task and not state.notification_task.done():
        return
    state.notification_task = asyncio.create_task(_notification_monitor(app))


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
        yield
        client = _state(app).codex_app_server
        if client is not None:
            client.close()

    app = FastAPI(title="CliDeck", lifespan=lifespan)
    mobile_settings = load_mobile_settings()
    app.state.mobile_settings = mobile_settings
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(mobile_settings.capacitor_origins),
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Accept", "Authorization", "Content-Type"],
        allow_credentials=False,
    )
    app.state.agent_console = SnapshotState()

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="agent-console-static")

    @app.middleware("http")
    async def mobile_api_auth(request: Request, call_next):
        if request.method == "OPTIONS":
            return await call_next(request)
        if not request.url.path.startswith("/api/"):
            return await call_next(request)
        client_host = request.client.host if request.client else None
        if is_loopback_host(client_host):
            return await call_next(request)
        settings = _mobile_settings(app)
        if validate_mobile_token(settings, request.headers.get("authorization")):
            return await call_next(request)
        if request.url.path == "/api/mobile/pairing" and _request_has_pairing_cookie_access(app, request):
            return await call_next(request)
        if settings.token:
            detail = "mobile token required" if request.headers.get("authorization") is None else "invalid mobile token"
            status_code = 401 if request.headers.get("authorization") is None else 403
            return JSONResponse({"detail": detail}, status_code=status_code)
        return JSONResponse({"detail": "mobile auth is not enabled"}, status_code=403)

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        if INDEX_FILE.exists():
            return HTMLResponse(INDEX_FILE.read_text(encoding="utf-8"))
        return HTMLResponse(
            "<!doctype html><html><head><title>CliDeck</title></head>"
            "<body><h1>CliDeck</h1></body></html>"
        )

    @app.get("/sessions/{key:path}", response_class=HTMLResponse)
    def session_page(key: str) -> HTMLResponse:
        return index()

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
    def api_probe_research_servers(payload: dict[str, Any] = Body(default={})) -> dict:
        return _probe_research_servers_payload(app, payload)

    @app.get("/api/research/servers/resources")
    def api_research_server_resources() -> dict:
        return {"snapshots": [snapshot.to_dict() for snapshot in load_resource_snapshots(_research_state_path(app))]}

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
    def api_create_research_code_snapshot(project_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        workspace = _local_workspace_for_project(app, project)
        if workspace is None:
            raise HTTPException(status_code=409, detail="research project has no local workspace")
        try:
            sync_policy = _payload_optional_text(payload, "sync_policy") or "git_only"
            event_id = project_event_id()
            runs_dir = _research_runs_dir(app)
            patches_dir = runs_dir / code_snapshot_patch_relative_dir(project.id) if runs_dir is not None else None
            snapshot = save_code_snapshot(
                create_code_snapshot(
                    project.id,
                    workspace,
                    sync_policy=sync_policy,
                    patches_dir=patches_dir,
                    created_by_event_id=event_id,
                ),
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

    @app.post("/api/research/projects/{project_id}/monitor")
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
    def api_inspect_research_project_server(project_id: str, server_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        research_server = _research_server_by_id(app, server_id)
        if research_server is None or not research_server.enabled:
            raise HTTPException(status_code=404, detail="research server not found")
        return _inspect_research_project_server(app, project, research_server)

    @app.post("/api/research/projects/{project_id}/servers/{server_id}/prepare")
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
    def api_confirm_research_project_action(project_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        action_row = _research_action_from_payload(app, project, payload)
        if action_row.status != "pending":
            raise HTTPException(status_code=409, detail="research action is not pending")
        completed, action_result = _execute_research_chat_action(app, project, action_row, payload)
        refreshed_project = _research_project_by_id(app, project.id) or project
        return _research_project_action_payload(
            app,
            refreshed_project,
            action_results=[{"action_id": completed.id, "action": completed.action, "status": completed.status, **action_result}],
        )

    @app.post("/api/research/projects/chat")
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
            run = _research_run_or_404(app, run_id)
        elif existing_project and existing_project.active_run_id:
            run = _research_run_or_404(app, existing_project.active_run_id)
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
            patch = generate_plan_patch_from_event(project, run, user_event, existing_shards)
            updated_project, updated_run, updated_shards, applied_patch = apply_plan_patch(project, run, existing_shards, patch)
            saved_project = save_research_project(updated_project, _research_state_path(app))
            saved_run = save_research_run(updated_run, _research_state_path(app))
            saved_shards = save_research_shards(saved_run.id, updated_shards, _research_state_path(app))
            saved_patch = save_plan_patch(applied_patch, _research_state_path(app))
            assistant_text = (
                f"Updated the project intent and applied {len(saved_patch.operations)} plan changes. "
                "I will suggest next dispatches after resource probes; nothing was dispatched automatically."
            )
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
                        "patch_id": saved_patch.id,
                    },
                ),
                _research_state_path(app),
            )
            preview = build_research_plan_preview(saved_run, load_research_servers(_research_servers_path(app)), _aris_inventory())
            research_servers = load_research_servers(_research_servers_path(app))
            action_intents = infer_chat_action_intents(message)
            saved_actions = _record_chat_actions(saved_project, saved_run.id, user_event.id, action_intents, _research_state_path(app))
            action_results = []
            if saved_project.orchestration_mode == "auto_safe":
                for action_row in saved_actions:
                    if action_row.action in {"probe_resources", "monitor"} and action_row.safe_auto is True:
                        completed, action_result = _execute_research_chat_action(app, saved_project, action_row, {})
                        action_results.append(
                            {"action_id": completed.id, "action": completed.action, "status": completed.status, **action_result}
                        )
            snapshots = latest_resource_snapshots(_research_state_path(app), ttl_seconds=120)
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
        next_actions = build_research_next_actions(
            project=saved_project,
            run=saved_run,
            shards=saved_shards,
            servers=research_servers,
            resource_snapshots=snapshots,
            readiness=readiness,
            dispatch_decisions=decisions,
        )
        return {
            "project": saved_project.to_dict(),
            "run": saved_run.to_dict(),
            "messages": load_research_messages(saved_run.id, _research_runs_dir(app)),
            "preview": preview,
            "intent": saved_project.intent.to_dict(),
            "events": [event.to_dict() for event in load_project_events(saved_project.id, _research_state_path(app))],
            "patch": saved_patch.to_dict(),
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
            "memory": _project_memory_payload(app, saved_project)["memory"],
            "next_actions": next_actions,
            "actions": [action.to_dict() for action in load_project_actions(saved_project.id, _research_state_path(app))],
            "pending_actions": _pending_chat_actions(saved_project, load_project_actions(saved_project.id, _research_state_path(app), include_terminal=False)),
            "action_results": action_results,
        }

    @app.post("/api/research/runs/{run_id}/plan")
    def api_research_plan(run_id: str) -> dict:
        run = _research_run_or_404(app, run_id)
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
    def api_research_schedule(run_id: str) -> dict:
        run = _research_run_or_404(app, run_id)
        shards = load_research_shards(run.id, _research_state_path(app))
        snapshots = latest_resource_snapshots(_research_state_path(app), ttl_seconds=120)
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
            ),
            "shards": [shard.to_dict() for shard in shards],
        }

    @app.post("/api/research/runs/{run_id}/dispatch")
    def api_research_dispatch(run_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        run = _research_run_or_404(app, run_id)
        shards = load_research_shards(run.id, _research_state_path(app))
        results = [_dispatch_research_shard(app, run, shard.id, payload) for shard in shards]
        saved_run = save_research_run(replace(run, status="running"), _research_state_path(app))
        return {
            "run": saved_run.to_dict(),
            "results": results,
            "shards": [shard.to_dict() for shard in load_research_shards(run.id, _research_state_path(app))],
        }

    @app.post("/api/research/runs/{run_id}/shards/{shard_id}/dispatch")
    def api_research_shard_dispatch(run_id: str, shard_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        run = _research_run_or_404(app, run_id)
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
    def api_research_collect(run_id: str, shard_id: str) -> dict:
        run = _research_run_or_404(app, run_id)
        shards = load_research_shards(run.id, _research_state_path(app))
        shard = _research_shard_or_404(shards, shard_id)
        return _collect_research_shard_artifacts(app, run, shards, shard)

    @app.post("/api/research/runs/{run_id}/summarize")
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
        return {
            "sent": True,
            "session": session.to_dict(),
            "host": _snapshot_host_context(host),
            "screen_session": session.screen_session,
            "action": payload.get("action"),
        }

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
            result, error = _send_local_codex_prompt(session.session_id, text, cwd=session.cwd)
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

    @app.post("/api/sessions/{key}/screen-assignment")
    def api_screen_assignment(key: str, payload: dict[str, Any] = Body(...)) -> dict:
        session, host = _find_session_or_404(app, key)
        screen_session = _screen_assignment_value(payload)
        if screen_session and not _host_has_screen(host, screen_session):
            raise HTTPException(status_code=400, detail="screen_session is not available on this host")
        _save_screen_assignment(key, screen_session)
        session.screen_session = screen_session
        return {
            "session": session.to_dict(),
            "host": _snapshot_host_context(host),
            "screen_session": screen_session,
        }

    return app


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


def _research_runs_dir(app: FastAPI) -> Path | None:
    return _state(app).research_runs_dir


def _mobile_settings(app: FastAPI) -> MobileSettings:
    settings = getattr(app.state, "mobile_settings", None)
    if isinstance(settings, MobileSettings):
        return settings
    settings = load_mobile_settings()
    app.state.mobile_settings = settings
    return settings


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
        path="/api/mobile/pairing",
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
    return state.snapshots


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
        "accept": "\r",
        "acceptForSession": "\x1b[B\r",
        "decline": "\x1b[B\x1b[B\r",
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


def _send_local_codex_app_server_prompt(
    app: FastAPI,
    session_id: str,
    text: str,
    *,
    cwd: str | None = None,
    path: str | None = None,
) -> tuple[AppServerResult | None, str | None]:
    try:
        return _codex_app_server(app).start_turn(
            session_id,
            text,
            cwd=cwd if cwd and Path(cwd).exists() else None,
            path=path if path and Path(path).exists() else None,
        ), None
    except Exception as exc:
        return None, str(exc)


def _codex_app_server(app: FastAPI) -> CodexAppServerClient:
    state = _state(app)
    if state.codex_app_server is None:
        state.codex_app_server = CodexAppServerClient()
    return state.codex_app_server


def _send_local_codex_prompt(
    session_id: str,
    text: str,
    *,
    cwd: str | None = None,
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
        raw_result = subprocess.run(
            command,
            input=text.encode("utf-8"),
            capture_output=True,
            cwd=workdir,
            timeout=LOCAL_CODEX_EXEC_TIMEOUT_SECONDS,
        )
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
        if assignments:
            for session in host.sessions:
                assigned = assignments.get(session.key)
                if assigned and assigned in available:
                    session.screen_session = assigned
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


def _research_projects_for_run(app: FastAPI, run_id: str) -> list[ResearchProject]:
    return [project for project in load_research_projects(_research_state_path(app)) if project.active_run_id == run_id]


def _research_project_by_id(app: FastAPI, project_id: str) -> ResearchProject | None:
    for project in load_research_projects(_research_state_path(app)):
        if project.id == project_id:
            return project
    return None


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
    raise HTTPException(status_code=400, detail=f"research action {action_row.action} cannot be confirmed yet")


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
    if not sessions_by_key:
        return {"reconciled_shards": 0, "completed_shards": 0, "failed_shards": 0, "waiting_shards": 0}

    updated_shards: list[ResearchShard] = []
    reconciled = 0
    completed = 0
    failed = 0
    waiting = 0
    terminal_statuses = {"completed", "failed", "collected"}
    active_statuses = {"dispatching", "running", "waiting", "collecting"}
    for shard in shards:
        if not shard.server_id or not shard.screen_session:
            updated_shards.append(shard)
            continue
        session = sessions_by_key.get((shard.server_id, shard.screen_session))
        if session is None:
            updated_shards.append(shard)
            continue
        session_status = str(session.get("status") or "").strip().lower()
        next_status = _research_shard_status_from_session(session_status)
        if next_status is None or shard.status in terminal_statuses or shard.status not in active_statuses:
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


def _collect_research_shard_artifacts(
    app: FastAPI,
    run: ResearchRun,
    shards: list[ResearchShard],
    shard: ResearchShard,
) -> dict[str, Any]:
    research_server = _research_server_by_id(app, shard.server_id or "")
    if research_server is None:
        raise HTTPException(status_code=409, detail="research shard has no available server")
    files, skipped, error = collect_ssh_artifacts(
        research_server.ssh,
        shard.remote_cwd or research_server.remote_cwd,
        DEFAULT_ARTIFACT_PATTERNS,
        DEFAULT_EXCLUDE_PATTERNS,
        password=research_server.password,
        timeout_seconds=research_server.command_timeout_seconds,
    )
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


def _confirm_schedule_action(
    app: FastAPI,
    project: ResearchProject,
    action_row: ResearchAction,
) -> tuple[ResearchAction, dict[str, Any]]:
    if not project.active_run_id:
        raise HTTPException(status_code=400, detail="research project has no active run")
    run = _research_run_or_404(app, project.active_run_id)
    shards = load_research_shards(run.id, _research_state_path(app))
    snapshots = latest_resource_snapshots(_research_state_path(app), ttl_seconds=120)
    readiness = _server_readiness_for_run(app, run.id) or []
    decisions = schedule_research_shards(
        run,
        shards,
        load_research_servers(_research_servers_path(app)),
        snapshots,
        readiness,
    )
    result = {
        "decisions": len(decisions),
        "ready": sum(1 for decision in decisions if decision.decision == "ready"),
        "ask": sum(1 for decision in decisions if decision.decision == "ask"),
        "blocked": sum(1 for decision in decisions if decision.decision == "blocked"),
        "hold": sum(1 for decision in decisions if decision.decision == "hold"),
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
    memory = build_research_project_memory(
        project=project,
        runs=runs,
        shards=shards,
        messages_by_run=messages_by_run,
        events=load_project_events(project.id, _research_state_path(app)),
        actions=load_project_actions(project.id, _research_state_path(app)),
        dataset_plans=load_dataset_plans(project.id, _research_state_path(app)),
        readiness=load_server_readiness(project.id, _research_state_path(app)),
        resource_snapshots=load_resource_snapshots(_research_state_path(app)),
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
    snapshots = latest_resource_snapshots(_research_state_path(app), ttl_seconds=120)
    readiness = load_server_readiness(project.id, _research_state_path(app))
    decisions = schedule_research_shards(run, shards, research_servers, snapshots, readiness)
    workspace = _local_workspace_for_project(app, project)
    active_snapshot = active_code_snapshot_for_project(project, _research_state_path(app))
    dataset_plans = load_dataset_plans(project.id, _research_state_path(app))
    actions = load_project_actions(project.id, _research_state_path(app))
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
        "memory": _project_memory_payload(app, project)["memory"],
        "next_actions": build_research_next_actions(
            project=project,
            run=run,
            shards=shards,
            servers=research_servers,
            resource_snapshots=snapshots,
            readiness=readiness,
            dispatch_decisions=decisions,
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
    if code_snapshot is None:
        raise ValueError("research project has no active code snapshot")
    mark_readiness_stale_for_snapshot(project.id, code_snapshot.id, _research_state_path(app))
    plans = load_dataset_plans(project.id, _research_state_path(app))
    workspace = _local_workspace_for_project(app, project)
    shard, readiness = create_setup_shard(
        project_id=project.id,
        run=run,
        server=research_server,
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
                "code_snapshot_id": code_snapshot.id,
                "dataset_plan_ids": [plan.id for plan in plans],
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
        return _research_run_or_404(app, project.active_run_id)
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


def _dispatch_research_shard(app: FastAPI, run: ResearchRun, shard_id: str, payload: dict[str, Any]) -> dict:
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
    launch_full_access = research_server.codex_command == "codex --dangerously-bypass-approvals-and-sandbox"
    decision = effective_permission(
        run.permission_profile,
        research_server.permission_ceiling,
        shard.risk,
        research_server,
        launch_full_access=launch_full_access,
    )
    approved = bool(payload.get("approved"))
    if decision.requires_approval and not approved:
        raise HTTPException(status_code=403, detail="research shard requires approval before dispatch")
    if not decision.allowed_to_dispatch:
        raise HTTPException(status_code=403, detail="research shard is blocked by permission policy")
    if active_shard_count(research_server.id, shards) >= research_server.max_concurrent_shards:
        updated = replace(shard, status="queued", last_error=None)
        _replace_research_shard(run.id, shards, updated, app)
        return {"shard": updated.to_dict(), "queued": True}
    prompt = shard.prompt or render_shard_prompt(run, shard)
    screen_name = research_screen_name(run.id, shard.id)
    result, error = start_ssh_screen_session(
        research_server.ssh,
        cwd=shard.remote_cwd or research_server.remote_cwd,
        screen_name=screen_name,
        command="codex",
        initial_prompt=prompt,
        password=research_server.password,
        timeout_seconds=research_server.command_timeout_seconds,
        full_access=launch_full_access,
    )
    if error:
        updated = replace(shard, status="failed", last_error=error)
        _replace_research_shard(run.id, shards, updated, app)
        raise HTTPException(status_code=502, detail=error)
    updated = replace(
        shard,
        status="running",
        screen_session=str(result.get("screen_session") or screen_name),
        remote_cwd=str(result.get("cwd") or shard.remote_cwd or research_server.remote_cwd),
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
