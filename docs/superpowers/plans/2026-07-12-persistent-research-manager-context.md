# Persistent Research Manager Context Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make each project's ARIS manager a durable Codex conversation that bootstraps once, sends compact incremental turns, and recovers once from context exhaustion without persisting planner boilerplate.

**Architecture:** CliDeck remains the authoritative project and action store. The app-server transport reports whether it created, resumed, or recreated a thread; that result selects a bounded bootstrap or incremental prompt. Terminal turn state is normalized in-process and reconciliation uses durable project events plus a project lock to make recovery and delivery idempotent.

**Tech Stack:** Python, FastAPI, Codex app-server JSON-RPC, unittest/pytest, vanilla JavaScript UI.

## Global Constraints

- Preserve current permission, action confirmation, dispatch, and candidate-ID validation behavior.
- Cap user message text in manager prompts at 8,000 characters and total serialized prompts at 40,000 characters.
- Exclude credentials, environment variables, dataset contents, and raw filesystem paths from compact candidate projections.
- Retry `contextWindowExceeded` at most once per source user event.
- Do not persist an assistant message until a real manager summary or terminal error exists.
- The concurrency guarantee is in-process for the current single-worker Uvicorn deployment.

---

### Task 1: Bounded Bootstrap And Incremental Prompts

**Files:**
- Modify: `agent_console/server.py`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- Produces: `_build_aris_manager_bootstrap_prompt(...)`, `_build_aris_manager_turn_prompt(...)`, canonical state snapshots, field-level delta helpers, and deterministic compact state helpers.
- Consumes: existing project memory, workflow state, readiness, bindings, and resource candidates.

- [ ] **Step 1: Write failing prompt tests**

Add tests proving bootstrap contains stable ARIS instructions, incremental prompts omit those instructions and historical memory/timeline, unchanged state sends no repeated snapshot fields, changed state sends only field-level deltas, candidate lists are deterministic top-three projections without raw paths, and both prompt shapes are at most 40,000 characters.

- [ ] **Step 2: Run the prompt tests and verify RED**

Run: `python -m pytest tests/agent_console/test_server.py -k "manager_prompt or compact_manager" -q`

Expected: FAIL because the split prompt builders and bounded projection do not exist.

- [ ] **Step 3: Implement compact prompt builders**

Build one canonical compact state object with capped scalar fields, sorted/capped collections, a deterministic digest, a recursive field-level delta, and the existing response schema. Persist the canonical snapshot in each turn-start event and raise a visible local error before `turn/start` if the serialized prompt cannot fit 40,000 characters.

- [ ] **Step 4: Run prompt tests and verify GREEN**

Run: `python -m pytest tests/agent_console/test_server.py -k "manager_prompt or compact_manager" -q`

Expected: PASS.

### Task 2: Transport Outcome And Pending Chat Semantics

**Files:**
- Modify: `agent_console/app_server.py`
- Modify: `agent_console/server.py`
- Modify: `agent_console/research.py`
- Test: `tests/agent_console/test_app_server.py`
- Test: `tests/agent_console/test_server.py`
- Test: `tests/agent_console/test_research.py`

**Interfaces:**
- Produces: a `created | resumed | recreated` transport mode and `manager_turn_started` events tied to an exact source user event.
- Consumes: stored project thread IDs and the compact prompt builders from Task 1.

- [ ] **Step 1: Write failing transport and chat tests**

Test existing-thread resume, missing-thread recreation, prompt selection by real transport outcome, exact turn-start event fields, project-wide ordinary-turn serialization/busy behavior, and pending chat responses that persist only the user message.

- [ ] **Step 2: Run targeted tests and verify RED**

Run: `python -m pytest tests/agent_console/test_app_server.py tests/agent_console/test_server.py tests/agent_console/test_research.py -k "transport or manager_turn_started or pending_controller" -q`

Expected: FAIL on absent outcome/events and the currently persisted placeholder assistant message.

- [ ] **Step 3: Implement transport outcome and event persistence**

Serialize the complete project chat handler with a per-project lock. Attempt resume for stored UUID threads, recreate only for invalid/not-found session failures, reject a second active turn, choose bootstrap only for create/recreate, and append `manager_turn_started` with source event, prompt kind, canonical snapshot/digest, thread, turn, message, and retry count.

- [ ] **Step 4: Stop persisting pending assistant placeholders**

Return `manager.status=pending_reconcile` for the frontend activity bubble while leaving chat history unchanged until reconciliation has a real result.

