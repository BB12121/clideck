# Task 3 Report: Safe SSH Launch Mode And Whitelisted Artifact Collection

## Summary
Implemented the SSH collector-side changes for Task 3 only:
- Added `full_access: bool = True` to `start_ssh_screen_session(...)` so existing callers keep the full-access Codex launch by default.
- Added `collect_ssh_artifacts(...)` with a remote whitelist-based probe and UTF-8 decoding of collected file contents.
- Added focused tests covering safe launch mode and artifact collection.

## TDD Evidence

### Red
Initial focused test run failed as expected because `collect_ssh_artifacts` did not exist yet:

```text
ImportError: cannot import name 'collect_ssh_artifacts' from 'agent_console.collectors.ssh'
```

Command:

```bash
python -m unittest tests.agent_console.test_config_ssh.ConfigAndSshCollectorTests.test_start_ssh_screen_session_can_start_safe_codex_without_full_access tests.agent_console.test_config_ssh.ConfigAndSshCollectorTests.test_collect_ssh_artifacts_decodes_small_files_and_reports_skips -v
```

### Green
After the implementation, the full SSH collector test module passed:

```text
Ran 32 tests in 0.036s

OK
```

Command:

```bash
python -m unittest tests.agent_console.test_config_ssh -v
```

## Files Changed
- `agent_console/collectors/ssh.py`
- `tests/agent_console/test_config_ssh.py`

## Behavioral Notes
- `start_ssh_screen_session(...)` now accepts `full_access=False` for the safe Research Terminal launch path.
- The default remains `full_access=True`, preserving existing host-route behavior.
- `collect_ssh_artifacts(...)`:
  - runs a remote Python probe over SSH,
  - collects only files matching requested patterns,
  - skips excluded paths and oversized files,
  - decodes small file payloads from base64 into text,
  - returns `(files, skipped, error)` in a caller-friendly shape.

## Self-Review
- Kept the change constrained to the SSH collector layer and the targeted test file, as requested.
- Verified the new safe-mode test asserts the absence of the bypass flag when `full_access=False`.
- Verified the artifact helper returns decoded content and preserves skipped entries from the remote payload.
- No server route or UI files were modified.

## Test Commands
- `python -m unittest tests.agent_console.test_config_ssh.ConfigAndSshCollectorTests.test_start_ssh_screen_session_can_start_safe_codex_without_full_access tests.agent_console.test_config_ssh.ConfigAndSshCollectorTests.test_collect_ssh_artifacts_decodes_small_files_and_reports_skips -v`
- `python -m unittest tests.agent_console.test_config_ssh -v`
