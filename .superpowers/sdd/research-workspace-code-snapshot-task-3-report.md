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
