# Local Research Controller Execution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the persistent ARIS Manager into a permission-controlled local Codex research agent for lightweight workspace work while preserving CliDeck-managed server experiment orchestration.

**Architecture:** Store local-controller permissions separately from research-run and server permissions. Translate them into native Codex app-server `sandboxPolicy`, `approvalPolicy`, `cwd`, and `outputSchema` fields on every normal and recovery turn. Keep the structured final response as the reconciliation boundary, record bounded local-work summaries, and continue routing remote experiments through existing CliDeck actions.

**Tech Stack:** Python 3.13, FastAPI, dataclasses and JSON persistence, Codex app-server JSON-RPC v2, vanilla HTML/CSS/JavaScript, `unittest`/`pytest`.

## Global Constraints

- Preserve every existing uncommitted change in `codex/research-terminal-beta`; do not reset or discard files.
- Do not stage or commit during this execution because the user has not requested a commit and the worktree already contains substantial uncommitted work.
- New projects default to `workspace_write/on_request`; migrated projects default to `read_only/on_request`.
- `workspace_write` uses only the resolved selected workspace as a declared writable root and excludes both temporary-root defaults.
- `read_only` and `workspace_write` disable shell network access; `full_access` is explicitly advisory with respect to server-only routing.
- Missing or invalid local workspaces must never resume a persistent thread without an explicit `cwd`.
- Every manager and recovery turn receives an immutable policy snapshot and the complete output schema.
- Research-run permission profiles and per-server permission ceilings remain unchanged.
- Server jobs remain structured CliDeck actions; the local controller must not directly SSH or launch remote work.

---

## File Structure

- `agent_console/research.py`: controller permission enums, project fields, schema migration, and persistence validation.
- `agent_console/app_server.py`: native Codex app-server turn option transport.
- `agent_console/server.py`: effective policy resolution, settings API locking, manager turn/recovery integration, output-schema reconciliation, and local-work events.
- `agent_console/static/index.html`: bilingual controller access and approval controls with active-turn behavior.
- `tests/agent_console/test_research.py`: model and migration coverage.
- `tests/agent_console/test_app_server.py`: exact JSON-RPC payload coverage.
- `tests/agent_console/test_server.py`: API, locking, turn lifecycle, recovery, reconciliation, and current-project rollout coverage.
- `tests/agent_console/test_static_ui.py`: static UI contract and bilingual copy coverage.

---

### Task 1: Persist Controller Permissions With Conservative Migration

**Files:**
- Modify: `agent_console/research.py`
- Test: `tests/agent_console/test_research.py`

**Interfaces:**
- Produces: `ARIS_MANAGER_ACCESS_MODES`, `ARIS_MANAGER_APPROVAL_POLICIES`, `RESEARCH_STATE_SCHEMA_VERSION`.
- Produces: `ResearchProject.aris_manager_access_mode: str` and `ResearchProject.aris_manager_approval_policy: str`.
- Produces: `migrate_research_state(data: dict[str, Any]) -> dict[str, Any]`.
- Adds `controller_permission_migrated` to `EVENT_TYPES`.

- [ ] **Step 1: Write failing model and migration tests**

Add tests that demonstrate new projects and old serialized projects have different defaults:

```python
def test_research_project_controller_permissions_round_trip(self):
    project = ResearchProject(
        id="current",
        title="Current",
        aris_manager_access_mode="full_access",
        aris_manager_approval_policy="never",
    )
    loaded = ResearchProject.from_dict(project.to_dict())
    self.assertEqual(loaded.aris_manager_access_mode, "full_access")
    self.assertEqual(loaded.aris_manager_approval_policy, "never")

def test_load_research_state_migrates_existing_projects_conservatively(self):
    with tempfile.TemporaryDirectory() as tmp:
        state_path = Path(tmp) / "state.json"
        state_path.write_text(json.dumps({
            "projects": [{"id": "legacy", "title": "Legacy"}],
        }), encoding="utf-8")
        state = load_research_state(state_path)
    project = state["projects"][0]
    self.assertEqual(state["schema_version"], RESEARCH_STATE_SCHEMA_VERSION)
    self.assertEqual(project["aris_manager_access_mode"], "read_only")
    self.assertEqual(project["aris_manager_approval_policy"], "on_request")
    events = state["events"]["legacy"]
    self.assertEqual(sum(row["type"] == "controller_permission_migrated" for row in events), 1)
```

