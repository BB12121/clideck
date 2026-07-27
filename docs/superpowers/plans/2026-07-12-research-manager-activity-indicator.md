# Research Manager Activity Indicator Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show a reliable transient activity message in the research chat while the ARIS Manager is running, awaiting structured-plan reconciliation, or waiting for permission.

**Architecture:** Derive a small activity view model from existing manager payloads plus project-scoped transient request/reconcile state. Render it after persisted chat messages and route permission waiting to the existing approval panel. No fake chat messages or backend schema changes are introduced.

**Tech Stack:** Vanilla HTML/CSS/JavaScript in `agent_console/static/index.html`, Python `unittest` static UI coverage, Node.js syntax verification, pytest.

## Global Constraints

- Preserve every existing uncommitted change in `codex/research-terminal-beta`.
- Do not stage or commit files in this implementation session.
- Do not modify or stop running research jobs.
- Keep the feature available in simple view and retain the existing send-to-interrupt behavior.
- Decorative animation must honor `prefers-reduced-motion` and must not be announced by assistive technology.

---

### Task 1: Activity State Derivation And Continuity

**Files:**
- Modify: `agent_console/static/index.html`
- Test: `tests/agent_console/test_static_ui.py`

**Interfaces:**
- Produces: `researchManagerActivityState()` returning `null` or `{ key, kind, labelKey, thinking, approvalId }`.
- Produces: `setResearchPendingReconcile(projectId, manager)` and `clearResearchPendingReconcile(projectId)` for project-and-turn-scoped continuity.
- Consumes: `state.researchProjectId`, `state.researchSendingProjectId`, `state.researchManagerPendingReconcile`, `state.researchArisManager`, and `state.researchManagerApprovals`.

- [ ] **Step 1: Write the failing static behavior contract**

Add a test that requires the helper names, project-scoped state fields, status precedence branches, and all clear call sites:

```python
def test_research_chat_derives_project_scoped_manager_activity(self):
    html = STATIC_HTML.read_text(encoding="utf-8")
    self.assertIn("function researchManagerActivityState", html)
    self.assertIn("researchSendingProjectId", html)
    self.assertIn("researchManagerPendingReconcile", html)
    self.assertIn('manager.status === "pending_reconcile"', html)
    self.assertIn("clearResearchPendingReconcile(projectId)", html)
```

- [ ] **Step 2: Run the focused test and confirm it fails**

Run: `python -m unittest tests.agent_console.test_static_ui.StaticUiTests.test_research_chat_derives_project_scoped_manager_activity -v`

Expected: FAIL because the activity helper and scoped state do not exist.

- [ ] **Step 3: Add minimal scoped state and pure derivation**

Add state fields and helpers following this precedence:

```javascript
const approvals = Array.isArray(manager.approvals)
  ? manager.approvals
  : (Array.isArray(state.researchManagerApprovals) ? state.researchManagerApprovals : []);
if (approvals.length) return { kind: "approval", thinking: false, approvalId: approvals[0].id };
if (pendingForSelectedProject || manager.status === "pending_reconcile") {
  return { kind: "reconcile", thinking: true };
}
if (sendingForSelectedProject || manager.active || manager.active_turn_id) {
  return { kind: "running", thinking: true };
}
return null;
```

Capture `projectId` at send time, set `researchSendingProjectId`, ignore response writes when the selected project changed, and clear the sending ID only when it still belongs to that request. Set pending reconciliation only from an explicit `pending_reconcile` response. Clear it on successful reconciliation, interruption, explicit fallback/error, and same-project reset/deletion.

- [ ] **Step 4: Run the focused test and nearby research UI tests**

Run: `python -m unittest tests.agent_console.test_static_ui.StaticUiTests.test_research_chat_derives_project_scoped_manager_activity tests.agent_console.test_static_ui.StaticUiTests.test_research_project_chat_is_primary_beta_workflow -v`

Expected: PASS.

### Task 2: Transient Chat Message And Approval Navigation

**Files:**
- Modify: `agent_console/static/index.html`
- Test: `tests/agent_console/test_static_ui.py`

**Interfaces:**
- Consumes: `researchManagerActivityState()` from Task 1.
- Produces: `renderResearchManagerActivity(activity)` and `openResearchManagerApproval()`.

- [ ] **Step 1: Write the failing rendering and accessibility contract**

```python
def test_research_chat_renders_accessible_manager_activity(self):
    html = STATIC_HTML.read_text(encoding="utf-8")
    self.assertIn("function renderResearchManagerActivity", html)
    self.assertIn('role="status"', html)
    self.assertIn('aria-live="polite"', html)
    self.assertIn('aria-hidden="true"', html)
    self.assertIn("data-research-open-manager-approval", html)
    self.assertIn("@media (prefers-reduced-motion: reduce)", html)
```

- [ ] **Step 2: Run the rendering test and confirm it fails**

Run: `python -m unittest tests.agent_console.test_static_ui.StaticUiTests.test_research_chat_renders_accessible_manager_activity -v`

Expected: FAIL because the transient row does not exist.

- [ ] **Step 3: Implement the transient row and stable live region**

Append the transient activity after persisted messages in `renderResearchRunChat()`. Reuse the existing dots with `aria-hidden="true"`; add localized labels for running, reconcile, permission waiting, and review permissions. Preserve the existing activity DOM node when its `data-activity-key` is unchanged so periodic rerenders do not retrigger the live region.

Add scoped styles for activity text and approval state. In reduced-motion mode, set `.thinking-dots span { animation: none; transform: none; }`.

- [ ] **Step 4: Implement permission navigation**

On `data-research-open-manager-approval`, call `setResearchViewMode("full")`, reveal operations as needed, scroll `#research-manager-panel` into view, and focus its first `[data-research-manager-approval]` button after rendering.

- [ ] **Step 5: Run focused and complete verification**

Run:

```powershell
python -m unittest tests.agent_console.test_static_ui -v
@'
const fs = require('fs');
const html = fs.readFileSync('agent_console/static/index.html', 'utf8');
const scripts = [...html.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/gi)].map((m) => m[1]);
for (const source of scripts) new Function(source);
'@ | node -
python -m pytest -q
git diff --check
```

Expected: static UI tests pass, JavaScript parses, the full suite passes, and `git diff --check` reports no errors.

- [ ] **Step 6: Verify in the running browser without disturbing research jobs**

Reload `http://127.0.0.1:7880/agent-console/`. Verify immediate sending animation, continuing active/reconcile state after refresh, permission navigation from simple view, removal after completion/interruption, project-switch isolation, and reduced-motion computed style. Do not submit remote experiment actions solely for UI testing.
