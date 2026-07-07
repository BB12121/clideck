import unittest
from pathlib import Path


STATIC_HTML = Path(__file__).resolve().parents[2] / "agent_console" / "static" / "index.html"


class StaticUiTests(unittest.TestCase):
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

    def test_research_project_chat_is_primary_beta_workflow(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-project-chat"', html)
        self.assertIn('id="research-project-message"', html)
        self.assertIn('id="research-orchestration-mode"', html)
        self.assertIn("Describe where to push this research project next", html)
        self.assertIn("data-research-project-send", html)
        self.assertIn("data-research-operations-toggle", html)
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
        self.assertNotIn("路", html)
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
