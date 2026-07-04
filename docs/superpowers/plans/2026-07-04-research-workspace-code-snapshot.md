# Research Workspace Code Snapshot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first V2 foundation slice: bind a research project to a local code workspace, inspect Git state, persist reproducible code snapshots, and surface that context in project chat and the beta UI.

**Architecture:** Extend the existing JSON-backed Research Terminal state with focused `LocalWorkspace` and `CodeSnapshot` records rather than adding a database or remote sync layer. Keep local Windows paths local, represent remote-ready code as Git metadata plus optional dirty patch file, expose workspace/snapshot APIs under the existing FastAPI app, and surface read-only state in the current static UI. This slice does not dispatch setup shards or transfer datasets.

**Tech Stack:** FastAPI, Python dataclasses, JSON state files, `subprocess` Git inspection, static HTML/CSS/JS, Python `unittest`.

## Global Constraints

- Research Terminal remains a beta entry inside the existing CliDeck app.
- Local Windows project paths are stored only as local workspace metadata and must never be inserted into remote Linux commands.
- Code sync uses Git metadata plus optional dirty patch; do not add full workspace sync.
- Data and dataset preparation are out of scope for this slice.
- Remote setup shards and readiness-aware experiment scheduling are out of scope for this slice.
- Project chat stays continuous and must remain backward compatible with existing clients.
- Default orchestration mode remains `suggest_next`.
- No automatic dispatch is added.
- Existing dashboard, host management, session pages, mobile LAN pairing, QR pairing, research server CRUD, dispatch, collect, and artifact exclusion behavior must continue to pass tests.
- Keep persistence in the existing JSON state file shape and add top-level keys instead of migrating to a new store.

---

## File Structure

- Modify `agent_console/research.py`: add `LocalWorkspace` and `CodeSnapshot` dataclasses, project extension fields, Git inspection helpers, snapshot helpers, persistence helpers, and event types for workspace/snapshot changes.
- Modify `agent_console/server.py`: add project workspace and code snapshot API endpoints; include workspace and active code snapshot in project chat responses.
- Modify `agent_console/static/index.html`: add Project Workspace controls and read-only code snapshot state to Research Terminal Beta.
- Modify `tests/agent_console/test_research.py`: model, persistence, Git inspection, and snapshot unit tests.
- Modify `tests/agent_console/test_server.py`: endpoint and project chat compatibility tests.
- Modify `tests/agent_console/test_static_ui.py`: static marker tests for the new workspace UI.

---

### Task 1: Workspace and Code Snapshot Models

**Files:**
- Modify: `agent_console/research.py`
- Test: `tests/agent_console/test_research.py`

**Interfaces:**
- Consumes:
  - existing `load_research_state(path: Path | None = None) -> dict[str, Any]`
  - existing `write_research_state(data: dict[str, Any], path: Path | None = None) -> None`
  - existing validation helpers `_required_text`, `_text`, `_optional_text`, `_text_list`, `_choice`, `now_iso`, `slugify`
- Produces:
  - `SYNC_POLICIES: set[str]`
  - `WORKSPACE_PLATFORMS: set[str]`
  - `LocalWorkspace`
  - `CodeSnapshot`
  - `workspace_id(project_id: str) -> str`
  - `code_snapshot_id(project_id: str) -> str`
  - `load_local_workspaces(path: Path | None = None) -> list[LocalWorkspace]`
  - `save_local_workspace(workspace: LocalWorkspace, path: Path | None = None) -> LocalWorkspace`
  - `load_code_snapshots(project_id: str | None = None, path: Path | None = None) -> list[CodeSnapshot]`
  - `save_code_snapshot(snapshot: CodeSnapshot, path: Path | None = None) -> CodeSnapshot`
  - `active_code_snapshot_for_project(project: ResearchProject, path: Path | None = None) -> CodeSnapshot | None`
- Extends:
  - `ResearchProject` with `local_workspace_id`, `active_code_snapshot_id`, `dataset_plan_ids`, and `memory_summary`
  - `EVENT_TYPES` with `workspace_bound`, `workspace_inspected`, and `code_snapshot_created`

- [ ] **Step 1: Write failing persistence tests**

Add imports to `tests/agent_console/test_research.py`:

```python
    CodeSnapshot,
    LocalWorkspace,
    active_code_snapshot_for_project,
    code_snapshot_id,
    load_code_snapshots,
    load_local_workspaces,
    save_code_snapshot,
    save_local_workspace,
    workspace_id,
```

Add this test method to `ResearchModelPersistenceTests`:

```python
    def test_local_workspace_and_code_snapshot_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            project = save_research_project(
                ResearchProject(
                    id="current",
                    title="Current workspace research",
                    local_workspace_id="ws-current",
                    active_code_snapshot_id="snap-current-1",
                    dataset_plan_ids=["dataset-main"],
                    memory_summary="baseline explored",
                ),
                path,
            )
            workspace = save_local_workspace(
                LocalWorkspace(
                    id="ws-current",
                    project_id="current",
                    local_root="D:/research/my-repro",
                    platform="windows",
                    git_root="D:/research/my-repro",
                    git_remote="https://github.com/example/my-repro.git",
                    git_branch="main",
                    git_commit="abc123",
                    dirty=True,
                    inspection_error=None,
                ),
                path,
            )
            snapshot = save_code_snapshot(
                CodeSnapshot(
                    id="snap-current-1",
                    project_id="current",
                    workspace_id=workspace.id,
                    git_remote="https://github.com/example/my-repro.git",
                    branch="main",
                    commit="abc123",
                    dirty_patch_path="projects/current/patches/snap-current-1.patch",
                    dirty_patch_sha256="f" * 64,
                    sync_policy="git_plus_patch",
                ),
                path,
            )

            loaded_projects = load_research_projects(path)
            loaded_workspaces = load_local_workspaces(path)
            loaded_snapshots = load_code_snapshots("current", path)
            active_snapshot = active_code_snapshot_for_project(project, path)

        self.assertEqual(project.local_workspace_id, "ws-current")
        self.assertEqual(project.active_code_snapshot_id, "snap-current-1")
        self.assertEqual(project.dataset_plan_ids, ["dataset-main"])
        self.assertEqual(project.memory_summary, "baseline explored")
        self.assertEqual(loaded_projects[0].local_workspace_id, "ws-current")
        self.assertEqual(loaded_workspaces[0].local_root, "D:/research/my-repro")
        self.assertTrue(loaded_workspaces[0].dirty)
        self.assertEqual(snapshot.sync_policy, "git_plus_patch")
        self.assertEqual(loaded_snapshots[0].dirty_patch_sha256, "f" * 64)
        self.assertIsNotNone(active_snapshot)
        self.assertEqual(active_snapshot.id, "snap-current-1")
```

