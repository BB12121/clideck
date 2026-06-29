# Task 2 Report: Permission Math, Plan Preview, Prompt Contract, And Conversation Log

## Summary

Implemented the deterministic research planning surface in `agent_console/research.py` and added coverage in `tests/agent_console/test_research.py` for:

- permission math
- plan preview assembly
- shard prompt rendering
- conversation log append/load round trip

No server routes or SSH collector code were touched.

## TDD Evidence

### RED

Command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Observed failures before implementation:

- `ImportError: cannot import name 'effective_permission'`
- `ImportError: cannot import name 'build_research_plan_preview'`
- `ImportError: cannot import name 'render_shard_prompt'`
- `ImportError: cannot import name 'append_research_message'`
- `ImportError: cannot import name 'load_research_messages'`

After the first implementation pass, the suite still failed with missing private helpers:

- `NameError: name '_select_server' is not defined`
- `NameError: name '_conversation_path' is not defined`

### GREEN

Final verification command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Result:

- `Ran 17 tests in 0.046s`
- `OK`

## Files Changed

- `agent_console/research.py`
- `tests/agent_console/test_research.py`

## Implementation Notes

Added:

- `DEFAULT_ARTIFACT_PATTERNS`
- `PermissionDecision`
- `effective_permission(...)`
- `build_research_plan_preview(...)`
- `render_shard_prompt(...)`
- `append_research_message(...)`
- `load_research_messages(...)`
- private helpers for conversation path and server selection/matching

Behavior covered:

- stricter effective permission is derived from the run profile and server ceiling
- plan-only prevents dispatch
- high-risk shards require hard confirmation
- full-access launches require explicit server allowance
- plan preview assigns enabled servers by tag and includes permission metadata
- shard prompts include the ARIS contract and artifact expectations
- conversation logs persist as JSONL and round-trip cleanly

## Self-Review

The implementation stays within the requested scope and is deterministic. The plan preview uses a simple tag-first server assignment strategy with a fallback to the first enabled server, which matches the brief and keeps the behavior predictable for tests.

The only noteworthy limitation is that `DEFAULT_ARTIFACT_PATTERNS` is currently added as a shared constant for future use; it is not yet consumed by other code paths in this task, which is acceptable for the requested surface.

## Task 2 Review Fix Addendum

Addressed the review finding that `manual_follow_up` was collapsing into `ask_before_dispatch` by changing the default permission decision so `manual_follow_up` no longer requires approval for the initial low-risk dispatch. The existing high-risk gate and the full-access server ceiling gate remain intact.

### TDD Evidence

#### RED

Command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Observed failure:

- `test_manual_follow_up_allows_initial_dispatch_at_low_risk ... FAIL`
- `AssertionError: True is not false`

This showed `effective_permission("manual_follow_up", "manual_follow_up", "low")` was still returning `requires_approval=True`.

#### GREEN

Command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Result:

- `Ran 18 tests in 0.045s`
- `OK`

### Code Change

- Updated `effective_permission(...)` so only `ask_before_dispatch` starts with `requires_approval=True`.
- Added a focused regression test that asserts `manual_follow_up` at low risk can dispatch without per-shard approval.

## Task 2 Re-Review Fix Addendum

Addressed the re-review findings around Research Terminal Beta planning safety:

- `build_research_plan_preview(...)` now always previews with `launch_full_access=False`, so it does not auto-propose full-access Codex just because a saved server command is dangerous.
- `render_shard_prompt(...)` now states the beta contract explicitly: use the existing remote working directory, do not rsync or sync full workspaces, avoid isolated workspace creation unless the assignment explicitly asks Codex to clone/create inside that cwd, keep one shard in one remote screen session, restrict artifact collection to expected or whitelisted small ARIS artifacts, and keep the summary/handoff operational rather than a final scientific verdict.

### TDD Evidence

#### RED

Command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Observed failures before the fix:

