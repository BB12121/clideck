# Unified ARIS Overnight Controller Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make overnight mode autonomously continue the same persistent ARIS Manager conversation and execute only reconciled manager actions.

**Architecture:** Replace the rule-engine-driven overnight tick with a small state machine over the existing persistent manager APIs. The worker reconciles an active turn, consumes pending action-ledger entries, or starts one incremental autonomous continuation turn; durable events claim completed manager rounds so restarts and polls are idempotent.

**Tech Stack:** Python 3.13, FastAPI, dataclasses, Codex app-server, unittest/pytest.

## Global Constraints

- Keep one persistent `aris_manager_thread_id` per project.
- Do not append synthetic overnight prompts as user chat messages.
- Do not execute `loop_engine.standard_actions` as scientific instructions.
- Do not allow overnight `plan_followups` to use `fallback_template`.
- Waiting polls and worker exceptions do not increment scientific iterations.
- Preserve all existing uncommitted branch work.

---

### Task 1: Start Or Resume The Persistent Manager

**Files:**
- Modify: `agent_console/server.py:5491-5622`
- Test: `tests/agent_console/test_server.py:465-550`

**Interfaces:**
- Consumes: `_run_aris_manager_planner(app, project, run, event, message, enabled=True)`.
- Produces: `_start_overnight_manager_turn(app, project, run, session) -> tuple[str, str | None]` where status is `started` or `failed`.

- [ ] **Step 1: Write a failing test**

Replace the direct gate-action expectation with a fake app-server test that gives the project a valid local workspace and an existing manager thread. Assert one incremental turn starts on that exact thread, no rule-engine action executes, no fake user message is appended, and `iteration` remains zero.

- [ ] **Step 2: Verify RED**

Run: `pytest tests/agent_console/test_server.py::AgentConsoleServerTests::test_research_overnight_tick_starts_same_aris_manager_without_rule_actions -q`

Expected: FAIL because `_run_overnight_tick` executes injected `standard_actions` and never calls the manager planner.

- [ ] **Step 3: Implement the minimal continuation path**

Add an `overnight_manager_turn_requested` project event and pass this bounded message to the existing planner:

```python
message = (
    "Continue this same research conversation autonomously. Review the newest authoritative "
    "project state and evidence, then return the next ARIS plan and CliDeck actions. "
    "Do not wait for the user to say continue."
)
```

Persist only the manager event, project thread/turn IDs, and a waiting tick. Do not call `generate_plan_patch_from_event` or read `standard_actions`.

- [ ] **Step 4: Verify GREEN**

Run the focused test and expect PASS.

### Task 2: Reconcile One Scientific Round And Consume Ledger Actions

**Files:**
- Modify: `agent_console/server.py:4437-4614`
- Modify: `agent_console/server.py:5491-5622`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- Consumes: `_reconcile_research_manager`, `_deliver_reconciled_manager_summary`, `load_project_actions`.
- Produces: `_pending_overnight_actions(app, project) -> list[ResearchAction]` and durable `overnight_manager_round_completed` events keyed by session/thread/turn.

- [ ] **Step 1: Write failing tests**

Add tests proving:

```python
assert waiting_session.iteration == 0
assert reconciled_session.iteration == 1
assert completed_action.status == "completed"
assert next_poll_does_not_recount_same_turn
```

The completed fake manager response must contain a structured envelope with one `monitor` action. Assert the action is created by normal reconciliation and then executed from the persistent ledger.

- [ ] **Step 2: Verify RED**

Run both new test node IDs. Expected: FAIL because overnight never reconciles manager turns or loads ledger actions.

- [ ] **Step 3: Implement the state transitions**

Order each tick as follows:

```python
if active_or_unreconciled_manager_turn:
    reconcile_or_wait()
elif pending_action_ledger_entries:
    execute_bounded_actions()
else:
    start_autonomous_manager_turn()
```

Append `overnight_manager_round_completed` before incrementing the iteration. Repeated polls for the same turn see the durable claim and do not increment again.

- [ ] **Step 4: Verify GREEN**

Run the focused overnight tests and expect PASS.

### Task 3: Prohibit Heuristic Scientific Follow-Ups Overnight

**Files:**
- Modify: `agent_console/server.py:6534-6573`
- Modify: `agent_console/server.py:5491-5622`
- Test: `tests/agent_console/test_server.py:6747-7040`

**Interfaces:**
- Consumes: manager action payload `plan_operations`.
- Produces: deterministic failed action when overnight execution lacks a manager plan, without creating shards.

- [ ] **Step 1: Write a failing regression test**

Create a pending `plan_followups` action with no manager `plan_operations`, execute it through the overnight action consumer, and assert no patch/shard is created and no result reports `fallback_template`.

- [ ] **Step 2: Verify RED**

Expected: FAIL because `_confirm_plan_followups_action` currently calls `_followup_plan_patch_from_analysis`.

- [ ] **Step 3: Add the overnight guard**

The overnight consumer validates `plan_followups` before `_execute_research_chat_action`. Missing manager operations mark the action failed with `ARIS Manager plan_operations are required for overnight follow-up planning`. Legacy manual confirmation remains unchanged in this slice.

- [ ] **Step 4: Verify GREEN**

Run manager follow-up tests plus the new overnight guard test and expect PASS.

### Task 4: Serialize Worker And Verify Compatibility

**Files:**
- Modify: `agent_console/server.py:377-396`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- Consumes: `_research_manager_project_lock(project_id)`.
- Produces: non-blocking serialized overnight transitions that skip a busy project.

- [ ] **Step 1: Write a lock regression test**

Hold the project lock, run one monitor pass/helper, and assert `_run_overnight_tick` is not called. Release the lock and assert the next due pass can run.

- [ ] **Step 2: Implement lock acquisition**

Acquire the same project lock before reloading and advancing a session; release it in `finally`. Keep `research_overnight_busy` as an additional same-process session guard.

- [ ] **Step 3: Run focused verification**

Run: `pytest tests/agent_console/test_server.py -q`

Expected: all server tests pass.

- [ ] **Step 4: Run full verification**

Run: `pytest -q`

Expected: complete suite passes with no new failures.

- [ ] **Step 5: Runtime smoke**

Restart the local service only when no overnight session is active. Start a short test session and verify timeline order: manager turn started -> manager reconciled -> manager action completed -> next manager turn started, all on one thread.
