# Local Research Controller Execution Design

Date: 2026-07-13
Status: proposed
Branch: `codex/research-terminal-beta`

## Problem

The ARIS Manager currently behaves too much like an orchestration-only planner. It runs in a persistent Codex thread rooted at the selected local project, but its prompt restricts command and file activity. As a result, requests such as "inspect the project and summarize our current research direction" can be answered from CliDeck's structured state without actually reading the local repository.

The research controller must instead behave like a normal local Codex research agent. It should understand and maintain the local project, while GPU-heavy and long-running experiments remain auditable server shards managed by CliDeck.

## Goals

- Let the persistent ARIS Manager read, search, and analyze the selected local workspace.
- Let it make small local code or research-document changes and run lightweight local checks.
- Use native Codex app-server sandbox and approval controls, adjustable while the conversation is active.
- Preserve the existing project conversation, model, reasoning effort, approvals, timeline, and structured research loop.
- Route training, GPU evaluation, large data preparation, and parallel experiments to research servers.
- Keep every remote dispatch, status transition, artifact collection, and analysis result in CliDeck state.

## Non-Goals

- Running GPU training locally from the controller.
- Letting the controller bypass CliDeck and SSH directly to research servers.
- Automatically merging arbitrary server-side source changes back into the local project in this slice.
- Building a second independent controller thread.

## Controller Role

One persistent Codex thread remains the project-level ARIS Manager. Its current working directory is the selected local workspace. It has two responsibilities in the same conversation:

1. Local research work: inspect papers and code, understand the baseline, use ARIS skills, edit small files, run unit tests or lightweight CPU smoke checks, and synthesize collected evidence.
2. Orchestration: propose structured CliDeck actions for server probing, preparation, experiment scheduling, monitoring, artifact collection, analysis, and follow-up planning.

The controller may execute the first category directly. It must express the second category through the existing structured action envelope rather than launching remote work itself.

## Permission Model

Each `ResearchProject` stores two controller settings:

- `aris_manager_access_mode`: `read_only`, `workspace_write`, or `full_access`.
- `aris_manager_approval_policy`: `untrusted`, `on_request`, or `never`.

New research projects default to `workspace_write` and `on_request`. Existing serialized projects that do not contain the new fields migrate to `read_only` and `on_request`; the migration is schema-versioned and emits a `controller_permission_migrated` project event. No migration guesses which project is current or silently upgrades authority. After deployment, this task performs one explicit, audited settings request for project `ai-bddb1094`, setting it to `workspace_write/on_request` in response to the user's approved option 1.

CliDeck maps these settings to native Codex app-server `turn/start` fields:

| CliDeck mode | Codex sandboxPolicy |
| --- | --- |
| `read_only` | `{ "type": "readOnly", "networkAccess": false }` |
| `workspace_write` | `{ "type": "workspaceWrite", "writableRoots": [resolved_workspace], "networkAccess": false, "excludeTmpdirEnvVar": true, "excludeSlashTmp": true }` |
| `full_access` | `{ "type": "dangerFullAccess" }` |

Approval mapping is `untrusted` -> `untrusted`, `on_request` -> `on-request`, and `never` -> `never`.

The settings and validated absolute `cwd` are sent explicitly on every manager turn and recovery turn. Codex treats them as sticky for subsequent turns, so changing the setting affects the existing conversation without recreating it or losing memory. Approval requests continue to use the current manager approvals API and UI.

Codex read-only mode is not a project-only filesystem boundary: it can read outside the selected workspace. The UI describes it as "no writes" rather than "workspace-only visibility." Workspace-write mode is the bounded-write mode; both temporary-root exclusions are enabled so the selected absolute workspace is its only CliDeck-declared writable root.

If no valid absolute local workspace is selected, or if the selected path no longer exists or resolves outside the recorded project root, CliDeck does not start or resume a tool-enabled manager turn. It returns a deterministic "select a valid local project" response. Omitting `cwd` is forbidden because a persistent Codex thread could otherwise retain a stale sticky directory.

## Task Routing

The controller prompt defines two task classes.

### Local Tasks

The controller may perform these within its active Codex permission settings:

- Read and search local source, papers, configs, logs, and existing research notes.
- Use local ARIS skills for project understanding, literature synthesis, idea refinement, experiment planning, and result analysis.
- Edit research notes, plans, small utilities, configuration, and bounded code changes.
- Run formatting, static analysis, unit tests, and short CPU smoke checks.
- Inspect local Git when present, without requiring Git for project understanding.

### Server Tasks

The controller must create or update shards and propose CliDeck actions for:

- GPU training or evaluation.
- Multi-seed, multi-configuration, ablation, or parallel experiments.
- Long-running jobs or jobs requiring a server-specific environment.
- Large dataset download, materialization, or preprocessing.
- Work that depends on server-bound code, data, checkpoints, or accelerators.

The prompt explicitly forbids direct SSH or out-of-band remote launches. Existing action validation remains the authoritative dispatch boundary for work represented in CliDeck. In the default `workspace_write` mode, shell network access is disabled, which blocks ordinary direct SSH and shell downloads while leaving brokered CliDeck actions available.

Local-versus-remote task routing is still a behavioral policy, not a complete security boundary: a local GPU is not hidden by the Codex sandbox, and `full_access` can bypass filesystem and network restrictions. The UI warns that `full_access`, especially with `never`, makes server-only routing advisory. CliDeck does not claim it can technically prevent every locally issued training command in that mode.

## Prompt And Response Contract

