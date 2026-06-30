# Research Continuous Orchestrator Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn Research Terminal Beta project chat into a durable continuous research orchestrator that records project intent, plan changes, events, live resource snapshots, and dispatch suggestions without automatically launching expensive work.

**Architecture:** Keep project chat as the primary entry point and add a structured orchestration layer inside the existing JSON-backed research state. Chat and progress events create validated `PlanPatch` records; patches update project intent and the shard graph; a read-only resource probe feeds a scheduler that returns `ready`, `queue`, `hold`, `ask`, or `blocked` decisions. The first slice stops before automatic dispatch and preserves existing run, dispatch, collect, mobile, and LAN behavior.

**Tech Stack:** FastAPI, Python dataclasses and JSON state files, existing SSH collector helpers, static HTML/CSS/JS, Python `unittest`.

## Global Constraints

- Keep `Research Terminal Beta` as a separate test entry.
- Conversation remains the primary project interface.
- Project chat is continuous: every user message may create a new event, patch, shard update, and scheduling decision.
- Non-chat events must be representable in the same event log, even if only chat and resource probe events are wired in this slice.
- Server configuration remains user-editable and stable; live resource state is stored separately as snapshots.
- Unknown or stale live resource state is conservative: return `hold`, `queue`, or `ask`, never auto-dispatch.
- Default orchestration mode is `suggest_next`.
- Project chat must not dispatch shards automatically.
- Dispatch continues to use existing approval and permission gates.
- Full-access Codex remains opt-in through server config and existing policy.
- Artifact collection remains whitelist-based.
- No background daemon, polling loop, or automatic queued dispatch in this slice.
- No LLM planner process inside the CliDeck server in this slice.
- No automatic remote workspace sync.
- ARIS remains the scientific workflow and quality-gate contract.
- Do not replace ordinary CliDeck Hosts, session pages, mobile APK control, LAN pairing, or QR pairing behavior.
- Do not discard the existing untracked `tests/agent_console/test_start_scripts.py` file.

---

## File Structure

- Modify `agent_console/research.py`: research project, intent, event, patch, resource request, resource snapshot, and scheduler dataclasses; JSON persistence helpers; deterministic patch generation; patch application; scheduling helper.
- Modify `agent_console/collectors/ssh.py`: one read-only research resource probe using the existing `_run_probe` transport.
- Modify `agent_console/server.py`: import new helpers, evolve `POST /api/research/projects/chat`, add resource probe and read endpoints, add schedule endpoint, record events for existing collect/summarize actions where useful.
- Modify `agent_console/static/index.html`: add compact operational panels under project chat for plan changes, events, resource snapshots, and dispatch decisions; add resource probe action.
- Modify `tests/agent_console/test_research.py`: model, persistence, patch, resource snapshot, and scheduler unit tests.
- Modify `tests/agent_console/test_server.py`: API behavior tests for project chat continuity, probe endpoint, schedule endpoint, and collect events.
- Modify `tests/agent_console/test_static_ui.py`: static marker tests for the new project-chat-first operational UI.

---

### Task 1: Project Intent, Event Log, and Patch Persistence

**Files:**
- Modify: `agent_console/research.py`
- Test: `tests/agent_console/test_research.py`

**Interfaces:**
- Produces:
  - `ORCHESTRATION_MODES: set[str]`
  - `EVENT_TYPES: set[str]`
  - `PLAN_PATCH_STATUSES: set[str]`
  - `ResearchIntent`
  - `ResearchProject`
  - `ProjectEvent`
  - `PlanPatch`
  - `load_research_projects(path: Path | None = None) -> list[ResearchProject]`
  - `save_research_project(project: ResearchProject, path: Path | None = None) -> ResearchProject`
  - `load_project_events(project_id: str, path: Path | None = None) -> list[ProjectEvent]`
  - `append_project_event(event: ProjectEvent, path: Path | None = None) -> ProjectEvent`
  - `load_plan_patches(project_id: str, path: Path | None = None) -> list[PlanPatch]`
  - `save_plan_patch(patch: PlanPatch, path: Path | None = None) -> PlanPatch`
  - `project_event_id() -> str`
  - `plan_patch_id() -> str`
  - `load_or_create_research_project(project_id: str, title: str, run_id: str | None, path: Path | None = None) -> ResearchProject`
- Consumes existing helpers: `load_research_state`, `write_research_state`, `_required_text`, `_text`, `_optional_text`, `_text_list`, `_choice`, `now_iso`

- [ ] **Step 1: Write failing project persistence tests**

Add these imports to `tests/agent_console/test_research.py`:

```python
    PlanPatch,
    ProjectEvent,
    ResearchIntent,
    ResearchProject,
    append_project_event,
    load_or_create_research_project,
    load_plan_patches,
    load_project_events,
    load_research_projects,
    save_plan_patch,
    save_research_project,
```

Add this test method to `ResearchModelPersistenceTests`:

```python
    def test_research_project_event_and_patch_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            project = ResearchProject(
                id="current",
                title="Compression project",
                active_run_id="rt-test",
                intent=ResearchIntent(
                    direction="LLM inference compression",
                    constraints=["avoid large GPU runs"],
                    preferred_workflows=["idea-discovery"],
                    open_questions=["which KV cache lens is promising?"],
                ),
            )
            saved_project = save_research_project(project, path)
            event = append_project_event(
                ProjectEvent(
                    id="evt-test",
                    project_id="current",
                    run_id="rt-test",
                    type="user_message",
                    source="chat",
                    payload={"message": "Explore low-bit KV cache compression."},
                ),
                path,
            )
            patch = save_plan_patch(
                PlanPatch(
                    id="patch-test",
                    project_id="current",
                    run_id="rt-test",
                    source_event_id=event.id,
                    operations=[
                        {"op": "update_intent", "path": "/direction", "value": "low-bit KV cache compression"}
                    ],
                ),
                path,
            )

            projects = load_research_projects(path)
            events = load_project_events("current", path)
            patches = load_plan_patches("current", path)

        self.assertEqual(saved_project.intent.direction, "LLM inference compression")
        self.assertEqual(projects[0].active_run_id, "rt-test")
        self.assertEqual(events[0].payload["message"], "Explore low-bit KV cache compression.")
        self.assertEqual(patch.status, "proposed")
        self.assertEqual(patches[0].operations[0]["op"], "update_intent")
```

Add this test method:

```python
    def test_load_or_create_research_project_defaults_to_suggest_next(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"

            created = load_or_create_research_project("current", "Current workspace research", "rt-test", path)
            loaded = load_or_create_research_project("current", "Ignored title", None, path)

        self.assertEqual(created.id, "current")
        self.assertEqual(created.active_run_id, "rt-test")
        self.assertEqual(created.orchestration_mode, "suggest_next")
        self.assertEqual(loaded.title, "Current workspace research")
        self.assertEqual(loaded.active_run_id, "rt-test")
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_research_project_event_and_patch_round_trip tests.agent_console.test_research.ResearchModelPersistenceTests.test_load_or_create_research_project_defaults_to_suggest_next -v
```

Expected: FAIL with import errors for `ResearchProject`, `ProjectEvent`, `PlanPatch`, or missing persistence helpers.

- [ ] **Step 3: Add constants and dataclasses**

In `agent_console/research.py`, add these constants near the existing status constants:

```python
ORCHESTRATION_MODES = {"manual", "suggest_next", "auto_safe", "budgeted_auto"}
EVENT_TYPES = {
    "user_message",
    "assistant_message",
    "resource_snapshot",
    "shard_started",
    "shard_completed",
    "artifact_collected",
    "shard_failed",
    "approval_granted",
    "approval_denied",
    "review_verdict",
    "summary_created",
}
PLAN_PATCH_STATUSES = {"proposed", "applied", "rejected"}
```

Add these dataclasses after `ResearchBudget`:

```python
@dataclass
class ResearchIntent:
    direction: str = ""
    constraints: list[str] = field(default_factory=list)
    preferred_workflows: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, row: dict[str, Any] | None) -> "ResearchIntent":
        data = row if isinstance(row, dict) else {}
        return cls(
            direction=_text(data.get("direction"), ""),
            constraints=_text_list(data.get("constraints")),
            preferred_workflows=_text_list(data.get("preferred_workflows")),
            open_questions=_text_list(data.get("open_questions")),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ResearchProject:
    id: str
    title: str
    active_run_id: str | None = None
    intent: ResearchIntent = field(default_factory=ResearchIntent)
    orchestration_mode: str = "suggest_next"
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "ResearchProject":
        return cls(
            id=_required_text(row.get("id"), "id"),
            title=_required_text(row.get("title"), "title"),
            active_run_id=_optional_text(row.get("active_run_id")),
            intent=ResearchIntent.from_dict(row.get("intent") if isinstance(row.get("intent"), dict) else None),
            orchestration_mode=_choice(_text(row.get("orchestration_mode"), "suggest_next"), ORCHESTRATION_MODES, "orchestration_mode"),
            created_at=_text(row.get("created_at"), now_iso()),
            updated_at=_text(row.get("updated_at"), now_iso()),
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["intent"] = self.intent.to_dict()
        return data


@dataclass
class ProjectEvent:
    id: str
    project_id: str
    run_id: str | None
    type: str
    source: str
    subject_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=now_iso)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "ProjectEvent":
        payload = row.get("payload")
        return cls(
            id=_required_text(row.get("id"), "id"),
            project_id=_required_text(row.get("project_id"), "project_id"),
            run_id=_optional_text(row.get("run_id")),
            type=_choice(_text(row.get("type"), "user_message"), EVENT_TYPES, "type"),
            source=_required_text(row.get("source"), "source"),
            subject_id=_optional_text(row.get("subject_id")),
            payload=payload if isinstance(payload, dict) else {},
            created_at=_text(row.get("created_at"), now_iso()),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PlanPatch:
    id: str
    project_id: str
    run_id: str
    source_event_id: str | None
    operations: list[dict[str, Any]] = field(default_factory=list)
    status: str = "proposed"
    created_at: str = field(default_factory=now_iso)
    applied_at: str | None = None

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "PlanPatch":
        operations = row.get("operations")
        return cls(
            id=_required_text(row.get("id"), "id"),
            project_id=_required_text(row.get("project_id"), "project_id"),
            run_id=_required_text(row.get("run_id"), "run_id"),
            source_event_id=_optional_text(row.get("source_event_id")),
            operations=[item for item in operations if isinstance(item, dict)] if isinstance(operations, list) else [],
            status=_choice(_text(row.get("status"), "proposed"), PLAN_PATCH_STATUSES, "status"),
            created_at=_text(row.get("created_at"), now_iso()),
            applied_at=_optional_text(row.get("applied_at")),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
```

- [ ] **Step 4: Add ID and persistence helpers**

In `agent_console/research.py`, add these helpers near the existing research state functions:

```python
def project_event_id() -> str:
    return f"evt-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 100000:05d}"


def plan_patch_id() -> str:
    return f"patch-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 100000:05d}"


def load_research_projects(path: Path | None = None) -> list[ResearchProject]:
    rows = load_research_state(path).get("projects")
    return [ResearchProject.from_dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def save_research_project(project: ResearchProject, path: Path | None = None) -> ResearchProject:
    target = path or STATE_FILE
    state = load_research_state(target)
    rows = [row for row in load_research_projects(target) if row.id != project.id]
    saved = replace(project, updated_at=now_iso())
    rows.append(saved)
    rows.sort(key=lambda row: row.created_at)
    state["projects"] = [row.to_dict() for row in rows]
    state.setdefault("runs", [run.to_dict() for run in load_research_runs(target)])
    state.setdefault("shards", {})
    state.setdefault("events", {})
    state.setdefault("patches", {})
    write_research_state(state, target)
    return saved


def load_or_create_research_project(
    project_id: str,
    title: str,
    run_id: str | None,
    path: Path | None = None,
) -> ResearchProject:
    normalized_id = _required_text(project_id, "project_id")
    for project in load_research_projects(path):
        if project.id == normalized_id:
            if run_id and project.active_run_id != run_id:
                return save_research_project(replace(project, active_run_id=run_id), path)
            return project
    return save_research_project(
        ResearchProject(
            id=normalized_id,
            title=_text(title, "Current workspace research"),
            active_run_id=run_id,
            orchestration_mode="suggest_next",
        ),
        path,
    )


def load_project_events(project_id: str, path: Path | None = None) -> list[ProjectEvent]:
    rows = load_research_state(path).get("events", {}).get(project_id)
    return [ProjectEvent.from_dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def append_project_event(event: ProjectEvent, path: Path | None = None) -> ProjectEvent:
    target = path or STATE_FILE
    state = load_research_state(target)
    events = state.setdefault("events", {})
    rows = [row.to_dict() for row in load_project_events(event.project_id, target)]
    saved = ProjectEvent.from_dict(event.to_dict())
    rows.append(saved.to_dict())
    events[event.project_id] = rows[-500:]
    state.setdefault("projects", [project.to_dict() for project in load_research_projects(target)])
    state.setdefault("runs", [run.to_dict() for run in load_research_runs(target)])
    state.setdefault("shards", {})
    state.setdefault("patches", {})
    write_research_state(state, target)
    return saved


def load_plan_patches(project_id: str, path: Path | None = None) -> list[PlanPatch]:
    rows = load_research_state(path).get("patches", {}).get(project_id)
    return [PlanPatch.from_dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def save_plan_patch(patch: PlanPatch, path: Path | None = None) -> PlanPatch:
    target = path or STATE_FILE
    state = load_research_state(target)
    patches = state.setdefault("patches", {})
    rows = [row for row in load_plan_patches(patch.project_id, target) if row.id != patch.id]
    saved = PlanPatch.from_dict(patch.to_dict())
    rows.append(saved)
    rows.sort(key=lambda row: row.created_at)
    patches[patch.project_id] = [row.to_dict() for row in rows[-200:]]
    state.setdefault("projects", [project.to_dict() for project in load_research_projects(target)])
    state.setdefault("runs", [run.to_dict() for run in load_research_runs(target)])
    state.setdefault("shards", {})
    state.setdefault("events", {})
    write_research_state(state, target)
    return saved
```

- [ ] **Step 5: Run tests to verify they pass**

Run:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_research_project_event_and_patch_round_trip tests.agent_console.test_research.ResearchModelPersistenceTests.test_load_or_create_research_project_defaults_to_suggest_next -v
```

Expected: PASS.

- [ ] **Step 6: Commit Task 1**

Run:

```bash
git add agent_console/research.py tests/agent_console/test_research.py
git commit -m "feat: persist research project orchestration state"
```

Expected: commit succeeds. Confirm `tests/agent_console/test_start_scripts.py` remains untracked if it was untracked before.

---

### Task 2: PlanPatch Generation and Shard Graph Application

**Files:**
- Modify: `agent_console/research.py`
- Test: `tests/agent_console/test_research.py`

**Interfaces:**
- Consumes:
  - `ResearchProject`
  - `ResearchRun`
  - `ResearchShard`
  - `ProjectEvent`
  - `PlanPatch`
  - `render_shard_prompt(run: ResearchRun, shard: ResearchShard, assignment: str | None = None) -> str`
- Produces:
  - `RESOURCE_GPU_MODES: set[str]`
  - `ResourceRequest`
  - `validate_plan_patch(patch: PlanPatch) -> None`
  - `generate_plan_patch_from_event(project: ResearchProject, run: ResearchRun, event: ProjectEvent, shards: list[ResearchShard]) -> PlanPatch`
  - `apply_plan_patch(project: ResearchProject, run: ResearchRun, shards: list[ResearchShard], patch: PlanPatch) -> tuple[ResearchProject, ResearchRun, list[ResearchShard], PlanPatch]`
- Extends:
  - `SHARD_STATUSES` includes `"ready"` and `"blocked"`
  - `ResearchShard` gains `depends_on: list[str]` and `resource_request: ResourceRequest`

- [ ] **Step 1: Write failing patch application tests**

Add `ResourceRequest`, `apply_plan_patch`, `generate_plan_patch_from_event`, and `validate_plan_patch` to the imports in `tests/agent_console/test_research.py`.

Add this test method:

```python
    def test_generate_plan_patch_updates_intent_and_creates_idempotent_shards(self):
        project = ResearchProject(id="current", title="Compression", active_run_id="rt-test")
        run = ResearchRun(id="rt-test", title="Compression", objective="Explore compression")
        event = ProjectEvent(
            id="evt-user",
            project_id="current",
            run_id="rt-test",
            type="user_message",
            source="chat",
            payload={"message": "Explore low-bit KV cache compression. No large GPU runs yet; start with literature and two pilot ideas."},
        )

        patch = generate_plan_patch_from_event(project, run, event, [])
        updated_project, updated_run, shards, applied = apply_plan_patch(project, run, [], patch)
        second_project, second_run, second_shards, second_patch = apply_plan_patch(updated_project, updated_run, shards, patch)

        self.assertEqual(applied.status, "applied")
        self.assertEqual(second_patch.status, "applied")
        self.assertIn("low-bit KV cache compression", updated_project.intent.direction)
        self.assertIn("no large GPU runs yet", [item.lower() for item in updated_project.intent.constraints])
        self.assertEqual(updated_run.objective, updated_project.intent.direction)
        self.assertEqual(len(shards), 3)
        self.assertEqual(len(second_shards), 3)
        self.assertEqual(sorted(shard.id for shard in shards), sorted(shard.id for shard in second_shards))
        self.assertTrue(all(shard.prompt for shard in shards))
        self.assertEqual(shards[0].resource_request.gpu, "none")