Add invalid enum tests for both fields.

- [ ] **Step 2: Run the focused tests and verify RED**

Run:

```powershell
python -m pytest -q tests/agent_console/test_research.py -k "controller_permissions or migrates_existing_projects"
```

Expected: failures because the fields, constants, and migration do not exist.

- [ ] **Step 3: Implement enums, fields, and idempotent migration**

Add constants:

```python
RESEARCH_STATE_SCHEMA_VERSION = 2
ARIS_MANAGER_ACCESS_MODES = {"read_only", "workspace_write", "full_access"}
ARIS_MANAGER_APPROVAL_POLICIES = {"untrusted", "on_request", "never"}
```

Add new-project defaults to `ResearchProject`, validate them in `from_dict`, and implement a pure idempotent migration:

```python
def migrate_research_state(data: dict[str, Any]) -> dict[str, Any]:
    state = dict(data)
    if int(state.get("schema_version") or 1) >= RESEARCH_STATE_SCHEMA_VERSION:
        return state
    projects = [dict(row) for row in state.get("projects", []) if isinstance(row, dict)]
    events = dict(state.get("events") or {})
    for row in projects:
        project_id = str(row.get("id") or "").strip()
        if not project_id:
            continue
        migrated = False
        if "aris_manager_access_mode" not in row:
            row["aris_manager_access_mode"] = "read_only"
            migrated = True
        if "aris_manager_approval_policy" not in row:
            row["aris_manager_approval_policy"] = "on_request"
            migrated = True
        if migrated:
            project_events = [dict(item) for item in events.get(project_id, []) if isinstance(item, dict)]
            event_id = f"migration-controller-permissions-{project_id}"
            if all(item.get("id") != event_id for item in project_events):
                project_events.append(ProjectEvent(
                    id=event_id,
                    project_id=project_id,
                    run_id=row.get("active_run_id"),
                    type="controller_permission_migrated",
                    source="state_migration",
                    payload={"access_mode": "read_only", "approval_policy": "on_request"},
                ).to_dict())
            events[project_id] = project_events
    state["projects"] = projects
    state["events"] = events
    state["schema_version"] = RESEARCH_STATE_SCHEMA_VERSION
    return state
```

Call it from `load_research_state`; ensure `write_research_state` always writes `schema_version`.

- [ ] **Step 4: Run focused and persistence tests**

Run:

```powershell
python -m pytest -q tests/agent_console/test_research.py
```

Expected: all `test_research.py` tests pass and migration remains idempotent across repeated loads.

---

### Task 2: Transport Native Codex Turn Policies

**Files:**
- Modify: `agent_console/app_server.py`
- Test: `tests/agent_console/test_app_server.py`

**Interfaces:**
- Extends: `CodexAppServerClient.start_turn(..., approval_policy=None, sandbox_policy=None, output_schema=None)`.
- Produces exact `turn/start` keys: `cwd`, `approvalPolicy`, `sandboxPolicy`, `outputSchema`.

- [ ] **Step 1: Write a failing exact-payload test**

```python
def test_start_turn_sends_cwd_permissions_sandbox_and_output_schema(self):
    client = CodexAppServerClient()
    schema = {"type": "object", "required": ["assistant_summary"]}
    sandbox = {
        "type": "workspaceWrite",
        "writableRoots": ["C:/research/project"],
        "networkAccess": False,
        "excludeTmpdirEnvVar": True,
        "excludeSlashTmp": True,
    }
    with (
        patch.object(client, "_ensure_started"),
        patch.object(client, "request", return_value={"turn": {"id": "turn-1"}}) as request,
    ):
        client.start_turn(
            "thread-1",
            "inspect",
            cwd="C:/research/project",
            approval_policy="on-request",
            sandbox_policy=sandbox,
            output_schema=schema,
            resume=False,
        )
    self.assertEqual(request.call_args.args[1]["cwd"], "C:/research/project")
    self.assertEqual(request.call_args.args[1]["approvalPolicy"], "on-request")
    self.assertEqual(request.call_args.args[1]["sandboxPolicy"], sandbox)
    self.assertEqual(request.call_args.args[1]["outputSchema"], schema)
```

