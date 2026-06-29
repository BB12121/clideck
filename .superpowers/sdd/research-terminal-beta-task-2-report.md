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
