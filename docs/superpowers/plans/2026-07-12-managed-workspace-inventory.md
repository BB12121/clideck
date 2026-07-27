# Managed Workspace And Remote Inventory Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Git optional for local and remote research workspaces while keeping datasets separate and discoverable on Linux servers.

**Architecture:** Extend the existing `CodeSnapshot` contract with a backward-compatible managed archive mode, add bounded remote inventory probes, and deploy managed archives into project-specific Linux directories. Preserve the existing Git path and current permission model.

**Tech Stack:** Python 3, FastAPI, Paramiko/OpenSSH, HTML/CSS/vanilla JavaScript, unittest/pytest.

## Global Constraints

- Do not modify or initialize the user's original local project folder.
- Do not include datasets, checkpoints, virtual environments, caches, or large outputs in code snapshots.
- Do not require Git on the local machine workspace or research server.
- Keep read-only discovery bounded by roots, depth, count, and timeout.
- Preserve existing Git snapshot compatibility and all uncommitted branch work.
- Do not commit changes unless the user explicitly requests it.

---

### Task 1: Managed Local Snapshot

**Files:**
- Modify: `agent_console/research.py`
- Modify: `agent_console/server.py`
- Test: `tests/agent_console/test_research.py`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- Produces: `create_managed_code_snapshot(project_id, workspace, snapshots_dir, limits) -> CodeSnapshot`
- Extends: `CodeSnapshot` with `source_kind`, `manifest_path`, `archive_path`, `archive_sha256`, and optional Git fields.

- [ ] **Step 1: Write failing model and archive tests**

```python
def test_managed_snapshot_archives_source_without_git_or_dataset_outputs(tmp_path):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / "src" / "train.py").write_text("print('ok')")
    (root / "checkpoints").mkdir()
    (root / "checkpoints" / "model.pt").write_bytes(b"weights")
    snapshot = create_managed_code_snapshot("demo", workspace_for(root), tmp_path / "snapshots")
    assert snapshot.source_kind == "managed_archive"
    assert snapshot.archive_sha256
    assert manifest_paths(snapshot) == ["src/train.py"]
```

- [ ] **Step 2: Run the focused test and verify it fails because the managed snapshot API is absent**

Run: `python -m pytest tests/agent_console/test_research.py -k managed_snapshot -q`

- [ ] **Step 3: Extend `CodeSnapshot` compatibly and implement deterministic manifest/archive creation**

```python
@dataclass
class CodeSnapshot:
    ...
    source_kind: str = "git"
    git_remote: str | None = None
    commit: str | None = None
    manifest_path: str | None = None
    archive_path: str | None = None
    archive_sha256: str | None = None
```

- [ ] **Step 4: Make the snapshot API choose Git only when both commit and remote are valid, otherwise choose managed archive**

- [ ] **Step 5: Run focused research and server tests**

Run: `python -m pytest tests/agent_console/test_research.py tests/agent_console/test_server.py -k 'snapshot or workspace' -q`

### Task 2: Persistent Bounded Server Inventory

**Files:**
- Modify: `agent_console/collectors/ssh.py`
- Modify: `agent_console/research.py`
- Modify: `agent_console/server.py`
- Test: `tests/agent_console/test_research.py`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- Produces: `discover_ssh_research_inventory(...) -> tuple[dict, str | None]`
- Produces persisted inventory rows with `code_candidates`, `dataset_candidates`, `environments`, `warnings`, and `observed_at`.

- [ ] **Step 1: Write failing collector parsing and persistence tests**

```python
def test_remote_inventory_accepts_non_git_code_and_separate_dataset_paths():
    payload = inventory_payload(
        code=[{"path": "/workspace/project", "markers": ["pyproject.toml"]}],
        datasets=[{"path": "/data/project", "size_bytes": 1024}],
    )
    inventory = ServerInventorySnapshot.from_dict(payload)
    assert inventory.code_candidates[0]["git"] is False
    assert inventory.dataset_candidates[0]["path"] == "/data/project"
```

- [ ] **Step 2: Run the focused tests and verify failure**

Run: `python -m pytest tests/agent_console/test_research.py tests/agent_console/test_server.py -k inventory -q`

- [ ] **Step 3: Implement a depth/count/time-bounded Linux Python probe and parser**

- [ ] **Step 4: Persist latest inventory per server and expose `POST /api/research/servers/{server_id}/inventory`**

- [ ] **Step 5: Run focused inventory tests**

### Task 3: Deploy Managed Snapshot Without Git

**Files:**
- Modify: `agent_console/collectors/ssh.py`
- Modify: `agent_console/research.py`
- Modify: `agent_console/server.py`
- Test: `tests/agent_console/test_config_ssh.py`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- Produces: `deploy_ssh_managed_snapshot(...) -> tuple[dict | None, str | None]`
- Consumes managed `CodeSnapshot` archive and manifest from Task 1.

- [ ] **Step 1: Write failing deployment tests for password and key SSH targets**

```python
def test_prepare_server_deploys_managed_archive_without_git(client, managed_snapshot):
    response = client.post("/api/research/projects/demo/servers/gpu/prepare", json={})
    assert response.status_code == 200
    assert response.json()["deployment"]["source_kind"] == "managed_archive"
    assert response.json()["deployment"]["remote_workspace"].endswith("/.clideck-workspaces/demo")
```

- [ ] **Step 2: Run focused tests and verify failure**

- [ ] **Step 3: Upload to a temporary path, verify SHA-256, extract atomically, and return the resolved workspace**

- [ ] **Step 4: Point setup and later experiment shards at the resolved managed workspace while preserving Git behavior**

- [ ] **Step 5: Run SSH and preparation tests**

### Task 4: Simple-View Resource Visibility

**Files:**
- Modify: `agent_console/static/index.html`
- Test: `tests/agent_console/test_static_ui.py`

**Interfaces:**
- Consumes inventory and managed snapshot fields from Tasks 1-3.

- [ ] **Step 1: Write a failing static UI test requiring inventory controls and summaries in simple view**

```python
def test_simple_view_exposes_server_inventory_and_managed_snapshot_status():
    html = STATIC_HTML.read_text(encoding="utf-8")
    assert 'data-research-discover-inventory' in html
    assert 'id="research-server-inventory"' in html
    assert 'data-research-advanced' not in inventory_container_tag(html)
```

- [ ] **Step 2: Run the static UI test and verify failure**

- [ ] **Step 3: Add bilingual compact inventory summaries and a discover action to the existing infrastructure panel**

- [ ] **Step 4: Run static UI tests and JavaScript syntax validation**

Run: `python -m unittest tests.agent_console.test_static_ui`

Run: `node -e "const fs=require('fs'),vm=require('vm');const h=fs.readFileSync('agent_console/static/index.html','utf8');const a=h.indexOf('<script>')+8,b=h.indexOf('</script>',a);new vm.Script(h.slice(a,b));"`

### Task 5: End-To-End Verification

**Files:**
- No new production files.

- [ ] **Step 1: Run the complete suite**

Run: `python -m pytest -q`

- [ ] **Step 2: Run `git diff --check` and inspect only the intended diff**

- [ ] **Step 3: Create a temporary no-Git project fixture, create a managed snapshot, and verify its archive excludes data/checkpoint content**

- [ ] **Step 4: Probe the configured test server read-only and verify inventory output without stopping active research tasks**