- [ ] **Step 2: Run the test and verify RED**

Run:

```powershell
python -m pytest -q tests/agent_console/test_app_server.py::CodexAppServerClientTests::test_start_turn_sends_cwd_permissions_sandbox_and_output_schema
```

Expected: `TypeError` for the new keyword arguments.

- [ ] **Step 3: Implement optional turn fields without changing old callers**

Extend `start_turn` and add only non-`None` values:

```python
if cwd:
    turn_params["cwd"] = cwd
if approval_policy is not None:
    turn_params["approvalPolicy"] = approval_policy
if sandbox_policy is not None:
    turn_params["sandboxPolicy"] = dict(sandbox_policy)
if output_schema is not None:
    turn_params["outputSchema"] = dict(output_schema)
```

Do not add `permissions`, because named permission profiles cannot be combined with `sandboxPolicy`.

- [ ] **Step 4: Run all app-server tests**

Run:

```powershell
python -m pytest -q tests/agent_console/test_app_server.py
```

Expected: all app-server tests pass, including existing model/effort and resume behavior.

---

### Task 3: Add Locked PATCH-Style Controller Settings

**Files:**
- Modify: `agent_console/research.py`
- Modify: `agent_console/server.py`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- Produces: `_research_manager_effective_policy(project, workspace) -> dict[str, Any]`.
- Extends: `POST /api/research/projects/{project_id}/manager/settings` with `access_mode`, `approval_policy`, and `confirm_privileged`.
- Produces: `manager_settings_updated` event.
- Adds `manager_settings_updated` to `EVENT_TYPES`.

- [ ] **Step 1: Write failing policy and API tests**

Add table-driven policy tests:

```python
def test_research_manager_effective_policy_maps_workspace_write(self):
    project = ResearchProject(
        id="current",
        title="Current",
        aris_manager_access_mode="workspace_write",
        aris_manager_approval_policy="on_request",
    )
    workspace = LocalWorkspace(id="ws-current", project_id="current", local_root=str(Path.cwd()))
    policy = server._research_manager_effective_policy(project, workspace)
    self.assertEqual(policy["approval_policy"], "on-request")
    self.assertEqual(policy["sandbox_policy"]["type"], "workspaceWrite")
    self.assertFalse(policy["sandbox_policy"]["networkAccess"])
    self.assertTrue(policy["sandbox_policy"]["excludeTmpdirEnvVar"])
    self.assertTrue(policy["sandbox_policy"]["excludeSlashTmp"])
    self.assertEqual(policy["sandbox_policy"]["writableRoots"], [str(Path.cwd().resolve())])
```

Add endpoint tests proving:

```python
response = client.post(
    "/api/research/projects/current/manager/settings",
    json={"access_mode": "workspace_write"},
)
self.assertEqual(response.json()["project"]["aris_manager_access_mode"], "workspace_write")
self.assertEqual(response.json()["project"]["aris_manager_model"], "gpt-5.6-sol")
```

Also test that `full_access` or `never` returns 400 without `confirm_privileged: true`, invalid enums return 400, and the event is written once.

- [ ] **Step 2: Run focused tests and verify RED**

Run:

```powershell
python -m pytest -q tests/agent_console/test_server.py -k "effective_policy or manager_settings"
```

Expected: missing helper, missing fields, and privileged confirmation failures.

- [ ] **Step 3: Implement effective policy resolution**

Resolve and validate an existing absolute directory before returning a policy:

```python
def _research_manager_effective_policy(project, workspace):
    if workspace is None:
        raise ValueError("select a valid local project before using the Codex controller")
    root = Path(workspace.local_root).expanduser().resolve(strict=True)
    if not root.is_absolute() or not root.is_dir():
        raise ValueError("selected local project must be an existing absolute directory")
    approval = {"untrusted": "untrusted", "on_request": "on-request", "never": "never"}[
        project.aris_manager_approval_policy
    ]
    if project.aris_manager_access_mode == "read_only":
        sandbox = {"type": "readOnly", "networkAccess": False}
    elif project.aris_manager_access_mode == "workspace_write":
        sandbox = {
            "type": "workspaceWrite",
            "writableRoots": [str(root)],
            "networkAccess": False,
            "excludeTmpdirEnvVar": True,
            "excludeSlashTmp": True,
        }
    else:
        sandbox = {"type": "dangerFullAccess"}
    return {"cwd": str(root), "approval_policy": approval, "sandbox_policy": sandbox}
```