Add this test method:

```python
    def test_workspace_and_snapshot_ids_are_stable_and_project_scoped(self):
        self.assertEqual(workspace_id("current"), "ws-current")
        self.assertTrue(code_snapshot_id("current").startswith("snap-current-"))
        self.assertTrue(code_snapshot_id("KV Cache Project").startswith("snap-KV-Cache-Project-"))
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_local_workspace_and_code_snapshot_round_trip tests.agent_console.test_research.ResearchModelPersistenceTests.test_workspace_and_snapshot_ids_are_stable_and_project_scoped -v
```

Expected: FAIL with import errors for `LocalWorkspace`, `CodeSnapshot`, or persistence helpers.

- [ ] **Step 3: Add constants and extend event/project models**

In `agent_console/research.py`, add these constants after `RESOURCE_PROBE_STATUSES`:

```python
SYNC_POLICIES = {"git_only", "git_plus_patch"}
WORKSPACE_PLATFORMS = {"windows", "posix", "unknown"}
```

Extend `EVENT_TYPES` by adding these strings:

```python
    "workspace_bound",
    "workspace_inspected",
    "code_snapshot_created",
```

Extend `ResearchProject`:

```python
@dataclass
class ResearchProject:
    id: str
    title: str
    active_run_id: str | None = None
    intent: ResearchIntent = field(default_factory=ResearchIntent)
    orchestration_mode: str = "suggest_next"
    local_workspace_id: str | None = None
    active_code_snapshot_id: str | None = None
    dataset_plan_ids: list[str] = field(default_factory=list)
    memory_summary: str = ""
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)
```

Add the matching fields to `ResearchProject.from_dict`:

```python
            local_workspace_id=_optional_text(row.get("local_workspace_id")),
            active_code_snapshot_id=_optional_text(row.get("active_code_snapshot_id")),
            dataset_plan_ids=_text_list(row.get("dataset_plan_ids")),
            memory_summary=_text(row.get("memory_summary"), ""),
```

- [ ] **Step 4: Add dataclasses**

Add these dataclasses after `PlanPatch`:

```python
@dataclass
class LocalWorkspace:
    id: str
    project_id: str
    local_root: str
    platform: str = "unknown"
    git_root: str | None = None
    git_remote: str | None = None
    git_branch: str | None = None
    git_commit: str | None = None
    dirty: bool = False
    last_inspected_at: str | None = None
    inspection_error: str | None = None
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "LocalWorkspace":
        return cls(
            id=_required_text(row.get("id"), "id"),
            project_id=_required_text(row.get("project_id"), "project_id"),
            local_root=_required_text(row.get("local_root"), "local_root"),
            platform=_choice(_text(row.get("platform"), "unknown"), WORKSPACE_PLATFORMS, "platform"),
            git_root=_optional_text(row.get("git_root")),
            git_remote=_optional_text(row.get("git_remote")),
            git_branch=_optional_text(row.get("git_branch")),
            git_commit=_optional_text(row.get("git_commit")),
            dirty=_bool(row.get("dirty"), False, "dirty"),
            last_inspected_at=_optional_text(row.get("last_inspected_at")),
            inspection_error=_optional_text(row.get("inspection_error")),
            created_at=_text(row.get("created_at"), now_iso()),
            updated_at=_text(row.get("updated_at"), now_iso()),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CodeSnapshot:
    id: str
    project_id: str
    workspace_id: str
    git_remote: str
    commit: str
    branch: str | None = None
    dirty_patch_path: str | None = None
    dirty_patch_sha256: str | None = None
    sync_policy: str = "git_only"
    created_at: str = field(default_factory=now_iso)
    created_by_event_id: str | None = None

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "CodeSnapshot":
        return cls(
            id=_required_text(row.get("id"), "id"),
            project_id=_required_text(row.get("project_id"), "project_id"),
            workspace_id=_required_text(row.get("workspace_id"), "workspace_id"),
            git_remote=_required_text(row.get("git_remote"), "git_remote"),
            commit=_required_text(row.get("commit"), "commit"),
            branch=_optional_text(row.get("branch")),
            dirty_patch_path=_optional_text(row.get("dirty_patch_path")),
            dirty_patch_sha256=_optional_text(row.get("dirty_patch_sha256")),
            sync_policy=_choice(_text(row.get("sync_policy"), "git_only"), SYNC_POLICIES, "sync_policy"),
            created_at=_text(row.get("created_at"), now_iso()),
            created_by_event_id=_optional_text(row.get("created_by_event_id")),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
```

- [ ] **Step 5: Add persistence helpers**

Add these helpers near the existing project persistence helpers:

