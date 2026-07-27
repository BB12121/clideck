# Persistent Research Manager Context Design

## Goal

Make the ARIS research manager behave like a normal persistent Codex conversation. A project keeps one Codex thread for dialogue continuity, sends only new user intent and compact state deltas on ordinary turns, and automatically rolls over to a fresh thread when the previous thread exceeds its context window.

## Conversation Model

CliDeck remains the durable source of truth for projects, experiments, resources, permissions, and dispatch history. Codex owns conversational reasoning, not persistence of every operational record.

- A newly created or recovered thread receives one bootstrap prompt containing the ARIS manager role, compact output contract, project identity, current workflow gate, and a bounded project summary.
- An existing valid thread receives an incremental prompt containing the new user message plus only the current workflow gate and state changes needed for that turn.
- Recent chat text is not copied into prompts because the Codex thread already contains it.
- Full project memory, full timeline, duplicate event ledgers, and full server inventories are never embedded on every turn.
- Resource candidate IDs remain deterministic and validated by CliDeck. The compact context includes accepted bindings and only the top bounded unresolved candidates when resource matching is relevant.

This slice does not yet expose a new MCP server to Codex. It prepares that boundary by keeping live resource facts in CliDeck and sending only a bounded summary. A later slice can replace even that summary with read-only `get_project_state`, `list_resource_candidates`, and `probe_resources` tools.

## Prompt Shapes

`_build_aris_manager_bootstrap_prompt` contains stable ARIS instructions and a compact response schema. It is used only when CliDeck actually creates or recreates a Codex thread. UUID syntax is not treated as proof that a thread exists. Manager turn startup first attempts `thread/resume` for a stored UUID, recreates on a not-found/invalid-session response, and returns an explicit `created`, `resumed`, or `recreated` transport mode that determines bootstrap versus incremental prompt selection. Initial creation and recreation run under the project-manager lock.

`_build_aris_manager_turn_prompt` contains:

- the new user message, capped at 8,000 characters with an explicit truncation marker while the full text remains in CliDeck history;
- project ID and run ID;
- current ARIS workflow phase and gate;
- a field-level delta from the last compact state sent to this exact thread;
- changed intent/readiness fields, pending action IDs, bindings, or candidates only;
- a short reminder to return the structured envelope.

The complete serialized prompt has a hard ceiling of 40,000 characters after JSON escaping, including instructions, schema, user message, candidates, evidence, actions, and bindings. Long free-form fields are truncated, collections are capped, and duplicate `memory`/`controller_context` objects are removed. If deterministic compaction cannot fit the ceiling, the manager turn is rejected before `turn/start` with a visible local error. Every `manager_turn_started` event persists the canonical bounded state snapshot and its digest. A resumed thread computes a deterministic field-level delta against the latest snapshot previously sent to that same thread; unchanged fields are omitted and an unchanged state sends only the digest. Bootstrap/recreated threads receive the full bounded snapshot.

Candidate projections contain only candidate ID, kind, score, short display name, bounded evidence, and inventory revision. They exclude raw paths, credentials, environment variables, and dataset contents. At most three candidates per kind are sorted deterministically by score then ID. Model decisions continue through the existing fresh packet reconstruction and candidate-ID validator, including after rollover.

## Pending And Final Replies

Starting an asynchronous Codex turn does not create a persisted assistant placeholder. The frontend's transient activity bubble represents running, reconciliation, and approval states. Only a real structured manager summary or a terminal error becomes an assistant chat message.

Reconciliation appends each final manager summary exactly once under the project-manager lock. Delivery idempotence is keyed by the exact `(thread_id, turn_id)` in a durable `manager_reconciled` or `manager_turn_failed` event, never by summary text. The manager payload reports `pending_reconcile`, `reconciled`, or `failed`, allowing the transient indicator to end correctly.

## Context Recovery

Every manager turn start persists a `manager_turn_started` event mapping `source_user_event_id`, the original message, thread ID, turn ID, prompt kind, canonical state snapshot/digest, and recovery attempt. The app-server client normalizes terminal notifications by thread and turn, including `turn/completed` status/error and standalone `error` envelopes, into a bounded per-process terminal-turn cache. On a cache miss, reconciliation calls the Codex 0.139 app-server `thread/read` method with `includeTurns=true` and recovers the exact persisted turn's status, error, and `codexErrorInfo` from rollout history. Reconciliation persists an observed failure as a project event before recovery. This deployment runs one Uvicorn worker; the transaction guarantee is explicitly in-process. After a service restart, a missing thread is recreated on the next user turn; a surviving thread's exact last-turn state is recovered with `thread/read`, so stale work is not reported as active.

During reconciliation, CliDeck checks the normalized terminal state for the exact persisted thread/turn pair. If it failed with `codexErrorInfo=contextWindowExceeded`:

1. Acquire a project-manager recovery lock.
2. Reload the project and turn-start event inside the lock and verify the failed thread/turn is still current.
3. Durably append a recovery-claim event for the source turn before any external side effect. If the failed turn is already a recovery retry or already claimed, stop or reuse the existing recovery result.
4. Create a fresh Codex thread in the same local workspace with the configured model.
5. Start one bootstrap turn containing compact project state and the message associated with the exact `source_user_event_id`.
6. Persist the new thread and turn IDs plus a `manager_restarted` project event linking old and new IDs to the same source user event.
7. Return `pending_reconcile` so normal background reconciliation collects the retry result.

The project-manager lock serializes every chat request for a project, including all ordinary manager turn startup, and covers the complete reconciliation/recovery transaction: thread resume/create, `turn/start`, project state persistence, patch, binding, action, event, retry, and chat delivery side effects. If the same thread already has an active turn, a new request is rejected with a user-facing busy state instead of starting a concurrent turn. Concurrent browser refreshes cannot start duplicate recovery turns because the project and durable claim are reloaded inside the lock. Recovery is attempted once per failed source user event.

Other terminal errors are surfaced in chat once with an actionable message and `failed` manager status. They are not mislabeled as approval waits.

## Safety

- Existing permission profiles, action confirmation, candidate-ID validation, and dispatch rules are unchanged.
- No remote command is run by prompt compaction or thread recovery.
- The original local workspace and server files are not modified.
- Credentials and raw dataset contents are excluded from prompts.
- A recovery thread uses the same project workspace and model settings.

## Testing

- Prompt tests prove bootstrap contains stable instructions, incremental turns omit repeated instructions, and the fully serialized prompt stays at or below 40,000 characters.
- Prompt tests prove full memory, full timeline, and unbounded candidate packets are absent.
- Chat API tests prove pending turns persist only the user message and return manager activity state.
- Reconcile tests prove final summaries append once.
- Recovery tests simulate exact standalone and `turn/completed` context-error envelopes, verify one new thread and retry, verify concurrent/repeated reconcile produces one retry and one set of side effects, and verify a second failure surfaces a terminal error. Restart/notification-loss tests verify `thread/read` recovers the exact terminal turn and a missing thread is recreated.
- Concurrency tests prove two ordinary chat requests cannot start overlapping turns and cannot overwrite `aris_manager_last_turn_id`.
- Candidate tests verify deterministic top-three ordering, no raw paths or credentials, and rejection of stale or invented IDs after rollover.
- Existing manager, permission, resource-binding, desktop launch, mobile/LAN, and full Python tests must remain green.
