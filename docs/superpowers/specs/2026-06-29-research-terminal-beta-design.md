# Research Terminal Beta Design

## Summary

Research Terminal Beta adds an isolated experimental entry point to CliDeck for
ARIS-style multi-agent research orchestration. It lets the user keep a separate,
editable pool of research servers, chat with an ARIS-aware orchestrator, preview
parallel shards, dispatch those shards to remote Codex `screen` sessions, monitor
them from one place, and collect standard ARIS artifacts back into a local run
directory.

This design intentionally does not replace the existing CliDeck host console.
The current host list, session inventory, and session detail workflows remain the
stable product surface. Research Terminal Beta is a separate test mode that
reuses the underlying SSH and `screen` capabilities but keeps its configuration,
state, and UI separate.

## Context

CliDeck already provides the execution substrate needed for this feature:

- Editable SSH hosts, local host inventory, and remote action gating.
- Remote `screen` discovery, capture, input, and manual assignment.
- Remote Codex `screen` creation with an initial prompt.
- Transcript and timeline rendering for Codex and Claude sessions.
- Completion notifications and local runtime state.

ARIS provides the research workflow contracts that should remain canonical:

- `/research-pipeline`, `/idea-discovery`, `/experiment-bridge`,
  `/experiment-queue`, `/auto-review-loop`, and related skills define the
  research lifecycle.
- `run_state.py` separates executor completion from accepted, reviewed phases.
- `research-wiki/` provides persistent research memory.
- The fan-out convention allows parallel generation and evidence gathering, but
  keeps quality verdicts in a cross-model or deterministic gate.
- Watchdog and queue state files provide machine-checkable status for long
  remote runs.

The new feature should join these two worlds: CliDeck manages remote agent
sessions; ARIS defines the research tasks and artifacts.

## Goals

1. Provide a separate Research Terminal Beta entry point without disrupting the
   existing CliDeck dashboard.
2. Maintain an independent Research Servers list that can be created manually or
   imported from existing CliDeck hosts.
3. Support conversational ARIS-driven orchestration instead of a fixed form-only
   job launcher.
4. Generate a Research Plan Preview before dispatch, including proposed shards,
   risk, target servers, commands, prompts, and expected artifacts.
5. Dispatch shards to remote Codex sessions in server-owned existing workspaces.
6. Track each shard's status, transcript, last response, assigned server, screen
   session, artifact collection status, and blocking reason.
7. Collect a whitelist of standard ARIS artifacts into a local `research-runs/`
   directory.
8. Generate a run-level summary from collected artifacts and transcript state.
9. Use a Codex-like permission model: run default permission plus server ceiling,
   with high-risk actions requiring explicit confirmation.

## Non-Goals for the First Beta

- Do not replace or migrate the existing CliDeck Hosts page.
- Do not automatically synchronize full workspaces to remote servers.
- Do not pull datasets, checkpoints, W&B directories, full logs, or full remote
  workspaces by default.
- Do not let same-family agent shards render final scientific verdicts.
- Do not automatically merge code across servers.
- Do not implement a full workflow engine, Ray cluster, MLflow server, or
  Prefect/LangGraph runtime in the first beta.
- Do not require ARIS to be vendored into CliDeck.

## External Design References

The design borrows patterns, not dependencies, from several open source systems:

- OpenHands: central UI with multiple agent backends and remote runtimes.
- LangGraph: durable long-running state and human-in-the-loop checkpoints.
- The AI Scientist: end-to-end AI research workflow, with the important safety
  lesson that generated code execution needs clear permissions.
- Ray Tune: trial-oriented experiment dispatch and status tracking.
- MLflow Tracking: experiment, run, metric, and artifact separation.
- Prefect: explicit task state, retries, and operational visibility.

CliDeck should stay lightweight and local-first; these are conceptual references
for boundaries and vocabulary.

## User Experience

### Entry Point

Add a separate navigation entry named `Research Terminal Beta`. It opens a new
view rather than altering the existing host dashboard. The beta view contains:

