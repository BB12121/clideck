# Research Conversational Orchestrator Design

## Summary

Research Terminal Beta should evolve from "project chat that refreshes a fixed
preview" into a conversational research orchestrator. The user stays in a
normal project conversation, like using local Codex with ARIS skills, while the
terminal maintains a structured research state behind the chat: project intent,
plan revisions, shard graph, resource requests, live server resource snapshots,
dispatch decisions, collected artifacts, and next-step proposals.

This is not a replacement for ARIS. ARIS remains the research workflow contract:
skills create the scientific artifacts, fan-out shards generate breadth, and
quality or acceptance gates remain cross-model or deterministic. CliDeck owns
the operational layer: server pool, live resource discovery, permission gates,
remote Codex sessions, artifact collection, and unified visibility.

## External Design References

The design borrows patterns, not dependencies:

- LangGraph: graph-shaped durable state, interrupts, and resumable human
  checkpoints.
- Temporal: signals and queries for long-running workflows. In CliDeck terms,
  chat messages are signals, while snapshots and summaries are queries.
- AutoGen and CrewAI: multi-agent teams and handoffs, but without making agent
  role theater the source of truth.
- Ray and Dask: resource-aware worker scheduling and queueing.
- Prefect: explicit task states, retries, failure visibility, and operational
  recovery.
- MLflow: experiment, run, metric, and artifact separation.
- OpenHands: central control surface over remote agent runtimes.
- The AI Scientist and Agent Laboratory: end-to-end research lifecycles, with
  the lesson that generated code execution and scientific claims need strong
  gates.
- ARIS fan-out and acceptance-gate contracts: breadth can be same-family, but
  quality verdicts cannot be self-acquitted.

## Current Gap

Current Research Project Chat Mode supports the right interaction shape:

```text
user message -> append conversation -> create or reuse run -> return preview
```

But preview generation is still mostly deterministic and run-objective based.
Follow-up messages are recorded, but they do not yet produce a durable
conversation-derived plan patch, update the run objective, add or retire shards,
or schedule based on live server resources.

The next stage should introduce a structured planning layer between chat and
dispatch:

```text
Project Chat
  -> Project Intent Ledger
  -> PlanPatch
  -> Shard Graph
  -> Live Resource Probe
  -> Scheduler Decision
  -> Permission Gate
  -> Dispatch / Queue / Hold
```

## Product Goal

The user should be able to enter a research project and talk normally:

```text
I want to push this toward low-bit KV cache compression. First explore
literature and two cheap pilot directions. Do not launch big GPU runs yet.
```

The system should respond by updating the research project state:

- Refine the project intent.
- Create or update candidate shards.
- Mark resource needs for each shard.
- Recommend servers using live resource state.
- Explain which actions are ready, queued, blocked, or need approval.
- Dispatch only when permission policy allows it.

## Principles

1. Conversation is the primary interface.
2. Structured state is the source of truth.
3. Every chat turn may produce a plan patch.
4. Dispatch is separate from planning.
5. Server configuration is editable, but dispatch uses live resource probes.
6. Unknown resource state is conservative: queue, hold, or ask.
7. Same-family fan-out may generate candidates but must not judge final quality.
8. Scientific verdicts remain ARIS-gated.
9. The existing CliDeck dashboard, Hosts page, session pages, and mobile pairing
   must stay untouched.

## Core Concepts

### ResearchProject

A project is the long-lived conversation container. It may contain multiple runs
over time, but the first implementation can keep one active run per project.

```json
{
  "id": "current",
  "title": "Current workspace research",
  "active_run_id": "rt-...",
  "intent": {
    "direction": "LLM inference compression",
    "constraints": ["avoid large GPU runs for now"],
    "preferred_workflows": ["idea-discovery", "research-lit"],
    "open_questions": ["which KV cache compression lens is most promising?"]
  },
  "created_at": "...",
  "updated_at": "..."
}
```

### Conversation Message

Messages remain append-only. Assistant messages should include both readable
text and optional structured metadata for future UI rendering.

```json
{
  "role": "assistant",
  "text": "I updated the plan with two low-risk exploration shards.",
  "metadata": {
    "plan_revision_id": "rev-003",
    "patch_id": "patch-003",
    "dispatch_decisions": ["hold:shard-kv-lit", "ready:shard-kv-ideas"]
  }
}
```

### PlanPatch

PlanPatch is the main new abstraction. Each chat turn produces a proposed patch
against the project state. This makes the system auditable and lets the UI show
"what changed" before execution.

```json
{
  "id": "patch-003",
  "project_id": "current",
  "run_id": "rt-...",
  "source_message_id": "msg-...",
  "operations": [
    {
      "op": "update_intent",
      "path": "/constraints/-",
      "value": "no large GPU experiments until idea review"
    },
    {
      "op": "create_shard",
      "shard": {
        "id": "shard-kv-lit",
        "title": "KV cache compression literature lens",
        "phase": "idea_discovery",
        "risk": "low",
        "resource_request": {
          "kind": "literature",
          "gpu": "none",
          "estimated_hours": 0.5,
          "preferred_tags": ["cheap", "idea"]
        }
      }
    }
  ],
  "status": "proposed|applied|rejected",
  "created_at": "..."
}
```

