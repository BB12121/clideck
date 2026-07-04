# Research Workspace and Remote Prep Design

## Status

Accepted for implementation planning.

## Problem

Research Terminal Beta currently works as a conversational research orchestrator over an editable list of SSH servers. It can propose shards, probe server resources, dispatch Codex in a remote `screen`, and collect small whitelisted artifacts. That is enough for lightweight ARIS-style planning, but it is not enough for a common reproduction-project workflow:

- The reproduction project code usually starts on the user's local Windows machine.
- Training and data-heavy execution usually happen on Linux servers.
- Datasets are often too large to keep locally, so servers should download, reuse, or link datasets themselves.
- The user wants one ongoing research control conversation with durable memory of prior dispatches, server readiness, environment status, known dataset locations, collected artifacts, and previous results.

The next version should make the local machine the research control workspace and make the Linux servers execution workers that can be prepared, checked, and then used for experiments.

## Existing Baseline

Current branch behavior:

- `ResearchProject`, `ResearchRun`, `ResearchShard`, `ResearchServer`, `ProjectEvent`, `PlanPatch`, and resource snapshots are persisted locally.
- Project chat is continuous and updates intent, plan patches, events, shards, resource snapshots, and dispatch suggestions.
- Research servers are editable and have SSH target, `remote_cwd`, tags, permission ceiling, and max concurrency.
- Dispatch starts a remote `screen` by running `cd <remote_cwd> && codex`.
- Dispatch is gated by permissions, server concurrency, and shard dependencies.
- Resource probes check availability, remote cwd, disk, GPU, and active research shard count.
- Artifact collection pulls only small whitelisted files and excludes datasets, checkpoints, and model weights.

Important current gaps:

- No project-level local workspace path.
- No code snapshot model for Git commit plus dirty patch.
- No explicit remote prep phase.
- No dataset plan model.
- No server readiness ledger.
- No durable server memory beyond resource snapshots and events.
- No remote inventory model for known project commit, environment, data, and artifacts.

## External References

These designs inform the boundaries, not the implementation surface.

- SkyPilot YAML separates resources, setup commands, run commands, file mounts, storage mounts, and workdir. The useful lesson is to make setup/run/resource intent declarative and keep code/data movement explicit. Reference: https://docs.skypilot.co/en/stable/reference/yaml-spec.html
- SkyPilot code/artifact sync distinguishes workdir sync and file mounts. The useful lesson is to avoid hidden global sync and make mounted paths explicit. Reference: https://docs.skypilot.co/en/latest/examples/syncing-code-artifacts.html
- Ray Jobs runtime environments define working directories and dependencies before the job entrypoint runs. The useful lesson is that execution should not start until the remote runtime contract is prepared. References: https://docs.ray.io/en/latest/ray-core/handling-dependencies.html and https://docs.ray.io/en/latest/cluster/running-applications/job-submission/cli.html
- DVC remote storage treats datasets and model artifacts as large versioned assets outside Git. The useful lesson is that large datasets should be pulled or checked on the server side rather than uploaded through the research console. Reference: https://doc.dvc.org/user-guide/data-management/remote-storage
- ClearML Agent uses workers and queues to execute tasks and report status. The useful lesson is to keep a task ledger with worker/server status, not just fire remote commands. Reference: https://clear.ml/docs/latest/docs/references/enterprise/workers/

## Goals

1. Bind a research project to a local Windows project workspace.
2. Represent the code state as a reproducible snapshot: Git remote, branch, commit, and optional dirty patch.
3. Represent datasets as server-side plans: existing path, script command, DVC, Hugging Face, or custom command.
4. Add a remote prep phase that prepares each Linux server before training shards run.
5. Persist local research memory: chat history, dispatch ledger, server memory, remote inventory, and artifact memory.
6. Gate experiment dispatch on server readiness, dependency completion, permission policy, and fresh resource probes.
7. Preserve the current safe default: suggestions first, explicit dispatch by the user.

## Non-Goals