- Research Server pool management.
- Orchestrator chat.
- Plan preview.
- Active research runs.
- Run detail with shard table, transcript previews, artifact state, and summary.

### Server Pool

Research Servers are independent from regular CliDeck hosts. The user can:

- Add a server manually.
- Import from an existing Host and then edit research-specific fields.
- Enable or disable a server for dispatch.
- Set a per-server permission ceiling.
- Set tags for matching: `idea`, `experiment`, `ablation`, `a100`, `4090`,
  `cheap`, `trusted`, etc.

Import is a copy operation. After import, the Research Server and normal Host do
not automatically sync.

### Orchestrator Chat

The user interacts by describing a research objective and constraints:

> Use ARIS to explore this direction with multiple agents. Prefer idea discovery
> first, then experiments. Use cheap servers for broad exploration and A100s only
> for confirmed experiment shards.

The system reads local ARIS state when available, including:

- `RESEARCH_BRIEF.md`
- `idea-stage/IDEA_REPORT.md`
- `idea-stage/IDEA_CANDIDATES.md`
- `refine-logs/FINAL_PROPOSAL.md`
- `refine-logs/EXPERIMENT_PLAN.md`
- `refine-logs/EXPERIMENT_TRACKER.md`
- `refine-logs/EXPERIMENT_RESULTS.md`
- `EXPERIMENT_LOG.md`
- `review-stage/AUTO_REVIEW.md`
- `.aris/runs/*.json`
- `research-wiki/query_pack.md`

The chat is an orchestration loop, not only a one-shot launcher:

1. Read the user's message and local ARIS state.
2. Produce or update a Research Plan Preview.
3. Apply permission gates.
4. Dispatch approved shards.
5. Monitor remote Codex sessions.
6. Collect standard ARIS artifacts.
7. Generate a run summary and propose the next plan preview.

The first beta can implement planning with explicit ARIS-aware prompt templates,
rules, and editable previews rather than a separate always-on LLM service inside
CliDeck. The actual deep research work happens in dispatched Codex sessions. A
later version can add an optional planner agent, but any planner-dispatch action
should still go through the same permission model as other shards.

### Plan Preview

Before dispatch, the system shows proposed shards:

- Shard title and purpose.
- ARIS phase: idea discovery, refinement, experiment bridge, ablation, review
  follow-up, artifact summary, etc.
- Suggested server and why it matched.
- Remote working directory.
- Codex launch mode.
- Permission level and risk labels.
- Initial prompt to send to Codex.
- Expected artifacts.
- Estimated cost or duration when available.

Depending on permissions, the user can approve all, approve selected shards,
edit prompts, change server assignments, or save as draft.

## Permissions

Permissions are modeled as ordered profiles. A Research Run has a default
profile. Each Research Server has a ceiling. Each shard receives a risk level.
The effective policy is the most restrictive applicable setting.

Suggested profiles, from most restrictive to least restrictive:

1. `plan_only`: create plans but never dispatch.
2. `ask_before_dispatch`: require approval before starting each shard.
3. `auto_safe_tasks`: allow low-risk literature, idea, summary, and status
   shards; require approval for code execution, long GPU use, or costly actions.
4. `manual_follow_up`: allow the first approved batch to run; require approval
   before launching follow-up shards generated from results.
5. `full_auto_within_budget`: allow automatic dispatch while staying within run,
   server, and budget constraints.

Hard confirmation triggers should override profile math:

- Launching a long or expensive GPU job.
- Exceeding run budget.
- Using `--dangerously-bypass-approvals-and-sandbox` on a server whose ceiling
  does not allow it.
- Cross-server code synchronization.
- Destructive operations proposed by the orchestrator.
- Continuing to a quality verdict step without an independent gate.

Server ceiling examples:

- A cheap CPU or small GPU host can allow `full_auto_within_budget`.
- A costly A100 host can cap at `auto_safe_tasks` or `ask_before_dispatch`.
- An untrusted host can cap at `plan_only`.

## Dispatch Model

The first beta uses existing directories on remote servers:

1. Resolve a Research Server and its `remote_cwd`.
2. Verify `remote_cwd` exists unless the shard prompt explicitly asks Codex to
   create or clone a workspace after launch.