```

Add this test method:

```python
    def test_validate_plan_patch_rejects_unsafe_operations(self):
        patch = PlanPatch(
            id="patch-bad",
            project_id="current",
            run_id="rt-test",
            source_event_id="evt-test",
            operations=[{"op": "dispatch_shard", "shard_id": "shard-idea"}],
        )

        with self.assertRaises(ValueError) as ctx:
            validate_plan_patch(patch)

        self.assertIn("unsupported plan operation", str(ctx.exception))
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_generate_plan_patch_updates_intent_and_creates_idempotent_shards tests.agent_console.test_research.ResearchModelPersistenceTests.test_validate_plan_patch_rejects_unsafe_operations -v
```

Expected: FAIL because `ResourceRequest`, patch generation, and patch application do not exist.

- [ ] **Step 3: Add ResourceRequest and extend ResearchShard**

In `agent_console/research.py`, change `SHARD_STATUSES` to include `ready` and `blocked`:

```python
SHARD_STATUSES = {"draft", "ready", "queued", "dispatching", "running", "waiting", "completed", "failed", "collecting", "collected", "blocked"}
RESOURCE_GPU_MODES = {"none", "preferred", "required"}
```

Add this dataclass before `ResearchShard`:

```python
@dataclass
class ResourceRequest:
    kind: str = "literature"
    gpu: str = "none"
    min_vram_gb: int | None = None
    estimated_hours: float | None = None
    exclusive_gpu: bool = False
    preferred_tags: list[str] = field(default_factory=list)
    avoid_tags: list[str] = field(default_factory=list)
    min_disk_free_gb: int = 5

    @classmethod
    def from_dict(cls, row: dict[str, Any] | None) -> "ResourceRequest":
        data = row if isinstance(row, dict) else {}
        estimated = data.get("estimated_hours")
        if isinstance(estimated, bool) or not isinstance(estimated, (int, float)):
            estimated_value = None
        elif estimated <= 0:
            estimated_value = None
        else:
            estimated_value = float(estimated)
        return cls(
            kind=_text(data.get("kind"), "literature"),
            gpu=_choice(_text(data.get("gpu"), "none"), RESOURCE_GPU_MODES, "resource_request.gpu"),
            min_vram_gb=_optional_positive_int(data.get("min_vram_gb"), "resource_request.min_vram_gb"),
            estimated_hours=estimated_value,
            exclusive_gpu=_bool(data.get("exclusive_gpu"), False, "resource_request.exclusive_gpu"),
            preferred_tags=_text_list(data.get("preferred_tags")),
            avoid_tags=_text_list(data.get("avoid_tags")),
            min_disk_free_gb=_positive_int(data.get("min_disk_free_gb", 5), "resource_request.min_disk_free_gb"),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
```

Add these fields to `ResearchShard`:

```python
    depends_on: list[str] = field(default_factory=list)
    resource_request: ResourceRequest = field(default_factory=ResourceRequest)
```

In `ResearchShard.from_dict`, add:

```python
            depends_on=_text_list(row.get("depends_on")),
            resource_request=ResourceRequest.from_dict(row.get("resource_request") if isinstance(row.get("resource_request"), dict) else None),
```

Change `ResearchShard.to_dict` to preserve the nested dataclass explicitly:

```python
    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["resource_request"] = self.resource_request.to_dict()
        return data
```

- [ ] **Step 4: Add deterministic patch helpers**

In `agent_console/research.py`, add these helpers after `build_research_plan_preview`:

```python
SUPPORTED_PLAN_OPERATIONS = {"update_intent", "create_or_update_shard"}


def validate_plan_patch(patch: PlanPatch) -> None:
    if not patch.operations:
        raise ValueError("plan patch must contain at least one operation")
    for operation in patch.operations:
        op = operation.get("op")
        if op not in SUPPORTED_PLAN_OPERATIONS:
            raise ValueError(f"unsupported plan operation: {op}")
        if op == "update_intent":
            path = operation.get("path")
            if path not in {"/direction", "/constraints/-", "/preferred_workflows/-", "/open_questions/-"}:
                raise ValueError(f"unsupported intent path: {path}")
            value = operation.get("value")
            if not isinstance(value, str) or not value.strip():
                raise ValueError("intent operation value must be a non-empty string")
        if op == "create_or_update_shard":
            shard = operation.get("shard")
            if not isinstance(shard, dict):
                raise ValueError("create_or_update_shard requires shard object")
            ResearchShard.from_dict(shard)


def generate_plan_patch_from_event(
    project: ResearchProject,
    run: ResearchRun,
    event: ProjectEvent,
    shards: list[ResearchShard],
) -> PlanPatch:
    message = _text(event.payload.get("message"), "") if isinstance(event.payload, dict) else ""
    existing_ids = {shard.id for shard in shards}
    operations: list[dict[str, Any]] = []
    direction = _infer_direction(message, project.intent.direction or run.objective)
    if direction and direction != project.intent.direction:
        operations.append({"op": "update_intent", "path": "/direction", "value": direction})
    for constraint in _infer_constraints(message):
        if constraint not in project.intent.constraints:
            operations.append({"op": "update_intent", "path": "/constraints/-", "value": constraint})
    for workflow in _infer_workflows(message):
        if workflow not in project.intent.preferred_workflows:
            operations.append({"op": "update_intent", "path": "/preferred_workflows/-", "value": workflow})
    for spec in _default_shard_specs(run.id, message):
        if spec["id"] not in existing_ids:
            operations.append({"op": "create_or_update_shard", "shard": spec})
    if not operations:
        operations.append({"op": "update_intent", "path": "/open_questions/-", "value": "Continue from the latest project message."})
    patch = PlanPatch(
        id=plan_patch_id(),
        project_id=project.id,
        run_id=run.id,
        source_event_id=event.id,
        operations=operations,
    )
    validate_plan_patch(patch)
    return patch


def apply_plan_patch(
    project: ResearchProject,
    run: ResearchRun,
    shards: list[ResearchShard],
    patch: PlanPatch,
) -> tuple[ResearchProject, ResearchRun, list[ResearchShard], PlanPatch]:
    validate_plan_patch(patch)
    intent = replace(project.intent)
    shard_by_id = {shard.id: shard for shard in shards}
    for operation in patch.operations:
        op = operation.get("op")
        if op == "update_intent":
            value = _required_text(operation.get("value"), "operation.value")
            path = operation.get("path")
            if path == "/direction":
                intent = replace(intent, direction=value)
            elif path == "/constraints/-" and value not in intent.constraints:
                intent.constraints.append(value)
            elif path == "/preferred_workflows/-" and value not in intent.preferred_workflows:
                intent.preferred_workflows.append(value)
            elif path == "/open_questions/-" and value not in intent.open_questions:
                intent.open_questions.append(value)
        elif op == "create_or_update_shard":
            shard = ResearchShard.from_dict(operation["shard"])
            existing = shard_by_id.get(shard.id)
            if existing:
                shard_by_id[shard.id] = replace(
                    existing,
                    title=shard.title,
                    phase=shard.phase,
                    risk=shard.risk,
                    expected_artifacts=shard.expected_artifacts,
                    depends_on=shard.depends_on,
                    resource_request=shard.resource_request,
                    prompt=shard.prompt or existing.prompt,
                )
            else:
                shard_by_id[shard.id] = shard
    direction = intent.direction or run.objective
    updated_project = replace(project, intent=intent, active_run_id=run.id, updated_at=now_iso())
    updated_run = replace(run, objective=direction, updated_at=now_iso())
    updated_shards = sorted(shard_by_id.values(), key=lambda row: row.created_at)
    applied_patch = replace(patch, status="applied", applied_at=now_iso())
    return updated_project, updated_run, updated_shards, applied_patch
```

Add these private helpers below the patch helpers:

```python
def _infer_direction(message: str, fallback: str) -> str:
    text = " ".join(message.split())
    if not text:
        return fallback
    lowered = text.lower()
    for marker in ("explore ", "toward ", "push this toward ", "方向", "研究"):
        index = lowered.find(marker)
        if index >= 0:
            return text[index + len(marker):].strip(".。 ")[:220] or fallback
    return text[:220]


def _infer_constraints(message: str) -> list[str]:
    lowered = message.lower()
    constraints: list[str] = []
    if "no large gpu" in lowered or "do not launch big gpu" in lowered or "不要大gpu" in lowered or "不要大型gpu" in lowered:
        constraints.append("no large GPU runs yet")
    if "avoid a100" in lowered or "stop using the a100" in lowered or "不用a100" in lowered:
        constraints.append("avoid A100 unless explicitly approved")
    if "no dispatch" in lowered or "不要分派" in lowered or "先别跑" in lowered:
        constraints.append("do not dispatch without explicit approval")
    return constraints


def _infer_workflows(message: str) -> list[str]:
    lowered = message.lower()
    workflows: list[str] = []
    if "literature" in lowered or "paper" in lowered or "文献" in lowered:
        workflows.append("research-lit")
    if "idea" in lowered or "方向" in lowered or "想法" in lowered:
        workflows.append("idea-discovery")
    if "experiment" in lowered or "smoke" in lowered or "pilot" in lowered or "实验" in lowered:
        workflows.append("experiment-plan")
    return workflows


def _default_shard_specs(run_id: str, message: str) -> list[dict[str, Any]]:
    lowered = message.lower()
    specs = [
        _shard_spec(
            run_id,
            "shard-lit",
            "Literature and prior-work lens",
            "research_lit",
            "low",
            "Use ARIS research-lit and novelty-check to map closely related work and summarize gaps.",
            ["RESEARCH_BRIEF.md", "idea-stage/IDEA_REPORT.md"],
            ResourceRequest(kind="literature", gpu="none", estimated_hours=0.5, preferred_tags=["cheap", "idea"]),
        ),
        _shard_spec(
            run_id,
            "shard-ideas",
            "Candidate research directions",
            "idea_discovery",
            "low",
            "Use ARIS idea-discovery to propose multiple candidate directions and rank cheap next steps.",
            ["idea-stage/IDEA_CANDIDATES.md", "idea-stage/IDEA_REPORT.md"],
            ResourceRequest(kind="idea", gpu="none", estimated_hours=0.5, preferred_tags=["cheap", "idea"]),
        ),
    ]
    if any(token in lowered for token in ("experiment", "smoke", "pilot", "实验")):
        specs.append(
            _shard_spec(
                run_id,
                "shard-smoke",
                "Small smoke experiment plan",
                "smoke_experiment",
                "medium",
                "Use ARIS experiment-plan to outline the smallest smoke experiment without launching a large run.",
                ["refine-logs/EXPERIMENT_PLAN.md", "refine-logs/EXPERIMENT_TRACKER.md"],
                ResourceRequest(
                    kind="smoke_experiment",
                    gpu="preferred",
                    min_vram_gb=20,
                    estimated_hours=2,
                    preferred_tags=["4090", "cheap"],
                    avoid_tags=["a100", "expensive"],
                    min_disk_free_gb=20,
                ),
                depends_on=["shard-lit", "shard-ideas"],
            )
        )
    return specs


def _shard_spec(
    run_id: str,
    shard_id: str,
    title: str,
    phase: str,
    risk: str,
    assignment: str,
    artifacts: list[str],
    request: ResourceRequest,
    depends_on: list[str] | None = None,
) -> dict[str, Any]:
    run = ResearchRun(id=run_id, title="Research project", objective="Research project")
    shard = ResearchShard(
        id=shard_id,
        run_id=run_id,
        title=title,
        phase=phase,
        status="draft",
        risk=risk,
        expected_artifacts=artifacts,
        depends_on=depends_on or [],
        resource_request=request,
    )
    shard.prompt = render_shard_prompt(run, shard, assignment=assignment)
    return shard.to_dict()
```

- [ ] **Step 5: Run patch tests**

Run:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_generate_plan_patch_updates_intent_and_creates_idempotent_shards tests.agent_console.test_research.ResearchModelPersistenceTests.test_validate_plan_patch_rejects_unsafe_operations -v
```

Expected: PASS.

- [ ] **Step 6: Run existing research model tests**

Run:

```bash
python -m unittest tests.agent_console.test_research -v
```

Expected: PASS. If `test_build_plan_preview_assigns_enabled_tagged_servers` fails because `ResearchShard.to_dict()` now includes `resource_request`, keep the existing assertions and do not remove the new field.

- [ ] **Step 7: Commit Task 2**

Run:

```bash
git add agent_console/research.py tests/agent_console/test_research.py
git commit -m "feat: apply conversational research plan patches"
```

Expected: commit succeeds.

---

### Task 3: Project Chat Orchestration Response

**Files:**
- Modify: `agent_console/server.py`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- Consumes:
  - `append_research_message`
  - `append_project_event`
  - `apply_plan_patch`
  - `generate_plan_patch_from_event`
  - `load_or_create_research_project`
  - `load_project_events`
  - `save_plan_patch`
  - `save_research_project`
  - `save_research_run`
  - `save_research_shards`
- Produces extended `POST /api/research/projects/chat` response:
  - Existing fields remain: `project`, `run`, `messages`, `preview`, `shards`
  - New fields: `intent`, `events`, `patch`, `dispatch_decisions`, `resource_snapshots`

- [ ] **Step 1: Write failing server tests for continuous chat**

Add this test method to `AgentConsoleServerTests` in `tests/agent_console/test_server.py` near the existing project chat tests:

```python
    def test_research_project_chat_records_events_patch_and_shards_without_dispatch(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "cpu-a",
                    "label": "CPU A",
                    "ssh": "alice@cpu-a",
                    "remote_cwd": "/repo",
                    "tags": ["idea", "cheap"],
                },
            )
            with patch.object(server, "start_ssh_screen_session") as start:
                response = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "current",
                        "title": "Compression project",
                        "message": "Explore low-bit KV cache compression. No large GPU runs yet; start with literature and ideas.",
                        "permission_profile": "ask_before_dispatch",
                    },
                )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("intent", data)
        self.assertIn("events", data)
        self.assertIn("patch", data)
        self.assertIn("dispatch_decisions", data)
        self.assertIn("resource_snapshots", data)
        self.assertEqual(data["project"]["orchestration_mode"], "suggest_next")
        self.assertIn("low-bit KV cache compression", data["intent"]["direction"])
        self.assertEqual(data["events"][0]["type"], "user_message")
        self.assertEqual(data["patch"]["status"], "applied")
        self.assertGreaterEqual(len(data["shards"]), 2)
        self.assertEqual(data["dispatch_decisions"], [])
        start.assert_not_called()
```

Add this test method:

```python
    def test_research_project_chat_followup_updates_same_project_without_duplicate_shards(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            first = client.post(
                "/api/research/projects/chat",
                json={"project_id": "current", "message": "Explore low-bit KV cache compression with literature first."},
            )
            run_id = first.json()["run"]["id"]
            second = client.post(
                "/api/research/projects/chat",
                json={"project_id": "current", "run_id": run_id, "message": "Also prepare one small smoke experiment, but avoid A100."},
            )

        self.assertEqual(second.status_code, 200)
        data = second.json()
        self.assertEqual(data["run"]["id"], run_id)
        self.assertIn("avoid A100 unless explicitly approved", data["intent"]["constraints"])
        self.assertEqual(len(data["events"]), 4)
        shard_ids = [row["id"] for row in data["shards"]]
        self.assertEqual(len(shard_ids), len(set(shard_ids)))
        self.assertIn("shard-smoke", shard_ids)
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_chat_records_events_patch_and_shards_without_dispatch tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_chat_followup_updates_same_project_without_duplicate_shards -v
```

Expected: FAIL because project chat does not return the new fields or persist patch-created shards.

- [ ] **Step 3: Update server imports**

In `agent_console/server.py`, extend the `from agent_console.research import (...)` list with:

```python
    ProjectEvent,
    append_project_event,
    apply_plan_patch,
    generate_plan_patch_from_event,
    load_or_create_research_project,
    load_plan_patches,
    load_project_events,
    load_research_projects,
    load_resource_snapshots,
    project_event_id,
    save_plan_patch,
    save_research_project,
```

If `load_resource_snapshots` does not exist until Task 4, omit it in this task and return an empty list directly.

- [ ] **Step 4: Replace `api_research_project_chat` body**

Replace the current `api_research_project_chat` implementation in `agent_console/server.py` with:

```python
    @app.post("/api/research/projects/chat")
    def api_research_project_chat(payload: dict[str, Any] = Body(...)) -> dict:
        project_id = _payload_optional_text(payload, "project_id") or "current"
        run_id = _payload_optional_text(payload, "run_id")
        message = _screen_input_text({"text": payload.get("message")})
        project_title = _payload_optional_text(payload, "title") or "Current workspace research"
        if run_id:
            run = _research_run_or_404(app, run_id)
        else:
            try:
                run = save_research_run(research_project_run_from_chat_payload(payload), _research_state_path(app))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            project = load_or_create_research_project(project_id, project_title, run.id, _research_state_path(app))
            user_message = append_research_message(run.id, "user", message, _research_runs_dir(app))
            user_event = append_project_event(
                ProjectEvent(
                    id=project_event_id(),
                    project_id=project.id,
                    run_id=run.id,
                    type="user_message",
                    source="chat",
                    payload={"message": message, "message_created_at": user_message["created_at"]},
                ),
                _research_state_path(app),
            )
            existing_shards = load_research_shards(run.id, _research_state_path(app))
            patch = generate_plan_patch_from_event(project, run, user_event, existing_shards)
            updated_project, updated_run, updated_shards, applied_patch = apply_plan_patch(project, run, existing_shards, patch)
            saved_project = save_research_project(updated_project, _research_state_path(app))
            saved_run = save_research_run(updated_run, _research_state_path(app))
            saved_shards = save_research_shards(saved_run.id, updated_shards, _research_state_path(app))
            saved_patch = save_plan_patch(applied_patch, _research_state_path(app))
            assistant_text = (
                f"Updated the project intent and applied {len(saved_patch.operations)} plan changes. "
                "I will suggest next dispatches after resource probes; nothing was dispatched automatically."
            )
            assistant_message = append_research_message(saved_run.id, "assistant", assistant_text, _research_runs_dir(app))
            append_project_event(
                ProjectEvent(
                    id=project_event_id(),
                    project_id=saved_project.id,
                    run_id=saved_run.id,
                    type="assistant_message",
                    source="orchestrator",
                    payload={
                        "message": assistant_text,
                        "message_created_at": assistant_message["created_at"],
                        "patch_id": saved_patch.id,
                    },
                ),
                _research_state_path(app),
            )
            preview = build_research_plan_preview(saved_run, load_research_servers(_research_servers_path(app)), _aris_inventory())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "project": saved_project.to_dict(),
            "run": saved_run.to_dict(),
            "messages": load_research_messages(saved_run.id, _research_runs_dir(app)),
            "preview": preview,
            "intent": saved_project.intent.to_dict(),
            "events": [event.to_dict() for event in load_project_events(saved_project.id, _research_state_path(app))],
            "patch": saved_patch.to_dict(),
            "shards": [shard.to_dict() for shard in saved_shards],
            "resource_snapshots": [],
            "dispatch_decisions": [],
        }
```

- [ ] **Step 5: Run project chat tests**

Run:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_chat_creates_run_and_preview_without_dispatch tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_chat_appends_to_existing_run tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_chat_records_events_patch_and_shards_without_dispatch tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_chat_followup_updates_same_project_without_duplicate_shards -v
```

Expected: PASS. Existing project chat tests must keep passing with the extra fields.

- [ ] **Step 6: Commit Task 3**

Run:

```bash
git add agent_console/server.py tests/agent_console/test_server.py
git commit -m "feat: orchestrate research project chat turns"
```

Expected: commit succeeds.

---

### Task 4: Live Resource Snapshot Model and Probe API

**Files:**
- Modify: `agent_console/research.py`
- Modify: `agent_console/collectors/ssh.py`
- Modify: `agent_console/server.py`
- Test: `tests/agent_console/test_research.py`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- Produces in `agent_console/research.py`:
  - `ResearchGpu`
  - `ResearchResourceSnapshot`
  - `resource_snapshot_from_probe_payload(server: ResearchServer, payload: dict[str, Any], error: str | None = None) -> ResearchResourceSnapshot`
  - `load_resource_snapshots(path: Path | None = None) -> list[ResearchResourceSnapshot]`
  - `save_resource_snapshot(snapshot: ResearchResourceSnapshot, path: Path | None = None) -> ResearchResourceSnapshot`
  - `latest_resource_snapshots(path: Path | None = None, ttl_seconds: int = 120) -> list[ResearchResourceSnapshot]`
- Produces in `agent_console/collectors/ssh.py`:
  - `probe_ssh_research_resources(ssh_target: str, remote_cwd: str, password: str | None = None, timeout_seconds: int = 15) -> tuple[dict[str, Any], str | None]`
- Produces in `agent_console/server.py`:
  - `POST /api/research/servers/probe`
  - `GET /api/research/servers/resources`

- [ ] **Step 1: Write failing resource model tests**

Add `ResearchGpu`, `ResearchResourceSnapshot`, `latest_resource_snapshots`, `resource_snapshot_from_probe_payload`, `save_resource_snapshot`, and `load_resource_snapshots` to the imports in `tests/agent_console/test_research.py`.

Add this test method:

```python
    def test_resource_snapshot_round_trip_and_latest_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            server = ResearchServer(id="gpu-a", label="GPU A", ssh="alice@gpu-a", remote_cwd="/repo")
            snapshot = resource_snapshot_from_probe_payload(
                server,
                {
                    "online": True,
                    "remote_cwd_ok": True,
                    "loadavg_1m": 1.25,
                    "disk_free_gb": 480,
                    "gpus": [
                        {
                            "index": 0,
                            "name": "NVIDIA RTX 4090",
                            "memory_total_mb": 24564,
                            "memory_free_mb": 21012,
                            "utilization_gpu": 8,
                            "temperature_c": 45,
                        }
                    ],
                    "screen_sessions": ["rt-test-shard-lit"],
                    "active_research_shards": 1,
                    "probe_status": "ok",
                },
            )
            save_resource_snapshot(snapshot, path)
            loaded = load_resource_snapshots(path)
            latest = latest_resource_snapshots(path, ttl_seconds=120)

        self.assertEqual(loaded[0].server_id, "gpu-a")
        self.assertTrue(loaded[0].online)
        self.assertEqual(loaded[0].gpus[0].memory_free_mb, 21012)
        self.assertEqual(latest[0].server_label, "GPU A")
```

Add this test method:

```python
    def test_failed_resource_snapshot_is_conservative(self):
        server = ResearchServer(id="gpu-a", label="GPU A", ssh="alice@gpu-a", remote_cwd="/repo")

        snapshot = resource_snapshot_from_probe_payload(server, {}, error="ssh exited with code 255")

        self.assertFalse(snapshot.online)
        self.assertFalse(snapshot.remote_cwd_ok)
        self.assertEqual(snapshot.probe_status, "failed")
        self.assertIn("ssh exited", snapshot.error)
```

- [ ] **Step 2: Write failing API test**

Add this test method to `tests/agent_console/test_server.py`:

```python
    def test_research_server_probe_saves_resource_snapshot(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"},
            )
            with patch.object(
                server,
                "probe_ssh_research_resources",
                return_value=(
                    {
                        "online": True,
                        "remote_cwd_ok": True,
                        "disk_free_gb": 100,
                        "gpus": [{"index": 0, "name": "RTX 4090", "memory_total_mb": 24564, "memory_free_mb": 22000}],
                        "screen_sessions": [],
                        "active_research_shards": 0,
                        "probe_status": "ok",
                    },
                    None,
                ),
            ) as probe:
                response = client.post("/api/research/servers/probe", json={"server_id": "gpu-a"})
                resources = client.get("/api/research/servers/resources")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["snapshots"][0]["server_id"], "gpu-a")
        self.assertEqual(response.json()["snapshots"][0]["gpus"][0]["memory_free_mb"], 22000)
        self.assertEqual(resources.json()["snapshots"][0]["probe_status"], "ok")
        probe.assert_called_once_with("alice@gpu-a", "/repo", password=None, timeout_seconds=15)