- Build a general remote file manager.
- Upload large datasets from Windows to Linux servers.
- Replace DVC, Hugging Face cache, object storage, or a cluster scheduler.
- Automatically run arbitrary destructive server commands without explicit permission.
- Assume local Windows Python/conda environment matches remote Linux environment.
- Sync full workspaces, `.git`, checkpoints, datasets, or W&B directories through artifact collection.
- Require Docker or Kubernetes in the first implementation slice.

## Design Principles

- Local is the control plane; remote is the execution plane.
- Code moves as Git commit plus optional patch, not as hidden directory copy.
- Data is materialized on servers, not uploaded from the control machine.
- Windows paths never appear in Linux commands.
- Remote commands run inside an explicit server workspace root.
- Setup is a first-class shard type with its own status, reports, and permission requirements.
- The orchestrator should know enough about remote state to decide, but not scan or index the whole server.
- Every dispatch and remote state change should produce a durable event.

## User Workflow

1. The user opens Research Terminal Beta and creates or opens a research project.
2. The user binds a local project workspace, for example `D:\research\my-repro`.
3. The system inspects local Git state:
   - repository root
   - remote URL
   - branch
   - commit
   - dirty status
   - optional generated patch
4. The user describes dataset strategy:
   - existing server path
   - project download script
   - DVC pull
   - Hugging Face download/cache
   - custom command
5. The user selects target servers from the editable Research Server list.
6. The orchestrator creates setup shards, one per selected server.
7. Each setup shard prepares the remote Linux workspace:
   - create or validate remote workspace root
   - clone or fetch repo
   - checkout commit
   - apply dirty patch if configured
   - create or activate environment
   - materialize or link datasets
   - run checks and smoke test
   - write `SETUP_REPORT.md`, `DATA_REPORT.md`, and `ENV_REPORT.md`
8. The orchestrator records each server's readiness.
9. Experiment shards are proposed only for ready servers.
10. Training shards run on Linux servers and produce small structured results.
11. Collect pulls lightweight reports, JSON, CSV, and summaries back to local memory.
12. The user continues the main project chat. The orchestrator answers from chat history, dispatch ledger, server memory, remote inventory, and collected artifacts.

## Data Model

### ResearchProject Extensions

Add fields to the existing project model:

```yaml
local_workspace_id: string | null
active_code_snapshot_id: string | null
dataset_plan_ids: string[]
memory_summary: string
```

The project remains the user-facing continuity object. It owns the chat timeline, active run, local workspace binding, and memory summary.

### LocalWorkspace

Represents the Windows-side project root.

```yaml
id: string
project_id: string
local_root: string
platform: windows
git_root: string | null
git_remote: string | null
git_branch: string | null
git_commit: string | null
dirty: bool
last_inspected_at: string
inspection_error: string | null
```

Rules:

- `local_root` is stored as a local path and never embedded in remote commands.
- Inspection is read-only.
- Missing Git is allowed, but first implementation only dispatches remote prep automatically for Git-backed projects.

### CodeSnapshot

Represents the code state to reproduce on servers.

```yaml
id: string
project_id: string
workspace_id: string
git_remote: string
branch: string | null
commit: string
dirty_patch_path: string | null
dirty_patch_sha256: string | null
sync_policy: git_only | git_plus_patch
created_at: string
created_by_event_id: string | null
```

Rules:

- `git_only` checks out the commit on remote servers.
- `git_plus_patch` checks out the commit and applies a generated patch.
- Dirty patch files are stored locally under the research state directory, not embedded in JSON state.
- Patch application is explicit and visible in setup reports.

### DatasetPlan

Represents how a server should obtain or validate a dataset.

```yaml
id: string
project_id: string
label: string
source_type: existing_path | project_script | dvc | huggingface | custom_command
target_path: string
command: string | null
check_command: string
estimated_size_gb: float | null
requires_secret: bool
notes: string
created_at: string
updated_at: string
```

Rules:

- `target_path`, `command`, and `check_command` are Linux-side strings.
- Existing path plans should run only checks and optional symlink commands.
- Custom commands require explicit approval before dispatch.
- Secret values are not stored in the project state. The first implementation records `requires_secret=true` and asks the user to ensure server-side credentials exist.

