# Intelligent Research Resource Binding Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Automatically bind each research project to suitable existing server code, datasets, and environments, while asking in the primary conversation only when matching is ambiguous.

**Architecture:** Add persistent versioned project-server bindings and a deterministic candidate scorer over bounded server inventories. Feed only candidate IDs to the ARIS Manager, validate every decision locally, and make prepare consume accepted bindings. Keep absent local datasets as a normal server-side `existing` or `download_required` state.

**Tech Stack:** Python 3, FastAPI, Paramiko/OpenSSH, HTML/CSS/vanilla JavaScript, unittest/pytest.

## Global Constraints

- Do not initialize or modify the user's original local project folder.
- Never require a dataset to exist locally or include datasets in code snapshots.
- Never overwrite a user-owned remote code or dataset directory.
- Codex may choose only opaque candidate IDs from the latest bounded inventory.
- Local metadata work is automatic; remote reads and writes retain the existing permission model.
- Preserve existing Git and managed snapshot compatibility and all current uncommitted work.
- Do not commit unless the user explicitly requests it.

---

### Task 1: Persistent Binding Model And Deterministic Matcher

**Files:**
- Create: `agent_console/resource_binding.py`
- Modify: `agent_console/research.py`
- Test: `tests/agent_console/test_resource_binding.py`
- Test: `tests/agent_console/test_research.py`

**Interfaces:**
- Produces: `ProjectServerBinding`, `ResourceCandidate`, and `ResourceCandidatePacket` dataclasses.
- Produces: `build_resource_candidate_packet(project, workspace, snapshot, dataset_plans, inventory, previous_binding=None) -> ResourceCandidatePacket`.
- Produces: `select_deterministic_binding(packet, previous_binding=None) -> ProjectServerBinding`.
- Produces: `load_project_server_bindings(project_id=None, path=None)` and `save_project_server_binding(binding, path=None)`.

- [ ] **Step 1: Write failing model tests** for round-trip persistence, monotonic binding version, inventory revision, dataset `download_required`, and stale status.
- [ ] **Step 2: Run** `python -m pytest tests/agent_console/test_resource_binding.py tests/agent_console/test_research.py -k 'binding or candidate' -q` and verify failures are caused by missing interfaces.
- [ ] **Step 3: Implement models and state persistence** with statuses `needs_inventory`, `needs_inspection`, `needs_confirmation`, `accepted`, `stale`, and `failed`.
- [ ] **Step 4: Write failing matcher tests** covering exact managed/Git identity, normalized project name, ambiguous ties, no local dataset, existing remote dataset, `download_required`, and Conda environment preference.
- [ ] **Step 5: Implement bounded deterministic scoring.** Candidate IDs must hash inventory revision, kind, and canonical candidate path. Paths never come from model output.
- [ ] **Step 6: Run focused tests** and keep existing state loading backward compatible.

### Task 2: Binding API, Project Memory, And ARIS Context

**Files:**
- Modify: `agent_console/server.py`
- Modify: `agent_console/research.py`
- Test: `tests/agent_console/test_server.py`
- Test: `tests/agent_console/test_research.py`

**Interfaces:**
- Produces: `GET /api/research/projects/{project_id}/bindings`.
- Produces: `POST /api/research/projects/{project_id}/bindings/recompute`.
- Extends: `build_research_project_memory(..., server_inventories, resource_bindings)`.
- Extends: `_build_aris_manager_prompt` with bounded binding candidate IDs and evidence.

- [ ] **Step 1: Write failing API tests** for no inventory, high-confidence accepted binding, ambiguity, idempotent recompute, and selected server filtering.
- [ ] **Step 2: Run focused API tests** and verify expected route/model failures.
- [ ] **Step 3: Implement binding payload helpers and endpoints.** Recompute persists project events and supersedes stale pending binding actions.
- [ ] **Step 4: Write failing memory/prompt tests** proving inventories, binding status, and opaque candidate IDs are present while arbitrary raw model-selected paths are rejected.
- [ ] **Step 5: Extend project memory and ARIS prompt**, keeping packets bounded to top candidates per resource kind.
- [ ] **Step 6: Run research and server focused suites.**

### Task 3: Conversational Confirmation And Binding-Aware Preparation

**Files:**
- Modify: `agent_console/research.py`
- Modify: `agent_console/server.py`
- Modify: `agent_console/collectors/ssh.py`
- Test: `tests/agent_console/test_config_ssh.py`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- Adds action: `confirm_resource_binding` with candidate IDs, expected binding version, and expected inventory revision.
- Extends: existing action confirmation route to accept a listed binding choice and return HTTP 409 on stale versions.
- Extends: `_prepare_research_project_server` to require and consume accepted binding modes.
- Changes: `deploy_ssh_managed_snapshot` to create-only versioned managed targets with ownership/hash verification.

- [ ] **Step 1: Write failing confirmation tests** for inline pending choice, successful acceptance, invented candidate rejection, stale confirmation conflict, and superseded action cancellation.
- [ ] **Step 2: Implement confirmation action creation and deterministic validation.** No server write occurs during confirmation.
- [ ] **Step 3: Write failing preparation tests** for `reuse_existing`, `managed_deploy`, `inspect_needed` rejection, and absent-local-dataset acceptance.
- [ ] **Step 4: Write failing SSH deployment tests** for versioned create-only paths, matching-owned reuse, and mismatched/unowned collision refusal.
- [ ] **Step 5: Implement binding-aware prepare and versioned deployment.** Existing code reuse must use a validated fingerprint; managed deploy fingerprints after extraction.
- [ ] **Step 6: Run SSH and preparation suites.**

### Task 4: Simple-View Binding Status And Inline Choices

**Files:**
- Modify: `agent_console/static/index.html`
- Test: `tests/agent_console/test_static_ui.py`

**Interfaces:**
- Consumes binding rows returned in project payloads.
- Renders compact selected code, dataset state/path, environment, confidence, and stale/confirmation status.
- Reuses the primary chat pending-action container for `confirm_resource_binding` choices.

- [ ] **Step 1: Write a failing static UI test** requiring binding status in simple view and explicit binding choices in primary chat.
- [ ] **Step 2: Add bilingual compact rendering** without adding mandatory manual fields.
- [ ] **Step 3: Add choice confirmation behavior** using candidate IDs and expected versions from the pending action.
- [ ] **Step 4: Run** `python -m unittest tests.agent_console.test_static_ui`.
- [ ] **Step 5: Run the Node JavaScript parse check** against the inline script.

### Task 5: End-To-End Verification

**Files:**
- No new production files.

- [ ] **Step 1: Run** `python -m pytest -q`.
- [ ] **Step 2: Run** `git diff --check` and inspect the intended diff without discarding existing changes.
- [ ] **Step 3: Run a temporary no-Git/no-local-dataset smoke test** and verify the matcher chooses server-side existing or `download_required` data without touching the local folder.
- [ ] **Step 4: Restart the local 7880 service only after confirming no active local overnight session or research shard.**
- [ ] **Step 5: Opt-in read-only probe and match `bb12121`**, verify likely `ProAssist-ours`, `proassist`, and server-side dataset candidates, and do not dispatch or modify a remote task.
- [ ] **Step 6: Verify simple view and browser console**, leaving the research terminal open for user testing.