Bootstrap and incremental prompts identify the controller as a local research Codex with permission to use tools. They must not say that all commands or file mutations are forbidden.

The structured final response remains required so reconciliation continues to work. Tool calls may occur before the final JSON. CliDeck passes the complete manager response schema through app-server `turn/start.outputSchema` and reconciles only the terminal turn's final assistant item, never JSON-shaped text from command output, tool output, deltas, or earlier assistant items. The response schema gains an optional `local_work` object:

```json
{
  "summary": "what was inspected or changed locally",
  "files_changed": ["relative/path"],
  "checks_run": ["test or analysis command"],
  "next_remote_work": ["optional shard ids"]
}
```

CliDeck validates relative paths against traversal, bounds array lengths and text sizes, and records this as an idempotent `manager_local_work` project event keyed by thread and turn. `files_changed` and `checks_run` are controller-reported summaries, not verified audit evidence. Empty or absent local work remains valid for conversational and orchestration-only turns.

## Data Flow

1. The user selects a local project and sends a message in the research conversation.
2. CliDeck resumes the persistent project Codex thread with the local workspace as `cwd`.
3. CliDeck supplies model, effort, immutable per-turn sandbox and approval policy snapshots, validated absolute `cwd`, output schema, state delta, accepted resource bindings, and the user message.
4. Codex may use local tools under the selected policy.
5. Codex returns the structured manager response.
6. CliDeck reconciles intent, shards, actions, resource decisions, and optional local-work metadata.
7. Local lightweight work remains in the project workspace. Remote experiment intents enter the existing scheduler and permission pipeline.

## UI

The manager settings area places controller execution settings next to model and reasoning effort:

- Access segmented control: Read only / Workspace write / Full access.
- Approval menu: Ask for unsafe work / Ask when requested / Never ask.

The simplified page exposes the current mode in its essential project settings. Permission controls remain editable during an active turn: changes are saved immediately and apply to the next turn, while the active turn keeps its immutable snapshot. Existing model and effort controls may retain their current active-turn behavior.

The settings endpoint uses PATCH-style presence semantics: omitted fields remain unchanged. It validates exact enums, uses the same per-project lock as chat and reconciliation, reloads the latest project before a field-level save, and emits a `manager_settings_updated` event. `full_access` or `never` requires a conspicuous confirmation in the UI and an explicit confirmation field in the API request. The endpoint uses the same local-origin/LAN authentication and request-integrity guard as other privileged CliDeck actions.

## Safety And Failure Handling

- Writable roots are limited to the selected local workspace in `workspace_write` mode.
- The selected workspace is resolved and validated as an existing absolute directory before every turn; symlink/reparse-point behavior is tested and cannot silently retarget a stored writable root.
- A missing or invalid workspace cannot produce a writable-root policy or resume a sticky tool-enabled thread.
- Invalid mode or approval values are rejected by the API.
- App-server approval requests remain visible and resolvable through the existing manager approval endpoints.
- Direct server execution remains prohibited in controller instructions; remote work must use CliDeck actions.
- If app-server rejects a requested policy, the turn fails visibly with the policy error. CliDeck does not silently downgrade permissions.
- Every `manager_turn_started` event records the effective access mode, approval policy, resolved workspace, and exact app-server policy objects.
- Recovery turns use the interrupted turn's recorded immutable policy snapshot, not mutable current project settings.
- Settings updates and reconciliation both hold the same per-project lock and reload before field-level writes, preventing a completed stale turn from overwriting a newer permission choice.

## Compatibility

- Existing persistent manager thread IDs and chat history are retained.
- State gains an explicit schema version. Existing projects missing controller permission fields migrate conservatively to `read_only/on_request`; new projects default to `workspace_write/on_request`.
- Existing callers that omit sandbox and approval options retain current app-server behavior.
- Research run permission profiles and per-server permission ceilings remain separate from local controller permissions.

## Testing

- Model round-trip tests for both new project fields and invalid values.
- App-server client tests asserting exact `approvalPolicy` and `sandboxPolicy` payloads.
- Tests for `outputSchema` and terminal-final-item-only reconciliation when tool output contains envelope-shaped JSON.
- Manager start, resume, and recovery tests proving policies are passed on every turn.
- Prompt tests proving local analysis and bounded edits are allowed while direct remote execution remains prohibited.
- Reconciliation tests for optional `local_work` project events.
- API and static UI tests for dynamic settings.
- Tests for PATCH presence semantics, settings/reconciliation races, immutable interrupted-turn recovery snapshots, and idempotent `local_work` events.
- Tests for missing, deleted, relative, symlinked, or reparse-point workspaces and stale sticky `cwd` prevention.
- Tests for temporary-root exclusions, full-access/never confirmation, policy rejection without silent downgrade, and privileged endpoint origin/authentication guards.
- Regression tests proving accepted server bindings still control experiment shard working directories.
- Full test suite, Python compilation, diff checks, service restart, and browser validation in both simplified and advanced modes.

## Acceptance Criteria

- Asking the controller to inspect the project causes a normal Codex turn that can read local files and report findings.
- In `workspace_write`, the controller can make a small local edit or write a research note and run a lightweight check under native approvals.
- Under the default `workspace_write` policy, a request to run a GPU experiment produces a server shard/action instead of a local training command; the UI accurately labels this routing as advisory under `full_access`.
- Changing access or approval settings does not lose the conversation and applies by the next turn.
- Server experiments continue to use accepted project code bindings and remain visible in CliDeck records.