3. SSH to the server.
4. `cd` into `remote_cwd`.
5. Run optional `env_setup` before Codex if configured.
6. Start a detached `screen` session.
7. Launch Codex with the selected launch mode.
8. Send the initial ARIS prompt.
9. Register the shard locally with the server, screen, prompt, and expected
   artifacts.

Codex can still clone repositories, edit files, install dependencies, and run
experiments inside the remote workspace according to its own approval mode. The
Research Terminal simply does not prepare the remote environment before launch
in the first beta.

The recommended screen naming scheme is:

```text
rt-<run_slug>-<shard_slug>
```

Use the existing remote screen helpers where possible. Add new helpers only for
Research Terminal-specific state and artifact collection.

Research Servers must not be copied into the ordinary Host list merely to make
monitoring work. For research monitoring, convert a `ResearchServer` into a
transient `HostConfig` in memory and reuse `collect_ssh_snapshot`,
`read_ssh_timeline`, `read_ssh_screen_capture`, and screen input helpers against
that transient config. The transient config lives only for the request and never
persists to `agent-console.toml`.

Concurrency enforcement happens before dispatch. Count active shards assigned to
the same Research Server with statuses `dispatching`, `running`, `waiting`, or
`collecting`; if that count reaches `max_concurrent_shards`, new shards remain
`queued`.

## Shard Prompt Contract

Every dispatched shard prompt should include:

- The run id and shard id.
- The high-level research objective.
- The exact shard assignment.
- The ARIS skill or workflow to use.
- The remote working directory.
- The permission constraints.
- The expected output artifacts.
- A completion instruction: summarize what changed, where artifacts were saved,
  and whether follow-up shards are needed.
- A reminder not to render final scientific verdicts unless the appropriate ARIS
  cross-model or deterministic gate is invoked.

Example skeleton:

```text
You are shard <shard_id> for Research Run <run_id>.

Objective:
<research objective>

Assignment:
<specific shard task>

Use ARIS as the main workflow system. Prefer the named skills below:
<skills>

Expected artifacts:
<artifact whitelist>

When done, write or update the expected artifacts, then report a concise handoff:
- completed work
- artifact paths
- blockers
- proposed next shards, if any

Do not claim final scientific acceptance without the relevant ARIS review,
result-to-claim, or deterministic verification gate.
```

## Artifact Collection

Artifact collection is whitelist-based. Default paths:

- `RESEARCH_BRIEF.md`
- `idea-stage/IDEA_REPORT.md`
- `idea-stage/IDEA_CANDIDATES.md`
- `refine-logs/FINAL_PROPOSAL.md`
- `refine-logs/EXPERIMENT_PLAN.md`
- `refine-logs/EXPERIMENT_TRACKER.md`
- `refine-logs/EXPERIMENT_RESULTS.md`
- `EXPERIMENT_LOG.md`
- `NARRATIVE_REPORT.md`
- `review-stage/AUTO_REVIEW.md`
- `.aris/runs/*.json`
- `research-wiki/query_pack.md`
- Small `results/**/*.json`, `results/**/*.csv`, or `figures/**/*.json` files
  below a configurable size limit.

Default exclusions:

- `data/`
- `datasets/`
- `checkpoints/`
- `*.pt`, `*.pth`, `*.ckpt`, `*.safetensors`
- `wandb/`
- `.git/`
- large logs
- full `.aris/traces/` unless explicitly requested

Collection triggers:

- Automatically attempt a lightweight collection once when a shard transitions
  to `completed`.
- Allow manual `Collect now` and `Recollect` on any shard, including running
  shards.
- Record collection errors without mutating the remote task.

Collection should enforce a per-file size limit and a total collection size
limit per shard. Files that exceed limits are reported as skipped with their
remote path and byte size. This keeps the beta from accidentally downloading
checkpoints or large logs even when they match a broad glob.

Local layout:

```text
research-runs/
  <run_id>/
    run.json
    conversation.jsonl
    summary/
      RESEARCH_RUN_SUMMARY.md
    shards/
      <shard_id>/
        shard.json
        prompt.txt
        transcript-summary.md
        artifacts/
          ...
```

