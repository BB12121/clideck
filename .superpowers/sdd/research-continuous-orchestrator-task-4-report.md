# Task 4 Report: Live Resource Snapshot Model and Probe API

## What I implemented

Implemented read-only live resource snapshot support for Research Terminal Beta without adding any scheduling or dispatch behavior.

### Follow-up fix: record probe snapshots in project event log

Addressed the Task 4 review finding that probe snapshots were persisted to `resource_snapshots` but were not represented in the shared project event timeline.

- Updated `POST /api/research/servers/probe` in `agent_console/server.py` to append a `ProjectEvent` with:
  - `type="resource_snapshot"`
  - `source="probe"`
  - `subject_id=<server id>`
  - `run_id=<project.active_run_id>`
- Used `project_id` from the probe request when provided.
- When `project_id` is omitted, the route now falls back to project `current` only if that project already exists.
- Kept probe behavior read-only:
  - no project creation
  - no scheduling
  - no dispatch
  - no background polling
- Included timeline payload fields required by the review:
  - `server_id`
  - `probe_status`
  - `online`
  - `remote_cwd_ok`
  - `error`
  - `observed_at`
- Kept the existing `snapshots` response field unchanged and added an `events` field containing any appended probe events.

- Added `ResearchGpu` and `ResearchResourceSnapshot` dataclasses in `agent_console/research.py`.
- Added resource snapshot helpers in `agent_console/research.py`:
  - `resource_snapshot_from_probe_payload`
  - `load_resource_snapshots`
  - `save_resource_snapshot`
  - `latest_resource_snapshots`
- Added supporting validation helpers for non-negative and optional integer fields.
- Stored live resource snapshots under `resource_snapshots` in research state, separate from research server configuration.
- Preserved compatibility with Task 3 project chat state by keeping `projects`, `runs`, `shards`, `events`, and `patches` intact on snapshot writes.
- Added read-only SSH resource probe support in `agent_console/collectors/ssh.py`:
  - `REMOTE_RESEARCH_RESOURCE_PROBE`
  - `probe_ssh_research_resources(...)`
- Added API routes in `agent_console/server.py`:
  - `POST /api/research/servers/probe`
  - `GET /api/research/servers/resources`
- Removed unused server imports `load_plan_patches` and `load_research_projects`.

## TDD RED/GREEN evidence

### RED: added failing tests first

Added the following tests before implementation:

- `tests.agent_console.test_research.ResearchModelPersistenceTests.test_resource_snapshot_round_trip_and_latest_filter`
- `tests.agent_console.test_research.ResearchModelPersistenceTests.test_failed_resource_snapshot_is_conservative`
- `tests.agent_console.test_server.AgentConsoleServerTests.test_research_server_probe_saves_resource_snapshot`

### RED: expected failing test run

Command:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_resource_snapshot_round_trip_and_latest_filter tests.agent_console.test_research.ResearchModelPersistenceTests.test_failed_resource_snapshot_is_conservative tests.agent_console.test_server.AgentConsoleServerTests.test_research_server_probe_saves_resource_snapshot -v
```

Observed failure:

- `ImportError: cannot import name 'ResearchGpu' from 'agent_console.research'`
- `AttributeError: module 'agent_console.server' does not have the attribute 'probe_ssh_research_resources'`

This matched the brief's expected failure mode: the resource snapshot classes and probe route did not exist yet.

### GREEN: focused tests after implementation

Initial post-implementation focused run exposed one bug:

- `latest_resource_snapshots(...)` returned an empty list because UTC timestamps were being aged with local-time conversion.

Fix:

- Switched age calculation from `time.mktime(...)` to `calendar.timegm(...)`.

Focused rerun command:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_resource_snapshot_round_trip_and_latest_filter tests.agent_console.test_research.ResearchModelPersistenceTests.test_failed_resource_snapshot_is_conservative tests.agent_console.test_server.AgentConsoleServerTests.test_research_server_probe_saves_resource_snapshot -v
```

Focused rerun result:

```text
Ran 3 tests in 0.206s

OK
```

### RED/GREEN for review finding fix

Added a failing server test first:

- `tests.agent_console.test_server.AgentConsoleServerTests.test_research_server_probe_appends_resource_snapshot_project_event`

RED command:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_server_probe_appends_resource_snapshot_project_event -v
```

RED result:

```text
FAIL: expected a `resource_snapshot` event for subject `gpu-a`, but none was present in the project timeline
```

GREEN command:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_server_probe_saves_resource_snapshot tests.agent_console.test_server.AgentConsoleServerTests.test_research_server_probe_appends_resource_snapshot_project_event -v
```

GREEN result:

```text
Ran 2 tests in 0.789s

OK
```

## Tests and output

### Focused resource tests

Command:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_resource_snapshot_round_trip_and_latest_filter tests.agent_console.test_research.ResearchModelPersistenceTests.test_failed_resource_snapshot_is_conservative tests.agent_console.test_server.AgentConsoleServerTests.test_research_server_probe_saves_resource_snapshot -v
```

Result:

```text
Ran 3 tests in 0.206s

OK
```

### Required suite

Command:

```bash
python -m unittest tests.agent_console.test_research tests.agent_console.test_server -v
```

Result:

```text
Ran 107 tests in 8.056s

OK
```

## Files changed

- `C:\Users\bihao\Desktop\claude-fleet\.worktrees\agent-console\agent_console\research.py`
- `C:\Users\bihao\Desktop\claude-fleet\.worktrees\agent-console\agent_console\collectors\ssh.py`
- `C:\Users\bihao\Desktop\claude-fleet\.worktrees\agent-console\agent_console\server.py`
- `C:\Users\bihao\Desktop\claude-fleet\.worktrees\agent-console\tests\agent_console\test_research.py`
- `C:\Users\bihao\Desktop\claude-fleet\.worktrees\agent-console\tests\agent_console\test_server.py`

## Self-review findings

- Resource probe behavior remains read-only and lightweight.
- Failed probe snapshots are conservative:
  - `online=False`
  - `remote_cwd_ok=False`
  - `probe_status="failed"`
- Live resource snapshots are stored separately from server configuration.
- No scheduling decision logic was added.
- No dispatch behavior was added.
- Task 3 project chat compatibility remains intact and the required full tests passed.
- The API currently returns all stored snapshots on `GET /api/research/servers/resources`, matching the task brief.
- Probe-generated resource snapshots are now represented in the same project event log used by chat events when an existing relevant project is available.

## Concerns

- `latest_resource_snapshots(...)` is implemented and tested at the model layer, but the current API route intentionally returns stored snapshots directly rather than applying TTL filtering, because that is what the brief specified.
- Snapshot retention is capped at the latest 200 per state file, consistent with the helper implementation from the brief.
