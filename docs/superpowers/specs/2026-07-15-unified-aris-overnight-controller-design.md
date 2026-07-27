# Unified ARIS Overnight Controller Design

Date: 2026-07-15
Status: approved
Branch: `codex/research-terminal-beta`

## Goal

Normal chat and overnight mode must use one persistent project-scoped Codex thread as the ARIS research manager. Overnight mode changes autonomy and pacing, not scientific intelligence. It repeatedly wakes the same manager, feeds it authoritative state deltas, executes only its validated structured actions, returns execution evidence, and asks the manager to reason again.

## Architectural Rule

There is exactly one scientific decision maker per research project: the persistent ARIS Manager.

- The manager reads and edits the selected local workspace under the configured Codex policy.
- The manager uses ARIS workflow reasoning to understand evidence, choose hypotheses, design experiments, interpret failures, and decide whether to continue, repair, ablate, replicate, or pivot.
- CliDeck owns durable state, permission enforcement, server resource facts, dispatch, monitoring, artifact collection, and action validation.
- Deterministic code may refresh facts and enforce safety, but it must not invent scientific follow-up experiments.

## Shared Normal And Overnight Flow

Both modes use the existing persistent manager thread, compact state snapshots, state deltas, output schema, reconciliation, plan patches, actions, permissions, and project memory.

Normal mode starts a manager turn from a user chat message and waits for the user before another conversational turn unless operational state needs reconciliation.

Overnight mode starts an autonomous continuation turn only when the previous manager turn is terminal and reconciled. The synthetic continuation prompt is sent to the same Codex thread and asks the manager to continue from current evidence without waiting for the user. It is recorded as an overnight controller event rather than a fake user chat message.

Starting overnight mode does not require a thread to have been opened manually. The first autonomous continuation uses the same manager preparation path as normal chat, creating the project thread when absent and resuming it thereafter. Manager startup failure is a visible controller failure; it never enables heuristic research planning.

## Overnight State Machine

Each worker poll performs one bounded state transition:

1. **Manager running**: reconcile the exact active turn. If it is still running or waiting for an app-server approval, record a waiting heartbeat and do not increment the scientific iteration.
2. **Manager completed**: reconcile its structured response exactly once, persist its assistant summary, plan patch, resource decisions, and actions.
3. **Manager actions pending**: execute validated actions within overnight permissions and action budget. Remote work still goes through CliDeck shards and dispatch rules.
4. **Experiments running**: refresh operational status and wait. Completion, failure, and collected artifacts become authoritative project-state changes.
5. **Evidence changed or no work remains**: start the next autonomous continuation turn in the same manager thread with a compact state delta.

An overnight iteration means one reconciled ARIS Manager reasoning round. Polling while a turn or experiment is running does not consume an iteration or count as no progress.

## Concurrency And Idempotency

Every overnight state transition runs under the same per-project manager lock used by normal chat and reconciliation. The worker reloads the project and session inside that lock before side effects. This prevents a user message, browser reconciliation request, and overnight continuation from starting overlapping turns or overwriting each other's project state.

Durable project events claim each autonomous continuation and each reconciled manager turn. A process restart may resume or reconcile an existing claimed turn, but it must not create another continuation for the same unchanged authoritative state digest. Pending actions are consumed from the persistent action ledger; regenerated rule-engine recommendations are never treated as manager instructions.

Before an action causes any external side effect, the worker durably transitions it from `pending` to `running` with a stable attempt identity. A normal completion transitions that same record to `completed` or `failed`. If the process exits after the claim, the action remains `running` and is not automatically executed again; monitoring and the next ARIS Manager round reconcile the uncertain side effect. This deployment retains the existing single-Uvicorn-worker ownership model, with the project lock serializing chat, reconciliation, and overnight transitions inside that process.

## Scientific Follow-Ups

`plan_followups` in overnight mode must carry manager-provided, validated `plan_operations`. The heuristic `fallback_template` may remain for legacy manual compatibility during migration, but the overnight controller must never use it to create research shards.

If the manager is unavailable, returns invalid structured output, or fails terminally, the overnight session records a visible controller failure and retries according to policy. It does not silently replace AI reasoning with a template.

## Conversation And Evidence

- Autonomous turns continue the existing project thread, so prior dialogue and local work remain available naturally.
- Only real manager summaries are appended as assistant chat messages.
- Action results, remote failures, artifact collection, and analysis events are included in the next compact state delta.
- The manager may propose multiple independent shards. The scheduler maps them to currently suitable servers; server selection is not a scientific decision.

## Safety And Stopping

- Existing Codex access mode, approval policy, server permission ceilings, and action validation remain authoritative.
- Overnight full access may pre-authorize validated CliDeck actions, but it does not permit bypassing CliDeck for remote execution.
- Repeated identical failures, time limits, iteration limits, explicit stop, and terminal manager failures remain stopping conditions.
- A manager turn already in progress is never interrupted or duplicated by the overnight worker.
- Worker exceptions and waiting polls do not increment the scientific iteration. A terminal manager failure increments failure accounting once for the exact thread/turn.

## Testing

- A night tick with no active turn starts a continuation on the existing manager thread and does not execute rule-engine `standard_actions`.
- A project with no manager thread creates one through the normal manager preparation path; startup failure is visible and does not run fallback planning.
- A running manager turn is reconciled or waited on without incrementing the scientific iteration.
- A completed manager response creates plan operations/actions through the normal reconciliation path, then overnight execution consumes those actions.
- A manager-provided follow-up plan is used; no overnight path reports `patch_source: fallback_template`.
- Two autonomous rounds reuse one thread and the second prompt contains a state delta rather than a full repeated conversation.
- A busy project lock prevents a concurrent overnight transition.
- A claimed `running` action is not selected again after a simulated restart, and an exception after claim becomes one failed attempt.
- Normal project chat tests remain green.
- End-to-end tests cover manager reasoning -> multi-shard plan -> server dispatch -> result collection -> next manager turn.
