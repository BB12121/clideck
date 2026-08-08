import json
import shutil
import subprocess
import unittest
from pathlib import Path


STATIC_HTML = Path(__file__).resolve().parents[2] / "agent_console" / "static" / "index.html"
DESIGN_V2_CSS = Path(__file__).resolve().parents[2] / "agent_console" / "static" / "design-v2.css"


class StaticUiTests(unittest.TestCase):
    def test_visual_v2_is_reversible_and_progressively_enhanced(self):
        html = STATIC_HTML.read_text(encoding="utf-8")
        css = DESIGN_V2_CSS.read_text(encoding="utf-8")

        self.assertIn("viewport-fit=cover", html)
        self.assertIn('const DESIGN_STORAGE_KEY = "clideck.design"', html)
        self.assertIn('params.get("design")', html)
        self.assertIn('document.documentElement.dataset.design = design', html)
        self.assertIn('stylesheet.href = `${basePath}/static/design-v2.css`', html)
        self.assertIn('id="design-toggle"', html)
        self.assertIn('data-design-label="v2"', html)
        self.assertIn('data-design-label="legacy"', html)
        self.assertIn('html[data-design="v2"]', css)
        self.assertIn("env(safe-area-inset-top", css)
        self.assertIn("@media (prefers-reduced-motion: reduce)", css)

    def test_language_toggle_ui_and_i18n_helpers_exist(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="language-toggle"', html)
        self.assertIn('data-lang-option="en"', html)
        self.assertIn('data-lang-option="zh"', html)
        self.assertIn("const I18N", html)
        self.assertIn("function t(key)", html)
        self.assertIn("function setLanguage(lang)", html)
        self.assertIn("function applyLanguage()", html)
        self.assertIn('localStorage.getItem("clideck.language")', html)
        self.assertIn('localStorage.setItem("clideck.language", state.language)', html)
        self.assertIn('data-i18n="top.research"', html)
        self.assertIn('data-i18n-placeholder="research.projectMessagePlaceholder"', html)
        self.assertIn("科研终端 Beta", html)
        self.assertIn("服务器", html)

    def test_research_terminal_beta_entry_and_controls_exist(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-tab"', html)
        self.assertIn("Research Terminal Beta", html)
        self.assertIn('id="research-terminal"', html)
        self.assertIn('id="research-server-list"', html)
        self.assertIn('id="research-run-chat"', html)
        self.assertIn('id="research-plan-preview"', html)
        self.assertIn('id="research-shard-table"', html)
        self.assertIn("function loadResearchState", html)
        self.assertIn("function parseResearchJsonResponse", html)
        self.assertIn("function renderResearchTerminal", html)
        self.assertIn("function saveResearchServer", html)
        self.assertIn("function createResearchRun", html)
        self.assertIn("function sendResearchChat", html)
        self.assertIn("function planResearchRun", html)
        self.assertIn("function dispatchResearchShard", html)
        self.assertIn("function collectResearchShard", html)
        self.assertIn("function summarizeResearchRun", html)
        self.assertIn('"/api/research/servers"', html)
        self.assertIn('"/api/research/runs"', html)

    def test_research_servers_are_presented_as_multi_server_registry(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-server-count"', html)
        self.assertIn('data-i18n="research.addUpdateServer"', html)
        self.assertIn("data-research-clear-server-form", html)
        self.assertIn("data-research-edit-server", html)
        self.assertIn("data-research-delete-server", html)
        self.assertIn("function renderResearchServerCount", html)
        self.assertIn("function resetResearchServerForm", html)
        self.assertIn("function fillResearchServerForm", html)
        self.assertIn("function deleteResearchServer", html)
        self.assertIn("fetch(apiUrl(false, `/api/research/servers/${encodeURIComponent(serverId)}`)", html)
        self.assertIn("DELETE", html)

    def test_research_server_password_field_is_labeled_and_explains_local_storage(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('data-i18n="research.sshPassword"', html)
        self.assertIn('id="research-server-password-hint"', html)
        self.assertIn('data-i18n-placeholder="research.sshPasswordPlaceholder"', html)
        self.assertIn("researchServerHasPassword", html)
        self.assertIn('t("research.passwordSavedHint")', html)
        self.assertIn('t("research.passwordOptionalHint")', html)
        self.assertIn("state.researchServerHasPassword = Boolean(server.has_password);", html)

    def test_research_permission_policy_is_visible_and_dynamic(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-permission-policy"', html)
        self.assertIn('data-i18n="research.currentPermission"', html)
        self.assertIn("researchPermissionPolicy: document.getElementById", html)
        self.assertIn('researchPermissionProfile: "ask_before_dispatch"', html)
        self.assertIn("function syncResearchPermissionFromRun(run)", html)
        self.assertIn("state.researchPermissionProfile = run.permission_profile;", html)
        self.assertIn("state.researchPermissionProfile = permissionPolicy.value;", html)
        self.assertIn("function currentResearchPermissionProfile()", html)
        self.assertIn("function syncResearchPermissionPolicy()", html)
        self.assertIn("permission_profile: currentResearchPermissionProfile()", html)
        self.assertIn("data-research-server-inherit-permission", html)
        self.assertIn("research.serverInheritsPermission", html)
        self.assertIn("research.overrideServerPermission", html)

    def test_research_server_full_access_can_be_changed_from_the_editor(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-server-full-access"', html)
        self.assertIn('data-i18n="research.allowFullAccessCodex"', html)
        self.assertIn("researchServerFullAccess: document.getElementById", html)
        self.assertIn("allow_full_access_codex: Boolean(els.researchServerFullAccess.checked)", html)
        self.assertIn("els.researchServerFullAccess.checked = false;", html)
        self.assertIn("els.researchServerFullAccess.checked = Boolean(server.allow_full_access_codex);", html)

    def test_research_terminal_has_persistent_simple_and_full_views(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-view-toggle"', html)
        self.assertIn('data-research-view-mode="simple"', html)
        self.assertIn('data-research-view-mode="full"', html)
        self.assertIn('const RESEARCH_VIEW_MODE_KEY = "clideck.researchViewMode";', html)
        self.assertIn('researchViewMode: window.localStorage.getItem(RESEARCH_VIEW_MODE_KEY) === "full" ? "full" : "simple"', html)
        self.assertIn("function setResearchViewMode(mode)", html)
        self.assertIn('window.localStorage.setItem(RESEARCH_VIEW_MODE_KEY, nextMode);', html)
        self.assertIn('els.researchTerminal.classList.toggle("simple-view", simple);', html)
        self.assertIn('state.researchOrchestrationMode = "auto_safe";', html)
        self.assertIn("data-research-advanced", html)

    def test_research_simple_view_keeps_required_server_controls(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-infrastructure-panel"', html)
        self.assertIn('id="research-server-list"', html)
        self.assertIn('id="research-readiness-list"', html)
        self.assertIn('id="research-server-editor"', html)
        self.assertIn("data-research-server-editor-toggle", html)
        self.assertIn("data-research-prepare-all", html)
        self.assertIn("function renderResearchServerEditor()", html)
        self.assertNotIn('id="research-infrastructure-panel" data-research-advanced', html)

    def test_research_simple_view_exposes_server_inventory_and_managed_snapshot_status(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-server-inventory"', html)
        self.assertNotIn('id="research-server-inventory" data-research-advanced', html)
        self.assertIn("data-research-discover-inventory", html)
        self.assertIn("researchServerInventories: []", html)
        self.assertIn("function renderResearchServerInventory()", html)
        self.assertIn("function discoverResearchServerInventory(serverId)", html)
        self.assertIn("/api/research/servers/inventories", html)
        self.assertIn(
            "fetch(apiUrl(false, `/api/research/servers/${encodeURIComponent(serverId)}/inventory`), {",
            html,
        )
        self.assertIn("snapshot.source_kind", html)

    def test_research_pending_actions_are_confirmable_in_primary_chat_flow(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        chat_index = html.index('id="research-run-chat"')
        pending_index = html.index('id="research-chat-pending-actions"')
        composer_index = html.index('id="research-project-message"')
        self.assertLess(chat_index, pending_index)
        self.assertLess(pending_index, composer_index)
        self.assertNotIn(
            'id="research-chat-pending-actions" data-research-advanced',
            html,
        )
        self.assertIn("function renderResearchChatPendingActions()", html)
        self.assertIn("renderResearchChatPendingActions();", html)
        self.assertIn("data-research-confirm-action", html)

    def test_research_confirmation_copy_is_chinese_when_chinese_ui_is_selected(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        start_marker = "// RESEARCH_CONFIRMATION_COPY_HELPER_START"
        end_marker = "// RESEARCH_CONFIRMATION_COPY_HELPER_END"
        self.assertIn(start_marker, html)
        self.assertIn(end_marker, html)
        self.assertIn("function researchActionConfirmationCopy", html)
        self.assertIn("function researchManagerApprovalCopy", html)
        self.assertIn("researchActionConfirmationCopy(action, state.language)", html)
        self.assertIn("researchManagerApprovalCopy(approval, state.language)", html)

        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js is required for confirmation localization behavior tests")
        helper = html.split(start_marker, 1)[1].split(end_marker, 1)[0]
        script = f"""
{helper}
const results = {{
  probeZh: researchActionConfirmationCopy({{
    action: "probe_resources",
    title: "Inspect available servers",
    reason: "server capacity is unknown",
    server_id: "gpu-a",
  }}, "zh"),
  scheduleZh: researchActionConfirmationCopy({{
    action: "schedule",
    title: "Confirm scheduling of experiment",
    reason: "The host is offline",
    shard_id: "shard-a",
  }}, "zh"),
  unknownZh: researchActionConfirmationCopy({{
    action: "custom_action",
    title: "Unknown English title",
    reason: "Unknown English reason",
  }}, "zh"),
  scheduleEn: researchActionConfirmationCopy({{
    action: "schedule",
    title: "Confirm scheduling of experiment",
    reason: "The host is offline",
  }}, "en"),
  commandZh: researchManagerApprovalCopy({{
    kind: "command",
    title: "Command approval",
    reason: "requires network access",
  }}, "zh"),
  commandEn: researchManagerApprovalCopy({{
    kind: "command",
    title: "Command approval",
    reason: "requires network access",
  }}, "en"),
}};
process.stdout.write(JSON.stringify(results));
"""
        completed = subprocess.run(
            [node, "-e", script],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        results = json.loads(completed.stdout)

        self.assertEqual(results["probeZh"]["title"], "探测服务器资源")
        self.assertIn("GPU", results["probeZh"]["reason"])
        self.assertEqual(results["scheduleZh"]["title"], "调度实验")
        self.assertNotIn("offline", results["scheduleZh"]["reason"])
        self.assertEqual(results["unknownZh"]["title"], "确认科研动作")
        self.assertNotIn("English", results["unknownZh"]["reason"])
        self.assertEqual(results["scheduleEn"]["title"], "Confirm scheduling of experiment")
        self.assertEqual(results["scheduleEn"]["reason"], "The host is offline")
        self.assertEqual(results["commandZh"]["title"], "命令执行确认")
        self.assertIn("主控准备执行", results["commandZh"]["reason"])
        self.assertEqual(results["commandEn"]["title"], "Command approval")
        self.assertEqual(results["commandEn"]["reason"], "requires network access")

    def test_research_simple_view_shows_bindings_and_inline_candidate_choices(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("researchResourceBindings: []", html)
        self.assertIn("function renderResearchResourceBindingSummary(binding)", html)
        self.assertIn("state.researchResourceBindings", html)
        self.assertIn("binding.code_path", html)
        self.assertIn("binding.dataset_bindings", html)
        self.assertIn("binding.environment_path", html)
        self.assertIn("confirm_resource_binding", html)
        self.assertIn("data-research-binding-choice", html)
        self.assertIn("function confirmResearchBindingChoice(actionId, candidateId, bindingVersion, inventoryRevision)", html)
        self.assertIn("code_candidate_id: candidateId", html)
        self.assertIn("expected_binding_version: Number(bindingVersion)", html)
        self.assertIn("expected_inventory_revision: inventoryRevision", html)

    def test_research_server_editor_has_explicit_ssh_port(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-server-port"', html)
        self.assertIn('data-i18n="research.sshPort"', html)
        self.assertIn('researchServerPort: document.getElementById("research-server-port")', html)
        self.assertIn(
            'ssh: composeSshTarget(els.researchServerSsh.value, els.researchServerPort.value)',
            html,
        )
        self.assertIn('const sshTarget = splitSshTarget(server.ssh || "");', html)
        self.assertIn('els.researchServerPort.value = sshTarget.port;', html)
        self.assertIn('els.researchServerPort.value = "";', html)

    def test_research_simple_view_has_persistent_overnight_autonomy_controls(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-overnight-panel"', html)
        self.assertIn('id="research-overnight-status"', html)
        self.assertIn('id="research-overnight-settings"', html)
        self.assertIn("data-research-overnight-start", html)
        self.assertIn("data-research-overnight-stop", html)
        self.assertIn("data-research-overnight-save-defaults", html)
        self.assertIn("function loadResearchOvernight()", html)
        self.assertIn("function startResearchOvernight()", html)
        self.assertIn("function saveResearchOvernightDefaults()", html)
        self.assertNotIn('id="research-overnight-gpu-hours"', html)
        self.assertNotIn('id="research-overnight-disk"', html)
        self.assertNotIn('id="research-overnight-panel" data-research-advanced', html)

    def test_research_terminal_has_workspace_bound_project_selector(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-project-select"', html)
        self.assertIn('id="research-project-create-panel"', html)
        self.assertIn('id="research-project-create-title"', html)
        self.assertIn('id="research-project-create-root"', html)
        self.assertIn("data-research-new-project", html)
        self.assertIn("data-research-create-project", html)
        self.assertIn('const RESEARCH_PROJECT_KEY = "clideck.researchProjectId";', html)
        self.assertIn("function loadResearchProjects()", html)
        self.assertIn("function switchResearchProject(projectId)", html)
        self.assertIn("function createResearchProject()", html)
        self.assertIn('fetch(apiUrl(false, "/api/research/projects")', html)
        self.assertIn("window.localStorage.setItem(RESEARCH_PROJECT_KEY, projectId);", html)

    def test_research_project_chat_is_primary_beta_workflow(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-project-chat"', html)
        self.assertIn('id="research-project-message"', html)
        self.assertIn('id="research-orchestration-mode"', html)
        self.assertIn("Describe where to push this research project next", html)
        self.assertIn("data-research-project-send", html)
        self.assertIn("data-research-operations-toggle", html)
        self.assertIn('aria-controls="research-operations"', html)
        self.assertIn("researchOperationsToggle", html)
        self.assertIn("function renderResearchOperationsToggle()", html)
        self.assertIn('operations.scrollIntoView({ behavior: "smooth", block: "start" })', html)
        self.assertIn("research.hideOperations", html)
        self.assertIn("function sendResearchProjectMessage", html)
        self.assertIn("function renderResearchProjectHeader", html)
        self.assertIn("orchestration_mode: els.researchOrchestrationMode.value", html)
        self.assertIn('id="research-aris-manager-enabled" type="checkbox" checked', html)
        self.assertIn('id="research-aris-manager-status"', html)
        self.assertIn("researchArisManagerEnabled: true", html)
        self.assertIn("use_aris_manager: Boolean(els.researchArisManagerEnabled && els.researchArisManagerEnabled.checked)", html)
        self.assertIn("auto_reconcile_manager: Boolean(els.researchArisManagerEnabled && els.researchArisManagerEnabled.checked)", html)
        self.assertIn("state.researchArisManager = data.manager || null;", html)
        self.assertIn("function renderResearchArisManagerStatus", html)
        self.assertIn("manager.thread_id", html)
        self.assertIn('id="research-manager-panel"', html)
        self.assertIn("function loadResearchManager", html)
        self.assertIn("function renderResearchManager", html)
        self.assertIn("data-research-manager-open", html)
        self.assertIn("data-research-manager-reconcile", html)
        self.assertIn("function reconcileResearchManager", html)
        self.assertIn("data-research-manager-approval", html)
        self.assertIn('id="research-manager-timeline"', html)
        self.assertIn("function loadResearchManagerTimeline", html)
        self.assertIn("function renderResearchManagerTimeline", html)
        self.assertIn("/manager/timeline", html)
        self.assertIn("/manager/reconcile", html)
        self.assertIn("/manager/approvals", html)
        self.assertIn("/manager/resume", html)
        self.assertIn('"/api/research/projects/chat"', html)

    def test_research_background_refresh_reconciles_completed_manager_turns(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("async function autoReconcileResearchManager(projectData)", html)
        self.assertIn("projectData.project.aris_manager_thread_id", html)
        self.assertIn("await autoReconcileResearchManager(projectData)", html)
        self.assertIn(
            "fetch(apiUrl(false, `/api/research/projects/${encodeURIComponent(projectId)}/manager/reconcile`), {",
            html,
        )
        self.assertIn('method: "POST"', html)
        self.assertIn("applyResearchProjectPayload(data);", html)

    def test_console_and_research_chat_can_interrupt_current_response(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("data-session-interrupt", html)
        self.assertIn("data-research-manager-interrupt", html)
        self.assertIn("function interruptSession", html)
        self.assertIn("function interruptResearchManager", html)
        self.assertIn("function clearPendingThinking", html)
        self.assertIn('sessionUrl(key, "/interrupt")', html)
        self.assertIn("/manager/interrupt", html)
        self.assertIn('t("common.stopResponse")', html)
        self.assertIn('addPendingCodexTurn(key, sentText, "Terminal")', html)
        self.assertIn("els.researchProjectSend.hidden = active;", html)
        self.assertIn("if (canInterrupt)", html)

    def test_conversation_textareas_use_existing_send_buttons_for_enter(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("function conversationSendButtonForInput", html)
        self.assertIn("function handleConversationEnter", html)
        self.assertIn('event.key !== "Enter"', html)
        self.assertIn("event.shiftKey || event.ctrlKey || event.altKey || event.metaKey", html)
        self.assertIn("event.isComposing || event.keyCode === 229", html)
        self.assertIn('target.matches("#research-project-message")', html)
        self.assertIn('document.querySelector("#research-project-send")', html)
        self.assertIn('target.matches("#research-chat-input")', html)
        self.assertIn('document.querySelector("[data-research-send-chat]")', html)
        self.assertIn('inputAttribute: "data-screen-input"', html)
        self.assertIn('buttonAttribute: "data-screen-send"', html)
        self.assertIn('inputAttribute: "data-local-input"', html)
        self.assertIn('buttonAttribute: "data-local-send"', html)
        self.assertIn('inputAttribute: "data-session-screen-input"', html)
        self.assertIn('buttonAttribute: "data-session-screen-send"', html)
        self.assertIn('inputAttribute: "data-session-local-input"', html)
        self.assertIn('buttonAttribute: "data-session-local-send"', html)
        self.assertIn('inputAttribute: "data-session-local-codex-input"', html)
        self.assertIn('buttonAttribute: "data-session-local-codex-send"', html)
        self.assertIn("!target.value.trim()", html)
        self.assertIn("button.disabled || button.hidden", html)
        self.assertIn('button.closest("[hidden]")', html)
        self.assertIn("button.click();", html)
        self.assertIn('document.addEventListener("keydown", handleConversationEnter);', html)
        self.assertNotIn("sendFromSessionTextarea(target);", html)

    def test_research_chat_derives_project_scoped_manager_activity(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        start_marker = "// RESEARCH_MANAGER_ACTIVITY_HELPER_START"
        end_marker = "// RESEARCH_MANAGER_ACTIVITY_HELPER_END"
        self.assertIn(start_marker, html)
        self.assertIn(end_marker, html)
        self.assertIn("function deriveResearchManagerActivity", html)
        self.assertIn("function researchManagerActivityState", html)
        self.assertIn("researchSendingProjectId", html)
        self.assertIn("researchManagerPendingReconcile", html)
        self.assertIn("clearResearchPendingReconcile(projectId)", html)
        send_source = html.split("async function sendResearchProjectMessage()", 1)[1].split(
            "async function interruptResearchManager()", 1
        )[0]
        self.assertIn(
            "if (state.researchProjectId === projectId) state.researchStatus = researchProjectRequestError(error);",
            send_source,
        )

        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js is required for the research activity behavior matrix")
        helper = html.split(start_marker, 1)[1].split(end_marker, 1)[0]
        cases = [
            {"name": "idle", "input": {"selectedProjectId": "alpha"}, "kind": None},
            {
                "name": "selected project sending",
                "input": {"selectedProjectId": "alpha", "sendingProjectId": "alpha"},
                "kind": "running",
            },
            {
                "name": "other project sending",
                "input": {"selectedProjectId": "beta", "sendingProjectId": "alpha"},
                "kind": None,
            },
            {
                "name": "manager active",
                "input": {"selectedProjectId": "alpha", "manager": {"active_turn_id": "turn-1"}},
                "kind": "running",
            },
            {
                "name": "pending reconcile marker",
                "input": {
                    "selectedProjectId": "alpha",
                    "pendingReconcile": {"project_id": "alpha", "turn_id": "turn-1"},
                },
                "kind": "reconcile",
            },
            {
                "name": "terminal manager clears stale pending marker",
                "input": {
                    "selectedProjectId": "alpha",
                    "pendingReconcile": {"project_id": "alpha", "turn_id": "turn-1"},
                    "manager": {"status": "interrupted", "active": False, "active_turn_id": None},
                },
                "kind": None,
            },
            {
                "name": "approval wins over reconcile",
                "input": {
                    "selectedProjectId": "alpha",
                    "pendingReconcile": {"project_id": "alpha", "turn_id": "turn-1"},
                    "manager": {"approvals": [{"id": "approval-1"}]},
                },
                "kind": "approval",
            },
            {
                "name": "empty manager approvals clear stale fallback",
                "input": {
                    "selectedProjectId": "alpha",
                    "manager": {"approvals": []},
                    "fallbackApprovals": [{"id": "stale"}],
                },
                "kind": None,
            },
            {
                "name": "malformed approvals use fallback",
                "input": {
                    "selectedProjectId": "alpha",
                    "manager": {"approvals": "unknown"},
                    "fallbackApprovals": [{"id": "approval-2"}],
                },
                "kind": "approval",
            },
        ]
        script = f"""
{helper}
const cases = {json.dumps(cases)};
const results = cases.map((testCase) => {{
  const activity = deriveResearchManagerActivity(testCase.input);
  return {{ name: testCase.name, kind: activity ? activity.kind : null }};
}});
process.stdout.write(JSON.stringify(results));
"""
        completed = subprocess.run(
            [node, "-e", script],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        results = json.loads(completed.stdout)
        self.assertEqual(
            [row["kind"] for row in results],
            [row["kind"] for row in cases],
        )

        load_manager_source = html.split("async function loadResearchManager()", 1)[1].split(
            "async function loadResearchManagerTimeline()", 1
        )[0]
        self.assertIn("syncResearchPendingReconcile", load_manager_source)

    def test_research_chat_renders_accessible_manager_activity(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("function renderResearchManagerActivity", html)
        self.assertIn("function openResearchManagerApproval", html)
        self.assertIn("data-research-manager-activity", html)
        self.assertIn('role="status"', html)
        self.assertIn('aria-live="polite"', html)
        self.assertIn('aria-atomic="true"', html)
        self.assertIn('aria-hidden="true"', html)
        self.assertIn("data-research-open-manager-approval", html)
        self.assertIn('@media (prefers-reduced-motion: reduce)', html)
        self.assertIn('setResearchViewMode("full")', html)
        self.assertIn('panel.scrollIntoView({ behavior: "smooth", block: "center" })', html)
        self.assertIn('panel.querySelector("[data-research-manager-approval]")', html)
        self.assertIn("existing.dataset.activityKey === activity.key", html)
        self.assertIn('t("research.managerThinking")', html)
        self.assertIn('t("research.managerWaitingPlan")', html)
        self.assertIn('t("research.managerWaitingApproval")', html)
        self.assertIn('t("research.reviewPermission")', html)

    def test_research_chat_follows_latest_without_overriding_manual_history_reading(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        start_marker = "// RESEARCH_CHAT_SCROLL_HELPER_START"
        end_marker = "// RESEARCH_CHAT_SCROLL_HELPER_END"
        self.assertIn(start_marker, html)
        self.assertIn(end_marker, html)
        self.assertIn("function shouldFollowResearchChat", html)
        self.assertIn("function scrollResearchChatToBottom", html)
        self.assertIn("const followLatest = shouldFollowResearchChat", html)
        self.assertIn("projectChanged", html)
        self.assertIn("window.requestAnimationFrame(scrollResearchChatToBottom)", html)

        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js is required for the research chat scroll behavior matrix")
        helper = html.split(start_marker, 1)[1].split(end_marker, 1)[0]
        cases = [
            {
                "name": "initial or switched project",
                "input": {"projectChanged": True, "scrollHeight": 1000, "scrollTop": 0, "clientHeight": 300},
                "expected": True,
            },
            {
                "name": "already near bottom",
                "input": {"projectChanged": False, "scrollHeight": 1000, "scrollTop": 650, "clientHeight": 300},
                "expected": True,
            },
            {
                "name": "reading older messages",
                "input": {"projectChanged": False, "scrollHeight": 1000, "scrollTop": 200, "clientHeight": 300},
                "expected": False,
            },
        ]
        script = f"""
{helper}
const cases = {json.dumps(cases)};
process.stdout.write(JSON.stringify(cases.map((testCase) => shouldFollowResearchChat(testCase.input))));
"""
        completed = subprocess.run(
            [node, "-e", script],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(json.loads(completed.stdout), [row["expected"] for row in cases])

    def test_active_research_manager_uses_fast_visible_project_refresh(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("const ACTIVE_RESEARCH_REFRESH_MS = 2_000", html)
        self.assertIn("function pollActiveResearchManager()", html)
        self.assertIn("if (document.hidden || !researchManagerActivityState()) return;", html)
        self.assertIn("refreshActiveResearchProject({ includeOvernight: false })", html)
        self.assertIn("window.setInterval(pollActiveResearchManager, ACTIVE_RESEARCH_REFRESH_MS)", html)
        self.assertIn("async function refreshActiveResearchProject({ includeOvernight = true } = {})", html)

    def test_research_manager_model_and_effort_are_project_configurable(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-manager-model"', html)
        self.assertIn('list="research-manager-model-options"', html)
        self.assertIn('id="research-manager-model-options"', html)
        self.assertIn('input class="field" id="research-manager-model"', html)
        self.assertIn('id="research-manager-effort"', html)
        self.assertIn('data-i18n="research.controllerModel"', html)
        self.assertIn('data-i18n="research.reasoningEffort"', html)
        self.assertIn("function loadResearchManagerModels", html)
        self.assertIn("function renderResearchManagerSettings", html)
        self.assertIn("function saveResearchManagerSettings", html)
        self.assertIn('apiUrl(false, "/api/research/manager/models")', html)
        self.assertIn("/manager/settings", html)
        self.assertIn("project.aris_manager_model", html)
        self.assertIn("project.aris_manager_effort", html)
        self.assertIn("document.activeElement !== els.researchManagerModel", html)
        self.assertNotIn('class="research-manager-config" data-research-advanced', html)

    def test_research_manager_access_and_approval_controls_are_project_configurable(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-manager-access-mode"', html)
        self.assertIn('id="research-manager-approval-policy"', html)
        self.assertIn('value="read_only"', html)
        self.assertIn('value="workspace_write"', html)
        self.assertIn('value="full_access"', html)
        self.assertIn('value="untrusted"', html)
        self.assertIn('value="on_request"', html)
        self.assertIn('value="never"', html)
        self.assertIn('data-i18n="research.controllerAccess"', html)
        self.assertIn('data-i18n="research.controllerApproval"', html)
        self.assertIn('"research.controllerAccess"', html)
        self.assertIn('"research.controllerReadOnly"', html)
        self.assertIn('"research.controllerWorkspaceWrite"', html)
        self.assertIn('"research.controllerFullAccess"', html)
        self.assertIn('"research.controllerApproval"', html)
        self.assertIn('"research.controllerApprovalUntrusted"', html)
        self.assertIn('"research.controllerApprovalOnRequest"', html)
        self.assertIn('"research.controllerApprovalNever"', html)
        self.assertIn('"research.fullAccessWarning"', html)
        self.assertIn("function renderResearchManagerSettings", html)
        self.assertIn("project.aris_manager_access_mode", html)
        self.assertIn("project.aris_manager_approval_policy", html)
        self.assertIn("document.activeElement !== els.researchManagerAccessMode", html)
        self.assertIn("document.activeElement !== els.researchManagerApprovalPolicy", html)
        self.assertNotIn('class="research-manager-config" data-research-advanced', html)

    def test_research_manager_access_and_approval_changes_use_presence_based_saves(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('researchManagerAccessMode: document.getElementById("research-manager-access-mode")', html)
        self.assertIn('researchManagerApprovalPolicy: document.getElementById("research-manager-approval-policy")', html)
        self.assertIn('saveResearchManagerSettings({ access_mode: managerAccessMode.value })', html)
        self.assertIn('saveResearchManagerSettings({ approval_policy: managerApprovalPolicy.value })', html)
        self.assertIn('const disabled = !state.researchProjectId || state.researchManagerSettingsSaving;', html)
        self.assertIn("els.researchManagerAccessMode.disabled = disabled;", html)
        self.assertIn("els.researchManagerApprovalPolicy.disabled = disabled;", html)
        self.assertIn('window.confirm(t("research.fullAccessWarning"))', html)
        self.assertIn("confirm_privileged: true", html)
        self.assertIn('Object.prototype.hasOwnProperty.call(overrides, "access_mode")', html)
        self.assertIn('Object.prototype.hasOwnProperty.call(overrides, "approval_policy")', html)
        self.assertIn("if (Object.prototype.hasOwnProperty.call(overrides, \"model\")) payload.model = model;", html)
        self.assertIn("if (Object.prototype.hasOwnProperty.call(overrides, \"effort\")) payload.effort = effort;", html)
        self.assertIn("if (Object.prototype.hasOwnProperty.call(overrides, \"access_mode\")) payload.access_mode = accessMode;", html)
        self.assertIn("if (Object.prototype.hasOwnProperty.call(overrides, \"approval_policy\")) payload.approval_policy = approvalPolicy;", html)
        self.assertIn("state.researchProject = previousProject;", html)

    def test_research_manager_privileged_confirmation_uses_resulting_settings(self):
        html = STATIC_HTML.read_text(encoding="utf-8")
        save_source = html.split("async function saveResearchManagerSettings(overrides = {})", 1)[1].split(
            "function renderResearchComposerControls()", 1
        )[0]

        self.assertIn("const requestedPrivilegedTransition = (", save_source)
        self.assertIn(
            'const resultingPrivileged = accessMode === "full_access" || approvalPolicy === "never";',
            save_source,
        )
        self.assertIn(
            'if (requestedPrivilegedTransition && !window.confirm(t("research.fullAccessWarning")))',
            save_source,
        )
        self.assertIn(
            "const payload = resultingPrivileged ? { confirm_privileged: true } : {};",
            save_source,
        )

    def test_research_manager_privileged_cancel_restores_permission_selects(self):
        html = STATIC_HTML.read_text(encoding="utf-8")
        save_source = html.split("async function saveResearchManagerSettings(overrides = {})", 1)[1].split(
            "function renderResearchComposerControls()", 1
        )[0]
        confirm_index = save_source.index('window.confirm(t("research.fullAccessWarning"))')
        optimistic_index = save_source.index("const optimisticProject")
        cancel_source = save_source[confirm_index:optimistic_index]

        self.assertIn("els.researchManagerAccessMode.value = previousAccessMode;", cancel_source)
        self.assertIn("els.researchManagerApprovalPolicy.value = previousApprovalPolicy;", cancel_source)
        self.assertIn("renderResearchTerminal();", cancel_source)
        self.assertIn("return;", cancel_source)

    def test_research_continuous_orchestrator_ui_markers_exist(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-intent-panel"', html)
        self.assertIn('id="research-loop-panel"', html)
        self.assertIn('id="research-loop-status"', html)
        self.assertIn('id="research-plan-changes"', html)
        self.assertIn('id="research-event-timeline"', html)
        self.assertIn('id="research-resource-snapshots"', html)
        self.assertIn('id="research-dispatch-decisions"', html)
        self.assertIn('id="research-next-actions"', html)
        self.assertIn("data-research-probe", html)
        self.assertIn("data-research-monitor", html)
        self.assertIn("function monitorResearchProject", html)
        self.assertIn("/monitor", html)
        self.assertIn("data-research-schedule", html)
        self.assertIn("function renderResearchLoopStatus", html)
        self.assertIn("function renderResearchIntent", html)
        self.assertIn("function renderResearchPlanChanges", html)
        self.assertIn("function renderResearchEvents", html)
        self.assertIn("function renderResearchResources", html)
        self.assertIn("function renderResearchDispatchDecisions", html)
        self.assertIn("function renderResearchNextActions", html)
        self.assertIn("state.researchNextActions = data.next_actions || [];", html)
        self.assertIn("data-research-confirm-action", html)
        self.assertIn("data-research-confirm-action-id", html)
        self.assertIn("function confirmResearchAction", html)
        self.assertIn("/actions/confirm", html)
        self.assertIn("action_id: actionId", html)
        self.assertIn("state.researchActions = data.actions || [];", html)
        self.assertIn("pending_actions", html)
        self.assertIn('id="research-memory-panel"', html)
        self.assertIn('id="research-memory-summary"', html)
        self.assertIn("function renderResearchMemory", html)
        self.assertIn("completion_memory", html)
        self.assertIn("pending collections", html)
        self.assertIn("function loadResearchMemory", html)
        self.assertIn("state.researchMemory = data.memory || state.researchMemory || null;", html)
        self.assertIn("loop_status", html)
        self.assertIn("aris_workflow", html)
        self.assertIn("Loop Status", html)
        self.assertIn("ARIS Phase", html)
        self.assertIn("expected_deliverables", html)
        self.assertIn("blocked_by", html)
        self.assertIn("confirm_action_id", html)
        self.assertIn("action.confirmable", html)
        self.assertIn('data-research-loop-confirm-action', html)
        self.assertIn(
            "state.researchDispatchDecisions = data.dispatch_decisions || [];\n"
            "        state.researchNextActions = data.next_actions || [];\n"
            "        state.researchReadiness = data.readiness || state.researchReadiness || [];\n"
            "        state.researchShards = data.shards || state.researchShards;",
            html,
        )

    def test_research_followup_resource_preview_ui_markers_exist(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("function renderResearchResourcePreview", html)
        self.assertIn("resource_preview", html)
        self.assertIn("Resource fit", html)
        self.assertIn("research-resource-preview", html)
        self.assertIn("renderResearchResourcePreview(result.resource_preview)", html)
        self.assertRegex(
            html,
            r"@media \(max-width: 900px\)[\s\S]*?\.research-resource-preview-row \{\s+grid-template-columns: 1fr;",
        )

    def test_research_workspace_ui_markers_exist(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-workspace-panel"', html)
        self.assertIn('id="research-workspace-root"', html)
        self.assertIn('id="research-workspace-summary"', html)
        self.assertIn('id="research-snapshot-policy"', html)
        self.assertIn("data-research-save-workspace", html)
        self.assertIn("data-research-inspect-workspace", html)
        self.assertIn("data-research-create-snapshot", html)
        self.assertIn("function renderResearchWorkspace", html)
        self.assertIn("function saveResearchWorkspace", html)
        self.assertIn("function inspectResearchWorkspace", html)
        self.assertIn("function createResearchCodeSnapshot", html)

    def test_research_dataset_and_readiness_ui_markers_exist(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-dataset-panel"', html)
        self.assertIn('id="research-dataset-list"', html)
        self.assertIn('id="research-dataset-label"', html)
        self.assertIn('id="research-dataset-source-type"', html)
        self.assertIn('id="research-dataset-target-path"', html)
        self.assertIn('id="research-dataset-command"', html)
        self.assertIn('id="research-dataset-check-command"', html)
        self.assertIn('id="research-readiness-panel"', html)
        self.assertIn('id="research-readiness-list"', html)
        self.assertIn("data-research-save-dataset", html)
        self.assertIn("data-research-delete-dataset", html)
        self.assertIn("data-research-inspect-server", html)
        self.assertIn("data-research-prepare-server", html)
        self.assertIn("data-research-prepare-all", html)
        self.assertIn("function renderResearchDatasets", html)
        self.assertIn("function renderResearchReadiness", html)
        self.assertIn("function saveResearchDatasetPlan", html)
        self.assertIn("function deleteResearchDatasetPlan", html)
        self.assertIn("function loadResearchReadiness", html)
        self.assertIn("function inspectResearchServer", html)
        self.assertIn("/inspect", html)
        self.assertIn("function prepareResearchServer", html)
        self.assertIn("readiness-blocking-reasons", html)

    def test_research_probe_events_are_preserved_and_dispatch_separator_is_plain_ascii(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("state.researchEvents = data.events || state.researchEvents || [];", html)
        self.assertIn('.filter(Boolean).join(" | ")', html)
        self.assertIn('notes.join("; ")', html)
        self.assertNotIn("璺", html)

    def test_non_dialogue_events_are_grouped_in_chat_rendering(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("function renderEventDetailGroup", html)
        self.assertIn("event-detail-group", html)
        self.assertIn("function renderConversationWithDetails", html)
        self.assertIn("renderConversationWithDetails(messages)", html)

    def test_session_chat_loads_older_timeline_on_top_scroll(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("detailBefore", html)
        self.assertIn("detailHasMore", html)
        self.assertIn("async function loadOlderDetails", html)
        self.assertIn("&before=${encodeURIComponent(state.detailBefore)}", html)
        self.assertIn('els.sessionChat.addEventListener("scroll"', html)
        self.assertIn("els.sessionChat.scrollTop <= 48", html)

    def test_pending_screen_turns_have_background_reconciliation_refreshes(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("PENDING_DETAIL_REFRESH_DELAYS", html)
        self.assertIn("function schedulePendingDetailRefresh", html)
        self.assertIn("function transcriptHasResponseAfterUser", html)
        self.assertIn("schedulePendingDetailRefresh(key);", html)
        self.assertNotIn("transcriptHasAssistantAfterUser", html)

    def test_research_project_allows_only_one_mutating_request_at_a_time(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("researchProjectRequestInFlight", html)
        self.assertIn("function beginResearchProjectRequest(operation, projectId)", html)
        self.assertIn("function finishResearchProjectRequest(projectId)", html)
        self.assertIn("function renderResearchProjectRequestControls()", html)
        self.assertIn("renderResearchProjectRequestControls();", html)
        self.assertIn("if (researchProjectRequestBusy(projectId)) return false;", html)
        self.assertIn('if (!beginResearchProjectRequest("chat", projectId)) return;', html)
        self.assertIn('if (!beginResearchProjectRequest("confirm")) return;', html)
        self.assertIn('if (!beginResearchProjectRequest("prepare")) return;', html)
        self.assertIn('if (!beginResearchProjectRequest("probe")) return;', html)
        self.assertIn('if (!beginResearchProjectRequest("schedule")) return;', html)
        self.assertIn('if (!beginResearchProjectRequest("manager_approval")) return;', html)
        self.assertIn('error.status === 409 && error.detail === "research project request already in progress"', html)

    def test_completion_popup_can_repeat_after_session_runs_again(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("state.notifiedCompletedKeys.delete(key);", html)

    def test_claude_transcript_rows_are_normalized_for_chat_rendering(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("function transcriptPlatform(row)", html)
        self.assertIn('return "Claude";', html)
        self.assertIn("function messageBlockTypes(payload)", html)
        self.assertIn('item.type === "tool_use" || item.type === "tool_result"', html)
        self.assertIn("function renderToolBlock(block)", html)
        self.assertIn('type === "last-prompt"', html)
        self.assertIn('type === "permission-mode"', html)
        self.assertIn('type === "file-history-snapshot"', html)
        self.assertIn('type === "attachment"', html)
        self.assertIn('type === "ai-title"', html)

    def test_claude_thinking_blocks_are_collapsed_conversation_items(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("function transcriptMessages(row)", html)
        self.assertIn('kind: "system", label: "Thinking"', html)
        self.assertIn("flatMap((row) => transcriptMessages(row))", html)

    def test_literal_think_tags_are_split_from_claude_message_text(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("function splitThinkTagMessages(kind, label, text)", html)
        self.assertIn("<think>", html)
        self.assertIn("<\\/think>", html)
        self.assertIn("splitThinkTagMessages(dialogueKind, dialogueLabel, text)", html)

    def test_thinking_messages_render_as_standalone_collapsible_items(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn("function isStandaloneDetailMessage(message)", html)
        self.assertIn('message.label === "Thinking"', html)
        self.assertIn("renderChatMessage(message.kind, message.label, message.text)", html)

    def test_mobile_pairing_qr_opens_inside_main_app(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="open-mobile-pairing"', html)
        self.assertIn("Mobile QR", html)
        self.assertIn('id="mobile-pairing-panel"', html)
        self.assertIn('id="mobile-pairing-qr"', html)
        self.assertIn('aria-label="Mobile pairing QR"', html)
        self.assertIn('apiUrl(false, "/api/mobile/pairing")', html)
        self.assertIn("async function openMobilePairing()", html)
        self.assertIn("function closeMobilePairing()", html)
        self.assertIn('els.openMobilePairing.addEventListener("click", openMobilePairing)', html)
        self.assertIn('els.mobilePairingClose.addEventListener("click", closeMobilePairing)', html)


if __name__ == "__main__":
    unittest.main()