```python
def workspace_id(project_id: str) -> str:
    return f"ws-{slugify(project_id, 'project')}"


def code_snapshot_id(project_id: str) -> str:
    return f"snap-{slugify(project_id, 'project')}-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 100000:05d}"


def load_local_workspaces(path: Path | None = None) -> list[LocalWorkspace]:
    rows = load_research_state(path).get("workspaces")
    return [LocalWorkspace.from_dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def save_local_workspace(workspace: LocalWorkspace, path: Path | None = None) -> LocalWorkspace:
    target = path or STATE_FILE
    state = load_research_state(target)
    rows = [row for row in load_local_workspaces(target) if row.id != workspace.id]
    saved = replace(workspace, updated_at=now_iso())
    rows.append(saved)
    rows.sort(key=lambda row: row.created_at)
    state["workspaces"] = [row.to_dict() for row in rows]
    state.setdefault("projects", [project.to_dict() for project in load_research_projects(target)])
    state.setdefault("runs", [run.to_dict() for run in load_research_runs(target)])
    state.setdefault("shards", {})
    state.setdefault("events", {})
    state.setdefault("patches", {})
    state.setdefault("code_snapshots", [])
    write_research_state(state, target)
    return saved


def load_code_snapshots(project_id: str | None = None, path: Path | None = None) -> list[CodeSnapshot]:
    rows = load_research_state(path).get("code_snapshots")
    snapshots = [CodeSnapshot.from_dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    if project_id is None:
        return snapshots
    return [snapshot for snapshot in snapshots if snapshot.project_id == project_id]


def save_code_snapshot(snapshot: CodeSnapshot, path: Path | None = None) -> CodeSnapshot:
    target = path or STATE_FILE
    state = load_research_state(target)
    rows = [row for row in load_code_snapshots(None, target) if row.id != snapshot.id]
    saved = CodeSnapshot.from_dict(snapshot.to_dict())
    rows.append(saved)
    rows.sort(key=lambda row: row.created_at)
    state["code_snapshots"] = [row.to_dict() for row in rows]
    state.setdefault("projects", [project.to_dict() for project in load_research_projects(target)])
    state.setdefault("runs", [run.to_dict() for run in load_research_runs(target)])
    state.setdefault("shards", {})
    state.setdefault("events", {})
    state.setdefault("patches", {})
    state.setdefault("workspaces", [workspace.to_dict() for workspace in load_local_workspaces(target)])
    write_research_state(state, target)
    return saved


def active_code_snapshot_for_project(project: ResearchProject, path: Path | None = None) -> CodeSnapshot | None:
    if not project.active_code_snapshot_id:
        return None
    for snapshot in load_code_snapshots(project.id, path):
        if snapshot.id == project.active_code_snapshot_id:
            return snapshot
    return None
```

In `save_research_project`, add:

```python
    state.setdefault("workspaces", [workspace.to_dict() for workspace in load_local_workspaces(target)])
    state.setdefault("code_snapshots", [snapshot.to_dict() for snapshot in load_code_snapshots(None, target)])
```

- [ ] **Step 6: Run tests to verify they pass**