### ServerReadiness

Represents whether a server can run this project.

```yaml
project_id: string
server_id: string
remote_workspace: string
code_snapshot_id: string | null
dataset_plan_ids: string[]
status: unknown | preparing | ready | failed | stale
code_status: unknown | ready | failed | stale
data_status: unknown | ready | failed | partial
env_status: unknown | ready | failed
smoke_status: unknown | passed | failed | skipped
last_setup_shard_id: string | null
last_probe_at: string | null
last_ready_at: string | null
last_error: string | null
```

Rules:

- Readiness is project-specific, not global to the server.
- Readiness becomes `stale` if the active code snapshot changes.
- Experiment dispatch requires `status=ready` unless the user manually overrides.

### DispatchRecord

The existing shard model should remain, but add or derive a ledger view:

```yaml
id: string
project_id: string
run_id: string
shard_id: string
server_id: string | null
phase: setup | literature | ideation | refinement | experiment | analysis | collect
status: planned | queued | blocked | running | waiting | completed | collected | failed
permission_profile: string
screen_session: string | null
remote_workspace: string | null
code_snapshot_id: string | null
dataset_plan_ids: string[]
depends_on: string[]
created_at: string
updated_at: string
last_error: string | null
```

The ledger can initially be a projection from `ResearchShard` plus project events. If repeated queries become expensive, add a persisted dispatch table later.

### RemoteInventory

Stores whitelisted remote facts discovered by setup, probe, and collection.

```yaml
project_id: string
server_id: string
remote_workspace: string
git_commit: string | null
git_branch: string | null
dirty_patch_applied: bool
env_name: string | null
python_version: string | null
cuda_version: string | null
gpu_summary: string | null
dataset_checks: object
known_artifacts: object[]
updated_at: string
```

Rules:

- Inventory is report-driven and whitelist-based.
- Do not recursively scan arbitrary server directories.
- Do not store large logs.

### ArtifactMemory

Represents collected output in project memory.

```yaml
id: string
project_id: string
run_id: string
shard_id: string
server_id: string | null
local_path: string
remote_path: string
kind: report | result_json | result_csv | figure_spec | setup_report | data_report | env_report
summary: string
sha256: string
created_at: string
```

The first implementation may store this as project events with payloads. A separate table can be added once UI filtering and search are needed.

## Shard Types

### Setup Shard

Purpose: prepare one server for the project.

Inputs:

- server
- remote workspace
- code snapshot
- dataset plans
- environment setup commands
- smoke test command

Expected artifacts:

- `SETUP_REPORT.md`
- `DATA_REPORT.md`
- `ENV_REPORT.md`
- `SMOKE_TEST_REPORT.md`
- `setup/status.json`

Completion criteria:

- code checkout succeeded
- dirty patch applied if required
- dataset checks passed or were explicitly skipped
- environment checks passed
- smoke test passed or was explicitly skipped

### Experiment Shard

Purpose: run training, ablation, or evaluation.

Additional gates:

- target server readiness is `ready`
- required setup shard is completed or collected
- resource probe is fresh
- permission profile allows dispatch

Expected artifacts:

- `results/**/*.json`
- `results/**/*.csv`
- `EXPERIMENT_LOG.md`
- `refine-logs/EXPERIMENT_TRACKER.md`
- `refine-logs/EXPERIMENT_RESULTS.md`

### Analysis Shard

Purpose: summarize collected results and propose the next loop.

This shard can run locally in a future implementation, but the first implementation can keep it as an orchestrator response generated from local memory.

## Remote Prep Command Contract

The setup prompt should instruct remote Codex to produce deterministic reports. The orchestrator should not silently execute arbitrary shell scripts outside Codex in the first slice. Codex remains the executor, but setup is now typed and auditable.

The setup prompt must include:

- project objective
- remote workspace
- Git remote
- commit
- patch policy
- dataset plans
- setup command
- check command
- smoke test command
- exact expected reports
- safety constraints

Example:

