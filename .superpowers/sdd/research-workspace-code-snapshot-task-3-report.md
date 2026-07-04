# Task 3 Report: Workspace and Snapshot API Endpoints

## What I implemented

- Added workspace API endpoints:
  - `GET /api/research/projects/{project_id}/workspace`
  - `POST /api/research/projects/{project_id}/workspace`
  - `POST /api/research/projects/{project_id}/workspace/inspect`
- Added code snapshot API endpoint:
  - `POST /api/research/projects/{project_id}/code-snapshots`
- Added server-side workspace payload helpers for resolving a research project, its bound local workspace, active code snapshot, and all project snapshots.
- Extended `POST /api/research/projects/chat` responses with:
  - `workspace`
  - `code_snapshot`
  - `code_snapshots`
- Kept the API layer thin by delegating local inspection and code snapshot creation to existing `agent_console.research` helpers.
- Preserved the beta constraint that local Windows paths are metadata only. The new fields are stored, inspected locally, and returned in API payloads, but are not injected into shard prompts, `remote_cwd`, dispatch launch commands, or Linux remote commands.

## RED test evidence

Command:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_workspace_endpoints_bind_and_inspect_local_root tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_endpoint_updates_project_and_chat_context -v
```

Result before implementation:

```text
FAILED (failures=2)
test_research_project_workspace_endpoints_bind_and_inspect_local_root ... FAIL
test_research_code_snapshot_endpoint_updates_project_and_chat_context ... FAIL
AssertionError: 404 != 200
```

The tests failed for the expected reason: the new workspace and snapshot routes did not exist yet.

## GREEN test evidence

Command:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_workspace_endpoints_bind_and_inspect_local_root tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_endpoint_updates_project_and_chat_context -v
```

Result after implementation:

```text
Ran 2 tests in 1.241s
OK
```

Additional syntax verification:

```bash
python -m compileall -q agent_console tests
```

Result: exit code 0.

## Files changed

- `agent_console/server.py`
- `tests/agent_console/test_server.py`
- `.superpowers/sdd/research-workspace-code-snapshot-task-3-report.md`

## Self-review findings

- Route behavior matches the brief's required interfaces and payload shape.
- Missing `local_root` returns HTTP 400 for workspace bind/inspect.
- Creating a code snapshot without a project returns HTTP 404, and without a local workspace returns HTTP 409.
- `ValueError` from snapshot validation is mapped to HTTP 400.
- Project chat remains continuous and backward compatible: existing response fields are unchanged, with workspace/snapshot fields added.
- Local workspace metadata is not passed into shard prompts, remote working directories, dispatch launch commands, or SSH command execution paths.

## Concerns

- None.

## Review Fix: Scoped Workspace Events

- Removed `local_root` from `workspace_bound` event payloads; the workspace API payload still returns `workspace.local_root` as local workspace metadata.
- Changed code snapshot creation so `create_code_snapshot(...)` and `save_code_snapshot(...)` complete before appending `code_snapshot_created`.
- Preserved `created_by_event_id` by generating the event id before snapshot creation and appending the matching event only on success.
- Added focused tests for both review findings while preserving the Task 3 endpoint coverage.

RED command:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_workspace_endpoints_bind_and_inspect_local_root tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_endpoint_updates_project_and_chat_context tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_failure_does_not_persist_success_event -v
```

RED output:

```text
test_research_project_workspace_endpoints_bind_and_inspect_local_root (tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_workspace_endpoints_bind_and_inspect_local_root) ... FAIL
test_research_code_snapshot_endpoint_updates_project_and_chat_context (tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_endpoint_updates_project_and_chat_context) ... ok
test_research_code_snapshot_failure_does_not_persist_success_event (tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_failure_does_not_persist_success_event) ... FAIL

======================================================================
FAIL: test_research_project_workspace_endpoints_bind_and_inspect_local_root (tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_workspace_endpoints_bind_and_inspect_local_root)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "C:\Users\bihao\Desktop\claude-fleet\.worktrees\agent-console\tests\agent_console\test_server.py", line 902, in test_research_project_workspace_endpoints_bind_and_inspect_local_root
    self.assertEqual(events[0].payload, {"workspace_id": "ws-current"})