- `test_build_plan_preview_does_not_auto_propose_full_access_codex ... FAIL`
  - `AssertionError: 'full_access_codex' unexpectedly found in ['full_access_codex']`
- `test_render_shard_prompt_contains_aris_contract ... FAIL`
  - missing contract text for the existing remote working directory, rsync/full-workspace restrictions, one-screen-session rule, whitelisted artifact scope, and operational handoff language

#### GREEN

Command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Result:

- `Ran 19 tests in 0.044s`
- `OK`

### Notes

The existing permission tests stayed intact, including `manual_follow_up`, high-risk gating, server ceiling behavior, and explicit full-access gating. The preview fix only removed the accidental full-access auto-proposal path from plan generation; explicit `effective_permission(..., launch_full_access=True)` callers are unchanged.

## Task 2 Re-Review Fix Addendum 2

Addressed the remaining prompt contract findings for `render_shard_prompt(...)`:

- the prompt now states that artifact collection and reporting are whitelist-based and size-bounded, with explicit per-file and total size limits
- the prompt now explicitly forbids pulling full logs and full `.git/` contents by default
- the contract test now asserts those phrases directly so the behavior stays pinned

### TDD Evidence

#### RED

Command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Observed failure:

- `test_render_shard_prompt_contains_aris_contract ... FAIL`
- `AssertionError: 'whitelist-based' not found in ...`

#### GREEN

Command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Result:

- `Ran 19 tests in 0.069s`
- `OK`

### Code Change

- Updated `render_shard_prompt(...)` to explicitly describe whitelist-based, size-bounded artifact handling with per-file and total size limits.
- Added default exclusions for full logs and full `.git/` contents in the prompt text.
- Extended `test_render_shard_prompt_contains_aris_contract` with focused assertions for the new contract language.

## Task 2 Review Fix Addendum 3

Addressed the last prompt-contract review finding for `render_shard_prompt(...)`:

- removed the isolated-workspace escape hatch from the beta prompt
- made the prompt say the first beta uses the existing remote working directory and must not create isolated workspaces
- added a focused assertion that fails if the old `unless` wording returns

### TDD Evidence

#### RED

Command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Observed failure:

- `test_render_shard_prompt_contains_aris_contract ... FAIL`
- `AssertionError: 'unless the assignment explicitly asks' unexpectedly found in ...`

This showed the prompt still allowed an isolated-workspace escape hatch.

#### GREEN

Command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Result:

- `Ran 19 tests in 0.076s`
- `OK`

### Code Change

- Updated `render_shard_prompt(...)` so it now says the first beta must not create isolated workspaces, while still allowing work inside the existing `remote_cwd`.
- Extended the prompt contract test with a direct `assertNotIn` on the old `unless the assignment explicitly asks` phrase and a positive assertion for the new no-isolated-workspaces wording.

## Task 2 Review Fix Addendum 4

Addressed the remaining review finding that `build_research_plan_preview(...)` must surface the remote launch command in each shard preview row, and that the preview command must stay on the safe Codex path even when a server record stores a dangerous codex command.

### TDD Evidence

#### RED

Command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Observed failure after adding the focused assertion:

- `test_build_plan_preview_assigns_enabled_tagged_servers ... ERROR`
- `KeyError: 'launch_command'`

This confirmed the preview row did not yet expose a launch command for review.

#### GREEN

Command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Result:

- `Ran 19 tests in 0.057s`
- `OK`

### Code Change

- Added `launch_command` to each shard preview row in `build_research_plan_preview(...)`.
- Added a small `_preview_launch_command(...)` helper that always renders a safe preview string of the form `cd <remote_cwd> && codex`.
- Kept the preview independent from any stored dangerous `codex_command`, so `--dangerously-bypass-approvals-and-sandbox` does not appear in the preview surface.
- Extended the focused preview test to assert the command is present and does not contain the dangerous flag.
