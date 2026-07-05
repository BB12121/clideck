# Research Remote Prep Slices 2-3 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add Dataset Plans plus Server Readiness and setup shard preparation for Research Terminal Beta.

**Architecture:** Extend the existing JSON-backed research state with `DatasetPlan` and `ServerReadiness` records. Keep dataset movement declarative and Linux-side, generate auditable setup shards that prepare one server for one project, and keep automatic dispatch off. Existing project chat and static UI receive dataset/readiness context without changing the stable dashboard or mobile flows.

**Tech Stack:** Python dataclasses, FastAPI, JSON state files, static HTML/CSS/JS, Python `unittest`.

## Global Constraints

- Research Terminal remains a beta entry inside the existing CliDeck app.
- Local Windows project paths are stored only as local workspace metadata and must never be inserted into remote Linux commands.
- Code sync uses Git metadata plus optional dirty patch; do not add full workspace sync.
- Datasets are materialized on Linux servers, not uploaded from the control machine.
- Dataset secret values are not stored in project state.
- Setup shards are suggestions/preparation records first; no automatic dispatch is added.
- Existing dashboard, host management, mobile LAN pairing, QR pairing, research server CRUD, dispatch, collect, and artifact exclusion behavior must continue to pass tests.

---

## File Structure

- Modify `agent_console/research.py`: add dataset/readiness models, validation helpers, persistence helpers, setup prompt/shard creation, setup artifact readiness updates, and setup report artifact patterns.
- Modify `agent_console/server.py`: add dataset APIs, readiness APIs, prepare endpoints, chat response context, and setup collect readiness updates.
- Modify `agent_console/static/index.html`: add Dataset Plans and Server Readiness panels inside Research Terminal Beta operations.
- Modify `tests/agent_console/test_research.py`: model, validation, persistence, setup prompt, and readiness update tests.
- Modify `tests/agent_console/test_server.py`: dataset endpoint, prepare endpoint, chat context, and collect-readiness endpoint tests.
- Modify `tests/agent_console/test_static_ui.py`: static marker tests for new UI controls.

---

### Task 1: DatasetPlan Model and Persistence

- [ ] Write failing tests for dataset plan round trip, Linux path validation, command validation, and project dataset ids.
- [ ] Implement `DatasetPlan`, `dataset_plan_id`, `dataset_plan_from_payload`, `load_dataset_plans`, `save_dataset_plan`, and `delete_dataset_plan`.
- [ ] Preserve existing state keys when dataset plans are saved.
- [ ] Run focused model tests.
- [ ] Commit the model slice.

### Task 2: DatasetPlan API and Chat Context

- [ ] Write failing server tests for dataset CRUD endpoints and project chat dataset context.
- [ ] Add `GET/POST/DELETE /api/research/projects/{project_id}/datasets`.
- [ ] Update project records so `dataset_plan_ids` tracks active plans.
- [ ] Include `dataset_plans` in project chat responses.
- [ ] Run focused server tests.
- [ ] Commit the API slice.

### Task 3: ServerReadiness Model and Setup Shards

- [ ] Write failing tests for readiness persistence, stale snapshot behavior, setup shard prompt content, and Windows path exclusion.
- [ ] Implement `ServerReadiness`, readiness persistence helpers, setup shard id/prompt builders, and setup shard creation.
- [ ] Add setup report artifact patterns.
- [ ] Run focused model tests.
- [ ] Commit the readiness/setup model slice.

### Task 4: Prepare Endpoints and Setup Collection

- [ ] Write failing server tests for readiness listing, single-server prepare, all-server prepare, and setup status collection.
- [ ] Add `GET /readiness`, `POST /servers/{server_id}/prepare`, and `POST /prepare`.
- [ ] Keep prepare endpoints suggestion-only: create setup shards and readiness records, but do not dispatch.
- [ ] Update readiness when collecting `setup/status.json`.
- [ ] Run focused server tests.
- [ ] Commit the prepare endpoint slice.

### Task 5: Beta UI Panels

- [ ] Write failing static marker tests for Dataset Plans and Server Readiness UI.
- [ ] Add panels, state, render functions, API functions, and click handlers.
- [ ] Keep UI compact and consistent with existing Research Terminal panes.
- [ ] Run static UI tests.
- [ ] Commit the UI slice.

### Task 6: Compatibility Verification

- [ ] Run `python -m unittest tests.agent_console.test_research -v`.
- [ ] Run `python -m unittest tests.agent_console.test_server -v`.
- [ ] Run `python -m unittest tests.agent_console.test_static_ui -v`.
- [ ] Run `python -m pytest tests/agent_console/test_start_scripts.py -q`.
- [ ] Run `python -m unittest discover -s tests/agent_console -v`.
- [ ] Run `python -m py_compile agent_console/research.py agent_console/server.py agent_console/collectors/ssh.py`.
- [ ] Run mobile checks if the Python suite exposes regressions near shared app startup.

## Self-Review

- Spec coverage: Implements Slice 2 and Slice 3 from the accepted remote prep design. Readiness-aware experiment scheduling remains Slice 4.
- Placeholder scan: No TBD/TODO placeholders remain in this plan.
- Type consistency: `DatasetPlan.id` is tracked by `ResearchProject.dataset_plan_ids`; `ServerReadiness.last_setup_shard_id` points to a `ResearchShard.id`; setup shards use phase `setup`.
