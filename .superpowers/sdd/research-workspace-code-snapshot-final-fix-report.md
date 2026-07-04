# Research Workspace Code Snapshot Final Fix Report

## Fix Summary

- `create_code_snapshot` now re-inspects `workspace.local_root` at snapshot time and builds snapshot metadata from the fresh Git state.
- Dirty patch creation now uses the fresh Git root, writes raw patch bytes, and hashes exactly the written bytes.
- `CodeSnapshot.dirty_patch_path` is stored as a logical relative path: `projects/<project-id>/patches/<snapshot-id>.patch`.
- The code snapshot API no longer composes a path from `_research_runs_dir(app)` when it is unset; `patches_dir=None` lets the model helper use its default.
- Workspace binding clears `active_code_snapshot_id` so a rebound workspace does not retain an old active snapshot.

## Scope Guardrails

- Kept this slice to Git metadata plus optional dirty patch only.
- Did not add dataset prep, remote setup shards, readiness scheduling, automatic dispatch, or full workspace sync.
- Kept local paths in `LocalWorkspace.local_root` and workspace API responses only.
- Did not insert local paths into project event payloads, shard prompts, remote CWDs, dispatch commands, or SSH commands.

## RED Evidence

Command:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_create_code_snapshot_reinspects_workspace_before_snapshot tests.agent_console.test_research.ResearchModelPersistenceTests.test_create_code_snapshot_dirty_patch_hashes_written_bytes_and_stores_logical_path -v
```

Result:

```text
FAILED (failures=2)
test_create_code_snapshot_reinspects_workspace_before_snapshot ... FAIL
AssertionError: stale commit != fresh commit
test_create_code_snapshot_dirty_patch_hashes_written_bytes_and_stores_logical_path ... FAIL
AssertionError: True is not false
```

Command:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_endpoint_uses_default_patches_dir_when_runs_dir_unset tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_workspace_rebind_clears_active_code_snapshot -v
```

Result:

```text
FAILED (failures=2)
test_research_code_snapshot_endpoint_uses_default_patches_dir_when_runs_dir_unset ... FAIL
AssertionError: 500 != 200
test_research_project_workspace_rebind_clears_active_code_snapshot ... FAIL
AssertionError: 'snap-current-...' is not None
```

## GREEN Evidence

Focused command:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_create_code_snapshot_reinspects_workspace_before_snapshot tests.agent_console.test_research.ResearchModelPersistenceTests.test_create_code_snapshot_dirty_patch_hashes_written_bytes_and_stores_logical_path -v
```

Result:

```text
Ran 2 tests in 1.809s
OK
```

Focused command:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_endpoint_uses_default_patches_dir_when_runs_dir_unset tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_workspace_rebind_clears_active_code_snapshot -v
```

Result:

```text
Ran 2 tests in 2.079s
OK
```

Broader command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Result:

```text
Ran 39 tests in 4.122s
OK
```

Broader command:

```bash
python -m unittest tests.agent_console.test_server -v
```

Result:

```text
Ran 92 tests in 8.396s
OK
```

## Files Changed

- `agent_console/research.py`
- `agent_console/server.py`
- `tests/agent_console/test_research.py`
- `tests/agent_console/test_server.py`
- `.superpowers/sdd/research-workspace-code-snapshot-final-fix-report.md`

## Concerns

- None.