```

- [ ] **Step 3: Run tests to verify they fail**

Run:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_resource_snapshot_round_trip_and_latest_filter tests.agent_console.test_research.ResearchModelPersistenceTests.test_failed_resource_snapshot_is_conservative tests.agent_console.test_server.AgentConsoleServerTests.test_research_server_probe_saves_resource_snapshot -v
```

Expected: FAIL because resource snapshot classes and probe route do not exist.

- [ ] **Step 4: Add resource snapshot dataclasses and helpers**

In `agent_console/research.py`, add this constant near the other status constants:

```python
RESOURCE_PROBE_STATUSES = {"ok", "partial", "failed"}
```

Add these dataclasses after `ResourceRequest`:

```python
@dataclass
class ResearchGpu:
    index: int
    name: str = ""
    memory_total_mb: int | None = None
    memory_free_mb: int | None = None
    utilization_gpu: int | None = None
    temperature_c: int | None = None

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "ResearchGpu":
        return cls(
            index=_non_negative_int(row.get("index", 0), "gpu.index"),
            name=_text(row.get("name"), ""),
            memory_total_mb=_optional_non_negative_int(row.get("memory_total_mb"), "gpu.memory_total_mb"),
            memory_free_mb=_optional_non_negative_int(row.get("memory_free_mb"), "gpu.memory_free_mb"),
            utilization_gpu=_optional_non_negative_int(row.get("utilization_gpu"), "gpu.utilization_gpu"),
            temperature_c=_optional_int(row.get("temperature_c"), "gpu.temperature_c"),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ResearchResourceSnapshot:
    server_id: str
    server_label: str
    observed_at: str = field(default_factory=now_iso)
    online: bool = False
    remote_cwd_ok: bool = False
    loadavg_1m: float | None = None
    disk_free_gb: int | None = None
    gpus: list[ResearchGpu] = field(default_factory=list)
    screen_sessions: list[str] = field(default_factory=list)
    active_research_shards: int = 0
    probe_status: str = "failed"
    error: str | None = None

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "ResearchResourceSnapshot":
        gpus = row.get("gpus")
        loadavg = row.get("loadavg_1m")
        return cls(
            server_id=_required_text(row.get("server_id"), "server_id"),
            server_label=_text(row.get("server_label"), row.get("server_id")),
            observed_at=_text(row.get("observed_at"), now_iso()),
            online=_bool(row.get("online"), False, "online"),
            remote_cwd_ok=_bool(row.get("remote_cwd_ok"), False, "remote_cwd_ok"),
            loadavg_1m=float(loadavg) if isinstance(loadavg, (int, float)) and not isinstance(loadavg, bool) else None,
            disk_free_gb=_optional_non_negative_int(row.get("disk_free_gb"), "disk_free_gb"),
            gpus=[ResearchGpu.from_dict(item) for item in gpus if isinstance(item, dict)] if isinstance(gpus, list) else [],
            screen_sessions=_text_list(row.get("screen_sessions")),
            active_research_shards=_non_negative_int(row.get("active_research_shards", 0), "active_research_shards"),
            probe_status=_choice(_text(row.get("probe_status"), "failed"), RESOURCE_PROBE_STATUSES, "probe_status"),
            error=_optional_text(row.get("error")),
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["gpus"] = [gpu.to_dict() for gpu in self.gpus]
        return data
```