## Data Model

### ResearchServer

```json
{
  "id": "gpu-a",
  "label": "GPU A",
  "ssh": "user@example.com:22",
  "password": null,
  "remote_cwd": "/home/user/research",
  "env_setup": "eval \"$(conda shell.bash hook)\" && conda activate aris",
  "codex_command": "codex",
  "allow_full_access_codex": false,
  "permission_ceiling": "auto_safe_tasks",
  "max_concurrent_shards": 1,
  "tags": ["idea", "experiment", "4090"],
  "enabled": true,
  "imported_from_host_id": "gpu-a"
}
```

### ResearchRun

```json
{
  "id": "rt-20260629-001",
  "title": "Long-context diffusion idea discovery",
  "objective": "...",
  "status": "draft|planned|dispatching|running|collecting|summarized|failed|archived",
  "permission_profile": "auto_safe_tasks",
  "budget": {
    "max_gpu_hours": 20,
    "max_shards": 8
  },
  "created_at": "...",
  "updated_at": "..."
}
```

### ResearchShard

```json
{
  "id": "shard-literature-lens-a",
  "run_id": "rt-20260629-001",
  "title": "Explore retrieval-compression lens",
  "phase": "idea_discovery",
  "status": "draft|queued|dispatching|running|waiting|completed|failed|collecting|collected",
  "risk": "low|medium|high",
  "server_id": "gpu-a",
  "screen_session": "rt-20260629-001-literature-a",
  "remote_cwd": "/home/user/research",
  "prompt": "...",
  "expected_artifacts": ["idea-stage/IDEA_REPORT.md"],
  "artifact_status": "not_collected|collected|partial|failed",
  "last_error": null,
  "created_at": "...",
  "updated_at": "..."
}
```

## Storage

Keep beta state separate from existing runtime files:

- `research-terminal-servers.json`
- `research-terminal-state.json`
- `research-runs/`

Add these paths to `.gitignore` during implementation. The design document does
not make that code change.

Passwords should follow existing Host behavior in the first beta, but the UI
must label them as saved locally. Later work can move secrets into a platform
credential store.

## Backend API Draft

Suggested endpoints under the existing `/agent-console` app:

- `GET /api/research/servers`
- `POST /api/research/servers`
- `DELETE /api/research/servers/{server_id}`
- `POST /api/research/servers/import-host`
- `GET /api/research/runs`
- `POST /api/research/runs`
- `GET /api/research/runs/{run_id}`
- `POST /api/research/runs/{run_id}/plan`
- `POST /api/research/runs/{run_id}/dispatch`
- `GET /api/research/runs/{run_id}/snapshot`
- `POST /api/research/runs/{run_id}/shards/{shard_id}/dispatch`
- `POST /api/research/runs/{run_id}/shards/{shard_id}/collect`
- `POST /api/research/runs/{run_id}/summarize`

The first implementation can keep summarization deterministic and file-based:
list collected artifacts, extract headings and short status snippets, and leave
scientific judgment to ARIS outputs.

The run snapshot endpoint returns research-specific server and shard status by
reusing the SSH collectors against transient configs. It should not modify the
ordinary `/api/snapshot` response or ordinary Hosts page.

## UI Draft

The first beta can extend `agent_console/static/index.html` rather than introduce
a build system.

Views:

- Dashboard tab: current CliDeck console.
- Research Terminal Beta tab or route.
- Research Servers panel.
- New Research Run chat panel.
- Plan Preview panel.
- Run Detail panel.

Run Detail should show a dense operational table:

| Shard | Phase | Server | Screen | Status | Last Activity | Artifacts | Actions |
| --- | --- | --- | --- | --- | --- | --- | --- |

Actions:

- Open transcript/session.
- Send follow-up prompt.
- Collect now.
- Recollect.
- Mark blocked.
- Archive shard.

## Status and Failure Handling

Shard state should be conservative:

- If the transcript says task complete, mark `completed` only after the existing
  collector classifies it as completed or the user manually marks it.
