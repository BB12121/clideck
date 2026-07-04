# Research Workspace Code Snapshot Final Fix 2 Report

## Fix Summary

- Aligned API-written dirty patch files with `CodeSnapshot.dirty_patch_path` by sharing the model helper's logical path convention: `projects/<slug-project-id>/patches/<snapshot-id>.patch`.
- Preserved relative, non-local `dirty_patch_path` metadata and kept local paths out of code snapshot/event payloads.
- Made new workspace ids collision-resistant while preserving `workspace_id("current") == "ws-current"`.
- Made workspace persistence and lookup project-owned, so projects with colliding slugs cannot overwrite or read each other's local workspace metadata.
- Redacted tracked SDD report paths that exposed local Windows/temp paths.

## RED Evidence

Command:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_git_plus_patch_records_resolvable_slug_path_for_non_slug_project_id tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_workspace_endpoints_keep_slug_collision_projects_separate -v
```

Result before implementation:

```text
FAILED (failures=2)
recorded dirty patch is missing: <temp-path>\runs\projects\KV-Cache-Project\patches\<snapshot>.patch
AssertionError: 'ws-a-b' == 'ws-a-b'
```

## GREEN Evidence

Focused command:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_git_plus_patch_records_resolvable_slug_path_for_non_slug_project_id tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_workspace_endpoints_keep_slug_collision_projects_separate -v
```

Result:

```text
Ran 2 tests in 1.138s
OK
```

Required suites:

```bash
python -m unittest tests.agent_console.test_research -v
python -m unittest tests.agent_console.test_server -v
```

Results:

```text
tests.agent_console.test_research: Ran 39 tests, OK
tests.agent_console.test_server: Ran 94 tests, OK
```

## Files Changed

- `agent_console/research.py`
- `agent_console/server.py`
- `tests/agent_console/test_server.py`
- `.superpowers/sdd/research-workspace-code-snapshot-task-3-report.md`
- `.superpowers/sdd/research-workspace-code-snapshot-final-fix-2-report.md`

## Concerns

- None.