Add these helpers near the existing state helpers:

```python
def resource_snapshot_from_probe_payload(
    server: ResearchServer,
    payload: dict[str, Any],
    error: str | None = None,
) -> ResearchResourceSnapshot:
    if error:
        return ResearchResourceSnapshot(
            server_id=server.id,
            server_label=server.label,
            online=False,
            remote_cwd_ok=False,
            probe_status="failed",
            error=error,
        )
    row = dict(payload)
    row["server_id"] = server.id
    row["server_label"] = server.label
    row["observed_at"] = now_iso()
    row["probe_status"] = _choice(_text(row.get("probe_status"), "ok"), RESOURCE_PROBE_STATUSES, "probe_status")
    row["online"] = _bool(row.get("online"), True, "online")
    row["remote_cwd_ok"] = _bool(row.get("remote_cwd_ok"), False, "remote_cwd_ok")
    return ResearchResourceSnapshot.from_dict(row)


def load_resource_snapshots(path: Path | None = None) -> list[ResearchResourceSnapshot]:
    rows = load_research_state(path).get("resource_snapshots")
    return [ResearchResourceSnapshot.from_dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def save_resource_snapshot(snapshot: ResearchResourceSnapshot, path: Path | None = None) -> ResearchResourceSnapshot:
    target = path or STATE_FILE
    state = load_research_state(target)
    rows = [row for row in load_resource_snapshots(target) if row.server_id != snapshot.server_id]
    saved = ResearchResourceSnapshot.from_dict(snapshot.to_dict())
    rows.append(saved)
    rows.sort(key=lambda row: row.observed_at)
    state["resource_snapshots"] = [row.to_dict() for row in rows[-200:]]
    state.setdefault("projects", [project.to_dict() for project in load_research_projects(target)])
    state.setdefault("runs", [run.to_dict() for run in load_research_runs(target)])
    state.setdefault("shards", {})
    state.setdefault("events", {})
    state.setdefault("patches", {})
    write_research_state(state, target)
    return saved


def latest_resource_snapshots(path: Path | None = None, ttl_seconds: int = 120) -> list[ResearchResourceSnapshot]:
    snapshots = load_resource_snapshots(path)
    if ttl_seconds <= 0:
        return snapshots
    now_seconds = time.time()
    fresh: list[ResearchResourceSnapshot] = []
    for snapshot in snapshots:
        try:
            observed = time.strptime(snapshot.observed_at, "%Y-%m-%dT%H:%M:%SZ")
            age = now_seconds - time.mktime(observed)
        except ValueError:
            age = ttl_seconds + 1
        if age <= ttl_seconds:
            fresh.append(snapshot)
    return fresh
```

Add these validation helpers near the existing `_positive_int` helper:

```python
def _non_negative_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a non-negative integer")
    return value


def _optional_non_negative_int(value: Any, field: str) -> int | None:
    if value is None:
        return None
    return _non_negative_int(value, field)


def _optional_int(value: Any, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer")
    return value
```

- [ ] **Step 5: Add SSH research resource probe**

In `agent_console/collectors/ssh.py`, add this probe string near the other remote probe constants:

```python
REMOTE_RESEARCH_RESOURCE_PROBE = r"""
import json
import os
import subprocess

REMOTE_CWD = __REMOTE_CWD_JSON__

def run(command, timeout=4):
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except Exception as exc:
        return type("Result", (), {"returncode": 1, "stdout": "", "stderr": str(exc)})()

def parse_int(value):
    try:
        return int(str(value).strip())
    except Exception:
        return None

def disk_free_gb(path):
    result = run(["df", "-Pk", path])
    if result.returncode != 0:
        return None
    lines = [line.split() for line in result.stdout.splitlines() if line.strip()]
    if len(lines) < 2 or len(lines[1]) < 4:
        return None
    free_kb = parse_int(lines[1][3])
    return None if free_kb is None else int(free_kb / 1024 / 1024)

def loadavg_1m():
    try:
        with open("/proc/loadavg", "r", encoding="utf-8") as handle:
            return float(handle.read().split()[0])
    except Exception:
        return None

def screen_sessions():
    result = run(["screen", "-ls"])
    if result.returncode != 0:
        return []
    sessions = []
    for line in result.stdout.splitlines():
        stripped = line.strip()
        if "." not in stripped or "(" not in stripped:
            continue
        token = stripped.split(None, 1)[0]
        if token:
            sessions.append(token)
    return sessions

def gpus():
    query = "index,name,memory.total,memory.free,utilization.gpu,temperature.gpu"
    result = run(["nvidia-smi", "--query-gpu=" + query, "--format=csv,noheader,nounits"])
    if result.returncode != 0:
        return []
    rows = []
    for line in result.stdout.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 6:
            continue
        rows.append({
            "index": parse_int(parts[0]) or 0,
            "name": parts[1],
            "memory_total_mb": parse_int(parts[2]),
            "memory_free_mb": parse_int(parts[3]),
            "utilization_gpu": parse_int(parts[4]),
            "temperature_c": parse_int(parts[5]),
        })
    return rows

def main():
    cwd = os.path.expanduser(REMOTE_CWD or "~")
    cwd_ok = os.path.isdir(cwd)
    sessions = screen_sessions()
    gpu_rows = gpus()
    status = "ok" if cwd_ok else "partial"
    print(json.dumps({
        "online": True,
        "remote_cwd_ok": cwd_ok,
        "loadavg_1m": loadavg_1m(),
        "disk_free_gb": disk_free_gb(cwd) if cwd_ok else None,
        "gpus": gpu_rows,
        "screen_sessions": sessions,
        "active_research_shards": len([item for item in sessions if "rt-" in item]),
        "probe_status": status,
        "error": None if cwd_ok else "remote cwd is unavailable",
    }))

main()
"""
```

Add this function near `collect_ssh_snapshot`:

```python
def probe_ssh_research_resources(
    ssh_target: str,
    remote_cwd: str,
    password: str | None = None,
    timeout_seconds: int = 15,
) -> tuple[dict[str, Any], str | None]:
    probe = REMOTE_RESEARCH_RESOURCE_PROBE.replace("__REMOTE_CWD_JSON__", json.dumps(remote_cwd or "~"))
    try:
        result = _run_probe(ssh_target, probe, password, timeout_seconds)
    except Exception as exc:
        return {}, str(exc)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return {}, detail or f"ssh exited with code {result.returncode}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return {}, f"invalid resource probe JSON: {exc}"
    if not isinstance(payload, dict):
        return {}, "resource probe returned non-object JSON"
    return payload, None
```

- [ ] **Step 6: Add API imports and routes**

In `agent_console/server.py`, add to the SSH collector import list:

```python
    probe_ssh_research_resources,
```

Add to the research import list:

```python
    latest_resource_snapshots,
    load_resource_snapshots,
    resource_snapshot_from_probe_payload,
    save_resource_snapshot,
```

Add these routes after `api_import_research_server`:

```python
    @app.post("/api/research/servers/probe")
    def api_probe_research_servers(payload: dict[str, Any] = Body(default={})) -> dict:
        requested_id = _payload_optional_text(payload, "server_id")
        servers = load_research_servers(_research_servers_path(app))
        selected = [server for server in servers if server.enabled and (requested_id is None or server.id == requested_id)]
        if requested_id and not selected:
            raise HTTPException(status_code=404, detail="research server not found")
        snapshots = []
        for research_server in selected:
            probe_payload, error = probe_ssh_research_resources(
                research_server.ssh,
                research_server.remote_cwd,
                password=research_server.password,
                timeout_seconds=research_server.command_timeout_seconds,
            )
            snapshot = resource_snapshot_from_probe_payload(research_server, probe_payload, error)
            saved = save_resource_snapshot(snapshot, _research_state_path(app))
            snapshots.append(saved.to_dict())
        return {"snapshots": snapshots}

    @app.get("/api/research/servers/resources")
    def api_research_server_resources() -> dict:
        return {"snapshots": [snapshot.to_dict() for snapshot in load_resource_snapshots(_research_state_path(app))]}
```

- [ ] **Step 7: Run resource tests**