- [ ] **Step 4: Implement locked presence-based settings updates**

Decorate the endpoint with `_serialize_research_manager_project_request`, reload the project inside the lock, and update only payload keys that are present. Preserve model and effort when omitted. Require `confirm_privileged is True` if the resulting access is `full_access` or approval is `never`. Append:

```python
ProjectEvent(
    id=project_event_id(),
    project_id=saved.id,
    run_id=saved.active_run_id,
    type="manager_settings_updated",
    source="settings",
    subject_id=saved.id,
    payload={
        "access_mode": saved.aris_manager_access_mode,
        "approval_policy": saved.aris_manager_approval_policy,
    },
)
```

The existing mobile-auth middleware remains the privileged endpoint authentication boundary.

- [ ] **Step 5: Add a stale-project race regression test**

Patch `save_research_project` or invoke reconciliation with a stale object, then assert a newer settings value survives because reconciliation reloads and writes only manager thread fields. The expected final access mode is the newer API value.

- [ ] **Step 6: Run server settings tests**

Run:

```powershell
python -m pytest -q tests/agent_console/test_server.py -k "manager_settings or effective_policy or stale_project"
```

Expected: all focused tests pass.

---

### Task 4: Apply Immutable Policies To Normal And Recovery Turns

**Files:**
- Modify: `agent_console/server.py`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- Extends: `_send_local_codex_app_server_prompt(..., approval_policy, sandbox_policy, output_schema)`.
- Produces: `_aris_manager_output_schema(run_id: str) -> dict[str, Any]`.
- Records immutable policy keys in `manager_turn_started.payload`.

- [ ] **Step 1: Write failing normal-turn and missing-workspace tests**

Assert `_run_aris_manager_planner` calls `start_turn` with:

```python
{
    "cwd": resolved_workspace,
    "approval_policy": "on-request",
    "sandbox_policy": {
        "type": "workspaceWrite",
        "writableRoots": [resolved_workspace],
        "networkAccess": False,
        "excludeTmpdirEnvVar": True,
        "excludeSlashTmp": True,
    },
    "output_schema": server._aris_manager_output_schema(run.id),
    "resume": False,
}
```

For a missing/deleted workspace, assert no thread resume/start call occurs and the returned error contains `select a valid local project`.

- [ ] **Step 2: Write a failing recovery-snapshot test**

Create a failed `manager_turn_started` event with a recorded `read_only/untrusted` policy, update the project to `full_access/never`, invoke context recovery, and assert the recovery `start_turn` still receives the recorded `readOnly` sandbox and `untrusted` approval.

- [ ] **Step 3: Run the focused lifecycle tests and verify RED**

Run:

```powershell
python -m pytest -q tests/agent_console/test_server.py -k "manager_turn_policy or recovery_policy or invalid_workspace"
```

Expected: policies are absent from current calls and recovery uses mutable project settings.

- [ ] **Step 4: Implement the actual JSON output schema**

Create a JSON Schema separate from the human-readable example envelope. Require `assistant_summary`, `manager_stage`, `workflow_phase`, `workflow_gate`, `resource_binding_decisions`, `plan_operations`, and `actions`; add bounded optional `local_work`:

```python
"local_work": {
    "type": ["object", "null"],
    "properties": {
        "summary": {"type": "string", "maxLength": 2000},
        "files_changed": {"type": "array", "maxItems": 50, "items": {"type": "string", "maxLength": 300}},
        "checks_run": {"type": "array", "maxItems": 30, "items": {"type": "string", "maxLength": 500}},
        "next_remote_work": {"type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 160}},
    },
    "additionalProperties": False,
}
```

- [ ] **Step 5: Pass policy and schema on every turn**

Extend `_send_local_codex_app_server_prompt`, `_run_aris_manager_planner`, and the context-recovery call. Record these exact event payload fields:

```python
"controller_policy": {
    "access_mode": project.aris_manager_access_mode,
    "approval_policy": project.aris_manager_approval_policy,
    "cwd": effective["cwd"],
    "sandbox_policy": effective["sandbox_policy"],
    "app_server_approval_policy": effective["approval_policy"],
}
```

