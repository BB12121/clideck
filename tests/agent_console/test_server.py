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
        self.assertIn('<th class="col-host">Host</th>', html)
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
        self.assertIn("function sendFromSessionTextarea(target)", html)
        self.assertIn('"/local-codex-prompt"', html)
        self.assertIn('els.sessionPage.addEventListener("keydown"', html)
        self.assertIn('event.key !== "Enter" || event.shiftKey', html)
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
        self.assertIn('id="session-page"', response.text)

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
                },
            )
            listed = client.get("/api/research/servers")
            deleted = client.delete("/api/research/servers/gpu-a")

        self.assertEqual(created.status_code, 200)
        self.assertTrue(created.json()["server"]["has_password"])
        self.assertNotIn("password", created.json()["server"])
        self.assertEqual(listed.json()["servers"][0]["id"], "gpu-a")
        self.assertEqual(deleted.json()["servers"], [])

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
        self.assertIn("Use ARIS", start.call_args.kwargs["initial_prompt"])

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
            with patch.object(
                server,
                "collect_ssh_artifacts",
                return_value=([{"path": "RESEARCH_BRIEF.md", "size": 5, "content": "hello"}], [], None),
            ):
                response = client.post("/api/research/runs/rt-test/shards/shard-idea/collect")
            artifact_exists = (
                Path(tmp) / "runs" / "rt-test" / "shards" / "shard-idea" / "artifacts" / "RESEARCH_BRIEF.md"
            ).exists()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["shard"]["artifact_status"], "collected")
        self.assertTrue(artifact_exists)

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
        from agent_console.research import ProjectEvent, ResearchProject, ResearchRun

        app = server.create_app()
        project = ResearchProject(id="current", title="Current", active_run_id="rt-test")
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

        with (
            patch.dict(os.environ, {"CLIDECK_RESEARCH_ARIS_MANAGER": "1"}),
            patch.object(server, "_send_local_codex_app_server_prompt", return_value=(app_result, None)) as send_prompt,
        ):
            payload, error = server._run_aris_manager_planner(app, project, run, event, "reproduce the paper before exploring ideas")

        self.assertIsNone(error)
        self.assertEqual(payload["manager_stage"], "baseline_reproduction")
        self.assertEqual(payload["actions"][0]["action"], "probe_resources")
        self.assertIn("ARIS Manager", send_prompt.call_args.args[2])
        self.assertIn("plan_operations: []", send_prompt.call_args.args[2])
        self.assertIn("normal multi-turn project conversation", send_prompt.call_args.args[2])
        self.assertIn("For plan_followups actions, you may include action.plan_operations", send_prompt.call_args.args[2])
        self.assertIn("Resource-aware follow-up planning", send_prompt.call_args.args[2])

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
            with patch.object(server, "_send_local_codex_app_server_prompt", return_value=(app_result, None)) as send_prompt:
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

            def notifications(self):
                return [
                    {
                        "jsonrpc": "2.0",
                        "method": "turn/event",
                        "params": {
                            "threadId": "research-manager-current",
                            "turnId": "turn-probe-1",
                            "event": {"id": "controller-probe-1", "type": "message", "role": "assistant", "content": controller_json},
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

    def test_research_project_chat_auto_reconciles_async_controller_timeline(self):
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
            def start_turn(self, thread_id, text, *, cwd=None, path=None):
                return AppServerResult(
                    mode="app-server",
                    thread_id=thread_id,
                    turn_id="turn-async-1",
                    response={"turn": {"id": "turn-async-1"}},
                )

            def pending_approvals(self, thread_id):
                return []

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
            def start_turn(self, thread_id, text, *, cwd=None, path=None):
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
        self.assertIn("Codex controller turn", data["messages"][-1]["text"])
        self.assertNotIn("No plan changes were recorded", data["messages"][-1]["text"])
        start.assert_not_called()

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
        self.assertGreaterEqual(len(response.json()["dispatch_decisions"]), 1)
        self.assertIn(response.json()["dispatch_decisions"][0]["decision"], ["ready", "ask"])
        start.assert_not_called()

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
            patch.object(server, "send_ssh_screen_input", return_value=None) as send_screen,
        ):
            response = TestClient(server.create_app()).post(
                "/api/sessions/gpu-a-codex-session/screen-key",
                json={"action": "acceptForSession"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["sent"])
        send_screen.assert_called_once_with(
            "user@gpu-a",
            "1234.pdn",
            "\x1b[B\r",
            password="secret",
            timeout_seconds=22,
            enter=False,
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

        with (
            patch.object(server, "collect_all_hosts_once", return_value=[snapshot]),
            patch.object(server, "_send_local_codex_app_server_prompt", return_value=(None, "app-server failed")),
            patch.object(server, "_send_local_codex_prompt", return_value=(completed, None)) as send_prompt,
        ):
            response = TestClient(server.create_app()).post(
                "/api/sessions/local-codex-session/local-codex-prompt",
                json={"text": "continue here"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["sent"])
        self.assertEqual(response.json()["mode"], "exec-resume")
        send_prompt.assert_called_once_with("session-1", "continue here", cwd="/repo")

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