The first implementation can generate PlanPatch deterministically from rules
and templates. A later implementation may call a planner agent, but the planner
must still emit PlanPatch JSON that the server validates.

### Shard Graph

Shards are no longer only a fixed set of three preview rows. They become a graph
of work items with dependencies and status.

```json
{
  "id": "shard-smoke-exp",
  "run_id": "rt-...",
  "title": "Smoke experiment for KV quantization",
  "phase": "smoke_experiment",
  "depends_on": ["shard-kv-lit", "shard-kv-ideas"],
  "status": "draft|ready|queued|dispatching|running|waiting|completed|failed|collected|blocked",
  "risk": "medium",
  "resource_request": {
    "kind": "smoke_experiment",
    "gpu": "required",
    "min_vram_gb": 24,
    "estimated_hours": 2,
    "exclusive_gpu": false,
    "preferred_tags": ["4090", "cheap"],
    "avoid_tags": ["expensive", "a100"]
  }
}
```

### Live Resource Snapshot

ResearchServer remains user-editable. It stores stable connection and policy
settings. Live resources are observed separately before scheduling.

Probe commands should be lightweight and read-only:

- `nvidia-smi --query-gpu=... --format=csv,noheader,nounits`
- `df -Pk <remote_cwd>`
- `uptime` or `/proc/loadavg`
- `screen -ls`
- optional process scan for active Codex / Python tasks

Probe result:

```json
{
  "server_id": "gpu-a",
  "observed_at": "...",
  "online": true,
  "remote_cwd_ok": true,
  "loadavg_1m": 2.1,
  "disk_free_gb": 480,
  "gpus": [
    {
      "index": 0,
      "name": "NVIDIA RTX 4090",
      "memory_total_mb": 24564,
      "memory_free_mb": 21012,
      "utilization_gpu": 8,
      "temperature_c": 45
    }
  ],
  "screen_sessions": ["rt-20260630-shard-a"],
  "active_research_shards": 1,
  "probe_status": "ok|partial|failed",
  "error": null
}
```

Resource snapshots should have a short TTL, for example 30-120 seconds. A
dispatch request may reuse a fresh snapshot, but must refresh if stale.

## Scheduling Model

Scheduling is a filter-then-score pipeline.

### Hard Filters

Reject or hold a server when:

- Server is disabled.
- SSH probe fails.
- `remote_cwd` is unavailable.
- Permission ceiling blocks the shard.
- Active shard count exceeds `max_concurrent_shards`.
- Required GPU is missing.
- Free VRAM is below `min_vram_gb`.
- Disk free space is below the request threshold.
- A shard dependency is incomplete.

### Score

For remaining candidates, score by:

- Preferred tag match.
- Avoid tag penalty.
- GPU fit without wasting premium hardware.
- Lower current active shard count.
- Higher free VRAM.
- Lower GPU utilization.
- Recent success rate.
- User-declared cost preference.

The scheduler returns a decision rather than mutating immediately:

```json
{
  "shard_id": "shard-kv-lit",
  "decision": "ready|queue|hold|ask|blocked",
  "server_id": "cpu-a",
  "score": 0.83,
  "reasons": ["matches tags: idea, cheap", "no GPU required", "server online"],
  "blocking_reasons": []
}
```

### Dispatch Policies

Policy combines run permission, server ceiling, shard risk, and resource
decision:

- `plan_only`: never dispatch.
- `ask_before_dispatch`: always require user approval.
- `auto_safe_tasks`: auto-dispatch low-risk, no-GPU literature, idea, summary,
  and status shards when resource probes are healthy.
- `manual_follow_up`: allow the first approved batch, then ask for new shards
  generated from results.
- `full_auto_within_budget`: auto-dispatch inside run budget, server ceiling,
  resource limits, and hard-confirmation rules.

Hard confirmations always override automation:

- Long or expensive GPU jobs.
- A100 or premium tag use when avoidable.
- Full-access Codex launch.
- Destructive commands.
- Workspace sync or large artifact transfer.
- Any final scientific quality verdict.

## Chat Turn Flow

```text
1. User sends message.
2. Server appends user message.
3. Build context:
   - project intent
   - recent messages
   - current shards
   - ARIS inventory
   - latest resource snapshots if fresh
4. Generate PlanPatch.
5. Validate PlanPatch schema and safety.
6. Apply patch to intent and shard graph.
7. Probe resources for shards that are ready or requested for dispatch.
8. Run scheduler.
9. Apply permission policy:
   - preview only
   - ask for approval
   - queue
   - dispatch safe shard
10. Append assistant message with a readable summary and structured metadata.
11. Return project, messages, plan revision, shards, resource snapshots, and
    decisions.
```

The early implementation can stop at step 8 and return decisions without
automatic dispatch. The next slice can enable `auto_safe_tasks`.

## API Additions

Suggested endpoints:

- `GET /api/research/projects`
- `GET /api/research/projects/{project_id}`
- `POST /api/research/projects/chat`
- `GET /api/research/projects/{project_id}/plan`
- `POST /api/research/projects/{project_id}/plan/patches/{patch_id}/apply`
- `POST /api/research/servers/probe`
- `GET /api/research/servers/resources`
- `POST /api/research/runs/{run_id}/schedule`
- `POST /api/research/runs/{run_id}/dispatch-ready`

The current `/api/research/projects/chat` can evolve without breaking callers by
adding response fields:

```json
{
  "project": {},
  "run": {},
  "messages": [],
  "intent": {},
  "plan_revision": {},
  "patch": {},
  "shards": [],
  "resource_snapshots": [],
  "dispatch_decisions": []
}
```

## UI Changes

The Project Chat panel stays primary. Below or beside it, show compact
operational sections:

- Plan changes from the latest message.
- Shard graph grouped by phase and status.
- Dispatch decisions: ready, queued, held, blocked, approval needed.
- Live resource snapshot per server with age and probe status.
- Operations panel for server editing and manual run controls.

Recommended labels:

- "Ready to dispatch"
- "Waiting for resources"
- "Needs approval"
- "Blocked"
- "Running"
- "Collected"

The UI should avoid requiring the user to think in run ids first. Run ids and
server probes remain visible for debugging and control.

## ARIS Compatibility

Shard prompts should be ARIS-native. Each shard must include:

- Research objective and current project intent.
- Exact shard assignment.
- Suggested ARIS skill or workflow.
- Expected artifact paths.
- Resource and permission constraints.
- Completion handoff instructions.
- Reminder that final scientific verdicts require ARIS review/result gates.

Fan-out shards may generate candidates, retrieve papers, draft options, or run
experiments. They must not declare novelty, correctness, publishability, or
claim support unless the relevant ARIS gate is invoked.

## Failure Handling

- Probe failure: mark resource state `unknown`, do not auto-dispatch.
- Partial probe: allow no-GPU low-risk tasks only if required fields are known.
- Server offline: hold shards and show retry action.
- Resource busy: queue shards and re-check later.
- Shard dependency incomplete: hold with dependency reason.
- Dispatch failure: mark shard failed or queued depending on error type.
- Artifact collection partial: preserve collected files and list skipped paths.
- Planner emits invalid patch: reject patch, append assistant error, keep state
  unchanged.

## Implementation Phases

### Phase A: Durable Project Intent and PlanPatch

- Add ResearchProject persistence.
- Add PlanPatch schema and validator.
- Update project chat endpoint to produce and apply deterministic patches.
- Preserve existing fixed preview as fallback.
- Add tests for multi-turn intent updates and patch validation.

### Phase B: Dynamic Shard Graph

- Extend ResearchShard with dependencies and resource_request.
- Replace fixed three-shard preview with patch-created shards.
- Keep compatibility with existing plan endpoint.
- Add tests for create/update/retire shard operations.

### Phase C: Live Resource Probe

- Add lightweight SSH resource probe for Research Servers.
- Store recent snapshots separately from server config.
- Add API endpoint and UI resource display.
- Add tests with mocked SSH output for GPU, disk, offline, and partial probe.

### Phase D: Scheduler Decisions

- Implement filter-then-score scheduler.
- Return dispatch decisions from project chat and schedule endpoint.
- Add queue/hold/blocked status reasons.
- Add tests for dynamic resource matching and unknown-resource conservatism.

### Phase E: Permissioned Auto-Dispatch

- Enable `auto_safe_tasks` for low-risk no-GPU shards only.
- Keep `ask_before_dispatch` as default.
- Require approval for GPU, high-risk, full-access, or expensive shards.
- Add tests proving project chat cannot bypass dispatch gates.

### Phase F: Monitoring and Next-Step Loop

- Poll running shards.
- Collect artifacts opportunistically when completed.
- Feed artifact summaries into the next project chat context.
- Generate next-step proposals as PlanPatch, not free-form commands.

## First Implementation Slice Recommendation

Implement Phase A and the read-only part of Phase C first:

1. Durable project intent.
2. PlanPatch JSON schema.
3. Deterministic patch generation for common chat intents:
   - add direction
   - add constraint
   - create idea/lit shard
   - create smoke experiment shard
   - request no dispatch / safe dispatch
4. Resource probe endpoint and resource snapshot model.
5. UI display of latest resource state.

Do not enable automatic dispatch in the first slice. Once the state model and
resource probes are stable, enable `auto_safe_tasks` as a separate tested
feature.

## Open Questions

- Should resource probes run only on demand, or also on a background interval
  while Research Terminal is open?
- Should queued shards auto-dispatch when resources free, or require a chat turn
  / refresh action in the first beta?
- Should projects be explicitly named and selectable now, or should the first
  implementation keep a single `current` project?
- Should resource snapshots include cost labels, or should cost remain a manual
  server tag for now?
- Should `auto_safe_tasks` include coding-only shards on trusted CPU servers, or
  only literature/idea/summary shards?