Run:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_resource_snapshot_round_trip_and_latest_filter tests.agent_console.test_research.ResearchModelPersistenceTests.test_failed_resource_snapshot_is_conservative tests.agent_console.test_server.AgentConsoleServerTests.test_research_server_probe_saves_resource_snapshot -v
```

Expected: PASS.

- [ ] **Step 8: Commit Task 4**

Run:

```bash
git add agent_console/research.py agent_console/collectors/ssh.py agent_console/server.py tests/agent_console/test_research.py tests/agent_console/test_server.py
git commit -m "feat: probe research server resources"
```

Expected: commit succeeds.

---

### Task 5: Resource-Aware Scheduler Decisions

**Files:**
- Modify: `agent_console/research.py`
- Modify: `agent_console/server.py`
- Test: `tests/agent_console/test_research.py`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- Produces:
  - `SCHEDULER_DECISIONS: set[str]`
  - `SchedulerDecision`
  - `schedule_research_shards(run: ResearchRun, shards: list[ResearchShard], servers: list[ResearchServer], snapshots: list[ResearchResourceSnapshot]) -> list[SchedulerDecision]`
  - `POST /api/research/runs/{run_id}/schedule`
- Extends project chat response:
  - `resource_snapshots` uses `latest_resource_snapshots`
  - `dispatch_decisions` uses `schedule_research_shards`

- [ ] **Step 1: Write failing scheduler unit tests**

Add `SchedulerDecision` and `schedule_research_shards` to the imports in `tests/agent_console/test_research.py`.

Add this test method:

```python
    def test_scheduler_holds_when_resource_snapshot_is_unknown(self):
        run = ResearchRun(id="rt-test", title="Test", objective="Explore", permission_profile="auto_safe_tasks")
        shard = ResearchShard(
            id="shard-lit",
            run_id="rt-test",
            title="Lit",
            phase="research_lit",
            status="draft",
            risk="low",
            resource_request=ResourceRequest(kind="literature", gpu="none", preferred_tags=["cheap"]),
        )
        server = ResearchServer(id="cpu-a", label="CPU A", ssh="cpu", remote_cwd="/repo", tags=["cheap"])

        decisions = schedule_research_shards(run, [shard], [server], [])

        self.assertEqual(decisions[0].decision, "hold")
        self.assertIn("no fresh resource snapshot", decisions[0].blocking_reasons)
        self.assertIsNone(decisions[0].server_id)
```

Add this test method:

```python
    def test_scheduler_matches_gpu_vram_and_permission_approval(self):
        run = ResearchRun(id="rt-test", title="Test", objective="Explore", permission_profile="ask_before_dispatch")
        shard = ResearchShard(
            id="shard-smoke",
            run_id="rt-test",
            title="Smoke",
            phase="smoke_experiment",
            status="draft",
            risk="medium",
            resource_request=ResourceRequest(
                kind="smoke_experiment",
                gpu="required",
                min_vram_gb=20,
                preferred_tags=["4090"],
                min_disk_free_gb=20,
            ),
        )
        server = ResearchServer(
            id="gpu-a",
            label="GPU A",
            ssh="gpu",
            remote_cwd="/repo",
            tags=["4090", "cheap"],
            permission_ceiling="full_auto_within_budget",
        )
        snapshot = ResearchResourceSnapshot(
            server_id="gpu-a",
            server_label="GPU A",
            online=True,
            remote_cwd_ok=True,
            disk_free_gb=100,
            gpus=[ResearchGpu(index=0, name="RTX 4090", memory_total_mb=24564, memory_free_mb=22000, utilization_gpu=5)],
            probe_status="ok",
        )

        decisions = schedule_research_shards(run, [shard], [server], [snapshot])

        self.assertEqual(decisions[0].decision, "ask")
        self.assertEqual(decisions[0].server_id, "gpu-a")
        self.assertIn("requires approval before dispatch", decisions[0].reasons)
```

Add this test method:

```python
    def test_scheduler_blocks_incomplete_dependencies(self):
        run = ResearchRun(id="rt-test", title="Test", objective="Explore")
        shard = ResearchShard(
            id="shard-smoke",
            run_id="rt-test",
            title="Smoke",
            phase="smoke_experiment",
            depends_on=["shard-lit"],
            resource_request=ResourceRequest(kind="smoke_experiment", gpu="none"),
        )
        server = ResearchServer(id="cpu-a", label="CPU A", ssh="cpu", remote_cwd="/repo")
        snapshot = ResearchResourceSnapshot(
            server_id="cpu-a",
            server_label="CPU A",
            online=True,
            remote_cwd_ok=True,
            disk_free_gb=20,
            probe_status="ok",
        )

        decisions = schedule_research_shards(run, [shard], [server], [snapshot])

        self.assertEqual(decisions[0].decision, "blocked")
        self.assertIn("dependency shard-lit is incomplete", decisions[0].blocking_reasons)
```

- [ ] **Step 2: Write failing schedule API test**

Add this test method to `tests/agent_console/test_server.py`:

```python
    def test_research_schedule_returns_decisions_without_dispatch(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/servers", json={"id": "cpu-a", "label": "CPU A", "ssh": "cpu", "remote_cwd": "/repo"})
            chat = client.post("/api/research/projects/chat", json={"project_id": "current", "message": "Explore KV cache compression with literature."})
            run_id = chat.json()["run"]["id"]
            with patch.object(
                server,
                "probe_ssh_research_resources",
                return_value=({"online": True, "remote_cwd_ok": True, "disk_free_gb": 30, "gpus": [], "screen_sessions": [], "active_research_shards": 0, "probe_status": "ok"}, None),
            ):
                client.post("/api/research/servers/probe", json={"server_id": "cpu-a"})
            with patch.object(server, "start_ssh_screen_session") as start:
                response = client.post(f"/api/research/runs/{run_id}/schedule")

        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(len(response.json()["dispatch_decisions"]), 1)
        self.assertIn(response.json()["dispatch_decisions"][0]["decision"], ["ready", "ask"])
        start.assert_not_called()
```

- [ ] **Step 3: Run tests to verify they fail**

Run:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_scheduler_holds_when_resource_snapshot_is_unknown tests.agent_console.test_research.ResearchModelPersistenceTests.test_scheduler_matches_gpu_vram_and_permission_approval tests.agent_console.test_research.ResearchModelPersistenceTests.test_scheduler_blocks_incomplete_dependencies tests.agent_console.test_server.AgentConsoleServerTests.test_research_schedule_returns_decisions_without_dispatch -v
```

Expected: FAIL because scheduler classes and schedule endpoint do not exist.

- [ ] **Step 4: Add SchedulerDecision and scheduling helper**

In `agent_console/research.py`, add this constant:

```python
SCHEDULER_DECISIONS = {"ready", "queue", "hold", "ask", "blocked"}
```

Add this dataclass after `ResearchResourceSnapshot`:

```python
@dataclass
class SchedulerDecision:
    shard_id: str
    decision: str
    server_id: str | None = None
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)
    blocking_reasons: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "SchedulerDecision":
        return cls(
            shard_id=_required_text(row.get("shard_id"), "shard_id"),
            decision=_choice(_text(row.get("decision"), "hold"), SCHEDULER_DECISIONS, "decision"),
            server_id=_optional_text(row.get("server_id")),
            score=float(row.get("score")) if isinstance(row.get("score"), (int, float)) and not isinstance(row.get("score"), bool) else 0.0,
            reasons=_text_list(row.get("reasons")),
            blocking_reasons=_text_list(row.get("blocking_reasons")),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
```

Add this helper after `active_shard_count`:

```python
def schedule_research_shards(
    run: ResearchRun,
    shards: list[ResearchShard],
    servers: list[ResearchServer],
    snapshots: list[ResearchResourceSnapshot],
) -> list[SchedulerDecision]:
    shard_by_id = {shard.id: shard for shard in shards}
    snapshot_by_server = {snapshot.server_id: snapshot for snapshot in snapshots}
    enabled_servers = [server for server in servers if server.enabled]
    decisions: list[SchedulerDecision] = []
    for shard in shards:
        if shard.status in {"running", "dispatching", "completed", "collected", "failed"}:
            continue
        dependency_blocks = [
            f"dependency {dep_id} is incomplete"
            for dep_id in shard.depends_on
            if shard_by_id.get(dep_id) is None or shard_by_id[dep_id].status not in {"completed", "collected"}
        ]
        if dependency_blocks:
            decisions.append(SchedulerDecision(shard_id=shard.id, decision="blocked", blocking_reasons=dependency_blocks))
            continue
        candidates: list[SchedulerDecision] = []
        hold_reasons: list[str] = []
        for server in enabled_servers:
            snapshot = snapshot_by_server.get(server.id)
            if snapshot is None:
                hold_reasons.append("no fresh resource snapshot")
                continue
            blocking = _resource_blocks(shard, server, snapshot, shards)
            if blocking:
                hold_reasons.extend(blocking)
                continue
            permission = effective_permission(
                run.permission_profile,
                server.permission_ceiling,
                shard.risk,
                server,
                launch_full_access=server.codex_command == "codex --dangerously-bypass-approvals-and-sandbox",
            )
            if not permission.allowed_to_dispatch:
                candidates.append(
                    SchedulerDecision(
                        shard_id=shard.id,
                        decision="blocked",
                        server_id=server.id,
                        reasons=permission.reasons,
                        blocking_reasons=permission.hard_confirmations or permission.reasons,
                    )
                )
                continue
            score, reasons = _resource_score(shard, server, snapshot)
            if permission.requires_approval:
                reasons.append("requires approval before dispatch")
                decision = "ask"
            else:
                decision = "ready"
            candidates.append(SchedulerDecision(shard_id=shard.id, decision=decision, server_id=server.id, score=score, reasons=reasons))
        if candidates:
            candidates.sort(key=lambda row: row.score, reverse=True)
            decisions.append(candidates[0])
        else:
            reason = "no enabled server" if not enabled_servers else "no eligible server"
            unique_blocks = sorted(set(hold_reasons or [reason]))
            decisions.append(SchedulerDecision(shard_id=shard.id, decision="hold", blocking_reasons=unique_blocks))
    return decisions
```

Add these private helpers:

```python
def _resource_blocks(
    shard: ResearchShard,
    server: ResearchServer,
    snapshot: ResearchResourceSnapshot,
    shards: list[ResearchShard],
) -> list[str]:
    blocks: list[str] = []
    request = shard.resource_request
    if not snapshot.online:
        blocks.append("server is offline")
    if not snapshot.remote_cwd_ok:
        blocks.append("remote cwd is unavailable")
    if snapshot.probe_status == "failed":
        blocks.append("resource probe failed")
    if snapshot.disk_free_gb is None or snapshot.disk_free_gb < request.min_disk_free_gb:
        blocks.append("insufficient disk space")
    if active_shard_count(server.id, shards) >= server.max_concurrent_shards:
        blocks.append("server concurrency limit reached")
    if request.gpu == "required" and not snapshot.gpus:
        blocks.append("required GPU is missing")
    if request.gpu in {"required", "preferred"} and request.min_vram_gb:
        required_mb = request.min_vram_gb * 1024
        if not any((gpu.memory_free_mb or 0) >= required_mb for gpu in snapshot.gpus):
            blocks.append(f"free VRAM below {request.min_vram_gb} GB")
    return blocks


def _resource_score(
    shard: ResearchShard,
    server: ResearchServer,
    snapshot: ResearchResourceSnapshot,
) -> tuple[float, list[str]]:
    request = shard.resource_request
    server_tags = {tag.lower() for tag in server.tags}
    preferred = {tag.lower() for tag in request.preferred_tags}
    avoided = {tag.lower() for tag in request.avoid_tags}
    matched = sorted(server_tags.intersection(preferred))
    avoided_matches = sorted(server_tags.intersection(avoided))
    score = 0.5
    reasons: list[str] = ["server online", "remote cwd ok"]
    if matched:
        score += 0.2 * len(matched)
        reasons.append("matches tags: " + ", ".join(matched))
    if avoided_matches:
        score -= 0.3 * len(avoided_matches)
        reasons.append("avoid tags present: " + ", ".join(avoided_matches))
    if request.gpu == "none":
        score += 0.1
        reasons.append("no GPU required")
    elif snapshot.gpus:
        free_mb = max((gpu.memory_free_mb or 0) for gpu in snapshot.gpus)
        score += min(0.25, free_mb / 100000)
        reasons.append(f"best free VRAM: {int(free_mb / 1024)} GB")
    if snapshot.active_research_shards == 0:
        score += 0.1
        reasons.append("no active research shards observed")
    return max(0.0, min(score, 1.0)), reasons
```

- [ ] **Step 5: Add schedule API and project chat decisions**

In `agent_console/server.py`, add `schedule_research_shards` to the research imports.

Add this route after `api_research_plan`:

```python
    @app.post("/api/research/runs/{run_id}/schedule")
    def api_research_schedule(run_id: str) -> dict:
        run = _research_run_or_404(app, run_id)
        shards = load_research_shards(run.id, _research_state_path(app))
        snapshots = latest_resource_snapshots(_research_state_path(app), ttl_seconds=120)
        decisions = schedule_research_shards(
            run,
            shards,
            load_research_servers(_research_servers_path(app)),
            snapshots,
        )
        return {
            "run": run.to_dict(),
            "resource_snapshots": [snapshot.to_dict() for snapshot in snapshots],
            "dispatch_decisions": [decision.to_dict() for decision in decisions],
            "shards": [shard.to_dict() for shard in shards],
        }
```

In `api_research_project_chat`, replace the empty resource and decision fields with:

```python
            snapshots = latest_resource_snapshots(_research_state_path(app), ttl_seconds=120)
            decisions = schedule_research_shards(
                saved_run,
                saved_shards,
                load_research_servers(_research_servers_path(app)),
                snapshots,
            )
```

Then return:

```python
            "resource_snapshots": [snapshot.to_dict() for snapshot in snapshots],
            "dispatch_decisions": [decision.to_dict() for decision in decisions],
```

- [ ] **Step 6: Run scheduler tests**

Run:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_scheduler_holds_when_resource_snapshot_is_unknown tests.agent_console.test_research.ResearchModelPersistenceTests.test_scheduler_matches_gpu_vram_and_permission_approval tests.agent_console.test_research.ResearchModelPersistenceTests.test_scheduler_blocks_incomplete_dependencies tests.agent_console.test_server.AgentConsoleServerTests.test_research_schedule_returns_decisions_without_dispatch -v
```

Expected: PASS.

- [ ] **Step 7: Commit Task 5**

Run:

```bash
git add agent_console/research.py agent_console/server.py tests/agent_console/test_research.py tests/agent_console/test_server.py
git commit -m "feat: suggest resource-aware research dispatches"
```

Expected: commit succeeds.

---

### Task 6: Record Progress Events from Existing Collect and Summary Actions

**Files:**
- Modify: `agent_console/server.py`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- Consumes:
  - `append_project_event`
  - `load_research_projects`
  - `project_event_id`
- Extends:
  - Existing `POST /api/research/runs/{run_id}/shards/{shard_id}/collect`
  - Existing `POST /api/research/runs/{run_id}/summarize`

- [ ] **Step 1: Write failing progress event test**

Add this test method to `tests/agent_console/test_server.py`:

```python
    def test_research_collect_records_project_artifact_event_when_project_exists(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/servers", json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo"})
            chat = client.post("/api/research/projects/chat", json={"project_id": "current", "message": "Explore KV cache compression."})
            run_id = chat.json()["run"]["id"]
            client.post(f"/api/research/runs/{run_id}/plan")
            with patch.object(
                server,
                "collect_ssh_artifacts",
                return_value=([{"path": "RESEARCH_BRIEF.md", "size": 5, "content": "brief"}], [], None),
            ):
                response = client.post(f"/api/research/runs/{run_id}/shards/shard-idea/collect")
            events = client.post(
                "/api/research/projects/chat",
                json={"project_id": "current", "run_id": run_id, "message": "What changed after collection?"},
            ).json()["events"]

        self.assertEqual(response.status_code, 200)
        self.assertTrue(any(event["type"] == "artifact_collected" and event["subject_id"] == "shard-idea" for event in events))
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_collect_records_project_artifact_event_when_project_exists -v
```

Expected: FAIL because collect does not append a project event.

- [ ] **Step 3: Add helper to find project for run**

In `agent_console/server.py`, add this private helper near `_research_run_or_404`:

```python
def _research_project_for_run(app: FastAPI, run_id: str):
    for project in load_research_projects(_research_state_path(app)):
        if project.active_run_id == run_id:
            return project
    return None