Recovery reads this object from the original started event and refuses to recover if its `cwd` is no longer valid.

- [ ] **Step 6: Update prompts for local work and remote routing**

Bootstrap and incremental prompts must say the controller may inspect, edit, and run bounded local checks under its current Codex policy. They must also say GPU training, large data work, long jobs, and parallel experiments become structured shards/actions, with `full_access` explicitly advisory.

- [ ] **Step 7: Run manager lifecycle tests**

Run:

```powershell
python -m pytest -q tests/agent_console/test_server.py -k "aris_manager or manager_turn or recovery"
```

Expected: all selected tests pass with the existing persistent thread behavior intact.

---

### Task 5: Reconcile Only The Terminal Final Assistant Item And Record Local Work

**Files:**
- Modify: `agent_console/research.py`
- Modify: `agent_console/server.py`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- Adds event type: `manager_local_work`.
- Adds `manager_local_work` to `EVENT_TYPES`.
- Produces: `_validated_manager_local_work(payload: Any) -> dict[str, Any] | None`.
- Produces: one idempotent local-work event per `(thread_id, turn_id)`.

- [ ] **Step 1: Write failing malicious-output and local-work tests**

Construct terminal `thread/read` state containing:

1. A command/tool item with JSON that looks like a valid manager envelope.
2. An earlier assistant item with a valid envelope.
3. A final assistant item with the intended envelope and `local_work`.

Assert only item 3 changes project state. Add traversal input such as `../secret.txt` and assert it is rejected rather than stored.

- [ ] **Step 2: Run the focused reconciliation tests and verify RED**

Run:

```powershell
python -m pytest -q tests/agent_console/test_server.py -k "terminal_final_item or manager_local_work or envelope_shaped"
```

Expected: current timeline scanning accepts an earlier/system parseable payload and no local-work event exists.

- [ ] **Step 3: Select one terminal final assistant item**

Replace multi-row timeline parsing for the target turn with a helper that reads terminal `items`, filters `agentMessage`/`assistantMessage`, and chooses the last item with non-empty text. Timeline remains display-only. Parse and reconcile that one item once.

- [ ] **Step 4: Validate and persist local-work summaries**

Normalize relative POSIX-style paths with `PurePosixPath`; reject absolute paths and any `..` part. Bound fields to the output-schema limits. Emit:

```python
ProjectEvent(
    id=f"manager-local-work-{hashlib.sha256(f'{thread_id}\0{turn_id}'.encode()).hexdigest()[:24]}",
    project_id=project.id,
    run_id=run.id,
    type="manager_local_work",
    source="codex_controller",
    subject_id=turn_id,
    payload={
        "thread_id": thread_id,
        "turn_id": turn_id,
        "reported": local_work,
        "verified": False,
    },
)
```

Skip insertion when that deterministic event id already exists.

- [ ] **Step 5: Reload latest project before reconciliation writes**

Inside the existing per-project lock, reload the current project and update only fields produced by the manager turn. Preserve controller access, approval, model, and effort settings from the latest row.

- [ ] **Step 6: Run all reconciliation and server tests**

Run:

```powershell
python -m pytest -q tests/agent_console/test_server.py
```

Expected: all server tests pass and duplicate reconciliation produces one manager event and one local-work event.

---

### Task 6: Add Bilingual Dynamic Controller Permission Controls

**Files:**
- Modify: `agent_console/static/index.html`
- Test: `tests/agent_console/test_static_ui.py`

**Interfaces:**
- Adds elements: `research-manager-access-mode`, `research-manager-approval-policy`.
- Extends: `saveResearchManagerSettings(overrides)` with presence-based fields and privileged confirmation.

- [ ] **Step 1: Write failing static UI contract tests**

Assert the HTML contains:

```python
self.assertIn('id="research-manager-access-mode"', html)
self.assertIn('value="read_only"', html)
self.assertIn('value="workspace_write"', html)
self.assertIn('value="full_access"', html)
self.assertIn('id="research-manager-approval-policy"', html)
self.assertIn('value="on_request"', html)
self.assertIn('value="never"', html)
self.assertIn('research.controllerAccess', html)
self.assertIn('research.fullAccessWarning', html)
```