Run:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_local_workspace_and_code_snapshot_round_trip tests.agent_console.test_research.ResearchModelPersistenceTests.test_workspace_and_snapshot_ids_are_stable_and_project_scoped -v
```

Expected: PASS.

- [ ] **Step 7: Commit Task 1**

Run:

```bash
git add agent_console/research.py tests/agent_console/test_research.py
git commit -m "feat: persist research workspaces"
```

Expected: commit succeeds.

---

### Task 2: Local Git Inspection and Snapshot Creation

**Files:**
- Modify: `agent_console/research.py`
- Test: `tests/agent_console/test_research.py`

**Interfaces:**
- Consumes:
  - `LocalWorkspace`
  - `CodeSnapshot`
  - `workspace_id(project_id: str) -> str`
  - `code_snapshot_id(project_id: str) -> str`
- Produces:
  - `inspect_workspace_path(project_id: str, local_root: str) -> LocalWorkspace`
  - `create_code_snapshot(project_id: str, workspace: LocalWorkspace, sync_policy: str = "git_only", patches_dir: Path | None = None, created_by_event_id: str | None = None) -> CodeSnapshot`

- [ ] **Step 1: Write failing Git inspection tests**

Add `subprocess` to imports in `tests/agent_console/test_research.py`:

```python
import subprocess
```

Add `create_code_snapshot` and `inspect_workspace_path` to the imports from `agent_console.research`.

Add this helper near the top of `ResearchModelPersistenceTests`:

```python
    def make_git_repo(self, root: Path) -> None:
        subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=root, check=True)
        subprocess.run(["git", "remote", "add", "origin", "https://github.com/example/my-repro.git"], cwd=root, check=True)
        (root / "README.md").write_text("hello\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
        subprocess.run(["git", "commit", "-m", "initial"], cwd=root, check=True, capture_output=True, text=True)
```

Add this test method:

```python
    def test_inspect_workspace_path_reads_git_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.make_git_repo(root)
            (root / "README.md").write_text("hello changed\n", encoding="utf-8")

            workspace = inspect_workspace_path("current", str(root))

        self.assertEqual(workspace.id, "ws-current")
        self.assertEqual(workspace.project_id, "current")
        self.assertEqual(Path(workspace.local_root), root)
        self.assertEqual(workspace.git_remote, "https://github.com/example/my-repro.git")
        self.assertIn(workspace.git_branch, {"main", "master"})
        self.assertRegex(workspace.git_commit or "", r"^[0-9a-f]{40}$")
        self.assertTrue(workspace.dirty)
        self.assertIsNone(workspace.inspection_error)
```

Add this test method:

```python
    def test_create_code_snapshot_writes_dirty_patch_when_requested(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            self.make_git_repo(root)
            (root / "README.md").write_text("hello changed\n", encoding="utf-8")
            workspace = inspect_workspace_path("current", str(root))
            patch_dir = Path(tmp) / "patches"

            snapshot = create_code_snapshot(
                "current",
                workspace,
                sync_policy="git_plus_patch",
                patches_dir=patch_dir,
                created_by_event_id="evt-test",
            )
            patch_path = patch_dir / Path(snapshot.dirty_patch_path or "").name

        self.assertEqual(snapshot.project_id, "current")
        self.assertEqual(snapshot.workspace_id, workspace.id)
        self.assertEqual(snapshot.git_remote, "https://github.com/example/my-repro.git")
        self.assertEqual(snapshot.sync_policy, "git_plus_patch")
        self.assertEqual(snapshot.created_by_event_id, "evt-test")
        self.assertTrue(patch_path.exists())
        self.assertIn("hello changed", patch_path.read_text(encoding="utf-8", errors="replace"))
        self.assertRegex(snapshot.dirty_patch_sha256 or "", r"^[0-9a-f]{64}$")
```

Add this test method:

```python
    def test_inspect_workspace_path_records_error_for_non_git_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = inspect_workspace_path("current", tmp)

        self.assertEqual(workspace.id, "ws-current")
        self.assertIsNone(workspace.git_commit)
        self.assertFalse(workspace.dirty)
        self.assertIn("git", workspace.inspection_error or "")
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_inspect_workspace_path_reads_git_state tests.agent_console.test_research.ResearchModelPersistenceTests.test_create_code_snapshot_writes_dirty_patch_when_requested tests.agent_console.test_research.ResearchModelPersistenceTests.test_inspect_workspace_path_records_error_for_non_git_directory -v
```

Expected: FAIL with import errors for `inspect_workspace_path` and `create_code_snapshot`.

- [ ] **Step 3: Add imports and Git helpers**

In `agent_console/research.py`, add imports:

```python
import hashlib
import platform
import subprocess
```

Add these helpers near the persistence helpers:

```python
def _workspace_platform() -> str:
    system = platform.system().lower()
    if system == "windows":
        return "windows"
    if system in {"linux", "darwin"}:
        return "posix"
    return "unknown"


def _run_git(root: Path, args: list[str]) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "git command failed").strip()
        raise ValueError(detail)
    return result.stdout.strip()
```

- [ ] **Step 4: Add inspection and snapshot functions**

Add:

```python
def inspect_workspace_path(project_id: str, local_root: str) -> LocalWorkspace:
    root_text = _required_text(local_root, "local_root")
    root = Path(root_text).expanduser()
    base = LocalWorkspace(
        id=workspace_id(project_id),
        project_id=_required_text(project_id, "project_id"),
        local_root=str(root),
        platform=_workspace_platform(),
        last_inspected_at=now_iso(),
    )
    if not root.exists():
        return replace(base, inspection_error=f"local_root does not exist: {root}")
    if not root.is_dir():
        return replace(base, inspection_error=f"local_root is not a directory: {root}")
    try:
        git_root = Path(_run_git(root, ["rev-parse", "--show-toplevel"]))
        commit = _run_git(root, ["rev-parse", "HEAD"])
        branch = _run_git(root, ["branch", "--show-current"]) or None
        try:
            remote = _run_git(root, ["remote", "get-url", "origin"])
        except ValueError:
            remote = None
        status = _run_git(root, ["status", "--porcelain"])
        return replace(
            base,
            git_root=str(git_root),
            git_remote=remote,
            git_branch=branch,
            git_commit=commit,
            dirty=bool(status.strip()),
            inspection_error=None,
        )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return replace(base, inspection_error=f"git inspection failed: {exc}")


def create_code_snapshot(
    project_id: str,
    workspace: LocalWorkspace,
    sync_policy: str = "git_only",
    patches_dir: Path | None = None,
    created_by_event_id: str | None = None,
) -> CodeSnapshot:
    policy = _choice(sync_policy, SYNC_POLICIES, "sync_policy")
    if workspace.project_id != project_id:
        raise ValueError("workspace belongs to a different project")
    if not workspace.git_remote:
        raise ValueError("workspace has no git remote")
    if not workspace.git_commit:
        raise ValueError("workspace has no git commit")
    snapshot_id = code_snapshot_id(project_id)
    dirty_patch_path = None
    dirty_patch_sha256 = None
    if policy == "git_plus_patch" and workspace.dirty:
        root = Path(workspace.git_root or workspace.local_root)
        patch_text = _run_git(root, ["diff", "--binary", "HEAD"])
        target_dir = patches_dir or (RUNS_DIR / "projects" / slugify(project_id, "project") / "patches")
        target_dir.mkdir(parents=True, exist_ok=True)
        patch_path = target_dir / f"{snapshot_id}.patch"
        patch_path.write_text(patch_text, encoding="utf-8")
        dirty_patch_path = str(patch_path)
        dirty_patch_sha256 = hashlib.sha256(patch_text.encode("utf-8")).hexdigest()
    return CodeSnapshot(
        id=snapshot_id,
        project_id=project_id,
        workspace_id=workspace.id,
        git_remote=workspace.git_remote,
        branch=workspace.git_branch,
        commit=workspace.git_commit,
        dirty_patch_path=dirty_patch_path,
        dirty_patch_sha256=dirty_patch_sha256,
        sync_policy=policy,
        created_by_event_id=created_by_event_id,
    )
```

- [ ] **Step 5: Run tests to verify they pass**

Run:

```bash
python -m unittest tests.agent_console.test_research.ResearchModelPersistenceTests.test_inspect_workspace_path_reads_git_state tests.agent_console.test_research.ResearchModelPersistenceTests.test_create_code_snapshot_writes_dirty_patch_when_requested tests.agent_console.test_research.ResearchModelPersistenceTests.test_inspect_workspace_path_records_error_for_non_git_directory -v
```

Expected: PASS.

- [ ] **Step 6: Commit Task 2**

Run:

```bash
git add agent_console/research.py tests/agent_console/test_research.py
git commit -m "feat: inspect research workspaces"
```

Expected: commit succeeds.

---

### Task 3: Workspace and Snapshot API Endpoints

**Files:**
- Modify: `agent_console/server.py`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- Consumes:
  - `LocalWorkspace`
  - `append_project_event`
  - `active_code_snapshot_for_project`
  - `create_code_snapshot`
  - `inspect_workspace_path`
  - `load_code_snapshots`
  - `load_local_workspaces`
  - `load_or_create_research_project`
  - `save_code_snapshot`
  - `save_local_workspace`
  - `save_research_project`
  - `workspace_id`
- Produces endpoints:
  - `GET /api/research/projects/{project_id}/workspace`
  - `POST /api/research/projects/{project_id}/workspace`
  - `POST /api/research/projects/{project_id}/workspace/inspect`
  - `POST /api/research/projects/{project_id}/code-snapshots`
- Extends project chat response:
  - `workspace`
  - `code_snapshot`
  - `code_snapshots`

- [ ] **Step 1: Write failing API tests**

Add this test method to `tests/agent_console/test_server.py`:

```python
    def test_research_project_workspace_endpoints_bind_and_inspect_local_root(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            local_root = Path(tmp) / "repo"
            local_root.mkdir()
            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)

            bound = client.post(
                "/api/research/projects/current/workspace",
                json={"local_root": str(local_root)},
            )
            inspected = client.post("/api/research/projects/current/workspace/inspect", json={})
            listed = client.get("/api/research/projects/current/workspace")

        self.assertEqual(bound.status_code, 200)
        self.assertEqual(bound.json()["project"]["local_workspace_id"], "ws-current")
        self.assertEqual(Path(bound.json()["workspace"]["local_root"]), local_root)
        self.assertEqual(inspected.status_code, 200)
        self.assertEqual(inspected.json()["workspace"]["id"], "ws-current")
        self.assertIn("inspection_error", inspected.json()["workspace"])
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["workspace"]["id"], "ws-current")
        self.assertEqual(listed.json()["code_snapshots"], [])