```

- [ ] **Step 4: Record collect and summary events**

In `api_research_collect`, after `_replace_research_shard(...)`, add:

```python
        project = _research_project_for_run(app, run.id)
        if project is not None:
            append_project_event(
                ProjectEvent(
                    id=project_event_id(),
                    project_id=project.id,
                    run_id=run.id,
                    type="artifact_collected",
                    source="collector",
                    subject_id=shard.id,
                    payload={
                        "artifact_status": status,
                        "collected_count": manifest.get("collected_count"),
                        "skipped_count": manifest.get("skipped_count"),
                        "error": error,
                    },
                ),
                _research_state_path(app),
            )
```

In `api_research_summarize`, after `saved_run = save_research_run(...)`, add:

```python
        project = _research_project_for_run(app, run.id)
        if project is not None:
            append_project_event(
                ProjectEvent(
                    id=project_event_id(),
                    project_id=project.id,
                    run_id=run.id,
                    type="summary_created",
                    source="summarizer",
                    payload={"summary_path": "summary/RESEARCH_RUN_SUMMARY.md"},
                ),
                _research_state_path(app),
            )
```

- [ ] **Step 5: Run progress event test**

Run:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_collect_records_project_artifact_event_when_project_exists -v
```

Expected: PASS.

- [ ] **Step 6: Commit Task 6**

Run:

```bash
git add agent_console/server.py tests/agent_console/test_server.py
git commit -m "feat: record research progress events"
```

Expected: commit succeeds.

---

### Task 7: Static UI for Events, Resources, and Dispatch Suggestions

**Files:**
- Modify: `agent_console/static/index.html`
- Test: `tests/agent_console/test_static_ui.py`

**Interfaces:**
- Consumes response fields from project chat and schedule/probe APIs:
  - `intent`
  - `events`
  - `patch`
  - `resource_snapshots`
  - `dispatch_decisions`
- Produces static markers:
  - `id="research-intent-panel"`
  - `id="research-plan-changes"`
  - `id="research-event-timeline"`
  - `id="research-resource-snapshots"`
  - `id="research-dispatch-decisions"`
  - `data-research-probe`
  - `data-research-schedule`
  - `function renderResearchIntent`
  - `function renderResearchPlanChanges`
  - `function renderResearchEvents`
  - `function renderResearchResources`
  - `function renderResearchDispatchDecisions`

- [ ] **Step 1: Write failing static UI marker test**

Add this test method to `tests/agent_console/test_static_ui.py`:

```python
    def test_research_continuous_orchestrator_ui_markers_exist(self):
        html = INDEX.read_text(encoding="utf-8")

        self.assertIn('id="research-intent-panel"', html)
        self.assertIn('id="research-plan-changes"', html)
        self.assertIn('id="research-event-timeline"', html)
        self.assertIn('id="research-resource-snapshots"', html)
        self.assertIn('id="research-dispatch-decisions"', html)
        self.assertIn("data-research-probe", html)
        self.assertIn("data-research-schedule", html)
        self.assertIn("function renderResearchIntent", html)
        self.assertIn("function renderResearchPlanChanges", html)
        self.assertIn("function renderResearchEvents", html)
        self.assertIn("function renderResearchResources", html)
        self.assertIn("function renderResearchDispatchDecisions", html)
```

- [ ] **Step 2: Run marker test to verify it fails**

Run:

```bash
python -m unittest tests.agent_console.test_static_ui.StaticUiTests.test_research_continuous_orchestrator_ui_markers_exist -v
```

Expected: FAIL because the new static markers do not exist.

- [ ] **Step 3: Add operational panels below project chat**

In `agent_console/static/index.html`, add this block after the closing `</section>` for `id="research-project-chat"` and before `id="research-operations"`:

```html
      <section class="research-pane" id="research-intent-panel">
        <h3>Project Intent</h3>
        <div id="research-intent-summary"></div>
      </section>
      <div class="research-grid">
        <section class="research-pane">
          <div class="panel-head compact-head">
            <h3>Plan Changes</h3>
            <button class="button compact" type="button" data-research-schedule>Schedule</button>
          </div>
          <div id="research-plan-changes"></div>
        </section>
        <section class="research-pane">
          <div class="panel-head compact-head">
            <h3>Resources</h3>
            <button class="button compact" type="button" data-research-probe>Probe</button>
          </div>
          <div id="research-resource-snapshots"></div>
        </section>
      </div>
      <div class="research-grid">
        <section class="research-pane">
          <h3>Dispatch Suggestions</h3>
          <div id="research-dispatch-decisions"></div>
        </section>
        <section class="research-pane">
          <h3>Project Events</h3>
          <div id="research-event-timeline"></div>
        </section>
      </div>
```

If `.compact-head` does not exist, add this CSS near the existing `.panel-head` rules:

```css
    .compact-head {
      align-items: center;
      gap: 10px;
      margin-bottom: 10px;
    }
```

- [ ] **Step 4: Add state and element references**

In the `state` object in `agent_console/static/index.html`, add:

```javascript
      researchProject: null,
      researchIntent: null,
      researchEvents: [],
      researchPatch: null,
      researchResourceSnapshots: [],
      researchDispatchDecisions: [],
```

In the `els` object, add:

```javascript
      researchIntentSummary: document.getElementById("research-intent-summary"),
      researchPlanChanges: document.getElementById("research-plan-changes"),
      researchEventTimeline: document.getElementById("research-event-timeline"),
      researchResourceSnapshots: document.getElementById("research-resource-snapshots"),
      researchDispatchDecisions: document.getElementById("research-dispatch-decisions"),
```

