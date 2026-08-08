import json
import os
import threading
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient as FastAPITestClient

from agent_console.config import HostConfig
from agent_console.models import CollectorError, HostSession, HostSnapshot


def TestClient(app, **kwargs):
    kwargs.setdefault("client", ("127.0.0.1", 42000))
    kwargs.setdefault("base_url", "http://127.0.0.1")
    return FastAPITestClient(app, **kwargs)


class AgentConsoleServerTests(unittest.TestCase):
    def make_snapshot(self, *, key: str = "local-codex-session") -> HostSnapshot:
        return HostSnapshot(
            host_id="local",
            host_label="Local",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key=key,
                    host_id="local",
                    platform="codex",
                    source="codex",
                    status="running",
                    confidence="high",
                    session_id="session-1",
                    cwd="/repo",
                    project_name="repo",
                    last_prompt="fix api routes",
                    resume_command="cd /repo && codex resume session-1",
                )
            ],
        )

    def make_git_repo(self, root: Path, *, remote: str = "https://github.com/example/my-repro.git") -> None:
        import subprocess

        subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=root, check=True)
        subprocess.run(["git", "remote", "add", "origin", remote], cwd=root, check=True)
        (root / "README.md").write_text("hello\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
        subprocess.run(["git", "commit", "-m", "initial"], cwd=root, check=True, capture_output=True, text=True)

    def test_snapshot_returns_serialized_hosts_and_counts(self):
        from agent_console import server

        snapshot = self.make_snapshot()

        with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]):
            response = TestClient(server.create_app()).get("/api/snapshot")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["hosts"][0]["host_id"], "local")
        self.assertEqual(data["counts"]["total"], 1)
        self.assertEqual(data["counts"]["running"], 1)

    def test_snapshot_marks_local_codex_with_pending_approval_as_waiting(self):
        from agent_console import server

        class FakeAppServer:
            pending = True

            def pending_approvals(self, thread_id):
                if thread_id != "session-1" or not self.pending:
                    return []
                return [{"id": "approval-1", "thread_id": thread_id, "kind": "command"}]

        snapshot = self.make_snapshot()
        app = server.create_app()
        app.state.agent_console.codex_app_server = FakeAppServer()

        with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]):
            client = TestClient(app)
            response = client.get("/api/snapshot")
            app.state.agent_console.codex_app_server.pending = False
            resolved_response = client.get("/api/snapshot")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        session = data["hosts"][0]["sessions"][0]
        self.assertEqual(session["status"], "waiting")
        self.assertEqual(session["confidence"], "high")
        self.assertIn("app_server_approval", session["evidence"])
        self.assertEqual(data["counts"]["waiting"], 1)
        self.assertEqual(data["counts"]["running"], 0)
        self.assertEqual(resolved_response.json()["hosts"][0]["sessions"][0]["status"], "running")

    def test_default_research_runs_dir_uses_research_default(self):
        from agent_console import server
        from agent_console.research import RUNS_DIR

        app = server.create_app()

        self.assertEqual(server._research_runs_dir(app), RUNS_DIR)

    def test_snapshot_includes_host_action_capability(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[],
        )
        hosts = [HostConfig(id="gpu-a", label="GPU A", type="ssh", ssh="user@gpu-a", enable_actions=True)]

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "load_hosts", return_value=hosts),
        ):
            response = TestClient(server.create_app()).get("/api/snapshot")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["hosts"][0]["enable_actions"])

    def test_snapshot_uses_cache_after_first_collection(self):
        from agent_console import server

        snapshot = self.make_snapshot()

        with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]) as collect:
            client = TestClient(server.create_app())
            first = client.get("/api/snapshot")
            second = client.get("/api/snapshot")

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        collect.assert_called_once_with()

    def test_snapshot_refresh_query_recollects_and_updates_cache(self):
        from agent_console import server

        stale = self.make_snapshot()
        fresh = self.make_snapshot()
        fresh.collected_at_ms = 456
        fresh.sessions[0].status = "idle"

        with patch.object(server, "collect_all_hosts_once", side_effect=[[stale], [fresh]]) as collect:
            client = TestClient(server.create_app())
            first = client.get("/api/snapshot")
            refreshed = client.get("/api/snapshot?refresh=1")
            cached = client.get("/api/snapshot")

        self.assertEqual(first.status_code, 200)
        self.assertEqual(refreshed.status_code, 200)
        self.assertEqual(cached.status_code, 200)
        self.assertEqual(collect.call_count, 2)
        self.assertEqual(first.json()["hosts"][0]["collected_at_ms"], 123)
        self.assertEqual(refreshed.json()["hosts"][0]["collected_at_ms"], 456)
        self.assertEqual(cached.json()["hosts"][0]["collected_at_ms"], 456)
        self.assertEqual(cached.json()["counts"]["idle"], 1)

    def test_static_refresh_button_uses_force_refresh_under_agent_console_mount(self):
        html = Path("agent_console/static/index.html").read_text(encoding="utf-8")

        self.assertIn("function appBasePath()", html)
        self.assertIn("function routeSessionKey()", html)
        self.assertIn("function sessionPageUrl(key)", html)
        self.assertIn('function apiUrl(forceRefresh = false, suffix = "/api/snapshot")', html)
        self.assertIn("`${appBasePath()}${suffix}`", html)
        self.assertIn("/sessions/${encodeURIComponent(key)}", html)
        self.assertIn('url.searchParams.set("refresh", "1")', html)
        self.assertIn("els.refresh.addEventListener(\"click\", () => load({ refresh: true }))", html)
        self.assertIn("const AUTO_REFRESH_MS = 15_000", html)
        self.assertIn("window.setInterval(autoRefresh, AUTO_REFRESH_MS)", html)
        self.assertIn("document.addEventListener(\"visibilitychange\"", html)
        self.assertIn("load({ refresh: true, quiet: true })", html)
        self.assertIn('id="host-list"', html)
        self.assertIn('id="host-port"', html)
        self.assertIn("function splitSshTarget(value)", html)
        self.assertIn("function composeSshTarget(ssh, port)", html)
        self.assertIn("Port must be numeric when provided.", html)
        self.assertIn("configuredHosts", html)
        self.assertIn("function loadConfiguredHosts(openPanel = true)", html)
        self.assertIn("function editHost(id)", html)
        self.assertIn("function deleteConfiguredHost(id)", html)
        self.assertIn('id="notify-completed"', html)
        self.assertIn('const NOTIFY_COMPLETED_KEY = "agentConsoleNotifyCompleted"', html)
        self.assertIn("function detectCompletedSessions(nextHosts)", html)
        self.assertIn("function showCompletionPopup(item)", html)
        self.assertIn("function loadSettings()", html)
        self.assertIn('apiUrl(false, "/api/settings")', html)
        self.assertIn("desktop_notifications_enabled", html)
        self.assertIn('id="test-notify"', html)
        self.assertIn('apiUrl(false, "/api/notifications/test")', html)
        self.assertIn("function testNotification()", html)
        self.assertIn('id="new-host"', html)
        self.assertIn('id="new-cwd"', html)
        self.assertIn('list="new-cwd-options"', html)
        self.assertIn('id="new-cwd-options"', html)
        self.assertIn("function remotePathSuggestions(host)", html)
        self.assertIn("function sshBasePathSuggestions(config)", html)
        self.assertIn("await loadConfiguredHosts(false)", html)
        self.assertIn("function startRemoteCodexSession()", html)
        self.assertIn('screen_name: state.newSessionScreen || null', html)
        self.assertIn("Notification.requestPermission", html)
        self.assertIn("new Notification(title, { body })", html)
        self.assertIn("detailTerminalCapture", html)
        self.assertIn("data.terminal_capture", html)
        self.assertNotIn("Screen ${session.screen_session", html)
        self.assertIn("data-edit-host", html)
        self.assertIn("data-delete-host", html)
        self.assertIn('method: "DELETE"', html)
        self.assertIn('fetch(apiUrl(false, "/api/vscode-hosts")', html)
        self.assertIn('fetch(apiUrl(false, "/api/hosts")', html)
        self.assertIn("return url.toString();", html)
        self.assertIn("function hostAccent(hostId)", html)
        self.assertIn("host-dot", html)
        self.assertIn('<th class="col-host">${escapeHtml(t("session.host"))}</th>', html)
        self.assertNotIn("No sessions on this host.", html)
        self.assertIn("data-detail", html)
        self.assertIn("function toggleDetails(key)", html)
        self.assertIn("DETAIL_TIMELINE_LIMIT = 80", html)
        self.assertIn("function loadDetails(key, { quiet = false } = {})", html)
        self.assertIn("state.detailTimeline = Array.isArray(data.timeline) ? data.timeline.slice(-DETAIL_TIMELINE_LIMIT).reverse() : []", html)
        self.assertIn("data-screen-input", html)
        self.assertIn("data-screen-select", html)
        self.assertIn("data-local-input", html)
        self.assertIn("data-local-send", html)
        self.assertIn("data-local-resume", html)
        self.assertIn("function sendLocalInput(key)", html)
        self.assertIn("function openLocalResume(key)", html)
        self.assertIn('"/screen-input"', html)
        self.assertIn('"/local-input"', html)
        self.assertIn('"/local-resume"', html)
        self.assertIn('"/screen-assignment"', html)
        self.assertIn("chat-transcript", html)
        self.assertIn("chat-message", html)
        self.assertIn("function messageKind(row)", html)
        self.assertIn("function messageText(row)", html)
        self.assertIn("return payload.message.trim()", html)
        self.assertIn("return directContent.trim()", html)
        self.assertNotIn("return truncateText(payload.message)", html)
        self.assertIn("function dedupeMessages(messages)", html)
        self.assertIn("function renderSessionPage()", html)
        self.assertIn("function openSessionPage(key)", html)
        self.assertIn("function closeSessionPage()", html)
        self.assertIn("function isInternalTranscriptRow(row)", html)
        self.assertIn('text.includes("<environment_context>")', html)
        self.assertIn('text.includes("<workspace_roots>")', html)
        self.assertIn("renderDetailMessages(session, { chronological: true })", html)
        self.assertIn("function scrollSessionChatToBottom()", html)
        self.assertIn("els.sessionChat.scrollTop = els.sessionChat.scrollHeight", html)
        self.assertIn("body.session-route", html)
        self.assertIn("body.session-route .topbar", html)
        self.assertIn("[hidden]", html)
        self.assertIn("display: none !important", html)
        self.assertIn("body.session-route #controls", html)
        self.assertIn("body.session-route #new-session-panel", html)
        self.assertIn("grid-template-rows: minmax(0, 1fr)", html)
        self.assertIn("window.history.pushState", html)
        self.assertIn("window.addEventListener(\"popstate\"", html)
        self.assertIn('id="session-page"', html)
        self.assertIn('id="session-chat"', html)
        self.assertIn('id="topbar"', html)
        self.assertIn("els.topbar.hidden = onSessionPage", html)
        self.assertIn('data-session-screen-input', html)
        self.assertIn('data-session-screen-send', html)
        self.assertIn('data-session-local-input', html)
        self.assertIn('data-session-local-send', html)
        self.assertIn('data-session-local-codex-input', html)
        self.assertIn('data-session-local-codex-send', html)
        self.assertIn("function sendLocalCodexPrompt(key)", html)
        self.assertIn("pendingMessages: {}", html)
        self.assertIn('function addPendingCodexTurn(key, text, assistantLabel = "Codex")', html)
        self.assertIn("function removePendingCodexTurn(key, text)", html)
        self.assertIn("function reconcilePendingMessages(key)", html)
        self.assertIn("function renderChatMessages(messages)", html)
        self.assertIn("chatMessages.length", html)
        self.assertIn("renderChatMessages(chatMessages)", html)
        self.assertIn('addPendingCodexTurn(key, sentText, "Screen")', html)
        self.assertIn("Sent to screen. Waiting for screen update.", html)
        self.assertIn("thinking-dots", html)
        self.assertIn("Codex is thinking", html)
        self.assertIn("PENDING_DETAIL_REFRESH_DELAYS", html)
        self.assertIn("function schedulePendingDetailRefresh(key)", html)
        self.assertIn("schedulePendingDetailRefresh(key);", html)
        self.assertIn("function sessionPageIsBeingUsed()", html)
        self.assertIn("function conversationSendButtonForInput(target)", html)
        self.assertIn("function handleConversationEnter(event)", html)
        self.assertIn('"/local-codex-prompt"', html)
        self.assertIn('document.addEventListener("keydown", handleConversationEnter)', html)
        self.assertIn('event.key !== "Enter"', html)
        self.assertIn("event.isComposing || event.keyCode === 229", html)
        self.assertIn("sessionPageIsBeingUsed()) return", html)
        self.assertIn('data-session-back', html)
        self.assertIn("seenDialogueText", html)
        self.assertIn('const scopedKey = `${message.kind}:${key}`', html)
        self.assertIn("function renderChatMessage(kind, label, text, options = {})", html)
        self.assertIn("data-copy-message", html)
        self.assertIn("copyMessageText", html)
        self.assertIn("-webkit-user-select: text", html)
        self.assertIn("user-select: text", html)
        self.assertIn("function isInternalTranscriptRow(row)", html)
        self.assertIn('role === "developer" || role === "system"', html)
        self.assertIn('!isInternalTranscriptRow(row)', html)
        self.assertIn("function renderMarkdown(text)", html)
        self.assertIn("function renderMarkdownTable(rows)", html)
        self.assertIn("function isMarkdownTableSeparator(line)", html)
        self.assertIn("chat-message ${escapeHtml(kind)} collapsible", html)
        self.assertIn('<details class="chat-message ${escapeHtml(kind)} collapsible">', html)
        self.assertIn('class="chat-bubble ${isDialogue ? "markdown" : "raw"}"', html)
        self.assertIn("markdown-path", html)
        self.assertIn("Enable remote actions", html)
        self.assertIn("approvals: {}", html)
        self.assertIn("function renderApprovalControls(host, session)", html)
        self.assertIn('"/approvals"', html)
        self.assertIn("function loadApprovals(key", html)
        self.assertIn("function resolveApproval(key, approvalId, decision)", html)
        self.assertIn("function sendScreenKey(key, action)", html)
        self.assertIn('"/screen-key"', html)
        self.assertIn("data-approval-decision", html)
        self.assertIn("data-session-screen-key", html)
        self.assertIn("Remote approval requested", html)
        self.assertIn('data-screen-action="acceptForSession"', html)
        self.assertIn("Manual keys", html)
        self.assertIn('id="research-tab"', html)
        self.assertIn("Research Terminal Beta", html)
        self.assertIn('id="research-terminal"', html)
        self.assertIn("function loadResearchState", html)
        self.assertIn('"/api/research/servers"', html)
        self.assertIn('"/api/research/runs"', html)
        self.assertIn('id="research-project-chat"', html)
        self.assertIn("function sendResearchProjectMessage", html)
        self.assertIn('"/api/research/projects/chat"', html)

    def test_mobile_pairing_route_returns_qr_payload_from_loopback(self):
        from agent_console import server

        with patch.dict(
            server.os.environ,
            {
                "CLIDECK_MOBILE_TOKEN": "secret-token",
                "CLIDECK_SERVER_HOST": "0.0.0.0",
                "CLIDECK_SERVER_PORT": "7878",
                "CLIDECK_SERVER_NAME": "Desk",
            },
            clear=False,
        ), patch("agent_console.mobile.lan_ip_candidates", return_value=["192.168.1.20"]):
            response = TestClient(server.create_app(), client=("127.0.0.1", 12345)).get("/api/mobile/pairing")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["host"], "192.168.1.20")
        self.assertEqual(data["port"], 7878)
        self.assertEqual(data["token_preview"], "secr...oken")
        self.assertEqual(data["name"], "Desk")
        self.assertIn("clideck://pair?", data["uri"])
        self.assertTrue(data["qr_svg"].startswith("data:image/svg+xml;base64,"))

    def test_non_loopback_mobile_api_requires_token(self):
        from agent_console import server

        with patch.dict(
            server.os.environ,
            {
                "CLIDECK_MOBILE_TOKEN": "secret-token",
                "CLIDECK_SERVER_HOST": "0.0.0.0",
                "CLIDECK_SERVER_PORT": "7878",
            },
            clear=False,
        ):
            client = TestClient(server.create_app(), client=("192.168.1.42", 12345))
            unauthorized = client.get("/api/mobile/ping")
            authorized = client.get("/api/mobile/ping", headers={"Authorization": "Bearer secret-token"})

        self.assertEqual(unauthorized.status_code, 401)
        self.assertEqual(authorized.status_code, 200)
        self.assertTrue(authorized.json()["ok"])

    def test_session_page_serves_spa_html(self):
        from agent_console import server

        response = TestClient(server.create_app()).get("/sessions/local-codex-session")

        self.assertEqual(response.status_code, 200)
        self.assertIn("CliDeck", response.text)
        self.assertIn('id="root"', response.text)
        self.assertIn('src="/static/app/assets/', response.text)
        self.assertNotIn("__CLIDECK_RUNTIME_BASE__", response.text)

    def test_spa_routes_and_classic_rollback_are_available(self):
        from agent_console import server

        client = TestClient(server.create_app())
        for path in ("/", "/infrastructure", "/research", "/research/project-one"):
            response = client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertIn('id="root"', response.text, path)

        classic = client.get("/classic")
        self.assertEqual(classic.status_code, 200)
        self.assertIn('id="session-page"', classic.text)

    def test_spa_index_uses_mounted_root_path_for_assets_and_api_base(self):
        from agent_console import server

        response = TestClient(server.create_app(), root_path="/agent-console").get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn('window.__CLIDECK_BASE__ = "/agent-console"', response.text)
        self.assertIn('src="/agent-console/static/app/assets/', response.text)
        self.assertNotIn("__CLIDECK_RUNTIME_BASE__", response.text)

    def test_research_servers_crud_does_not_return_password(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            servers_path = Path(tmp) / "servers.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = servers_path
            client = TestClient(app)

            created = client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "password": "secret",
                    "remote_cwd": "/repo",
                    "tags": ["idea"],
                    "permission_inherits_project": True,
                },
            )
            listed = client.get("/api/research/servers")
            deleted = client.delete("/api/research/servers/gpu-a")

        self.assertEqual(created.status_code, 200)
        self.assertTrue(created.json()["server"]["has_password"])
        self.assertTrue(created.json()["server"]["permission_inherits_project"])
        self.assertNotIn("password", created.json()["server"])
        self.assertEqual(listed.json()["servers"][0]["id"], "gpu-a")
        self.assertTrue(listed.json()["servers"][0]["permission_inherits_project"])
        self.assertEqual(deleted.json()["servers"], [])

    def test_research_project_registry_binds_one_project_per_local_folder(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first_root = root / "paper-a"
            second_root = root / "paper-b"
            first_root.mkdir()
            second_root.mkdir()
            app = server.create_app()
            app.state.agent_console.research_state_path = root / "state.json"
            app.state.agent_console.research_runs_dir = root / "runs"
            client = TestClient(app)

            first = client.post(
                "/api/research/projects",
                json={"title": "Paper A exploration", "local_root": str(first_root)},
            )
            duplicate = client.post(
                "/api/research/projects",
                json={"title": "Different title", "local_root": str(first_root)},
            )
            second = client.post(
                "/api/research/projects",
                json={"title": "Paper B exploration", "local_root": str(second_root)},
            )
            listed = client.get("/api/research/projects")
            detail = client.get(f"/api/research/projects/{first.json()['project']['id']}")

        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.json()["created"])
        self.assertEqual(first.json()["workspace"]["local_root"], str(first_root))
        self.assertFalse(duplicate.json()["created"])
        self.assertEqual(duplicate.json()["project"]["id"], first.json()["project"]["id"])
        self.assertNotEqual(second.json()["project"]["id"], first.json()["project"]["id"])
        self.assertEqual(len(listed.json()["projects"]), 2)
        self.assertEqual(detail.json()["project"]["title"], "Paper A exploration")
        self.assertEqual(detail.json()["workspace"]["local_root"], str(first_root))
        self.assertIsNone(detail.json()["run"])
        self.assertEqual(detail.json()["messages"], [])

    def test_research_overnight_defaults_start_status_and_stop_are_persistent(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchRun, save_research_project, save_research_run

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = server.create_app()
            app.state.agent_console.research_state_path = root / "state.json"
            app.state.agent_console.research_runs_dir = root / "runs"
            save_research_run(
                ResearchRun(id="rt-night", title="Night run", objective="Explore overnight"),
                app.state.agent_console.research_state_path,
            )
            save_research_project(
                ResearchProject(id="night", title="Night", active_run_id="rt-night"),
                app.state.agent_console.research_state_path,
            )
            client = TestClient(app)

            defaults = client.post(
                "/api/research/overnight/defaults",
                json={"duration_hours": 9, "max_iterations": 30, "poll_interval_seconds": 45},
            )
            started = client.post("/api/research/projects/night/overnight/start", json={})
            status = client.get("/api/research/projects/night/overnight")
            stopped = client.post("/api/research/projects/night/overnight/stop", json={})
            project = client.get("/api/research/projects/night").json()["project"]

        self.assertEqual(defaults.status_code, 200)
        self.assertEqual(defaults.json()["policy"]["duration_hours"], 9.0)
        self.assertEqual(started.status_code, 200)
        self.assertEqual(started.json()["session"]["status"], "running")
        self.assertEqual(started.json()["session"]["policy"]["max_iterations"], 30)
        self.assertEqual(status.json()["session"]["id"], started.json()["session"]["id"])
        self.assertEqual(stopped.json()["session"]["status"], "stopped")
        self.assertEqual(stopped.json()["session"]["stop_reason"], "stopped_by_user")
        self.assertEqual(project["orchestration_mode"], "budgeted_auto")

    def test_research_overnight_tick_starts_same_aris_manager_without_rule_actions(self):
        from agent_console import server
        from agent_console.app_server import AppServerResult
        from agent_console.research import (
            LocalWorkspace,
            OvernightPolicy,
            OvernightSession,
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            load_project_events,
            load_research_messages,
            save_local_workspace,
            save_overnight_session,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f6400-1111-7111-8111-111111111111"

        class FakeAppServer:
            def __init__(self):
                self.started_turns = []

            def terminal_turn(self, candidate_thread_id, turn_id):
                return None

            def read_turn(self, candidate_thread_id, turn_id):
                return None

            def active_turn(self, candidate_thread_id):
                return None

            def resume_thread(self, candidate_thread_id, *, cwd=None, path=None):
                self.resumed = (candidate_thread_id, cwd, path)
                return candidate_thread_id

            def start_turn(self, candidate_thread_id, text, **options):
                self.started_turns.append((candidate_thread_id, text, options))
                return AppServerResult(
                    mode="app-server",
                    thread_id=candidate_thread_id,
                    turn_id="turn-overnight-1",
                )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace_root = root / "workspace"
            workspace_root.mkdir()
            app = server.create_app()
            app.state.agent_console.research_state_path = root / "state.json"
            app.state.agent_console.research_runs_dir = root / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            save_research_run(
                ResearchRun(
                    id="rt-night",
                    title="Night run",
                    objective="Explore overnight",
                    permission_profile="full_auto_within_budget",
                ),
                app.state.agent_console.research_state_path,
            )
            workspace = save_local_workspace(
                LocalWorkspace(id="ws-night", project_id="night", local_root=str(workspace_root)),
                app.state.agent_console.research_state_path,
            )
            save_research_project(
                ResearchProject(
                    id="night",
                    title="Night",
                    active_run_id="rt-night",
                    orchestration_mode="budgeted_auto",
                    local_workspace_id=workspace.id,
                    aris_manager_thread_id=thread_id,
                ),
                app.state.agent_console.research_state_path,
            )
            session = save_overnight_session(
                OvernightSession(
                    id="night-session",
                    project_id="night",
                    policy=OvernightPolicy(max_actions_per_tick=1),
                    ends_at="2099-01-01T00:00:00Z",
                ),
                app.state.agent_console.research_state_path,
            )

            with (
                patch.object(
                    server,
                    "_project_memory_payload",
                    return_value={
                        "memory": {
                            "loop_engine": {
                                "standard_actions": [
                                    {
                                        "action": "monitor",
                                        "title": "Monitor experiments",
                                        "reason": "an experiment is running",
                                        "risk": "low",
                                    }
                                ]
                            }
                        }
                    },
                ),
                patch.object(server, "_execute_research_chat_action") as execute,
            ):
                updated = server._run_overnight_tick(app, session)
            events = load_project_events("night", app.state.agent_console.research_state_path)
            messages = load_research_messages("rt-night", app.state.agent_console.research_runs_dir)

        self.assertEqual(updated.status, "running")
        self.assertEqual(updated.iteration, 0)
        self.assertEqual(updated.last_action, "aris_manager")
        self.assertEqual(updated.consecutive_failures, 0)
        self.assertEqual(app.state.agent_console.codex_app_server.started_turns[0][0], thread_id)
        self.assertIn(
            "Continue this same research conversation autonomously",
            app.state.agent_console.codex_app_server.started_turns[0][1],
        )
        self.assertIn("overnight_manager_turn_requested", {event.type for event in events})
        self.assertIn("manager_turn_started", {event.type for event in events})
        self.assertEqual(messages, [])
        execute.assert_not_called()

    def test_research_overnight_tick_waits_for_running_manager_without_consuming_iteration(self):
        from agent_console import server
        from agent_console.app_server import AppServerResult
        from agent_console.research import (
            LocalWorkspace,
            OvernightSession,
            ResearchProject,
            ResearchRun,
            save_local_workspace,
            save_overnight_session,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f6400-2222-7222-8222-222222222222"
        turn_id = "turn-running"

        class FakeAppServer:
            def __init__(self):
                self.started_turns = []

            def terminal_turn(self, candidate_thread_id, candidate_turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": candidate_turn_id,
                    "status": "inProgress",
                    "items": [],
                }

            def read_turn(self, candidate_thread_id, candidate_turn_id):
                return self.terminal_turn(candidate_thread_id, candidate_turn_id)

            def active_turn(self, candidate_thread_id):
                return turn_id

            def resume_thread(self, candidate_thread_id, *, cwd=None, path=None):
                return candidate_thread_id

            def start_turn(self, candidate_thread_id, text, **options):
                self.started_turns.append((candidate_thread_id, text, options))
                return AppServerResult(mode="app-server", thread_id=candidate_thread_id, turn_id="duplicate-turn")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace_root = root / "workspace"
            workspace_root.mkdir()
            app = server.create_app()
            app.state.agent_console.research_state_path = root / "state.json"
            app.state.agent_console.research_runs_dir = root / "runs"
            fake = FakeAppServer()
            app.state.agent_console.codex_app_server = fake
            save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), root / "state.json")
            workspace = save_local_workspace(
                LocalWorkspace(id="ws-night", project_id="night", local_root=str(workspace_root)), root / "state.json"
            )
            save_research_project(
                ResearchProject(
                    id="night",
                    title="Night",
                    active_run_id="rt-night",
                    local_workspace_id=workspace.id,
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id=turn_id,
                ),
                root / "state.json",
            )
            session = save_overnight_session(
                OvernightSession(id="night-session", project_id="night", ends_at="2099-01-01T00:00:00Z"),
                root / "state.json",
            )

            updated = server._run_overnight_tick(app, session)

        self.assertEqual(updated.iteration, 0)
        self.assertEqual(updated.no_progress_rounds, 0)
        self.assertEqual(updated.last_action, "aris_manager")
        self.assertEqual(fake.started_turns, [])

    def test_research_overnight_tick_audits_orphaned_manager_without_frontend_polling(self):
        from agent_console import server
        from agent_console.research import (
            OvernightSession,
            ResearchProject,
            ResearchRun,
            save_overnight_session,
            save_research_project,
            save_research_run,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            run = save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            project = save_research_project(
                ResearchProject(
                    id="night",
                    title="Night",
                    active_run_id=run.id,
                    aris_manager_thread_id="thread-old",
                    aris_manager_last_turn_id="turn-orphaned",
                ),
                state_path,
            )
            session = save_overnight_session(
                OvernightSession(id="night-session", project_id=project.id, ends_at="2099-01-01T00:00:00Z"),
                state_path,
            )

            with (
                patch.object(server, "_research_manager_active_turn_id", return_value=None) as audit,
                patch.object(
                    server,
                    "_reconcile_research_manager",
                    return_value={"status": "failed", "terminal_error": "orphaned turn"},
                ),
            ):
                server._run_overnight_tick(app, session)

        audit.assert_called_once_with(app, project)

    def test_research_overnight_reconciles_manager_round_then_executes_persisted_action(self):
        from agent_console import server
        from agent_console.research import (
            OvernightPolicy,
            OvernightSession,
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            append_project_event,
            load_project_actions,
            load_project_events,
            load_research_messages,
            save_overnight_session,
            save_project_action,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f6400-3333-7333-8333-333333333333"
        turn_id = "turn-completed"
        manager_payload = {
            "assistant_summary": "The latest evidence is incomplete, so I will monitor the active experiment.",
            "manager_stage": "running",
            "workflow_phase": "experiment_bridge",
            "workflow_gate": "monitor_experiment",
            "resource_binding_decisions": [],
            "plan_operations": [],
            "actions": [
                {
                    "action": "monitor",
                    "title": "Monitor active experiment",
                    "reason": "Fresh execution evidence is required before replanning.",
                    "server_id": None,
                    "shard_id": None,
                    "risk": "low",
                    "requires_confirmation": False,
                    "safe_auto": True,
                    "plan_operations": [],
                }
            ],
            "local_work": None,
        }

        class FakeAppServer:
            def terminal_turn(self, candidate_thread_id, candidate_turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": candidate_turn_id,
                    "status": "completed",
                    "items": [
                        {
                            "type": "agentMessage",
                            "id": "agent-completed",
                            "text": json.dumps(manager_payload),
                        }
                    ],
                }

            def read_turn(self, candidate_thread_id, candidate_turn_id):
                return self.terminal_turn(candidate_thread_id, candidate_turn_id)

            def active_turn(self, candidate_thread_id):
                return None

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path = root / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = root / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            save_research_project(
                ResearchProject(
                    id="night",
                    title="Night",
                    active_run_id="rt-night",
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id=turn_id,
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-night",
                    project_id="night",
                    run_id="rt-night",
                    type="overnight_manager_turn_requested",
                    source="overnight_worker",
                    subject_id="night-session",
                    payload={"session_id": "night-session"},
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-manager-started",
                    project_id="night",
                    run_id="rt-night",
                    type="manager_turn_started",
                    source="codex_controller",
                    subject_id=turn_id,
                    payload={"thread_id": thread_id, "turn_id": turn_id, "source_user_event_id": "evt-night"},
                ),
                state_path,
            )
            session = save_overnight_session(
                OvernightSession(
                    id="night-session",
                    project_id="night",
                    policy=OvernightPolicy(max_actions_per_tick=1),
                    ends_at="2099-01-01T00:00:00Z",
                ),
                state_path,
            )

            first = server._run_overnight_tick(app, session)
            pending = load_project_actions("night", state_path, include_terminal=False)

            def complete_action(app_arg, project, action, payload):
                self.assertEqual(action.status, "running")
                self.assertIn("overnight_attempt_id", action.payload)
                completed = save_project_action(
                    replace(action, status="completed", result={"monitored": True}),
                    state_path,
                )
                return completed, {"monitored": True}

            with patch.object(server, "_execute_research_chat_action", side_effect=complete_action) as execute:
                second = server._run_overnight_tick(app, first)
            actions = load_project_actions("night", state_path)
            events = load_project_events("night", state_path)
            messages = load_research_messages("rt-night", root / "runs")

        self.assertEqual(first.iteration, 1)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0].action, "monitor")
        self.assertEqual(second.iteration, 1)
        self.assertEqual(actions[-1].status, "completed")
        self.assertEqual(
            len([event for event in events if event.type == "overnight_manager_round_completed"]),
            1,
        )
        self.assertEqual(messages[-1]["text"], manager_payload["assistant_summary"])
        execute.assert_called_once()

    def test_research_overnight_rejects_followup_action_without_manager_plan(self):
        from agent_console import server
        from agent_console.research import (
            OvernightSession,
            ResearchAction,
            ResearchProject,
            ResearchRun,
            load_project_actions,
            save_project_action,
            save_research_project,
            save_research_run,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            project = save_research_project(
                ResearchProject(id="night", title="Night", active_run_id="rt-night"),
                state_path,
            )
            action = save_project_action(
                ResearchAction(
                    id="action-followup",
                    project_id="night",
                    run_id="rt-night",
                    action="plan_followups",
                    title="Plan another experiment",
                    reason="Analyze the latest evidence",
                    status="pending",
                    shard_id="shard-analyzed",
                    payload={},
                ),
                state_path,
            )
            session = OvernightSession(
                id="night-session",
                project_id="night",
                ends_at="2099-01-01T00:00:00Z",
            )

            with patch.object(server, "_execute_research_chat_action") as execute:
                results = server._execute_overnight_actions(app, project, session, [action])
            stored = load_project_actions("night", state_path)[0]

        self.assertEqual(results[0]["status"], "failed")
        self.assertIn("ARIS Manager plan_operations are required", results[0]["error"])
        self.assertEqual(stored.status, "failed")
        self.assertNotIn("fallback_template", json.dumps(results))
        execute.assert_not_called()

    def test_research_overnight_serialized_tick_skips_busy_project_lock(self):
        from agent_console import server
        from agent_console.research import OvernightSession

        class BusyLock:
            def __init__(self):
                self.released = False

            def acquire(self, blocking=True):
                self.blocking = blocking
                return False

            def release(self):
                self.released = True

        app = server.create_app()
        session = OvernightSession(
            id="night-session",
            project_id="night",
            ends_at="2099-01-01T00:00:00Z",
        )
        busy = BusyLock()

        with (
            patch.object(server, "_research_manager_project_lock", return_value=busy),
            patch.object(server, "_run_overnight_tick") as run_tick,
        ):
            ran = server._run_overnight_tick_serialized(app, session)

        self.assertFalse(ran)
        self.assertFalse(busy.blocking)
        self.assertFalse(busy.released)
        run_tick.assert_not_called()

    def test_research_overnight_pending_actions_require_reconciled_manager_provenance(self):
        from agent_console import server
        from agent_console.research import (
            ProjectEvent,
            ResearchAction,
            ResearchProject,
            ResearchRun,
            append_project_event,
            save_project_action,
            save_research_project,
            save_research_run,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            project = save_research_project(
                ResearchProject(id="night", title="Night", active_run_id="rt-night"),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-manager",
                    project_id="night",
                    run_id="rt-night",
                    type="manager_reconciled",
                    source="codex_controller",
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-chat",
                    project_id="night",
                    run_id="rt-night",
                    type="user_message",
                    source="chat",
                ),
                state_path,
            )
            for action_id, source_event_id in (
                ("manager-action", "evt-manager"),
                ("chat-action", "evt-chat"),
                ("orphan-action", None),
            ):
                save_project_action(
                    ResearchAction(
                        id=action_id,
                        project_id="night",
                        run_id="rt-night",
                        action="monitor",
                        title=action_id,
                        source_event_id=source_event_id,
                    ),
                    state_path,
                )

            pending = server._pending_overnight_actions(app, project)

        self.assertEqual([action.id for action in pending], ["manager-action"])

    def test_research_overnight_action_shards_come_only_from_its_manager_patch(self):
        from agent_console import server
        from agent_console.research import (
            PlanPatch,
            ProjectEvent,
            ResearchAction,
            ResearchProject,
            ResearchRun,
            append_project_event,
            save_plan_patch,
            save_research_project,
            save_research_run,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            project = save_research_project(
                ResearchProject(id="night", title="Night", active_run_id="rt-night"),
                state_path,
            )
            save_plan_patch(
                PlanPatch(
                    id="patch-manager",
                    project_id="night",
                    run_id="rt-night",
                    source_event_id="evt-manager",
                    operations=[
                        {"op": "create_or_update_shard", "shard": {"id": "patch-shard"}},
                        {"op": "update_intent", "path": "/direction", "value": "continue"},
                    ],
                    status="applied",
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-manager",
                    project_id="night",
                    run_id="rt-night",
                    type="manager_reconciled",
                    source="codex_controller",
                    payload={"patch_id": "patch-manager"},
                ),
                state_path,
            )
            action = ResearchAction(
                id="action-schedule",
                project_id="night",
                run_id="rt-night",
                action="schedule",
                title="Schedule manager shards",
                source_event_id="evt-manager",
                shard_id="explicit-shard",
            )

            allowed = server._overnight_action_shard_ids(app, project, action)

        self.assertEqual(allowed, {"explicit-shard", "patch-shard"})

    def test_research_overnight_auto_dispatch_ignores_unrelated_schedulable_shards(self):
        from agent_console import server
        from agent_console.research import (
            OvernightSession,
            ResearchProject,
            ResearchRun,
            ResearchServer,
            ResearchShard,
            append_project_event,
            SchedulerDecision,
            save_research_project,
            save_research_run,
            save_research_shards,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            run = save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            project = save_research_project(
                ResearchProject(id="night", title="Night", active_run_id=run.id),
                state_path,
            )
            save_research_shards(
                run.id,
                [
                    ResearchShard(id="manager-shard", run_id=run.id, title="Manager", phase="experiment_bridge"),
                    ResearchShard(id="legacy-shard", run_id=run.id, title="Legacy", phase="experiment_bridge"),
                ],
                state_path,
            )
            research_server = ResearchServer(id="gpu-a", label="GPU A", ssh="user@gpu-a")
            decisions = [
                SchedulerDecision(shard_id="manager-shard", decision="ready", server_id="gpu-a"),
                SchedulerDecision(shard_id="legacy-shard", decision="ready", server_id="gpu-a"),
            ]
            session = OvernightSession(id="night-session", project_id="night", ends_at="2099-01-01T00:00:00Z")

            with (
                patch.object(server, "load_research_servers", return_value=[research_server]),
                patch.object(server, "schedule_research_shards", return_value=decisions),
                patch.object(server, "_dispatch_research_shard", return_value={"started": True}) as dispatch,
            ):
                results = server._auto_dispatch_overnight_shards(
                    app,
                    project,
                    session,
                    allowed_shard_ids={"manager-shard"},
                )

        self.assertEqual([row["shard_id"] for row in results], ["manager-shard"])
        self.assertEqual(dispatch.call_count, 1)
        self.assertEqual(dispatch.call_args.args[2], "manager-shard")

    def test_research_overnight_auto_dispatches_already_assigned_ready_shard(self):
        from agent_console import server
        from agent_console.research import (
            OvernightSession,
            ResearchProject,
            ResearchRun,
            ResearchServer,
            ResearchShard,
            save_research_project,
            save_research_run,
            save_research_shards,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            run = save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            project = save_research_project(
                ResearchProject(id="night", title="Night", active_run_id=run.id),
                state_path,
            )
            save_research_shards(
                run.id,
                [
                    ResearchShard(
                        id="manager-shard",
                        run_id=run.id,
                        title="Manager",
                        phase="experiment_bridge",
                        status="ready",
                        server_id="gpu-a",
                        remote_cwd="/workspace/repro",
                    )
                ],
                state_path,
            )
            research_server = ResearchServer(id="gpu-a", label="GPU A", ssh="user@gpu-a")
            session = OvernightSession(id="night-session", project_id="night", ends_at="2099-01-01T00:00:00Z")

            with (
                patch.object(server, "load_research_servers", return_value=[research_server]),
                patch.object(server, "schedule_research_shards", return_value=[]),
                patch.object(server, "_dispatch_research_shard", return_value={"started": True}) as dispatch,
            ):
                results = server._auto_dispatch_overnight_shards(
                    app,
                    project,
                    session,
                    allowed_shard_ids={"manager-shard"},
                )

        self.assertEqual(results[0]["status"], "dispatched")
        dispatch.assert_called_once()

    def test_research_overnight_stops_action_batch_after_dispatch(self):
        from agent_console import server
        from agent_console.research import OvernightSession, ResearchAction, ResearchProject

        app = server.create_app()
        project = ResearchProject(id="night", title="Night", active_run_id="rt-night")
        session = OvernightSession(id="night-session", project_id="night", ends_at="2099-01-01T00:00:00Z")
        actions = [
            ResearchAction(id="schedule", project_id="night", run_id="rt-night", action="schedule", title="Schedule"),
            ResearchAction(id="collect", project_id="night", run_id="rt-night", action="collect_artifacts", title="Collect"),
        ]

        def complete_action(app_arg, project_arg, action, payload):
            return replace(action, status="completed"), {"ok": True}

        with (
            patch.object(server, "save_project_action", side_effect=lambda action, path: action),
            patch.object(server, "_execute_research_chat_action", side_effect=complete_action) as execute,
            patch.object(
                server,
                "_auto_dispatch_overnight_shards",
                return_value=[{"shard_id": "manager-shard", "server_id": "gpu-a", "status": "dispatched"}],
            ),
        ):
            results = server._execute_overnight_actions(app, project, session, actions)

        self.assertEqual(len(results), 1)
        self.assertEqual(execute.call_count, 1)

    def test_research_overnight_delegates_manager_binding_confirmation(self):
        from agent_console import server
        from agent_console.research import OvernightSession, ResearchAction, ResearchProject

        app = server.create_app()
        project = ResearchProject(id="night", title="Night", active_run_id="rt-night")
        session = OvernightSession(id="night-session", project_id="night", ends_at="2099-01-01T00:00:00Z")
        action = ResearchAction(
            id="confirm-binding",
            project_id="night",
            run_id="rt-night",
            action="confirm_resource_binding",
            title="Confirm binding",
            payload={"selected_candidate_id": "code-selected"},
        )

        def complete_action(app_arg, project_arg, claimed, payload):
            self.assertEqual(payload["code_candidate_id"], "code-selected")
            self.assertEqual(payload["confirmation_source"], "codex_controller")
            return replace(claimed, status="completed"), {"ok": True}

        with (
            patch.object(server, "save_project_action", side_effect=lambda saved, path: saved),
            patch.object(server, "_execute_research_chat_action", side_effect=complete_action) as execute,
            patch.object(server, "_auto_dispatch_overnight_shards", return_value=[]),
        ):
            results = server._execute_overnight_actions(app, project, session, [action])

        self.assertEqual(results[0]["status"], "completed")
        execute.assert_called_once()

    def test_research_manager_compact_state_exposes_running_overnight_attempts(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchRun

        app = server.create_app()
        project = ResearchProject(id="night", title="Night", active_run_id="rt-night")
        run = ResearchRun(id="rt-night", title="Night", objective="Continue")
        memory = {
            "memory": {
                "action_ledger": [
                    {
                        "id": "action-running",
                        "action": "schedule",
                        "title": "Launch experiment",
                        "status": "running",
                        "shard_id": "shard-a",
                        "overnight_attempt_id": "night-session:action-running",
                    }
                ]
            }
        }

        with patch.object(server, "_project_memory_payload", return_value=memory):
            state = server._compact_aris_manager_state(app, project, run)

        self.assertEqual(state["running_actions"][0]["id"], "action-running")
        self.assertEqual(
            state["running_actions"][0]["overnight_attempt_id"],
            "night-session:action-running",
        )

    def test_research_manager_scheduling_uses_controller_round_resource_ttl(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchRun, save_research_run

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            run = save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            project = ResearchProject(id="night", title="Night", active_run_id=run.id)

            with (
                patch.object(server, "latest_resource_snapshots", return_value=[]) as snapshots,
                patch.object(server, "schedule_research_shards", return_value=[]),
                patch.object(server, "_project_memory_payload", return_value={"memory": {"analysis_memory": []}}),
                patch.object(server, "build_research_next_actions", return_value=[]),
            ):
                server._aris_manager_suggested_next_actions(app, project)

        snapshots.assert_called_once_with(
            state_path,
            ttl_seconds=server.RESEARCH_RESOURCE_SNAPSHOT_TTL_SECONDS,
        )
        self.assertEqual(server.RESEARCH_RESOURCE_SNAPSHOT_TTL_SECONDS, 600)

    def test_research_overnight_completed_manager_with_invalid_output_fails_once(self):
        from agent_console import server
        from agent_console.research import (
            OvernightSession,
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            append_project_event,
            load_project_events,
            save_overnight_session,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f6400-4444-7444-8444-444444444444"
        turn_id = "turn-invalid"

        class FakeAppServer:
            def terminal_turn(self, candidate_thread_id, candidate_turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": candidate_turn_id,
                    "status": "completed",
                    "items": [{"type": "agentMessage", "id": "bad-output", "text": "not structured JSON"}],
                }

            def read_turn(self, candidate_thread_id, candidate_turn_id):
                return self.terminal_turn(candidate_thread_id, candidate_turn_id)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path = root / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = root / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            save_research_project(
                ResearchProject(
                    id="night",
                    title="Night",
                    active_run_id="rt-night",
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id=turn_id,
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-legacy-manager-summary",
                    project_id="night",
                    run_id="rt-night",
                    type="manager_reconciled",
                    source="codex_controller",
                    subject_id="legacy-output",
                    payload={"assistant_summary": "A summary from an older manager turn."},
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-manager-started",
                    project_id="night",
                    run_id="rt-night",
                    type="manager_turn_started",
                    source="codex_controller",
                    subject_id=turn_id,
                    payload={"thread_id": thread_id, "turn_id": turn_id, "source_user_event_id": "evt-night"},
                ),
                state_path,
            )
            session = save_overnight_session(
                OvernightSession(id="night-session", project_id="night", ends_at="2099-01-01T00:00:00Z"),
                state_path,
            )

            updated = server._run_overnight_tick(app, session)
            events = load_project_events("night", state_path)

        self.assertEqual(updated.consecutive_failures, 1)
        self.assertIn("valid structured ARIS response", updated.last_error)
        self.assertEqual(len([event for event in events if event.type == "manager_turn_failed"]), 1)
        self.assertEqual(len([event for event in events if event.type == "overnight_manager_round_completed"]), 1)

    def test_research_overnight_does_not_count_preexisting_normal_manager_turn(self):
        from agent_console import server
        from agent_console.research import (
            OvernightSession,
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            append_project_event,
            load_project_events,
            save_overnight_session,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f6400-7777-7777-8777-777777777777"
        turn_id = "turn-normal-before-night"
        manager_payload = {
            "assistant_summary": "The normal conversation turn is already complete.",
            "manager_stage": "project_status",
            "workflow_phase": "reproduction",
            "workflow_gate": "bind_workspace",
            "resource_binding_decisions": [],
            "plan_operations": [],
            "actions": [],
            "local_work": None,
        }

        class FakeAppServer:
            def terminal_turn(self, candidate_thread_id, candidate_turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": candidate_turn_id,
                    "status": "completed",
                    "items": [
                        {
                            "type": "agentMessage",
                            "id": "normal-manager-output",
                            "text": json.dumps(manager_payload),
                        }
                    ],
                }

            def read_turn(self, candidate_thread_id, candidate_turn_id):
                return self.terminal_turn(candidate_thread_id, candidate_turn_id)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path = root / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = root / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            save_research_project(
                ResearchProject(
                    id="night",
                    title="Night",
                    active_run_id="rt-night",
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id=turn_id,
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-normal-user",
                    project_id="night",
                    run_id="rt-night",
                    type="user_message",
                    source="chat",
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-normal-manager-started",
                    project_id="night",
                    run_id="rt-night",
                    type="manager_turn_started",
                    source="codex_controller",
                    subject_id=turn_id,
                    payload={
                        "thread_id": thread_id,
                        "turn_id": turn_id,
                        "source_user_event_id": "evt-normal-user",
                    },
                ),
                state_path,
            )
            session = save_overnight_session(
                OvernightSession(id="night-session", project_id="night", ends_at="2099-01-01T00:00:00Z"),
                state_path,
            )

            updated = server._run_overnight_tick(app, session)
            events = load_project_events("night", state_path)

        self.assertEqual(updated.iteration, 0)
        self.assertEqual(len([event for event in events if event.type == "overnight_manager_round_completed"]), 1)

    def test_research_overnight_monitors_active_shards_before_starting_next_manager_round(self):
        from agent_console import server
        from agent_console.research import (
            OvernightSession,
            ProjectEvent,
            ResearchAction,
            ResearchProject,
            ResearchRun,
            ResearchShard,
            append_project_event,
            save_overnight_session,
            save_project_action,
            save_research_project,
            save_research_run,
            save_research_shards,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            run = save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            project = save_research_project(
                ResearchProject(id="night", title="Night", active_run_id=run.id),
                state_path,
            )
            save_research_shards(
                run.id,
                [ResearchShard(id="running-shard", run_id=run.id, title="Running", phase="experiment_bridge", status="running")],
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-manager",
                    project_id="night",
                    run_id=run.id,
                    type="manager_reconciled",
                    source="codex_controller",
                ),
                state_path,
            )
            save_project_action(
                ResearchAction(
                    id="collect-running-shard",
                    project_id="night",
                    run_id=run.id,
                    action="collect_artifacts",
                    title="Collect after completion",
                    shard_id="running-shard",
                    source_event_id="evt-manager",
                ),
                state_path,
            )
            session = save_overnight_session(
                OvernightSession(id="night-session", project_id="night", ends_at="2099-01-01T00:00:00Z"),
                state_path,
            )

            with (
                patch.object(server, "_monitor_research_project", return_value={"reconciled_shards": 0}) as monitor,
                patch.object(server, "_execute_overnight_actions", return_value=[]) as execute,
                patch.object(server, "_start_overnight_manager_turn") as start_manager,
            ):
                updated = server._run_overnight_tick(app, session)

        self.assertEqual(updated.iteration, 0)
        self.assertEqual(updated.last_action, "monitor")
        monitor.assert_called_once_with(app, project, None)
        execute.assert_not_called()
        start_manager.assert_not_called()

    def test_research_overnight_worker_exception_does_not_consume_scientific_iteration(self):
        from agent_console import server
        from agent_console.research import OvernightSession, load_overnight_sessions, save_overnight_session

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            session = save_overnight_session(
                OvernightSession(id="night-session", project_id="night", ends_at="2099-01-01T00:00:00Z"),
                state_path,
            )

            with patch.object(server, "_run_overnight_tick", side_effect=RuntimeError("worker crashed")):
                ran = server._run_overnight_tick_serialized(app, session)
            stored = load_overnight_sessions(state_path)[0]

        self.assertTrue(ran)
        self.assertEqual(stored.iteration, 0)
        self.assertEqual(stored.consecutive_failures, 1)
        self.assertEqual(stored.last_error, "worker crashed")

    def test_research_overnight_successful_manager_start_preserves_failure_streak(self):
        from agent_console import server
        from agent_console.research import (
            OvernightSession,
            ResearchProject,
            ResearchRun,
            save_overnight_session,
            save_research_project,
            save_research_run,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            save_research_project(
                ResearchProject(id="night", title="Night", active_run_id="rt-night"),
                state_path,
            )
            session = save_overnight_session(
                OvernightSession(
                    id="night-session",
                    project_id="night",
                    ends_at="2099-01-01T00:00:00Z",
                    consecutive_failures=2,
                ),
                state_path,
            )

            with patch.object(server, "_start_overnight_manager_turn", return_value=("started", None)):
                updated = server._run_overnight_tick(app, session)

        self.assertEqual(updated.status, "running")
        self.assertEqual(updated.consecutive_failures, 2)

    def test_research_overnight_does_not_duplicate_unresolved_manager_turn_request(self):
        from agent_console import server
        from agent_console.research import (
            OvernightSession,
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            append_project_event,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            project = ResearchProject(id="night", title="Night", active_run_id="rt-night")
            run = ResearchRun(id="rt-night", title="Night", objective="Continue")
            session = OvernightSession(id="night-session", project_id="night", ends_at="2099-01-01T00:00:00Z")
            append_project_event(
                ProjectEvent(
                    id="evt-unresolved-request",
                    project_id="night",
                    run_id="rt-night",
                    type="overnight_manager_turn_requested",
                    source="overnight_worker",
                    subject_id=session.id,
                    payload={"session_id": session.id},
                ),
                state_path,
            )

            with patch.object(server, "_run_aris_manager_planner") as planner:
                status, error = server._start_overnight_manager_turn(app, project, run, session)

        self.assertEqual(status, "failed")
        self.assertIn("outcome is unknown", error)
        planner.assert_not_called()

    def test_research_overnight_records_manager_start_failure_for_safe_retry(self):
        from agent_console import server
        from agent_console.research import (
            OvernightSession,
            ResearchProject,
            ResearchRun,
            load_project_events,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            project = ResearchProject(id="night", title="Night", active_run_id="rt-night")
            run = ResearchRun(id="rt-night", title="Night", objective="Continue")
            session = OvernightSession(id="night-session", project_id="night", ends_at="2099-01-01T00:00:00Z")

            with patch.object(server, "_run_aris_manager_planner", return_value=(None, "start rejected")):
                status, error = server._start_overnight_manager_turn(app, project, run, session)
            events = load_project_events("night", state_path)

        self.assertEqual(status, "failed")
        self.assertEqual(error, "start rejected")
        self.assertEqual(
            len([event for event in events if event.type == "overnight_manager_turn_start_failed"]),
            1,
        )

    def test_research_overnight_accepts_manager_turn_that_completed_during_start(self):
        from agent_console import server
        from agent_console.research import (
            OvernightSession,
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            append_project_event,
            load_project_events,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            project = ResearchProject(id="night", title="Night", active_run_id="rt-night")
            run = ResearchRun(id="rt-night", title="Night", objective="Continue")
            session = OvernightSession(id="night-session", project_id="night", ends_at="2099-01-01T00:00:00Z")

            def completed_during_start(app_arg, project_arg, run_arg, event, message, *, enabled):
                append_project_event(
                    ProjectEvent(
                        id="evt-manager-started",
                        project_id=project_arg.id,
                        run_id=run_arg.id,
                        type="manager_turn_started",
                        source="codex_controller",
                        subject_id="turn-fast",
                        payload={
                            "source_user_event_id": event.id,
                            "thread_id": "thread-fast",
                            "turn_id": "turn-fast",
                        },
                    ),
                    state_path,
                )
                return {"_manager_turn_id": "turn-fast", "plan_operations": [], "actions": []}, None

            with patch.object(server, "_run_aris_manager_planner", side_effect=completed_during_start):
                status, error = server._start_overnight_manager_turn(app, project, run, session)
            events = load_project_events("night", state_path)

        self.assertEqual(status, "started")
        self.assertIsNone(error)
        self.assertEqual(
            len([event for event in events if event.type == "overnight_manager_turn_start_failed"]),
            0,
        )

    def test_research_overnight_failed_action_does_not_dispatch_its_shards(self):
        from agent_console import server
        from agent_console.research import (
            OvernightSession,
            ProjectEvent,
            ResearchAction,
            ResearchProject,
            ResearchRun,
            append_project_event,
            save_project_action,
            save_research_project,
            save_research_run,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            project = save_research_project(
                ResearchProject(id="night", title="Night", active_run_id="rt-night"),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-manager",
                    project_id="night",
                    run_id="rt-night",
                    type="manager_reconciled",
                    source="codex_controller",
                ),
                state_path,
            )
            action = save_project_action(
                ResearchAction(
                    id="action-schedule",
                    project_id="night",
                    run_id="rt-night",
                    action="schedule",
                    title="Schedule",
                    source_event_id="evt-manager",
                    shard_id="manager-shard",
                ),
                state_path,
            )
            session = OvernightSession(id="night-session", project_id="night", ends_at="2099-01-01T00:00:00Z")

            def fail_action(app_arg, project_arg, claimed, payload):
                failed = save_project_action(
                    replace(claimed, status="failed", error="schedule failed"),
                    state_path,
                )
                return failed, {"error": "schedule failed"}

            with (
                patch.object(server, "_execute_research_chat_action", side_effect=fail_action),
                patch.object(server, "_auto_dispatch_overnight_shards") as dispatch,
            ):
                results = server._execute_overnight_actions(app, project, session, [action])

        self.assertEqual(results[0]["status"], "failed")
        self.assertEqual(results[0]["dispatches"], [])
        dispatch.assert_not_called()

    def test_research_overnight_restores_session_counters_from_durable_round_claim(self):
        from agent_console import server
        from agent_console.research import (
            OvernightSession,
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            append_project_event,
            save_overnight_session,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f6400-5555-7555-8555-555555555555"
        turn_id = "turn-claimed"
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            save_research_project(
                ResearchProject(
                    id="night",
                    title="Night",
                    active_run_id="rt-night",
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id=turn_id,
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-round-claim",
                    project_id="night",
                    run_id="rt-night",
                    type="overnight_manager_round_completed",
                    source="overnight_worker",
                    subject_id=turn_id,
                    payload={
                        "session_id": "night-session",
                        "thread_id": thread_id,
                        "turn_id": turn_id,
                        "status": "reconciled",
                        "resulting_iteration": 3,
                        "resulting_consecutive_failures": 0,
                    },
                ),
                state_path,
            )
            session = save_overnight_session(
                OvernightSession(id="night-session", project_id="night", ends_at="2099-01-01T00:00:00Z"),
                state_path,
            )

            with patch.object(server, "_start_overnight_manager_turn", return_value=("started", None)):
                updated = server._run_overnight_tick(app, session)

        self.assertEqual(updated.iteration, 3)

    def test_research_overnight_stops_when_restored_claim_reaches_failure_limit(self):
        from agent_console import server
        from agent_console.research import (
            OvernightPolicy,
            OvernightSession,
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            append_project_event,
            save_overnight_session,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f6400-8888-7888-8888-888888888888"
        turn_id = "turn-failed-at-limit"
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            save_research_project(
                ResearchProject(
                    id="night",
                    title="Night",
                    active_run_id="rt-night",
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id=turn_id,
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-limit-claim",
                    project_id="night",
                    run_id="rt-night",
                    type="overnight_manager_round_completed",
                    source="overnight_worker",
                    subject_id=turn_id,
                    payload={
                        "session_id": "night-session",
                        "thread_id": thread_id,
                        "turn_id": turn_id,
                        "status": "failed",
                        "resulting_iteration": 0,
                        "resulting_consecutive_failures": 3,
                        "resulting_last_error": "invalid manager output",
                    },
                ),
                state_path,
            )
            session = save_overnight_session(
                OvernightSession(
                    id="night-session",
                    project_id="night",
                    policy=OvernightPolicy(max_consecutive_failures=3),
                    ends_at="2099-01-01T00:00:00Z",
                ),
                state_path,
            )

            with patch.object(server, "_start_overnight_manager_turn") as start_manager:
                updated = server._run_overnight_tick(app, session)

        self.assertEqual(updated.status, "failed")
        self.assertEqual(updated.stop_reason, "consecutive_failure_limit_reached")
        start_manager.assert_not_called()

    def test_research_overnight_stops_after_manager_no_progress_limit(self):
        from agent_console import server
        from agent_console.research import (
            OvernightPolicy,
            OvernightSession,
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            append_project_event,
            save_overnight_session,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f6400-9999-7999-8999-999999999999"
        turn_id = "turn-no-progress"
        manager_payload = {
            "assistant_summary": "No new action can be justified from the unchanged evidence.",
            "manager_stage": "analysis",
            "workflow_phase": "analysis",
            "workflow_gate": "replan",
            "resource_binding_decisions": [],
            "plan_operations": [],
            "actions": [],
            "local_work": None,
        }

        class FakeAppServer:
            def terminal_turn(self, candidate_thread_id, candidate_turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": candidate_turn_id,
                    "status": "completed",
                    "items": [
                        {
                            "type": "agentMessage",
                            "id": "no-progress-output",
                            "text": json.dumps(manager_payload),
                        }
                    ],
                }

            def read_turn(self, candidate_thread_id, candidate_turn_id):
                return self.terminal_turn(candidate_thread_id, candidate_turn_id)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path = root / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = root / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            save_research_project(
                ResearchProject(
                    id="night",
                    title="Night",
                    active_run_id="rt-night",
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id=turn_id,
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-no-progress-request",
                    project_id="night",
                    run_id="rt-night",
                    type="overnight_manager_turn_requested",
                    source="overnight_worker",
                    subject_id="night-session",
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-no-progress-started",
                    project_id="night",
                    run_id="rt-night",
                    type="manager_turn_started",
                    source="codex_controller",
                    subject_id=turn_id,
                    payload={
                        "thread_id": thread_id,
                        "turn_id": turn_id,
                        "source_user_event_id": "evt-no-progress-request",
                    },
                ),
                state_path,
            )
            session = save_overnight_session(
                OvernightSession(
                    id="night-session",
                    project_id="night",
                    policy=OvernightPolicy(max_no_progress_rounds=1),
                    ends_at="2099-01-01T00:00:00Z",
                ),
                state_path,
            )

            updated = server._run_overnight_tick(app, session)

        self.assertEqual(updated.iteration, 1)
        self.assertEqual(updated.no_progress_rounds, 1)
        self.assertEqual(updated.status, "completed")
        self.assertEqual(updated.stop_reason, "no_progress_limit_reached")

    def test_research_overnight_executes_final_round_actions_before_iteration_stop(self):
        from agent_console import server
        from agent_console.research import (
            OvernightPolicy,
            OvernightSession,
            ProjectEvent,
            ResearchAction,
            ResearchProject,
            ResearchRun,
            append_project_event,
            save_overnight_session,
            save_project_action,
            save_research_project,
            save_research_run,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            run = save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            project = save_research_project(
                ResearchProject(id="night", title="Night", active_run_id=run.id),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-final-round",
                    project_id=project.id,
                    run_id=run.id,
                    type="manager_reconciled",
                    source="codex_controller",
                ),
                state_path,
            )
            save_project_action(
                ResearchAction(
                    id="action-final-probe",
                    project_id=project.id,
                    run_id=run.id,
                    action="probe_resources",
                    title="Final probe",
                    source_event_id="evt-final-round",
                ),
                state_path,
            )
            session = save_overnight_session(
                OvernightSession(
                    id="night-session",
                    project_id=project.id,
                    iteration=2,
                    policy=OvernightPolicy(max_iterations=2),
                    ends_at="2099-01-01T00:00:00Z",
                ),
                state_path,
            )

            def complete_action(app_arg, project_arg, action, payload):
                completed = save_project_action(replace(action, status="completed"), state_path)
                return completed, {"ok": True}

            with patch.object(server, "_execute_research_chat_action", side_effect=complete_action) as execute:
                updated = server._run_overnight_tick(app, session)

        self.assertEqual(updated.status, "running")
        self.assertEqual(updated.last_action, "probe_resources")
        execute.assert_called_once()

    def test_research_overnight_does_not_recount_project_turn_claimed_by_prior_session(self):
        from agent_console import server
        from agent_console.research import (
            OvernightSession,
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            append_project_event,
            save_overnight_session,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f6400-6666-7666-8666-666666666666"
        turn_id = "turn-prior-session"
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            save_research_run(ResearchRun(id="rt-night", title="Night", objective="Continue"), state_path)
            save_research_project(
                ResearchProject(
                    id="night",
                    title="Night",
                    active_run_id="rt-night",
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id=turn_id,
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-prior-claim",
                    project_id="night",
                    run_id="rt-night",
                    type="overnight_manager_round_completed",
                    source="overnight_worker",
                    subject_id=turn_id,
                    payload={
                        "session_id": "prior-session",
                        "thread_id": thread_id,
                        "turn_id": turn_id,
                        "status": "reconciled",
                        "resulting_iteration": 7,
                        "resulting_consecutive_failures": 0,
                    },
                ),
                state_path,
            )
            session = save_overnight_session(
                OvernightSession(id="new-session", project_id="night", ends_at="2099-01-01T00:00:00Z"),
                state_path,
            )

            with (
                patch.object(server, "_reconcile_research_manager") as reconcile,
                patch.object(server, "_start_overnight_manager_turn", return_value=("started", None)),
            ):
                updated = server._run_overnight_tick(app, session)

        self.assertEqual(updated.iteration, 0)
        reconcile.assert_not_called()

    def test_research_import_host_copies_host_without_linking_to_hosts_config(self):
        from agent_console import server

        hosts = [
            HostConfig(
                id="gpu-a",
                label="GPU A",
                type="ssh",
                ssh="alice@gpu-a",
                password="secret",
                root="/repo",
            )
        ]
        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            with patch.object(server, "load_hosts", return_value=hosts) as load:
                response = TestClient(app).post(
                    "/api/research/servers/import-host",
                    json={"host_id": "gpu-a", "tags": ["experiment"], "remote_cwd": "/aris"},
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["server"]["imported_from_host_id"], "gpu-a")
        self.assertEqual(response.json()["server"]["remote_cwd"], "/aris")
        load.assert_called_once_with()

    def test_research_server_probe_saves_resource_snapshot(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"},
            )
            with patch.object(
                server,
                "probe_ssh_research_resources",
                return_value=(
                    {
                        "online": True,
                        "remote_cwd_ok": True,
                        "disk_free_gb": 100,
                        "gpus": [{"index": 0, "name": "RTX 4090", "memory_total_mb": 24564, "memory_free_mb": 22000}],
                        "screen_sessions": [],
                        "active_research_shards": 0,
                        "probe_status": "ok",
                    },
                    None,
                ),
            ) as probe:
                response = client.post("/api/research/servers/probe", json={"server_id": "gpu-a"})
                resources = client.get("/api/research/servers/resources")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["snapshots"][0]["server_id"], "gpu-a")
        self.assertEqual(response.json()["snapshots"][0]["gpus"][0]["memory_free_mb"], 22000)
        self.assertEqual(resources.json()["snapshots"][0]["probe_status"], "ok")
        probe.assert_called_once_with("alice@gpu-a", "/repo", password=None, timeout_seconds=15)

    def test_research_server_inventory_discovers_and_persists_non_git_resources(self):
        from agent_console import server

        inventory_payload = {
            "roots": ["/repo", "/data"],
            "code_candidates": [{"path": "/repo/plain", "markers": ["setup.py"], "git": False}],
            "dataset_candidates": [{"path": "/data/main", "size_bytes": 4096}],
            "environments": [{"kind": "python", "path": "/usr/bin/python3", "version": "3.11"}],
            "warnings": [],
            "probe_status": "ok",
            "error": None,
        }
        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"},
            )
            with patch.object(
                server,
                "discover_ssh_research_inventory",
                return_value=(inventory_payload, None),
            ) as discover:
                response = client.post("/api/research/servers/gpu-a/inventory", json={})
                listed = client.get("/api/research/servers/inventories")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["inventory"]["code_candidates"][0]["git"])
        self.assertEqual(listed.json()["inventories"][0]["dataset_candidates"][0]["path"], "/data/main")
        roots = discover.call_args.args[1]
        self.assertEqual(roots[0], "/repo")
        self.assertIn("/data", roots)

    def test_research_project_binding_recompute_accepts_exact_inventory_identity(self):
        from agent_console import server
        from agent_console.research import (
            CodeSnapshot,
            LocalWorkspace,
            ResearchProject,
            ServerInventorySnapshot,
            save_code_snapshot,
            save_local_workspace,
            save_research_project,
            save_server_inventory,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            servers_path = Path(tmp) / "servers.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_servers_path = servers_path
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/root"},
            )
            save_research_project(
                ResearchProject(
                    id="proassist-ours",
                    title="ProAssist Ours",
                    local_workspace_id="ws-proassist-ours",
                    active_code_snapshot_id="snap-proassist",
                ),
                state_path,
            )
            save_local_workspace(
                LocalWorkspace(
                    id="ws-proassist-ours",
                    project_id="proassist-ours",
                    local_root=r"D:\research\ProAssist-ours",
                ),
                state_path,
            )
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-proassist",
                    project_id="proassist-ours",
                    workspace_id="ws-proassist-ours",
                    source_kind="managed_archive",
                    sync_policy="managed_archive",
                    content_sha256="content-abc",
                    archive_path="projects/proassist/workspace.tar.gz",
                    manifest_path="projects/proassist/manifest.json",
                    archive_sha256="archive-abc",
                ),
                state_path,
            )
            save_server_inventory(
                ServerInventorySnapshot(
                    server_id="gpu-a",
                    server_label="GPU A",
                    code_candidates=[
                        {
                            "path": "/root/.clideck-workspaces/proassist-ours/snapshots/snap-proassist",
                            "markers": ["setup.py"],
                            "content_sha256": "content-abc",
                            "git": False,
                        }
                    ],
                    environments=[
                        {"kind": "conda", "path": "/root/miniconda3/envs/proassist", "version": None}
                    ],
                    observed_at="2026-07-12T07:00:00Z",
                ),
                state_path,
            )

            recomputed = client.post(
                "/api/research/projects/proassist-ours/bindings/recompute",
                json={"server_ids": ["gpu-a"], "idempotency_key": "bind-1"},
            )
            listed = client.get("/api/research/projects/proassist-ours/bindings")
            memory = client.get("/api/research/projects/proassist-ours/memory")

        self.assertEqual(recomputed.status_code, 200)
        binding = recomputed.json()["bindings"][0]
        self.assertEqual(binding["status"], "accepted")
        self.assertEqual(binding["code_mode"], "reuse_existing")
        self.assertEqual(binding["environment_path"], "/root/miniconda3/envs/proassist")
        self.assertEqual(listed.json()["bindings"][0]["inventory_revision"], binding["inventory_revision"])
        self.assertEqual(memory.json()["memory"]["resource_bindings"][0]["status"], "accepted")
        candidate_ids = {
            row["id"]
            for packet in listed.json()["candidate_packets"]
            for row in packet["code_candidates"]
        }
        self.assertIn(binding["code_candidate_id"], candidate_ids)

    def test_research_project_binding_without_inventory_needs_inventory(self):
        from agent_console import server
        from agent_console.research import ResearchProject, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            save_research_project(ResearchProject(id="current", title="Current"), app.state.agent_console.research_state_path)
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/root"},
            )

            response = client.post(
                "/api/research/projects/current/bindings/recompute",
                json={"server_ids": ["gpu-a"]},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["bindings"][0]["status"], "needs_inventory")
        self.assertEqual(response.json()["candidate_packets"], [])

    def test_aris_manager_resource_binding_context_uses_candidate_ids_not_model_paths(self):
        from agent_console import server
        from agent_console.research import LocalWorkspace, ProjectEvent, ResearchProject, ResearchRun

        memory = {
            "resource_bindings": [
                {
                    "project_id": "current",
                    "server_id": "gpu-a",
                    "status": "needs_confirmation",
                    "version": 2,
                }
            ],
            "resource_candidate_packets": [
                {
                    "project_id": "current",
                    "server_id": "gpu-a",
                    "inventory_revision": "inventory-1",
                    "code_candidates": [
                        {
                            "id": "code-candidate-1",
                            "kind": "code",
                            "path": "/root/ProAssist-ours",
                            "score": 0.82,
                            "evidence": ["remote directory name matches project"],
                        }
                    ],
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            project = ResearchProject(id="current", title="Current")
            run = ResearchRun(id="rt-current", title="Current", objective="Reproduce ProAssist")
            event = ProjectEvent(
                id="evt-current",
                project_id="current",
                run_id="rt-current",
                type="user_message",
                source="chat",
            )
            with (
                patch.object(server, "_project_memory_payload", return_value={"memory": memory}),
                patch.object(server, "_research_manager_approvals", return_value=[]),
                patch.object(server, "_research_manager_timeline", return_value=[]),
            ):
                prompt = server._build_aris_manager_prompt(app, project, run, event, "Match server resources")

        self.assertIn('"resource_bindings"', prompt)
        self.assertIn('"resource_candidate_packets"', prompt)
        self.assertIn("code-candidate-1", prompt)
        self.assertIn('"resource_binding_decisions"', prompt)
        self.assertIn("Return candidate IDs", prompt)
        self.assertIn("Do not return raw resource paths", prompt)

    def test_aris_manager_bootstrap_and_incremental_prompts_do_not_repeat_stable_context(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchRun

        project = ResearchProject(id="current", title="Current")
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce the paper")
        state = {
            "workflow": {"phase": "reproduction", "gate": "bind_workspace"},
            "pending_actions": [{"id": "action-probe", "action": "probe_resources"}],
        }

        bootstrap = server._build_aris_manager_bootstrap_prompt(
            project,
            run,
            "Start by understanding the paper",
            state,
        )
        incremental = server._build_aris_manager_turn_prompt(
            project,
            run,
            "What changed?",
            state_digest="digest-1",
            state_delta={},
        )

        self.assertIn("You are the ARIS Manager", bootstrap)
        self.assertIn('"state_snapshot"', bootstrap)
        self.assertNotIn("You are the ARIS Manager", incremental)
        self.assertNotIn('"state_snapshot"', incremental)
        self.assertIn('"state_delta": {}', incremental)
        self.assertNotIn("memory", incremental)
        self.assertNotIn("timeline", incremental)
        self.assertIn("read, edit", bootstrap)
        self.assertIn("bounded local checks", bootstrap)
        self.assertIn("read, edit", incremental)
        self.assertIn("bounded local checks", incremental)
        self.assertIn("GPU training", bootstrap)
        self.assertIn("structured CliDeck shards/actions", bootstrap)
        self.assertIn("never launch remote", bootstrap)
        self.assertIn("GPU training", incremental)
        self.assertIn("structured CliDeck shards/actions", incremental)
        self.assertIn("never launch remote", incremental)
        self.assertIn("accepted resource bindings", incremental)

        full_access = server._build_aris_manager_bootstrap_prompt(
            ResearchProject(id="current", title="Current", aris_manager_access_mode="full_access"),
            run,
            "Continue",
            state,
        )
        self.assertIn("server-only routing is advisory", full_access)
        self.assertIn("follow it behaviorally", full_access)

    def test_aris_manager_output_schema_requires_controller_fields_and_bounds_local_work(self):
        from agent_console import server

        schema = server._aris_manager_output_schema("rt-current")

        self.assertEqual(schema["type"], "object")
        self.assertEqual(
            schema["required"],
            [
                "assistant_summary",
                "manager_stage",
                "workflow_phase",
                "workflow_gate",
                "resource_binding_decisions",
                "plan_operations",
                "actions",
                "local_work",
            ],
        )
        local_work = schema["properties"]["local_work"]
        self.assertEqual(local_work["type"], ["object", "null"])
        self.assertFalse(local_work["additionalProperties"])
        self.assertEqual(local_work["properties"]["summary"]["maxLength"], 2000)
        self.assertEqual(local_work["properties"]["files_changed"]["maxItems"], 50)
        self.assertEqual(local_work["properties"]["files_changed"]["items"]["maxLength"], 300)
        self.assertEqual(local_work["properties"]["checks_run"]["maxItems"], 30)
        self.assertEqual(local_work["properties"]["checks_run"]["items"]["maxLength"], 500)
        self.assertEqual(local_work["properties"]["next_remote_work"]["maxItems"], 20)
        self.assertEqual(local_work["properties"]["next_remote_work"]["items"]["maxLength"], 160)

    def test_aris_manager_output_schema_is_recursively_strict(self):
        from agent_console import server

        schema = server._aris_manager_output_schema("rt-current")

        def assert_strict(node, path="$"):
            if isinstance(node, dict):
                if "properties" in node:
                    properties = node["properties"]
                    self.assertIs(node.get("additionalProperties"), False, path)
                    self.assertIn("required", node, path)
                    self.assertEqual(set(node["required"]), set(properties), path)
                    self.assertEqual(len(node["required"]), len(properties), path)
                for key, value in node.items():
                    assert_strict(value, f"{path}.{key}")
            elif isinstance(node, list):
                for index, value in enumerate(node):
                    assert_strict(value, f"{path}[{index}]")

        assert_strict(schema)
        self.assertIn("local_work", schema["required"])
        self.assertEqual(schema["properties"]["local_work"]["type"], ["object", "null"])
        plan_operation = schema["properties"]["plan_operations"]["items"]
        self.assertEqual(len(plan_operation["anyOf"]), 2)
        variants = {variant["properties"]["op"]["const"]: variant for variant in plan_operation["anyOf"]}
        self.assertEqual(set(variants), {"update_intent", "create_or_update_shard"})
        self.assertEqual(variants["update_intent"]["required"], ["op", "path", "value"])
        self.assertEqual(variants["create_or_update_shard"]["required"], ["op", "shard"])

    def test_aris_manager_state_delta_only_contains_changed_fields(self):
        from agent_console import server

        previous = {
            "workflow": {"phase": "reproduction", "gate": "bind_workspace"},
            "intent": {"direction": "baseline", "constraints": ["one GPU"]},
            "pending_actions": [],
        }
        current = {
            "workflow": {"phase": "reproduction", "gate": "run_baseline"},
            "intent": {"direction": "baseline", "constraints": ["one GPU"]},
            "pending_actions": [],
        }

        self.assertEqual(
            server._aris_manager_state_delta(previous, current),
            {"workflow": {"gate": "run_baseline"}},
        )

    def test_compact_resource_candidates_are_deterministic_bounded_and_path_free(self):
        from agent_console import server

        packets = [
            {
                "server_id": "gpu-a",
                "inventory_revision": "revision-1",
                "code_candidates": [
                    {
                        "id": f"candidate-{index}",
                        "kind": "code",
                        "path": f"/secret/project-{index}",
                        "score": score,
                        "evidence": [f"evidence {index}", "x" * 500],
                    }
                    for index, score in enumerate([0.4, 0.9, 0.7, 0.8, 0.6])
                ],
            }
        ]

        candidates = server._compact_aris_manager_resource_candidates(packets)
        encoded = json.dumps(candidates)

        self.assertEqual([row["id"] for row in candidates], ["candidate-1", "candidate-3", "candidate-2"])
        self.assertNotIn("path", encoded)
        self.assertNotIn("/secret", encoded)
        self.assertTrue(all(row["server_id"] == "gpu-a" for row in candidates))
        self.assertTrue(all(row["inventory_revision"] == "revision-1" for row in candidates))

    def test_compact_manager_state_redacts_paths_and_credentials_outside_candidates(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchRun

        memory = {
            "aris_workflow": {"phase": "reproduction", "gate": "bind_workspace"},
            "loop_status": {
                "stage": "workspace_setup",
                "evidence": {
                    "workspace_error": "failed at C:\\Users\\alice\\private, \\\\fileserver\\private\\repo, /root/private/repo, /Users/alice/private, and /etc/secret.conf",
                    "remote": "https://ghp_supersecret@example.com/private.git Authorization: Bearer bearer-supersecret",
                },
            },
            "server_memory": [
                {"server_id": "gpu-a", "status": "failed", "last_error": "token=abc123 at /srv/project"}
            ],
            "action_ledger": [
                {"id": "action-1", "action": "prepare_server", "status": "pending", "reason": "password=hunter2"}
            ],
            "resource_bindings": [
                {"server_id": "gpu-a", "status": "needs_confirmation", "reason": "inspect /data/private"}
            ],
            "resource_candidate_packets": [],
        }
        app = server.create_app()
        project = ResearchProject(id="current", title="Current")
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce")

        with patch.object(server, "_project_memory_payload", return_value={"memory": memory}):
            state = server._compact_aris_manager_state(app, project, run)
        encoded = json.dumps(state, ensure_ascii=False)

        for secret in (
            "C:\\Users\\alice\\private",
            "\\\\fileserver\\private\\repo",
            "/root/private/repo",
            "/Users/alice/private",
            "/etc/secret.conf",
            "/srv/project",
            "/data/private",
            "ghp_supersecret",
            "bearer-supersecret",
            "abc123",
            "hunter2",
        ):
            self.assertNotIn(secret, encoded)
        self.assertIn("[path]", encoded)
        self.assertIn("[redacted]", encoded)

    def test_aris_manager_prompts_enforce_serialized_size_limit(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchRun

        project = ResearchProject(id="current", title="T" * 20_000)
        run = ResearchRun(id="rt-current", title="R" * 20_000, objective="O" * 20_000)
        state = {"intent": {"direction": "D" * 100_000}}

        bootstrap = server._build_aris_manager_bootstrap_prompt(project, run, "M" * 100_000, state)
        incremental = server._build_aris_manager_turn_prompt(
            project,
            run,
            "M" * 100_000,
            state_digest="digest-1",
            state_delta=state,
        )

        self.assertLessEqual(len(bootstrap), server.ARIS_MANAGER_PROMPT_MAX_CHARS)
        self.assertLessEqual(len(incremental), server.ARIS_MANAGER_PROMPT_MAX_CHARS)
        self.assertIn("[truncated]", bootstrap)
        self.assertIn("[truncated]", incremental)

    def test_aris_manager_resource_binding_decision_accepts_only_packet_candidate_ids(self):
        from agent_console import server
        from agent_console.research import (
            CodeSnapshot,
            LocalWorkspace,
            ResearchProject,
            ServerInventorySnapshot,
            load_project_actions,
            load_project_server_bindings,
            save_code_snapshot,
            save_local_workspace,
            save_research_project,
            save_server_inventory,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/root"},
            )
            project = save_research_project(
                ResearchProject(
                    id="current",
                    title="ProAssist Ours",
                    local_workspace_id="ws-current",
                    active_code_snapshot_id="snap-current",
                ),
                state_path,
            )
            save_local_workspace(
                LocalWorkspace(
                    id="ws-current",
                    project_id="current",
                    local_root=r"D:\research\ProAssist-ours",
                ),
                state_path,
            )
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-current",
                    project_id="current",
                    workspace_id="ws-current",
                    source_kind="managed_archive",
                    sync_policy="managed_archive",
                    content_sha256="content-current",
                ),
                state_path,
            )
            save_server_inventory(
                ServerInventorySnapshot(
                    server_id="gpu-a",
                    server_label="GPU A",
                    code_candidates=[
                        {
                            "path": "/root/ProAssist-ours",
                            "markers": ["setup.py"],
                            "content_sha256": "content-current",
                            "git": False,
                        }
                    ],
                    observed_at="2026-07-12T08:00:00Z",
                ),
                state_path,
            )
            recomputed = server._recompute_project_resource_bindings(app, project, ["gpu-a"])
            candidate_id = next(
                row["id"]
                for row in recomputed["candidate_packets"][0]["code_candidates"]
                if row["metadata"]["mode"] == "managed_deploy"
            )
            applied = server._apply_manager_resource_binding_decisions(
                app,
                project,
                {
                    "resource_binding_decisions": [
                        {
                            "server_id": "gpu-a",
                            "code_candidate_id": candidate_id,
                            "confidence": 0.98,
                            "reason": "managed content identity matches",
                        }
                    ]
                },
            )
            rejected = server._apply_manager_resource_binding_decisions(
                app,
                project,
                {
                    "resource_binding_decisions": [
                        {
                            "server_id": "gpu-a",
                            "code_candidate_id": "/invented/path",
                            "confidence": 1.0,
                        }
                    ]
                },
            )
            try:
                malformed = server._apply_manager_resource_binding_decisions(
                    app,
                    project,
                    {
                        "resource_binding_decisions": [
                            {
                                "server_id": "gpu-a",
                                "code_candidate_id": candidate_id,
                                "dataset_candidate_ids": [{}],
                                "confidence": 1.0,
                            }
                        ]
                    },
                )
            except Exception as exc:
                self.fail(f"malformed dataset candidate ids must be rejected, not raised: {exc}")
            binding = load_project_server_bindings("current", state_path)[0]

        self.assertEqual(applied["accepted"], 1)
        self.assertEqual(binding.status, "accepted")
        self.assertEqual(binding.decision_source, "codex_manager")
        self.assertEqual(binding.code_candidate_id, candidate_id)
        self.assertEqual(rejected["accepted"], 0)
        self.assertEqual(rejected["rejected"][0]["error"], "unknown code candidate id")
        self.assertEqual(malformed["accepted"], 0)
        self.assertEqual(malformed["rejected"][0]["error"], "dataset_candidate_ids must contain strings")

    def test_aris_manager_repeating_accepted_resource_binding_is_idempotent(self):
        from agent_console import server
        from agent_console.research import (
            LocalWorkspace,
            ResearchProject,
            ResearchRun,
            ServerInventorySnapshot,
            load_project_actions,
            load_project_server_bindings,
            save_local_workspace,
            save_research_project,
            save_research_run,
            save_server_inventory,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/root"},
            )
            save_research_run(
                ResearchRun(id="rt-current", title="Current", objective="Reproduce ProAssist"),
                state_path,
            )
            project = save_research_project(
                ResearchProject(
                    id="current",
                    title="ProAssist Ours",
                    active_run_id="rt-current",
                    local_workspace_id="ws-current",
                ),
                state_path,
            )
            save_local_workspace(
                LocalWorkspace(
                    id="ws-current",
                    project_id="current",
                    local_root=r"D:\research\ProAssist-ours",
                ),
                state_path,
            )
            save_server_inventory(
                ServerInventorySnapshot(
                    server_id="gpu-a",
                    server_label="GPU A",
                    code_candidates=[
                        {"path": "/root/ProAssist-ours", "markers": ["setup.py"], "git": False}
                    ],
                    environments=[{"path": "/root/miniconda3/envs/proassist", "kind": "conda"}],
                    observed_at="2026-07-12T08:00:00Z",
                ),
                state_path,
            )
            recomputed = server._recompute_project_resource_bindings(app, project, ["gpu-a"])
            packet = recomputed["candidate_packets"][0]
            code_candidate_id = packet["code_candidates"][0]["id"]
            environment_candidate_id = packet["environment_candidates"][0]["id"]
            pending = recomputed["pending_actions"][0]
            confirmed = client.post(
                "/api/research/projects/current/actions/confirm",
                json={
                    "action_id": pending["id"],
                    "code_candidate_id": code_candidate_id,
                    "expected_binding_version": pending["payload"]["expected_binding_version"],
                    "expected_inventory_revision": pending["payload"]["expected_inventory_revision"],
                },
            )
            before = load_project_server_bindings("current", state_path)[0]

            applied = server._apply_manager_resource_binding_decisions(
                app,
                project,
                {
                    "resource_binding_decisions": [
                        {
                            "server_id": "gpu-a",
                            "code_candidate_id": code_candidate_id,
                            "environment_candidate_id": environment_candidate_id,
                            "dataset_candidate_ids": [],
                            "confidence": 0.98,
                            "reason": "same accepted server resources",
                        }
                    ]
                },
                source_event_id="evt-manager-reconciled",
            )
            after = load_project_server_bindings("current", state_path)[0]
            pending_actions = load_project_actions("current", state_path, include_terminal=False)

        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(before.status, "accepted")
        self.assertEqual(applied["accepted"], 1)
        self.assertEqual(applied["pending"], 0)
        self.assertEqual(after.status, "accepted")
        self.assertEqual(after.version, before.version)
        self.assertEqual(after.decision_source, before.decision_source)
        self.assertEqual(pending_actions, [])

    def test_aris_manager_dataset_binding_change_persists_and_then_is_idempotent(self):
        from agent_console import server
        from agent_console.research import (
            CodeSnapshot,
            DatasetPlan,
            LocalWorkspace,
            ResearchProject,
            ResearchRun,
            ServerInventorySnapshot,
            load_project_events,
            load_project_server_bindings,
            save_code_snapshot,
            save_dataset_plan,
            save_local_workspace,
            save_research_project,
            save_research_run,
            save_server_inventory,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/root"},
            )
            save_research_run(
                ResearchRun(id="rt-current", title="Current", objective="Reproduce ProAssist"),
                state_path,
            )
            project = save_research_project(
                ResearchProject(
                    id="current",
                    title="ProAssist Ours",
                    active_run_id="rt-current",
                    local_workspace_id="ws-current",
                    active_code_snapshot_id="snap-current",
                    dataset_plan_ids=["dataset-main"],
                ),
                state_path,
            )
            save_local_workspace(
                LocalWorkspace(
                    id="ws-current",
                    project_id="current",
                    local_root=r"D:\research\ProAssist-ours",
                ),
                state_path,
            )
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-current",
                    project_id="current",
                    workspace_id="ws-current",
                    source_kind="managed_archive",
                    sync_policy="managed_archive",
                    content_sha256="content-current",
                ),
                state_path,
            )
            save_dataset_plan(
                DatasetPlan(
                    id="dataset-main",
                    project_id="current",
                    label="ego4d",
                    source_type="existing_path",
                    target_path="/data/ego4d",
                    check_command="test -d /data/ego4d",
                ),
                state_path,
            )
            save_server_inventory(
                ServerInventorySnapshot(
                    server_id="gpu-a",
                    server_label="GPU A",
                    code_candidates=[
                        {
                            "path": "/root/ProAssist-ours",
                            "markers": ["setup.py"],
                            "content_sha256": "content-current",
                            "git": False,
                        }
                    ],
                    dataset_candidates=[
                        {"path": "/data/ego4d-a"},
                        {"path": "/data/ego4d-b"},
                    ],
                    observed_at="2026-07-12T08:00:00Z",
                ),
                state_path,
            )
            recomputed = server._recompute_project_resource_bindings(app, project, ["gpu-a"])
            packet = recomputed["candidate_packets"][0]
            before = load_project_server_bindings("current", state_path)[0]
            replacement_dataset_id = next(
                row["id"]
                for row in packet["dataset_candidates"]
                if row["id"] != before.dataset_bindings[0]["candidate_id"]
            )
            decision_row = {
                "server_id": "gpu-a",
                "code_candidate_id": before.code_candidate_id,
                "environment_candidate_id": None,
                "dataset_candidate_ids": [replacement_dataset_id],
                "confidence": 0.98,
                "reason": "switch to the selected server dataset",
            }
            repeated_decision = {"resource_binding_decisions": [decision_row]}
            event_count_before_change = len(load_project_events("current", state_path))

            first = server._apply_manager_resource_binding_decisions(
                app,
                project,
                {"resource_binding_decisions": [decision_row, dict(decision_row)]},
            )
            changed = load_project_server_bindings("current", state_path)[0]
            event_count_after_change = len(load_project_events("current", state_path))
            second = server._apply_manager_resource_binding_decisions(app, project, repeated_decision)
            repeated = load_project_server_bindings("current", state_path)[0]
            event_count_after_repeat = len(load_project_events("current", state_path))

        self.assertEqual(before.status, "accepted")
        self.assertEqual(first["accepted"], 2)
        self.assertEqual(changed.status, "accepted")
        self.assertEqual(changed.version, before.version + 1)
        self.assertEqual(changed.dataset_bindings[0]["candidate_id"], replacement_dataset_id)
        self.assertEqual(changed.dataset_bindings[0]["target_path"], "/data/ego4d-b")
        self.assertEqual(event_count_after_change, event_count_before_change + 1)
        self.assertEqual(second["accepted"], 1)
        self.assertEqual(repeated.to_dict(), changed.to_dict())
        self.assertEqual(event_count_after_repeat, event_count_after_change)

    def test_aris_manager_revalidates_reuse_binding_when_local_snapshot_changes(self):
        from agent_console import server
        from agent_console.research import (
            CodeSnapshot,
            LocalWorkspace,
            ResearchProject,
            ServerInventorySnapshot,
            load_project_actions,
            load_project_server_bindings,
            save_code_snapshot,
            save_local_workspace,
            save_research_project,
            save_server_inventory,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            TestClient(app).post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/root"},
            )
            project = save_research_project(
                ResearchProject(
                    id="current",
                    title="ProAssist Ours",
                    local_workspace_id="ws-current",
                    active_code_snapshot_id="snap-current",
                ),
                state_path,
            )
            save_local_workspace(
                LocalWorkspace(
                    id="ws-current",
                    project_id="current",
                    local_root=r"D:\research\ProAssist-ours",
                ),
                state_path,
            )
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-current",
                    project_id="current",
                    workspace_id="ws-current",
                    source_kind="managed_archive",
                    sync_policy="managed_archive",
                    content_sha256="content-current",
                ),
                state_path,
            )
            save_server_inventory(
                ServerInventorySnapshot(
                    server_id="gpu-a",
                    server_label="GPU A",
                    code_candidates=[
                        {
                            "path": "/root/ProAssist-ours",
                            "markers": ["setup.py"],
                            "content_sha256": "content-current",
                            "git": False,
                        }
                    ],
                    observed_at="2026-07-12T08:00:00Z",
                ),
                state_path,
            )
            server._recompute_project_resource_bindings(app, project, ["gpu-a"])
            before = load_project_server_bindings("current", state_path)[0]
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-current",
                    project_id="current",
                    workspace_id="ws-current",
                    source_kind="managed_archive",
                    sync_policy="managed_archive",
                    content_sha256="content-changed",
                ),
                state_path,
            )

            applied = server._apply_manager_resource_binding_decisions(
                app,
                project,
                {
                    "resource_binding_decisions": [
                        {
                            "server_id": "gpu-a",
                            "code_candidate_id": before.code_candidate_id,
                            "environment_candidate_id": None,
                            "dataset_candidate_ids": [],
                            "confidence": 0.82,
                            "reason": "same path after local snapshot changed",
                        }
                    ]
                },
                source_event_id="evt-manager-reconciled",
            )
            after = load_project_server_bindings("current", state_path)[0]
            confirmation = next(
                action
                for action in load_project_actions("current", state_path, include_terminal=False)
                if action.action == "confirm_resource_binding"
            )

        self.assertEqual(before.status, "accepted")
        self.assertEqual(before.code_mode, "reuse_existing")
        self.assertEqual(applied["accepted"], 0)
        self.assertEqual(applied["pending"], 1)
        self.assertEqual(after.status, "needs_inspection")
        self.assertEqual(after.code_mode, "inspect_needed")
        self.assertEqual(after.version, before.version + 1)
        self.assertEqual(confirmation.source_event_id, "evt-manager-reconciled")
        self.assertEqual(confirmation.payload["selected_candidate_id"], after.code_candidate_id)

    def test_aris_manager_omitted_environment_maps_existing_path_to_new_inventory_revision(self):
        from agent_console import server
        from agent_console.research import (
            LocalWorkspace,
            ResearchProject,
            ResearchRun,
            ServerInventorySnapshot,
            load_project_server_bindings,
            save_local_workspace,
            save_research_project,
            save_research_run,
            save_server_inventory,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/root"},
            )
            save_research_run(
                ResearchRun(id="rt-current", title="Current", objective="Reproduce ProAssist"),
                state_path,
            )
            project = save_research_project(
                ResearchProject(
                    id="current",
                    title="ProAssist Ours",
                    active_run_id="rt-current",
                    local_workspace_id="ws-current",
                ),
                state_path,
            )
            save_local_workspace(
                LocalWorkspace(
                    id="ws-current",
                    project_id="current",
                    local_root=r"D:\research\ProAssist-ours",
                ),
                state_path,
            )
            save_server_inventory(
                ServerInventorySnapshot(
                    server_id="gpu-a",
                    server_label="GPU A",
                    code_candidates=[
                        {"path": "/root/ProAssist-ours", "markers": ["setup.py"], "git": False}
                    ],
                    environments=[{"path": "/root/miniconda3/envs/proassist", "kind": "conda"}],
                    observed_at="2026-07-12T08:00:00Z",
                ),
                state_path,
            )
            recomputed = server._recompute_project_resource_bindings(app, project, ["gpu-a"])
            pending = recomputed["pending_actions"][0]
            confirmed = client.post(
                "/api/research/projects/current/actions/confirm",
                json={
                    "action_id": pending["id"],
                    "code_candidate_id": recomputed["candidate_packets"][0]["code_candidates"][0]["id"],
                    "expected_binding_version": pending["payload"]["expected_binding_version"],
                    "expected_inventory_revision": pending["payload"]["expected_inventory_revision"],
                },
            )
            before = load_project_server_bindings("current", state_path)[0]
            save_server_inventory(
                ServerInventorySnapshot(
                    server_id="gpu-a",
                    server_label="GPU A",
                    code_candidates=[
                        {"path": "/root/ProAssist-ours", "markers": ["setup.py"], "git": False}
                    ],
                    environments=[{"path": "/root/miniconda3/envs/proassist", "kind": "conda"}],
                    observed_at="2026-07-12T09:00:00Z",
                ),
                state_path,
            )
            current_packet = server._project_resource_binding_context(app, project)[2][0]

            applied = server._apply_manager_resource_binding_decisions(
                app,
                project,
                {
                    "resource_binding_decisions": [
                        {
                            "server_id": "gpu-a",
                            "code_candidate_id": current_packet.code_candidates[0].id,
                            "confidence": 0.82,
                            "reason": "continue with the existing code and environment paths",
                        }
                    ]
                },
            )
            after = load_project_server_bindings("current", state_path)[0]

        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(before.status, "accepted")
        self.assertEqual(applied["pending"], 1)
        self.assertEqual(after.inventory_revision, current_packet.inventory_revision)
        self.assertEqual(
            after.environment_candidate_id,
            current_packet.environment_candidates[0].id,
        )
        self.assertEqual(after.environment_path, "/root/miniconda3/envs/proassist")
        self.assertEqual(after.environment_kind, "conda")

    def test_aris_manager_explicit_null_environment_clears_existing_binding(self):
        from agent_console import server
        from agent_console.research import (
            CodeSnapshot,
            LocalWorkspace,
            ResearchProject,
            ServerInventorySnapshot,
            load_project_server_bindings,
            save_code_snapshot,
            save_local_workspace,
            save_research_project,
            save_server_inventory,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            TestClient(app).post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/root"},
            )
            project = save_research_project(
                ResearchProject(
                    id="current",
                    title="ProAssist Ours",
                    local_workspace_id="ws-current",
                    active_code_snapshot_id="snap-current",
                ),
                state_path,
            )
            save_local_workspace(
                LocalWorkspace(
                    id="ws-current",
                    project_id="current",
                    local_root=r"D:\research\ProAssist-ours",
                ),
                state_path,
            )
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-current",
                    project_id="current",
                    workspace_id="ws-current",
                    source_kind="managed_archive",
                    sync_policy="managed_archive",
                    content_sha256="content-current",
                ),
                state_path,
            )
            save_server_inventory(
                ServerInventorySnapshot(
                    server_id="gpu-a",
                    server_label="GPU A",
                    code_candidates=[
                        {
                            "path": "/root/ProAssist-ours",
                            "markers": ["setup.py"],
                            "content_sha256": "content-current",
                            "git": False,
                        }
                    ],
                    environments=[{"path": "/root/miniconda3/envs/proassist", "kind": "conda"}],
                    observed_at="2026-07-12T08:00:00Z",
                ),
                state_path,
            )
            server._recompute_project_resource_bindings(app, project, ["gpu-a"])
            before = load_project_server_bindings("current", state_path)[0]

            applied = server._apply_manager_resource_binding_decisions(
                app,
                project,
                {
                    "resource_binding_decisions": [
                        {
                            "server_id": "gpu-a",
                            "code_candidate_id": before.code_candidate_id,
                            "environment_candidate_id": None,
                            "dataset_candidate_ids": [],
                            "confidence": 1.0,
                            "reason": "clear the optional environment selection",
                        }
                    ]
                },
            )
            after = load_project_server_bindings("current", state_path)[0]

        self.assertEqual(before.status, "accepted")
        self.assertIsNotNone(before.environment_candidate_id)
        self.assertEqual(applied["accepted"], 1)
        self.assertEqual(after.version, before.version + 1)
        self.assertIsNone(after.environment_candidate_id)
        self.assertIsNone(after.environment_path)
        self.assertIsNone(after.environment_kind)

    def test_aris_manager_rebuilds_dataset_mapping_when_plan_changes(self):
        from agent_console import server
        from agent_console.research import (
            CodeSnapshot,
            DatasetPlan,
            LocalWorkspace,
            ResearchProject,
            ServerInventorySnapshot,
            load_project_server_bindings,
            save_code_snapshot,
            save_dataset_plan,
            save_local_workspace,
            save_research_project,
            save_server_inventory,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            TestClient(app).post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/root"},
            )
            project = save_research_project(
                ResearchProject(
                    id="current",
                    title="ProAssist Ours",
                    local_workspace_id="ws-current",
                    active_code_snapshot_id="snap-current",
                    dataset_plan_ids=["dataset-main"],
                ),
                state_path,
            )
            save_local_workspace(
                LocalWorkspace(
                    id="ws-current",
                    project_id="current",
                    local_root=r"D:\research\ProAssist-ours",
                ),
                state_path,
            )
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-current",
                    project_id="current",
                    workspace_id="ws-current",
                    source_kind="managed_archive",
                    sync_policy="managed_archive",
                    content_sha256="content-current",
                ),
                state_path,
            )
            save_dataset_plan(
                DatasetPlan(
                    id="dataset-main",
                    project_id="current",
                    label="ego4d",
                    source_type="existing_path",
                    target_path="/data/ego4d",
                    check_command="test -d /data/ego4d",
                ),
                state_path,
            )
            save_server_inventory(
                ServerInventorySnapshot(
                    server_id="gpu-a",
                    server_label="GPU A",
                    code_candidates=[
                        {
                            "path": "/root/ProAssist-ours",
                            "markers": ["setup.py"],
                            "content_sha256": "content-current",
                            "git": False,
                        }
                    ],
                    dataset_candidates=[{"path": "/data/ego4d"}],
                    observed_at="2026-07-12T08:00:00Z",
                ),
                state_path,
            )
            server._recompute_project_resource_bindings(app, project, ["gpu-a"])
            before = load_project_server_bindings("current", state_path)[0]
            save_dataset_plan(
                DatasetPlan(
                    id="dataset-main",
                    project_id="current",
                    label="kinetics",
                    source_type="existing_path",
                    target_path="/data/kinetics",
                    check_command="test -d /data/kinetics",
                ),
                state_path,
            )

            applied = server._apply_manager_resource_binding_decisions(
                app,
                project,
                {
                    "resource_binding_decisions": [
                        {
                            "server_id": "gpu-a",
                            "code_candidate_id": before.code_candidate_id,
                            "environment_candidate_id": None,
                            "confidence": 1.0,
                            "reason": "keep the listed dataset after the plan changed",
                        }
                    ]
                },
            )
            after = load_project_server_bindings("current", state_path)[0]

        self.assertEqual(before.status, "accepted")
        self.assertEqual(applied["accepted"], 1)
        self.assertEqual(after.version, before.version + 1)
        self.assertEqual(after.dataset_bindings[0]["plan_id"], "dataset-main")
        self.assertEqual(after.dataset_bindings[0]["state"], "unavailable")
        self.assertIsNone(after.dataset_bindings[0]["candidate_id"])
        self.assertEqual(after.dataset_bindings[1]["plan_id"], None)
        self.assertEqual(
            after.dataset_bindings[1]["candidate_id"],
            before.dataset_bindings[0]["candidate_id"],
        )

    def test_ambiguous_resource_binding_creates_inline_action_and_accepts_listed_choice(self):
        from agent_console import server
        from agent_console.research import (
            CodeSnapshot,
            LocalWorkspace,
            ResearchProject,
            ResearchRun,
            ServerInventorySnapshot,
            save_code_snapshot,
            save_local_workspace,
            save_research_project,
            save_research_run,
            save_server_inventory,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/root"},
            )
            save_research_run(
                ResearchRun(id="rt-current", title="Current", objective="Reproduce ProAssist"),
                state_path,
            )
            save_research_project(
                ResearchProject(
                    id="current",
                    title="ProAssist Ours",
                    active_run_id="rt-current",
                    local_workspace_id="ws-current",
                    active_code_snapshot_id="snap-current",
                ),
                state_path,
            )
            save_local_workspace(
                LocalWorkspace(
                    id="ws-current",
                    project_id="current",
                    local_root=r"D:\research\ProAssist-ours",
                ),
                state_path,
            )
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-current",
                    project_id="current",
                    workspace_id="ws-current",
                    source_kind="managed_archive",
                    sync_policy="managed_archive",
                    content_sha256="content-current",
                    archive_path="projects/current/workspace.tar.gz",
                    manifest_path="projects/current/manifest.json",
                    archive_sha256="archive-current",
                ),
                state_path,
            )
            save_server_inventory(
                ServerInventorySnapshot(
                    server_id="gpu-a",
                    server_label="GPU A",
                    code_candidates=[
                        {"path": "/root/ProAssist-ours", "markers": ["setup.py"], "git": False},
                        {"path": "/workspace/ProAssist-ours", "markers": ["setup.py"], "git": False},
                    ],
                    observed_at="2026-07-12T07:00:00Z",
                ),
                state_path,
            )

            recomputed = client.post("/api/research/projects/current/bindings/recompute", json={})
            packet = recomputed.json()["candidate_packets"][0]
            managed = next(row for row in packet["code_candidates"] if row["metadata"]["mode"] == "managed_deploy")
            pending = recomputed.json()["pending_actions"][0]
            confirmed = client.post(
                "/api/research/projects/current/actions/confirm",
                json={
                    "action_id": pending["id"],
                    "code_candidate_id": managed["id"],
                    "expected_binding_version": pending["payload"]["expected_binding_version"],
                    "expected_inventory_revision": pending["payload"]["expected_inventory_revision"],
                },
            )

        self.assertEqual(recomputed.status_code, 200)
        self.assertEqual(recomputed.json()["bindings"][0]["status"], "needs_confirmation")
        self.assertEqual(pending["action"], "confirm_resource_binding")
        self.assertEqual(confirmed.status_code, 200)
        binding = confirmed.json()["memory"]["resource_bindings"][0]
        self.assertEqual(binding["status"], "accepted")
        self.assertEqual(binding["code_mode"], "managed_deploy")
        self.assertEqual(confirmed.json()["pending_actions"], [])

    def test_prepare_uses_accepted_existing_code_binding_without_upload(self):
        from agent_console import server
        from agent_console.resource_binding import ProjectServerBinding
        from agent_console.research import (
            CodeSnapshot,
            LocalWorkspace,
            ResearchProject,
            ResearchRun,
            save_code_snapshot,
            save_local_workspace,
            save_project_server_binding,
            save_research_project,
            save_research_run,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/root"},
            )
            save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id="rt-current",
                    local_workspace_id="ws-current",
                    active_code_snapshot_id="snap-current",
                ),
                state_path,
            )
            save_local_workspace(
                LocalWorkspace(id="ws-current", project_id="current", local_root=r"D:\research\Current"),
                state_path,
            )
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-current",
                    project_id="current",
                    workspace_id="ws-current",
                    source_kind="managed_archive",
                    sync_policy="managed_archive",
                    content_sha256="content-current",
                    archive_path="projects/current/workspace.tar.gz",
                    manifest_path="projects/current/manifest.json",
                    archive_sha256="archive-current",
                ),
                state_path,
            )
            save_project_server_binding(
                ProjectServerBinding(
                    project_id="current",
                    server_id="gpu-a",
                    inventory_revision="inventory-current",
                    status="accepted",
                    code_mode="reuse_existing",
                    code_candidate_id="code-current",
                    code_path="/root/Current-existing",
                    code_fingerprint={"content_sha256": "content-current"},
                    confidence=1.0,
                ),
                state_path,
            )
            with patch.object(server, "deploy_ssh_managed_snapshot") as deploy:
                response = client.post("/api/research/projects/current/servers/gpu-a/prepare", json={})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["shard"]["remote_cwd"], "/root/Current-existing")
        self.assertEqual(response.json()["deployment"]["source_kind"], "existing_binding")
        deploy.assert_not_called()

    def test_prepare_accepts_existing_server_code_without_local_code_snapshot(self):
        from agent_console import server
        from agent_console.resource_binding import ProjectServerBinding
        from agent_console.research import (
            ResearchProject,
            ResearchRun,
            save_project_server_binding,
            save_research_project,
            save_research_run,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/root"},
            )
            save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            save_research_project(
                ResearchProject(id="current", title="Current", active_run_id="rt-current"),
                state_path,
            )
            save_project_server_binding(
                ProjectServerBinding(
                    project_id="current",
                    server_id="gpu-a",
                    inventory_revision="inventory-current",
                    status="accepted",
                    code_mode="reuse_existing",
                    code_candidate_id="code-current",
                    code_path="/root/Current-existing",
                    confidence=0.82,
                ),
                state_path,
            )
            with patch.object(server, "deploy_ssh_managed_snapshot") as deploy:
                response = client.post("/api/research/projects/current/servers/gpu-a/prepare", json={})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["shard"]["remote_cwd"], "/root/Current-existing")
        self.assertIsNone(response.json()["readiness"]["code_snapshot_id"])
        self.assertEqual(response.json()["deployment"]["source_kind"], "existing_binding")
        deploy.assert_not_called()

    def test_research_server_probe_appends_resource_snapshot_project_event(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"},
            )
            created = client.post(
                "/api/research/projects/chat",
                json={
                    "project_id": "current",
                    "title": "Compression project",
                    "message": "Start a current project for probe events.",
                },
            )
            with (
                patch.object(
                    server,
                    "probe_ssh_research_resources",
                    return_value=(
                        {
                            "online": True,
                            "remote_cwd_ok": True,
                            "disk_free_gb": 100,
                            "gpus": [
                                {"index": 0, "name": "RTX 4090", "memory_total_mb": 24564, "memory_free_mb": 22000}
                            ],
                            "screen_sessions": [],
                            "active_research_shards": 0,
                            "probe_status": "ok",
                        },
                        None,
                    ),
                ) as probe,
                patch.object(server, "start_ssh_screen_session") as start,
            ):
                response = client.post(
                    "/api/research/servers/probe",
                    json={"server_id": "gpu-a", "project_id": "current"},
                )
                followup = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "current",
                        "run_id": created.json()["run"]["id"],
                        "message": "Show the timeline again.",
                    },
                )

        self.assertEqual(created.status_code, 200)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(followup.status_code, 200)
        self.assertEqual(response.json()["snapshots"][0]["server_id"], "gpu-a")
        self.assertTrue(
            any(
                event["type"] == "resource_snapshot" and event["subject_id"] == "gpu-a"
                for event in followup.json()["events"]
            )
        )
        probe.assert_called_once_with("alice@gpu-a", "/repo", password=None, timeout_seconds=15)
        start.assert_not_called()

    def test_research_run_chat_generates_plan_preview(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "remote_cwd": "/repo",
                    "tags": ["idea", "experiment"],
                },
            )
            run_response = client.post(
                "/api/research/runs",
                json={
                    "id": "rt-test",
                    "title": "Test",
                    "objective": "Explore an ARIS idea",
                    "permission_profile": "auto_safe_tasks",
                },
            )
            chat_response = client.post("/api/research/runs/rt-test/chat", json={"text": "Please plan three ARIS shards."})

        self.assertEqual(run_response.status_code, 200)
        self.assertEqual(chat_response.status_code, 200)
        self.assertEqual(chat_response.json()["messages"][-1]["role"], "assistant")
        self.assertEqual(len(chat_response.json()["preview"]["shards"]), 3)

    def test_research_plan_endpoint_persists_planned_shards(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "remote_cwd": "/repo",
                    "tags": ["idea", "experiment"],
                },
            )
            client.post(
                "/api/research/runs",
                json={"id": "rt-test", "title": "Test", "objective": "Explore an ARIS idea"},
            )

            response = client.post("/api/research/runs/rt-test/plan")
            detail = client.get("/api/research/runs/rt-test")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(detail.json()["run"]["status"], "planned")
        self.assertEqual(len(detail.json()["shards"]), 3)

    def test_research_plan_endpoint_updates_permission_profile_from_payload(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "remote_cwd": "/repo",
                    "tags": ["idea", "experiment"],
                    "permission_ceiling": "plan_only",
                    "permission_inherits_project": True,
                },
            )
            client.post(
                "/api/research/runs",
                json={
                    "id": "rt-test",
                    "title": "Test",
                    "objective": "Explore an ARIS idea",
                    "permission_profile": "ask_before_dispatch",
                },
            )

            response = client.post(
                "/api/research/runs/rt-test/plan",
                json={"permission_profile": "auto_safe_tasks"},
            )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["run"]["permission_profile"], "auto_safe_tasks")
        self.assertEqual(data["preview"]["run"]["permission_profile"], "auto_safe_tasks")
        self.assertEqual(data["preview"]["shards"][0]["permission"]["effective_profile"], "auto_safe_tasks")

    def test_research_dispatch_starts_safe_screen_and_records_session(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "remote_cwd": "/repo",
                    "tags": ["idea", "experiment"],
                },
            )
            client.post(
                "/api/research/runs",
                json={
                    "id": "rt-test",
                    "title": "Test",
                    "objective": "Explore",
                    "permission_profile": "full_auto_within_budget",
                },
            )
            client.post("/api/research/runs/rt-test/plan")
            started = {"started": True, "screen_session": "rt-rt-test-shard-idea", "cwd": "/repo", "command": "codex"}
            with patch.object(server, "start_ssh_screen_session", return_value=(started, None)) as start:
                response = client.post("/api/research/runs/rt-test/shards/shard-idea/dispatch", json={"approved": True})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["shard"]["status"], "running")
        start.assert_called_once()
        self.assertFalse(start.call_args.kwargs["full_access"])
        self.assertTrue(start.call_args.kwargs["worker_mode"])
        self.assertEqual(start.call_args.kwargs["required_skills"], ["idea-discovery"])
        self.assertGreater(start.call_args.kwargs["worker_timeout_seconds"], 0)
        self.assertIn("Use ARIS", start.call_args.kwargs["initial_prompt"])

    def test_research_dispatch_full_auto_uses_full_access_only_when_server_allows_it(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "remote_cwd": "/repo",
                    "tags": ["idea"],
                    "permission_ceiling": "full_auto_within_budget",
                    "allow_full_access_codex": True,
                },
            )
            client.post(
                "/api/research/runs",
                json={
                    "id": "rt-test",
                    "title": "Test",
                    "objective": "Explore",
                    "permission_profile": "full_auto_within_budget",
                },
            )
            client.post("/api/research/runs/rt-test/plan")
            started = {
                "started": True,
                "screen_session": "rt-rt-test-shard-idea",
                "cwd": "/repo",
                "command": "codex --dangerously-bypass-approvals-and-sandbox",
                "worker_lifecycle_path": "/repo/.clideck/lifecycle/rt-rt-test-shard-idea.json",
            }
            with patch.object(server, "start_ssh_screen_session", return_value=(started, None)) as start:
                response = client.post(
                    "/api/research/runs/rt-test/shards/shard-idea/dispatch",
                    json={"approved": True},
                )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(start.call_args.kwargs["full_access"])
        self.assertEqual(
            response.json()["shard"]["worker_lifecycle_path"],
            "/repo/.clideck/lifecycle/rt-rt-test-shard-idea.json",
        )

    def test_research_dispatch_uses_accepted_existing_code_binding_as_working_directory(self):
        from agent_console import server
        from agent_console.resource_binding import ProjectServerBinding
        from agent_console.research import ResearchProject, save_project_server_binding, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "remote_cwd": "/root",
                    "tags": ["idea", "experiment"],
                },
            )
            client.post(
                "/api/research/runs",
                json={
                    "id": "rt-test",
                    "title": "Test",
                    "objective": "Explore",
                    "permission_profile": "full_auto_within_budget",
                },
            )
            client.post("/api/research/runs/rt-test/plan")
            save_research_project(
                ResearchProject(id="current", title="Current", active_run_id="rt-test"),
                state_path,
            )
            save_project_server_binding(
                ProjectServerBinding(
                    project_id="current",
                    server_id="gpu-a",
                    inventory_revision="inventory-1",
                    status="accepted",
                    code_mode="reuse_existing",
                    code_path="/root/ProAssist-ours",
                ),
                state_path,
            )
            started = {
                "started": True,
                "screen_session": "rt-rt-test-shard-idea",
                "cwd": "/root/ProAssist-ours",
                "command": "codex",
            }
            with patch.object(server, "start_ssh_screen_session", return_value=(started, None)) as start:
                response = client.post(
                    "/api/research/runs/rt-test/shards/shard-idea/dispatch",
                    json={"approved": True},
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(start.call_args.kwargs["cwd"], "/root/ProAssist-ours")
        self.assertEqual(response.json()["shard"]["remote_cwd"], "/root/ProAssist-ours")

    def test_historical_run_dispatch_keeps_project_resource_binding_after_active_run_changes(self):
        from agent_console import server
        from agent_console.resource_binding import ProjectServerBinding
        from agent_console.research import (
            ProjectEvent,
            ResearchProject,
            append_project_event,
            save_project_server_binding,
            save_research_project,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "remote_cwd": "/root",
                    "tags": ["idea", "experiment"],
                },
            )
            client.post(
                "/api/research/runs",
                json={
                    "id": "rt-old",
                    "title": "Old run",
                    "objective": "Explore",
                    "permission_profile": "full_auto_within_budget",
                },
            )
            client.post("/api/research/runs/rt-old/plan")
            project = save_research_project(
                ResearchProject(id="current", title="Current", active_run_id="rt-old"),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-old-run",
                    project_id=project.id,
                    run_id="rt-old",
                    type="user_message",
                    source="test",
                ),
                state_path,
            )
            save_project_server_binding(
                ProjectServerBinding(
                    project_id=project.id,
                    server_id="gpu-a",
                    inventory_revision="inventory-1",
                    status="accepted",
                    code_mode="reuse_existing",
                    code_path="/root/ProAssist-ours",
                ),
                state_path,
            )
            save_research_project(replace(project, active_run_id="rt-new"), state_path)
            started = {
                "started": True,
                "screen_session": "rt-rt-old-shard-idea",
                "cwd": "/root/ProAssist-ours",
                "command": "codex",
            }
            with patch.object(server, "start_ssh_screen_session", return_value=(started, None)) as start:
                response = client.post(
                    "/api/research/runs/rt-old/shards/shard-idea/dispatch",
                    json={"approved": True},
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(start.call_args.kwargs["cwd"], "/root/ProAssist-ours")
        self.assertEqual(response.json()["shard"]["remote_cwd"], "/root/ProAssist-ours")

    def test_research_dispatch_queues_when_server_concurrency_is_full(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "remote_cwd": "/repo",
                    "tags": ["idea", "experiment"],
                    "max_concurrent_shards": 1,
                },
            )
            client.post(
                "/api/research/runs",
                json={
                    "id": "rt-test",
                    "title": "Test",
                    "objective": "Explore",
                    "permission_profile": "full_auto_within_budget",
                },
            )
            client.post("/api/research/runs/rt-test/plan")
            started = {"started": True, "screen_session": "rt-rt-test-shard-idea", "cwd": "/repo", "command": "codex"}
            with patch.object(server, "start_ssh_screen_session", return_value=(started, None)):
                client.post("/api/research/runs/rt-test/shards/shard-idea/dispatch", json={"approved": True})
                response = client.post("/api/research/runs/rt-test/shards/shard-refine/dispatch", json={"approved": True})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["shard"]["status"], "queued")

    def test_research_dispatch_blocks_shard_with_incomplete_dependencies(self):
        from agent_console import server
        from agent_console.research import ResearchShard, save_research_shards

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "remote_cwd": "/repo",
                    "tags": ["idea", "experiment"],
                },
            )
            client.post(
                "/api/research/runs",
                json={
                    "id": "rt-test",
                    "title": "Test",
                    "objective": "Explore",
                    "permission_profile": "full_auto_within_budget",
                },
            )
            save_research_shards(
                "rt-test",
                [
                    ResearchShard(
                        id="shard-lit",
                        run_id="rt-test",
                        title="Literature",
                        phase="research_lit",
                        status="running",
                        server_id="gpu-a",
                    ),
                    ResearchShard(
                        id="shard-experiment",
                        run_id="rt-test",
                        title="Experiment",
                        phase="experiment_bridge",
                        status="ready",
                        server_id="gpu-a",
                        depends_on=["shard-lit"],
                    ),
                ],
                app.state.agent_console.research_state_path,
            )
            started = {"started": True, "screen_session": "rt-rt-test-shard-experiment", "cwd": "/repo", "command": "codex"}
            with patch.object(server, "start_ssh_screen_session", return_value=(started, None)) as start:
                response = client.post("/api/research/runs/rt-test/shards/shard-experiment/dispatch", json={"approved": True})

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["queued"])
        self.assertTrue(data.get("blocked"))
        self.assertEqual(data["shard"]["status"], "blocked")
        self.assertIn("dependency shard-lit is incomplete", data["shard"]["last_error"])
        start.assert_not_called()

    def test_research_dispatch_blocks_when_remote_required_skill_is_missing(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"},
            )
            client.post(
                "/api/research/runs",
                json={
                    "id": "rt-test",
                    "title": "Test",
                    "objective": "Explore",
                    "permission_profile": "full_auto_within_budget",
                },
            )
            client.post("/api/research/runs/rt-test/plan")
            preflight = {
                "started": False,
                "preflight_failed": True,
                "skill_manifest": {
                    "requested": ["idea-discovery"],
                    "available": [],
                    "missing": ["idea-discovery"],
                },
            }
            with patch.object(
                server,
                "start_ssh_screen_session",
                return_value=(preflight, "missing required remote ARIS skills: idea-discovery"),
            ):
                response = client.post(
                    "/api/research/runs/rt-test/shards/shard-idea/dispatch",
                    json={"approved": True},
                )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["blocked"])
        self.assertEqual(response.json()["shard"]["status"], "blocked")
        self.assertIn("idea-discovery", response.json()["shard"]["last_error"])

    def test_research_dispatch_blocks_experiment_when_server_readiness_is_not_ready(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchShard, ServerReadiness
        from agent_console.research import save_research_project, save_research_shards, save_server_readiness

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "remote_cwd": "/repo",
                    "tags": ["experiment", "gpu"],
                    "permission_ceiling": "full_auto_within_budget",
                },
            )
            client.post(
                "/api/research/runs",
                json={
                    "id": "rt-test",
                    "title": "Test",
                    "objective": "Explore",
                    "permission_profile": "full_auto_within_budget",
                },
            )
            save_research_project(
                ResearchProject(id="current", title="Current", active_run_id="rt-test"),
                app.state.agent_console.research_state_path,
            )
            save_research_shards(
                "rt-test",
                [
                    ResearchShard(
                        id="shard-experiment",
                        run_id="rt-test",
                        title="Experiment",
                        phase="experiment_bridge",
                        status="ready",
                        risk="medium",
                        server_id="gpu-a",
                    ),
                ],
                app.state.agent_console.research_state_path,
            )
            save_server_readiness(
                ServerReadiness(
                    project_id="current",
                    server_id="gpu-a",
                    remote_workspace="/repo",
                    status="preparing",
                    last_error="setup still running",
                ),
                app.state.agent_console.research_state_path,
            )
            started = {"started": True, "screen_session": "rt-rt-test-shard-experiment", "cwd": "/repo", "command": "codex"}
            with patch.object(server, "start_ssh_screen_session", return_value=(started, None)) as start:
                response = client.post("/api/research/runs/rt-test/shards/shard-experiment/dispatch", json={"approved": True})

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["queued"])
        self.assertTrue(data.get("blocked"))
        self.assertEqual(data["shard"]["status"], "blocked")
        self.assertIn("server gpu-a readiness is preparing: setup still running", data["shard"]["last_error"])
        start.assert_not_called()

    def test_research_snapshot_uses_transient_host_config(self):
        from agent_console import server

        snapshot = HostSnapshot(host_id="research-gpu-a", host_label="GPU A", collected_at_ms=123)
        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "password": "secret", "remote_cwd": "/repo"},
            )
            client.post("/api/research/runs", json={"id": "rt-test", "title": "Test", "objective": "Explore"})
            with patch.object(server, "collect_ssh_snapshot", return_value=snapshot) as collect:
                response = client.get("/api/research/runs/rt-test/snapshot")

        self.assertEqual(response.status_code, 200)
        collect.assert_called_once_with("research-gpu-a", "GPU A", "alice@gpu-a", password="secret", timeout_seconds=15)

    def test_research_collect_writes_artifacts_and_updates_status(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "remote_cwd": "/repo",
                    "tags": ["idea", "experiment"],
                },
            )
            client.post("/api/research/runs", json={"id": "rt-test", "title": "Test", "objective": "Explore"})
            client.post("/api/research/runs/rt-test/plan")
            expected_files = [
                {"path": "RESEARCH_BRIEF.md", "size": 5, "content": "hello"},
                {"path": "idea-stage/IDEA_REPORT.md", "size": 6, "content": "report"},
                {"path": "idea-stage/IDEA_CANDIDATES.md", "size": 10, "content": "candidates"},
            ]
            with patch.object(
                server,
                "collect_ssh_artifacts",
                return_value=(expected_files, [], None),
            ) as collect:
                response = client.post("/api/research/runs/rt-test/shards/shard-idea/collect")
            artifact_exists = (
                Path(tmp) / "runs" / "rt-test" / "shards" / "shard-idea" / "artifacts" / "RESEARCH_BRIEF.md"
            ).exists()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["shard"]["artifact_status"], "collected")
        self.assertEqual(
            collect.call_args.args[2],
            ["RESEARCH_BRIEF.md", "idea-stage/IDEA_REPORT.md", "idea-stage/IDEA_CANDIDATES.md"],
        )
        self.assertTrue(artifact_exists)

    def test_research_collect_retries_accepted_binding_path_when_dispatch_cwd_is_empty(self):
        from agent_console import server
        from agent_console.research import (
            ProjectServerBinding,
            ResearchProject,
            ResearchShard,
            save_project_server_binding,
            save_research_project,
            save_research_shards,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/root"},
            )
            client.post("/api/research/runs", json={"id": "rt-test", "title": "Test", "objective": "Explore"})
            save_research_project(
                ResearchProject(id="project-a", title="Project A", active_run_id="rt-test"),
                state_path,
            )
            save_project_server_binding(
                ProjectServerBinding(
                    project_id="project-a",
                    server_id="gpu-a",
                    inventory_revision="inventory-a",
                    version=1,
                    status="accepted",
                    code_mode="reuse_existing",
                    code_candidate_id="code-a",
                    code_path="/root/ProAssist-ours",
                ),
                state_path,
            )
            save_research_shards(
                "rt-test",
                [
                    ResearchShard(
                        id="shard-audit",
                        run_id="rt-test",
                        title="Audit",
                        phase="analysis",
                        status="completed",
                        server_id="gpu-a",
                        remote_cwd="/root",
                        expected_artifacts=["RESEARCH_BRIEF.md"],
                    )
                ],
                state_path,
            )
            expected_files = [{"path": "RESEARCH_BRIEF.md", "size": 5, "content": "hello"}]
            with patch.object(
                server,
                "collect_ssh_artifacts",
                side_effect=[([], [], None), (expected_files, [], None)],
            ) as collect:
                response = client.post("/api/research/runs/rt-test/shards/shard-audit/collect")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["shard"]["artifact_status"], "collected")
        self.assertEqual([call.args[1] for call in collect.call_args_list], ["/root", "/root/ProAssist-ours"])

    def test_research_collect_marks_partial_when_expected_artifact_is_missing(self):
        from agent_console import server
        from agent_console.research import ResearchShard, save_research_shards

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"},
            )
            client.post("/api/research/runs", json={"id": "rt-test", "title": "Test", "objective": "Explore"})
            save_research_shards(
                "rt-test",
                [
                    ResearchShard(
                        id="shard-exp",
                        run_id="rt-test",
                        title="Experiment",
                        phase="experiment_bridge",
                        status="completed",
                        server_id="gpu-a",
                        remote_cwd="/repo",
                        expected_artifacts=["RESULT.md", "metrics.json"],
                    )
                ],
                app.state.agent_console.research_state_path,
            )
            with patch.object(
                server,
                "collect_ssh_artifacts",
                return_value=([{"path": "RESULT.md", "size": 5, "content": "done"}], [], None),
            ) as collect:
                response = client.post("/api/research/runs/rt-test/shards/shard-exp/collect")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(collect.call_args.args[2], ["RESULT.md", "metrics.json"])
        self.assertEqual(response.json()["shard"]["artifact_status"], "partial")
        self.assertIn("missing expected artifacts: metrics.json", response.json()["error"])

    def test_research_summarize_creates_summary_file(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-test", "title": "Test", "objective": "Explore"})
            response = client.post("/api/research/runs/rt-test/summarize")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Research Run Summary", response.json()["summary"])

    def test_research_project_chat_creates_run_and_preview_without_dispatch(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "remote_cwd": "/repo",
                    "tags": ["idea", "experiment"],
                },
            )
            with patch.object(server, "start_ssh_screen_session") as start:
                response = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "current",
                        "title": "Compression project",
                        "message": "Explore this project toward LLM inference compression.",
                        "permission_profile": "ask_before_dispatch",
                    },
                )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["project"]["id"], "current")
        self.assertEqual(data["project"]["active_run_id"], data["run"]["id"])
        self.assertIn("LLM inference compression", data["run"]["objective"])
        self.assertEqual(data["messages"][0]["role"], "user")
        self.assertEqual(len(data["preview"]["shards"]), 3)
        self.assertGreaterEqual(len(data["shards"]), 2)
        self.assertIn("intent", data)
        self.assertIn("events", data)
        self.assertIn("patch", data)
        self.assertEqual(data["resource_snapshots"], [])
        self.assertGreaterEqual(len(data["dispatch_decisions"]), 1)
        self.assertTrue(all(row["decision"] == "hold" for row in data["dispatch_decisions"]))
        self.assertTrue(
            all("no fresh resource snapshot" in row["blocking_reasons"] for row in data["dispatch_decisions"])
        )
        self.assertIn("next_actions", data)
        self.assertEqual(data["next_actions"][0]["action"], "probe_resources")
        start.assert_not_called()

    def test_research_project_chat_uses_aris_manager_plan_without_dispatch(self):
        from agent_console import server

        manager_payload = {
            "assistant_summary": "ARIS Manager planned baseline reproduction before novelty exploration.",
            "manager_stage": "baseline_reproduction",
            "plan_operations": [
                {"op": "update_intent", "path": "/preferred_workflows/-", "value": "research-pipeline"},
                {
                    "op": "create_or_update_shard",
                    "shard": {
                        "id": "shard-baseline-repro",
                        "run_id": "manager-filled-later",
                        "title": "Baseline reproduction audit",
                        "phase": "experiment_bridge",
                        "status": "draft",
                        "risk": "medium",
                        "prompt": "Use ARIS experiment-bridge to reproduce the paper baseline, then report blockers.",
                        "expected_artifacts": ["repro/BASELINE_REPORT.md"],
                        "resource_request": {
                            "kind": "experiment",
                            "gpu": "single",
                            "estimated_hours": 2,
                            "preferred_tags": ["gpu", "experiment"],
                        },
                    },
                },
            ],
            "actions": [
                {
                    "action": "prepare_server",
                    "title": "Prepare server for baseline reproduction",
                    "reason": "baseline reproduction needs code, data, and env readiness",
                    "requires_confirmation": True,
                    "safe_auto": False,
                    "risk": "medium",
                    "shard_id": "shard-baseline-repro",
                },
                {
                    "action": "schedule",
                    "title": "Schedule baseline after readiness",
                    "reason": "resource-aware scheduling should happen after server readiness",
                    "requires_confirmation": True,
                    "safe_auto": False,
                    "risk": "medium",
                    "shard_id": "shard-baseline-repro",
                },
            ],
        }

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"},
            )
            with (
                patch.object(server, "_run_aris_manager_planner", return_value=(manager_payload, None)) as manager,
                patch.object(server, "start_ssh_screen_session") as start,
            ):
                response = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "current",
                        "title": "Paper Reproduction",
                        "message": "First reproduce this paper, then explore new ideas.",
                        "orchestration_mode": "suggest_next",
                    },
                )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        shard_by_id = {row["id"]: row for row in data["shards"]}
        action_by_name = {row["action"]: row for row in data["actions"]}

        self.assertEqual(data["manager"]["status"], "used")
        self.assertEqual(data["manager"]["stage"], "baseline_reproduction")
        self.assertIn("ARIS Manager planned baseline reproduction", data["messages"][-1]["text"])
        self.assertIn("research-pipeline", data["intent"]["preferred_workflows"])
        self.assertIn("shard-baseline-repro", shard_by_id)
        self.assertEqual(shard_by_id["shard-baseline-repro"]["run_id"], data["run"]["id"])
        self.assertEqual(shard_by_id["shard-baseline-repro"]["phase"], "experiment_bridge")
        self.assertIn("prepare_server", action_by_name)
        self.assertIn("schedule", action_by_name)
        self.assertEqual(action_by_name["prepare_server"]["status"], "pending")
        self.assertTrue(action_by_name["prepare_server"]["requires_confirmation"])
        self.assertIn("prepare_server", {row["action"] for row in data["pending_actions"]})
        manager.assert_called_once()
        start.assert_not_called()

    def test_research_project_chat_falls_back_when_aris_manager_plan_is_unsafe(self):
        from agent_console import server

        manager_payload = {
            "assistant_summary": "Dispatch the shard now.",
            "plan_operations": [{"op": "dispatch_shard", "shard_id": "shard-baseline"}],
            "actions": [{"action": "dispatch", "title": "Dispatch immediately", "requires_confirmation": False}],
        }

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            with (
                patch.object(server, "_run_aris_manager_planner", return_value=(manager_payload, None)),
                patch.object(server, "start_ssh_screen_session") as start,
            ):
                response = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "current",
                        "message": "Explore low-bit KV cache compression with literature first.",
                    },
                )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["manager"]["status"], "fallback")
        self.assertIn("unsupported plan operation", data["manager"]["error"])
        self.assertEqual(data["patch"]["status"], "applied")
        self.assertIn("low-bit KV cache compression", data["intent"]["direction"])
        self.assertTrue(all(row["action"] != "dispatch" for row in data["actions"]))
        start.assert_not_called()

    def test_research_project_chat_allows_manager_answer_without_plan_changes(self):
        from agent_console import server

        manager_payload = {
            "assistant_summary": "The current project has no dispatched shards yet; the next safe step is to inspect available servers.",
            "manager_stage": "project_status",
            "_manager_thread_id": "research-manager-current",
            "_manager_turn_id": "turn-status-1",
            "plan_operations": [],
            "actions": [],
        }

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            with (
                patch.object(server, "_run_aris_manager_planner", return_value=(manager_payload, None)),
                patch.object(server, "start_ssh_screen_session") as start,
            ):
                response = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "current",
                        "message": "先解释一下现在项目状态，不要改计划。",
                        "use_aris_manager": True,
                    },
                )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["manager"]["status"], "used")
        self.assertEqual(data["manager"]["stage"], "project_status")
        self.assertIsNone(data["patch"])
        self.assertEqual(data["shards"], [])
        self.assertEqual(data["pending_actions"], [])
        self.assertIn("no dispatched shards", data["messages"][-1]["text"])
        start.assert_not_called()

    def test_run_aris_manager_planner_extracts_structured_json_from_app_server(self):
        from agent_console import server
        from agent_console.app_server import AppServerResult
        from agent_console.research import LocalWorkspace, ProjectEvent, ResearchProject, ResearchRun

        app = server.create_app()
        project = ResearchProject(
            id="current",
            title="Current",
            active_run_id="rt-test",
            aris_manager_thread_id="019f5211-1111-7111-8111-111111111111",
            aris_manager_model="gpt-5.5",
            aris_manager_effort="high",
        )
        run = ResearchRun(id="rt-test", title="Current", objective="Explore")
        event = ProjectEvent(
            id="evt-user",
            project_id="current",
            run_id="rt-test",
            type="user_message",
            source="chat",
            payload={"message": "reproduce the paper before exploring ideas"},
        )
        response_text = """```json
{
  "assistant_summary": "Plan baseline reproduction first.",
  "manager_stage": "baseline_reproduction",
  "plan_operations": [
    {"op": "update_intent", "path": "/preferred_workflows/-", "value": "research-pipeline"}
  ],
  "actions": [{"action": "probe_resources", "title": "Probe resources"}]
}
```"""
        app_result = AppServerResult(
            mode="app-server",
            thread_id="research-manager-current",
            turn_id="turn-1",
            response={"text": response_text},
        )

        with tempfile.TemporaryDirectory() as tmp:
            workspace = LocalWorkspace(id="ws-current", project_id="current", local_root=tmp)
            with (
                patch.dict(os.environ, {"CLIDECK_RESEARCH_ARIS_MANAGER": "1"}),
                patch.object(server, "_local_workspace_for_project", return_value=workspace),
                patch.object(
                    server,
                    "_prepare_local_codex_app_server_thread",
                    return_value=(project.aris_manager_thread_id, "resumed", None),
                ),
                patch.object(server, "_send_local_codex_app_server_prompt", return_value=(app_result, None)) as send_prompt,
            ):
                payload, error = server._run_aris_manager_planner(
                    app, project, run, event, "reproduce the paper before exploring ideas"
                )

        self.assertIsNone(error)
        self.assertEqual(payload["manager_stage"], "baseline_reproduction")
        self.assertEqual(payload["actions"][0]["action"], "probe_resources")
        self.assertIn("Continue the same CliDeck research conversation", send_prompt.call_args.args[2])
        self.assertIn("structured JSON envelope", send_prompt.call_args.args[2])
        self.assertNotIn("normal multi-turn project conversation", send_prompt.call_args.args[2])
        self.assertEqual(send_prompt.call_args.args[1], "019f5211-1111-7111-8111-111111111111")
        self.assertEqual(send_prompt.call_args.kwargs["cwd"], str(Path(tmp).resolve()))
        self.assertEqual(send_prompt.call_args.kwargs["model"], "gpt-5.5")
        self.assertEqual(send_prompt.call_args.kwargs["effort"], "high")
        self.assertEqual(send_prompt.call_args.kwargs["approval_policy"], "on-request")
        self.assertEqual(send_prompt.call_args.kwargs["sandbox_policy"]["type"], "workspaceWrite")
        self.assertEqual(send_prompt.call_args.kwargs["output_schema"], server._aris_manager_output_schema(run.id))

    def test_run_aris_manager_planner_passes_exact_policy_and_records_immutable_snapshot(self):
        from agent_console import server
        from agent_console.app_server import AppServerResult
        from agent_console.research import (
            LocalWorkspace,
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            load_project_events,
            save_local_workspace,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f5700-1111-7111-8111-111111111111"

        class FakeAppServer:
            def __init__(self):
                self.started_threads = []
                self.started_turns = []

            def start_thread(self, *, cwd=None, model=None):
                self.started_threads.append({"cwd": cwd, "model": model})
                return thread_id

            def start_turn(self, candidate_thread_id, text, **options):
                self.started_turns.append((candidate_thread_id, text, options))
                return AppServerResult(mode="app-server", thread_id=candidate_thread_id, turn_id="turn-policy")

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            workspace_root = Path(tmp) / "workspace"
            workspace_root.mkdir()
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            fake = FakeAppServer()
            app.state.agent_console.codex_app_server = fake
            workspace = save_local_workspace(
                LocalWorkspace(id="ws-current", project_id="current", local_root=str(workspace_root)),
                state_path,
            )
            project = save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id="rt-current",
                    local_workspace_id=workspace.id,
                    aris_manager_access_mode="workspace_write",
                    aris_manager_approval_policy="on_request",
                ),
                state_path,
            )
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            event = ProjectEvent(id="evt-policy", project_id=project.id, run_id=run.id, type="user_message", source="chat")

            payload, error = server._run_aris_manager_planner(app, project, run, event, "Inspect and continue", enabled=True)
            events = load_project_events(project.id, state_path)

        expected_cwd = str(workspace_root.resolve())
        expected_sandbox = {
            "type": "workspaceWrite",
            "writableRoots": [expected_cwd],
            "networkAccess": False,
            "excludeTmpdirEnvVar": True,
            "excludeSlashTmp": True,
        }
        expected_policy = {
            "access_mode": "workspace_write",
            "approval_policy": "on_request",
            "cwd": expected_cwd,
            "sandbox_policy": expected_sandbox,
            "app_server_approval_policy": "on-request",
        }
        self.assertIsNone(error)
        self.assertTrue(payload["_pending_reconcile"])
        self.assertEqual(fake.started_threads, [{"cwd": expected_cwd, "model": project.aris_manager_model}])
        turn_options = fake.started_turns[0][2]
        self.assertEqual(turn_options["cwd"], expected_cwd)
        self.assertEqual(turn_options["approval_policy"], "on-request")
        self.assertEqual(turn_options["sandbox_policy"], expected_sandbox)
        self.assertEqual(turn_options["output_schema"], server._aris_manager_output_schema(run.id))
        started = [row for row in events if row.type == "manager_turn_started"][-1]
        self.assertEqual(started.payload["controller_policy"], expected_policy)
        turn_options["sandbox_policy"]["writableRoots"].append("tampered")
        self.assertEqual(started.payload["controller_policy"], expected_policy)

    def test_run_aris_manager_planner_rejects_missing_or_deleted_workspace_before_thread_activity(self):
        from agent_console import server
        from agent_console.research import LocalWorkspace, ProjectEvent, ResearchProject, ResearchRun

        app = server.create_app()
        project = ResearchProject(id="current", title="Current", active_run_id="rt-current")
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce")
        event = ProjectEvent(id="evt-invalid", project_id=project.id, run_id=run.id, type="user_message", source="chat")

        with tempfile.TemporaryDirectory() as tmp:
            deleted = Path(tmp) / "deleted"
            invalid_workspaces = [
                None,
                LocalWorkspace(id="ws-deleted", project_id=project.id, local_root=str(deleted)),
            ]
            for workspace in invalid_workspaces:
                with self.subTest(workspace=workspace):
                    with (
                        patch.object(server, "_local_workspace_for_project", return_value=workspace),
                        patch.object(server, "_prepare_local_codex_app_server_thread") as prepare,
                        patch.object(server, "_codex_app_server") as app_server,
                    ):
                        payload, error = server._run_aris_manager_planner(
                            app, project, run, event, "Continue", enabled=True
                        )

                    self.assertIsNone(payload)
                    self.assertIn("valid local project", error)
                    prepare.assert_not_called()
                    app_server.assert_not_called()

    def test_run_aris_manager_planner_rejects_workspace_deleted_after_policy_validation(self):
        from agent_console import server
        from agent_console.research import LocalWorkspace, ProjectEvent, ResearchProject, ResearchRun

        thread_id = "019f5720-1111-7111-8111-111111111111"

        class FakeAppServer:
            def __init__(self):
                self.activity = []

            def terminal_turn(self, candidate_thread_id, turn_id):
                return None

            def active_turn(self, candidate_thread_id):
                return None

            def read_turn(self, candidate_thread_id, turn_id):
                return None

            def resume_thread(self, candidate_thread_id, **options):
                self.activity.append(("resume", candidate_thread_id, options))
                return candidate_thread_id

            def start_thread(self, **options):
                self.activity.append(("start", options))
                return thread_id

        with tempfile.TemporaryDirectory() as tmp:
            workspace_root = Path(tmp) / "workspace"
            workspace_root.mkdir()
            workspace = LocalWorkspace(id="ws-current", project_id="current", local_root=str(workspace_root))
            project = ResearchProject(
                id="current",
                title="Current",
                active_run_id="rt-current",
                local_workspace_id=workspace.id,
                aris_manager_thread_id=thread_id,
            )
            run = ResearchRun(id="rt-current", title="Current", objective="Reproduce")
            event = ProjectEvent(id="evt-race", project_id=project.id, run_id=run.id, type="user_message", source="chat")
            app = server.create_app()
            fake = FakeAppServer()
            app.state.agent_console.codex_app_server = fake
            original_effective_policy = server._research_manager_effective_policy

            def resolve_then_delete(candidate_project, candidate_workspace):
                effective = original_effective_policy(candidate_project, candidate_workspace)
                workspace_root.rmdir()
                return effective

            with (
                patch.object(server, "_local_workspace_for_project", return_value=workspace),
                patch.object(server, "_research_manager_effective_policy", side_effect=resolve_then_delete),
            ):
                payload, error = server._run_aris_manager_planner(app, project, run, event, "Continue", enabled=True)

        self.assertIsNone(payload)
        self.assertIn("cwd", error.lower())
        self.assertIn("existing absolute directory", error.lower())
        self.assertEqual(fake.activity, [])

    def test_run_aris_manager_planner_bootstraps_once_then_sends_state_delta(self):
        from agent_console import server
        from agent_console.app_server import AppServerResult
        from agent_console.research import (
            LocalWorkspace,
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            append_project_event,
            load_project_events,
            load_research_projects,
            save_local_workspace,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f55c0-1111-7111-8111-111111111111"

        class FakeAppServer:
            def __init__(self):
                self.prompts = []
                self.resumed = []

            def start_thread(self, *, cwd=None, model=None):
                return thread_id

            def resume_thread(self, candidate_thread_id, *, cwd=None, path=None):
                self.resumed.append(candidate_thread_id)
                return candidate_thread_id

            def start_turn(self, candidate_thread_id, text, **options):
                self.prompts.append(text)
                return AppServerResult(
                    mode="app-server",
                    thread_id=candidate_thread_id,
                    turn_id=f"turn-{len(self.prompts)}",
                    response={"turn": {"id": f"turn-{len(self.prompts)}"}},
                )

            def active_turn(self, candidate_thread_id):
                return None

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            fake = FakeAppServer()
            app.state.agent_console.codex_app_server = fake
            workspace_root = Path(tmp) / "workspace"
            workspace_root.mkdir()
            workspace = save_local_workspace(
                LocalWorkspace(id="ws-current", project_id="current", local_root=str(workspace_root)),
                state_path,
            )
            project = save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id="rt-current",
                    local_workspace_id=workspace.id,
                ),
                state_path,
            )
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            event_1 = append_project_event(
                ProjectEvent(id="evt-1", project_id="current", run_id=run.id, type="user_message", source="chat"),
                state_path,
            )
            event_2 = append_project_event(
                ProjectEvent(id="evt-2", project_id="current", run_id=run.id, type="user_message", source="chat"),
                state_path,
            )
            with patch.object(
                server,
                "_compact_aris_manager_state",
                side_effect=[
                    {"workflow": {"phase": "reproduction", "gate": "bind_workspace"}},
                    {"workflow": {"phase": "reproduction", "gate": "run_baseline"}},
                ],
            ):
                first, first_error = server._run_aris_manager_planner(
                    app, project, run, event_1, "Start reproduction", enabled=True
                )
                persisted_project = load_research_projects(state_path)[0]
                second, second_error = server._run_aris_manager_planner(
                    app, persisted_project, run, event_2, "Continue", enabled=True
                )
            events = load_project_events("current", state_path)

        self.assertIsNone(first_error)
        self.assertIsNone(second_error)
        self.assertTrue(first["_pending_reconcile"])
        self.assertTrue(second["_pending_reconcile"])
        self.assertIn("You are the ARIS Manager", fake.prompts[0])
        self.assertNotIn("You are the ARIS Manager", fake.prompts[1])
        self.assertIn('"gate": "run_baseline"', fake.prompts[1])
        self.assertNotIn('"phase": "reproduction"', fake.prompts[1])
        self.assertEqual(fake.resumed, [thread_id])
        starts = [event for event in events if event.type == "manager_turn_started"]
        self.assertEqual([event.payload["prompt_kind"] for event in starts], ["bootstrap", "incremental"])
        self.assertEqual(starts[0].payload["source_user_event_id"], "evt-1")
        self.assertEqual(starts[1].payload["source_user_event_id"], "evt-2")

    def test_run_aris_manager_planner_recreates_legacy_context_full_thread_before_new_turn(self):
        from agent_console import server
        from agent_console.app_server import AppServerResult
        from agent_console.research import LocalWorkspace, ProjectEvent, ResearchProject, ResearchRun

        old_thread = "019f55f0-1111-7111-8111-111111111111"
        new_thread = "019f55f0-2222-7222-8222-222222222222"

        class FakeAppServer:
            def __init__(self):
                self.resumed = []
                self.prompts = []

            def terminal_turn(self, thread_id, turn_id):
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "failed",
                    "message": "context full",
                    "codex_error_info": "contextWindowExceeded",
                }

            def start_thread(self, *, cwd=None, model=None):
                return new_thread

            def resume_thread(self, thread_id, **options):
                self.resumed.append(thread_id)
                return thread_id

            def start_turn(self, thread_id, text, **options):
                self.prompts.append(text)
                return AppServerResult(mode="app-server", thread_id=thread_id, turn_id="turn-new")

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            fake = FakeAppServer()
            app.state.agent_console.codex_app_server = fake
            workspace_root = Path(tmp) / "workspace"
            workspace_root.mkdir()
            workspace = LocalWorkspace(id="ws-current", project_id="current", local_root=str(workspace_root))
            project = ResearchProject(
                id="current",
                title="Current",
                active_run_id="rt-current",
                local_workspace_id=workspace.id,
                aris_manager_thread_id=old_thread,
                aris_manager_last_turn_id="turn-old",
            )
            run = ResearchRun(id="rt-current", title="Current", objective="Reproduce")
            event = ProjectEvent(id="evt-new", project_id="current", run_id=run.id, type="user_message", source="chat")
            with (
                patch.object(server, "_local_workspace_for_project", return_value=workspace),
                patch.object(server, "_compact_aris_manager_state", return_value={}),
            ):
                payload, error = server._run_aris_manager_planner(
                    app, project, run, event, "Try a fresh continuation", enabled=True
                )

        self.assertIsNone(error)
        self.assertTrue(payload["_pending_reconcile"])
        self.assertEqual(payload["_manager_thread_id"], new_thread)
        self.assertEqual(fake.resumed, [])
        self.assertIn("You are the ARIS Manager", fake.prompts[0])

    def test_research_manager_prompt_replaces_legacy_thread_id_with_real_app_server_thread(self):
        from agent_console import server
        from agent_console.app_server import AppServerResult

        real_thread_id = "019f5211-2222-7222-8222-222222222222"

        class FakeAppServer:
            def __init__(self):
                self.started = []
                self.turns = []

            def start_thread(self, *, cwd=None, model=None):
                self.started.append({"cwd": cwd, "model": model})
                return real_thread_id

            def start_turn(self, thread_id, text, **options):
                self.turns.append((thread_id, text, options))
                return AppServerResult(mode="app-server", thread_id=thread_id, turn_id="turn-1")

        app = server.create_app()
        fake = FakeAppServer()
        app.state.agent_console.codex_app_server = fake

        with tempfile.TemporaryDirectory() as tmp:
            result, error = server._send_local_codex_app_server_prompt(
                app,
                "research-manager-ai-bddb1094",
                "continue research",
                cwd=tmp,
                model="gpt-5.6-sol",
                effort="high",
                create_thread_if_invalid=True,
            )

        self.assertIsNone(error)
        self.assertEqual(result.thread_id, real_thread_id)
        self.assertEqual(fake.started, [{"cwd": tmp, "model": "gpt-5.6-sol"}])
        self.assertEqual(fake.turns[0][0], real_thread_id)
        self.assertFalse(fake.turns[0][2]["resume"])
        self.assertEqual(fake.turns[0][2]["effort"], "high")

    def test_app_server_result_text_ignores_turn_metadata_without_content(self):
        from agent_console import server
        from agent_console.app_server import AppServerResult

        result = AppServerResult(
            mode="app-server",
            thread_id="research-manager-current",
            turn_id="turn-1",
            response={"turn": {"id": "turn-1"}},
        )

        self.assertEqual(server._app_server_result_text(result), "")

    def test_run_aris_manager_planner_can_be_enabled_per_chat_payload(self):
        from agent_console import server
        from agent_console.app_server import AppServerResult

        response_text = """{
  "assistant_summary": "Manager enabled for this chat.",
  "manager_stage": "idea_discovery",
  "plan_operations": [
    {"op": "update_intent", "path": "/preferred_workflows/-", "value": "idea-discovery"}
  ],
  "actions": []
}"""
        app_result = AppServerResult(
            mode="app-server",
            thread_id="research-manager-current",
            turn_id="turn-1",
            response={"text": response_text},
        )

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/projects/current/workspace", json={"local_root": tmp})
            with (
                patch.object(
                    server,
                    "_prepare_local_codex_app_server_thread",
                    return_value=("research-manager-current", "created", None),
                ),
                patch.object(server, "_send_local_codex_app_server_prompt", return_value=(app_result, None)) as send_prompt,
            ):
                response = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "current",
                        "message": "Explore a new idea direction.",
                        "use_aris_manager": True,
                    },
                )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["manager"]["status"], "used")
        self.assertEqual(data["manager"]["stage"], "idea_discovery")
        self.assertEqual(data["manager"]["thread_id"], "research-manager-current")
        self.assertEqual(data["manager"]["turn_id"], "turn-1")
        self.assertEqual(data["project"]["aris_manager_thread_id"], "research-manager-current")
        self.assertEqual(data["project"]["aris_manager_last_turn_id"], "turn-1")
        self.assertIn("idea-discovery", data["intent"]["preferred_workflows"])
        assistant_events = [event for event in data["events"] if event["type"] == "assistant_message"]
        self.assertEqual(assistant_events[-1]["payload"]["manager"]["thread_id"], "research-manager-current")
        self.assertEqual(assistant_events[-1]["payload"]["manager"]["turn_id"], "turn-1")
        send_prompt.assert_called_once()

    def test_research_project_manager_profile_lists_codex_thread_and_approvals(self):
        from agent_console import server
        from agent_console.research import LocalWorkspace, ResearchProject, save_local_workspace, save_research_project

        class FakeAppServer:
            def pending_approvals(self, thread_id):
                return [
                    {
                        "id": "approval-1",
                        "thread_id": thread_id,
                        "kind": "command",
                        "title": "Command approval",
                        "detail": "python train.py",
                    }
                ]

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            workspace = save_local_workspace(
                LocalWorkspace(id="ws-current", project_id="current", local_root=str(Path(tmp))),
                app.state.agent_console.research_state_path,
            )
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    local_workspace_id=workspace.id,
                    aris_manager_thread_id="research-manager-current",
                    aris_manager_last_turn_id="turn-1",
                ),
                app.state.agent_console.research_state_path,
            )

            response = TestClient(app).get("/api/research/projects/current/manager")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["manager"]["thread_id"], "research-manager-current")
        self.assertEqual(data["manager"]["last_turn_id"], "turn-1")
        self.assertIn("codex resume", data["manager"]["resume_command"])
        self.assertEqual(data["manager"]["approvals"][0]["detail"], "python train.py")

    def test_research_manager_models_route_normalizes_app_server_catalog(self):
        from agent_console import server

        class FakeAppServer:
            def list_models(self):
                return [
                    {
                        "id": "gpt-5.5",
                        "model": "gpt-5.5",
                        "displayName": "GPT-5.5",
                        "description": "Frontier model",
                        "isDefault": True,
                        "defaultReasoningEffort": "medium",
                        "supportedReasoningEfforts": [
                            {"reasoningEffort": "low", "description": "Fast"},
                            {"reasoningEffort": "medium", "description": "Balanced"},
                            {"reasoningEffort": "high", "description": "Deep"},
                        ],
                    }
                ]

        app = server.create_app()
        app.state.agent_console.codex_app_server = FakeAppServer()

        response = TestClient(app).get("/api/research/manager/models")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["models"][0],
            {
                "id": "gpt-5.5",
                "model": "gpt-5.5",
                "display_name": "GPT-5.5",
                "description": "Frontier model",
                "is_default": True,
                "default_effort": "medium",
                "supported_efforts": [
                    {"effort": "low", "description": "Fast"},
                    {"effort": "medium", "description": "Balanced"},
                    {"effort": "high", "description": "Deep"},
                ],
            },
        )
        self.assertEqual(
            response.json()["models"][1],
            {
                "id": "gpt-5.6-sol",
                "model": "gpt-5.6-sol",
                "display_name": "GPT-5.6 SOL",
                "description": "Provider-verified supplemental model",
                "is_default": False,
                "default_effort": "medium",
                "supported_efforts": [
                    {"effort": "low", "description": ""},
                    {"effort": "medium", "description": ""},
                    {"effort": "high", "description": ""},
                    {"effort": "xhigh", "description": ""},
                ],
            },
        )

    def test_research_manager_models_route_does_not_duplicate_supplemental_model(self):
        from agent_console import server

        class FakeAppServer:
            def list_models(self):
                return [
                    {
                        "id": "gpt-5.6-sol",
                        "model": "gpt-5.6-sol",
                        "displayName": "GPT-5.6 SOL",
                    }
                ]

        app = server.create_app()
        app.state.agent_console.codex_app_server = FakeAppServer()

        response = TestClient(app).get("/api/research/manager/models")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [row["model"] for row in response.json()["models"]],
            ["gpt-5.6-sol"],
        )

    def test_research_manager_settings_route_persists_project_model_and_effort(self):
        from agent_console import server
        from agent_console.research import ResearchProject, load_research_projects, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            save_research_project(
                ResearchProject(id="current", title="Current"),
                app.state.agent_console.research_state_path,
            )

            response = TestClient(app).post(
                "/api/research/projects/current/manager/settings",
                json={"model": "gpt-5.5", "effort": "xhigh"},
            )
            stored = load_research_projects(app.state.agent_console.research_state_path)[0]

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["project"]["aris_manager_model"], "gpt-5.5")
        self.assertEqual(response.json()["project"]["aris_manager_effort"], "xhigh")
        self.assertEqual(stored.aris_manager_model, "gpt-5.5")
        self.assertEqual(stored.aris_manager_effort, "xhigh")

    def test_research_manager_effective_policy_maps_workspace_write_exactly(self):
        from agent_console import server
        from agent_console.research import LocalWorkspace, ResearchProject

        with tempfile.TemporaryDirectory() as tmp:
            policy = server._research_manager_effective_policy(
                ResearchProject(
                    id="current",
                    title="Current",
                    aris_manager_access_mode="workspace_write",
                    aris_manager_approval_policy="on_request",
                ),
                LocalWorkspace(id="ws-current", project_id="current", local_root=tmp),
            )

        self.assertEqual(
            policy,
            {
                "cwd": str(Path(tmp).resolve()),
                "approval_policy": "on-request",
                "sandbox_policy": {
                    "type": "workspaceWrite",
                    "writableRoots": [str(Path(tmp).resolve())],
                    "networkAccess": False,
                    "excludeTmpdirEnvVar": True,
                    "excludeSlashTmp": True,
                },
            },
        )

    def test_research_manager_effective_policy_maps_other_access_and_approval_values(self):
        from agent_console import server
        from agent_console.research import LocalWorkspace, ResearchProject

        with tempfile.TemporaryDirectory() as tmp:
            workspace = LocalWorkspace(id="ws-current", project_id="current", local_root=tmp)
            read_only = server._research_manager_effective_policy(
                ResearchProject(
                    id="current",
                    title="Current",
                    aris_manager_access_mode="read_only",
                    aris_manager_approval_policy="untrusted",
                ),
                workspace,
            )
            full_access = server._research_manager_effective_policy(
                ResearchProject(
                    id="current",
                    title="Current",
                    aris_manager_access_mode="full_access",
                    aris_manager_approval_policy="never",
                ),
                workspace,
            )

        resolved = str(Path(tmp).resolve())
        self.assertEqual(
            read_only,
            {"cwd": resolved, "approval_policy": "untrusted", "sandbox_policy": {"type": "readOnly", "networkAccess": False}},
        )
        self.assertEqual(
            full_access,
            {"cwd": resolved, "approval_policy": "never", "sandbox_policy": {"type": "dangerFullAccess"}},
        )

    def test_research_manager_effective_policy_rejects_missing_or_invalid_workspace(self):
        from agent_console import server
        from agent_console.research import LocalWorkspace, ResearchProject

        project = ResearchProject(id="current", title="Current")
        with self.assertRaisesRegex(ValueError, "select a valid local project"):
            server._research_manager_effective_policy(project, None)
        with tempfile.TemporaryDirectory() as tmp:
            deleted = Path(tmp) / "deleted"
            relative = LocalWorkspace(id="ws-relative", project_id="current", local_root="relative")
            invalid = LocalWorkspace(id="ws-deleted", project_id="current", local_root=str(deleted))
            with self.assertRaisesRegex(ValueError, "existing absolute directory"):
                server._research_manager_effective_policy(project, relative)
            with self.assertRaisesRegex(ValueError, "existing absolute directory"):
                server._research_manager_effective_policy(project, invalid)

    def test_research_manager_effective_policy_rejects_workspace_path_redirected_by_symlink(self):
        import subprocess

        from agent_console import server
        from agent_console.research import LocalWorkspace, ResearchProject

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "target"
            target.mkdir()
            redirected = root / "redirected"
            try:
                redirected.symlink_to(target, target_is_directory=True)
            except OSError as exc:
                if os.name != "nt":
                    self.skipTest(f"directory symlinks are unavailable: {exc}")
                junction = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(redirected), str(target)],
                    capture_output=True,
                    text=True,
                )
                if junction.returncode != 0:
                    self.skipTest(f"directory links are unavailable: {exc}; {junction.stderr.strip()}")

            workspace = LocalWorkspace(id="ws-current", project_id="current", local_root=str(redirected))
            with self.assertRaisesRegex(ValueError, "symbolic link or junction"):
                server._research_manager_effective_policy(ResearchProject(id="current", title="Current"), workspace)

    def test_research_manager_settings_updates_access_without_clearing_model_or_effort(self):
        from agent_console import server
        from agent_console.research import LocalWorkspace, ResearchProject, save_local_workspace, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_state_path = state_path
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    local_workspace_id="ws-current",
                    aris_manager_model="gpt-5.5",
                    aris_manager_effort="high",
                ),
                state_path,
            )
            save_local_workspace(LocalWorkspace(id="ws-current", project_id="current", local_root=tmp), state_path)

            response = TestClient(app).post(
                "/api/research/projects/current/manager/settings",
                json={"access_mode": "read_only"},
            )

        self.assertEqual(response.status_code, 200)
        project = response.json()["project"]
        self.assertEqual(project["aris_manager_model"], "gpt-5.5")
        self.assertEqual(project["aris_manager_effort"], "high")
        self.assertEqual(project["aris_manager_access_mode"], "read_only")

    def test_research_manager_settings_rejects_invalid_permission_enums(self):
        from agent_console import server
        from agent_console.research import ResearchProject, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            save_research_project(ResearchProject(id="current", title="Current"), app.state.agent_console.research_state_path)
            client = TestClient(app)
            invalid_access = client.post(
                "/api/research/projects/current/manager/settings",
                json={"access_mode": "remote_root"},
            )
            invalid_approval = client.post(
                "/api/research/projects/current/manager/settings",
                json={"approval_policy": "always"},
            )

        self.assertEqual(invalid_access.status_code, 400)
        self.assertEqual(invalid_approval.status_code, 400)

    def test_research_manager_settings_requires_confirmation_for_privileged_policy(self):
        from agent_console import server
        from agent_console.research import ResearchProject, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            save_research_project(ResearchProject(id="current", title="Current"), app.state.agent_console.research_state_path)
            client = TestClient(app)
            unconfirmed = client.post(
                "/api/research/projects/current/manager/settings",
                json={"access_mode": "full_access"},
            )
            confirmed = client.post(
                "/api/research/projects/current/manager/settings",
                json={"access_mode": "full_access", "confirm_privileged": True},
            )

        self.assertEqual(unconfirmed.status_code, 400)
        self.assertEqual(confirmed.status_code, 200)

    def test_research_manager_settings_emits_final_permission_event(self):
        from agent_console import server
        from agent_console.research import ResearchProject, load_project_events, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_state_path = state_path
            save_research_project(ResearchProject(id="current", title="Current"), state_path)
            response = TestClient(app).post(
                "/api/research/projects/current/manager/settings",
                json={"approval_policy": "untrusted"},
            )
            events = load_project_events("current", state_path)

        self.assertEqual(response.status_code, 200)
        updates = [event for event in events if event.type == "manager_settings_updated"]
        self.assertEqual(len(updates), 1)
        self.assertEqual(
            updates[0].payload,
            {"access_mode": "workspace_write", "approval_policy": "untrusted"},
        )

    def test_research_manager_settings_rejects_concurrent_project_request_without_waiting(self):
        from agent_console import server
        from agent_console.research import ResearchProject, load_research_projects, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_state_path = state_path
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    aris_manager_model="new-model",
                    aris_manager_effort="high",
                    aris_manager_access_mode="workspace_write",
                    aris_manager_approval_policy="on_request",
                ),
                state_path,
            )
            entered_save = threading.Event()
            release_save = threading.Event()
            original_save = server.save_research_project

            def save_with_delayed_model(project, path):
                if project.aris_manager_model == "updated-model":
                    entered_save.set()
                    self.assertTrue(release_save.wait(5))
                return original_save(project, path)

            first_response = []
            second_response = []
            second_finished = threading.Event()
            with patch.object(server, "save_research_project", side_effect=save_with_delayed_model):
                first = threading.Thread(
                    target=lambda: first_response.append(
                        TestClient(app).post(
                            "/api/research/projects/current/manager/settings",
                            json={"model": "updated-model"},
                        )
                    )
                )
                first.start()
                self.assertTrue(entered_save.wait(5))
                second = threading.Thread(
                    target=lambda: (
                        second_response.append(
                            TestClient(app).post(
                                "/api/research/projects/current/manager/settings",
                                json={"access_mode": "read_only"},
                            )
                        ),
                        second_finished.set(),
                    )
                )
                second.start()
                finished_before_release = second_finished.wait(0.5)
                release_save.set()
                first.join(5)
                second.join(5)
            stored = load_research_projects(state_path)[0]

        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertTrue(finished_before_release)
        self.assertEqual(first_response[0].status_code, 200)
        self.assertEqual(second_response[0].status_code, 409)
        self.assertEqual(second_response[0].json()["detail"], "research project request already in progress")
        self.assertEqual(stored.aris_manager_model, "updated-model")
        self.assertEqual(stored.aris_manager_effort, "high")
        self.assertEqual(stored.aris_manager_access_mode, "workspace_write")
        self.assertEqual(stored.aris_manager_approval_policy, "on_request")

    def test_research_action_confirmation_shares_project_request_lock(self):
        from agent_console import server
        from agent_console.research import ResearchAction, ResearchProject, save_project_action, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_state_path = state_path
            save_research_project(ResearchProject(id="current", title="Current"), state_path)
            save_project_action(
                ResearchAction(
                    id="confirm-later",
                    project_id="current",
                    run_id=None,
                    action="monitor",
                    title="Monitor",
                ),
                state_path,
            )
            entered_save = threading.Event()
            release_save = threading.Event()
            action_executed = threading.Event()
            original_save = server.save_research_project

            def save_with_delay(project, path):
                if project.aris_manager_model == "updated-model":
                    entered_save.set()
                    self.assertTrue(release_save.wait(5))
                return original_save(project, path)

            def execute_action(_app, _project, action, _payload):
                action_executed.set()
                return replace(action, status="completed"), {}

            first_response = []
            with (
                patch.object(server, "save_research_project", side_effect=save_with_delay),
                patch.object(server, "_execute_research_chat_action", side_effect=execute_action),
            ):
                first = threading.Thread(
                    target=lambda: first_response.append(
                        TestClient(app).post(
                            "/api/research/projects/current/manager/settings",
                            json={"model": "updated-model"},
                        )
                    )
                )
                first.start()
                self.assertTrue(entered_save.wait(5))
                confirmation = TestClient(app).post(
                    "/api/research/projects/current/actions/confirm",
                    json={"action_id": "confirm-later"},
                )
                release_save.set()
                first.join(5)

        self.assertFalse(first.is_alive())
        self.assertEqual(first_response[0].status_code, 200)
        self.assertEqual(confirmation.status_code, 409)
        self.assertEqual(confirmation.json()["detail"], "research project request already in progress")
        self.assertFalse(action_executed.is_set())

    def test_research_project_manager_interrupt_targets_active_project_turn(self):
        from agent_console import server
        from agent_console.research import ResearchProject, save_research_project

        class FakeAppServer:
            def __init__(self):
                self.interrupted = []

            def active_turn(self, thread_id):
                return "turn-active" if thread_id == "research-manager-current" else None

            def interrupt_turn(self, thread_id, turn_id=None):
                self.interrupted.append((thread_id, turn_id))
                return {"thread_id": thread_id, "turn_id": turn_id or "turn-active"}

            def pending_approvals(self, thread_id):
                return []

            def notifications(self):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            fake_app_server = FakeAppServer()
            app.state.agent_console.codex_app_server = fake_app_server
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    aris_manager_thread_id="research-manager-current",
                    aris_manager_last_turn_id="turn-previous",
                ),
                app.state.agent_console.research_state_path,
            )

            response = TestClient(app).post("/api/research/projects/current/manager/interrupt")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["interrupted"])
        self.assertEqual(response.json()["turn_id"], "turn-active")
        self.assertEqual(fake_app_server.interrupted, [("research-manager-current", "turn-active")])

    def test_research_project_manager_interrupt_requires_active_turn(self):
        from agent_console import server
        from agent_console.research import ResearchProject, save_research_project

        class FakeAppServer:
            def active_turn(self, thread_id):
                return None

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            save_research_project(
                ResearchProject(id="current", title="Current", aris_manager_thread_id="research-manager-current"),
                app.state.agent_console.research_state_path,
            )

            response = TestClient(app).post("/api/research/projects/current/manager/interrupt")

        self.assertEqual(response.status_code, 409)
        self.assertIn("active", response.json()["detail"])

    def test_research_project_manager_approval_route_filters_by_project_thread(self):
        from agent_console import server
        from agent_console.research import ResearchProject, save_research_project

        class FakeAppServer:
            def __init__(self):
                self.resolved = []

            def pending_approvals(self, thread_id):
                return [{"id": "approval-1", "thread_id": thread_id, "detail": "run probe"}]

            def resolve_approval(self, approval_id, decision, content=None):
                self.resolved.append((approval_id, decision, content))
                return {"resolved": True, "id": approval_id, "decision": decision}

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            fake_app_server = FakeAppServer()
            app.state.agent_console.codex_app_server = fake_app_server
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    aris_manager_thread_id="research-manager-current",
                ),
                app.state.agent_console.research_state_path,
            )
            client = TestClient(app)
            listed = client.get("/api/research/projects/current/manager/approvals")
            resolved = client.post(
                "/api/research/projects/current/manager/approvals/approval-1",
                json={"decision": "acceptForSession"},
            )

        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["approvals"][0]["thread_id"], "research-manager-current")
        self.assertEqual(resolved.status_code, 200)
        self.assertEqual(fake_app_server.resolved, [("approval-1", "acceptForSession", None)])

    def test_research_project_manager_timeline_filters_codex_controller_thread(self):
        from agent_console import server
        from agent_console.research import ResearchProject, save_research_project

        class FakeAppServer:
            def pending_approvals(self, thread_id):
                return []

            def notifications(self):
                return [
                    {
                        "jsonrpc": "2.0",
                        "method": "turn/event",
                        "params": {
                            "threadId": "research-manager-current",
                            "turnId": "turn-1",
                            "event": {"type": "message", "role": "user", "content": "Plan the reproduction."},
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "method": "turn/event",
                        "params": {
                            "threadId": "other-thread",
                            "turnId": "turn-x",
                            "event": {"type": "message", "role": "assistant", "content": "Not this project"},
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "method": "item/commandExecution/requestApproval",
                        "id": "approval-1",
                        "params": {
                            "threadId": "research-manager-current",
                            "turnId": "turn-1",
                            "command": ["python", "train.py"],
                            "reason": "needs GPU smoke test",
                        },
                    },
                ]

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    aris_manager_thread_id="research-manager-current",
                    aris_manager_last_turn_id="turn-1",
                ),
                app.state.agent_console.research_state_path,
            )
            client = TestClient(app)
            timeline = client.get("/api/research/projects/current/manager/timeline")
            profile = client.get("/api/research/projects/current/manager")

        self.assertEqual(timeline.status_code, 200)
        rows = timeline.json()["timeline"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["thread_id"], "research-manager-current")
        self.assertEqual(rows[0]["turn_id"], "turn-1")
        self.assertEqual(rows[0]["kind"], "user")
        self.assertIn("Plan the reproduction", rows[0]["text"])
        self.assertEqual(rows[1]["kind"], "approval")
        self.assertIn("python train.py", rows[1]["text"])
        self.assertNotIn("other-thread", json.dumps(rows))
        self.assertEqual(profile.json()["manager"]["timeline"][0]["turn_id"], "turn-1")

    def test_aris_manager_prompt_includes_project_memory_context_pack(self):
        from agent_console import server
        from agent_console.research import (
            ProjectEvent,
            ResearchAction,
            ResearchProject,
            ResearchRun,
            ResearchResourceSnapshot,
            ResearchShard,
            ResearchGpu,
            ServerReadiness,
            append_project_event,
            append_research_message,
            save_project_action,
            save_resource_snapshot,
            save_research_project,
            save_research_run,
            save_research_shards,
            save_server_readiness,
        )

        class FakeAppServer:
            def pending_approvals(self, thread_id):
                return [{"id": "approval-1", "thread_id": thread_id, "detail": "python train.py"}]

            def notifications(self):
                return [
                    {
                        "jsonrpc": "2.0",
                        "method": "turn/event",
                        "params": {
                            "threadId": "research-manager-current",
                            "turnId": "turn-1",
                            "event": {"id": "manager-msg-1", "type": "message", "role": "assistant", "content": "Waiting on dataset readiness."},
                        },
                    }
                ]

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.codex_app_server = FakeAppServer()
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"},
            )
            project = save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id="rt-current",
                    aris_manager_thread_id="research-manager-current",
                    aris_manager_last_turn_id="turn-1",
                ),
                state_path,
            )
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce paper"), state_path)
            save_research_shards(
                run.id,
                [
                    ResearchShard(
                        id="shard-smoke",
                        run_id=run.id,
                        title="Smoke experiment",
                        phase="experiment_bridge",
                        status="blocked",
                        server_id="gpu-a",
                        last_error="server gpu-a readiness is failed: dataset check failed",
                    )
                ],
                state_path,
            )
            save_server_readiness(
                ServerReadiness(
                    project_id=project.id,
                    server_id="gpu-a",
                    remote_workspace="/repo",
                    status="failed",
                    last_error="dataset check failed",
                ),
                state_path,
            )
            save_server_readiness(
                ServerReadiness(
                    project_id=project.id,
                    server_id="gpu-b",
                    remote_workspace="/repo-b",
                    status="ready",
                    code_status="ready",
                    data_status="ready",
                    env_status="ready",
                    smoke_status="passed",
                ),
                state_path,
            )
            save_resource_snapshot(
                ResearchResourceSnapshot(
                    server_id="gpu-b",
                    server_label="GPU B",
                    online=True,
                    remote_cwd_ok=True,
                    disk_free_gb=320,
                    probe_status="ok",
                    gpus=[ResearchGpu(index=0, name="RTX 4090", memory_total_mb=24564, memory_free_mb=22000)],
                ),
                state_path,
            )
            save_project_action(
                ResearchAction(
                    id="act-schedule",
                    project_id=project.id,
                    run_id=run.id,
                    action="schedule",
                    title="Schedule smoke experiment",
                    reason="wait for readiness",
                    shard_id="shard-smoke",
                ),
                state_path,
            )
            append_research_message(run.id, "user", "What failed on gpu-a?", runs_dir)
            event = append_project_event(
                ProjectEvent(
                    id="evt-user",
                    project_id=project.id,
                    run_id=run.id,
                    type="user_message",
                    source="chat",
                    payload={"message": "What failed on gpu-a?"},
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-analysis",
                    project_id=project.id,
                    run_id=run.id,
                    type="analysis_created",
                    source="analyzer",
                    subject_id="shard-smoke",
                    payload={"summary": "Smoke result needs a smaller batch ablation.", "artifact_paths": ["results/metrics.json"]},
                ),
                state_path,
            )

            prompt = server._build_aris_manager_prompt(app, project, run, event, "What failed on gpu-a?")

        context_text = prompt.split("Current project context:", 1)[1].strip()
        context = json.loads(context_text)

        self.assertIn("controller_context", context)
        controller_context = context["controller_context"]
        self.assertEqual(controller_context["recent_messages"][-1]["text"], "What failed on gpu-a?")
        self.assertEqual(controller_context["pending_actions"][0]["action"], "schedule")
        self.assertEqual(controller_context["blocked_or_uncollected_shards"][0]["shard_id"], "shard-smoke")
        self.assertEqual(controller_context["server_memory"][0]["last_error"], "dataset check failed")
        self.assertEqual(controller_context["suggested_next_actions"][0]["action"], "repair_readiness")
        self.assertEqual(controller_context["suggested_next_actions"][0]["server_id"], "gpu-a")
        self.assertIn("smaller batch ablation", controller_context["analysis_memory"][0]["summary"])
        self.assertEqual(controller_context["resource_planning"]["ready_servers"][0]["server_id"], "gpu-b")
        self.assertEqual(controller_context["resource_planning"]["blocked_servers"][0]["server_id"], "gpu-a")
        self.assertEqual(controller_context["loop_status"]["stage"], "workspace_setup")
        self.assertEqual(controller_context["loop_status"]["recommended_actions"][0]["action"], "inspect_workspace")
        self.assertEqual(controller_context["aris_workflow"]["workflow"], "reproduction")
        self.assertEqual(controller_context["aris_workflow"]["gate"], "bind_workspace")
        self.assertIn('"workflow_phase"', prompt)
        self.assertIn("Resource-aware follow-up planning", prompt)
        self.assertEqual(controller_context["approvals"][0]["detail"], "python train.py")
        self.assertIn("Waiting on dataset readiness", controller_context["timeline"][0]["text"])

    def test_research_project_manager_reconcile_applies_structured_controller_plan_once(self):
        from agent_console import server
        from agent_console.research import ResearchProject, load_project_events, save_research_project

        controller_json = json.dumps(
            {
                "assistant_summary": "Recovered a baseline reproduction plan.",
                "manager_stage": "baseline_reproduction",
                "plan_operations": [
                    {"op": "update_intent", "path": "/preferred_workflows/-", "value": "research-pipeline"},
                    {
                        "op": "create_or_update_shard",
                        "shard": {
                            "id": "shard-controller-baseline",
                            "run_id": "filled-by-server",
                            "title": "Controller baseline reproduction",
                            "phase": "experiment_bridge",
                            "status": "draft",
                            "risk": "medium",
                            "prompt": "Use ARIS experiment-bridge to reproduce the baseline and report blockers.",
                            "expected_artifacts": ["repro/BASELINE_REPORT.md"],
                            "resource_request": {"kind": "experiment", "gpu": "required", "estimated_hours": 2},
                        },
                    },
                ],
                "actions": [
                    {
                        "action": "schedule",
                        "title": "Schedule controller baseline",
                        "reason": "controller recovered the next experiment branch",
                        "risk": "medium",
                        "shard_id": "shard-controller-baseline",
                    }
                ],
            }
        )

        class FakeAppServer:
            def pending_approvals(self, thread_id):
                return []

            def read_turn(self, thread_id, turn_id):
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "completed",
                    "items": [{"id": "controller-plan-1", "type": "agentMessage", "text": controller_json}],
                }

            def notifications(self):
                return [
                    {
                        "jsonrpc": "2.0",
                        "method": "turn/event",
                        "params": {
                            "threadId": "research-manager-current",
                            "turnId": "turn-2",
                            "event": {"id": "controller-plan-1", "type": "message", "role": "assistant", "content": controller_json},
                        },
                    }
                ]

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id="rt-current",
                    aris_manager_thread_id="research-manager-current",
                    aris_manager_last_turn_id="turn-2",
                ),
                app.state.agent_console.research_state_path,
            )
            client = TestClient(app)
            first = client.post("/api/research/projects/current/manager/reconcile")
            second = client.post("/api/research/projects/current/manager/reconcile")
            events = load_project_events("current", app.state.agent_console.research_state_path)

        self.assertEqual(first.status_code, 200)
        data = first.json()
        self.assertEqual(data["reconciled"], 1)
        self.assertEqual(data["skipped"], 0)
        self.assertIn("research-pipeline", data["intent"]["preferred_workflows"])
        self.assertIn("shard-controller-baseline", {row["id"] for row in data["shards"]})
        self.assertIn("schedule", {row["action"] for row in data["pending_actions"]})
        self.assertEqual(data["patch"]["status"], "applied")
        self.assertEqual(second.json()["reconciled"], 0)
        self.assertEqual(second.json()["skipped"], 1)
        self.assertTrue(any(event.type == "manager_reconciled" for event in events))

    def test_research_manager_context_failure_rolls_over_once_with_exact_source_message(self):
        from agent_console import server
        from agent_console.app_server import AppServerResult
        from agent_console.research import (
            LocalWorkspace,
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            append_project_event,
            load_project_events,
            save_local_workspace,
            save_research_project,
            save_research_run,
        )

        old_thread = "019f55d0-1111-7111-8111-111111111111"
        new_thread = "019f55d0-2222-7222-8222-222222222222"
        source_message = "Continue the exact baseline diagnosis from my last message."

        class FakeAppServer:
            def __init__(self):
                self.started = []

            def terminal_turn(self, thread_id, turn_id):
                if (thread_id, turn_id) == (old_thread, "turn-old"):
                    return {
                        "thread_id": thread_id,
                        "turn_id": turn_id,
                        "status": "failed",
                        "message": "context full",
                        "codex_error_info": "contextWindowExceeded",
                    }
                return None

            def read_turn(self, thread_id, turn_id):
                return self.terminal_turn(thread_id, turn_id)

            def start_thread(self, *, cwd=None, model=None):
                return new_thread

            def start_turn(self, thread_id, text, **options):
                self.started.append((thread_id, text, options))
                return AppServerResult(mode="app-server", thread_id=thread_id, turn_id="turn-retry")

            def active_turn(self, thread_id):
                return None

            def notifications(self):
                return []

            def pending_approvals(self, thread_id):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            fake = FakeAppServer()
            app.state.agent_console.codex_app_server = fake
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            workspace_root = Path(tmp) / "workspace"
            workspace_root.mkdir()
            workspace = save_local_workspace(
                LocalWorkspace(id="ws-current", project_id="current", local_root=str(workspace_root)),
                state_path,
            )
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    local_workspace_id=workspace.id,
                    aris_manager_thread_id=old_thread,
                    aris_manager_last_turn_id="turn-old",
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="manager-start-old",
                    project_id="current",
                    run_id=run.id,
                    type="manager_turn_started",
                    source="codex_controller",
                    subject_id="turn-old",
                    payload={
                        "source_user_event_id": "evt-source",
                        "message": source_message,
                        "thread_id": old_thread,
                        "turn_id": "turn-old",
                        "prompt_kind": "incremental",
                        "state_digest": "old-digest",
                        "state_snapshot": {"workflow": {"gate": "run_baseline"}},
                        "recovery_attempt": 0,
                    },
                ),
                state_path,
            )
            client = TestClient(app)
            first = client.post("/api/research/projects/current/manager/reconcile")
            second = client.post("/api/research/projects/current/manager/reconcile")
            events = load_project_events("current", state_path)

        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["manager"]["status"], "pending_reconcile")
        self.assertEqual(first.json()["project"]["aris_manager_thread_id"], new_thread)
        self.assertEqual(first.json()["project"]["aris_manager_last_turn_id"], "turn-retry")
        self.assertEqual(len(fake.started), 1)
        self.assertIn(source_message, fake.started[0][1])
        self.assertIn("You are the ARIS Manager", fake.started[0][1])
        self.assertEqual(second.status_code, 200)
        self.assertEqual(len([event for event in events if event.type == "manager_recovery_claimed"]), 1)
        self.assertEqual(len([event for event in events if event.type == "manager_restarted"]), 1)

    def test_research_manager_orphaned_turn_uses_thread_recovery(self):
        from agent_console import server
        from agent_console.research import ProjectEvent, ResearchProject, ResearchRun, append_project_event

        class FakeAppServer:
            def terminal_turn(self, thread_id, turn_id):
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "failed",
                    "message": "turn disappeared",
                    "codex_error_info": "orphanedTurn",
                }

            def read_turn(self, thread_id, turn_id):
                return self.terminal_turn(thread_id, turn_id)

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.codex_app_server = FakeAppServer()
            project = ResearchProject(
                id="current",
                title="Current",
                active_run_id="rt-current",
                aris_manager_thread_id="thread-old",
                aris_manager_last_turn_id="turn-old",
            )
            run = ResearchRun(id="rt-current", title="Current", objective="Continue")
            append_project_event(
                ProjectEvent(
                    id="manager-start-old",
                    project_id=project.id,
                    run_id=run.id,
                    type="manager_turn_started",
                    source="codex_controller",
                    subject_id="turn-old",
                    payload={"thread_id": "thread-old", "turn_id": "turn-old", "recovery_attempt": 0},
                ),
                state_path,
            )

            with patch.object(
                server,
                "_recover_research_manager_context_window",
                return_value={"status": "pending_reconcile", "recovered": True},
            ) as recover:
                result = server._reconcile_research_manager(app, project, run)

        self.assertTrue(result["recovered"])
        recover.assert_called_once()

    def test_research_manager_recovery_uses_recorded_policy_after_settings_change(self):
        from agent_console import server
        from agent_console.app_server import AppServerResult
        from agent_console.research import (
            LocalWorkspace,
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            append_project_event,
            load_project_events,
            save_local_workspace,
            save_research_project,
            save_research_run,
        )

        old_thread = "019f5710-1111-7111-8111-111111111111"
        new_thread = "019f5710-2222-7222-8222-222222222222"

        class FakeAppServer:
            def __init__(self):
                self.started_threads = []
                self.started_turns = []

            def start_thread(self, *, cwd=None, model=None):
                self.started_threads.append({"cwd": cwd, "model": model})
                return new_thread

            def start_turn(self, thread_id, text, **options):
                self.started_turns.append((thread_id, text, options))
                return AppServerResult(mode="app-server", thread_id=thread_id, turn_id="turn-retry")

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            workspace_root = Path(tmp) / "workspace"
            workspace_root.mkdir()
            resolved_cwd = str(workspace_root.resolve())
            old_sandbox = {"type": "dangerFullAccess"}
            old_policy = {
                "access_mode": "full_access",
                "approval_policy": "never",
                "cwd": resolved_cwd,
                "sandbox_policy": old_sandbox,
                "app_server_approval_policy": "never",
            }
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            fake = FakeAppServer()
            app.state.agent_console.codex_app_server = fake
            workspace = save_local_workspace(
                LocalWorkspace(id="ws-current", project_id="current", local_root=resolved_cwd),
                state_path,
            )
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            project = save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    local_workspace_id=workspace.id,
                    aris_manager_thread_id=old_thread,
                    aris_manager_last_turn_id="turn-old",
                    aris_manager_access_mode="read_only",
                    aris_manager_approval_policy="untrusted",
                ),
                state_path,
            )
            started = append_project_event(
                ProjectEvent(
                    id="start-old-policy",
                    project_id=project.id,
                    run_id=run.id,
                    type="manager_turn_started",
                    source="codex_controller",
                    subject_id="turn-old",
                    payload={
                        "source_user_event_id": "evt-source",
                        "message": "Continue",
                        "thread_id": old_thread,
                        "turn_id": "turn-old",
                        "controller_policy": old_policy,
                        "recovery_attempt": 0,
                    },
                ),
                state_path,
            )
            result = server._recover_research_manager_context_window(
                app,
                project,
                run,
                {
                    "thread_id": old_thread,
                    "turn_id": "turn-old",
                    "status": "failed",
                    "message": "context full",
                    "codex_error_info": "contextWindowExceeded",
                },
                started,
            )
            events = load_project_events(project.id, state_path)

        self.assertEqual(result["status"], "pending_reconcile")
        self.assertEqual(fake.started_threads[0]["cwd"], resolved_cwd)
        options = fake.started_turns[0][2]
        self.assertEqual(options["cwd"], resolved_cwd)
        self.assertIn("server-only routing is advisory", fake.started_turns[0][1])
        self.assertEqual(options["approval_policy"], "never")
        self.assertEqual(options["sandbox_policy"], old_sandbox)
        self.assertEqual(options["output_schema"], server._aris_manager_output_schema(run.id))
        recovery_start = [event for event in events if event.type == "manager_turn_started"][-1]
        self.assertEqual(recovery_start.payload["controller_policy"], old_policy)

    def test_research_manager_recovery_rejects_stale_recorded_cwd_without_starting_thread(self):
        from agent_console import server
        from agent_console.research import ProjectEvent, ResearchProject, ResearchRun

        class FakeAppServer:
            def __init__(self):
                self.started = []

            def start_thread(self, **options):
                self.started.append(options)
                raise AssertionError("stale cwd must be rejected before thread start")

        with tempfile.TemporaryDirectory() as tmp:
            stale_cwd = str(Path(tmp) / "deleted")
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            fake = FakeAppServer()
            app.state.agent_console.codex_app_server = fake
            project = ResearchProject(id="current", title="Current", active_run_id="rt-current")
            run = ResearchRun(id="rt-current", title="Current", objective="Reproduce")
            started = ProjectEvent(
                id="start-stale",
                project_id=project.id,
                run_id=run.id,
                type="manager_turn_started",
                source="codex_controller",
                subject_id="turn-old",
                payload={
                    "thread_id": "thread-old",
                    "turn_id": "turn-old",
                    "controller_policy": {
                        "access_mode": "workspace_write",
                        "approval_policy": "on_request",
                        "cwd": stale_cwd,
                        "sandbox_policy": {"type": "workspaceWrite", "writableRoots": [stale_cwd]},
                        "app_server_approval_policy": "on-request",
                    },
                    "recovery_attempt": 0,
                },
            )
            result = server._recover_research_manager_context_window(
                app,
                project,
                run,
                {
                    "thread_id": "thread-old",
                    "turn_id": "turn-old",
                    "status": "failed",
                    "message": "context full",
                    "codex_error_info": "contextWindowExceeded",
                },
                started,
            )

        self.assertEqual(result["status"], "failed")
        self.assertIn("recorded cwd", result["terminal_error"].lower())
        self.assertEqual(fake.started, [])

    def test_research_manager_legacy_recovery_uses_current_effective_policy(self):
        from agent_console import server
        from agent_console.app_server import AppServerResult
        from agent_console.research import (
            LocalWorkspace,
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            load_project_events,
            save_local_workspace,
            save_research_project,
            save_research_run,
        )

        class FakeAppServer:
            def __init__(self):
                self.started_turns = []

            def start_thread(self, *, cwd=None, model=None):
                return "thread-new"

            def start_turn(self, thread_id, text, **options):
                self.started_turns.append(options)
                return AppServerResult(mode="app-server", thread_id=thread_id, turn_id="turn-new")

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            workspace_root = Path(tmp) / "workspace"
            workspace_root.mkdir()
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            fake = FakeAppServer()
            app.state.agent_console.codex_app_server = fake
            workspace = save_local_workspace(
                LocalWorkspace(id="ws-current", project_id="current", local_root=str(workspace_root)),
                state_path,
            )
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            project = save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    local_workspace_id=workspace.id,
                    aris_manager_access_mode="read_only",
                    aris_manager_approval_policy="untrusted",
                ),
                state_path,
            )
            started = ProjectEvent(
                id="start-legacy",
                project_id=project.id,
                run_id=run.id,
                type="manager_turn_started",
                source="codex_controller",
                subject_id="turn-old",
                payload={"thread_id": "thread-old", "turn_id": "turn-old", "recovery_attempt": 0},
            )
            result = server._recover_research_manager_context_window(
                app,
                project,
                run,
                {
                    "thread_id": "thread-old",
                    "turn_id": "turn-old",
                    "status": "failed",
                    "message": "context full",
                    "codex_error_info": "contextWindowExceeded",
                },
                started,
            )
            events = load_project_events(project.id, state_path)

        expected_policy = {
            "access_mode": "read_only",
            "approval_policy": "untrusted",
            "cwd": str(workspace_root.resolve()),
            "sandbox_policy": {"type": "readOnly", "networkAccess": False},
            "app_server_approval_policy": "untrusted",
        }
        self.assertEqual(result["status"], "pending_reconcile")
        self.assertEqual(fake.started_turns[0]["cwd"], expected_policy["cwd"])
        self.assertEqual(fake.started_turns[0]["approval_policy"], "untrusted")
        self.assertEqual(fake.started_turns[0]["sandbox_policy"], expected_policy["sandbox_policy"])
        recovery_start = [event for event in events if event.type == "manager_turn_started"][-1]
        self.assertEqual(recovery_start.payload["controller_policy"], expected_policy)

    def test_research_manager_orphaned_recovery_claim_becomes_terminal_failure(self):
        from agent_console import server
        from agent_console.research import ProjectEvent, ResearchProject, ResearchRun, append_project_event, save_research_project, save_research_run

        thread_id = "019f5610-1111-7111-8111-111111111111"

        class FakeAppServer:
            def terminal_turn(self, candidate_thread_id, turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": turn_id,
                    "status": "failed",
                    "message": "context full",
                    "codex_error_info": "contextWindowExceeded",
                }

            def active_turn(self, candidate_thread_id):
                return None

            def read_turn(self, candidate_thread_id, turn_id):
                return self.terminal_turn(candidate_thread_id, turn_id)

            def notifications(self):
                return []

            def pending_approvals(self, candidate_thread_id):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id="turn-old",
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="start-old",
                    project_id="current",
                    run_id=run.id,
                    type="manager_turn_started",
                    source="codex_controller",
                    subject_id="turn-old",
                    payload={
                        "source_user_event_id": "evt-source",
                        "message": "Continue",
                        "thread_id": thread_id,
                        "turn_id": "turn-old",
                        "recovery_attempt": 0,
                    },
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="claim-orphan",
                    project_id="current",
                    run_id=run.id,
                    type="manager_recovery_claimed",
                    source="codex_controller",
                    subject_id="turn-old",
                    payload={
                        "source_user_event_id": "evt-source",
                        "failed_thread_id": thread_id,
                        "failed_turn_id": "turn-old",
                        "recovery_attempt": 1,
                    },
                ),
                state_path,
            )

            response = TestClient(app).post("/api/research/projects/current/manager/reconcile")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["manager"]["status"], "failed")
        self.assertIn("recovery was interrupted", data["messages"][-1]["text"].lower())

    def test_research_manager_terminal_state_lazily_creates_app_server_after_restart(self):
        from agent_console import server

        class FakeAppServer:
            def active_turn(self, thread_id):
                return None

            def terminal_turn(self, thread_id, turn_id):
                return None

            def read_turn(self, thread_id, turn_id):
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "failed",
                    "message": "missing response",
                    "codex_error_info": "missingAssistantResponse",
                }

        app = server.create_app()
        self.assertIsNone(app.state.agent_console.codex_app_server)
        with patch.object(server, "_codex_app_server", return_value=FakeAppServer()) as create_client:
            terminal = server._research_manager_terminal_state(app, "thread-1", "turn-1")

        create_client.assert_called_once_with(app)
        self.assertEqual(terminal["codex_error_info"], "missingAssistantResponse")

    def test_research_manager_active_turn_lazily_reads_after_real_restart(self):
        from agent_console import server
        from agent_console.research import ResearchProject

        class FakeAppServer:
            def active_turn(self, thread_id):
                return None

            def terminal_turn(self, thread_id, turn_id):
                return None

            def read_turn(self, thread_id, turn_id):
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "inProgress",
                    "message": "",
                    "codex_error_info": None,
                    "items": [],
                }

        app = server.create_app()
        project = ResearchProject(
            id="current",
            title="Current",
            aris_manager_thread_id="thread-running",
            aris_manager_last_turn_id="turn-running",
        )
        self.assertIsNone(app.state.agent_console.codex_app_server)
        with patch.object(server, "_codex_app_server", return_value=FakeAppServer()) as create_client:
            active = server._research_manager_active_turn_id(app, project)

        create_client.assert_called_once_with(app)
        self.assertEqual(active, "turn-running")

    def test_research_manager_active_turn_id_ignores_terminal_stale_active_cache(self):
        from agent_console import server
        from agent_console.research import ResearchProject

        class FakeAppServer:
            def active_turn(self, thread_id):
                return "turn-stale"

            def terminal_turn(self, thread_id, turn_id):
                return None

            def read_turn(self, thread_id, turn_id):
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "interrupted",
                    "message": "",
                    "codex_error_info": None,
                    "items": [],
                }

        app = server.create_app()
        app.state.agent_console.codex_app_server = FakeAppServer()
        project = ResearchProject(
            id="current",
            title="Current",
            aris_manager_thread_id="thread-stale",
            aris_manager_last_turn_id="turn-stale",
        )

        self.assertIsNone(server._research_manager_active_turn_id(app, project))

    def test_research_manager_active_turn_id_fails_orphaned_turn_after_grace_period(self):
        from agent_console import server
        from agent_console.research import ProjectEvent, ResearchProject, append_project_event

        class FakeAppServer:
            def __init__(self, active_turn_id):
                self.terminal = None
                self.active_turn_id = active_turn_id

            def active_turn(self, thread_id):
                return self.active_turn_id

            def terminal_turn(self, thread_id, turn_id):
                return self.terminal

            def read_turn(self, thread_id, turn_id):
                return None

            def notifications(self):
                return []

            def mark_turn_failed(self, thread_id, turn_id, *, message, codex_error_info):
                self.terminal = {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "failed",
                    "message": message,
                    "codex_error_info": codex_error_info,
                }
                return self.terminal

        for cached_active_turn in ("turn-orphaned", None):
            with self.subTest(cached_active_turn=cached_active_turn), tempfile.TemporaryDirectory() as tmp:
                state_path = Path(tmp) / "state.json"
                app = server.create_app()
                app.state.agent_console.research_state_path = state_path
                fake = FakeAppServer(cached_active_turn)
                app.state.agent_console.codex_app_server = fake
                project = ResearchProject(
                    id="current",
                    title="Current",
                    aris_manager_thread_id="thread-orphaned",
                    aris_manager_last_turn_id="turn-orphaned",
                )
                append_project_event(
                    ProjectEvent(
                        id="evt-orphaned",
                        project_id=project.id,
                        run_id=None,
                        type="manager_turn_started",
                        source="codex_controller",
                        subject_id="turn-orphaned",
                        payload={"thread_id": "thread-orphaned", "turn_id": "turn-orphaned"},
                        created_at="2000-01-01T00:00:00Z",
                    ),
                    state_path,
                )

                active = server._research_manager_active_turn_id(app, project)

            self.assertIsNone(active)
            self.assertEqual(fake.terminal["codex_error_info"], "orphanedTurn")

    def test_research_manager_active_turn_id_keeps_stale_active_cache_for_in_progress_or_read_failure(self):
        from agent_console import server
        from agent_console.research import ResearchProject

        class FakeAppServer:
            def __init__(self, read_result):
                self.read_result = read_result

            def active_turn(self, thread_id):
                return "turn-running"

            def terminal_turn(self, thread_id, turn_id):
                return None

            def read_turn(self, thread_id, turn_id):
                if isinstance(self.read_result, Exception):
                    raise self.read_result
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": self.read_result,
                    "message": "",
                    "codex_error_info": None,
                    "items": [],
                }

        project = ResearchProject(
            id="current",
            title="Current",
            aris_manager_thread_id="thread-running",
            aris_manager_last_turn_id="turn-running",
        )
        for read_result in ("inProgress", KeyError("turn not found")):
            with self.subTest(read_result=read_result):
                app = server.create_app()
                app.state.agent_console.codex_app_server = FakeAppServer(read_result)
                self.assertEqual(server._research_manager_active_turn_id(app, project), "turn-running")

    def test_incomplete_completed_cache_with_read_failure_keeps_stale_active_guard(self):
        from agent_console import server
        from agent_console.research import (
            ResearchProject,
            ResearchRun,
            load_project_events,
            load_research_messages,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f5600-1414-7141-8141-141414141414"

        class FakeAppServer:
            def active_turn(self, candidate_thread_id):
                return "turn-incomplete-completed" if candidate_thread_id == thread_id else None

            def terminal_turn(self, candidate_thread_id, turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": turn_id,
                    "status": "completed",
                    "message": "",
                    "codex_error_info": None,
                }

            def read_turn(self, candidate_thread_id, turn_id):
                raise KeyError("turn not found")

            def pending_approvals(self, candidate_thread_id):
                return []

            def notifications(self):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            app.state.agent_console.codex_app_server = FakeAppServer()
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            project = save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id="turn-incomplete-completed",
                ),
                state_path,
            )

            terminal = server._research_manager_terminal_state(app, thread_id, "turn-incomplete-completed")
            active_turn_id = server._research_manager_active_turn_id(app, project)
            manager = server._research_manager_payload(app, project)
            response = TestClient(app).post(
                "/api/research/projects/chat",
                json={"project_id": "current", "message": "Do not start a duplicate", "use_aris_manager": True},
            )
            messages = load_research_messages(run.id, runs_dir)
            events = load_project_events(project.id, state_path)

        self.assertEqual(terminal["status"], "completed")
        self.assertEqual(active_turn_id, "turn-incomplete-completed")
        self.assertTrue(manager["active"])
        self.assertEqual(manager["active_turn_id"], "turn-incomplete-completed")
        self.assertEqual(response.status_code, 409)
        self.assertIn("already running", response.json()["detail"])
        self.assertEqual(messages, [])
        self.assertFalse(any(event.type == "user_message" for event in events))

    def test_reconcile_recovers_completed_target_items_after_restart(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchRun, save_research_project, save_research_run

        thread_id = "019f5600-1111-7111-8111-111111111111"
        controller_json = json.dumps(
            {
                "assistant_summary": "Recovered after restart.",
                "manager_stage": "baseline_reproduction",
                "plan_operations": [{"op": "update_intent", "path": "/direction", "value": "restart target"}],
                "actions": [],
            }
        )

        class FakeAppServer:
            def terminal_turn(self, candidate_thread_id, turn_id):
                return None

            def active_turn(self, candidate_thread_id):
                return None

            def read_turn(self, candidate_thread_id, turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": turn_id,
                    "status": "completed",
                    "message": "",
                    "codex_error_info": None,
                    "items": [{"id": "item-restart", "type": "agentMessage", "text": controller_json}],
                }

            def notifications(self):
                return []

            def pending_approvals(self, candidate_thread_id):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id="turn-restart",
                ),
                state_path,
            )

            response = TestClient(app).post("/api/research/projects/current/manager/reconcile")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["manager"]["status"], "reconciled")
        self.assertEqual(data["intent"]["direction"], "restart target")
        self.assertEqual(data["messages"][-1]["text"], "Recovered after restart.")

    def test_reconcile_completed_cached_terminal_without_items_hydrates_via_read_turn(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchRun, save_research_project, save_research_run

        thread_id = "019f5600-1212-7121-8121-121212121212"
        controller_json = json.dumps(
            {
                "assistant_summary": "Hydrated the final assistant item from thread/read.",
                "manager_stage": "project_status",
                "plan_operations": [
                    {"op": "update_intent", "path": "/direction", "value": "hydrated target"}
                ],
                "actions": [],
            }
        )

        class FakeAppServer:
            def __init__(self):
                self.read_turns = []

            def terminal_turn(self, candidate_thread_id, turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": turn_id,
                    "status": "completed",
                    "message": "",
                    "codex_error_info": None,
                }

            def active_turn(self, candidate_thread_id):
                return None

            def read_turn(self, candidate_thread_id, turn_id):
                self.read_turns.append((candidate_thread_id, turn_id))
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": turn_id,
                    "status": "completed",
                    "message": "",
                    "codex_error_info": None,
                    "items": [{"id": "item-hydrated", "type": "agentMessage", "text": controller_json}],
                }

            def notifications(self):
                return []

            def pending_approvals(self, candidate_thread_id):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            fake = FakeAppServer()
            app.state.agent_console.codex_app_server = fake
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id="turn-cached-completed",
                ),
                state_path,
            )

            response = TestClient(app).post("/api/research/projects/current/manager/reconcile")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["manager"]["status"], "reconciled")
        self.assertEqual(data["reconciled"], 1)
        self.assertEqual(data["intent"]["direction"], "hydrated target")
        self.assertIn((thread_id, "turn-cached-completed"), fake.read_turns)

    def test_reconcile_stale_active_cache_uses_terminal_read_turn_once(self):
        from agent_console import server
        from agent_console.research import (
            ResearchProject,
            ResearchRun,
            load_project_events,
            load_research_messages,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f5600-1313-7131-8131-131313131313"
        stale_json = json.dumps(
            {
                "assistant_summary": "Ignore the earlier envelope.",
                "manager_stage": "stale_plan",
                "plan_operations": [{"op": "update_intent", "path": "/direction", "value": "stale target"}],
                "actions": [],
            }
        )
        final_json = json.dumps(
            {
                "assistant_summary": "Recovered the interrupted turn from thread/read.",
                "manager_stage": "project_status",
                "plan_operations": [{"op": "update_intent", "path": "/direction", "value": "final target"}],
                "actions": [],
            }
        )

        class FakeAppServer:
            def active_turn(self, candidate_thread_id):
                return "turn-stale-active" if candidate_thread_id == thread_id else None

            def terminal_turn(self, candidate_thread_id, turn_id):
                return None

            def read_turn(self, candidate_thread_id, turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": turn_id,
                    "status": "interrupted",
                    "message": "",
                    "codex_error_info": None,
                    "items": [
                        {"id": "item-stale-active-earlier", "type": "agentMessage", "text": stale_json},
                        {"id": "item-stale-active-final", "type": "agentMessage", "text": final_json},
                    ],
                }

            def notifications(self):
                return []

            def pending_approvals(self, candidate_thread_id):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            app.state.agent_console.codex_app_server = FakeAppServer()
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id="turn-stale-active",
                ),
                state_path,
            )

            first = TestClient(app).post("/api/research/projects/current/manager/reconcile")
            second = TestClient(app).post("/api/research/projects/current/manager/reconcile")
            events = load_project_events("current", state_path)
            messages = load_research_messages(run.id, runs_dir)

        self.assertEqual(first.status_code, 200)
        first_data = first.json()
        self.assertEqual(first_data["manager"]["status"], "reconciled")
        self.assertFalse(first_data["manager"]["active"])
        self.assertIsNone(first_data["manager"]["active_turn_id"])
        self.assertEqual(first_data["reconciled"], 1)
        self.assertEqual(first_data["intent"]["direction"], "final target")
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["reconciled"], 0)
        self.assertEqual(second.json()["skipped"], 1)
        self.assertEqual(len([event for event in events if event.type == "manager_reconciled"]), 1)
        self.assertEqual(
            [message["text"] for message in messages if message["role"] == "assistant"],
            ["Recovered the interrupted turn from thread/read."],
        )

    def test_reconcile_only_applies_exact_last_manager_turn(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchRun, save_research_project, save_research_run

        thread_id = "019f5600-2222-7222-8222-222222222222"

        def notification(turn_id, item_id, direction):
            return {
                "jsonrpc": "2.0",
                "method": "item/completed",
                "params": {
                    "threadId": thread_id,
                    "turnId": turn_id,
                    "item": {
                        "id": item_id,
                        "type": "agentMessage",
                        "text": json.dumps(
                            {
                                "assistant_summary": direction,
                                "manager_stage": "project_status",
                                "plan_operations": [
                                    {"op": "update_intent", "path": "/direction", "value": direction}
                                ],
                                "actions": [],
                            }
                        ),
                    },
                },
            }

        class FakeAppServer:
            def terminal_turn(self, candidate_thread_id, turn_id):
                return None

            def active_turn(self, candidate_thread_id):
                return None

            def read_turn(self, candidate_thread_id, turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": turn_id,
                    "status": "completed",
                    "items": [notification("turn-target", "item-target", "target direction")["params"]["item"]],
                }

            def notifications(self):
                return [
                    notification("turn-old", "item-old", "stale direction"),
                    notification("turn-target", "item-target", "target direction"),
                ]

            def pending_approvals(self, candidate_thread_id):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id="turn-target",
                ),
                state_path,
            )

            response = TestClient(app).post("/api/research/projects/current/manager/reconcile")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["reconciled"], 1)
        self.assertEqual(data["intent"]["direction"], "target direction")
        self.assertNotIn("stale direction", [row["text"] for row in data["messages"]])

    def test_reconcile_timeline_only_envelope_does_not_mutate_project_state(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchRun, load_project_events, save_research_project, save_research_run

        thread_id = "019f5600-3333-7333-8333-333333333333"
        controller_json = json.dumps(
            {
                "assistant_summary": "Timeline display content must not reconcile.",
                "manager_stage": "project_status",
                "plan_operations": [
                    {"op": "update_intent", "path": "/direction", "value": "timeline-only direction"}
                ],
                "actions": [],
            }
        )

        class FakeAppServer:
            def terminal_turn(self, candidate_thread_id, turn_id):
                return None

            def active_turn(self, candidate_thread_id):
                return None

            def read_turn(self, candidate_thread_id, turn_id):
                return None

            def notifications(self):
                return [
                    {
                        "jsonrpc": "2.0",
                        "method": "item/completed",
                        "params": {
                            "threadId": thread_id,
                            "turnId": "turn-timeline-only",
                            "item": {
                                "id": "item-timeline-only",
                                "type": "agentMessage",
                                "text": controller_json,
                            },
                        },
                    }
                ]

            def pending_approvals(self, candidate_thread_id):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id="turn-timeline-only",
                ),
                state_path,
            )

            response = TestClient(app).post("/api/research/projects/current/manager/reconcile")
            events = load_project_events("current", state_path)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["manager"]["status"], "pending_reconcile")
        self.assertEqual(data["reconciled"], 0)
        self.assertEqual(data["skipped"], 0)
        self.assertNotEqual(data["intent"]["direction"], "timeline-only direction")
        self.assertEqual([event for event in events if event.type == "manager_reconciled"], [])

    def test_reconcile_uses_completed_assistant_item_when_thread_read_lags_in_progress(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchRun, save_research_project, save_research_run

        thread_id = "019f5600-4444-7444-8444-444444444444"
        turn_id = "turn-lagging"
        controller_json = json.dumps(
            {
                "assistant_summary": "The completed item is authoritative.",
                "manager_stage": "project_status",
                "workflow_phase": "experiment_plan",
                "workflow_gate": "schedule",
                "resource_binding_decisions": [],
                "plan_operations": [
                    {"op": "update_intent", "path": "/direction", "value": "lagging turn recovered"}
                ],
                "actions": [],
                "local_work": None,
            }
        )

        class FakeAppServer:
            def terminal_turn(self, candidate_thread_id, candidate_turn_id):
                return None

            def read_turn(self, candidate_thread_id, candidate_turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": candidate_turn_id,
                    "status": "inProgress",
                    "items": [],
                }

            def notifications(self):
                return [
                    {
                        "jsonrpc": "2.0",
                        "method": "item/completed",
                        "params": {
                            "threadId": thread_id,
                            "turnId": turn_id,
                            "item": {"id": "item-final", "type": "agentMessage", "text": controller_json},
                        },
                    }
                ]

            def pending_approvals(self, candidate_thread_id):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Continue"), state_path)
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id=turn_id,
                ),
                state_path,
            )

            response = TestClient(app).post("/api/research/projects/current/manager/reconcile")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["reconciled"], 1)
        self.assertEqual(response.json()["intent"]["direction"], "lagging turn recovered")

    def test_research_manager_terminal_state_uses_assistant_item_from_lagging_thread_read(self):
        from agent_console import server

        class FakeAppServer:
            def terminal_turn(self, thread_id, turn_id):
                return None

            def read_turn(self, thread_id, turn_id):
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "inProgress",
                    "items": [{"id": "item-final", "type": "agentMessage", "text": '{"actions": []}'}],
                }

            def notifications(self):
                return []

        app = server.create_app()
        app.state.agent_console.codex_app_server = FakeAppServer()

        terminal = server._research_manager_terminal_state(app, "thread-lagging", "turn-lagging")

        self.assertEqual(terminal["status"], "completed")
        self.assertEqual(terminal["items"][0]["id"], "item-final")

    def test_research_manager_second_terminal_failure_is_delivered_once(self):
        from agent_console import server
        from agent_console.research import (
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            append_project_event,
            load_project_events,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f55d0-3333-7333-8333-333333333333"

        class FakeAppServer:
            def terminal_turn(self, candidate_thread_id, turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": turn_id,
                    "status": "failed",
                    "message": "The provider rejected this retry.",
                    "codex_error_info": "badRequest",
                }

            def read_turn(self, candidate_thread_id, turn_id):
                return self.terminal_turn(candidate_thread_id, turn_id)

            def active_turn(self, candidate_thread_id):
                return None

            def notifications(self):
                return []

            def pending_approvals(self, candidate_thread_id):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            app.state.agent_console.codex_app_server = FakeAppServer()
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id="turn-retry",
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="manager-start-retry",
                    project_id="current",
                    run_id=run.id,
                    type="manager_turn_started",
                    source="codex_controller",
                    subject_id="turn-retry",
                    payload={
                        "source_user_event_id": "evt-source",
                        "message": "Continue",
                        "thread_id": thread_id,
                        "turn_id": "turn-retry",
                        "prompt_kind": "bootstrap",
                        "state_digest": "retry-digest",
                        "state_snapshot": {},
                        "recovery_attempt": 1,
                    },
                ),
                state_path,
            )
            client = TestClient(app)
            first = client.post("/api/research/projects/current/manager/reconcile")
            second = client.post("/api/research/projects/current/manager/reconcile")
            events = load_project_events("current", state_path)

        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["manager"]["status"], "failed")
        self.assertIn("provider rejected", first.json()["messages"][-1]["text"])
        self.assertEqual(second.json()["manager"]["status"], "failed")
        assistant_messages = [row for row in second.json()["messages"] if row["role"] == "assistant"]
        self.assertEqual(len(assistant_messages), 1)
        self.assertEqual(len([event for event in events if event.type == "manager_turn_failed"]), 1)

    def test_research_manager_interrupted_turn_reconciles_to_terminal_failure_once(self):
        from agent_console import server
        from agent_console.research import (
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            append_project_event,
            load_project_events,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f6500-1111-7111-8111-111111111111"
        turn_id = "turn-interrupted"

        class FakeAppServer:
            def terminal_turn(self, candidate_thread_id, candidate_turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": candidate_turn_id,
                    "status": "interrupted",
                    "message": "Turn was interrupted after a prior failure.",
                    "items": [],
                }

            def read_turn(self, candidate_thread_id, candidate_turn_id):
                return self.terminal_turn(candidate_thread_id, candidate_turn_id)

            def active_turn(self, candidate_thread_id):
                return None

            def notifications(self):
                return []

            def pending_approvals(self, candidate_thread_id):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            app.state.agent_console.codex_app_server = FakeAppServer()
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Continue"), state_path)
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id=turn_id,
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-interrupted-start",
                    project_id="current",
                    run_id=run.id,
                    type="manager_turn_started",
                    source="codex_controller",
                    subject_id=turn_id,
                    payload={
                        "source_user_event_id": "evt-user",
                        "thread_id": thread_id,
                        "turn_id": turn_id,
                    },
                ),
                state_path,
            )
            client = TestClient(app)

            manager_before = client.get("/api/research/projects/current/manager")
            first = client.post("/api/research/projects/current/manager/reconcile")
            second = client.post("/api/research/projects/current/manager/reconcile")
            events = load_project_events("current", state_path)

        self.assertEqual(manager_before.status_code, 200)
        self.assertEqual(manager_before.json()["manager"]["status"], "interrupted")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["manager"]["status"], "failed")
        self.assertIn("interrupted", first.json()["manager"]["error"].lower())
        self.assertEqual(second.json()["manager"]["status"], "failed")
        self.assertEqual(len([event for event in events if event.type == "manager_turn_failed"]), 1)

    def test_research_manager_completed_invalid_output_reconciles_to_failure(self):
        from agent_console import server
        from agent_console.research import (
            ProjectEvent,
            ResearchProject,
            ResearchRun,
            append_project_event,
            load_project_events,
            save_research_project,
            save_research_run,
        )

        thread_id = "019f6500-2222-7222-8222-222222222222"
        turn_id = "turn-invalid-output"

        class FakeAppServer:
            def terminal_turn(self, candidate_thread_id, candidate_turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": candidate_turn_id,
                    "status": "completed",
                    "items": [{"type": "agentMessage", "id": "bad-item", "text": "not JSON"}],
                }

            def read_turn(self, candidate_thread_id, candidate_turn_id):
                return self.terminal_turn(candidate_thread_id, candidate_turn_id)

            def active_turn(self, candidate_thread_id):
                return None

            def notifications(self):
                return []

            def pending_approvals(self, candidate_thread_id):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Continue"), state_path)
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id=turn_id,
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-invalid-start",
                    project_id="current",
                    run_id=run.id,
                    type="manager_turn_started",
                    source="codex_controller",
                    subject_id=turn_id,
                    payload={"source_user_event_id": "evt-user", "thread_id": thread_id, "turn_id": turn_id},
                ),
                state_path,
            )

            response = TestClient(app).post("/api/research/projects/current/manager/reconcile")
            events = load_project_events("current", state_path)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["manager"]["status"], "failed")
        self.assertIn("valid structured ARIS response", response.json()["manager"]["error"])
        self.assertEqual(len([event for event in events if event.type == "manager_turn_failed"]), 1)

    def test_research_project_manager_reconcile_records_actions_without_plan_patch(self):
        from agent_console import server
        from agent_console.research import ResearchProject, load_project_events, save_research_project

        controller_json = json.dumps(
            {
                "assistant_summary": "Inspect available server resources before changing the plan.",
                "manager_stage": "project_status",
                "plan_operations": [],
                "actions": [
                    {
                        "action": "probe_resources",
                        "title": "Inspect available servers",
                        "reason": "server capacity is unknown",
                        "risk": "low",
                    }
                ],
            }
        )

        class FakeAppServer:
            def pending_approvals(self, thread_id):
                return []

            def read_turn(self, thread_id, turn_id):
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "completed",
                    "items": [{"id": "controller-probe-1", "type": "agentMessage", "text": controller_json}],
                }

            def notifications(self):
                return [
                    {
                        "jsonrpc": "2.0",
                        "method": "item/completed",
                        "params": {
                            "threadId": "research-manager-current",
                            "turnId": "turn-probe-1",
                            "item": {
                                "id": "controller-probe-1",
                                "type": "agentMessage",
                                "text": controller_json,
                            },
                        },
                    }
                ]

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id="rt-current",
                    aris_manager_thread_id="research-manager-current",
                    aris_manager_last_turn_id="turn-probe-1",
                ),
                app.state.agent_console.research_state_path,
            )
            response = TestClient(app).post("/api/research/projects/current/manager/reconcile")
            events = load_project_events("current", app.state.agent_console.research_state_path)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["reconciled"], 1)
        self.assertIsNone(data["patch"])
        self.assertIn("probe_resources", {row["action"] for row in data["pending_actions"]})
        reconciled_events = [event for event in events if event.type == "manager_reconciled"]
        self.assertEqual(len(reconciled_events), 1)
        self.assertIsNone(reconciled_events[0].payload["patch_id"])

    def test_research_project_manager_reconcile_auto_executes_new_safe_probe(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchServer, save_research_project, save_research_server

        controller_json = json.dumps(
            {
                "assistant_summary": "Refresh the selected server before scheduling.",
                "manager_stage": "resource_probe",
                "plan_operations": [],
                "actions": [
                    {
                        "action": "probe_resources",
                        "title": "Probe GPU A",
                        "reason": "the live resource snapshot is stale",
                        "risk": "low",
                        "safe_auto": True,
                        "server_id": "gpu-a",
                    }
                ],
            }
        )

        class FakeAppServer:
            def pending_approvals(self, thread_id):
                return []

            def read_turn(self, thread_id, turn_id):
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "completed",
                    "items": [{"id": "controller-safe-probe", "type": "agentMessage", "text": controller_json}],
                }

            def notifications(self):
                return [
                    {
                        "jsonrpc": "2.0",
                        "method": "item/completed",
                        "params": {
                            "threadId": "research-manager-current",
                            "turnId": "turn-safe-probe",
                            "item": {
                                "id": "controller-safe-probe",
                                "type": "agentMessage",
                                "text": controller_json,
                            },
                        },
                    }
                ]

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            save_research_server(
                ResearchServer(id="gpu-a", label="GPU A", ssh="alice@gpu-a", remote_cwd="/repo"),
                app.state.agent_console.research_servers_path,
            )
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id="rt-current",
                    orchestration_mode="auto_safe",
                    aris_manager_thread_id="research-manager-current",
                    aris_manager_last_turn_id="turn-safe-probe",
                ),
                app.state.agent_console.research_state_path,
            )
            with patch.object(
                server,
                "probe_ssh_research_resources",
                return_value=(
                    {
                        "online": True,
                        "remote_cwd_ok": True,
                        "disk_free_gb": 30,
                        "gpus": [],
                        "screen_sessions": [],
                        "active_research_shards": 0,
                        "probe_status": "ok",
                    },
                    None,
                ),
            ) as probe:
                response = TestClient(app).post("/api/research/projects/current/manager/reconcile")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["reconciled"], 1)
        self.assertEqual(data["action_results"][0]["action"], "probe_resources")
        self.assertEqual(data["action_results"][0]["status"], "completed")
        self.assertFalse(any(row["action"] == "probe_resources" for row in data["pending_actions"]))
        probe.assert_called_once()

    def test_research_project_manager_reconcile_backfills_summary_into_chat_once(self):
        from agent_console import server
        from agent_console.research import (
            ProjectEvent,
            ResearchProject,
            append_project_event,
            append_research_message,
            save_research_project,
        )

        assistant_summary = "Probe finished; code and environment are ready, but dataset binding is incomplete."
        controller_json = json.dumps(
            {
                "assistant_summary": assistant_summary,
                "manager_stage": "project_status",
                "plan_operations": [],
                "actions": [],
            }
        )

        class FakeAppServer:
            def pending_approvals(self, thread_id):
                return []

            def read_turn(self, thread_id, turn_id):
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "completed",
                    "items": [{"id": "controller-probe-status", "type": "agentMessage", "text": controller_json}],
                }

            def notifications(self):
                return [
                    {
                        "jsonrpc": "2.0",
                        "method": "item/completed",
                        "params": {
                            "threadId": "research-manager-current",
                            "turnId": "turn-probe-status",
                            "item": {
                                "id": "controller-probe-status",
                                "type": "agentMessage",
                                "text": controller_json,
                            },
                        },
                    }
                ]

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            app.state.agent_console.codex_app_server = FakeAppServer()
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id="rt-current",
                    aris_manager_thread_id="research-manager-current",
                    aris_manager_last_turn_id="turn-probe-status",
                ),
                state_path,
            )
            append_research_message(
                "rt-current",
                "assistant",
                "Codex controller turn turn-probe-status is running or waiting for approval.",
                runs_dir,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-manager-probe-status",
                    project_id="current",
                    run_id="rt-current",
                    type="manager_reconciled",
                    source="codex_controller",
                    subject_id="controller-probe-status",
                    payload={
                        "controller_event_id": "controller-probe-status",
                        "timeline_id": "controller-probe-status",
                        "turn_id": "turn-probe-status",
                        "assistant_summary": assistant_summary,
                        "manager_stage": "project_status",
                    },
                ),
                state_path,
            )

            client = TestClient(app)
            first = client.post("/api/research/projects/current/manager/reconcile")
            second = client.post("/api/research/projects/current/manager/reconcile")

        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["reconciled"], 0)
        self.assertEqual(first.json()["skipped"], 1)
        self.assertEqual(first.json()["manager"]["status"], "reconciled")
        self.assertIn(assistant_summary, first.json()["messages"][-1]["text"])
        delivered = [row for row in second.json()["messages"] if assistant_summary in row["text"]]
        self.assertEqual(len(delivered), 1)
        self.assertEqual(second.json()["manager"]["status"], "reconciled")

    def test_research_project_manager_reconcile_terminal_final_item_ignores_envelope_shaped_decoys(self):
        from agent_console import server
        from agent_console.research import (
            ResearchProject,
            load_project_actions,
            load_project_events,
            save_research_project,
        )

        command_json = json.dumps(
            {
                "assistant_summary": "Tool output pretended to be the controller.",
                "manager_stage": "tool_noise",
                "workflow_phase": "tool_noise",
                "workflow_gate": "tool_noise",
                "resource_binding_decisions": [],
                "plan_operations": [
                    {"op": "update_intent", "path": "/preferred_workflows/-", "value": "tool-noise"}
                ],
                "actions": [],
            }
        )
        earlier_json = json.dumps(
            {
                "assistant_summary": "Earlier assistant envelope should be ignored.",
                "manager_stage": "stale_plan",
                "workflow_phase": "stale_plan",
                "workflow_gate": "stale_plan",
                "resource_binding_decisions": [],
                "plan_operations": [
                    {"op": "update_intent", "path": "/preferred_workflows/-", "value": "stale-workflow"},
                    {
                        "op": "create_or_update_shard",
                        "shard": {
                            "id": "shard-stale",
                            "run_id": "filled-by-server",
                            "title": "Stale shard",
                            "phase": "experiment_bridge",
                            "status": "draft",
                            "risk": "medium",
                            "prompt": "This earlier shard should never be applied.",
                            "expected_artifacts": ["stale/REPORT.md"],
                            "resource_request": {"kind": "experiment", "gpu": "preferred", "estimated_hours": 1},
                        },
                    },
                ],
                "actions": [
                    {
                        "action": "schedule",
                        "title": "Schedule stale shard",
                        "reason": "stale assistant envelope",
                        "risk": "medium",
                        "shard_id": "shard-stale",
                    }
                ],
            }
        )
        final_json = json.dumps(
            {
                "assistant_summary": "Final assistant envelope should be the only one reconciled.",
                "manager_stage": "baseline_reproduction",
                "workflow_phase": "baseline_reproduction",
                "workflow_gate": "schedule_baseline",
                "resource_binding_decisions": [],
                "plan_operations": [
                    {"op": "update_intent", "path": "/preferred_workflows/-", "value": "research-pipeline"},
                    {
                        "op": "create_or_update_shard",
                        "shard": {
                            "id": "shard-final",
                            "run_id": "filled-by-server",
                            "title": "Final shard",
                            "phase": "experiment_bridge",
                            "status": "draft",
                            "risk": "medium",
                            "prompt": "Use the final assistant envelope only.",
                            "expected_artifacts": ["final/REPORT.md"],
                            "resource_request": {"kind": "experiment", "gpu": "required", "estimated_hours": 2},
                        },
                    },
                ],
                "actions": [
                    {
                        "action": "schedule",
                        "title": "Schedule final shard",
                        "reason": "final assistant envelope",
                        "risk": "medium",
                        "shard_id": "shard-final",
                    }
                ],
                "local_work": {
                    "summary": "Reconciled the final assistant envelope only.",
                    "files_changed": ["agent_console\\server.py", "tests/agent_console/test_server.py"],
                    "checks_run": ["python -m pytest -q tests/agent_console/test_server.py -k terminal_final_item"],
                    "next_remote_work": ["Run the remote baseline shard."],
                },
            }
        )

        class FakeAppServer:
            def pending_approvals(self, thread_id):
                return []

            def notifications(self):
                return []

            def read_turn(self, thread_id, turn_id):
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "completed",
                    "items": [
                        {"id": "tool-json-1", "type": "commandOutput", "text": command_json},
                        {"id": "assistant-earlier", "type": "assistantMessage", "text": earlier_json},
                        {"id": "assistant-empty", "type": "assistantMessage", "text": "   "},
                        {"id": "assistant-final", "type": "assistantMessage", "text": final_json},
                    ],
                }

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            app.state.agent_console.codex_app_server = FakeAppServer()
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id="rt-current",
                    aris_manager_thread_id="research-manager-current",
                    aris_manager_last_turn_id="turn-final-1",
                ),
                state_path,
            )

            response = TestClient(app).post("/api/research/projects/current/manager/reconcile")
            events = load_project_events("current", state_path)
            actions = load_project_actions("current", state_path)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["reconciled"], 1)
        self.assertEqual(data["skipped"], 0)
        self.assertEqual(data["manager"]["status"], "reconciled")
        self.assertEqual(data["project"]["aris_manager_last_turn_id"], "turn-final-1")
        self.assertEqual(data["messages"][-1]["text"], "Final assistant envelope should be the only one reconciled.")
        self.assertEqual(data["intent"]["preferred_workflows"], ["research-pipeline"])
        self.assertEqual({row["id"] for row in data["shards"]}, {"shard-final"})
        self.assertEqual({row["shard_id"] for row in data["pending_actions"] if row["action"] == "schedule"}, {"shard-final"})
        self.assertEqual(len([event for event in events if event.type == "manager_reconciled"]), 1)
        self.assertEqual(len([event for event in actions if event.action == "schedule"]), 1)
        local_work_events = [event for event in events if event.type == "manager_local_work"]
        self.assertEqual(len(local_work_events), 1)
        self.assertEqual(local_work_events[0].payload["turn_id"], "turn-final-1")
        self.assertEqual(
            local_work_events[0].payload["reported"]["files_changed"],
            ["agent_console/server.py", "tests/agent_console/test_server.py"],
        )

    def test_research_project_manager_local_work_event_is_idempotent_per_turn(self):
        from agent_console import server
        from agent_console.research import ResearchProject, load_project_events, save_research_project

        controller_json = json.dumps(
            {
                "assistant_summary": "Store local work exactly once per turn.",
                "manager_stage": "project_status",
                "workflow_phase": "project_status",
                "workflow_gate": "record_local_work",
                "resource_binding_decisions": [],
                "plan_operations": [],
                "actions": [],
                "local_work": {
                    "summary": "Recorded local validation and test work.",
                    "files_changed": ["agent_console/research.py"],
                    "checks_run": ["python -m pytest -q tests/agent_console/test_server.py -k manager_local_work"],
                    "next_remote_work": ["Continue remote execution after local validation."],
                },
            }
        )

        class FakeAppServer:
            def pending_approvals(self, thread_id):
                return []

            def notifications(self):
                return []

            def read_turn(self, thread_id, turn_id):
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "completed",
                    "items": [{"id": "assistant-local-work", "type": "agentMessage", "text": controller_json}],
                }

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            app.state.agent_console.codex_app_server = FakeAppServer()
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id="rt-current",
                    aris_manager_thread_id="research-manager-current",
                    aris_manager_last_turn_id="turn-local-work-1",
                ),
                state_path,
            )

            client = TestClient(app)
            first = client.post("/api/research/projects/current/manager/reconcile")
            second = client.post("/api/research/projects/current/manager/reconcile")
            events = load_project_events("current", state_path)

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json()["reconciled"], 1)
        self.assertEqual(second.json()["reconciled"], 0)
        self.assertEqual(second.json()["skipped"], 1)
        self.assertEqual(len([event for event in events if event.type == "manager_reconciled"]), 1)
        local_work_events = [event for event in events if event.type == "manager_local_work"]
        self.assertEqual(len(local_work_events), 1)
        self.assertEqual(local_work_events[0].payload["thread_id"], "research-manager-current")
        self.assertEqual(local_work_events[0].payload["turn_id"], "turn-local-work-1")
        self.assertFalse(local_work_events[0].payload["verified"])

    def test_research_project_manager_local_work_rejects_path_traversal(self):
        from agent_console import server
        from agent_console.research import ResearchProject, load_project_events, save_research_project

        controller_json = json.dumps(
            {
                "assistant_summary": "Keep the summary but reject invalid local-work paths.",
                "manager_stage": "project_status",
                "workflow_phase": "project_status",
                "workflow_gate": "record_local_work",
                "resource_binding_decisions": [],
                "plan_operations": [],
                "actions": [],
                "local_work": {
                    "summary": "This path should be rejected.",
                    "files_changed": ["../secret.txt"],
                    "checks_run": ["python -m pytest -q tests/agent_console/test_server.py -k manager_local_work"],
                    "next_remote_work": ["Continue with a clean path list."],
                },
            }
        )

        class FakeAppServer:
            def pending_approvals(self, thread_id):
                return []

            def notifications(self):
                return []

            def read_turn(self, thread_id, turn_id):
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "completed",
                    "items": [{"id": "assistant-invalid-local-work", "type": "assistantMessage", "text": controller_json}],
                }

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            app.state.agent_console.codex_app_server = FakeAppServer()
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id="rt-current",
                    aris_manager_thread_id="research-manager-current",
                    aris_manager_last_turn_id="turn-local-work-invalid",
                ),
                state_path,
            )

            response = TestClient(app).post("/api/research/projects/current/manager/reconcile")
            events = load_project_events("current", state_path)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["reconciled"], 1)
        self.assertEqual(len([event for event in events if event.type == "manager_reconciled"]), 1)
        self.assertEqual([event for event in events if event.type == "manager_local_work"], [])

    def test_manager_summary_delivery_is_idempotent_by_thread_and_turn_not_text(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchRun, load_project_events, load_research_messages

        project = ResearchProject(
            id="current",
            title="Current",
            active_run_id="rt-current",
            aris_manager_thread_id="thread-a",
        )
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce")
        result_1 = {
            "assistant_summary": "The current evidence is still incomplete.",
            "thread_id": "thread-a",
            "turn_id": "turn-1",
        }
        result_2 = {
            "assistant_summary": "The current evidence is still incomplete.",
            "thread_id": "thread-a",
            "turn_id": "turn-2",
        }

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            first = server._deliver_reconciled_manager_summary(app, project, run, result_1)
            duplicate = server._deliver_reconciled_manager_summary(app, project, run, result_1)
            second_turn = server._deliver_reconciled_manager_summary(app, project, run, result_2)
            messages = load_research_messages(run.id, app.state.agent_console.research_runs_dir)
            events = load_project_events(project.id, app.state.agent_console.research_state_path)

        self.assertTrue(first)
        self.assertFalse(duplicate)
        self.assertTrue(second_turn)
        self.assertEqual(len([row for row in messages if row["role"] == "assistant"]), 2)
        delivered_events = [event for event in events if event.type == "assistant_message"]
        self.assertEqual([event.payload["turn_id"] for event in delivered_events], ["turn-1", "turn-2"])

    def test_manager_summary_delivery_repairs_event_after_message_only_crash(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchRun, append_research_message, load_project_events, load_research_messages

        project = ResearchProject(id="current", title="Current", active_run_id="rt-current", aris_manager_thread_id="thread-a")
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce")
        result = {"assistant_summary": "Recovered delivery.", "thread_id": "thread-a", "turn_id": "turn-crash"}

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            message_id = server._manager_delivery_message_id("thread-a", "turn-crash", "summary")
            append_research_message(
                run.id,
                "assistant",
                "Recovered delivery.",
                app.state.agent_console.research_runs_dir,
                message_id=message_id,
            )

            delivered = server._deliver_reconciled_manager_summary(app, project, run, result)
            messages = load_research_messages(run.id, app.state.agent_console.research_runs_dir)
            events = load_project_events(project.id, app.state.agent_console.research_state_path)

        self.assertFalse(delivered)
        self.assertEqual(len([row for row in messages if row.get("id") == message_id]), 1)
        self.assertEqual(len([event for event in events if event.type == "assistant_message"]), 1)

    def test_research_project_chat_auto_reconciles_async_controller_terminal_item(self):
        from agent_console import server
        from agent_console.app_server import AppServerResult

        controller_json = json.dumps(
            {
                "assistant_summary": "Controller recovered an async baseline plan.",
                "manager_stage": "baseline_reproduction",
                "plan_operations": [
                    {"op": "update_intent", "path": "/preferred_workflows/-", "value": "research-pipeline"},
                    {
                        "op": "create_or_update_shard",
                        "shard": {
                            "id": "shard-async-controller-baseline",
                            "run_id": "filled-by-server",
                            "title": "Async controller baseline reproduction",
                            "phase": "experiment_bridge",
                            "status": "draft",
                            "risk": "medium",
                            "prompt": "Use ARIS experiment-bridge to reproduce the baseline and report blockers.",
                            "expected_artifacts": ["repro/BASELINE_REPORT.md"],
                            "resource_request": {"kind": "experiment", "gpu": "required", "estimated_hours": 2},
                        },
                    },
                ],
                "actions": [
                    {
                        "action": "schedule",
                        "title": "Schedule async controller baseline",
                        "reason": "controller recovered the next experiment branch",
                        "risk": "medium",
                        "shard_id": "shard-async-controller-baseline",
                    }
                ],
            }
        )

        class FakeAppServer:
            def start_thread(self, *, cwd=None, model=None):
                return "research-manager-current"

            def start_turn(self, thread_id, text, **options):
                return AppServerResult(
                    mode="app-server",
                    thread_id=thread_id,
                    turn_id="turn-async-1",
                    response={"turn": {"id": "turn-async-1"}},
                )

            def pending_approvals(self, thread_id):
                return []

            def read_turn(self, thread_id, turn_id):
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "completed",
                    "items": [
                        {"id": "controller-async-plan-1", "type": "agentMessage", "text": controller_json}
                    ],
                }

            def notifications(self):
                return [
                    {
                        "jsonrpc": "2.0",
                        "method": "turn/event",
                        "params": {
                            "threadId": "research-manager-current",
                            "turnId": "turn-async-1",
                            "event": {
                                "id": "controller-async-plan-1",
                                "type": "message",
                                "role": "assistant",
                                "content": controller_json,
                            },
                        },
                    }
                ]

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            client = TestClient(app)
            client.post("/api/research/projects/current/workspace", json={"local_root": tmp})
            with patch.object(server, "start_ssh_screen_session") as start:
                response = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "current",
                        "message": "Ask the controller to plan baseline reproduction.",
                        "use_aris_manager": True,
                        "auto_reconcile_manager": True,
                    },
                )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["manager"]["status"], "reconciled")
        self.assertEqual(data["manager"]["auto_reconcile"]["reconciled"], 1)
        self.assertIn("research-pipeline", data["intent"]["preferred_workflows"])
        self.assertIn("shard-async-controller-baseline", {row["id"] for row in data["shards"]})
        self.assertIn("schedule", {row["action"] for row in data["pending_actions"]})
        self.assertEqual(data["patch"]["status"], "applied")
        self.assertIn("Controller recovered an async baseline plan.", data["messages"][-1]["text"])
        self.assertNotIn("No plan changes were recorded", data["messages"][-1]["text"])
        start.assert_not_called()

    def test_research_project_chat_keeps_pending_controller_turn_visible(self):
        from agent_console import server
        from agent_console.app_server import AppServerResult

        class FakeAppServer:
            def start_thread(self, *, cwd=None, model=None):
                return "019f5211-3333-7333-8333-333333333333"

            def start_turn(self, thread_id, text, **options):
                return AppServerResult(
                    mode="app-server",
                    thread_id=thread_id,
                    turn_id="turn-pending-1",
                    response={"turn": {"id": "turn-pending-1"}},
                )

            def pending_approvals(self, thread_id):
                return []

            def notifications(self):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            app.state.agent_console.codex_app_server = FakeAppServer()
            client = TestClient(app)
            client.post("/api/research/projects/current/workspace", json={"local_root": tmp})
            with patch.object(server, "start_ssh_screen_session") as start:
                response = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "current",
                        "message": "Ask the controller to think through the next reproduction step.",
                        "use_aris_manager": True,
                        "auto_reconcile_manager": True,
                    },
                )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["manager"]["status"], "pending_reconcile")
        self.assertEqual(data["manager"]["mode"], "codex_app_server")
        self.assertEqual(data["manager"]["turn_id"], "turn-pending-1")
        self.assertEqual(data["project"]["aris_manager_last_turn_id"], "turn-pending-1")
        self.assertEqual(data["manager"]["auto_reconcile"], {"reconciled": 0, "skipped": 0})
        self.assertIsNone(data["patch"])
        self.assertEqual(data["messages"][-1]["role"], "user")
        self.assertEqual(data["messages"][-1]["text"], "Ask the controller to think through the next reproduction step.")
        self.assertFalse(any(event["type"] == "assistant_message" for event in data["events"]))
        start.assert_not_called()

    def test_research_project_chat_rejects_second_message_while_manager_turn_is_active(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchRun, load_project_events, load_research_messages, save_research_project, save_research_run

        thread_id = "019f55e0-1111-7111-8111-111111111111"

        class FakeAppServer:
            def active_turn(self, candidate_thread_id):
                return "turn-running" if candidate_thread_id == thread_id else None

            def pending_approvals(self, candidate_thread_id):
                return []

            def notifications(self):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            app.state.agent_console.codex_app_server = FakeAppServer()
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id="turn-running",
                ),
                state_path,
            )

            response = TestClient(app).post(
                "/api/research/projects/chat",
                json={"project_id": "current", "message": "Start another direction", "use_aris_manager": True},
            )
            messages = load_research_messages(run.id, runs_dir)
            events = load_project_events("current", state_path)

        self.assertEqual(response.status_code, 409)
        self.assertIn("already running", response.json()["detail"])
        self.assertEqual(messages, [])
        self.assertFalse(any(event.type == "user_message" for event in events))

    def test_research_project_chat_rejects_in_progress_turn_recovered_after_restart(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchRun, load_research_messages, save_research_project, save_research_run

        thread_id = "019f5600-3333-7333-8333-333333333333"

        class FakeAppServer:
            def active_turn(self, candidate_thread_id):
                return None

            def terminal_turn(self, candidate_thread_id, turn_id):
                return None

            def read_turn(self, candidate_thread_id, turn_id):
                return {
                    "thread_id": candidate_thread_id,
                    "turn_id": turn_id,
                    "status": "inProgress",
                    "message": "",
                    "codex_error_info": None,
                    "items": [],
                }

            def pending_approvals(self, candidate_thread_id):
                return []

            def notifications(self):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            app.state.agent_console.codex_app_server = FakeAppServer()
            run = save_research_run(ResearchRun(id="rt-current", title="Current", objective="Reproduce"), state_path)
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id=run.id,
                    aris_manager_thread_id=thread_id,
                    aris_manager_last_turn_id="turn-running",
                ),
                state_path,
            )

            response = TestClient(app).post(
                "/api/research/projects/chat",
                json={"project_id": "current", "message": "Overlapping turn", "use_aris_manager": True},
            )
            messages = load_research_messages(run.id, runs_dir)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(messages, [])

    def test_research_project_chat_marks_manager_turn_reconciled_once(self):
        from agent_console import server
        from agent_console.research import load_project_actions, load_project_events

        manager_payload = {
            "assistant_summary": "Controller planned the baseline.",
            "manager_stage": "baseline_reproduction",
            "_manager_thread_id": "research-manager-current",
            "_manager_turn_id": "turn-controller-1",
            "plan_operations": [
                {"op": "update_intent", "path": "/preferred_workflows/-", "value": "research-pipeline"},
                {
                    "op": "create_or_update_shard",
                    "shard": {
                        "id": "shard-controller-baseline",
                        "run_id": "filled-by-server",
                        "title": "Controller baseline reproduction",
                        "phase": "experiment_bridge",
                        "status": "draft",
                        "risk": "medium",
                        "prompt": "Use ARIS experiment-bridge to reproduce the baseline and report blockers.",
                        "expected_artifacts": ["repro/BASELINE_REPORT.md"],
                        "resource_request": {"kind": "experiment", "gpu": "required", "estimated_hours": 2},
                    },
                },
            ],
            "actions": [
                {
                    "action": "schedule",
                    "title": "Schedule controller baseline",
                    "reason": "controller recovered the next experiment branch",
                    "risk": "medium",
                    "shard_id": "shard-controller-baseline",
                }
            ],
        }
        controller_json = json.dumps(
            {key: value for key, value in manager_payload.items() if not key.startswith("_")}
        )

        class FakeAppServer:
            def pending_approvals(self, thread_id):
                return []

            def read_turn(self, thread_id, turn_id):
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "completed",
                    "items": [{"id": "controller-plan-1", "type": "agentMessage", "text": controller_json}],
                }

            def notifications(self):
                return [
                    {
                        "jsonrpc": "2.0",
                        "method": "turn/event",
                        "params": {
                            "threadId": "research-manager-current",
                            "turnId": "turn-controller-1",
                            "event": {"id": "controller-plan-1", "type": "message", "role": "assistant", "content": controller_json},
                        },
                    }
                ]

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            with patch.object(server, "_run_aris_manager_planner", return_value=(manager_payload, None)):
                chat = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "current",
                        "message": "Use the controller to plan baseline reproduction.",
                        "use_aris_manager": True,
                    },
                )
            app.state.agent_console.codex_app_server = FakeAppServer()
            reconciled = client.post("/api/research/projects/current/manager/reconcile")
            events = load_project_events("current", app.state.agent_console.research_state_path)
            actions = load_project_actions("current", app.state.agent_console.research_state_path)

        self.assertEqual(chat.status_code, 200)
        self.assertEqual(reconciled.status_code, 200)
        self.assertEqual(reconciled.json()["reconciled"], 0)
        self.assertEqual(reconciled.json()["skipped"], 1)
        self.assertEqual(sum(1 for event in events if event.type == "manager_reconciled"), 1)
        self.assertEqual(sum(1 for action in actions if action.action == "schedule"), 1)

    def test_research_project_chat_confirm_plan_followups_uses_manager_plan_operations(self):
        from agent_console import server
        from agent_console.research import (
            ProjectEvent,
            ResearchProject,
            ResearchResourceSnapshot,
            ResearchGpu,
            ResearchShard,
            ServerReadiness,
            append_project_event,
            load_plan_patches,
            save_resource_snapshot,
            save_research_project,
            save_research_shards,
            save_server_readiness,
        )

        manager_payload = {
            "assistant_summary": "The analyzed baseline suggests a LR sweep before larger ablations.",
            "manager_stage": "experiment_planning",
            "plan_operations": [],
            "actions": [
                {
                    "action": "plan_followups",
                    "title": "Plan LR sweep follow-up",
                    "reason": "analysis shows instability that should be isolated first",
                    "risk": "medium",
                    "shard_id": "shard-done",
                    "plan_operations": [
                        {
                            "op": "update_intent",
                            "path": "/open_questions/-",
                            "value": "Does a smaller learning-rate sweep stabilize the reproduced baseline?",
                        },
                        {
                            "op": "create_or_update_shard",
                            "shard": {
                                "id": "manager-lr-sweep",
                                "run_id": "filled-by-server",
                                "title": "Learning-rate stability sweep",
                                "phase": "experiment_plan",
                                "status": "draft",
                                "risk": "medium",
                                "prompt": "Use ARIS experiment-plan to run a minimal LR sweep based on the analyzed baseline.",
                                "expected_artifacts": ["refine-logs/LR_SWEEP_RESULTS.md"],
                                "depends_on": ["shard-done"],
                                "resource_request": {
                                    "kind": "experiment",
                                    "gpu": "preferred",
                                    "estimated_hours": 1,
                                    "min_disk_free_gb": 10,
                                },
                            },
                        },
                    ],
                }
            ],
        }

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )
            client.post("/api/research/runs", json={"id": "rt-manager-followup", "title": "Manager Followup", "objective": "Improve baseline"})
            project = save_research_project(
                ResearchProject(id="manager-followup", title="Manager Followup", active_run_id="rt-manager-followup"),
                state_path,
            )
            save_research_shards(
                "rt-manager-followup",
                [
                    ResearchShard(
                        id="shard-done",
                        run_id="rt-manager-followup",
                        title="Done baseline",
                        phase="experiment_bridge",
                        status="collected",
                        server_id="gpu-a",
                        remote_cwd="/srv/repro",
                        artifact_status="collected",
                    ),
                ],
                state_path,
            )
            save_server_readiness(
                ServerReadiness(
                    project_id=project.id,
                    server_id="gpu-a",
                    remote_workspace="/srv/repro",
                    status="ready",
                    code_status="ready",
                    data_status="ready",
                    env_status="ready",
                    smoke_status="passed",
                ),
                state_path,
            )
            save_resource_snapshot(
                ResearchResourceSnapshot(
                    server_id="gpu-a",
                    server_label="GPU A",
                    online=True,
                    remote_cwd_ok=True,
                    disk_free_gb=200,
                    probe_status="ok",
                    gpus=[ResearchGpu(index=0, name="RTX 4090", memory_total_mb=24564, memory_free_mb=22000)],
                ),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-analysis-manager",
                    project_id=project.id,
                    run_id="rt-manager-followup",
                    type="analysis_created",
                    source="analyzer",
                    subject_id="shard-done",
                    payload={"summary": "Baseline is unstable across seeds; try a learning-rate sweep."},
                ),
                state_path,
            )

            with (
                patch.object(server, "_run_aris_manager_planner", return_value=(manager_payload, None)),
                patch.object(server, "start_ssh_screen_session") as start,
            ):
                chat = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": project.id,
                        "run_id": "rt-manager-followup",
                        "message": "根据结果继续规划下一轮实验。",
                        "use_aris_manager": True,
                    },
                )
                action_id = chat.json()["pending_actions"][0]["id"]
                confirmed = client.post(
                    "/api/research/projects/manager-followup/actions/confirm",
                    json={"action_id": action_id},
                )
            patches = load_plan_patches(project.id, state_path)

        self.assertEqual(chat.status_code, 200)
        self.assertEqual(confirmed.status_code, 200)
        data = confirmed.json()
        shard_ids = {row["id"] for row in data["shards"]}
        self.assertIn("manager-lr-sweep", shard_ids)
        self.assertNotIn("followup-shard-done-ablation", shard_ids)
        plan_patch = patches[-1]
        self.assertEqual(plan_patch.source_event_id, "evt-analysis-manager")
        self.assertTrue(any(operation.get("shard", {}).get("id") == "manager-lr-sweep" for operation in plan_patch.operations))
        self.assertEqual(data["action_results"][0]["patch_source"], "manager_action")
        preview_by_shard = {row["shard_id"]: row for row in data["action_results"][0]["resource_preview"]}
        self.assertEqual(preview_by_shard["manager-lr-sweep"]["server_id"], "gpu-a")
        self.assertIn(preview_by_shard["manager-lr-sweep"]["decision"], {"ask", "ready"})
        self.assertTrue(preview_by_shard["manager-lr-sweep"]["reasons"] or preview_by_shard["manager-lr-sweep"]["blocking_reasons"])
        start.assert_not_called()

    def test_research_project_confirm_plan_followups_rejects_unsafe_manager_operations(self):
        from agent_console import server
        from agent_console.research import (
            ProjectEvent,
            ResearchAction,
            ResearchProject,
            ResearchShard,
            append_project_event,
            load_plan_patches,
            save_project_action,
            save_research_project,
            save_research_shards,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-unsafe-followup", "title": "Unsafe Followup", "objective": "Improve baseline"})
            project = save_research_project(
                ResearchProject(id="unsafe-followup", title="Unsafe Followup", active_run_id="rt-unsafe-followup"),
                state_path,
            )
            save_research_shards(
                "rt-unsafe-followup",
                [
                    ResearchShard(
                        id="shard-done",
                        run_id="rt-unsafe-followup",
                        title="Done baseline",
                        phase="experiment_bridge",
                        status="collected",
                        artifact_status="collected",
                    ),
                ],
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-analysis-unsafe",
                    project_id=project.id,
                    run_id="rt-unsafe-followup",
                    type="analysis_created",
                    source="analyzer",
                    subject_id="shard-done",
                    payload={"summary": "Try another experiment."},
                ),
                state_path,
            )
            action = save_project_action(
                ResearchAction(
                    id="unsafe-plan-followups",
                    project_id=project.id,
                    run_id="rt-unsafe-followup",
                    action="plan_followups",
                    title="Plan unsafe follow-up",
                    status="pending",
                    shard_id="shard-done",
                    requires_confirmation=True,
                    payload={"plan_operations": [{"op": "dispatch_shard", "shard_id": "shard-done"}]},
                ),
                state_path,
            )

            with patch.object(server, "start_ssh_screen_session") as start:
                confirmed = client.post(
                    "/api/research/projects/unsafe-followup/actions/confirm",
                    json={"action_id": action.id},
                )
            patches = load_plan_patches(project.id, state_path)

        self.assertEqual(confirmed.status_code, 400)
        self.assertIn("unsupported plan operation", confirmed.json()["detail"])
        self.assertEqual(patches, [])
        start.assert_not_called()

    def test_research_project_chat_preserves_generic_manager_payload_when_gate_action_is_specific(self):
        from agent_console import server
        from agent_console.research import (
            CodeSnapshot,
            LocalWorkspace,
            ProjectEvent,
            ResearchProject,
            ResearchShard,
            ServerReadiness,
            append_project_event,
            load_project_actions,
            save_code_snapshot,
            save_local_workspace,
            save_research_project,
            save_research_shards,
            save_server_readiness,
        )

        manager_payload = {
            "assistant_summary": "Use a custom repair plan from the analysis.",
            "manager_stage": "followup",
            "plan_operations": [],
            "actions": [
                {
                    "action": "plan_followups",
                    "title": "Plan custom repair",
                    "reason": "manager supplied a custom follow-up patch",
                    "risk": "medium",
                    "plan_operations": [
                        {
                            "op": "update_intent",
                            "path": "/open_questions/-",
                            "value": "Does a targeted repair beat the failed pilot?",
                        }
                    ],
                }
            ],
        }

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/servers", json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"})
            client.post("/api/research/runs", json={"id": "rt-manager-specific", "title": "Manager Specific", "objective": "Follow up"})
            project = save_research_project(
                ResearchProject(
                    id="manager-specific",
                    title="Manager Specific",
                    active_run_id="rt-manager-specific",
                    local_workspace_id="ws-manager-specific",
                    active_code_snapshot_id="snap-manager-specific",
                ),
                state_path,
            )
            save_local_workspace(
                LocalWorkspace(
                    id="ws-manager-specific",
                    project_id=project.id,
                    local_root="D:/repo",
                    git_remote="https://example/repo.git",
                    git_commit="abc123",
                ),
                state_path,
            )
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-manager-specific",
                    project_id=project.id,
                    workspace_id="ws-manager-specific",
                    git_remote="https://example/repo.git",
                    branch="main",
                    commit="abc123",
                ),
                state_path,
            )
            save_server_readiness(ServerReadiness(project_id=project.id, server_id="gpu-a", remote_workspace="/srv/repro", status="ready"), state_path)
            save_research_shards(
                "rt-manager-specific",
                [
                    ResearchShard(
                        id="shard-done",
                        run_id="rt-manager-specific",
                        title="Done",
                        phase="experiment_bridge",
                        status="collected",
                        server_id="gpu-a",
                        artifact_status="collected",
                    ),
                ],
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-manager-specific-analysis",
                    project_id=project.id,
                    run_id="rt-manager-specific",
                    type="analysis_created",
                    source="analyzer",
                    subject_id="shard-done",
                    payload={"summary": "Analysis ready.", "artifact_paths": ["results/metrics.json"]},
                ),
                state_path,
            )

            with patch.object(server, "_run_aris_manager_planner", return_value=(manager_payload, None)):
                chat = client.post(
                    "/api/research/projects/chat",
                    json={"project_id": project.id, "message": "继续推进", "use_aris_manager": True},
                )
            actions = load_project_actions(project.id, state_path, include_terminal=False)

        self.assertEqual(chat.status_code, 200)
        plan_actions = [action for action in actions if action.action == "plan_followups"]
        self.assertEqual(len(plan_actions), 1)
        self.assertEqual(plan_actions[0].shard_id, "shard-done")
        self.assertEqual(plan_actions[0].payload["source"], "gate_router")
        self.assertEqual(plan_actions[0].payload["plan_operations"][0]["value"], "Does a targeted repair beat the failed pilot?")

    def test_research_project_manager_resume_launches_codex_thread(self):
        from agent_console import server
        from agent_console.research import LocalWorkspace, ResearchProject, save_local_workspace, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            workspace = save_local_workspace(
                LocalWorkspace(id="ws-current", project_id="current", local_root=str(Path(tmp))),
                app.state.agent_console.research_state_path,
            )
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    local_workspace_id=workspace.id,
                    aris_manager_thread_id="research-manager-current",
                ),
                app.state.agent_console.research_state_path,
            )
            with patch.object(server, "_launch_local_resume", return_value=None) as launch:
                response = TestClient(app).post("/api/research/projects/current/manager/resume")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["launched"])
        launch.assert_called_once()
        self.assertIn("codex resume", launch.call_args.args[0])
        self.assertIn("research-manager-current", launch.call_args.args[0])

    def test_research_project_chat_modes_control_safe_probe_actions(self):
        from agent_console import server

        def make_app(tmp: str):
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"},
            )
            return app, client

        with tempfile.TemporaryDirectory() as tmp:
            app, client = make_app(tmp)
            with patch.object(server, "probe_ssh_research_resources") as probe:
                manual = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "manual-project",
                        "message": "先看一下服务器已有资源",
                        "orchestration_mode": "manual",
                    },
                )
            manual_data = manual.json()
            self.assertEqual(manual.status_code, 200)
            self.assertEqual(manual_data["project"]["orchestration_mode"], "manual")
            self.assertEqual(manual_data["action_results"], [])
            self.assertEqual(manual_data["pending_actions"], [])
            self.assertEqual(manual_data["next_actions"][0]["action"], "probe_resources")
            probe.assert_not_called()

        with tempfile.TemporaryDirectory() as tmp:
            app, client = make_app(tmp)
            with patch.object(server, "probe_ssh_research_resources") as probe:
                suggest = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "suggest-project",
                        "message": "先看一下服务器已有资源",
                        "orchestration_mode": "suggest_next",
                    },
                )
            suggest_data = suggest.json()
            self.assertEqual(suggest.status_code, 200)
            self.assertEqual(suggest_data["project"]["orchestration_mode"], "suggest_next")
            self.assertEqual(suggest_data["action_results"], [])
            self.assertIn("actions", suggest_data)
            self.assertEqual(suggest_data["actions"][0]["status"], "pending")
            self.assertEqual(suggest_data["pending_actions"][0]["action"], "probe_resources")
            self.assertEqual(suggest_data["pending_actions"][0]["id"], suggest_data["actions"][0]["id"])
            self.assertTrue(suggest_data["pending_actions"][0]["requires_confirmation"])
            probe.assert_not_called()

        with tempfile.TemporaryDirectory() as tmp:
            app, client = make_app(tmp)
            with patch.object(
                server,
                "probe_ssh_research_resources",
                return_value=(
                    {
                        "online": True,
                        "remote_cwd_ok": True,
                        "disk_free_gb": 100,
                        "gpus": [{"index": 0, "name": "RTX 4090", "memory_total_mb": 24564, "memory_free_mb": 22000}],
                        "screen_sessions": [],
                        "active_research_shards": 0,
                        "probe_status": "ok",
                    },
                    None,
                ),
            ) as probe:
                auto = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "auto-project",
                        "message": "先看一下服务器已有资源",
                        "orchestration_mode": "auto_safe",
                    },
                )
            auto_data = auto.json()
            self.assertEqual(auto.status_code, 200)
            self.assertEqual(auto_data["project"]["orchestration_mode"], "auto_safe")
            self.assertEqual(auto_data["pending_actions"], [])
            self.assertEqual(auto_data["action_results"][0]["action"], "probe_resources")
            self.assertEqual(auto_data["action_results"][0]["status"], "completed")
            self.assertEqual(auto_data["actions"][0]["status"], "completed")
            self.assertEqual(auto_data["resource_snapshots"][0]["server_id"], "gpu-a")
            probe.assert_called_once_with("alice@gpu-a", "/repo", password=None, timeout_seconds=15)

    def test_research_project_chat_updates_active_run_permission_profile(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "remote_cwd": "/repo",
                    "permission_ceiling": "full_auto_within_budget",
                    "tags": ["experiment", "gpu"],
                },
            )
            first = client.post(
                "/api/research/projects/chat",
                json={
                    "project_id": "dynamic-permission",
                    "message": "Plan one experiment.",
                    "permission_profile": "ask_before_dispatch",
                },
            )
            self.assertEqual(first.status_code, 200)
            run_id = first.json()["run"]["id"]
            self.assertEqual(first.json()["run"]["permission_profile"], "ask_before_dispatch")

            second = client.post(
                "/api/research/projects/chat",
                json={
                    "project_id": "dynamic-permission",
                    "run_id": run_id,
                    "message": "For the next round, allow safe automatic tasks.",
                    "permission_profile": "auto_safe_tasks",
                },
            )

            data = second.json()
            self.assertEqual(second.status_code, 200)
            self.assertEqual(data["run"]["id"], run_id)
            self.assertEqual(data["run"]["permission_profile"], "auto_safe_tasks")
            self.assertEqual(data["preview"]["run"]["permission_profile"], "auto_safe_tasks")

    def test_research_project_confirm_action_runs_safe_probe(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"},
            )
            chat = client.post(
                "/api/research/projects/chat",
                json={
                    "project_id": "confirm-project",
                    "message": "先看一下服务器已有资源",
                    "orchestration_mode": "suggest_next",
                },
            )
            self.assertEqual(chat.status_code, 200)
            pending_action = chat.json()["pending_actions"][0]
            self.assertEqual(pending_action["action"], "probe_resources")
            self.assertEqual(chat.json()["actions"][0]["status"], "pending")

            with patch.object(
                server,
                "probe_ssh_research_resources",
                return_value=(
                    {
                        "online": True,
                        "remote_cwd_ok": True,
                        "disk_free_gb": 80,
                        "gpus": [{"index": 0, "name": "RTX 4090", "memory_total_mb": 24564, "memory_free_mb": 20480}],
                        "screen_sessions": [],
                        "active_research_shards": 0,
                        "probe_status": "ok",
                    },
                    None,
                ),
            ) as probe:
                confirmed = client.post(
                    "/api/research/projects/confirm-project/actions/confirm",
                    json={"action_id": pending_action["id"]},
                )

            data = confirmed.json()
            self.assertEqual(confirmed.status_code, 200)
            self.assertEqual(data["action_results"][0]["action"], "probe_resources")
            self.assertEqual(data["action_results"][0]["status"], "completed")
            self.assertEqual(data["action_results"][0]["action_id"], pending_action["id"])
            self.assertEqual(data["actions"][0]["id"], pending_action["id"])
            self.assertEqual(data["actions"][0]["status"], "completed")
            self.assertEqual(data["resource_snapshots"][0]["server_id"], "gpu-a")
            self.assertTrue(data["next_actions"])
            self.assertNotEqual(data["next_actions"][0]["action"], "probe_resources")
            probe.assert_called_once_with("alice@gpu-a", "/repo", password=None, timeout_seconds=15)

            rejected = client.post(
                "/api/research/projects/confirm-project/actions/confirm",
                json={"action": "dispatch"},
            )
            self.assertEqual(rejected.status_code, 400)

    def test_research_project_chat_queues_expanded_actions_without_auto_dispatch(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"},
            )
            monitor_snapshot = HostSnapshot(
                host_id="gpu-a",
                host_label="GPU A",
                collected_at_ms=123,
                sessions=[],
                screen_sessions=[],
            )

            with (
                patch.object(
                    server,
                    "probe_ssh_research_resources",
                    return_value=(
                        {
                            "online": True,
                            "remote_cwd_ok": True,
                            "disk_free_gb": 80,
                            "gpus": [{"index": 0, "name": "RTX 4090", "memory_total_mb": 24564, "memory_free_mb": 20480}],
                            "screen_sessions": [],
                            "active_research_shards": 0,
                            "probe_status": "ok",
                        },
                        None,
                    ),
                ) as probe,
                patch.object(server, "collect_ssh_snapshot", return_value=monitor_snapshot) as monitor,
            ):
                response = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "flow-project",
                        "message": "Probe resources, prepare servers, schedule experiments, monitor jobs, and collect artifacts.",
                        "orchestration_mode": "auto_safe",
                    },
                )

            data = response.json()
            actions = {row["action"]: row for row in data["actions"]}
            pending = {row["action"]: row for row in data["pending_actions"]}
            completed = [row for row in data["actions"] if row["status"] == "completed"]

            self.assertEqual(response.status_code, 200)
            self.assertIn("probe_resources", actions)
            self.assertIn("prepare_server", actions)
            self.assertIn("schedule", actions)
            self.assertIn("monitor", actions)
            self.assertIn("collect_artifacts", actions)
            self.assertEqual(actions["probe_resources"]["status"], "completed")
            self.assertEqual(actions["monitor"]["status"], "completed")
            self.assertEqual(actions["prepare_server"]["status"], "pending")
            self.assertEqual(actions["collect_artifacts"]["status"], "pending")
            self.assertEqual({row["action"] for row in completed}, {"probe_resources", "monitor"})
            self.assertNotIn("probe_resources", pending)
            self.assertNotIn("monitor", pending)
            self.assertIn("prepare_server", pending)
            self.assertIn("schedule", pending)
            self.assertIn("collect_artifacts", pending)
            self.assertEqual(data["action_results"][0]["action"], "probe_resources")
            self.assertEqual(data["action_results"][1]["action"], "monitor")
            probe.assert_called_once()
            monitor.assert_called_once()

    def test_research_project_confirm_prepare_action_creates_setup_shards(self):
        from agent_console import server
        from agent_console.research import CodeSnapshot, ResearchProject, save_code_snapshot, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            save_research_project(
                ResearchProject(id="confirm-prepare", title="Confirm Prepare", active_code_snapshot_id="snap-prepare-1"),
                state_path,
            )
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-prepare-1",
                    project_id="confirm-prepare",
                    workspace_id="ws-prepare",
                    git_remote="https://github.com/example/repro.git",
                    branch="main",
                    commit="a" * 40,
                ),
                state_path,
            )
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )
            chat = client.post(
                "/api/research/projects/chat",
                json={
                    "project_id": "confirm-prepare",
                    "title": "Confirm Prepare",
                    "message": "Prepare servers for this project.",
                    "orchestration_mode": "suggest_next",
                },
            )
            pending_action = chat.json()["pending_actions"][0]

            with patch.object(server, "start_ssh_screen_session") as start:
                confirmed = client.post(
                    "/api/research/projects/confirm-prepare/actions/confirm",
                    json={"action_id": pending_action["id"]},
                )

        data = confirmed.json()
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(data["action_results"][0]["action"], "prepare_server")
        self.assertEqual(data["action_results"][0]["status"], "completed")
        self.assertEqual(data["action_results"][0]["prepared"], 1)
        self.assertEqual(data["actions"][0]["status"], "completed")
        self.assertEqual(data["pending_actions"], [])
        self.assertEqual(data["readiness"][0]["server_id"], "gpu-a")
        self.assertEqual(data["readiness"][0]["status"], "preparing")
        setup_shards = [row for row in data["shards"] if row["phase"] == "setup"]
        self.assertEqual(len(setup_shards), 1)
        self.assertEqual(setup_shards[0]["server_id"], "gpu-a")
        start.assert_not_called()

    def test_research_project_confirm_schedule_action_returns_decisions_without_dispatch(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "cpu-a", "label": "CPU A", "ssh": "cpu", "remote_cwd": "/repo"},
            )
            chat = client.post(
                "/api/research/projects/chat",
                json={
                    "project_id": "confirm-schedule",
                    "message": "Explore KV cache compression, then schedule experiments.",
                    "orchestration_mode": "suggest_next",
                },
            )
            pending_action = next(row for row in chat.json()["pending_actions"] if row["action"] == "schedule")
            with patch.object(
                server,
                "probe_ssh_research_resources",
                return_value=(
                    {
                        "online": True,
                        "remote_cwd_ok": True,
                        "disk_free_gb": 30,
                        "gpus": [],
                        "screen_sessions": [],
                        "active_research_shards": 0,
                        "probe_status": "ok",
                    },
                    None,
                ),
            ):
                client.post("/api/research/servers/probe", json={"server_id": "cpu-a"})

            with patch.object(server, "start_ssh_screen_session") as start:
                confirmed = client.post(
                    "/api/research/projects/confirm-schedule/actions/confirm",
                    json={"action_id": pending_action["id"]},
                )

        data = confirmed.json()
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(data["action_results"][0]["action"], "schedule")
        self.assertEqual(data["action_results"][0]["status"], "completed")
        self.assertGreaterEqual(data["action_results"][0]["decisions"], 1)
        self.assertEqual(data["actions"][0]["status"], "completed")
        self.assertTrue(data["dispatch_decisions"])
        self.assertIn(data["dispatch_decisions"][0]["decision"], ["ready", "ask"])
        start.assert_not_called()

    def test_research_project_detail_rejects_superseded_and_terminal_target_actions(self):
        from agent_console import server
        from agent_console.research import (
            ResearchAction,
            ResearchProject,
            ResearchShard,
            load_project_actions,
            save_project_action,
            save_research_project,
            save_research_shards,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-actions", "title": "Actions", "objective": "Test"})
            save_research_project(
                ResearchProject(id="action-project", title="Actions", active_run_id="rt-actions"),
                state_path,
            )
            save_research_shards(
                "rt-actions",
                [
                    ResearchShard(
                        id="shard-a",
                        run_id="rt-actions",
                        title="A",
                        phase="analysis",
                        status="collected",
                        artifact_status="collected",
                    )
                ],
                state_path,
            )
            save_project_action(
                ResearchAction(
                    id="schedule-old",
                    project_id="action-project",
                    run_id="rt-actions",
                    action="schedule",
                    title="Old schedule",
                    status="pending",
                    created_at="2026-07-14T01:00:00Z",
                ),
                state_path,
            )
            save_project_action(
                ResearchAction(
                    id="collect-old",
                    project_id="action-project",
                    run_id="rt-actions",
                    action="collect_artifacts",
                    title="Old collect",
                    status="pending",
                    shard_id="shard-a",
                    created_at="2026-07-14T01:00:01Z",
                ),
                state_path,
            )
            save_project_action(
                ResearchAction(
                    id="schedule-new",
                    project_id="action-project",
                    run_id="rt-actions",
                    action="schedule",
                    title="New schedule",
                    status="completed",
                    shard_id="shard-a",
                    created_at="2026-07-14T01:01:00Z",
                ),
                state_path,
            )

            response = client.get("/api/research/projects/action-project")
            stored = {action.id: action for action in load_project_actions("action-project", state_path)}

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["pending_actions"], [])
        self.assertEqual(stored["schedule-old"].status, "rejected")
        self.assertIn("superseded", stored["schedule-old"].error)
        self.assertEqual(stored["collect-old"].status, "rejected")
        self.assertIn("already collected", stored["collect-old"].error)

    def test_research_project_detail_keeps_pending_schedule_for_an_independent_shard(self):
        from agent_console import server
        from agent_console.research import (
            ResearchAction,
            ResearchProject,
            ResearchShard,
            save_project_action,
            save_research_project,
            save_research_shards,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-actions", "title": "Actions", "objective": "Test"})
            save_research_project(
                ResearchProject(id="action-project", title="Actions", active_run_id="rt-actions"),
                state_path,
            )
            save_research_shards(
                "rt-actions",
                [
                    ResearchShard(id="shard-a", run_id="rt-actions", title="A", phase="analysis", status="draft"),
                    ResearchShard(id="shard-b", run_id="rt-actions", title="B", phase="analysis", status="draft"),
                ],
                state_path,
            )
            save_project_action(
                ResearchAction(
                    id="schedule-a",
                    project_id="action-project",
                    run_id="rt-actions",
                    action="schedule",
                    title="Schedule A",
                    status="pending",
                    shard_id="shard-a",
                    created_at="2026-07-14T01:00:00Z",
                ),
                state_path,
            )
            save_project_action(
                ResearchAction(
                    id="schedule-b",
                    project_id="action-project",
                    run_id="rt-actions",
                    action="schedule",
                    title="Schedule B",
                    status="completed",
                    shard_id="shard-b",
                    created_at="2026-07-14T01:01:00Z",
                ),
                state_path,
            )

            response = client.get("/api/research/projects/action-project")

        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["id"] for row in response.json()["pending_actions"]], ["schedule-a"])

    def test_research_project_detail_rejects_gate_action_created_from_read_only_status_query(self):
        from agent_console import server
        from agent_console.research import (
            ProjectEvent,
            ResearchAction,
            ResearchProject,
            append_project_event,
            load_project_actions,
            save_project_action,
            save_research_project,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-status", "title": "Status", "objective": "Test"})
            save_research_project(
                ResearchProject(id="status-project", title="Status", active_run_id="rt-status"),
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-status-query",
                    project_id="status-project",
                    run_id="rt-status",
                    type="user_message",
                    source="chat",
                    payload={"message": "看一下我们目前实验推进方向和进度"},
                ),
                state_path,
            )
            save_project_action(
                ResearchAction(
                    id="analyze-from-status-query",
                    project_id="status-project",
                    run_id="rt-status",
                    action="analyze_results",
                    title="Analyze results",
                    status="pending",
                    source_event_id="evt-status-query",
                    payload={"source": "gate_router"},
                ),
                state_path,
            )

            response = client.get("/api/research/projects/status-project")
            stored = {action.id: action for action in load_project_actions("status-project", state_path)}

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["pending_actions"], [])
        self.assertEqual(stored["analyze-from-status-query"].status, "rejected")
        self.assertIn("read-only status query", stored["analyze-from-status-query"].error)

    def test_research_project_confirm_monitor_action_records_server_snapshot(self):
        from agent_console import server
        from agent_console.research import load_project_events

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="running",
                    confidence="high",
                    screen_session="1234.codex",
                    cwd="/srv/repro",
                )
            ],
            screen_sessions=[{"screen_session": "1234.codex", "name": "codex", "cwd": "/srv/repro"}],
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )
            chat = client.post(
                "/api/research/projects/chat",
                json={
                    "project_id": "confirm-monitor",
                    "message": "Monitor running jobs.",
                    "orchestration_mode": "suggest_next",
                },
            )
            pending_action = chat.json()["pending_actions"][0]

            with (
                patch.object(server, "collect_ssh_snapshot", return_value=snapshot) as collect,
                patch.object(server, "start_ssh_screen_session") as start,
            ):
                confirmed = client.post(
                    "/api/research/projects/confirm-monitor/actions/confirm",
                    json={"action_id": pending_action["id"]},
                )
            events = load_project_events("confirm-monitor", state_path)

        data = confirmed.json()
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(data["action_results"][0]["action"], "monitor")
        self.assertEqual(data["action_results"][0]["status"], "completed")
        self.assertEqual(data["action_results"][0]["servers"], 1)
        self.assertEqual(data["action_results"][0]["sessions"], 1)
        self.assertEqual(data["action_results"][0]["running"], 1)
        self.assertEqual(data["actions"][0]["status"], "completed")
        self.assertTrue(any(event.type == "monitor_snapshot" for event in events))
        self.assertTrue(any(event["type"] == "monitor_snapshot" for event in data["memory"]["recent_events"]))
        collect.assert_called_once_with("gpu-a", "GPU A", "alice@gpu-a", password=None, timeout_seconds=15)
        start.assert_not_called()

    def test_research_project_chat_auto_safe_runs_monitor_without_dispatch(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="waiting",
                    confidence="high",
                    screen_session="1234.codex",
                )
            ],
            screen_sessions=[{"screen_session": "1234.codex", "name": "codex"}],
        )

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )

            with (
                patch.object(server, "collect_ssh_snapshot", return_value=snapshot) as collect,
                patch.object(server, "start_ssh_screen_session") as start,
            ):
                response = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "auto-monitor",
                        "message": "Monitor running jobs.",
                        "orchestration_mode": "auto_safe",
                    },
                )

        data = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(data["action_results"][0]["action"], "monitor")
        self.assertEqual(data["action_results"][0]["status"], "completed")
        self.assertEqual(data["action_results"][0]["waiting"], 1)
        self.assertEqual(data["actions"][0]["status"], "completed")
        self.assertEqual(data["pending_actions"], [])
        collect.assert_called_once()
        start.assert_not_called()

    def test_research_project_confirm_monitor_action_reconciles_completed_shard(self):
        from agent_console import server
        from agent_console.research import (
            ResearchProject,
            ResearchShard,
            load_project_events,
            load_research_shards,
            save_research_project,
            save_research_shards,
        )

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="completed",
                    confidence="high",
                    screen_session="1234.codex",
                    cwd="/srv/repro",
                    last_event="assistant_response",
                    last_response="Finished experiment sweep.",
                )
            ],
            screen_sessions=[{"screen_session": "1234.codex", "name": "codex", "cwd": "/srv/repro"}],
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )
            client.post("/api/research/runs", json={"id": "rt-monitor", "title": "Monitor", "objective": "Watch jobs"})
            save_research_project(ResearchProject(id="monitor-project", title="Monitor", active_run_id="rt-monitor"), state_path)
            save_research_shards(
                "rt-monitor",
                [
                    ResearchShard(
                        id="shard-exp",
                        run_id="rt-monitor",
                        title="Experiment",
                        phase="experiment_bridge",
                        status="running",
                        server_id="gpu-a",
                        screen_session="1234.codex",
                        remote_cwd="/srv/repro",
                    )
                ],
                state_path,
            )
            chat = client.post(
                "/api/research/projects/chat",
                json={
                    "project_id": "monitor-project",
                    "message": "Monitor running jobs.",
                    "orchestration_mode": "suggest_next",
                },
            )
            pending_action = chat.json()["pending_actions"][0]

            with (
                patch.object(server, "collect_ssh_snapshot", return_value=snapshot),
                patch.object(server, "collect_ssh_artifacts") as collect_artifacts,
                patch.object(server, "start_ssh_screen_session") as start,
            ):
                confirmed = client.post(
                    "/api/research/projects/monitor-project/actions/confirm",
                    json={"action_id": pending_action["id"]},
                )
            shards = load_research_shards("rt-monitor", state_path)
            events = load_project_events("monitor-project", state_path)

        data = confirmed.json()
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(shards[0].status, "completed")
        self.assertEqual(data["action_results"][0]["completed_shards"], 1)
        self.assertEqual(data["action_results"][0]["failed_shards"], 0)
        actions = {action["action"]: action for action in data["next_actions"]}
        self.assertIn("collect_artifacts", actions)
        self.assertEqual(actions["collect_artifacts"]["shard_id"], "shard-exp")
        self.assertTrue(any(event.type == "shard_completed" and event.subject_id == "shard-exp" for event in events))
        collect_artifacts.assert_not_called()
        start.assert_not_called()

    def test_research_monitor_uses_worker_lifecycle_after_screen_disappears(self):
        from agent_console import server
        from agent_console.research import (
            ResearchProject,
            ResearchShard,
            load_research_shards,
            save_research_project,
            save_research_shards,
        )

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[],
            screen_sessions=[],
        )
        lifecycle = {
            "status": "completed",
            "started_at": "2026-07-14T01:00:00Z",
            "ended_at": "2026-07-14T01:12:00Z",
            "exit_code": 0,
            "error": None,
            "final_message": "Experiment completed and reports were written.",
        }

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )
            client.post("/api/research/runs", json={"id": "rt-monitor", "title": "Monitor", "objective": "Watch jobs"})
            project = save_research_project(
                ResearchProject(id="monitor-project", title="Monitor", active_run_id="rt-monitor"),
                state_path,
            )
            save_research_shards(
                "rt-monitor",
                [
                    ResearchShard(
                        id="shard-exp",
                        run_id="rt-monitor",
                        title="Experiment",
                        phase="experiment_bridge",
                        status="running",
                        server_id="gpu-a",
                        screen_session="rt-worker",
                        remote_cwd="/srv/repro",
                        worker_lifecycle_path="/srv/repro/.clideck/lifecycle/rt-worker.json",
                    )
                ],
                state_path,
            )

            with patch.object(server, "read_ssh_worker_lifecycle", return_value=(lifecycle, None)) as read_lifecycle:
                result = server._reconcile_research_shards_from_monitor(app, project, [snapshot.to_dict()])
            stored = load_research_shards("rt-monitor", state_path)[0]

        self.assertEqual(result["completed_shards"], 1)
        self.assertEqual(stored.status, "completed")
        self.assertIsNone(stored.last_error)
        read_lifecycle.assert_called_once_with(
            "alice@gpu-a",
            "/srv/repro/.clideck/lifecycle/rt-worker.json",
            password=None,
            timeout_seconds=15,
        )

    def test_research_project_confirm_monitor_action_reconciles_failed_shard(self):
        from agent_console import server
        from agent_console.research import (
            ResearchProject,
            ResearchShard,
            load_project_events,
            load_research_shards,
            save_research_project,
            save_research_shards,
        )

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="failed",
                    confidence="high",
                    screen_session="1234.codex",
                    cwd="/srv/repro",
                    last_event="error",
                    last_response="Training failed with CUDA OOM.",
                )
            ],
            screen_sessions=[{"screen_session": "1234.codex", "name": "codex", "cwd": "/srv/repro"}],
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )
            client.post("/api/research/runs", json={"id": "rt-monitor", "title": "Monitor", "objective": "Watch jobs"})
            save_research_project(ResearchProject(id="monitor-project", title="Monitor", active_run_id="rt-monitor"), state_path)
            save_research_shards(
                "rt-monitor",
                [
                    ResearchShard(
                        id="shard-exp",
                        run_id="rt-monitor",
                        title="Experiment",
                        phase="experiment_bridge",
                        status="running",
                        server_id="gpu-a",
                        screen_session="1234.codex",
                        remote_cwd="/srv/repro",
                    )
                ],
                state_path,
            )
            chat = client.post(
                "/api/research/projects/chat",
                json={
                    "project_id": "monitor-project",
                    "message": "Monitor running jobs.",
                    "orchestration_mode": "suggest_next",
                },
            )
            pending_action = chat.json()["pending_actions"][0]

            with (
                patch.object(server, "collect_ssh_snapshot", return_value=snapshot),
                patch.object(server, "collect_ssh_artifacts") as collect_artifacts,
                patch.object(server, "start_ssh_screen_session") as start,
            ):
                confirmed = client.post(
                    "/api/research/projects/monitor-project/actions/confirm",
                    json={"action_id": pending_action["id"]},
                )
            shards = load_research_shards("rt-monitor", state_path)
            events = load_project_events("monitor-project", state_path)

        data = confirmed.json()
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(shards[0].status, "failed")
        self.assertEqual(shards[0].last_error, "Training failed with CUDA OOM.")
        self.assertEqual(data["action_results"][0]["completed_shards"], 0)
        self.assertEqual(data["action_results"][0]["failed_shards"], 1)
        actions = {action["action"]: action for action in data["next_actions"]}
        self.assertIn("collect_artifacts", actions)
        self.assertEqual(actions["collect_artifacts"]["shard_id"], "shard-exp")
        self.assertTrue(any(event.type == "shard_failed" and event.subject_id == "shard-exp" for event in events))
        collect_artifacts.assert_not_called()
        start.assert_not_called()

    def test_research_project_confirm_monitor_action_ignores_non_active_matching_shard(self):
        from agent_console import server
        from agent_console.research import (
            ResearchProject,
            ResearchShard,
            load_project_events,
            load_research_shards,
            save_research_project,
            save_research_shards,
        )

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="completed",
                    confidence="high",
                    screen_session="1234.codex",
                )
            ],
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )
            client.post("/api/research/runs", json={"id": "rt-monitor", "title": "Monitor", "objective": "Watch jobs"})
            save_research_project(ResearchProject(id="monitor-project", title="Monitor", active_run_id="rt-monitor"), state_path)
            save_research_shards(
                "rt-monitor",
                [
                    ResearchShard(
                        id="shard-exp",
                        run_id="rt-monitor",
                        title="Experiment",
                        phase="experiment_bridge",
                        status="ready",
                        server_id="gpu-a",
                        screen_session="1234.codex",
                        remote_cwd="/srv/repro",
                    )
                ],
                state_path,
            )
            chat = client.post(
                "/api/research/projects/chat",
                json={
                    "project_id": "monitor-project",
                    "message": "Monitor running jobs.",
                    "orchestration_mode": "suggest_next",
                },
            )
            pending_action = chat.json()["pending_actions"][0]

            with patch.object(server, "collect_ssh_snapshot", return_value=snapshot):
                confirmed = client.post(
                    "/api/research/projects/monitor-project/actions/confirm",
                    json={"action_id": pending_action["id"]},
                )
            shards = load_research_shards("rt-monitor", state_path)
            events = load_project_events("monitor-project", state_path)

        data = confirmed.json()
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(shards[0].status, "ready")
        self.assertEqual(data["action_results"][0]["reconciled_shards"], 0)
        self.assertFalse(any(action["action"] == "collect_artifacts" for action in data["next_actions"]))
        self.assertFalse(any(event.type == "shard_completed" for event in events))

    def test_research_project_monitor_endpoint_reconciles_without_collecting(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchShard, load_research_shards, save_research_project, save_research_shards

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="completed",
                    confidence="high",
                    screen_session="1234.codex",
                    cwd="/srv/repro",
                    last_response="Finished experiment sweep.",
                )
            ],
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )
            client.post("/api/research/runs", json={"id": "rt-monitor", "title": "Monitor", "objective": "Watch jobs"})
            save_research_project(ResearchProject(id="monitor-project", title="Monitor", active_run_id="rt-monitor"), state_path)
            save_research_shards(
                "rt-monitor",
                [
                    ResearchShard(
                        id="shard-exp",
                        run_id="rt-monitor",
                        title="Experiment",
                        phase="experiment_bridge",
                        status="running",
                        server_id="gpu-a",
                        screen_session="1234.codex",
                        remote_cwd="/srv/repro",
                    )
                ],
                state_path,
            )

            with (
                patch.object(server, "collect_ssh_snapshot", return_value=snapshot) as collect,
                patch.object(server, "collect_ssh_artifacts") as collect_artifacts,
                patch.object(server, "start_ssh_screen_session") as start,
            ):
                response = client.post("/api/research/projects/monitor-project/monitor")
            shards = load_research_shards("rt-monitor", state_path)

        data = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(shards[0].status, "completed")
        self.assertEqual(data["action_results"][0]["action"], "monitor")
        self.assertEqual(data["action_results"][0]["completed_shards"], 1)
        self.assertEqual(data["memory"]["summary"]["pending_artifact_collections"], 1)
        actions = {action["action"]: action for action in data["next_actions"]}
        self.assertEqual(actions["collect_artifacts"]["shard_id"], "shard-exp")
        collect.assert_called_once_with("gpu-a", "GPU A", "alice@gpu-a", password=None, timeout_seconds=15)
        collect_artifacts.assert_not_called()
        start.assert_not_called()

    def test_research_project_confirm_collect_action_collects_finished_shards_only(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchShard, save_research_project, save_research_shards

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )
            client.post("/api/research/runs", json={"id": "rt-collect", "title": "Collect", "objective": "Collect results"})
            save_research_project(ResearchProject(id="collect-project", title="Collect", active_run_id="rt-collect"), state_path)
            save_research_shards(
                "rt-collect",
                [
                    ResearchShard(
                        id="shard-done",
                        run_id="rt-collect",
                        title="Done",
                        phase="experiment_bridge",
                        status="completed",
                        server_id="gpu-a",
                        remote_cwd="/srv/repro",
                    ),
                    ResearchShard(
                        id="shard-running",
                        run_id="rt-collect",
                        title="Running",
                        phase="experiment_bridge",
                        status="running",
                        server_id="gpu-a",
                        remote_cwd="/srv/repro",
                    ),
                ],
                state_path,
            )
            chat = client.post(
                "/api/research/projects/chat",
                json={
                    "project_id": "collect-project",
                    "message": "Collect results.",
                    "orchestration_mode": "suggest_next",
                },
            )
            pending_action = chat.json()["pending_actions"][0]

            with patch.object(
                server,
                "collect_ssh_artifacts",
                return_value=([{"path": "results/metrics.json", "size": 2, "content": "{}"}], [], None),
            ) as collect:
                confirmed = client.post(
                    "/api/research/projects/collect-project/actions/confirm",
                    json={"action_id": pending_action["id"]},
                )

        data = confirmed.json()
        self.assertEqual(confirmed.status_code, 200)
        shards = {row["id"]: row for row in data["shards"]}
        self.assertEqual(data["action_results"][0]["action"], "collect_artifacts")
        self.assertEqual(data["action_results"][0]["status"], "completed")
        self.assertEqual(data["action_results"][0]["collected"], 1)
        self.assertEqual(data["action_results"][0]["attempted"], 1)
        self.assertEqual(data["actions"][0]["status"], "completed")
        self.assertEqual(shards["shard-done"]["artifact_status"], "collected")
        self.assertEqual(shards["shard-running"]["artifact_status"], "not_collected")
        self.assertTrue(any(event["type"] == "artifact_collected" for event in data["events"]))
        collect.assert_called_once()

    def test_research_loop_status_links_chat_pending_action_confirmation(self):
        from agent_console import server
        from agent_console.research import CodeSnapshot, LocalWorkspace, ResearchProject, ResearchShard, ServerReadiness
        from agent_console.research import save_code_snapshot, save_local_workspace, save_research_project, save_research_shards, save_server_readiness

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )
            client.post("/api/research/runs", json={"id": "rt-loop", "title": "Loop", "objective": "Close the loop"})
            save_research_project(
                ResearchProject(
                    id="loop-project",
                    title="Loop",
                    active_run_id="rt-loop",
                    local_workspace_id="ws-loop",
                    active_code_snapshot_id="snap-loop",
                ),
                state_path,
            )
            save_local_workspace(
                LocalWorkspace(
                    id="ws-loop",
                    project_id="loop-project",
                    local_root="D:/repo",
                    git_remote="https://example/repo.git",
                    git_commit="abc123",
                ),
                state_path,
            )
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-loop",
                    project_id="loop-project",
                    workspace_id="ws-loop",
                    git_remote="https://example/repo.git",
                    branch="main",
                    commit="abc123",
                ),
                state_path,
            )
            save_server_readiness(
                ServerReadiness(project_id="loop-project", server_id="gpu-a", remote_workspace="/srv/repro", status="ready"),
                state_path,
            )
            save_research_shards(
                "rt-loop",
                [
                    ResearchShard(
                        id="shard-done",
                        run_id="rt-loop",
                        title="Done",
                        phase="experiment_bridge",
                        status="completed",
                        server_id="gpu-a",
                        remote_cwd="/srv/repro",
                    ),
                ],
                state_path,
            )
            chat = client.post(
                "/api/research/projects/chat",
                json={
                    "project_id": "loop-project",
                    "message": "Collect results.",
                    "orchestration_mode": "suggest_next",
                },
            )

        data = chat.json()
        self.assertEqual(chat.status_code, 200)
        pending_action = data["pending_actions"][0]
        loop_action = data["memory"]["loop_status"]["recommended_actions"][0]
        self.assertEqual(loop_action["action"], "collect_artifacts")
        self.assertEqual(loop_action["confirm_action_id"], pending_action["id"])
        self.assertTrue(loop_action["confirmable"])

    def test_research_project_confirm_collect_action_suggests_analysis_when_results_are_ready(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchShard
        from agent_console.research import save_research_project, save_research_shards

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )
            client.post("/api/research/runs", json={"id": "rt-collect-ready", "title": "Collect Ready", "objective": "Collect results"})
            save_research_project(ResearchProject(id="collect-ready", title="Collect Ready", active_run_id="rt-collect-ready"), state_path)
            save_research_shards(
                "rt-collect-ready",
                [
                    ResearchShard(
                        id="shard-done",
                        run_id="rt-collect-ready",
                        title="Done",
                        phase="experiment_bridge",
                        status="completed",
                        server_id="gpu-a",
                        remote_cwd="/srv/repro",
                    ),
                ],
                state_path,
            )
            chat = client.post(
                "/api/research/projects/chat",
                json={
                    "project_id": "collect-ready",
                    "message": "Collect results.",
                    "orchestration_mode": "suggest_next",
                },
            )
            pending_action = chat.json()["pending_actions"][0]

            with patch.object(
                server,
                "collect_ssh_artifacts",
                return_value=([{"path": "results/metrics.json", "size": 2, "content": "{}"}], [], None),
            ):
                confirmed = client.post(
                    "/api/research/projects/collect-ready/actions/confirm",
                    json={"action_id": pending_action["id"]},
                )

        data = confirmed.json()
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(data["action_results"][0]["collected"], 1)
        self.assertEqual(data["next_actions"][0]["action"], "analyze_results")
        self.assertEqual(data["next_actions"][0]["shard_id"], "shard-done")
        self.assertIn("collected artifacts", data["next_actions"][0]["reason"])

    def test_research_project_confirm_analyze_results_records_analysis_memory(self):
        from agent_console import server
        from agent_console.research import ResearchAction, ResearchProject, ResearchShard
        from agent_console.research import save_project_action, save_research_project, save_research_shards, write_collected_artifacts

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )
            client.post("/api/research/runs", json={"id": "rt-analysis", "title": "Analysis", "objective": "Analyze collected results"})
            save_research_project(ResearchProject(id="analysis-project", title="Analysis", active_run_id="rt-analysis"), state_path)
            save_research_shards(
                "rt-analysis",
                [
                    ResearchShard(
                        id="shard-done",
                        run_id="rt-analysis",
                        title="Done",
                        phase="experiment_bridge",
                        status="collected",
                        server_id="gpu-a",
                        remote_cwd="/srv/repro",
                        artifact_status="collected",
                    ),
                ],
                state_path,
            )
            write_collected_artifacts(
                "rt-analysis",
                "shard-done",
                [
                    {"path": "results/metrics.json", "size": 30, "content": '{"accuracy": 0.91, "loss": 0.2}'},
                    {"path": "EXPERIMENT_LOG.md", "size": 44, "content": "baseline finished; needs ablation next"},
                ],
                [],
                runs_dir,
            )
            action = save_project_action(
                ResearchAction(
                    id="analyze-shard-done",
                    project_id="analysis-project",
                    run_id="rt-analysis",
                    action="analyze_results",
                    title="Analyze collected results",
                    status="pending",
                    shard_id="shard-done",
                    server_id="gpu-a",
                    requires_confirmation=True,
                ),
                state_path,
            )

            confirmed = client.post(
                "/api/research/projects/analysis-project/actions/confirm",
                json={"action_id": action.id},
            )

        data = confirmed.json()
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(data["action_results"][0]["action"], "analyze_results")
        self.assertEqual(data["action_results"][0]["status"], "completed")
        self.assertEqual(data["action_results"][0]["analyzed_shards"], 1)
        self.assertIn("results/metrics.json", data["action_results"][0]["artifact_paths"])
        self.assertTrue(any(event["type"] == "analysis_created" for event in data["events"]))
        self.assertEqual(data["memory"]["analysis_memory"][0]["shard_id"], "shard-done")
        self.assertIn("accuracy", data["memory"]["analysis_memory"][0]["summary"])

    def test_research_project_confirm_plan_followups_creates_next_round_shards(self):
        from agent_console import server
        from agent_console.research import (
            ProjectEvent,
            ResearchAction,
            ResearchProject,
            ResearchShard,
            append_project_event,
            load_plan_patches,
            save_project_action,
            save_research_project,
            save_research_shards,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )
            client.post("/api/research/runs", json={"id": "rt-followup", "title": "Followup", "objective": "Improve baseline"})
            project = save_research_project(ResearchProject(id="followup-project", title="Followup", active_run_id="rt-followup"), state_path)
            save_research_shards(
                "rt-followup",
                [
                    ResearchShard(
                        id="shard-done",
                        run_id="rt-followup",
                        title="Done baseline",
                        phase="experiment_bridge",
                        status="collected",
                        server_id="gpu-a",
                        remote_cwd="/srv/repro",
                        artifact_status="collected",
                    ),
                ],
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-analysis",
                    project_id=project.id,
                    run_id="rt-followup",
                    type="analysis_created",
                    source="analyzer",
                    subject_id="shard-done",
                    payload={
                        "summary": "Baseline reached 0.91 accuracy; needs ablation next.",
                        "artifact_paths": ["results/metrics.json", "EXPERIMENT_LOG.md"],
                    },
                ),
                state_path,
            )
            action = save_project_action(
                ResearchAction(
                    id="plan-followups",
                    project_id=project.id,
                    run_id="rt-followup",
                    action="plan_followups",
                    title="Plan follow-up experiments",
                    status="pending",
                    shard_id="shard-done",
                    requires_confirmation=True,
                ),
                state_path,
            )

            with patch.object(server, "start_ssh_screen_session") as start:
                confirmed = client.post(
                    "/api/research/projects/followup-project/actions/confirm",
                    json={"action_id": action.id},
                )
            patches = load_plan_patches(project.id, state_path)

        data = confirmed.json()
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(data["action_results"][0]["action"], "plan_followups")
        self.assertEqual(data["action_results"][0]["status"], "completed")
        self.assertGreaterEqual(data["action_results"][0]["created_shards"], 1)
        shard_ids = {row["id"] for row in data["shards"]}
        self.assertIn("followup-shard-done-ablation", shard_ids)
        preview_by_shard = {row["shard_id"]: row for row in data["action_results"][0]["resource_preview"]}
        self.assertIn("followup-shard-done-ablation", preview_by_shard)
        self.assertTrue(
            preview_by_shard["followup-shard-done-ablation"]["blocking_reasons"]
            or preview_by_shard["followup-shard-done-ablation"]["reasons"]
        )
        next_action_names = {row["action"] for row in data["next_actions"]}
        self.assertTrue(next_action_names.intersection({"probe_resources", "prepare_server", "review_dispatch"}))
        self.assertEqual(patches[-1].source_event_id, "evt-analysis")
        start.assert_not_called()

    def test_research_project_confirm_plan_followups_uses_negative_iteration_policy(self):
        from agent_console import server
        from agent_console.research import (
            ProjectEvent,
            ResearchAction,
            ResearchProject,
            ResearchShard,
            append_project_event,
            save_project_action,
            save_research_project,
            save_research_shards,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-negative", "title": "Negative", "objective": "Improve baseline"})
            project = save_research_project(ResearchProject(id="negative-followup", title="Negative", active_run_id="rt-negative"), state_path)
            save_research_shards(
                "rt-negative",
                [
                    ResearchShard(
                        id="shard-negative",
                        run_id="rt-negative",
                        title="Negative pilot",
                        phase="experiment_bridge",
                        status="collected",
                        artifact_status="collected",
                    ),
                ],
                state_path,
            )
            append_project_event(
                ProjectEvent(
                    id="evt-negative-analysis",
                    project_id=project.id,
                    run_id="rt-negative",
                    type="analysis_created",
                    source="analyzer",
                    subject_id="shard-negative",
                    payload={
                        "summary": "Collected metrics show no improvement over baseline.",
                        "result_to_claim": {
                            "verdict": "negative",
                            "claim_supported": "no",
                            "failure_mode": "method_signal",
                        },
                        "iteration_policy": {
                            "next_step": "repair_or_sweep",
                            "recommended_shards": ["sanity_check", "repair_sweep"],
                        },
                    },
                ),
                state_path,
            )
            action = save_project_action(
                ResearchAction(
                    id="plan-negative-followups",
                    project_id=project.id,
                    run_id="rt-negative",
                    action="plan_followups",
                    title="Plan negative follow-up",
                    status="pending",
                    shard_id="shard-negative",
                    requires_confirmation=True,
                ),
                state_path,
            )

            with patch.object(server, "start_ssh_screen_session") as start:
                confirmed = client.post(
                    "/api/research/projects/negative-followup/actions/confirm",
                    json={"action_id": action.id},
                )

        data = confirmed.json()
        self.assertEqual(confirmed.status_code, 200)
        shard_ids = {row["id"] for row in data["shards"]}
        self.assertIn("followup-shard-negative-sanity", shard_ids)
        self.assertIn("followup-shard-negative-repair-sweep", shard_ids)
        self.assertNotIn("followup-shard-negative-ablation", shard_ids)
        repair = next(row for row in data["shards"] if row["id"] == "followup-shard-negative-repair-sweep")
        self.assertIn("repair", repair["prompt"].lower())
        self.assertIn("result-to-claim", repair["prompt"])
        start.assert_not_called()

    def test_research_project_confirm_collect_action_can_target_one_shard(self):
        from agent_console import server
        from agent_console.research import ResearchAction, ResearchProject, ResearchShard
        from agent_console.research import save_project_action, save_research_project, save_research_shards

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )
            client.post("/api/research/runs", json={"id": "rt-collect-one", "title": "Collect One", "objective": "Collect one"})
            save_research_project(ResearchProject(id="collect-one", title="Collect One", active_run_id="rt-collect-one"), state_path)
            save_research_shards(
                "rt-collect-one",
                [
                    ResearchShard(
                        id="shard-a",
                        run_id="rt-collect-one",
                        title="A",
                        phase="experiment_bridge",
                        status="completed",
                        server_id="gpu-a",
                        remote_cwd="/srv/repro/a",
                    ),
                    ResearchShard(
                        id="shard-b",
                        run_id="rt-collect-one",
                        title="B",
                        phase="experiment_bridge",
                        status="completed",
                        server_id="gpu-a",
                        remote_cwd="/srv/repro/b",
                    ),
                ],
                state_path,
            )
            action = save_project_action(
                ResearchAction(
                    id="collect-shard-b",
                    project_id="collect-one",
                    run_id="rt-collect-one",
                    action="collect_artifacts",
                    title="Collect shard B",
                    status="pending",
                    shard_id="shard-b",
                    server_id="gpu-a",
                    requires_confirmation=True,
                ),
                state_path,
            )

            with patch.object(
                server,
                "collect_ssh_artifacts",
                return_value=([{"path": "results/metrics.json", "size": 2, "content": "{}"}], [], None),
            ) as collect:
                confirmed = client.post(
                    "/api/research/projects/collect-one/actions/confirm",
                    json={"action_id": action.id},
                )

        data = confirmed.json()
        self.assertEqual(confirmed.status_code, 200)
        shards = {row["id"]: row for row in data["shards"]}
        self.assertEqual(data["action_results"][0]["collected"], 1)
        self.assertEqual(data["action_results"][0]["results"][0]["shard_id"], "shard-b")
        self.assertEqual(shards["shard-a"]["artifact_status"], "not_collected")
        self.assertEqual(shards["shard-b"]["artifact_status"], "collected")
        collect.assert_called_once()

    def test_research_project_chat_appends_to_existing_run(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-existing", "title": "Existing", "objective": "Explore"})
            first = client.post(
                "/api/research/projects/chat",
                json={"project_id": "current", "run_id": "rt-existing", "message": "Add a systems direction."},
            )
            second = client.post(
                "/api/research/projects/chat",
                json={"project_id": "current", "run_id": "rt-existing", "message": "Also consider algorithm compression."},
            )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["run"]["id"], "rt-existing")
        self.assertEqual([row["role"] for row in second.json()["messages"]], ["user", "assistant", "user", "assistant"])
        self.assertIn("algorithm compression", second.json()["messages"][2]["text"])

    def test_research_project_chat_records_loop_engine_gate_action(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchShard, save_research_project, save_research_shards

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/servers", json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"})
            client.post("/api/research/runs", json={"id": "rt-loop", "title": "Loop", "objective": "Iterate from results"})
            save_research_project(ResearchProject(id="loop-project", title="Loop", active_run_id="rt-loop"), state_path)
            local_root = Path(tmp) / "repo"
            local_root.mkdir()
            self.make_git_repo(local_root)
            client.post("/api/research/projects/loop-project/workspace", json={"local_root": str(local_root)})
            client.post("/api/research/projects/loop-project/workspace/inspect", json={})
            client.post("/api/research/projects/loop-project/code-snapshots", json={"sync_policy": "git_only"})
            save_research_shards(
                "rt-loop",
                [
                    ResearchShard(
                        id="shard-results",
                        run_id="rt-loop",
                        title="Collected baseline results",
                        phase="experiment_bridge",
                        status="collected",
                        server_id="gpu-a",
                        artifact_status="collected",
                    )
                ],
                state_path,
            )

            response = client.post(
                "/api/research/projects/chat",
                json={"project_id": "loop-project", "message": "继续推进"},
            )

        data = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(data["memory"]["aris_workflow"]["gate"], "create_analysis")
        self.assertEqual(data["memory"]["loop_engine"]["gate"], "create_analysis")
        self.assertEqual(data["memory"]["loop_engine"]["standard_actions"][0]["action"], "analyze_results")
        pending_by_action = {row["action"]: row for row in data["pending_actions"]}
        self.assertIn("analyze_results", pending_by_action)
        self.assertEqual(pending_by_action["analyze_results"]["payload"]["source"], "gate_router")

    def test_research_project_chat_progress_summary_does_not_materialize_gate_or_monitor_actions(self):
        from agent_console import server
        from agent_console.research import ResearchProject, ResearchShard, save_research_project, save_research_shards

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/servers", json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"})
            client.post("/api/research/runs", json={"id": "rt-status", "title": "Status", "objective": "Iterate from results"})
            save_research_project(
                ResearchProject(
                    id="status-project",
                    title="Status",
                    active_run_id="rt-status",
                    orchestration_mode="auto_safe",
                ),
                state_path,
            )
            local_root = Path(tmp) / "repo"
            local_root.mkdir()
            self.make_git_repo(local_root)
            client.post("/api/research/projects/status-project/workspace", json={"local_root": str(local_root)})
            client.post("/api/research/projects/status-project/workspace/inspect", json={})
            client.post("/api/research/projects/status-project/code-snapshots", json={"sync_policy": "git_only"})
            save_research_shards(
                "rt-status",
                [
                    ResearchShard(
                        id="shard-results",
                        run_id="rt-status",
                        title="Collected baseline results",
                        phase="experiment_bridge",
                        status="collected",
                        server_id="gpu-a",
                        artifact_status="collected",
                    )
                ],
                state_path,
            )

            with patch.object(server, "collect_ssh_snapshot") as monitor:
                response = client.post(
                    "/api/research/projects/chat",
                    json={"project_id": "status-project", "message": "看一下我们目前实验推进方向和进度"},
                )

        data = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(data["memory"]["aris_workflow"]["gate"], "create_analysis")
        self.assertEqual(data["memory"]["loop_engine"]["standard_actions"][0]["action"], "analyze_results")
        self.assertIn("analyze_results", {row["action"] for row in data["next_actions"]})
        self.assertFalse(any(row["status"] == "pending" for row in data["actions"]))
        monitor.assert_not_called()

    def test_research_project_chat_reuses_active_run_when_run_id_is_omitted(self):
        from agent_console import server
        from agent_console.research import load_research_runs

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-existing", "title": "Existing", "objective": "Explore"})
            first = client.post(
                "/api/research/projects/chat",
                json={"project_id": "current", "run_id": "rt-existing", "message": "Explore KV cache compression."},
            )
            second = client.post(
                "/api/research/projects/chat",
                json={"project_id": "current", "message": "Now branch into a smoke experiment plan."},
            )
            runs = load_research_runs(state_path)

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["run"]["id"], "rt-existing")
        self.assertEqual(second.json()["project"]["active_run_id"], "rt-existing")
        self.assertEqual([row["role"] for row in second.json()["messages"]], ["user", "assistant", "user", "assistant"])
        self.assertEqual(len(runs), 1)

    def test_research_project_workspace_endpoints_bind_and_inspect_local_root(self):
        from agent_console import server
        from agent_console.research import load_project_events

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            local_root = Path(tmp) / "repo"
            local_root.mkdir()
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)

            bound = client.post(
                "/api/research/projects/current/workspace",
                json={"local_root": str(local_root)},
            )
            inspected = client.post("/api/research/projects/current/workspace/inspect", json={})
            listed = client.get("/api/research/projects/current/workspace")
            events = load_project_events("current", state_path)

        self.assertEqual(bound.status_code, 200)
        self.assertEqual(bound.json()["project"]["local_workspace_id"], "ws-current")
        self.assertEqual(Path(bound.json()["workspace"]["local_root"]), local_root)
        self.assertEqual(events[0].type, "workspace_bound")
        self.assertEqual(events[0].payload, {"workspace_id": "ws-current"})
        self.assertEqual(inspected.status_code, 200)
        self.assertEqual(inspected.json()["workspace"]["id"], "ws-current")
        self.assertIn("inspection_error", inspected.json()["workspace"])
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["workspace"]["id"], "ws-current")
        self.assertEqual(listed.json()["code_snapshots"], [])

    def test_research_workspace_inspected_event_omits_local_inspection_error(self):
        from agent_console import server
        from agent_console.research import load_project_events

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            missing_root = Path(tmp) / "missing-repo"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)

            inspected = client.post(
                "/api/research/projects/current/workspace/inspect",
                json={"local_root": str(missing_root)},
            )
            events = load_project_events("current", state_path)

        self.assertEqual(inspected.status_code, 200)
        workspace = inspected.json()["workspace"]
        self.assertEqual(workspace["id"], "ws-current")
        self.assertIn("inspection_error", workspace)
        self.assertIn(str(missing_root), workspace["inspection_error"])

        inspected_events = [event for event in events if event.type == "workspace_inspected"]
        self.assertEqual(len(inspected_events), 1)
        event_payload = inspected_events[0].payload
        self.assertNotIn("inspection_error", event_payload)
        self.assertNotIn(str(missing_root), json.dumps(event_payload))

    def test_research_code_snapshot_endpoint_updates_project_and_chat_context(self):
        import subprocess
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            local_root = Path(tmp) / "repo"
            local_root.mkdir()
            subprocess.run(["git", "init"], cwd=local_root, check=True, capture_output=True, text=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=local_root, check=True)
            subprocess.run(["git", "config", "user.name", "Test User"], cwd=local_root, check=True)
            subprocess.run(
                ["git", "remote", "add", "origin", "https://github.com/example/my-repro.git"],
                cwd=local_root,
                check=True,
            )
            (local_root / "README.md").write_text("hello\n", encoding="utf-8")
            subprocess.run(["git", "add", "README.md"], cwd=local_root, check=True)
            subprocess.run(["git", "commit", "-m", "initial"], cwd=local_root, check=True, capture_output=True, text=True)

            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/projects/current/workspace", json={"local_root": str(local_root)})
            inspected = client.post("/api/research/projects/current/workspace/inspect", json={})
            snapshot = client.post(
                "/api/research/projects/current/code-snapshots",
                json={"sync_policy": "git_only"},
            )
            chat = client.post(
                "/api/research/projects/chat",
                json={
                    "project_id": "current",
                    "message": "Use this local reproduction project as the control workspace.",
                },
            )

        self.assertEqual(inspected.status_code, 200)
        self.assertEqual(snapshot.status_code, 200)
        self.assertEqual(snapshot.json()["code_snapshot"]["sync_policy"], "git_only")
        self.assertEqual(
            snapshot.json()["project"]["active_code_snapshot_id"],
            snapshot.json()["code_snapshot"]["id"],
        )
        self.assertEqual(chat.status_code, 200)
        self.assertEqual(chat.json()["workspace"]["id"], "ws-current")
        self.assertEqual(chat.json()["code_snapshot"]["id"], snapshot.json()["code_snapshot"]["id"])
        self.assertEqual(chat.json()["code_snapshot"]["git_remote"], "https://github.com/example/my-repro.git")

    def test_research_code_snapshot_endpoint_manages_non_git_workspace_without_data(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            local_root = Path(tmp) / "plain-project"
            (local_root / "src").mkdir(parents=True)
            (local_root / "src" / "main.py").write_text("print('managed')\n", encoding="utf-8")
            (local_root / "datasets").mkdir()
            (local_root / "datasets" / "large.json").write_text("not code\n", encoding="utf-8")
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            client = TestClient(app)

            client.post("/api/research/projects/plain/workspace", json={"local_root": str(local_root)})
            response = client.post("/api/research/projects/plain/code-snapshots", json={})
            data = response.json()
            snapshot = data["code_snapshot"]
            archive = runs_dir / Path(snapshot["archive_path"])
            manifest = runs_dir / Path(snapshot["manifest_path"])
            archive_exists = archive.exists()
            manifest_exists = manifest.exists()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(snapshot["source_kind"], "managed_archive")
        self.assertEqual(snapshot["sync_policy"], "managed_archive")
        self.assertIsNone(snapshot["git_remote"])
        self.assertTrue(archive_exists)
        self.assertTrue(manifest_exists)
        self.assertEqual(data["project"]["active_code_snapshot_id"], snapshot["id"])

    def test_research_dataset_plan_endpoints_crud_and_chat_context(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)

            created = client.post(
                "/api/research/projects/current/datasets",
                json={
                    "label": "main-data",
                    "source_type": "project_script",
                    "target_path": "/data/datasets/main-data",
                    "command": "bash scripts/download_data.sh /data/datasets/main-data",
                    "check_command": "test -f /data/datasets/main-data/READY",
                    "estimated_size_gb": 12.5,
                    "requires_secret": True,
                    "notes": "Server-side download.",
                },
            )
            listed = client.get("/api/research/projects/current/datasets")
            chat = client.post(
                "/api/research/projects/chat",
                json={"project_id": "current", "message": "Use the prepared dataset plan in the next smoke experiment."},
            )
            plan_id = created.json()["dataset_plan"]["id"]
            deleted = client.delete(f"/api/research/projects/current/datasets/{plan_id}")

        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.json()["dataset_plan"]["label"], "main-data")
        self.assertEqual(created.json()["project"]["dataset_plan_ids"], [plan_id])
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["dataset_plans"][0]["target_path"], "/data/datasets/main-data")
        self.assertEqual(chat.status_code, 200)
        self.assertEqual(chat.json()["dataset_plans"][0]["id"], plan_id)
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.json()["project"]["dataset_plan_ids"], [])
        self.assertEqual(deleted.json()["dataset_plans"], [])

    def test_research_dataset_plan_endpoint_rejects_windows_path(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            client = TestClient(app)

            response = client.post(
                "/api/research/projects/current/datasets",
                json={
                    "label": "bad",
                    "source_type": "existing_path",
                    "target_path": r"C:\Users\bihao\data",
                    "check_command": "test -d /data",
                },
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn("Linux absolute path", response.json()["detail"])

    def test_research_prepare_endpoint_creates_setup_shard_and_readiness_without_dispatch(self):
        from agent_console import server
        from agent_console.research import CodeSnapshot, LocalWorkspace, ResearchProject
        from agent_console.research import save_code_snapshot, save_local_workspace, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id="rt-current",
                    local_workspace_id="ws-current",
                    active_code_snapshot_id="snap-current-1",
                ),
                state_path,
            )
            save_local_workspace(
                LocalWorkspace(id="ws-current", project_id="current", local_root=r"C:\Users\bihao\Desktop\my-repro"),
                state_path,
            )
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-current-1",
                    project_id="current",
                    workspace_id="ws-current",
                    git_remote="https://github.com/example/repro.git",
                    branch="main",
                    commit="a" * 40,
                    sync_policy="git_only",
                ),
                state_path,
            )
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-current", "title": "Current", "objective": "Reproduce"})
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/home/alice/repro"},
            )
            dataset = client.post(
                "/api/research/projects/current/datasets",
                json={
                    "label": "main-data",
                    "source_type": "existing_path",
                    "target_path": "/data/main",
                    "check_command": "test -d /data/main",
                },
            )
            with patch.object(server, "start_ssh_screen_session") as start:
                prepared = client.post("/api/research/projects/current/servers/gpu-a/prepare", json={})
            readiness = client.get("/api/research/projects/current/readiness")

        self.assertEqual(dataset.status_code, 200)
        self.assertEqual(prepared.status_code, 200)
        self.assertEqual(prepared.json()["shard"]["phase"], "setup")
        self.assertEqual(prepared.json()["shard"]["server_id"], "gpu-a")
        self.assertIn("setup/status.json", prepared.json()["shard"]["prompt"])
        self.assertNotIn(r"C:\Users\bihao", prepared.json()["shard"]["prompt"])
        self.assertEqual(prepared.json()["readiness"]["status"], "preparing")
        self.assertEqual(readiness.status_code, 200)
        self.assertEqual(readiness.json()["readiness"][0]["server_id"], "gpu-a")
        start.assert_not_called()

    def test_research_prepare_endpoint_deploys_managed_snapshot_without_git(self):
        from agent_console import server
        from agent_console.research import (
            LocalWorkspace,
            ResearchProject,
            code_snapshot_managed_relative_dir,
            create_managed_code_snapshot,
            save_code_snapshot,
            save_local_workspace,
            save_research_project,
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            local_root = Path(tmp) / "plain"
            local_root.mkdir()
            (local_root / "main.py").write_text("print('ok')\n", encoding="utf-8")
            workspace = LocalWorkspace(id="ws-managed", project_id="managed", local_root=str(local_root))
            snapshot = create_managed_code_snapshot(
                "managed",
                workspace,
                snapshots_dir=runs_dir / code_snapshot_managed_relative_dir("managed"),
            )
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            save_local_workspace(workspace, state_path)
            save_code_snapshot(snapshot, state_path)
            save_research_project(
                ResearchProject(
                    id="managed",
                    title="Managed",
                    active_run_id="rt-managed",
                    local_workspace_id=workspace.id,
                    active_code_snapshot_id=snapshot.id,
                ),
                state_path,
            )
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-managed", "title": "Managed", "objective": "Reproduce"})
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "root@gpu-a", "remote_cwd": "/root"},
            )
            deployed = {
                "deployed": True,
                "remote_workspace": "/root/.clideck-workspaces/managed",
                "snapshot_id": snapshot.id,
                "archive_sha256": snapshot.archive_sha256,
            }
            with patch.object(server, "deploy_ssh_managed_snapshot", return_value=(deployed, None)) as deploy:
                response = client.post("/api/research/projects/managed/servers/gpu-a/prepare", json={})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["deployment"]["remote_workspace"], deployed["remote_workspace"])
        self.assertEqual(response.json()["shard"]["remote_cwd"], deployed["remote_workspace"])
        self.assertIn("managed archive", response.json()["shard"]["prompt"])
        self.assertNotIn("Clone or fetch", response.json()["shard"]["prompt"])
        deploy.assert_called_once()

    def test_research_inspect_project_server_updates_readiness_from_existing_resources(self):
        from agent_console import server
        from agent_console.research import CodeSnapshot, LocalWorkspace, ResearchProject
        from agent_console.research import load_project_events, save_code_snapshot, save_local_workspace, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    active_run_id="rt-current",
                    local_workspace_id="ws-current",
                    active_code_snapshot_id="snap-current-1",
                ),
                state_path,
            )
            save_local_workspace(
                LocalWorkspace(id="ws-current", project_id="current", local_root=r"C:\Users\bihao\Desktop\my-repro"),
                state_path,
            )
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-current-1",
                    project_id="current",
                    workspace_id="ws-current",
                    git_remote="https://github.com/example/repro.git",
                    branch="main",
                    commit="a" * 40,
                    sync_policy="git_only",
                ),
                state_path,
            )
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-current", "title": "Current", "objective": "Reproduce"})
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"},
            )
            dataset = client.post(
                "/api/research/projects/current/datasets",
                json={
                    "label": "main-data",
                    "source_type": "existing_path",
                    "target_path": "/data/main",
                    "check_command": "test -d /data/main",
                },
            )
            inspect_payload = {
                "remote_workspace": "/srv/repro",
                "workspace_exists": True,
                "git": {"is_repo": True, "commit": "a" * 40, "remote": "https://github.com/example/repro.git"},
                "datasets": [{"id": dataset.json()["dataset_plan"]["id"], "label": "main-data", "target_path": "/data/main", "status": "ready"}],
                "environment": {"python": "Python 3.11.8", "cuda_available": True},
                "code_status": "ready",
                "data_status": "ready",
                "env_status": "ready",
                "smoke_status": "skipped",
                "status": "ready",
                "error": None,
            }
            with (
                patch.object(server, "inspect_ssh_research_project", return_value=(inspect_payload, None)) as inspect,
                patch.object(server, "start_ssh_screen_session") as start,
            ):
                response = client.post("/api/research/projects/current/servers/gpu-a/inspect")
            events = load_project_events("current", state_path)

        data = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(data["readiness"]["status"], "ready")
        self.assertEqual(data["readiness"]["code_status"], "ready")
        self.assertEqual(data["readiness"]["data_status"], "ready")
        self.assertEqual(data["readiness"]["env_status"], "ready")
        self.assertEqual(data["readiness"]["smoke_status"], "skipped")
        self.assertEqual(data["memory"]["summary"]["ready_servers"], 1)
        self.assertTrue(any(event.type == "resource_snapshot" and event.source == "inspect" for event in events))
        inspect.assert_called_once()
        args = inspect.call_args.args
        self.assertEqual(args[0], "alice@gpu-a")
        self.assertEqual(args[1], "/srv/repro")
        self.assertEqual(args[2][0]["target_path"], "/data/main")
        self.assertEqual(args[3], "a" * 40)
        start.assert_not_called()

    def test_research_inspect_project_server_records_failure_when_default_cwd_cannot_expand(self):
        from agent_console import server
        from agent_console.research import ResearchProject, load_server_readiness, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            save_research_project(
                ResearchProject(id="current", title="Current", active_run_id="rt-current"),
                state_path,
            )
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-current", "title": "Current", "objective": "Reproduce"})
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "~"},
            )
            with patch.object(server, "inspect_ssh_research_project", return_value=({}, "ssh timed out")):
                response = client.post("/api/research/projects/current/servers/gpu-a/inspect")
            readiness = load_server_readiness("current", state_path)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["readiness"]["status"], "failed")
        self.assertEqual(response.json()["readiness"]["remote_workspace"], "/")
        self.assertEqual(response.json()["readiness"]["last_error"], "ssh timed out")
        self.assertEqual(readiness[0].remote_workspace, "/")

    def test_research_prepare_all_endpoint_creates_setup_for_enabled_servers(self):
        from agent_console import server
        from agent_console.research import CodeSnapshot, ResearchProject
        from agent_console.research import save_code_snapshot, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            save_research_project(
                ResearchProject(id="current", title="Current", active_run_id="rt-current", active_code_snapshot_id="snap-current-1"),
                state_path,
            )
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-current-1",
                    project_id="current",
                    workspace_id="ws-current",
                    git_remote="https://github.com/example/repro.git",
                    commit="a" * 40,
                ),
                state_path,
            )
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-current", "title": "Current", "objective": "Reproduce"})
            client.post("/api/research/servers", json={"id": "gpu-a", "label": "GPU A", "ssh": "a", "remote_cwd": "/srv/a"})
            client.post("/api/research/servers", json={"id": "gpu-b", "label": "GPU B", "ssh": "b", "remote_cwd": "/srv/b"})

            prepared = client.post("/api/research/projects/current/prepare", json={})

        self.assertEqual(prepared.status_code, 200)
        self.assertEqual(len(prepared.json()["results"]), 2)
        self.assertEqual({row["readiness"]["server_id"] for row in prepared.json()["results"]}, {"gpu-a", "gpu-b"})

    def test_research_collect_setup_status_updates_readiness(self):
        from agent_console import server
        from agent_console.research import CodeSnapshot, ResearchProject, ResearchShard, ServerReadiness
        from agent_console.research import save_code_snapshot, save_research_project, save_research_shards, save_server_readiness

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            save_research_project(
                ResearchProject(id="current", title="Current", active_run_id="rt-current", active_code_snapshot_id="snap-current-1"),
                state_path,
            )
            save_code_snapshot(
                CodeSnapshot(
                    id="snap-current-1",
                    project_id="current",
                    workspace_id="ws-current",
                    git_remote="https://github.com/example/repro.git",
                    commit="a" * 40,
                ),
                state_path,
            )
            save_research_shards(
                "rt-current",
                [
                    ResearchShard(
                        id="setup-current-gpu-a",
                        run_id="rt-current",
                        title="Prepare",
                        phase="setup",
                        server_id="gpu-a",
                        remote_cwd="/srv/repro",
                        expected_artifacts=["setup/status.json"],
                    )
                ],
                state_path,
            )
            save_server_readiness(
                ServerReadiness(
                    project_id="current",
                    server_id="gpu-a",
                    remote_workspace="/srv/repro",
                    code_snapshot_id="snap-current-1",
                    status="preparing",
                    last_setup_shard_id="setup-current-gpu-a",
                ),
                state_path,
            )
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-current", "title": "Current", "objective": "Reproduce"})
            client.post("/api/research/servers", json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/srv/repro"})
            with patch.object(
                server,
                "collect_ssh_artifacts",
                return_value=(
                    [
                        {
                            "path": "setup/status.json",
                            "size": 94,
                            "content": json.dumps(
                                {
                                    "status": "ready",
                                    "code_status": "ready",
                                    "data_status": "ready",
                                    "env_status": "ready",
                                    "smoke_status": "passed",
                                }
                            ),
                        }
                    ],
                    [],
                    None,
                ),
            ):
                collected = client.post("/api/research/runs/rt-current/shards/setup-current-gpu-a/collect")
            readiness = client.get("/api/research/projects/current/readiness")

        self.assertEqual(collected.status_code, 200)
        self.assertEqual(readiness.json()["readiness"][0]["status"], "ready")
        self.assertEqual(readiness.json()["readiness"][0]["smoke_status"], "passed")

    def test_research_project_memory_endpoint_and_chat_context_include_dispatch_ledger(self):
        from agent_console import server
        from agent_console.research import ProjectEvent, ResearchProject, ResearchRun, ResearchShard, ServerReadiness
        from agent_console.research import append_project_event, append_research_message, save_research_project
        from agent_console.research import save_research_run, save_research_shards, save_server_readiness

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            save_research_project(
                ResearchProject(id="current", title="Current", active_run_id="rt-current", memory_summary="baseline started"),
                state_path,
            )
            save_research_run(
                ResearchRun(id="rt-current", title="Current", objective="Reproduce and explore"),
                state_path,
            )
            save_research_shards(
                "rt-current",
                [
                    ResearchShard(
                        id="shard-experiment",
                        run_id="rt-current",
                        title="Smoke experiment",
                        phase="experiment_bridge",
                        status="blocked",
                        server_id="gpu-a",
                        last_error="server gpu-a readiness is failed: dataset check failed",
                    )
                ],
                state_path,
            )
            save_server_readiness(
                ServerReadiness(
                    project_id="current",
                    server_id="gpu-a",
                    remote_workspace="/repo",
                    status="failed",
                    last_error="dataset check failed",
                ),
                state_path,
            )
            append_research_message("rt-current", "user", "What failed?", runs_dir)
            append_project_event(
                ProjectEvent(
                    id="evt-artifact",
                    project_id="current",
                    run_id="rt-current",
                    type="artifact_collected",
                    source="collector",
                    subject_id="shard-experiment",
                    payload={"artifact_status": "partial", "collected_count": 1, "skipped_count": 0},
                ),
                state_path,
            )
            client = TestClient(app)
            memory = client.get("/api/research/projects/current/memory")
            chat = client.post("/api/research/projects/chat", json={"project_id": "current", "message": "Summarize current blockers."})

        self.assertEqual(memory.status_code, 200)
        self.assertEqual(memory.json()["memory"]["summary"]["memory_summary"], "baseline started")
        self.assertEqual(memory.json()["memory"]["dispatch_ledger"][0]["shard_id"], "shard-experiment")
        self.assertEqual(memory.json()["memory"]["server_memory"][0]["readiness_status"], "failed")
        self.assertEqual(memory.json()["memory"]["artifact_memory"][0]["collected_count"], 1)
        self.assertEqual(memory.json()["memory"]["loop_status"]["stage"], "workspace_setup")
        self.assertEqual(memory.json()["memory"]["loop_status"]["recommended_actions"][0]["action"], "inspect_workspace")
        self.assertEqual(memory.json()["memory"]["aris_workflow"]["workflow"], "reproduction")
        self.assertEqual(memory.json()["memory"]["aris_workflow"]["phase"], "paper_understanding")
        self.assertEqual(memory.json()["memory"]["aris_workflow"]["gate"], "bind_workspace")
        self.assertEqual(chat.status_code, 200)
        self.assertIn("memory", chat.json())
        self.assertEqual(chat.json()["memory"]["summary"]["blocked_shards"], 1)
        self.assertEqual(chat.json()["memory"]["loop_status"]["stage"], "workspace_setup")
        self.assertEqual(chat.json()["memory"]["aris_workflow"]["workflow"], "reproduction")

    def test_research_code_snapshot_endpoint_uses_default_patches_dir_when_runs_dir_unset(self):
        import subprocess
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            local_root = Path(tmp) / "repo"
            local_root.mkdir()
            subprocess.run(["git", "init"], cwd=local_root, check=True, capture_output=True, text=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=local_root, check=True)
            subprocess.run(["git", "config", "user.name", "Test User"], cwd=local_root, check=True)
            subprocess.run(
                ["git", "remote", "add", "origin", "https://github.com/example/my-repro.git"],
                cwd=local_root,
                check=True,
            )
            (local_root / "README.md").write_text("hello\n", encoding="utf-8")
            subprocess.run(["git", "add", "README.md"], cwd=local_root, check=True)
            subprocess.run(["git", "commit", "-m", "initial"], cwd=local_root, check=True, capture_output=True, text=True)

            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            client = TestClient(app, raise_server_exceptions=False)
            client.post("/api/research/projects/current/workspace", json={"local_root": str(local_root)})
            created = client.post(
                "/api/research/projects/current/code-snapshots",
                json={"sync_policy": "git_only"},
            )

        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.json()["code_snapshot"]["sync_policy"], "git_only")
        self.assertEqual(created.json()["project"]["active_code_snapshot_id"], created.json()["code_snapshot"]["id"])

    def test_research_code_snapshot_git_plus_patch_records_resolvable_slug_path_for_non_slug_project_id(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            runs_dir = Path(tmp) / "runs"
            local_root = Path(tmp) / "repo"
            local_root.mkdir()
            self.make_git_repo(local_root)
            (local_root / "README.md").write_text("hello dirty KV cache\n", encoding="utf-8")

            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = runs_dir
            client = TestClient(app)
            client.post(
                "/api/research/projects/KV%20Cache%20Project/workspace",
                json={"local_root": str(local_root)},
            )
            created = client.post(
                "/api/research/projects/KV%20Cache%20Project/code-snapshots",
                json={"sync_policy": "git_plus_patch"},
            )

            snapshot = created.json()["code_snapshot"]
            dirty_patch_path = snapshot["dirty_patch_path"]
            recorded_patch = runs_dir / dirty_patch_path
            raw_project_patch = (
                runs_dir
                / "projects"
                / "KV Cache Project"
                / "patches"
                / Path(dirty_patch_path).name
            )
            recorded_patch_exists = recorded_patch.exists()
            raw_project_patch_exists = raw_project_patch.exists()

        self.assertEqual(created.status_code, 200, created.text)
        self.assertIsNotNone(dirty_patch_path)
        self.assertFalse(Path(dirty_patch_path).is_absolute())
        self.assertTrue(dirty_patch_path.startswith("projects/KV-Cache-Project/patches/"))
        self.assertEqual(Path(dirty_patch_path).name, recorded_patch.name)
        self.assertTrue(recorded_patch_exists, f"recorded dirty patch is missing: {recorded_patch}")
        self.assertFalse(raw_project_patch_exists)

    def test_research_project_workspace_endpoints_keep_slug_collision_projects_separate(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            root_space = Path(tmp) / "repo-space"
            root_dash = Path(tmp) / "repo-dash"
            root_space.mkdir()
            root_dash.mkdir()
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)

            bound_space = client.post(
                "/api/research/projects/a%20b/workspace",
                json={"local_root": str(root_space)},
            )
            bound_dash = client.post(
                "/api/research/projects/a-b/workspace",
                json={"local_root": str(root_dash)},
            )
            listed_space = client.get("/api/research/projects/a%20b/workspace")
            listed_dash = client.get("/api/research/projects/a-b/workspace")

        self.assertEqual(bound_space.status_code, 200)
        self.assertEqual(bound_dash.status_code, 200)
        self.assertEqual(listed_space.status_code, 200)
        self.assertEqual(listed_dash.status_code, 200)
        self.assertNotEqual(bound_space.json()["workspace"]["id"], bound_dash.json()["workspace"]["id"])
        self.assertEqual(listed_space.json()["workspace"]["project_id"], "a b")
        self.assertEqual(listed_dash.json()["workspace"]["project_id"], "a-b")
        self.assertEqual(Path(listed_space.json()["workspace"]["local_root"]), root_space)
        self.assertEqual(Path(listed_dash.json()["workspace"]["local_root"]), root_dash)

    def test_research_project_workspace_rebind_clears_active_code_snapshot(self):
        import subprocess
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            first_root = Path(tmp) / "repo-a"
            second_root = Path(tmp) / "repo-b"
            first_root.mkdir()
            second_root.mkdir()
            for root, remote in (
                (first_root, "https://github.com/example/repo-a.git"),
                (second_root, "https://github.com/example/repo-b.git"),
            ):
                subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
                subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
                subprocess.run(["git", "config", "user.name", "Test User"], cwd=root, check=True)
                subprocess.run(["git", "remote", "add", "origin", remote], cwd=root, check=True)
                (root / "README.md").write_text(f"{root.name}\n", encoding="utf-8")
                subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
                subprocess.run(["git", "commit", "-m", "initial"], cwd=root, check=True, capture_output=True, text=True)

            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/projects/current/workspace", json={"local_root": str(first_root)})
            client.post("/api/research/projects/current/workspace/inspect", json={})
            created = client.post(
                "/api/research/projects/current/code-snapshots",
                json={"sync_policy": "git_only"},
            )
            rebound = client.post("/api/research/projects/current/workspace", json={"local_root": str(second_root)})

        self.assertEqual(created.status_code, 200)
        self.assertIsNone(rebound.json()["project"]["active_code_snapshot_id"])
        self.assertIsNone(rebound.json()["code_snapshot"])
        self.assertEqual(Path(rebound.json()["workspace"]["local_root"]), second_root)

    def test_research_code_snapshot_failure_does_not_persist_success_event(self):
        from agent_console import server
        from agent_console.research import load_project_events

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            local_root = Path(tmp) / "repo"
            local_root.mkdir()
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/projects/current/workspace", json={"local_root": str(local_root)})

            failed = client.post(
                "/api/research/projects/current/code-snapshots",
                json={"sync_policy": "invalid"},
            )
            events = load_project_events("current", state_path)

        self.assertEqual(failed.status_code, 400)
        self.assertNotIn("code_snapshot_created", [event.type for event in events])

    def test_research_project_chat_records_events_patch_and_shards_without_dispatch(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "cpu-a",
                    "label": "CPU A",
                    "ssh": "alice@cpu-a",
                    "remote_cwd": "/repo",
                    "tags": ["idea", "cheap"],
                },
            )
            with patch.object(server, "start_ssh_screen_session") as start:
                response = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "current",
                        "title": "Compression project",
                        "message": "Explore low-bit KV cache compression. No large GPU runs yet; start with literature and ideas.",
                        "permission_profile": "ask_before_dispatch",
                    },
                )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("intent", data)
        self.assertIn("events", data)
        self.assertIn("patch", data)
        self.assertIn("dispatch_decisions", data)
        self.assertIn("resource_snapshots", data)
        self.assertEqual(data["project"]["orchestration_mode"], "suggest_next")
        self.assertIn("low-bit KV cache compression", data["intent"]["direction"])
        self.assertEqual(data["events"][0]["type"], "user_message")
        self.assertEqual(data["patch"]["status"], "applied")
        self.assertGreaterEqual(len(data["shards"]), 2)
        self.assertGreaterEqual(len(data["dispatch_decisions"]), 1)
        self.assertTrue(all(row["decision"] == "hold" for row in data["dispatch_decisions"]))
        self.assertTrue(
            all("no fresh resource snapshot" in row["blocking_reasons"] for row in data["dispatch_decisions"])
        )
        start.assert_not_called()

    def test_research_schedule_returns_decisions_without_dispatch(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/servers", json={"id": "cpu-a", "label": "CPU A", "ssh": "cpu", "remote_cwd": "/repo"})
            chat = client.post("/api/research/projects/chat", json={"project_id": "current", "message": "Explore KV cache compression with literature."})
            run_id = chat.json()["run"]["id"]
            with patch.object(
                server,
                "probe_ssh_research_resources",
                return_value=({"online": True, "remote_cwd_ok": True, "disk_free_gb": 30, "gpus": [], "screen_sessions": [], "active_research_shards": 0, "probe_status": "ok"}, None),
            ):
                client.post("/api/research/servers/probe", json={"server_id": "cpu-a"})
            with patch.object(server, "start_ssh_screen_session") as start:
                response = client.post(f"/api/research/runs/{run_id}/schedule")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertGreaterEqual(len(data["dispatch_decisions"]), 1)
        self.assertIn(data["dispatch_decisions"][0]["decision"], ["ready", "ask"])
        assigned = [shard for shard in data["shards"] if shard["server_id"] == "cpu-a"]
        self.assertGreaterEqual(len(assigned), 1)
        self.assertTrue(all(shard["status"] == "ready" for shard in assigned))
        start.assert_not_called()

    def test_research_schedule_uses_inherited_current_permission_profile(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "cpu-a",
                    "label": "CPU A",
                    "ssh": "cpu",
                    "remote_cwd": "/repo",
                    "permission_ceiling": "plan_only",
                    "permission_inherits_project": True,
                    "tags": ["idea"],
                },
            )
            chat = client.post(
                "/api/research/projects/chat",
                json={
                    "project_id": "current",
                    "message": "Explore KV cache compression with literature.",
                    "permission_profile": "ask_before_dispatch",
                },
            )
            run_id = chat.json()["run"]["id"]
            with patch.object(
                server,
                "probe_ssh_research_resources",
                return_value=(
                    {
                        "online": True,
                        "remote_cwd_ok": True,
                        "disk_free_gb": 30,
                        "gpus": [],
                        "screen_sessions": [],
                        "active_research_shards": 0,
                        "probe_status": "ok",
                    },
                    None,
                ),
            ):
                client.post("/api/research/servers/probe", json={"server_id": "cpu-a"})
            response = client.post(
                f"/api/research/runs/{run_id}/schedule",
                json={"permission_profile": "auto_safe_tasks"},
            )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["run"]["permission_profile"], "auto_safe_tasks")
        self.assertEqual(data["dispatch_decisions"][0]["permission_profile"], "auto_safe_tasks")

    def test_research_schedule_blocks_experiment_until_server_readiness_is_ready(self):
        from agent_console import server
        from agent_console.research import (
            ResearchProject,
            ResearchResourceSnapshot,
            ResearchGpu,
            ResearchShard,
            ServerReadiness,
            save_research_project,
            save_resource_snapshot,
            save_research_shards,
            save_server_readiness,
        )

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "gpu",
                    "remote_cwd": "/repo",
                    "tags": ["experiment", "gpu"],
                    "permission_ceiling": "full_auto_within_budget",
                },
            )
            client.post(
                "/api/research/runs",
                json={
                    "id": "rt-test",
                    "title": "Test",
                    "objective": "Explore",
                    "permission_profile": "full_auto_within_budget",
                },
            )
            save_research_project(ResearchProject(id="current", title="Current", active_run_id="rt-test"), app.state.agent_console.research_state_path)
            save_research_shards(
                "rt-test",
                [
                    ResearchShard(
                        id="shard-experiment",
                        run_id="rt-test",
                        title="Experiment",
                        phase="experiment_bridge",
                        status="draft",
                        risk="medium",
                        server_id="gpu-a",
                    ),
                ],
                app.state.agent_console.research_state_path,
            )
            save_resource_snapshot(
                ResearchResourceSnapshot(
                    server_id="gpu-a",
                    server_label="GPU A",
                    online=True,
                    remote_cwd_ok=True,
                    disk_free_gb=100,
                    gpus=[ResearchGpu(index=0, name="RTX 4090", memory_total_mb=24564, memory_free_mb=22000)],
                    probe_status="ok",
                ),
                app.state.agent_console.research_state_path,
            )
            save_server_readiness(
                ServerReadiness(
                    project_id="current",
                    server_id="gpu-a",
                    remote_workspace="/repo",
                    status="failed",
                    last_error="dataset check failed",
                ),
                app.state.agent_console.research_state_path,
            )
            with patch.object(server, "start_ssh_screen_session") as start:
                response = client.post("/api/research/runs/rt-test/schedule")

        self.assertEqual(response.status_code, 200)
        decisions = response.json()["dispatch_decisions"]
        self.assertEqual(decisions[0]["decision"], "blocked")
        self.assertEqual(decisions[0]["server_id"], "gpu-a")
        self.assertIn("server gpu-a readiness is failed: dataset check failed", decisions[0]["blocking_reasons"])
        self.assertEqual(response.json()["readiness"][0]["status"], "failed")
        self.assertEqual(response.json()["next_actions"][0]["action"], "repair_readiness")
        self.assertEqual(response.json()["next_actions"][0]["server_id"], "gpu-a")
        start.assert_not_called()

    def test_research_project_chat_followup_updates_same_project_without_duplicate_shards(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            first = client.post(
                "/api/research/projects/chat",
                json={"project_id": "current", "message": "Explore low-bit KV cache compression with literature first."},
            )
            run_id = first.json()["run"]["id"]
            second = client.post(
                "/api/research/projects/chat",
                json={"project_id": "current", "run_id": run_id, "message": "Also prepare one small smoke experiment, but avoid A100."},
            )

        self.assertEqual(second.status_code, 200)
        data = second.json()
        self.assertEqual(data["run"]["id"], run_id)
        self.assertIn("avoid A100 unless explicitly approved", data["intent"]["constraints"])
        self.assertEqual(len(data["events"]), 4)
        shard_ids = [row["id"] for row in data["shards"]]
        self.assertEqual(len(shard_ids), len(set(shard_ids)))
        self.assertIn("shard-smoke", shard_ids)

    def test_research_collect_records_project_artifact_event_when_project_exists(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/servers", json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"})
            chat = client.post("/api/research/projects/chat", json={"project_id": "current", "message": "Explore KV cache compression."})
            run_id = chat.json()["run"]["id"]
            client.post(f"/api/research/runs/{run_id}/plan")
            with patch.object(
                server,
                "collect_ssh_artifacts",
                return_value=([{"path": "RESEARCH_BRIEF.md", "size": 5, "content": "brief"}], [], None),
            ):
                response = client.post(f"/api/research/runs/{run_id}/shards/shard-idea/collect")
            events = client.post(
                "/api/research/projects/chat",
                json={"project_id": "current", "run_id": run_id, "message": "What changed after collection?"},
            ).json()["events"]

        self.assertEqual(response.status_code, 200)
        self.assertTrue(any(event["type"] == "artifact_collected" and event["subject_id"] == "shard-idea" for event in events))

    def test_research_collect_records_project_artifact_event_for_all_projects_sharing_run(self):
        from agent_console import server
        from agent_console.research import (
            load_project_events,
            load_research_projects,
            save_research_project,
        )

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/servers", json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"})
            chat = client.post("/api/research/projects/chat", json={"project_id": "current", "message": "Explore KV cache compression."})
            run_id = chat.json()["run"]["id"]
            current_project = next(project for project in load_research_projects(app.state.agent_console.research_state_path) if project.id == "current")
            save_research_project(
                replace(current_project, id="mirror", title="Mirror project", active_run_id=run_id),
                app.state.agent_console.research_state_path,
            )
            client.post(f"/api/research/runs/{run_id}/plan")
            with patch.object(
                server,
                "collect_ssh_artifacts",
                return_value=([{"path": "RESEARCH_BRIEF.md", "size": 5, "content": "brief"}], [], None),
            ):
                response = client.post(f"/api/research/runs/{run_id}/shards/shard-idea/collect")
            current_events = load_project_events("current", app.state.agent_console.research_state_path)
            mirror_events = load_project_events("mirror", app.state.agent_console.research_state_path)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(any(event.type == "artifact_collected" and event.subject_id == "shard-idea" for event in current_events))
        self.assertTrue(any(event.type == "artifact_collected" and event.subject_id == "shard-idea" for event in mirror_events))

    def test_research_summarize_records_project_summary_event_with_expected_path(self):
        from agent_console import server
        from agent_console.research import load_project_events

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            chat = client.post(
                "/api/research/projects/chat",
                json={"project_id": "current", "message": "Explore KV cache compression."},
            )
            run_id = chat.json()["run"]["id"]
            response = client.post(f"/api/research/runs/{run_id}/summarize")
            events = load_project_events("current", app.state.agent_console.research_state_path)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            any(
                event.type == "summary_created"
                and event.payload.get("summary_path") == "summary/RESEARCH_RUN_SUMMARY.md"
                for event in events
            )
        )

    def test_api_hosts_returns_configured_metadata_without_password(self):
        from agent_console import server

        hosts = [
            HostConfig(
                id="gpu-a",
                label="GPU A",
                type="ssh",
                ssh="secret-user@gpu-a",
                password="secret",
                poll_interval_seconds=30,
                connect_timeout_seconds=6,
                command_timeout_seconds=20,
                enable_actions=True,
            )
        ]

        with patch.object(server, "load_hosts", return_value=hosts):
            response = TestClient(server.create_app()).get("/api/hosts")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["hosts"][0]["id"], "gpu-a")
        self.assertEqual(data["hosts"][0]["label"], "GPU A")
        self.assertEqual(data["hosts"][0]["type"], "ssh")
        self.assertEqual(data["hosts"][0]["ssh"], "secret-user@gpu-a")
        self.assertTrue(data["hosts"][0]["has_password"])
        self.assertTrue(data["hosts"][0]["enable_actions"])
        self.assertEqual(data["hosts"][0]["command_timeout_seconds"], 20)
        self.assertNotIn("password", data["hosts"][0])

    def test_api_delete_host_removes_configured_remote_and_clears_cache(self):
        from agent_console import server

        remaining_hosts = [HostConfig(id="local", label="Local", type="local")]

        with patch.object(server, "delete_host", return_value=remaining_hosts) as delete:
            client = TestClient(server.create_app())
            response = client.delete("/api/hosts/gpu-a")

        self.assertEqual(response.status_code, 200)
        delete.assert_called_once_with("gpu-a")
        self.assertEqual(response.json()["hosts"][0]["id"], "local")

    def test_api_delete_host_rejects_local(self):
        from agent_console import server

        with patch.object(server, "delete_host", side_effect=ValueError("local host cannot be deleted")):
            response = TestClient(server.create_app()).delete("/api/hosts/local")

        self.assertEqual(response.status_code, 400)
        self.assertIn("local", response.json()["detail"])

    def test_api_vscode_hosts_returns_discovered_candidates(self):
        from agent_console import server

        with (
            patch.object(server, "load_hosts", return_value=[
                HostConfig(id="gpu-a", label="GPU A", type="ssh", ssh="alice@gpu-a")
            ]),
            patch.object(server, "discover_ssh_hosts", return_value=[
                {"id": "gpu-a", "label": "gpu-a", "ssh": "alice@gpu-a", "source": "ssh-config"},
                {"id": "gpu-b", "label": "gpu-b", "ssh": "bob@gpu-b", "source": "ssh-config"},
            ]),
        ):
            response = TestClient(server.create_app()).get("/api/vscode-hosts")

        self.assertEqual(response.status_code, 200)
        data = response.json()["hosts"]
        self.assertTrue(data[0]["configured"])
        self.assertFalse(data[1]["configured"])

    def test_api_save_host_accepts_password_without_returning_it(self):
        from agent_console import server

        saved_hosts = [
            HostConfig(id="gpu-a", label="GPU A", type="ssh", ssh="alice@gpu-a", password="secret")
        ]
        payload = {
            "id": "gpu-a",
            "label": "GPU A",
            "ssh": "alice@gpu-a",
            "password": "secret",
            "command_timeout_seconds": 20,
        }

        with patch.object(server, "save_host", return_value=saved_hosts) as save:
            response = TestClient(server.create_app()).post("/api/hosts", json=payload)

        self.assertEqual(response.status_code, 200)
        saved = save.call_args.args[0]
        self.assertEqual(saved.id, "gpu-a")
        self.assertEqual(saved.password, "secret")
        data = response.json()
        self.assertTrue(data["host"]["has_password"])
        self.assertNotIn("password", data["host"])

    def test_api_save_host_preserves_existing_password_when_password_is_empty(self):
        from agent_console import server

        existing_hosts = [
            HostConfig(id="gpu-a", label="GPU A", type="ssh", ssh="alice@gpu-a", password="secret")
        ]
        payload = {
            "id": "gpu-a",
            "label": "GPU A",
            "ssh": "alice@gpu-a",
            "password": "",
            "enable_actions": True,
        }

        with (
            patch.object(server, "load_hosts", return_value=existing_hosts),
            patch.object(server, "save_host", return_value=existing_hosts) as save,
        ):
            response = TestClient(server.create_app()).post("/api/hosts", json=payload)

        self.assertEqual(response.status_code, 200)
        saved = save.call_args.args[0]
        self.assertEqual(saved.password, "secret")
        self.assertTrue(saved.enable_actions)

    def test_api_search_returns_matching_sessions_with_host_context(self):
        from agent_console import server

        snapshot = self.make_snapshot()

        with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]):
            response = TestClient(server.create_app()).get("/api/search?q=api")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["q"], "api")
        self.assertEqual(len(data["matches"]), 1)
        self.assertEqual(data["matches"][0]["session"]["key"], "local-codex-session")
        self.assertEqual(data["matches"][0]["host"]["id"], "local")
        self.assertEqual(data["matches"][0]["host"]["label"], "Local")

    def test_mobile_ping_accepts_valid_token_from_non_loopback_peer(self):
        from agent_console import server

        with patch.dict(
            "os.environ",
            {
                "CLIDECK_MOBILE_TOKEN": "secret-token",
                "CLIDECK_SERVER_HOST": "0.0.0.0",
                "CLIDECK_SERVER_PORT": "7878",
                "CLIDECK_SERVER_NAME": "Desk",
            },
            clear=False,
        ):
            response = TestClient(server.create_app(), client=("192.168.1.50", 42000)).get(
                "/api/mobile/ping",
                headers={"Authorization": "Bearer secret-token"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["app"], "CliDeck")
        self.assertEqual(response.json()["server_name"], "Desk")
        self.assertEqual(response.json()["mobile_auth"], "token")

    def test_mobile_pairing_returns_qr_payload_for_loopback(self):
        from agent_console import server

        with patch.dict(
            "os.environ",
            {
                "CLIDECK_MOBILE_TOKEN": "secret-token",
                "CLIDECK_SERVER_HOST": "0.0.0.0",
                "CLIDECK_SERVER_PORT": "7878",
                "CLIDECK_SERVER_NAME": "Desk",
            },
            clear=False,
        ):
            with patch("agent_console.mobile.lan_ip_candidates", return_value=["192.168.1.20"]):
                response = TestClient(server.create_app(), client=("127.0.0.1", 42000)).get("/api/mobile/pairing")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["host"], "192.168.1.20")
        self.assertEqual(data["port"], 7878)
        self.assertEqual(data["token"], "secret-token")
        self.assertEqual(data["token_preview"], "secr...oken")
        self.assertIn("clideck://pair?", data["uri"])
        self.assertTrue(data["qr_svg"].startswith("data:image/svg+xml;base64,"))

    def test_mobile_pairing_rejects_unpaired_lan_browser(self):
        from agent_console import server

        with patch.dict("os.environ", {"CLIDECK_MOBILE_TOKEN": "secret-token"}, clear=False):
            response = TestClient(server.create_app(), client=("192.168.1.50", 42000)).get("/api/mobile/pairing")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["detail"], "mobile token required")

    def test_mobile_pairing_allows_lan_browser_with_existing_token(self):
        from agent_console import server

        with patch.dict("os.environ", {"CLIDECK_MOBILE_TOKEN": "secret-token"}, clear=False):
            response = TestClient(server.create_app(), client=("192.168.1.50", 42000)).get(
                "/api/mobile/pairing",
                headers={"Authorization": "Bearer secret-token"},
            )

        self.assertEqual(response.status_code, 200)

    def test_mobile_pairing_rejects_unsafe_no_token_from_non_loopback_peer(self):
        from agent_console import server

        with patch.dict(
            "os.environ",
            {"CLIDECK_MOBILE_TOKEN": "", "CLIDECK_UNSAFE_NO_MOBILE_TOKEN": "true"},
            clear=False,
        ):
            client = TestClient(server.create_app(), client=("192.168.1.50", 42000))
            api_response = client.get("/api/mobile/pairing")
            page_response = client.get("/pair")

        self.assertEqual(api_response.status_code, 401)
        self.assertEqual(api_response.json()["detail"], "mobile token required")
        self.assertEqual(page_response.status_code, 401)

    def test_mobile_pairing_returns_clear_server_error_when_no_lan_host_is_available(self):
        from agent_console import server

        with patch.dict(
            "os.environ",
            {
                "CLIDECK_MOBILE_TOKEN": "secret-token",
                "CLIDECK_SERVER_HOST": "0.0.0.0",
            },
            clear=False,
        ):
            with patch("agent_console.mobile.lan_ip_candidates", return_value=[]):
                response = TestClient(server.create_app()).get("/api/mobile/pairing")

        self.assertEqual(response.status_code, 503)
        self.assertIn("no LAN IP address was found for mobile pairing", response.json()["detail"])

    def test_pair_page_contains_qr_mount_and_never_embeds_raw_token(self):
        from agent_console import server

        with patch.dict("os.environ", {"CLIDECK_MOBILE_TOKEN": "secret-token", "CLIDECK_SERVER_NAME": "Desk"}, clear=False):
            response = TestClient(server.create_app(), client=("127.0.0.1", 42000)).get("/pair")

        self.assertEqual(response.status_code, 200)
        self.assertIn("CliDeck Mobile Pairing", response.text)
        self.assertIn("/api/mobile/pairing", response.text)
        self.assertIn('id="qr-code"', response.text)
        self.assertNotIn("secret-token", response.text)

    def test_pair_page_allows_lan_browser_to_load_pairing_via_cookie_without_embedding_token(self):
        from agent_console import server

        with patch.dict(
            "os.environ",
            {"CLIDECK_MOBILE_TOKEN": "secret-token", "CLIDECK_SERVER_NAME": "Desk"},
            clear=False,
        ):
            client = TestClient(server.create_app(), client=("192.168.1.50", 42000))
            page_response = client.get(
                "/pair",
                headers={"Authorization": "Bearer secret-token"},
            )
            api_response = client.get("/api/mobile/pairing")

        self.assertEqual(page_response.status_code, 200)
        self.assertIn("CliDeck Mobile Pairing", page_response.text)
        self.assertIn("/api/mobile/pairing", page_response.text)
        self.assertNotIn("secret-token", page_response.text)
        self.assertIn("pairing", page_response.headers.get("set-cookie", "").casefold())
        self.assertEqual(api_response.status_code, 200)
        self.assertEqual(api_response.json()["token"], "secret-token")

    def test_mounted_pair_page_cookie_allows_lan_browser_to_load_pairing(self):
        from fastapi import FastAPI

        from agent_console import server

        with patch.dict(
            "os.environ",
            {"CLIDECK_MOBILE_TOKEN": "secret-token", "CLIDECK_SERVER_NAME": "Desk"},
            clear=False,
        ):
            console_app = server.create_app()
            outer_app = FastAPI()
            outer_app.mount("/agent-console", console_app)
            client = TestClient(outer_app, client=("192.168.1.50", 42000))
            page_response = client.get(
                "/agent-console/pair",
                headers={"Authorization": "Bearer secret-token"},
            )
            api_response = client.get("/agent-console/api/mobile/pairing")

        self.assertEqual(page_response.status_code, 200)
        self.assertIn(
            "path=/agent-console/api/mobile/pairing",
            page_response.headers.get("set-cookie", "").casefold(),
        )
        self.assertEqual(api_response.status_code, 200)
        self.assertEqual(api_response.json()["token"], "secret-token")

    def test_non_loopback_api_rejects_missing_mobile_token(self):
        from agent_console import server

        with patch.dict("os.environ", {"CLIDECK_MOBILE_TOKEN": "secret-token"}, clear=False):
            response = TestClient(server.create_app(), client=("192.168.1.50", 42000)).get("/api/mobile/ping")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["detail"], "mobile token required")

    def test_non_loopback_api_rejects_wrong_mobile_token(self):
        from agent_console import server

        with patch.dict("os.environ", {"CLIDECK_MOBILE_TOKEN": "secret-token"}, clear=False):
            response = TestClient(server.create_app(), client=("192.168.1.50", 42000)).get(
                "/api/mobile/ping",
                headers={"Authorization": "Bearer wrong"},
            )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "invalid mobile token")

    def test_loopback_snapshot_stays_compatible_without_mobile_token(self):
        from agent_console import server

        snapshot = self.make_snapshot()
        with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]):
            with patch.dict("os.environ", {"CLIDECK_MOBILE_TOKEN": "secret-token"}, clear=False):
                response = TestClient(server.create_app(), client=("127.0.0.1", 42000)).get("/api/snapshot")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["counts"]["total"], 1)

    def test_loopback_api_rejects_non_loopback_host_header(self):
        from agent_console import server
        from agent_console.research import ResearchProject, load_research_projects, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            save_research_project(ResearchProject(id="current", title="Current"), app.state.agent_console.research_state_path)

            response = TestClient(app).post(
                "/api/research/projects/current/manager/settings",
                headers={"Host": "evil.example"},
                json={"model": "attacker-model"},
            )
            stored = load_research_projects(app.state.agent_console.research_state_path)[0]

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "loopback API requests require a loopback Host")
        self.assertIsNone(stored.aris_manager_model)

    def test_mounted_loopback_api_rejects_non_loopback_host_header(self):
        from fastapi import FastAPI

        from agent_console import server
        from agent_console.research import ResearchProject, load_research_projects, save_research_project

        with tempfile.TemporaryDirectory() as tmp:
            console_app = server.create_app()
            console_app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            save_research_project(
                ResearchProject(id="current", title="Current"),
                console_app.state.agent_console.research_state_path,
            )
            outer_app = FastAPI()
            outer_app.mount("/agent-console", console_app)

            response = TestClient(outer_app).post(
                "/agent-console/api/research/projects/current/manager/settings",
                headers={"Host": "evil.example"},
                json={"model": "attacker-model"},
            )
            stored = load_research_projects(console_app.state.agent_console.research_state_path)[0]

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "loopback API requests require a loopback Host")
        self.assertIsNone(stored.aris_manager_model)

    def test_forwarded_headers_do_not_bypass_mobile_auth(self):
        from agent_console import server

        with patch.dict("os.environ", {"CLIDECK_MOBILE_TOKEN": "secret-token"}, clear=False):
            response = TestClient(server.create_app(), client=("192.168.1.50", 42000)).get(
                "/api/mobile/ping",
                headers={"X-Forwarded-For": "127.0.0.1", "Forwarded": "for=127.0.0.1"},
            )

        self.assertEqual(response.status_code, 401)

    def test_mobile_config_exposes_feature_flags(self):
        from agent_console import server

        with patch.dict("os.environ", {"CLIDECK_MOBILE_TOKEN": "secret-token", "CLIDECK_SERVER_NAME": "Desk"}, clear=False):
            response = TestClient(server.create_app(), client=("192.168.1.50", 42000)).get(
                "/api/mobile/config",
                headers={"Authorization": "Bearer secret-token"},
            )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["app"], "CliDeck")
        self.assertTrue(data["features"]["manual_pairing"])
        self.assertTrue(data["features"]["qr_pairing"])
        self.assertTrue(data["features"]["local_codex_prompt"])
        self.assertTrue(data["features"]["remote_screen_input"])

    def test_api_search_without_query_returns_empty_matches_without_collecting(self):
        from agent_console import server

        with patch.object(server, "collect_all_hosts_once") as collect:
            response = TestClient(server.create_app()).get("/api/search")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["matches"], [])
        collect.assert_not_called()

    def test_session_timeline_returns_bounded_local_transcript_events(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "rollout.jsonl"
            transcript.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "session_meta", "payload": {"id": "session-1"}}),
                        json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": "one"}}),
                        json.dumps({"type": "event_msg", "payload": {"type": "agent_message", "message": "two"}}),
                        json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": "three"}}),
                    ]
                ),
                encoding="utf-8",
            )
            snapshot = self.make_snapshot()
            snapshot.sessions[0].transcript_path = str(transcript)

            with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]):
                response = TestClient(server.create_app()).get(
                    "/api/sessions/local-codex-session/timeline?limit=2"
                )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIsNone(data["error"])
        self.assertEqual(data["session"]["key"], "local-codex-session")
        self.assertEqual(len(data["timeline"]), 2)
        self.assertEqual(data["timeline"][0]["type"], "event_msg")
        self.assertEqual(data["timeline"][0]["payload"]["message"], "two")
        self.assertEqual(data["timeline"][1]["payload"]["message"], "three")
        self.assertTrue(data["has_more"])
        self.assertEqual(data["next_before"], 1)

    def test_session_timeline_returns_older_local_transcript_page(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "rollout.jsonl"
            transcript.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "session_meta", "payload": {"id": "session-1"}}),
                        json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": "one"}}),
                        json.dumps({"type": "event_msg", "payload": {"type": "agent_message", "message": "two"}}),
                        json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": "three"}}),
                        json.dumps({"type": "event_msg", "payload": {"type": "agent_message", "message": "four"}}),
                    ]
                ),
                encoding="utf-8",
            )
            snapshot = self.make_snapshot()
            snapshot.sessions[0].transcript_path = str(transcript)

            with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]):
                response = TestClient(server.create_app()).get(
                    "/api/sessions/local-codex-session/timeline?limit=2&before=2"
                )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual([row["payload"]["message"] for row in data["timeline"]], ["one", "two"])
        self.assertFalse(data["has_more"])
        self.assertEqual(data["next_before"], 0)

    def test_session_timeline_missing_or_unreadable_transcript_returns_error_field(self):
        from agent_console import server

        snapshot = self.make_snapshot()
        snapshot.sessions[0].transcript_path = "relative-or-remote.jsonl"

        with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]):
            response = TestClient(server.create_app()).get("/api/sessions/local-codex-session/timeline")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["timeline"], [])
        self.assertIn("not locally readable", data["error"])

    def test_session_timeline_allows_screen_only_session_without_transcript(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-screen-session",
                    host_id="gpu-a",
                    platform="screen",
                    source="screen",
                    status="running",
                    confidence="medium",
                    screen_session="1234.pdn",
                )
            ],
            screen_sessions=[{"screen_session": "1234.pdn", "name": "pdn"}],
        )
        hosts = [
            HostConfig(
                id="gpu-a",
                label="GPU A",
                type="ssh",
                ssh="user@gpu-a",
                password="secret",
            )
        ]

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "load_hosts", return_value=hosts),
            patch.object(server, "read_ssh_screen_capture", return_value=("", None)),
        ):
            response = TestClient(server.create_app()).get("/api/sessions/gpu-a-screen-session/timeline")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["timeline"], [])
        self.assertIsNone(data["error"])

    def test_session_timeline_reads_remote_transcript_for_ssh_host(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="idle",
                    confidence="medium",
                    transcript_path="/home/u/.codex/sessions/rollout.jsonl",
                    screen_session="1234.pdn",
                )
            ],
        )
        hosts = [
            HostConfig(
                id="gpu-a",
                label="GPU A",
                type="ssh",
                ssh="user@gpu-a",
                password="secret",
                command_timeout_seconds=22,
            )
        ]
        timeline = [{"type": "event_msg", "payload": {"type": "agent_message", "message": "remote"}}]

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "load_hosts", return_value=hosts),
            patch.object(server, "read_ssh_timeline", return_value=(timeline, None, 0, False)) as read_remote,
            patch.object(server, "read_ssh_screen_capture", return_value=("screen text", None)) as read_screen,
        ):
            response = TestClient(server.create_app()).get("/api/sessions/gpu-a-codex-session/timeline")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["timeline"], timeline)
        self.assertEqual(data["terminal_capture"], "screen text")
        self.assertIsNone(data["terminal_error"])
        read_remote.assert_called_once_with(
            "user@gpu-a",
            "/home/u/.codex/sessions/rollout.jsonl",
            password="secret",
            timeout_seconds=22,
            limit=500,
            before=None,
        )
        read_screen.assert_called_once_with(
            "user@gpu-a",
            "1234.pdn",
            password="secret",
            timeout_seconds=22,
            limit=160,
        )

    def test_snapshot_applies_manual_screen_assignment(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="idle",
                    confidence="medium",
                    screen_session="2660238.codex",
                ),
                HostSession(
                    key="gpu-a-screen-session",
                    host_id="gpu-a",
                    platform="screen",
                    source="screen",
                    status="running",
                    confidence="medium",
                    screen_session="658429.pdn",
                )
            ],
            screen_sessions=[
                {"screen_session": "2660238.codex", "name": "codex"},
                {"screen_session": "658429.pdn", "name": "pdn"},
            ],
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "agent-console-state.json"
            state_file.write_text(
                json.dumps({"screen_assignments": {"gpu-a-codex-session": "658429.pdn"}}),
                encoding="utf-8",
            )
            with (
                patch.object(server, "SCREEN_ASSIGNMENTS_FILE", state_file),
                patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            ):
                response = TestClient(server.create_app()).get("/api/snapshot")

        self.assertEqual(response.status_code, 200)
        sessions = response.json()["hosts"][0]["sessions"]
        self.assertEqual(len(sessions), 1)
        session = sessions[0]
        self.assertEqual(session["screen_session"], "658429.pdn")

    def test_snapshot_ignores_manual_assignment_to_screen_owned_by_another_session(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-pending",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="waiting",
                    confidence="high",
                ),
                HostSession(
                    key="gpu-a-codex-active",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="completed",
                    confidence="high",
                    screen_session="4140982.codex",
                    evidence=["screen", "screen_transcript_fd"],
                ),
            ],
            screen_sessions=[{"screen_session": "4140982.codex", "name": "codex"}],
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "agent-console-state.json"
            state_file.write_text(
                json.dumps({"screen_assignments": {"gpu-a-codex-pending": "4140982.codex"}}),
                encoding="utf-8",
            )
            with (
                patch.object(server, "SCREEN_ASSIGNMENTS_FILE", state_file),
                patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            ):
                response = TestClient(server.create_app()).get("/api/snapshot")

        sessions = {row["key"]: row for row in response.json()["hosts"][0]["sessions"]}
        self.assertIsNone(sessions["gpu-a-codex-pending"]["screen_session"])
        self.assertEqual(sessions["gpu-a-codex-active"]["screen_session"], "4140982.codex")

    def test_screen_assignment_route_persists_selected_screen(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="idle",
                    confidence="medium",
                    screen_session="2660238.codex",
                )
            ],
            screen_sessions=[
                {"screen_session": "2660238.codex", "name": "codex"},
                {"screen_session": "658429.pdn", "name": "pdn"},
            ],
        )

        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "agent-console-state.json"
            with (
                patch.object(server, "SCREEN_ASSIGNMENTS_FILE", state_file),
                patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            ):
                response = TestClient(server.create_app()).post(
                    "/api/sessions/gpu-a-codex-session/screen-assignment",
                    json={"screen_session": "658429.pdn"},
                )

            saved = json.loads(state_file.read_text(encoding="utf-8"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["session"]["screen_session"], "658429.pdn")
        self.assertEqual(saved["screen_assignments"]["gpu-a-codex-session"], "658429.pdn")

    def test_settings_route_persists_desktop_notifications_without_losing_screen_assignments(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "agent-console-state.json"
            state_file.write_text(
                json.dumps({"screen_assignments": {"gpu-a-codex-session": "658429.pdn"}}),
                encoding="utf-8",
            )
            with patch.object(server, "SCREEN_ASSIGNMENTS_FILE", state_file):
                client = TestClient(server.create_app())
                response = client.post("/api/settings", json={"desktop_notifications_enabled": True})
                settings = client.get("/api/settings")
            saved = json.loads(state_file.read_text(encoding="utf-8"))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(settings.json()["desktop_notifications_enabled"])
        self.assertTrue(saved["desktop_notifications_enabled"])
        self.assertEqual(saved["screen_assignments"]["gpu-a-codex-session"], "658429.pdn")

    def test_completed_transitions_emit_once_after_status_change(self):
        from agent_console import server

        app = server.create_app()
        running = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="running",
                    confidence="medium",
                    project_name="repo",
                )
            ],
        )
        completed = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=456,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="completed",
                    confidence="medium",
                    project_name="repo",
                )
            ],
        )

        self.assertEqual(server._completed_transitions(app, [running]), [])
        first = server._completed_transitions(app, [completed])
        second = server._completed_transitions(app, [completed])

        self.assertEqual(first, [{"title": "Agent task completed", "body": "GPU A | repo"}])
        self.assertEqual(second, [])

    def test_completed_transitions_notify_again_after_session_restarts(self):
        from agent_console import server

        app = server.create_app()

        def snapshot(status: str, collected_at_ms: int) -> HostSnapshot:
            return HostSnapshot(
                host_id="gpu-a",
                host_label="GPU A",
                collected_at_ms=collected_at_ms,
                sessions=[
                    HostSession(
                        key="gpu-a-codex-session",
                        host_id="gpu-a",
                        platform="codex",
                        source="cli",
                        status=status,
                        confidence="medium",
                        project_name="repo",
                    )
                ],
            )

        self.assertEqual(server._completed_transitions(app, [snapshot("running", 100)]), [])
        self.assertEqual(
            server._completed_transitions(app, [snapshot("completed", 200)]),
            [{"title": "Agent task completed", "body": "GPU A | repo"}],
        )
        self.assertEqual(server._completed_transitions(app, [snapshot("running", 300)]), [])
        self.assertEqual(
            server._completed_transitions(app, [snapshot("completed", 400)]),
            [{"title": "Agent task completed", "body": "GPU A | repo"}],
        )

    def test_completed_transitions_preserve_previous_status_across_host_errors(self):
        from agent_console import server

        app = server.create_app()
        running = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=100,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="running",
                    confidence="medium",
                    project_name="repo",
                )
            ],
        )
        failed = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=200,
            sessions=[],
            errors=[CollectorError(host_id="gpu-a", kind="ssh_exception", message="offline")],
        )
        completed = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=300,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="completed",
                    confidence="medium",
                    project_name="repo",
                )
            ],
        )

        self.assertEqual(server._completed_transitions(app, [running]), [])
        self.assertEqual(server._completed_transitions(app, [failed]), [])
        self.assertEqual(
            server._completed_transitions(app, [completed]),
            [{"title": "Agent task completed", "body": "GPU A | repo"}],
        )

    def test_test_notification_route_invokes_desktop_notification(self):
        from agent_console import server

        with patch.object(server, "_show_desktop_notification") as notify:
            response = TestClient(server.create_app()).post("/api/notifications/test")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["sent"])
        notify.assert_called_once_with("CliDeck test", "Desktop notifications are working.")

    def test_screen_assignment_route_rejects_unknown_screen(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="idle",
                    confidence="medium",
                )
            ],
            screen_sessions=[{"screen_session": "658429.pdn", "name": "pdn"}],
        )

        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.object(server, "SCREEN_ASSIGNMENTS_FILE", Path(tmp) / "state.json"),
                patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            ):
                response = TestClient(server.create_app()).post(
                    "/api/sessions/gpu-a-codex-session/screen-assignment",
                    json={"screen_session": "missing.screen"},
                )

        self.assertEqual(response.status_code, 400)
        self.assertIn("screen", response.json()["detail"])

    def test_screen_assignment_route_rejects_screen_owned_by_another_session(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-pending",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="waiting",
                    confidence="high",
                ),
                HostSession(
                    key="gpu-a-codex-active",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="completed",
                    confidence="high",
                    screen_session="4140982.codex",
                ),
            ],
            screen_sessions=[{"screen_session": "4140982.codex", "name": "codex"}],
        )

        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.object(server, "SCREEN_ASSIGNMENTS_FILE", Path(tmp) / "state.json"),
                patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            ):
                response = TestClient(server.create_app()).post(
                    "/api/sessions/gpu-a-codex-pending/screen-assignment",
                    json={"screen_session": "4140982.codex"},
                )

        self.assertEqual(response.status_code, 409)
        self.assertIn("另一个会话", response.json()["detail"])

    def test_start_screen_session_route_starts_remote_codex_screen(self):
        from agent_console import server

        hosts = [
            HostConfig(
                id="gpu-a",
                label="GPU A",
                type="ssh",
                ssh="user@gpu-a",
                password="secret",
                command_timeout_seconds=22,
                enable_actions=True,
            )
        ]
        started = {"started": True, "screen_session": "codex-test", "cwd": "/repo", "command": "codex"}
        with (
            patch.object(server, "load_hosts", return_value=hosts),
            patch.object(server, "start_ssh_screen_session", return_value=(started, None)) as start,
        ):
            response = TestClient(server.create_app()).post(
                "/api/hosts/gpu-a/screen-session",
                json={"cwd": "/repo", "screen_name": "codex-test"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["screen"]["screen_session"], "codex-test")
        start.assert_called_once_with(
            "user@gpu-a",
            cwd="/repo",
            screen_name="codex-test",
            command="codex",
            password="secret",
            timeout_seconds=22,
        )

    def test_start_screen_session_route_requires_enabled_actions(self):
        from agent_console import server

        hosts = [HostConfig(id="gpu-a", label="GPU A", type="ssh", ssh="user@gpu-a", enable_actions=False)]
        with patch.object(server, "load_hosts", return_value=hosts):
            response = TestClient(server.create_app()).post("/api/hosts/gpu-a/screen-session", json={})

        self.assertEqual(response.status_code, 403)
        self.assertIn("disabled", response.json()["detail"])

    def test_remote_resume_route_starts_exact_session_in_new_screen(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-pending",
                    host_id="gpu-a",
                    platform="codex",
                    source="cli",
                    status="waiting",
                    confidence="high",
                    session_id="019fa25b-8de0-7fb0-89ee-e5eb30864bee",
                    cwd="/home/user",
                )
            ],
        )
        hosts = [
            HostConfig(
                id="gpu-a",
                label="GPU A",
                type="ssh",
                ssh="user@gpu-a",
                password="secret",
                command_timeout_seconds=22,
                enable_actions=True,
            )
        ]
        started = {
            "started": True,
            "screen_session": "codex-resume-64bee-123",
            "cwd": "/home/user",
            "command": "codex resume 019fa25b-8de0-7fb0-89ee-e5eb30864bee",
        }
        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "load_hosts", return_value=hosts),
            patch.object(server, "start_ssh_screen_session", return_value=(started, None)) as start,
            patch.object(server, "now_ms", return_value=123),
        ):
            response = TestClient(server.create_app()).post(
                "/api/sessions/gpu-a-codex-pending/remote-resume"
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["started"])
        self.assertEqual(response.json()["screen"]["screen_session"], "codex-resume-64bee-123")
        start.assert_called_once_with(
            "user@gpu-a",
            cwd="/home/user",
            screen_name="codex-resume-64bee-123",
            command="codex",
            initial_prompt=None,
            password="secret",
            timeout_seconds=22,
            full_access=False,
            resume_session_id="019fa25b-8de0-7fb0-89ee-e5eb30864bee",
        )

    def test_resume_command_route_returns_command_without_execution(self):
        from agent_console import server

        snapshot = self.make_snapshot()

        with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]):
            response = TestClient(server.create_app()).post("/api/sessions/local-codex-session/resume-command")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["command"], "cd /repo && codex resume session-1")

    def test_kill_route_exists_and_is_disabled_by_default(self):
        from agent_console import server

        snapshot = self.make_snapshot()

        with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]):
            response = TestClient(server.create_app()).post("/api/sessions/local-codex-session/kill")

        self.assertEqual(response.status_code, 403)
        self.assertIn("disabled", response.json()["detail"])

    def test_screen_input_route_is_disabled_by_default(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="screen",
                    status="running",
                    confidence="high",
                    screen_session="1234.pdn",
                )
            ],
        )
        hosts = [HostConfig(id="gpu-a", label="GPU A", type="ssh", ssh="user@gpu-a", enable_actions=False)]

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "load_hosts", return_value=hosts),
        ):
            response = TestClient(server.create_app()).post(
                "/api/sessions/gpu-a-codex-session/screen-input",
                json={"text": "hello"},
            )

        self.assertEqual(response.status_code, 403)
        self.assertIn("disabled", response.json()["detail"])

    def test_screen_input_route_sends_to_remote_screen_when_actions_enabled(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="screen",
                    status="running",
                    confidence="high",
                    screen_session="1234.pdn",
                )
            ],
        )
        hosts = [
            HostConfig(
                id="gpu-a",
                label="GPU A",
                type="ssh",
                ssh="user@gpu-a",
                password="secret",
                command_timeout_seconds=22,
                enable_actions=True,
            )
        ]

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "load_hosts", return_value=hosts),
            patch.object(server, "send_ssh_screen_input", return_value=None) as send_screen,
        ):
            response = TestClient(server.create_app()).post(
                "/api/sessions/gpu-a-codex-session/screen-input",
                json={"text": "hello"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["sent"])
        send_screen.assert_called_once_with(
            "user@gpu-a",
            "1234.pdn",
            "hello",
            password="secret",
            timeout_seconds=22,
            enter=True,
        )

    def test_screen_key_route_sends_remote_terminal_key_when_actions_enabled(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="screen",
                    status="waiting",
                    confidence="high",
                    screen_session="1234.pdn",
                )
            ],
        )
        hosts = [
            HostConfig(
                id="gpu-a",
                label="GPU A",
                type="ssh",
                ssh="user@gpu-a",
                password="secret",
                command_timeout_seconds=22,
                enable_actions=True,
            )
        ]

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "load_hosts", return_value=hosts),
            patch.object(server, "send_ssh_screen_input", return_value=None) as send_screen,
        ):
            response = TestClient(server.create_app()).post(
                "/api/sessions/gpu-a-codex-session/screen-key",
                json={"action": "enter"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["sent"])
        send_screen.assert_called_once_with(
            "user@gpu-a",
            "1234.pdn",
            "\r",
            password="secret",
            timeout_seconds=22,
            enter=False,
        )

    def test_interrupt_route_sends_ctrl_c_to_remote_screen(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="screen",
                    status="running",
                    confidence="high",
                    screen_session="1234.pdn",
                )
            ],
        )
        hosts = [
            HostConfig(
                id="gpu-a",
                label="GPU A",
                type="ssh",
                ssh="user@gpu-a",
                password="secret",
                command_timeout_seconds=22,
                enable_actions=True,
            )
        ]

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "load_hosts", return_value=hosts),
            patch.object(server, "send_ssh_screen_input", return_value=None) as send_screen,
        ):
            response = TestClient(server.create_app()).post("/api/sessions/gpu-a-codex-session/interrupt")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["interrupted"])
        self.assertEqual(response.json()["mode"], "screen")
        send_screen.assert_called_once_with(
            "user@gpu-a",
            "1234.pdn",
            "\x03",
            password="secret",
            timeout_seconds=22,
            enter=False,
        )

    def test_screen_key_route_sends_remote_approval_choice_sequence(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="screen",
                    status="waiting",
                    confidence="high",
                    screen_session="1234.pdn",
                )
            ],
        )
        hosts = [
            HostConfig(
                id="gpu-a",
                label="GPU A",
                type="ssh",
                ssh="user@gpu-a",
                password="secret",
                command_timeout_seconds=22,
                enable_actions=True,
            )
        ]

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "load_hosts", return_value=hosts),
            patch.object(
                server,
                "send_ssh_screen_approval",
                return_value=({"state": "confirmed", "sent": True, "confirmed": True, "error": None}, None),
            ) as send_approval,
        ):
            response = TestClient(server.create_app()).post(
                "/api/sessions/gpu-a-codex-session/screen-key",
                json={"action": "acceptForSession"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["sent"])
        self.assertTrue(response.json()["confirmed"])
        send_approval.assert_called_once_with(
            "user@gpu-a",
            "1234.pdn",
            "a",
            password="secret",
            timeout_seconds=22,
        )

    def test_screen_key_route_refuses_approval_when_screen_has_no_prompt(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="screen",
                    status="waiting",
                    confidence="high",
                    screen_session="1234.pdn",
                )
            ],
        )
        hosts = [
            HostConfig(
                id="gpu-a",
                label="GPU A",
                type="ssh",
                ssh="user@gpu-a",
                password="secret",
                command_timeout_seconds=22,
                enable_actions=True,
            )
        ]

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "load_hosts", return_value=hosts),
            patch.object(
                server,
                "send_ssh_screen_approval",
                return_value=({"state": "no_prompt", "sent": False, "confirmed": False, "error": None}, None),
            ),
            patch.object(server, "send_ssh_screen_input", return_value=None) as send_screen,
        ):
            response = TestClient(server.create_app()).post(
                "/api/sessions/gpu-a-codex-session/screen-key",
                json={"action": "accept"},
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn("当前 Screen 没有显示审批界面", response.json()["detail"])
        send_screen.assert_not_called()

    def test_screen_key_route_reports_sent_but_unresolved_approval(self):
        from agent_console import server

        snapshot = HostSnapshot(
            host_id="gpu-a",
            host_label="GPU A",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="gpu-a-codex-session",
                    host_id="gpu-a",
                    platform="codex",
                    source="screen",
                    status="waiting",
                    confidence="high",
                    screen_session="1234.pdn",
                )
            ],
        )
        hosts = [
            HostConfig(
                id="gpu-a",
                label="GPU A",
                type="ssh",
                ssh="user@gpu-a",
                password="secret",
                command_timeout_seconds=22,
                enable_actions=True,
            )
        ]

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "load_hosts", return_value=hosts),
            patch.object(
                server,
                "send_ssh_screen_approval",
                return_value=({"state": "unconfirmed", "sent": True, "confirmed": False, "error": None}, None),
            ) as send_approval,
        ):
            response = TestClient(server.create_app()).post(
                "/api/sessions/gpu-a-codex-session/screen-key",
                json={"action": "decline"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["sent"])
        self.assertFalse(response.json()["confirmed"])
        self.assertTrue(response.json()["pending_confirmation"])
        send_approval.assert_called_once_with(
            "user@gpu-a",
            "1234.pdn",
            "d",
            password="secret",
            timeout_seconds=22,
        )

    def test_screen_input_route_requires_screen_session(self):
        from agent_console import server

        snapshot = self.make_snapshot(key="gpu-a-codex-session")
        snapshot.host_id = "gpu-a"
        snapshot.host_label = "GPU A"
        snapshot.sessions[0].host_id = "gpu-a"
        hosts = [HostConfig(id="gpu-a", label="GPU A", type="ssh", ssh="user@gpu-a", enable_actions=True)]

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "load_hosts", return_value=hosts),
        ):
            response = TestClient(server.create_app()).post(
                "/api/sessions/gpu-a-codex-session/screen-input",
                json={"text": "hello"},
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn("screen", response.json()["detail"])

    def test_local_input_route_sends_to_tmux_pane(self):
        from agent_console import server

        snapshot = self.make_snapshot()
        snapshot.sessions[0].tmux_pane = "%5"

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "_send_local_tmux_input", return_value=None) as send_local,
        ):
            response = TestClient(server.create_app()).post(
                "/api/sessions/local-codex-session/local-input",
                json={"text": "hello"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["sent"])
        send_local.assert_called_once_with("%5", "hello", enter=True)

    def test_interrupt_route_sends_ctrl_c_to_local_tmux_pane(self):
        from agent_console import server

        snapshot = self.make_snapshot()
        snapshot.sessions[0].tmux_pane = "%5"

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "_send_local_tmux_interrupt", return_value=None) as interrupt_tmux,
        ):
            response = TestClient(server.create_app()).post("/api/sessions/local-codex-session/interrupt")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["interrupted"])
        self.assertEqual(response.json()["mode"], "tmux")
        interrupt_tmux.assert_called_once_with("%5")

    def test_interrupt_route_interrupts_local_app_server_turn(self):
        from agent_console import server

        class FakeAppServer:
            def __init__(self):
                self.interrupted = []

            def active_turn(self, thread_id):
                return "turn-1" if thread_id == "session-1" else None

            def interrupt_turn(self, thread_id, turn_id=None):
                self.interrupted.append((thread_id, turn_id))
                return {"thread_id": thread_id, "turn_id": turn_id or "turn-1"}

        snapshot = self.make_snapshot()
        app = server.create_app()
        fake_app_server = FakeAppServer()
        app.state.agent_console.codex_app_server = fake_app_server

        with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]):
            response = TestClient(app).post("/api/sessions/local-codex-session/interrupt")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["interrupted"])
        self.assertEqual(response.json()["mode"], "app-server")
        self.assertEqual(response.json()["turn_id"], "turn-1")
        self.assertEqual(fake_app_server.interrupted, [("session-1", "turn-1")])

    def test_interrupt_route_terminates_local_exec_resume_fallback(self):
        from agent_console import server

        class FakeProcess:
            def __init__(self):
                self.terminated = False

            def poll(self):
                return None

            def terminate(self):
                self.terminated = True

        snapshot = self.make_snapshot()
        app = server.create_app()
        process = FakeProcess()
        app.state.agent_console.local_codex_processes["session-1"] = process

        with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]):
            response = TestClient(app).post("/api/sessions/local-codex-session/interrupt")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["interrupted"])
        self.assertEqual(response.json()["mode"], "exec-resume")
        self.assertTrue(process.terminated)

    def test_interrupt_route_requires_active_local_turn_or_tmux_pane(self):
        from agent_console import server

        snapshot = self.make_snapshot()

        with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]):
            response = TestClient(server.create_app()).post("/api/sessions/local-codex-session/interrupt")

        self.assertEqual(response.status_code, 409)
        self.assertIn("active", response.json()["detail"])

    def test_send_local_tmux_interrupt_sends_ctrl_c_key(self):
        from agent_console import server

        completed = __import__("subprocess").CompletedProcess(args=["tmux"], returncode=0, stdout="", stderr="")

        with patch.object(server.subprocess, "run", return_value=completed) as run:
            error = server._send_local_tmux_interrupt("%5")

        self.assertIsNone(error)
        run.assert_called_once_with(
            ["tmux", "send-keys", "-t", "%5", "C-c"],
            capture_output=True,
            text=True,
            timeout=5,
        )

    def test_codex_recovery_exec_starts_a_bounded_background_session(self):
        from agent_console import server

        release = threading.Event()

        class FakeInput:
            def __init__(self):
                self.value = ""
                self.closed = False

            def write(self, value):
                self.value += value

            def close(self):
                self.closed = True

        class FakeProcess:
            def __init__(self):
                self.stdin = FakeInput()
                self.stdout = iter([json.dumps({"type": "thread.started", "thread_id": "thread-recovery"}) + "\n"])
                self.stderr = iter([])
                self.returncode = None
                self.terminated = False

            def poll(self):
                return self.returncode

            def wait(self):
                release.wait(timeout=2)
                self.returncode = 0
                return 0

            def terminate(self):
                self.terminated = True
                self.returncode = -1

        fake_process = FakeProcess()
        registry = {}
        with tempfile.TemporaryDirectory() as directory, patch.object(
            server.shutil,
            "which",
            return_value="codex.cmd",
        ), patch.object(server.subprocess, "Popen", return_value=fake_process) as popen:
            result, error = server._start_local_codex_exec_task(
                "download verified open PDFs",
                cwd=directory,
                process_registry=registry,
            )

            self.assertIsNone(error)
            self.assertEqual(result.mode, "exec")
            self.assertEqual(result.thread_id, "thread-recovery")
            self.assertEqual(fake_process.stdin.value, "download verified open PDFs")
            self.assertTrue(fake_process.stdin.closed)
            self.assertIs(registry["thread-recovery"], fake_process)
            command = popen.call_args.args[0]
            self.assertIn("--sandbox", command)
            self.assertIn("workspace-write", command)
            self.assertIn("sandbox_workspace_write.network_access=true", command)
            self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", command)
            self.assertEqual(popen.call_args.kwargs["cwd"], str(Path(directory).resolve()))
            release.set()

    def test_local_input_route_requires_tmux_pane(self):
        from agent_console import server

        snapshot = self.make_snapshot()

        with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]):
            response = TestClient(server.create_app()).post(
                "/api/sessions/local-codex-session/local-input",
                json={"text": "hello"},
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn("tmux", response.json()["detail"])

    def test_local_codex_prompt_route_starts_app_server_turn(self):
        from agent_console import server
        from agent_console.app_server import AppServerResult

        snapshot = self.make_snapshot()
        result = AppServerResult(mode="app-server", thread_id="session-1", turn_id="turn-1")

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "_send_local_codex_app_server_prompt", return_value=(result, None)) as send_prompt,
        ):
            response = TestClient(server.create_app()).post(
                "/api/sessions/local-codex-session/local-codex-prompt",
                json={"text": "continue here"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["sent"])
        self.assertEqual(response.json()["mode"], "app-server")
        self.assertEqual(response.json()["turn_id"], "turn-1")
        send_prompt.assert_called_once()
        self.assertEqual(send_prompt.call_args.args[1:], ("session-1", "continue here"))
        self.assertEqual(send_prompt.call_args.kwargs["cwd"], "/repo")

    def test_local_codex_prompt_route_falls_back_to_exec_resume(self):
        from agent_console import server

        snapshot = self.make_snapshot()
        completed = __import__("subprocess").CompletedProcess(
            args=["codex"],
            returncode=0,
            stdout="done",
            stderr="",
        )
        app = server.create_app()

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "_send_local_codex_app_server_prompt", return_value=(None, "app-server failed")),
            patch.object(server, "_send_local_codex_prompt", return_value=(completed, None)) as send_prompt,
        ):
            response = TestClient(app).post(
                "/api/sessions/local-codex-session/local-codex-prompt",
                json={"text": "continue here"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["sent"])
        self.assertEqual(response.json()["mode"], "exec-resume")
        send_prompt.assert_called_once()
        self.assertEqual(send_prompt.call_args.args, ("session-1", "continue here"))
        self.assertEqual(send_prompt.call_args.kwargs["cwd"], "/repo")
        self.assertIs(send_prompt.call_args.kwargs["process_registry"], app.state.agent_console.local_codex_processes)

    def test_local_codex_prompt_route_rejects_non_codex_session(self):
        from agent_console import server

        snapshot = self.make_snapshot()
        snapshot.sessions[0].platform = "claude"

        with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]):
            response = TestClient(server.create_app()).post(
                "/api/sessions/local-codex-session/local-codex-prompt",
                json={"text": "continue here"},
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn("Codex", response.json()["detail"])

    def test_local_codex_approval_routes_list_and_resolve_pending_requests(self):
        from agent_console import server

        class FakeAppServer:
            def __init__(self):
                self.resolved = []

            def pending_approvals(self, thread_id):
                return [
                    {
                        "id": "approval-1",
                        "thread_id": thread_id,
                        "kind": "command",
                        "title": "Command approval",
                        "detail": "npm test",
                        "reason": "needs permission",
                    }
                ]

            def resolve_approval(self, approval_id, decision, content=None):
                self.resolved.append((approval_id, decision, content))
                return {"resolved": True, "id": approval_id, "decision": decision}

        snapshot = self.make_snapshot()
        fake_app_server = FakeAppServer()
        app = server.create_app()
        app.state.agent_console.codex_app_server = fake_app_server

        with patch.object(server, "collect_all_hosts_once", return_value=[snapshot]):
            client = TestClient(app)
            listed = client.get("/api/sessions/local-codex-session/approvals")
            resolved = client.post(
                "/api/sessions/local-codex-session/approvals/approval-1",
                json={"decision": "accept"},
            )

        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["approvals"][0]["detail"], "npm test")
        self.assertEqual(resolved.status_code, 200)
        self.assertEqual(fake_app_server.resolved, [("approval-1", "accept", None)])

    def test_send_local_codex_prompt_passes_utf8_stdin(self):
        from agent_console import server

        subprocess_module = __import__("subprocess")
        completed = subprocess_module.CompletedProcess(
            args=["codex"],
            returncode=0,
            stdout=b"ok",
            stderr=b"",
        )

        with (
            patch.object(server.shutil, "which", return_value="codex"),
            patch.object(server.subprocess, "run", return_value=completed) as run,
        ):
            result, error = server._send_local_codex_prompt("session-1", "中文 prompt", cwd=None)

        self.assertIsNone(error)
        self.assertEqual(result.stdout, "ok")
        self.assertEqual(run.call_args.kwargs["input"], "中文 prompt".encode("utf-8"))
        self.assertNotIn("text", run.call_args.kwargs)

    def test_send_local_codex_prompt_registers_process_only_while_running(self):
        from agent_console import server

        registry = {}

        class FakeProcess:
            args = ["codex"]
            returncode = 0

            def communicate(self, input=None, timeout=None):
                self.input = input
                self.timeout = timeout
                self.assert_registered = registry.get("session-1") is self
                return b"ok", b""

        process = FakeProcess()
        with (
            patch.object(server.shutil, "which", return_value="codex"),
            patch.object(server.subprocess, "Popen", return_value=process),
        ):
            result, error = server._send_local_codex_prompt(
                "session-1",
                "continue",
                process_registry=registry,
            )

        self.assertIsNone(error)
        self.assertEqual(result.stdout, "ok")
        self.assertTrue(process.assert_registered)
        self.assertEqual(process.input, b"continue")
        self.assertEqual(registry, {})

    def test_send_local_codex_prompt_kills_registered_process_on_timeout(self):
        from agent_console import server

        subprocess_module = __import__("subprocess")
        registry = {}

        class FakeProcess:
            args = ["codex"]
            returncode = None

            def __init__(self):
                self.killed = False
                self.communicate_calls = 0

            def communicate(self, input=None, timeout=None):
                self.communicate_calls += 1
                if self.communicate_calls == 1:
                    raise subprocess_module.TimeoutExpired(self.args, timeout)
                return b"partial", b"timeout"

            def kill(self):
                self.killed = True
                self.returncode = -9

        process = FakeProcess()
        with (
            patch.object(server.shutil, "which", return_value="codex"),
            patch.object(server.subprocess, "Popen", return_value=process),
        ):
            result, error = server._send_local_codex_prompt(
                "session-1",
                "continue",
                process_registry=registry,
            )

        self.assertEqual(result.returncode, 124)
        self.assertIn("timed out", error)
        self.assertTrue(process.killed)
        self.assertEqual(registry, {})

    def test_local_resume_route_launches_resume_command(self):
        from agent_console import server

        snapshot = self.make_snapshot()

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "_launch_local_resume", return_value=None) as launch,
        ):
            response = TestClient(server.create_app()).post("/api/sessions/local-codex-session/local-resume")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["launched"])
        launch.assert_called_once_with("cd /repo && codex resume session-1")

    def test_app_import_mounts_agent_console_route(self):
        import app

        mounted_paths = [route.path for route in app.app.routes]
        self.assertIn("/agent-console", mounted_paths)

    def test_collect_host_uses_local_collector_for_local_hosts(self):
        from agent_console import server

        host = HostConfig(id="local", label="Local", type="local")
        snapshot = HostSnapshot(host_id="local", host_label="Local", collected_at_ms=123)

        with patch.object(server, "collect_local_snapshot", return_value=snapshot) as collect_local:
            self.assertIs(server.collect_host(host), snapshot)

        collect_local.assert_called_once_with("local", "Local")

    def test_collect_host_uses_ssh_collector_for_ssh_hosts(self):
        from agent_console import server

        host = HostConfig(
            id="gpu-a",
            label="GPU A",
            type="ssh",
            ssh="user@gpu-a",
            command_timeout_seconds=22,
        )
        snapshot = HostSnapshot(host_id="gpu-a", host_label="GPU A", collected_at_ms=123)

        with patch.object(server, "collect_ssh_snapshot", return_value=snapshot) as collect_ssh:
            self.assertIs(server.collect_host(host), snapshot)

        collect_ssh.assert_called_once_with("gpu-a", "GPU A", "user@gpu-a", password=None, timeout_seconds=22)

    def test_collect_all_hosts_once_loads_configured_hosts(self):
        from agent_console import server

        host = HostConfig(id="local", label="Local", type="local")
        snapshot = HostSnapshot(host_id="local", host_label="Local", collected_at_ms=123)

        with (
            patch.object(server, "load_hosts", return_value=[host]) as load,
            patch.object(server, "collect_host", return_value=snapshot) as collect,
        ):
            self.assertEqual(server.collect_all_hosts_once(), [snapshot])

        load.assert_called_once_with()
        collect.assert_called_once_with(host)

    def test_collect_all_hosts_once_collects_configured_hosts_concurrently(self):
        from agent_console import server

        hosts = [
            HostConfig(id="gpu-a", label="GPU A", type="ssh", ssh="user@gpu-a"),
            HostConfig(id="gpu-b", label="GPU B", type="ssh", ssh="user@gpu-b"),
        ]
        started: set[str] = set()
        lock = threading.Lock()
        both_started = threading.Event()

        def collect(host: HostConfig) -> HostSnapshot:
            with lock:
                started.add(host.id)
                if len(started) == len(hosts):
                    both_started.set()
            if not both_started.wait(timeout=1):
                raise AssertionError("host collection did not run concurrently")
            return HostSnapshot(host_id=host.id, host_label=host.label, collected_at_ms=123)

        with (
            patch.object(server, "load_hosts", return_value=hosts),
            patch.object(server, "collect_host", side_effect=collect),
        ):
            snapshots = server.collect_all_hosts_once()

        self.assertEqual([snapshot.host_id for snapshot in snapshots], ["gpu-a", "gpu-b"])
        self.assertEqual([snapshot.errors for snapshot in snapshots], [[], []])

    def test_snapshot_isolates_malformed_host_errors(self):
        from agent_console import server

        local = HostConfig(id="local", label="Local", type="local")
        bad = HostConfig(id="bad", label="Bad SSH", type="ssh")
        local_snapshot = HostSnapshot(
            host_id="local",
            host_label="Local",
            collected_at_ms=123,
            sessions=[
                HostSession(
                    key="local:codex:abc",
                    host_id="local",
                    platform="codex",
                    source="codex",
                    status="idle",
                    confidence="high",
                )
            ],
        )

        with (
            patch.object(server, "load_hosts", return_value=[local, bad]),
            patch.object(server, "collect_local_snapshot", return_value=local_snapshot),
        ):
            response = TestClient(server.create_app(), raise_server_exceptions=False).get("/api/snapshot")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual([host["host_id"] for host in data["hosts"]], ["local", "bad"])
        self.assertEqual(data["counts"]["total"], 1)
        self.assertEqual(data["counts"]["idle"], 1)

        bad_host = data["hosts"][1]
        self.assertEqual(bad_host["host_label"], "Bad SSH")
        self.assertIsInstance(bad_host["collected_at_ms"], int)
        self.assertGreater(bad_host["collected_at_ms"], 1_700_000_000_000)
        self.assertEqual(bad_host["sessions"], [])
        self.assertEqual(bad_host["errors"][0]["host_id"], "bad")
        self.assertIn("requires an ssh target", bad_host["errors"][0]["message"])


if __name__ == "__main__":
    unittest.main()