- [ ] **Step 5: Run targeted tests and verify GREEN**

Run: `python -m pytest tests/agent_console/test_app_server.py tests/agent_console/test_server.py tests/agent_console/test_research.py -k "transport or manager_turn_started or pending_controller" -q`

Expected: PASS.

### Task 3: Terminal State Normalization

**Files:**
- Modify: `agent_console/app_server.py`
- Test: `tests/agent_console/test_app_server.py`

**Interfaces:**
- Produces: `terminal_turn(thread_id, turn_id) -> dict | None` backed by a bounded per-process cache and `read_turn(thread_id, turn_id)` backed by `thread/read(includeTurns=true)`.
- Consumes: standalone app-server `error` notifications and `turn/completed` envelopes.

- [ ] **Step 1: Write failing notification tests**

Add exact standalone-error and completed-turn context error fixtures plus a successful/interrupted terminal fixture.

- [ ] **Step 2: Run tests and verify RED**

Run: `python -m pytest tests/agent_console/test_app_server.py -k "terminal_turn or context_window" -q`

Expected: FAIL because terminal states are not normalized.

- [ ] **Step 3: Implement normalization**

Extract thread ID, turn ID, status, message, JSON-RPC code, and `codexErrorInfo`; clear active turns while retaining a bounded terminal cache independently of the notification timeline. On cache miss, read persisted rollout history with `thread/read(includeTurns=true)` and normalize the exact requested turn.

- [ ] **Step 4: Run tests and verify GREEN**

Run: `python -m pytest tests/agent_console/test_app_server.py -k "terminal_turn or context_window" -q`

Expected: PASS.

### Task 4: Idempotent Reconciliation And Context Recovery

**Files:**
- Modify: `agent_console/server.py`
- Modify: `agent_console/research.py`
- Test: `tests/agent_console/test_server.py`
- Test: `tests/agent_console/test_research.py`

**Interfaces:**
- Produces: durable `manager_turn_failed`, `manager_recovery_claimed`, and `manager_restarted` events.
- Consumes: exact `manager_turn_started` records and terminal state from Task 3.

- [ ] **Step 1: Write failing recovery tests**

Test one rollover/retry for `contextWindowExceeded`, exact source-message reuse, repeated reconciliation idempotence keyed by thread/turn rather than summary text, one set of patch/action/chat side effects, second-failure chat delivery, and post-restart exact turn recovery through `thread/read`.

- [ ] **Step 2: Run recovery tests and verify RED**

Run: `python -m pytest tests/agent_console/test_server.py -k "manager_recovery or context_window or terminal_manager" -q`

Expected: FAIL because durable recovery events and rollover are absent.

- [ ] **Step 3: Implement the project transaction lock**

Use one per-project reentrant lock around reconcile, failure persistence, recovery claim, new thread/turn creation, patch/action/binding updates, and final chat delivery.

- [ ] **Step 4: Implement one-shot recovery and honest terminal errors**

Reload the exact start event under the lock, persist the claim before external effects, bootstrap one fresh thread with the original source message, and persist one user-facing failure message if retry is disallowed or fails again.

- [ ] **Step 5: Run recovery tests and verify GREEN**

Run: `python -m pytest tests/agent_console/test_server.py tests/agent_console/test_research.py -k "manager_recovery or context_window or terminal_manager" -q`

Expected: PASS.

### Task 5: Regression And Live Verification

**Files:**
- Verify: `agent_console/static/index.html`
- Verify: all changed Python modules and tests.

**Interfaces:**
- Consumes: all previous tasks.
- Produces: a live persistent manager conversation with correct activity and error states.

- [ ] **Step 1: Run the focused manager suite**

Run: `python -m pytest tests/agent_console/test_app_server.py tests/agent_console/test_server.py tests/agent_console/test_research.py tests/agent_console/test_static_ui.py -q`

Expected: PASS.

- [ ] **Step 2: Run the full regression suite**

Run: `python -m pytest -q`

Expected: PASS with no regressions in desktop startup, SSH, mobile, or LAN behavior.

- [ ] **Step 3: Run static checks**

Run: JavaScript parse check for `agent_console/static/index.html`, followed by `git diff --check`.

Expected: both commands succeed.

- [ ] **Step 4: Reload the local service and verify in the in-app browser**

Open `http://127.0.0.1:7880/agent-console/`, send two manager turns in one project, and verify the first is bootstrap, the second is incremental, the activity indicator remains transient, and the final reply appears exactly once.