- [ ] **Step 5: Add render functions**

In `agent_console/static/index.html`, call the new render functions inside `renderResearchTerminal()` after `renderResearchRunChat();`:

```javascript
      renderResearchIntent();
      renderResearchPlanChanges();
      renderResearchResources();
      renderResearchDispatchDecisions();
      renderResearchEvents();
```

Add these functions before `renderResearchPlanPreview()`:

```javascript
    function renderResearchIntent() {
      if (!els.researchIntentSummary) return;
      const intent = state.researchIntent || {};
      const constraints = Array.isArray(intent.constraints) ? intent.constraints : [];
      const workflows = Array.isArray(intent.preferred_workflows) ? intent.preferred_workflows : [];
      els.researchIntentSummary.innerHTML = `
        <div class="research-card">
          <strong>${escapeHtml(intent.direction || "No structured direction yet")}</strong>
          <div class="screen-status">Mode: ${escapeHtml((state.researchProject && state.researchProject.orchestration_mode) || "suggest_next")}</div>
          <div class="muted">${constraints.length ? `Constraints: ${escapeHtml(constraints.join(", "))}` : "Constraints will appear as the project conversation evolves."}</div>
          <div class="muted">${workflows.length ? `ARIS workflows: ${escapeHtml(workflows.join(", "))}` : "ARIS workflow hints will appear here."}</div>
        </div>
      `;
    }

    function renderResearchPlanChanges() {
      if (!els.researchPlanChanges) return;
      const patch = state.researchPatch || {};
      const operations = Array.isArray(patch.operations) ? patch.operations : [];
      if (!operations.length) {
        els.researchPlanChanges.innerHTML = `<div class="muted">No plan changes recorded yet.</div>`;
        return;
      }
      els.researchPlanChanges.innerHTML = operations.map((operation) => `
        <div class="research-card">
          <strong>${escapeHtml(operation.op || "operation")}</strong>
          <div class="muted">${escapeHtml(operation.path || (operation.shard && operation.shard.id) || "")}</div>
          <div class="screen-status">${escapeHtml(operation.value || (operation.shard && operation.shard.title) || "")}</div>
        </div>
      `).join("");
    }

    function renderResearchResources() {
      if (!els.researchResourceSnapshots) return;
      const snapshots = state.researchResourceSnapshots || [];
      if (!snapshots.length) {
        els.researchResourceSnapshots.innerHTML = `<div class="muted">No live resource probe yet.</div>`;
        return;
      }
      els.researchResourceSnapshots.innerHTML = snapshots.map((snapshot) => {
        const gpus = Array.isArray(snapshot.gpus) ? snapshot.gpus : [];
        const gpuText = gpus.length
          ? gpus.map((gpu) => `${gpu.name || "GPU"} ${Math.round((gpu.memory_free_mb || 0) / 1024)}GB free`).join(", ")
          : "no GPU observed";
        return `
          <div class="research-card">
            <strong>${escapeHtml(snapshot.server_label || snapshot.server_id)}</strong>
            <div class="screen-status">${escapeHtml(snapshot.probe_status || "unknown")} | disk ${escapeHtml(String(snapshot.disk_free_gb || 0))} GB</div>
            <div class="muted">${escapeHtml(gpuText)}</div>
            ${snapshot.error ? `<div class="error-text">${escapeHtml(snapshot.error)}</div>` : ""}
          </div>
        `;
      }).join("");
    }

    function renderResearchDispatchDecisions() {
      if (!els.researchDispatchDecisions) return;
      const decisions = state.researchDispatchDecisions || [];
      if (!decisions.length) {
        els.researchDispatchDecisions.innerHTML = `<div class="muted">Dispatch suggestions appear after planning and resource probes.</div>`;
        return;
      }
      els.researchDispatchDecisions.innerHTML = decisions.map((decision) => `
        <div class="research-card">
          <strong>${escapeHtml(decision.shard_id || "shard")} · ${escapeHtml(decision.decision || "hold")}</strong>
          <div class="screen-status">${escapeHtml(decision.server_id || "no server selected")}</div>
          <div class="muted">${escapeHtml([...(decision.reasons || []), ...(decision.blocking_reasons || [])].join(", "))}</div>
        </div>
      `).join("");
    }

    function renderResearchEvents() {
      if (!els.researchEventTimeline) return;
      const events = state.researchEvents || [];
      if (!events.length) {
        els.researchEventTimeline.innerHTML = `<div class="muted">Project events will appear here as the research loop moves.</div>`;
        return;
      }
      els.researchEventTimeline.innerHTML = events.slice(-8).reverse().map((event) => `
        <div class="research-card">
          <strong>${escapeHtml(event.type || "event")}</strong>
          <div class="screen-status">${escapeHtml(event.source || "")} | ${escapeHtml(event.created_at || "")}</div>
          <div class="muted">${escapeHtml((event.payload && (event.payload.message || event.payload.error || event.payload.patch_id)) || event.subject_id || "")}</div>
        </div>
      `).join("");
    }
```

- [ ] **Step 6: Store new response fields from project chat, probe, and schedule**

In `sendResearchProjectMessage()`, after `state.researchShards = data.shards || [];`, add:

```javascript
        state.researchProject = data.project || null;
        state.researchIntent = data.intent || null;
        state.researchEvents = data.events || [];
        state.researchPatch = data.patch || null;
        state.researchResourceSnapshots = data.resource_snapshots || [];
        state.researchDispatchDecisions = data.dispatch_decisions || [];
```

Add these functions after `sendResearchProjectMessage()`:

```javascript
    async function probeResearchResources() {
      try {
        const response = await fetch(apiUrl(false, "/api/research/servers/probe"), {
          method: "POST",
          headers: { "Accept": "application/json", "Content-Type": "application/json" },
          body: JSON.stringify({}),
        });
        const data = await parseResearchJsonResponse(response);
        state.researchResourceSnapshots = data.snapshots || [];
        state.researchStatus = "Resource probe updated.";
      } catch (error) {
        state.researchStatus = error.message;
      }
      renderResearchTerminal();
    }

    async function scheduleResearchRun() {
      if (!state.researchActiveRunId) {
        state.researchStatus = "Start a project conversation before scheduling.";
        renderResearchTerminal();
        return;
      }
      try {
        const response = await fetch(apiUrl(false, `/api/research/runs/${encodeURIComponent(state.researchActiveRunId)}/schedule`), {
          method: "POST",
          headers: { "Accept": "application/json" },
        });
        const data = await parseResearchJsonResponse(response);
        state.researchResourceSnapshots = data.resource_snapshots || [];
        state.researchDispatchDecisions = data.dispatch_decisions || [];
        state.researchShards = data.shards || state.researchShards;
        state.researchStatus = "Dispatch suggestions refreshed.";
      } catch (error) {
        state.researchStatus = error.message;
      }
      renderResearchTerminal();
    }
```

In the main document click handler, add:

```javascript
        if (event.target.closest("[data-research-probe]")) {
          probeResearchResources();
        }
        if (event.target.closest("[data-research-schedule]")) {
          scheduleResearchRun();
        }
```

- [ ] **Step 7: Run UI marker test**

Run:

```bash
python -m unittest tests.agent_console.test_static_ui.StaticUiTests.test_research_continuous_orchestrator_ui_markers_exist -v
```

Expected: PASS.

- [ ] **Step 8: Commit Task 7**

Run:

```bash
git add agent_console/static/index.html tests/agent_console/test_static_ui.py
git commit -m "feat: show continuous research orchestration state"
```

Expected: commit succeeds.

---

### Task 8: Compatibility Verification and Final Stabilization

**Files:**
- Modify only files needed to fix test failures from this task.
- Do not stage or remove `tests/agent_console/test_start_scripts.py`.

**Interfaces:**
- Verifies:
  - Research Terminal project chat still works.
  - Existing dispatch and collect gates still work.
  - Desktop static UI markers still exist.
  - Mobile LAN and QR pairing tests still pass.

- [ ] **Step 1: Run research model tests**

Run:

```bash
python -m unittest tests.agent_console.test_research -v
```

Expected: PASS.

- [ ] **Step 2: Run server tests**

Run:

```bash
python -m unittest tests.agent_console.test_server -v
```

Expected: PASS.

- [ ] **Step 3: Run static UI tests**

Run:

```bash
python -m unittest tests.agent_console.test_static_ui -v
```

Expected: PASS.

- [ ] **Step 4: Run full agent console test discovery**

Run:

```bash
python -m unittest discover -s tests/agent_console -v
```

Expected: PASS.

- [ ] **Step 5: Run Python compile check**

Run:

```bash
python -m py_compile agent_console/research.py agent_console/server.py agent_console/collectors/ssh.py
```

Expected: command exits with code 0 and prints no syntax errors.

- [ ] **Step 6: Run mobile checks from the mobile project if present**

Run:

```bash
if (Test-Path mobile\package.json) { Push-Location mobile; npm test; npm run typecheck; Pop-Location }
```

Expected: `npm test` and `npm run typecheck` pass when `mobile/package.json` exists.

- [ ] **Step 7: Inspect git status**

Run:

```bash
git status --short
```

Expected: modified files are only files from this plan, plus the pre-existing untracked `tests/agent_console/test_start_scripts.py` if it is still present.

- [ ] **Step 8: Commit final fixes if Step 1-6 required any**

If compatibility fixes were needed, run:

```bash
git add agent_console/research.py agent_console/server.py agent_console/collectors/ssh.py agent_console/static/index.html tests/agent_console/test_research.py tests/agent_console/test_server.py tests/agent_console/test_static_ui.py
git commit -m "fix: stabilize research orchestrator beta"
```

Expected: commit succeeds only if there are actual fixes to commit.

---

## Self-Review Checklist

- Spec coverage: Tasks 1-3 implement durable project intent, event log, PlanPatch, and continuous chat turn application. Task 4 implements read-only live resources. Task 5 implements resource-aware scheduler decisions. Task 6 wires existing progress events into the same log. Task 7 exposes project state, events, resources, and decisions in the beta UI. Task 8 protects existing desktop, mobile, LAN, and research behavior.
- Out of scope for this slice: background polling, automatic queued dispatch, `auto_safe` execution, `budgeted_auto`, full LLM planner runtime, workspace sync, and final scientific quality verdict automation.
- Type consistency: `ResearchProject.intent` is `ResearchIntent`; `ResearchShard.resource_request` is `ResourceRequest`; scheduler consumes `ResearchResourceSnapshot` and returns `SchedulerDecision`; API serializes every dataclass with `to_dict()`.
- Permission safety: project chat and schedule endpoints return decisions only; `_dispatch_research_shard` remains the only launcher and continues to enforce existing approval logic.