AssertionError: {'local_root': 'C:\\Users\\bihao\\AppData\\[57 chars]ent'} != {'workspace_id': 'ws-current'}
- {'local_root': 'C:\\Users\\bihao\\AppData\\Local\\Temp\\tmpo6p4xf6y\\repo',
-  'workspace_id': 'ws-current'}
? ^

+ {'workspace_id': 'ws-current'}
? ^


======================================================================
FAIL: test_research_code_snapshot_failure_does_not_persist_success_event (tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_failure_does_not_persist_success_event)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "C:\Users\bihao\Desktop\claude-fleet\.worktrees\agent-console\tests\agent_console\test_server.py", line 981, in test_research_code_snapshot_failure_does_not_persist_success_event
    self.assertNotIn("code_snapshot_created", [event.type for event in events])
AssertionError: 'code_snapshot_created' unexpectedly found in ['workspace_bound', 'code_snapshot_created']

----------------------------------------------------------------------
Ran 3 tests in 1.230s

FAILED (failures=2)
```

GREEN command:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_workspace_endpoints_bind_and_inspect_local_root tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_endpoint_updates_project_and_chat_context tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_failure_does_not_persist_success_event -v
```

GREEN output:

```text
test_research_project_workspace_endpoints_bind_and_inspect_local_root (tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_workspace_endpoints_bind_and_inspect_local_root) ... ok
test_research_code_snapshot_endpoint_updates_project_and_chat_context (tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_endpoint_updates_project_and_chat_context) ... ok
test_research_code_snapshot_failure_does_not_persist_success_event (tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_failure_does_not_persist_success_event) ... ok

----------------------------------------------------------------------
Ran 3 tests in 1.388s

OK
```

## Re-review Fix: Path-free Workspace Inspection Events

- Replaced `inspection_error` in `workspace_inspected` event payloads with path-free `inspection_ok`.
- Kept `workspace.inspection_error` in the workspace API response and `LocalWorkspace` metadata.
- Added a focused missing-local-path regression test that verifies the API response still exposes the inspection error while persisted `workspace_inspected` event payloads omit both `inspection_error` and the local path string.
- Re-ran prior Task 3 focused tests to preserve the earlier `workspace_bound` and failed snapshot event fixes.

RED command:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_workspace_inspected_event_omits_local_inspection_error -v
```

RED output:

```text
test_research_workspace_inspected_event_omits_local_inspection_error (tests.agent_console.test_server.AgentConsoleServerTests.test_research_workspace_inspected_event_omits_local_inspection_error) ... FAIL

AssertionError: 'inspection_error' unexpectedly found in {'dirty': False, 'git_branch': None, 'git_commit': None, 'git_remote': None, 'inspection_error': 'local_root does not exist: C:\\Users\\bihao\\AppData\\Local\\Temp\\tmptp1mz9w6\\missing-repo', 'workspace_id': 'ws-current'}

FAILED (failures=1)
```

GREEN command:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_workspace_endpoints_bind_and_inspect_local_root tests.agent_console.test_server.AgentConsoleServerTests.test_research_workspace_inspected_event_omits_local_inspection_error tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_endpoint_updates_project_and_chat_context tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_failure_does_not_persist_success_event -v
```

GREEN output:

```text
test_research_project_workspace_endpoints_bind_and_inspect_local_root (tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_workspace_endpoints_bind_and_inspect_local_root) ... ok
test_research_workspace_inspected_event_omits_local_inspection_error (tests.agent_console.test_server.AgentConsoleServerTests.test_research_workspace_inspected_event_omits_local_inspection_error) ... ok
test_research_code_snapshot_endpoint_updates_project_and_chat_context (tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_endpoint_updates_project_and_chat_context) ... ok
test_research_code_snapshot_failure_does_not_persist_success_event (tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_failure_does_not_persist_success_event) ... ok

----------------------------------------------------------------------
Ran 4 tests in 1.502s

OK
```
