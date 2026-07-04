# Task 2 Report: Local Git Inspection and Snapshot Creation

## What I Implemented

- Added `inspect_workspace_path(project_id: str, local_root: str) -> LocalWorkspace`.
- Added local Git inspection for root, remote, branch, commit, and dirty status.
- Added conservative inspection errors for missing, non-directory, and non-Git paths.
- Added `create_code_snapshot(project_id: str, workspace: LocalWorkspace, sync_policy: str = "git_only", patches_dir: Path | None = None, created_by_event_id: str | None = None) -> CodeSnapshot`.
- Added local dirty patch creation for `git_plus_patch` snapshots using `git diff --binary HEAD`.
- Added SHA-256 hashing for written dirty patches.
- Added focused tests for Git inspection, dirty patch snapshot creation, and non-Git error recording.

## RED Test Evidence

Command:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_inspect_workspace_path_reads_git_state tests.agent_console.test_research.ResearchModelPersistenceTests.test_create_code_snapshot_writes_dirty_patch_when_requested tests.agent_console.test_research.ResearchModelPersistenceTests.test_inspect_workspace_path_records_error_for_non_git_directory -v
```

Result:

```text
FAILED (errors=3)
ImportError: cannot import name 'create_code_snapshot' from 'agent_console.research'
```

This failed for the expected missing-interface reason before production code was added.

## GREEN Test Evidence

Focused command:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_inspect_workspace_path_reads_git_state tests.agent_console.test_research.ResearchModelPersistenceTests.test_create_code_snapshot_writes_dirty_patch_when_requested tests.agent_console.test_research.ResearchModelPersistenceTests.test_inspect_workspace_path_records_error_for_non_git_directory -v
```

Result:

```text
Ran 3 tests in 1.331s
OK
```

Broader regression command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Result:

```text
Ran 36 tests in 1.636s
OK
```

## Files Changed

- `agent_console/research.py`
- `tests/agent_console/test_research.py`
- `.superpowers/sdd/research-workspace-code-snapshot-task-2-report.md`

## Self-Review Findings

- Scope stayed local to Git inspection and local dirty patch creation.
- No API endpoints, UI, remote sync, dataset prep, automatic dispatch, or server setup shards were added.
- Local Windows paths are stored only as `LocalWorkspace` / `CodeSnapshot` metadata and are not inserted into remote Linux commands.
- Dirty patches are written locally only.
- `inspect_workspace_path` returns a `LocalWorkspace` with `inspection_error` instead of raising for non-Git directories.
- `create_code_snapshot` validates project ownership, sync policy, remote, and commit before creating a snapshot.
- The dirty patch test captures file existence and text before `TemporaryDirectory` cleanup so it verifies the local file while it still exists.

## Concerns

- None.

## Review Fix: Reject Untracked Dirty Files

### Fix Summary

- Added an explicit `git status --porcelain` check inside `create_code_snapshot(..., sync_policy="git_plus_patch")` before writing a dirty patch.
- `git_plus_patch` now raises `ValueError("git_plus_patch cannot capture untracked files")` when porcelain status includes `??` untracked files, avoiding an empty or incomplete patch snapshot.
- Added a regression test proving an untracked-only workspace is dirty after inspection and is rejected by `create_code_snapshot`.
- Preserved tracked-file dirty patch behavior.

### Test Command And Output

Command:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_inspect_workspace_path_reads_git_state tests.agent_console.test_research.ResearchModelPersistenceTests.test_create_code_snapshot_writes_dirty_patch_when_requested tests.agent_console.test_research.ResearchModelPersistenceTests.test_inspect_workspace_path_records_error_for_non_git_directory tests.agent_console.test_research.ResearchModelPersistenceTests.test_create_code_snapshot_rejects_untracked_dirty_files -v
```

Output:

```text
test_inspect_workspace_path_reads_git_state (tests.agent_console.test_research.ResearchModelPersistenceTests.test_inspect_workspace_path_reads_git_state) ... ok
test_create_code_snapshot_writes_dirty_patch_when_requested (tests.agent_console.test_research.ResearchModelPersistenceTests.test_create_code_snapshot_writes_dirty_patch_when_requested) ... ok
test_inspect_workspace_path_records_error_for_non_git_directory (tests.agent_console.test_research.ResearchModelPersistenceTests.test_inspect_workspace_path_records_error_for_non_git_directory) ... ok
test_create_code_snapshot_rejects_untracked_dirty_files (tests.agent_console.test_research.ResearchModelPersistenceTests.test_create_code_snapshot_rejects_untracked_dirty_files) ... ok

----------------------------------------------------------------------
Ran 4 tests in 1.926s

OK
```

### Files Changed

- `agent_console/research.py`
- `tests/agent_console/test_research.py`
- `.superpowers/sdd/research-workspace-code-snapshot-task-2-report.md`