- If a screen disappears before completion, mark `failed` with remote evidence.
- If artifact collection partially succeeds, mark `partial`, keep collected
  files, and show missing paths.
- If a server reaches its concurrency ceiling, queue shards rather than starting
  more screens.
- If a server is disabled mid-run, do not kill existing shards automatically;
  block new dispatches to that server.
- If a follow-up shard is proposed from results, apply permission gates again.

## Security and Safety

- Keep the beta isolated from current Host behavior.
- Require explicit confirmation for high-risk dispatch under restrictive
  profiles.
- Respect server permission ceilings.
- Treat `--dangerously-bypass-approvals-and-sandbox` as an elevated launch mode,
  never the default for imported servers.
- Never default to full workspace artifact sync.
- Never declare research success from transcript language alone.
- Surface remote commands before launch in Plan Preview.

## Implementation Phases

### Phase 1: Server Pool and State

- Add research terminal state files.
- Add Research Server CRUD.
- Add import-from-host copy flow.
- Add tests for validation and persistence.

### Phase 2: Run and Shard Model

- Add run and shard persistence.
- Add deterministic plan preview generation from user objective and ARIS file
  inventory.
- Add permission calculation.
- Add tests for permission ceilings and shard validation.

### Phase 3: Dispatch

- Reuse remote `screen` start helpers.
- Add Research Terminal-specific prompt generation.
- Record screen session and remote cwd per shard.
- Enforce per-server concurrency before launching.
- Reuse SSH collectors through transient ResearchServer-to-HostConfig adapters.
- Add tests using mocked SSH helpers.

### Phase 4: Monitoring UI

- Add beta route/view.
- Show Research Servers, runs, plan preview, and shard status.
- Link shards to existing session/timeline where possible.

### Phase 5: Artifact Collection and Summary

- Add whitelist artifact collection over SSH.
- Store artifacts in `research-runs/<run_id>/shards/<shard_id>/artifacts/`.
- Add `Collect now` and `Recollect`.
- Generate deterministic `RESEARCH_RUN_SUMMARY.md`.
- Add tests for include/exclude behavior and partial collection.

## Testing Strategy

Unit tests:

- Research server validation.
- Import-from-host copying without linkage.
- Permission profile ordering and ceilings.
- Run and shard state transitions.
- Prompt generation.
- Artifact whitelist matching and exclusions.

Server tests:

- CRUD endpoints.
- Plan preview endpoint.
- Dispatch endpoint with mocked SSH.
- Run snapshot endpoint with transient host configs.
- Collect endpoint with mocked remote file listing/copying.
- Summary endpoint with sample artifacts.

Static UI tests:

- Beta entry point renders.
- Server list and import controls exist.
- Plan preview renders shards and permission labels.
- Shard table actions exist.

Manual smoke test:

1. Add a Research Server with a harmless remote directory.
2. Create a `plan_only` run.
3. Generate preview.
4. Switch to `ask_before_dispatch`.
5. Dispatch one low-risk shard to a test screen that writes a small artifact.
6. Collect artifacts.
7. Generate summary.

## Open Questions

- Should Research Terminal allow local machine shards, or only SSH research
  servers in the first beta?
- Should ARIS installation detection be shown per Research Server?
- Should server tags be free text only, or include typed resource fields such as
  GPU model and memory?
- Should remote artifact collection use `scp`, `sftp`, or a small remote Python
  probe that returns base64 payloads for small files?
- Should the beta include a "mark accepted by external gate" field for ARIS
  phases, or simply surface `.aris/runs/*.json` status?

## Recommendation

Build the first beta as a local-first orchestration layer inside CliDeck:

- Separate Research Servers and state.
- Existing remote directories as the default workspace model.
- Permission-gated plan preview before dispatch.
- Remote Codex `screen` shards as the execution unit.
- Whitelist artifact collection.
- Deterministic summary, with scientific verdicts left to ARIS gates.

This gives the user a useful multi-server research cockpit quickly while keeping
the stable CliDeck console untouched and preserving ARIS as the source of truth
for research workflow quality.