```

Add this test method:

```python
    def test_research_code_snapshot_endpoint_updates_project_and_chat_context(self):
        import subprocess
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            local_root = Path(tmp) / "repo"
            local_root.mkdir()
            subprocess.run(["git", "init"], cwd=local_root, check=True, capture_output=True, text=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=local_root, check=True)
            subprocess.run(["git", "config", "user.name", "Test User"], cwd=local_root, check=True)
            subprocess.run(["git", "remote", "add", "origin", "https://github.com/example/my-repro.git"], cwd=local_root, check=True)
            (local_root / "README.md").write_text("hello\n", encoding="utf-8")
            subprocess.run(["git", "add", "README.md"], cwd=local_root, check=True)
            subprocess.run(["git", "commit", "-m", "initial"], cwd=local_root, check=True, capture_output=True, text=True)

            app = server.create_app()
            app.state.agent_console.research_state_path = state_path
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/projects/current/workspace", json={"local_root": str(local_root)})
            inspected = client.post("/api/research/projects/current/workspace/inspect", json={})
            snapshot = client.post(
                "/api/research/projects/current/code-snapshots",
                json={"sync_policy": "git_only"},
            )
            chat = client.post(
                "/api/research/projects/chat",
                json={"project_id": "current", "message": "Use this local reproduction project as the control workspace."},
            )

        self.assertEqual(inspected.status_code, 200)
        self.assertEqual(snapshot.status_code, 200)
        self.assertEqual(snapshot.json()["code_snapshot"]["sync_policy"], "git_only")
        self.assertEqual(snapshot.json()["project"]["active_code_snapshot_id"], snapshot.json()["code_snapshot"]["id"])
        self.assertEqual(chat.status_code, 200)
        self.assertEqual(chat.json()["workspace"]["id"], "ws-current")
        self.assertEqual(chat.json()["code_snapshot"]["id"], snapshot.json()["code_snapshot"]["id"])
        self.assertEqual(chat.json()["code_snapshot"]["git_remote"], "https://github.com/example/my-repro.git")
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_workspace_endpoints_bind_and_inspect_local_root tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_endpoint_updates_project_and_chat_context -v
```

Expected: FAIL with 404 responses for the new endpoints.

- [ ] **Step 3: Import workspace helpers in server**

In `agent_console/server.py`, extend the `agent_console.research` import list:

```python
    LocalWorkspace,
    active_code_snapshot_for_project,
    create_code_snapshot,
    inspect_workspace_path,
    load_code_snapshots,
    load_local_workspaces,
    save_code_snapshot,
    save_local_workspace,
    workspace_id,
```

- [ ] **Step 4: Add route helpers**

Add these private helpers near `_research_projects_for_run`:

```python
def _research_project_by_id(app: FastAPI, project_id: str) -> ResearchProject | None:
    for project in load_research_projects(_research_state_path(app)):
        if project.id == project_id:
            return project
    return None


def _local_workspace_for_project(app: FastAPI, project: ResearchProject) -> LocalWorkspace | None:
    if not project.local_workspace_id:
        return None
    for workspace in load_local_workspaces(_research_state_path(app)):
        if workspace.id == project.local_workspace_id:
            return workspace
    return None


def _project_workspace_payload(app: FastAPI, project: ResearchProject) -> dict[str, Any]:
    workspace = _local_workspace_for_project(app, project)
    active_snapshot = active_code_snapshot_for_project(project, _research_state_path(app))
    return {
        "project": project.to_dict(),
        "workspace": workspace.to_dict() if workspace else None,
        "code_snapshot": active_snapshot.to_dict() if active_snapshot else None,
        "code_snapshots": [snapshot.to_dict() for snapshot in load_code_snapshots(project.id, _research_state_path(app))],
    }
