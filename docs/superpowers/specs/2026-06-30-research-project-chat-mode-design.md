# Research Project Chat Mode Design

## Summary

Research Project Chat Mode changes Research Terminal Beta from a form-first
launcher into a Codex-like project conversation. The user enters a research
project, describes the direction they want to explore, and the terminal turns
the conversation into ARIS-aware plans, shards, remote dispatches, artifact
collection, and summaries.

The existing Research Terminal backend remains the execution layer. This change
does not replace Research Servers, runs, shards, dispatch, collect, or summarize.
It adds a project-level conversational shell over them so the normal workflow
feels like using local Codex with ARIS, with optional fan-out to multiple
servers.

## Product Goal

The first screen inside Research Terminal Beta should answer:

> "What research project am I in, and what should we explore next?"

It should not first ask the user to manually design a run. The default action is
typing a message. Server settings, shard tables, and buttons remain available,
but they are supporting controls.

## User Story

1. The user opens `Research Terminal Beta`.
2. They see a project conversation, not an empty form wall.
3. They can select or create a research project.
4. They type: "I want to explore this project toward LLM inference
   compression."
5. The terminal creates or updates a Research Run for the active project,
   records the message, reads local ARIS inventory, and returns a plan preview.
6. The user continues conversationally:
   - "Split it into systems and algorithm directions."
   - "Put cheap idea exploration on server-a and smoke experiments on gpu-b."
   - "Dispatch the first low-risk shard."
   - "Collect results and summarize."
7. The terminal keeps the conversation as the main narrative and exposes the
   execution state as a compact side or lower panel.

## UX Requirements

- Keep `Research Terminal Beta` as a separate test entry.
- Default view is a project chat canvas.
- The visible primary input is a textarea with copy similar to:
  `Describe where to push this research project next`.
- The first-run experience should offer one obvious command:
  `Start Project Chat`.
- Server configuration is still editable, but it should be visually secondary.
- Run creation details may be auto-filled from the first message:
  - `run id`: generated from title/time when blank.
  - `title`: derived from the first message or an explicit field.
  - `objective`: the first user message.
- The project conversation should show user and assistant messages in the
  existing chat transcript style.
- The plan preview and shard table remain visible after the conversation
  produces them.
- Advanced controls such as server form, run id, permission profile, and manual
  buttons can stay available in a compact operations panel.

## Backend Requirements

Add a project chat endpoint that wraps existing run/chat/plan behavior:

```text
POST /api/research/projects/chat
```

Request:

```json
{
  "project_id": "current",
  "run_id": "",
  "title": "",
  "message": "I want to explore LLM inference compression.",
  "permission_profile": "ask_before_dispatch"
}
```

Response:

```json
{
  "run": { "...": "ResearchRun" },
  "messages": [{ "role": "user", "text": "..." }],
  "preview": { "...": "plan preview" },
  "shards": [{ "...": "ResearchShard" }],
  "project": {
    "id": "current",
    "title": "Current Project",
    "active_run_id": "rt-..."
  }
}
```

Behavior:

- If `run_id` is blank or missing, create a new Research Run from the message.
- If `run_id` exists, append to that run's conversation and regenerate preview.
- Persist messages using existing `append_research_message`.
- Generate preview using existing `build_research_plan_preview`.
- Do not dispatch automatically in this endpoint.
- Do not introduce an always-on planner LLM service in this step.
- Keep all state in existing research state files for the first pass.

## Frontend Requirements

Reshape `agent_console/static/index.html`:

- Add project chat state:
  - `researchProjectId`
  - `researchProjectTitle`
  - `researchProjectMessage`
- Add DOM markers:
  - `id="research-project-chat"`
  - `id="research-project-message"`
  - `data-research-project-send`
  - `data-research-operations-toggle`
- Add JS function:
  - `sendResearchProjectMessage`
  - `renderResearchProjectHeader`
- Keep existing functions:
  - `saveResearchServer`
  - `createResearchRun`
  - `sendResearchChat`
  - `planResearchRun`
  - `dispatchResearchShard`
  - `collectResearchShard`
  - `summarizeResearchRun`

UI arrangement:

```text
Research Terminal Beta
Project: Current workspace research

┌─────────────────────────────────────────────┐
│ Conversation                                │
│ user / assistant messages                   │
│                                             │
│ [Describe where to push this project next]  │
│ [Send]                                      │
└─────────────────────────────────────────────┘

Plan Preview
Shards
Operations: Servers, permission, manual run controls
```

## Safety And Permission Requirements

- Project chat may create runs and previews.
- Project chat must not dispatch shards automatically.
- Dispatch continues to use existing approval and permission gates.
- Full-access Codex remains opt-in through server config and existing policy.
- Artifact collection remains whitelist-based.

## Testing Requirements

Add tests for:

- Project chat endpoint creates a run when no run id is provided.
- Project chat endpoint appends to an existing run when `run_id` is provided.
- Project chat endpoint returns a preview but does not dispatch.
- Static UI contains project chat markers and JS functions.
- Existing static Research Terminal markers still exist.

## Non-Goals

- No LLM planner process inside the CliDeck server.
- No automatic remote workspace sync.
- No natural-language command parser for dispatch in this first pass.
- No project database separate from existing research state files yet.
- No replacement of ordinary CliDeck Hosts or session pages.

## Recommendation

Implement this as a thin conversational wrapper around the existing beta. The
result should feel much closer to "Codex with ARIS as the research brain and
servers as execution capacity" while keeping the already tested dispatch,
collection, and summary paths intact.