```text
You are setup shard setup-gpu-a for project current.

Remote workspace: /home/user/research/my-repro
Code snapshot:
- remote: https://github.com/example/my-repro.git
- commit: abc123
- sync policy: git_plus_patch

Dataset plans:
- main-data: run bash scripts/download_data.sh /data/datasets/main-data
- check: test -f /data/datasets/main-data/READY

Prepare this Linux server. Do not use any Windows path. Do not download data outside declared target paths. Write SETUP_REPORT.md, DATA_REPORT.md, ENV_REPORT.md, SMOKE_TEST_REPORT.md, and setup/status.json.
```

## Local Memory Loading

When the user opens a project, the orchestrator should load:

- recent chat messages
- project intent
- active code snapshot
- dataset plans
- latest server readiness per server
- latest resource snapshots
- active and recent dispatch records
- recent project events
- collected artifact summaries

This context is used to answer questions such as:

- What has been tried?
- Which servers are ready?
- Which server failed setup and why?
- Which datasets already exist?
- Which experiments are running?
- What results were collected?
- What is the best next dispatch?

## Scheduling Rules

The scheduler should extend the current resource-aware decisions with readiness and code/data gates.

Decision order:

1. Skip terminal shards: running, completed, collected, failed.
2. Block if dependency shard is incomplete.
3. For experiment shards, block if server readiness is not ready.
4. Hold if resource snapshot is missing, stale, failed, or partial.
5. Hold if server is over concurrency.
6. Block or ask if permission policy requires approval.
7. Score ready servers by tags, GPU fit, disk, data locality, and active shard count.

Blocking reasons should be explicit:

- `dependency setup-gpu-a is incomplete`
- `server gpu-a readiness is failed: CUDA check failed`
- `dataset main-data check failed`
- `no fresh resource snapshot`
- `permission requires approval`

## UI Changes

Add a Project Workspace panel:

- local project root
- git remote
- branch
- commit
- dirty status
- create code snapshot button
- dirty patch policy selector

Add a Dataset Plans panel:

- list plans
- source type
- target path
- command
- check command
- requires secret indicator

Add a Server Readiness panel:

- server
- remote workspace
- code/data/env/smoke status
- last setup shard
- last error
- prepare button

Extend Dispatch Suggestions:

- show setup suggestions separately from experiment suggestions
- show blocked reasons with readiness details
- show "ready for experiments" once setup passes

Extend Project Timeline:

- show code snapshot created
- show setup dispatched
- show readiness changed
- show artifact collected
- show experiment completed or failed

## API Surface

New endpoints:

```text
GET  /api/research/projects/{project_id}/workspace
POST /api/research/projects/{project_id}/workspace
POST /api/research/projects/{project_id}/workspace/inspect
POST /api/research/projects/{project_id}/code-snapshots

GET  /api/research/projects/{project_id}/datasets
POST /api/research/projects/{project_id}/datasets
DELETE /api/research/projects/{project_id}/datasets/{dataset_id}

GET  /api/research/projects/{project_id}/readiness
POST /api/research/projects/{project_id}/servers/{server_id}/prepare
POST /api/research/projects/{project_id}/prepare

GET  /api/research/projects/{project_id}/memory
```

Existing endpoints remain compatible:

- project chat endpoint should include workspace, dataset, readiness, inventory, and artifact summaries when available
- schedule endpoint should include readiness-aware decisions
- collect endpoint should record artifact memory and update remote inventory when setup reports are collected

## Persistence

Continue storing beta state in JSON files for the first implementation:

- `research-terminal-state.json`
- `research-terminal-servers.json`
- `research-runs/`

Add top-level keys:

```yaml
workspaces: []
code_snapshots: []
dataset_plans: []
readiness: []
remote_inventory: []
artifact_memory: []
```

Large patch files and collected artifacts should be stored as files under `research-runs/` or a project state folder, with paths referenced from JSON.

## Security and Permissions

Permission profiles remain central:

- `plan_only`: may inspect local workspace and propose setup, but cannot dispatch.
- `ask_before_dispatch`: setup and experiment dispatch require explicit approval.
- `full_auto_within_budget`: may dispatch low-risk tasks only within server permission ceilings.
- `manual_follow_up`: can continue manually approved flows.

