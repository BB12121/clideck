# Task 1 Report: Research State Model And Persistence

## Scope

Implemented the isolated beta research model and persistence layer in `agent_console/research.py`, plus focused tests in `tests/agent_console/test_research.py`, and added runtime artifacts to `.gitignore`.

## TDD Evidence

### RED

Command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Observed failure:

```text
ModuleNotFoundError: No module named 'agent_console.research'
```

This matched the brief’s expected missing-module failure.

### GREEN

Command:

```bash
python -m unittest tests.agent_console.test_research -v
```

Result: `OK` with 8 tests passing.

## Files Changed

- `.gitignore`
- `agent_console/research.py`
- `tests/agent_console/test_research.py`

## What Changed

- Added `ResearchBudget`, `ResearchServer`, `ResearchRun`, and `ResearchShard` dataclasses.
- Added JSON load/save helpers for research servers, shared research state, runs, and shards.
- Added payload conversion helpers, host import/export helpers, password-preserving update behavior, and validation for permission profiles and other fields.
- Added ignore rules for `research-terminal-servers.json`, `research-terminal-state.json`, and `research-runs/`.
- Added regression tests covering server round-trip persistence, password preservation, host import/export, run and shard persistence, deletion, and invalid permission profile validation.

## Self-Review

- The implementation stays inside the requested file scope.
- Passwords are omitted from `to_public_dict()` while remaining in storage.
- `save_research_shards()` and `save_research_run()` both round-trip through the shared state file cleanly.
- One mild follow-up risk: a few constants are defined for later beta tasks and are not yet exercised by this task’s tests, but they do not affect current behavior.

## Verification

Only the targeted research test module was run for this task.