Also assert both controls call `saveResearchManagerSettings` and are not disabled merely because `manager.active` is true.

- [ ] **Step 2: Run the static tests and verify RED**

Run:

```powershell
python -m pytest -q tests/agent_console/test_static_ui.py -k "manager or controller"
```

Expected: missing controls and translations.

- [ ] **Step 3: Add compact controls next to model and effort**

Use selects rather than free-form text:

```html
<label class="field-label">
  <span data-i18n="research.controllerAccess">Controller access</span>
  <select class="field" id="research-manager-access-mode">
    <option value="read_only" data-i18n="research.controllerReadOnly">Read only</option>
    <option value="workspace_write" data-i18n="research.controllerWorkspaceWrite">Workspace write</option>
    <option value="full_access" data-i18n="research.controllerFullAccess">Full access</option>
  </select>
</label>
```

Add the approval select and concise English/Chinese translations. Keep the controls visible in simplified mode because they are essential interaction settings.

- [ ] **Step 4: Extend state, rendering, and PATCH payloads**

Render values from `state.researchProject`. Model and effort may remain disabled during active turns; access and approval controls remain enabled unless no project or a settings request is already saving. Send only changed keys. For `full_access` or `never`, call `window.confirm(t("research.fullAccessWarning"))`; on acceptance include `confirm_privileged: true`, and on cancellation restore the previous value.

- [ ] **Step 5: Run UI tests**

Run:

```powershell
python -m pytest -q tests/agent_console/test_static_ui.py
```

Expected: all static UI tests pass in both language contracts.

---

### Task 7: Roll Out To The Current Project And Verify End To End

**Files:**
- No source files beyond previous tasks.
- Runtime state changes only through the public settings API.

**Interfaces:**
- Applies explicit settings to project `ai-bddb1094`.
- Verifies service at `http://127.0.0.1:7880/agent-console/`.

- [ ] **Step 1: Run the complete automated suite**

Run:

```powershell
python -m pytest -q
python -m py_compile agent_console/research.py agent_console/app_server.py agent_console/server.py
git diff --check
```

Expected: zero failures, zero compile errors, and no diff-check errors.

- [ ] **Step 2: Restart only the local Uvicorn service**

Confirm the manager has no active turn, stop the process listening on port 7880, and restart:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 7880 --log-level info
```

Redirect stdout/stderr to a new timestamped file under `%TEMP%\clideck-agent-console`. Do not stop remote screen sessions.

- [ ] **Step 3: Explicitly upgrade the approved current project**

Call:

```http
POST /agent-console/api/research/projects/ai-bddb1094/manager/settings
Content-Type: application/json

{
  "access_mode": "workspace_write",
  "approval_policy": "on_request"
}
```

Expected: response project contains `workspace_write/on_request`, and one `manager_settings_updated` event records the explicit change.

- [ ] **Step 4: Browser-verify settings and conversation continuity**

In simplified and advanced modes verify:

- Existing chat history remains visible.
- Access shows Workspace write and approval shows On request.
- Changing a permission while idle persists after reload.
- Controls remain editable during a simulated active manager state and indicate the change applies next turn.
- No layout overlap occurs on desktop or mobile-width viewports.

- [ ] **Step 5: Run one real local-analysis turn**

Send a non-mutating request such as:

```text
Read the local project files and summarize the current architecture, experiment entry points, and existing research directions. Do not start a server experiment yet.
```

Expected evidence:

- App-server timeline contains local file/search tool activity.
- Final assistant response is reconciled through the output schema.
- No server shard is dispatched.
- The persistent manager thread id remains unchanged.

- [ ] **Step 6: Validate remote routing with a planning-only request**

Send:

```text
Plan a GPU experiment for the strongest direction and assign it to an eligible research server, but do not dispatch until the structured action is ready.
```

Expected: a server shard/action appears, no local training command runs, and the shard working directory resolves to the accepted `/root/ProAssist-ours` binding.

- [ ] **Step 7: Inspect logs and final worktree state**

Check the newest Uvicorn stdout/stderr logs for traceback or HTTP 5xx, confirm the page returns HTTP 200, and run:

```powershell
git status --short
```

Expected: only intended source/test/spec/plan changes plus the user's pre-existing uncommitted files; nothing is staged or committed.
