# Task 2 Report: PlanPatch Generation and Shard Graph Application

## What I implemented

- Added `RESOURCE_GPU_MODES` and new `ResourceRequest` dataclass in `agent_console/research.py`.
- Extended `ResearchShard` with:
  - `depends_on: list[str]`
  - `resource_request: ResourceRequest`
- Extended `SHARD_STATUSES` to include `ready` and `blocked`.
- Added deterministic plan patch helpers:
  - `validate_plan_patch(patch: PlanPatch) -> None`
  - `generate_plan_patch_from_event(project: ResearchProject, run: ResearchRun, event: ProjectEvent, shards: list[ResearchShard]) -> PlanPatch`
  - `apply_plan_patch(project: ResearchProject, run: ResearchRun, shards: list[ResearchShard], patch: PlanPatch) -> tuple[ResearchProject, ResearchRun, list[ResearchShard], PlanPatch]`
- Added private deterministic inference helpers for:
  - direction
  - constraints
  - preferred workflows
  - default shard specs
- Preserved existing `build_research_plan_preview()` behavior. The preview shard dicts now naturally include `resource_request` through `ResearchShard.to_dict()`, but existing fields and tests remain intact.

## TDD evidence

### RED

Added the briefed failing tests first in `tests/agent_console/test_research.py`:

- `test_generate_plan_patch_updates_intent_and_creates_idempotent_shards`
- `test_validate_plan_patch_rejects_unsafe_operations`

Ran:

```text
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_generate_plan_patch_updates_intent_and_creates_idempotent_shards tests.agent_console.test_research.ResearchModelPersistenceTests.test_validate_plan_patch_rejects_unsafe_operations -v
```

Observed expected failure before implementation:

```text
ImportError: cannot import name 'ResourceRequest' from 'agent_console.research'
```

This confirmed the new APIs did not yet exist.

### GREEN

Implemented the minimal production changes in `agent_console/research.py`, then reran the focused tests:

```text
test_generate_plan_patch_updates_intent_and_creates_idempotent_shards ... ok
test_validate_plan_patch_rejects_unsafe_operations ... ok

Ran 2 tests in 0.001s

OK
```

Then ran the full required suite:

```text
python -m unittest tests.agent_console.test_research -v
```

Result:

```text
Ran 25 tests in 0.128s

OK
```

## Tests and output

### Focused RED run

```text
Exit code: 1
ImportError: cannot import name 'ResourceRequest' from 'agent_console.research'
```

### Focused GREEN run

```text
Ran 2 tests in 0.001s
OK
```

### Full suite run

```text
Ran 25 tests in 0.128s
OK
```

## Files changed

- `C:\Users\bihao\Desktop\claude-fleet\.worktrees\agent-console\agent_console\research.py`
- `C:\Users\bihao\Desktop\claude-fleet\.worktrees\agent-console\tests\agent_console\test_research.py`
- `C:\Users\bihao\Desktop\claude-fleet\.worktrees\agent-console\.superpowers\sdd\research-continuous-orchestrator-task-2-report.md`

## Adaptations from the brief

- The brief’s new test asserted:

```text
self.assertIn("no large GPU runs yet", [item.lower() for item in updated_project.intent.constraints])
```

- That comparison cannot succeed because the list values are lowercased while the expected string is mixed case.
- I adapted the expected string to lowercase:

```text
"no large gpu runs yet"
```

- This preserves the intended behavior check without changing the implementation semantics.

## Self-review findings

- Patch validation is intentionally narrow and rejects unsafe operations outside the briefed supported set.
- Patch application is idempotent for shard creation by shard ID and avoids duplicate intent list entries.
- Existing persistence and preview behavior remains green.
- Existing tests do not yet exercise:
  - invalid `resource_request` payload edge cases beyond patch validation
  - patches that update existing shards with changed prompts or dependencies
  - ordering guarantees when shard timestamps differ materially

## Concerns

- The private inference helpers use simple deterministic keyword matching, which matches the brief and current task scope but is intentionally heuristic.
- The brief contains mojibake in some non-English marker strings; I preserved those exact literal values as requested.

## Review finding fixes

- Fixed `apply_plan_patch()` so it no longer mutates the caller's original `project.intent` lists in place. The function now clones `constraints`, `preferred_workflows`, and `open_questions` before applying patch operations.
- Fixed deterministic shard generation so prompts are rendered from the real inferred conversational objective instead of the placeholder `"Research project"` objective.

## Additional TDD regression coverage

- Extended `test_generate_plan_patch_updates_intent_and_creates_idempotent_shards` to prove:
  - the original `project.intent.constraints`, `preferred_workflows`, and `open_questions` remain unchanged after patch application
  - every generated shard prompt contains the user's direction, including `low-bit KV cache compression`
  - no generated shard prompt falls back to the placeholder `Research project` objective

## Test outputs for review-finding fix

### Focused Task 2 regression tests

```text
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_generate_plan_patch_updates_intent_and_creates_idempotent_shards tests.agent_console.test_research.ResearchModelPersistenceTests.test_validate_plan_patch_rejects_unsafe_operations -v
test_generate_plan_patch_updates_intent_and_creates_idempotent_shards ... FAIL
test_validate_plan_patch_rejects_unsafe_operations ... ok

FAIL: original project.intent.constraints was mutated in place
```

```text
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_generate_plan_patch_updates_intent_and_creates_idempotent_shards tests.agent_console.test_research.ResearchModelPersistenceTests.test_validate_plan_patch_rejects_unsafe_operations -v
test_generate_plan_patch_updates_intent_and_creates_idempotent_shards ... ok
test_validate_plan_patch_rejects_unsafe_operations ... ok

Ran 2 tests in 0.001s

OK
```

### Full research model suite

```text
python -m unittest tests.agent_console.test_research -v
Ran 25 tests in 0.167s

OK
```