```

- [ ] **Step 5: Add API endpoints**

Add these routes after `api_research_project_chat` or before it:

```python
    @app.get("/api/research/projects/{project_id}/workspace")
    def api_research_project_workspace(project_id: str) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            project = load_or_create_research_project(project_id, "Current workspace research", None, _research_state_path(app))
        return _project_workspace_payload(app, project)

    @app.post("/api/research/projects/{project_id}/workspace")
    def api_save_research_project_workspace(project_id: str, payload: dict[str, Any] = Body(...)) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            project = load_or_create_research_project(project_id, _payload_optional_text(payload, "title") or "Current workspace research", None, _research_state_path(app))
        local_root = _payload_optional_text(payload, "local_root")
        if not local_root:
            raise HTTPException(status_code=400, detail="local_root is required")
        workspace = save_local_workspace(
            LocalWorkspace(
                id=workspace_id(project.id),
                project_id=project.id,
                local_root=local_root,
            ),
            _research_state_path(app),
        )
        saved_project = save_research_project(replace(project, local_workspace_id=workspace.id), _research_state_path(app))
        append_project_event(
            ProjectEvent(
                id=project_event_id(),
                project_id=saved_project.id,
                run_id=saved_project.active_run_id,
                type="workspace_bound",
                source="workspace",
                payload={"workspace_id": workspace.id, "local_root": workspace.local_root},
            ),
            _research_state_path(app),
        )
        return _project_workspace_payload(app, saved_project)

    @app.post("/api/research/projects/{project_id}/workspace/inspect")
    def api_inspect_research_project_workspace(project_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            project = load_or_create_research_project(project_id, "Current workspace research", None, _research_state_path(app))
        local_root = _payload_optional_text(payload, "local_root")
        workspace = _local_workspace_for_project(app, project)
        if local_root is None and workspace is not None:
            local_root = workspace.local_root
        if not local_root:
            raise HTTPException(status_code=400, detail="local_root is required")
        inspected = save_local_workspace(inspect_workspace_path(project.id, local_root), _research_state_path(app))
        saved_project = save_research_project(replace(project, local_workspace_id=inspected.id), _research_state_path(app))
        append_project_event(
            ProjectEvent(
                id=project_event_id(),
                project_id=saved_project.id,
                run_id=saved_project.active_run_id,
                type="workspace_inspected",
                source="workspace",
                payload={
                    "workspace_id": inspected.id,
                    "git_remote": inspected.git_remote,
                    "git_branch": inspected.git_branch,
                    "git_commit": inspected.git_commit,
                    "dirty": inspected.dirty,
                    "inspection_error": inspected.inspection_error,
                },
            ),
            _research_state_path(app),
        )
        return _project_workspace_payload(app, saved_project)

    @app.post("/api/research/projects/{project_id}/code-snapshots")
    def api_create_research_code_snapshot(project_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        project = _research_project_by_id(app, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="research project not found")
        workspace = _local_workspace_for_project(app, project)
        if workspace is None:
            raise HTTPException(status_code=409, detail="research project has no local workspace")
        try:
            event = append_project_event(
                ProjectEvent(
                    id=project_event_id(),
                    project_id=project.id,
                    run_id=project.active_run_id,
                    type="code_snapshot_created",
                    source="workspace",
                    payload={"sync_policy": _payload_optional_text(payload, "sync_policy") or "git_only"},
                ),
                _research_state_path(app),
            )
            snapshot = save_code_snapshot(
                create_code_snapshot(
                    project.id,
                    workspace,
                    sync_policy=_payload_optional_text(payload, "sync_policy") or "git_only",
                    patches_dir=_research_runs_dir(app) / "projects" / project.id / "patches",
                    created_by_event_id=event.id,
                ),
                _research_state_path(app),
            )
            saved_project = save_research_project(replace(project, active_code_snapshot_id=snapshot.id), _research_state_path(app))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _project_workspace_payload(app, saved_project)
```

- [ ] **Step 6: Extend project chat response**

In `api_research_project_chat`, before the return dict, compute:

```python
        workspace = _local_workspace_for_project(app, saved_project)
        active_snapshot = active_code_snapshot_for_project(saved_project, _research_state_path(app))
```

Add these fields to the return dict:

```python
            "workspace": workspace.to_dict() if workspace else None,
            "code_snapshot": active_snapshot.to_dict() if active_snapshot else None,
            "code_snapshots": [snapshot.to_dict() for snapshot in load_code_snapshots(saved_project.id, _research_state_path(app))],
```

- [ ] **Step 7: Run endpoint tests**

Run:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_workspace_endpoints_bind_and_inspect_local_root tests.agent_console.test_server.AgentConsoleServerTests.test_research_code_snapshot_endpoint_updates_project_and_chat_context -v
```

Expected: PASS.

- [ ] **Step 8: Commit Task 3**

Run:

```bash
git add agent_console/server.py tests/agent_console/test_server.py
git commit -m "feat: expose research workspace snapshots"
```

Expected: commit succeeds.

---

### Task 4: Project Workspace UI

**Files:**
- Modify: `agent_console/static/index.html`
- Test: `tests/agent_console/test_static_ui.py`

**Interfaces:**
- Consumes:
  - `GET /api/research/projects/{project_id}/workspace`
  - `POST /api/research/projects/{project_id}/workspace`
  - `POST /api/research/projects/{project_id}/workspace/inspect`
  - `POST /api/research/projects/{project_id}/code-snapshots`
  - project chat fields `workspace`, `code_snapshot`, `code_snapshots`
- Produces static markers:
  - `id="research-workspace-panel"`
  - `id="research-workspace-root"`
  - `id="research-workspace-summary"`
  - `id="research-snapshot-policy"`
  - `data-research-save-workspace`
  - `data-research-inspect-workspace`
  - `data-research-create-snapshot`
  - `function renderResearchWorkspace`
  - `function saveResearchWorkspace`
  - `function inspectResearchWorkspace`
  - `function createResearchCodeSnapshot`

- [ ] **Step 1: Write failing static UI marker test**

Add this test method to `tests/agent_console/test_static_ui.py`:

```python
    def test_research_workspace_ui_markers_exist(self):
        html = INDEX.read_text(encoding="utf-8")

        self.assertIn('id="research-workspace-panel"', html)
        self.assertIn('id="research-workspace-root"', html)
        self.assertIn('id="research-workspace-summary"', html)
        self.assertIn('id="research-snapshot-policy"', html)
        self.assertIn("data-research-save-workspace", html)
        self.assertIn("data-research-inspect-workspace", html)
        self.assertIn("data-research-create-snapshot", html)
        self.assertIn("function renderResearchWorkspace", html)
        self.assertIn("function saveResearchWorkspace", html)
        self.assertIn("function inspectResearchWorkspace", html)
        self.assertIn("function createResearchCodeSnapshot", html)
```

- [ ] **Step 2: Run marker test to verify it fails**

Run:

```bash
python -m unittest tests.agent_console.test_static_ui.StaticUiTests.test_research_workspace_ui_markers_exist -v
```

Expected: FAIL because the new markers do not exist.

- [ ] **Step 3: Add workspace panel markup**

In `agent_console/static/index.html`, add this section inside `id="research-operations"` before `Research Servers`:

```html
          <section class="research-pane" id="research-workspace-panel">
            <h3>Project Workspace</h3>
            <div class="form-grid">
              <input class="field" id="research-workspace-root" placeholder="local project root, e.g. D:\research\my-repro">
              <select class="field" id="research-snapshot-policy">
                <option value="git_only" selected>git_only</option>
                <option value="git_plus_patch">git_plus_patch</option>
              </select>
            </div>
            <div class="button-row">
              <button class="button compact" type="button" data-research-save-workspace>Save Workspace</button>
              <button class="button compact" type="button" data-research-inspect-workspace>Inspect Git</button>
              <button class="button compact" type="button" data-research-create-snapshot>Create Snapshot</button>
            </div>
            <div id="research-workspace-summary" class="stack"></div>
          </section>
```

- [ ] **Step 4: Add state and element references**

In the `state` object, add:

```javascript
      researchWorkspace: null,
      researchCodeSnapshot: null,
      researchCodeSnapshots: [],
```

In the `els` object, add:

```javascript
      researchWorkspaceRoot: document.getElementById("research-workspace-root"),
      researchSnapshotPolicy: document.getElementById("research-snapshot-policy"),
      researchWorkspaceSummary: document.getElementById("research-workspace-summary"),
```

- [ ] **Step 5: Add render function**

Call `renderResearchWorkspace();` inside `renderResearchTerminal()` after `renderResearchServers();`.

Add this function before `renderResearchServers()`:

```javascript
    function renderResearchWorkspace() {
      if (!els.researchWorkspaceSummary) return;
      const workspace = state.researchWorkspace || {};
      const snapshot = state.researchCodeSnapshot || {};
      if (els.researchWorkspaceRoot && workspace.local_root && document.activeElement !== els.researchWorkspaceRoot) {
        els.researchWorkspaceRoot.value = workspace.local_root;
      }
      const dirtyText = workspace.dirty === true ? "dirty" : workspace.dirty === false ? "clean" : "unknown";
      els.researchWorkspaceSummary.innerHTML = `
        <div class="research-card">
          <strong>${escapeHtml(workspace.local_root || "No local workspace bound")}</strong>
          <div class="screen-status">Git: ${escapeHtml(workspace.git_remote || "not inspected")} | ${escapeHtml(workspace.git_branch || "-")} | ${escapeHtml((workspace.git_commit || "").slice(0, 12) || "-")}</div>
          <div class="muted">Dirty: ${escapeHtml(dirtyText)}${workspace.inspection_error ? ` | ${escapeHtml(workspace.inspection_error)}` : ""}</div>
          <div class="screen-status">Active snapshot: ${escapeHtml(snapshot.id || "none")} ${snapshot.sync_policy ? `| ${escapeHtml(snapshot.sync_policy)}` : ""}</div>
        </div>
      `;
    }
```

- [ ] **Step 6: Add workspace API functions**

Add these functions after `sendResearchProjectMessage()`:

```javascript
    async function loadResearchWorkspace() {
      try {
        const response = await fetch(apiUrl(false, `/api/research/projects/${encodeURIComponent(state.researchProjectId || "current")}/workspace`), {
          headers: { "Accept": "application/json" },
        });
        const data = await parseResearchJsonResponse(response);
        state.researchProject = data.project || state.researchProject;
        state.researchWorkspace = data.workspace || null;
        state.researchCodeSnapshot = data.code_snapshot || null;
        state.researchCodeSnapshots = data.code_snapshots || [];
      } catch (error) {
        state.researchStatus = error.message;
      }
      renderResearchTerminal();
    }

    async function saveResearchWorkspace() {
      const localRoot = els.researchWorkspaceRoot ? els.researchWorkspaceRoot.value.trim() : "";
      if (!localRoot) {
        state.researchStatus = "Enter a local project root first.";
        renderResearchTerminal();
        return;
      }
      try {
        const response = await fetch(apiUrl(false, `/api/research/projects/${encodeURIComponent(state.researchProjectId || "current")}/workspace`), {
          method: "POST",
          headers: { "Accept": "application/json", "Content-Type": "application/json" },
          body: JSON.stringify({ local_root: localRoot, title: state.researchProjectTitle || "Current workspace research" }),
        });
        const data = await parseResearchJsonResponse(response);
        state.researchProject = data.project || state.researchProject;
        state.researchWorkspace = data.workspace || null;
        state.researchCodeSnapshot = data.code_snapshot || null;
        state.researchCodeSnapshots = data.code_snapshots || [];
        state.researchStatus = "Workspace saved.";
      } catch (error) {
        state.researchStatus = error.message;
      }
      renderResearchTerminal();
    }

    async function inspectResearchWorkspace() {
      try {
        const response = await fetch(apiUrl(false, `/api/research/projects/${encodeURIComponent(state.researchProjectId || "current")}/workspace/inspect`), {
          method: "POST",
          headers: { "Accept": "application/json", "Content-Type": "application/json" },
          body: JSON.stringify({}),
        });
        const data = await parseResearchJsonResponse(response);
        state.researchProject = data.project || state.researchProject;
        state.researchWorkspace = data.workspace || null;
        state.researchCodeSnapshot = data.code_snapshot || null;
        state.researchCodeSnapshots = data.code_snapshots || [];
        state.researchStatus = "Workspace inspected.";
      } catch (error) {
        state.researchStatus = error.message;
      }
      renderResearchTerminal();
    }

    async function createResearchCodeSnapshot() {
      const policy = els.researchSnapshotPolicy ? els.researchSnapshotPolicy.value : "git_only";
      try {
        const response = await fetch(apiUrl(false, `/api/research/projects/${encodeURIComponent(state.researchProjectId || "current")}/code-snapshots`), {
          method: "POST",
          headers: { "Accept": "application/json", "Content-Type": "application/json" },
          body: JSON.stringify({ sync_policy: policy }),
        });
        const data = await parseResearchJsonResponse(response);
        state.researchProject = data.project || state.researchProject;
        state.researchWorkspace = data.workspace || null;
        state.researchCodeSnapshot = data.code_snapshot || null;
        state.researchCodeSnapshots = data.code_snapshots || [];
        state.researchStatus = "Code snapshot created.";
      } catch (error) {
        state.researchStatus = error.message;
      }
      renderResearchTerminal();
    }
```

- [ ] **Step 7: Wire project chat and click handlers**

In `sendResearchProjectMessage()`, after assigning `state.researchDispatchDecisions`, add:

```javascript
        state.researchWorkspace = data.workspace || state.researchWorkspace || null;
        state.researchCodeSnapshot = data.code_snapshot || state.researchCodeSnapshot || null;
        state.researchCodeSnapshots = data.code_snapshots || state.researchCodeSnapshots || [];
```

In the Research Terminal tab click handler, after `await loadResearchState();`, add:

```javascript
        await loadResearchWorkspace();
```

In the `els.researchTerminal` click handler, add:

```javascript
        if (event.target.closest("[data-research-save-workspace]")) {
          saveResearchWorkspace();
        }
        if (event.target.closest("[data-research-inspect-workspace]")) {
          inspectResearchWorkspace();
        }
        if (event.target.closest("[data-research-create-snapshot]")) {
          createResearchCodeSnapshot();
        }
```

- [ ] **Step 8: Run UI marker test**

Run:

```bash
python -m unittest tests.agent_console.test_static_ui.StaticUiTests.test_research_workspace_ui_markers_exist -v
```

Expected: PASS.

- [ ] **Step 9: Commit Task 4**

Run:

```bash
git add agent_console/static/index.html tests/agent_console/test_static_ui.py
git commit -m "feat: show research workspace state"
```

Expected: commit succeeds.

---

### Task 5: Compatibility Verification and Stabilization

**Files:**
- Modify only files needed to fix failures exposed by this task.

**Interfaces:**
- Verifies all interfaces from Tasks 1-4.
- Preserves existing CliDeck and Research Terminal behavior.

- [ ] **Step 1: Run focused model tests**

Run:

```bash
python -m unittest tests.agent_console.test_research -v
```

Expected: PASS.

- [ ] **Step 2: Run focused server tests**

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

- [ ] **Step 4: Run start script tests**

Run:

```bash
python -m pytest tests/agent_console/test_start_scripts.py -q
```

Expected: `2 passed`.

- [ ] **Step 5: Run full agent console discovery**

Run:

```bash
python -m unittest discover -s tests/agent_console -v
```

Expected: PASS.

- [ ] **Step 6: Run Python compile check**

Run:

```bash
python -m py_compile agent_console/research.py agent_console/server.py agent_console/collectors/ssh.py
```

Expected: command exits with code 0 and prints no syntax errors.

- [ ] **Step 7: Run mobile checks**

Run:

```powershell
Push-Location mobile
npm test
npm run typecheck
Pop-Location
```

Expected: `npm test` and `npm run typecheck` pass.

- [ ] **Step 8: Inspect git status**

Run:

```bash
git status --short --branch
```

Expected: no unstaged or untracked files remain after the task commits, unless a test generated ignored cache files.

- [ ] **Step 9: Commit compatibility fixes if needed**

If Steps 1-7 required code changes, run:

```bash
git add agent_console/research.py agent_console/server.py agent_console/static/index.html tests/agent_console/test_research.py tests/agent_console/test_server.py tests/agent_console/test_static_ui.py
git commit -m "fix: stabilize research workspace slice"
```

Expected: commit succeeds only when there are actual compatibility fixes.

---

## Self-Review Checklist

- Spec coverage: This plan implements V2 Slice 1 from the accepted spec: local project workspace, Git inspection, code snapshots, project chat context, and UI. Dataset plans, server prep shards, readiness, remote inventory, and artifact memory are intentionally left for follow-up plans because each is independently testable and risky enough to deserve its own TDD loop.
- Placeholder scan: This plan contains no TODO, TBD, or placeholder steps. Every task has concrete files, interfaces, tests, implementation snippets, commands, expected outcomes, and commit messages.
- Type consistency: `ResearchProject.local_workspace_id` points to `LocalWorkspace.id`; `ResearchProject.active_code_snapshot_id` points to `CodeSnapshot.id`; `CodeSnapshot.workspace_id` points to `LocalWorkspace.id`; project chat returns `workspace`, `code_snapshot`, and `code_snapshots`.
- Safety check: The only local path field is `LocalWorkspace.local_root`, and no task puts it into `ResearchShard.remote_cwd`, `render_shard_prompt`, or `start_ssh_screen_session`. Dirty patches are written as local files and are not sent to servers in this slice.