Additional setup-specific confirmations:

- applying dirty patch
- running custom dataset command
- downloading estimated large datasets
- installing packages
- using full-access Codex command
- overwriting an existing remote workspace

Data handling:

- do not store dataset secrets in project state
- do not echo tokens in prompts or reports
- do not collect dataset contents
- do not collect checkpoints or model weights by default
- collect reports and structured metrics only

## Error Handling

Local workspace errors:

- path missing
- not a directory
- not Git-backed
- Git command failed
- dirty patch generation failed

Remote prep errors:

- SSH unavailable
- remote workspace missing and creation not approved
- clone failed
- checkout failed
- patch apply failed
- dataset check failed
- environment setup failed
- smoke test failed

Each error should:

- update project events
- update server readiness
- appear in dispatch suggestions
- preserve the failed shard for inspection
- avoid retry loops without user approval

## Testing Strategy

Model tests:

- workspace round trip
- code snapshot round trip
- dataset plan validation
- readiness stale when code snapshot changes
- artifact memory path safety

Server tests:

- workspace inspect endpoint handles Windows paths locally
- code snapshot endpoint records commit and patch metadata
- prepare endpoint creates setup shards without dispatching when in suggestion mode
- setup dispatch uses Linux remote workspace, never Windows local root
- scheduler blocks experiments until readiness is ready
- collect setup reports updates readiness and remote inventory

UI marker tests:

- Project Workspace panel exists
- Dataset Plans panel exists
- Server Readiness panel exists
- setup suggestions render separately
- readiness blocking reasons render

Regression tests:

- existing mobile LAN pairing behavior remains unchanged
- existing host dashboard remains unchanged
- existing research project chat endpoint remains backward compatible
- existing dispatch dependency gates remain enforced
- existing artifact collection exclusions remain enforced

## Implementation Slices

### Slice 1: Project Workspace and Code Snapshot

- Add local workspace model and persistence.
- Add read-only Git inspection.
- Add code snapshot model.
- Add UI panel for workspace and snapshot.
- Include snapshot summary in project chat response.

### Slice 2: Dataset Plans

- Add dataset plan model and persistence.
- Add UI CRUD for plans.
- Validate Linux target paths and command fields.
- Include dataset summaries in project chat context.

### Slice 3: Server Readiness and Setup Shards

- Add readiness model.
- Add prepare endpoints.
- Generate setup shards that depend on code snapshot and dataset plans.
- Collect setup reports and update readiness.

### Slice 4: Readiness-Aware Scheduling

- Extend scheduler with readiness gates.
- Block experiment shards until setup passes.
- Show readiness reasons in UI.

### Slice 5: Research Memory View

- Add memory endpoint.
- Add dispatch ledger view.
- Add remote inventory and artifact memory summaries.
- Use memory in project chat responses.

## Open Decisions

The first implementation should choose conservative defaults:

- Code sync default: `git_only`.
- Dirty patch default: ask before including.
- Dataset source default: `existing_path` or `project_script`.
- Remote workspace creation: ask before creating.
- Setup command execution: ask before dispatch.
- Automatic dispatch: off.

Later decisions:

- whether to support direct local-to-remote small patch upload outside Codex prompt
- whether to integrate DVC commands as typed helpers
- whether to support Hugging Face token checks
- whether to support Docker/conda environment templates
- whether to support a local analysis Codex bound to the project workspace

## Acceptance Criteria

The V2 implementation is successful when:

1. A user can bind a local Windows project directory.
2. The system can inspect and persist Git state.
3. The user can define server-side dataset plans.
4. The system can create setup shards for selected servers.
5. Setup shards prepare Linux remote workspaces and report readiness.
6. Experiment shards are blocked until server readiness is ready.
7. The user can ask the project chat what happened before, and it can summarize prior dispatches, server readiness, dataset status, and collected artifacts.
8. Existing dashboard, mobile pairing, server list, research chat, dispatch, and artifact collection behavior continue to work.
