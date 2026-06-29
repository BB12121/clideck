# Research Terminal Beta Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an isolated Research Terminal Beta entry in CliDeck that can manage an editable research server pool, plan ARIS-style research shards from chat, dispatch approved shards to remote Codex `screen` sessions, collect whitelisted ARIS artifacts, and summarize runs.

**Architecture:** Keep the beta as a separate local-first orchestration layer. Put research state, permission math, prompt generation, artifact policy, and server adapters in a new `agent_console.research` module; keep `agent_console.server` as thin FastAPI routing; reuse existing SSH and screen collectors through transient `HostConfig` objects. Store beta data in independent JSON files and local `research-runs/` directories so existing CliDeck Hosts and session pages stay stable.

**Tech Stack:** Python 3.10+, FastAPI, `unittest` + `fastapi.testclient.TestClient`, static `agent_console/static/index.html`, SSH + remote `screen`, JSON state files.

## Global Constraints

- Research Terminal Beta must be a separate test entry point, not a replacement for the existing CliDeck dashboard.
- Research Servers must be independent from ordinary Hosts; importing a Host is a copy operation with no automatic sync.
- Default workspace model is an existing remote `remote_cwd`; do not rsync or create isolated workspaces in the first beta.
- Dispatch unit is one shard launched in a remote `screen` session.
- Use Codex-like permissions: run default permission plus server ceiling; effective permission is the stricter value plus shard risk gates.
- Never default to `--dangerously-bypass-approvals-and-sandbox` for Research Terminal shards.
- Do not pull datasets, checkpoints, W&B directories, full logs, full `.git/`, or full workspaces by default.
- Artifact collection must be whitelist-based with per-file and total size limits.
- Final scientific verdicts remain ARIS-gated; Research Terminal summaries are deterministic operational summaries.
- ResearchServer must be converted to transient `HostConfig` for monitoring; never write Research Servers into `agent-console.toml`.
- Keep existing untracked `.superpowers/` and `mobile/` directories untouched.

---

## File Structure

- Create `agent_console/research.py`
  - Owns beta dataclasses, JSON persistence, public serialization, validation, permission calculation, deterministic plan preview, shard prompt generation, transient `HostConfig` adapters, artifact policy, conversation JSONL helpers, and deterministic summary writing.
- Modify `agent_console/collectors/ssh.py`
  - Add safe Codex launch mode support to `start_ssh_screen_session`.
  - Add `collect_ssh_artifacts` for whitelist-based small artifact transfer.
- Modify `agent_console/server.py`
  - Import `agent_console.research` helpers.
  - Add `/api/research/...` routes while leaving existing `/api/hosts`, `/api/snapshot`, and `/api/sessions` behavior unchanged.
- Modify `agent_console/static/index.html`
  - Add a separate `Research Terminal Beta` tab/view, server pool controls, chat/run form, plan preview, shard table, and collection/summarize actions.
- Modify `.gitignore`
  - Add `research-terminal-servers.json`, `research-terminal-state.json`, and `research-runs/`.
- Create `tests/agent_console/test_research.py`
  - Unit-test research model, persistence, permissions, planning, prompts, artifact filtering, and summary generation.
- Modify `tests/agent_console/test_config_ssh.py`
  - Test safe vs full-access Codex launch and artifact collector probe behavior.
- Modify `tests/agent_console/test_server.py`
  - Test Research Terminal API routes with mocked SSH helpers.
- Modify `tests/agent_console/test_static_ui.py`
  - Test beta entry point and key DOM/JS markers.

---

### Task 1: Research State Model And Persistence

**Files:**
- Create: `agent_console/research.py`
- Create: `tests/agent_console/test_research.py`
- Modify: `.gitignore`

**Interfaces:**
- Consumes: `agent_console.config.HostConfig`
- Produces:
  - `ResearchServer`, `ResearchBudget`, `ResearchRun`, `ResearchShard`
  - `load_research_servers(path: Path | None = None) -> list[ResearchServer]`
  - `save_research_server(server: ResearchServer, path: Path | None = None) -> list[ResearchServer]`
  - `delete_research_server(server_id: str, path: Path | None = None) -> list[ResearchServer]`
  - `load_research_state(path: Path | None = None) -> dict[str, Any]`
  - `write_research_state(data: dict[str, Any], path: Path | None = None) -> None`
  - `load_research_runs(path: Path | None = None) -> list[ResearchRun]`
  - `save_research_run(run: ResearchRun, path: Path | None = None) -> ResearchRun`
  - `load_research_shards(run_id: str, path: Path | None = None) -> list[ResearchShard]`
  - `save_research_shards(run_id: str, shards: list[ResearchShard], path: Path | None = None) -> list[ResearchShard]`
  - `research_server_from_payload(payload: dict[str, Any], existing: ResearchServer | None = None) -> ResearchServer`
  - `research_run_from_payload(payload: dict[str, Any]) -> ResearchRun`
  - `import_research_server_from_host(host: HostConfig, payload: dict[str, Any] | None = None) -> ResearchServer`
  - `research_server_to_host_config(server: ResearchServer) -> HostConfig`

- [ ] **Step 1: Write failing persistence tests**

Add this test class to `tests/agent_console/test_research.py`:

```python
import json
import tempfile
import unittest
from pathlib import Path

from agent_console.config import HostConfig
from agent_console.research import (
    ResearchBudget,
    ResearchRun,
    ResearchServer,
    ResearchShard,
    delete_research_server,
    import_research_server_from_host,
    load_research_runs,
    load_research_servers,
    load_research_shards,
    research_run_from_payload,
    research_server_from_payload,
    research_server_to_host_config,
    save_research_run,
    save_research_server,
    save_research_shards,
)


class ResearchModelPersistenceTests(unittest.TestCase):
    def test_server_round_trip_keeps_password_private_in_public_dict(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "servers.json"
            server = ResearchServer(
                id="gpu-a",
                label="GPU A",
                ssh="alice@gpu-a:22",
                password="secret",
                remote_cwd="/home/alice/research",
                tags=["idea", "4090"],
            )

            saved = save_research_server(server, path)
            loaded = load_research_servers(path)

        self.assertEqual([row.id for row in saved], ["gpu-a"])
        self.assertEqual(loaded[0].password, "secret")
        self.assertTrue(loaded[0].to_public_dict()["has_password"])
        self.assertNotIn("password", loaded[0].to_public_dict())

    def test_server_payload_preserves_existing_password_when_blank(self):
        existing = ResearchServer(
            id="gpu-a",
            label="Old",
            ssh="alice@gpu-a",
            password="secret",
            remote_cwd="/old",
        )
        payload = {
            "id": "gpu-a",
            "label": "GPU A",
            "ssh": "alice@gpu-a",
            "password": "",
            "remote_cwd": "/new",
            "permission_ceiling": "auto_safe_tasks",
            "max_concurrent_shards": 2,
            "tags": ["experiment"],
            "enabled": True,
        }

        server = research_server_from_payload(payload, existing=existing)

        self.assertEqual(server.password, "secret")
        self.assertEqual(server.remote_cwd, "/new")
        self.assertEqual(server.max_concurrent_shards, 2)

    def test_import_from_host_is_copy_with_research_fields(self):
        host = HostConfig(
            id="gpu-a",
            label="GPU A",
            type="ssh",
            ssh="alice@gpu-a",
            password="secret",
            root="/home/alice/project",
            command_timeout_seconds=22,
        )

        server = import_research_server_from_host(host, {"tags": ["idea"], "remote_cwd": "/home/alice/aris"})

        self.assertEqual(server.id, "gpu-a")
        self.assertEqual(server.imported_from_host_id, "gpu-a")
        self.assertEqual(server.password, "secret")
        self.assertEqual(server.remote_cwd, "/home/alice/aris")
        self.assertEqual(server.tags, ["idea"])
        self.assertEqual(server.command_timeout_seconds, 22)

    def test_import_rejects_non_ssh_host(self):
        host = HostConfig(id="local", label="Local", type="local")

        with self.assertRaises(ValueError) as ctx:
            import_research_server_from_host(host)

        self.assertIn("SSH", str(ctx.exception))

    def test_run_and_shard_state_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            run = ResearchRun(
                id="rt-test",
                title="Test run",
                objective="Explore a compression idea",
                permission_profile="ask_before_dispatch",
                budget=ResearchBudget(max_gpu_hours=2, max_shards=3),
            )
            shard = ResearchShard(
                id="shard-idea",
                run_id="rt-test",
                title="Idea discovery",
                phase="idea_discovery",
                server_id="gpu-a",
                remote_cwd="/repo",
                prompt="Use ARIS.",
            )

            save_research_run(run, path)
            save_research_shards("rt-test", [shard], path)

            runs = load_research_runs(path)
            shards = load_research_shards("rt-test", path)

        self.assertEqual(runs[0].budget.max_shards, 3)
        self.assertEqual(shards[0].id, "shard-idea")
        self.assertEqual(shards[0].artifact_status, "not_collected")

    def test_delete_research_server_removes_only_matching_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "servers.json"
            save_research_server(ResearchServer(id="gpu-a", label="GPU A", ssh="a@gpu", remote_cwd="/a"), path)
            save_research_server(ResearchServer(id="gpu-b", label="GPU B", ssh="b@gpu", remote_cwd="/b"), path)

            remaining = delete_research_server("gpu-a", path)

        self.assertEqual([server.id for server in remaining], ["gpu-b"])

    def test_research_server_to_host_config_is_transient_and_action_enabled(self):
        server = ResearchServer(
            id="gpu-a",
            label="GPU A",
            ssh="alice@gpu-a",
            password="secret",
            remote_cwd="/repo",
            command_timeout_seconds=31,
        )

        host = research_server_to_host_config(server)

        self.assertEqual(host.id, "research-gpu-a")
        self.assertEqual(host.type, "ssh")
        self.assertEqual(host.ssh, "alice@gpu-a")
        self.assertEqual(host.password, "secret")
        self.assertTrue(host.enable_actions)
        self.assertEqual(host.command_timeout_seconds, 31)

    def test_invalid_permission_profile_is_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            research_run_from_payload({"title": "Bad", "objective": "x", "permission_profile": "root"})

        self.assertIn("permission_profile", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
python -m unittest tests.agent_console.test_research -v
```

Expected: FAIL with `ModuleNotFoundError: No module named 'agent_console.research'`.

- [ ] **Step 3: Add `.gitignore` runtime entries**

Append these exact lines to `.gitignore` under the existing local runtime config/state section:

```gitignore
research-terminal-servers.json
research-terminal-state.json
research-runs/
```

- [ ] **Step 4: Create `agent_console/research.py` with model and persistence code**

Create `agent_console/research.py` with these definitions:

```python
from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from agent_console.config import HostConfig


SERVERS_FILE = Path("research-terminal-servers.json")
STATE_FILE = Path("research-terminal-state.json")
RUNS_DIR = Path("research-runs")

PERMISSION_PROFILES = [
    "plan_only",
    "ask_before_dispatch",
    "auto_safe_tasks",
    "manual_follow_up",
    "full_auto_within_budget",
]
RUN_STATUSES = {"draft", "planned", "dispatching", "running", "collecting", "summarized", "failed", "archived"}
SHARD_STATUSES = {"draft", "queued", "dispatching", "running", "waiting", "completed", "failed", "collecting", "collected"}
ARTIFACT_STATUSES = {"not_collected", "collected", "partial", "failed"}
RISK_LEVELS = {"low", "medium", "high"}
ACTIVE_SHARD_STATUSES = {"dispatching", "running", "waiting", "collecting"}


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def slugify(value: str, fallback: str = "item") -> str:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", value.strip()).strip(".-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug[:80] or fallback


@dataclass
class ResearchBudget:
    max_gpu_hours: int | None = None
    max_shards: int = 4

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "ResearchBudget":
        row = value if isinstance(value, dict) else {}
        max_gpu_hours = _optional_positive_int(row.get("max_gpu_hours"), "budget.max_gpu_hours")
        max_shards = _positive_int(row.get("max_shards", 4), "budget.max_shards")
        return cls(max_gpu_hours=max_gpu_hours, max_shards=max_shards)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ResearchServer:
    id: str
    label: str
    ssh: str
    password: str | None = None
    remote_cwd: str = "~"
    env_setup: str = ""
    codex_command: str = "codex"
    allow_full_access_codex: bool = False
    permission_ceiling: str = "auto_safe_tasks"
    max_concurrent_shards: int = 1
    tags: list[str] = field(default_factory=list)
    enabled: bool = True
    imported_from_host_id: str | None = None
    command_timeout_seconds: int = 15

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "ResearchServer":
        server = cls(
            id=_required_text(row.get("id"), "id"),
            label=_text(row.get("label"), row.get("id")),
            ssh=_required_text(row.get("ssh"), "ssh"),
            password=_optional_text(row.get("password")),
            remote_cwd=_text(row.get("remote_cwd"), "~"),
            env_setup=_text(row.get("env_setup"), ""),
            codex_command=_text(row.get("codex_command"), "codex"),
            allow_full_access_codex=_bool(row.get("allow_full_access_codex"), False, "allow_full_access_codex"),
            permission_ceiling=_permission_profile(row.get("permission_ceiling"), "permission_ceiling"),
            max_concurrent_shards=_positive_int(row.get("max_concurrent_shards", 1), "max_concurrent_shards"),
            tags=_text_list(row.get("tags")),
            enabled=_bool(row.get("enabled"), True, "enabled"),
            imported_from_host_id=_optional_text(row.get("imported_from_host_id")),
            command_timeout_seconds=_positive_int(row.get("command_timeout_seconds", 15), "command_timeout_seconds"),
        )
        if server.codex_command not in {"codex", "codex --dangerously-bypass-approvals-and-sandbox"}:
            raise ValueError("codex_command must be codex or codex --dangerously-bypass-approvals-and-sandbox")
        return server

    def to_storage_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_public_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("password", None)
        data["has_password"] = bool(self.password)
        return data


@dataclass
class ResearchRun:
    id: str
    title: str
    objective: str
    status: str = "draft"
    permission_profile: str = "ask_before_dispatch"
    budget: ResearchBudget = field(default_factory=ResearchBudget)
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "ResearchRun":
        return cls(
            id=_required_text(row.get("id"), "id"),
            title=_required_text(row.get("title"), "title"),
            objective=_required_text(row.get("objective"), "objective"),
            status=_choice(_text(row.get("status"), "draft"), RUN_STATUSES, "status"),
            permission_profile=_permission_profile(row.get("permission_profile"), "permission_profile"),
            budget=ResearchBudget.from_dict(row.get("budget") if isinstance(row.get("budget"), dict) else None),
            created_at=_text(row.get("created_at"), now_iso()),
            updated_at=_text(row.get("updated_at"), now_iso()),
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["budget"] = self.budget.to_dict()
        return data


@dataclass
class ResearchShard:
    id: str
    run_id: str
    title: str
    phase: str
    status: str = "draft"
    risk: str = "low"
    server_id: str | None = None
    screen_session: str | None = None
    remote_cwd: str | None = None
    prompt: str = ""
    expected_artifacts: list[str] = field(default_factory=list)
    artifact_status: str = "not_collected"
    last_error: str | None = None
    permission_profile: str | None = None
    hard_confirmations: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "ResearchShard":
        return cls(
            id=_required_text(row.get("id"), "id"),
            run_id=_required_text(row.get("run_id"), "run_id"),
            title=_required_text(row.get("title"), "title"),
            phase=_required_text(row.get("phase"), "phase"),
            status=_choice(_text(row.get("status"), "draft"), SHARD_STATUSES, "status"),
            risk=_choice(_text(row.get("risk"), "low"), RISK_LEVELS, "risk"),
            server_id=_optional_text(row.get("server_id")),
            screen_session=_optional_text(row.get("screen_session")),
            remote_cwd=_optional_text(row.get("remote_cwd")),
            prompt=_text(row.get("prompt"), ""),
            expected_artifacts=_text_list(row.get("expected_artifacts")),
            artifact_status=_choice(_text(row.get("artifact_status"), "not_collected"), ARTIFACT_STATUSES, "artifact_status"),
            last_error=_optional_text(row.get("last_error")),
            permission_profile=_optional_text(row.get("permission_profile")),
            hard_confirmations=_text_list(row.get("hard_confirmations")),
            created_at=_text(row.get("created_at"), now_iso()),
            updated_at=_text(row.get("updated_at"), now_iso()),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_research_servers(path: Path | None = None) -> list[ResearchServer]:
    data = _read_json(path or SERVERS_FILE, default=[])
    rows = data if isinstance(data, list) else []
    return [ResearchServer.from_dict(row) for row in rows if isinstance(row, dict)]


def save_research_server(server: ResearchServer, path: Path | None = None) -> list[ResearchServer]:
    target = path or SERVERS_FILE
    normalized = ResearchServer.from_dict(server.to_storage_dict())
    servers = [row for row in load_research_servers(target) if row.id != normalized.id]
    servers.append(normalized)
    servers.sort(key=lambda row: row.id.lower())
    _write_json(target, [row.to_storage_dict() for row in servers])
    return servers


def delete_research_server(server_id: str, path: Path | None = None) -> list[ResearchServer]:
    target = path or SERVERS_FILE
    normalized_id = server_id.strip()
    servers = [row for row in load_research_servers(target) if row.id != normalized_id]
    _write_json(target, [row.to_storage_dict() for row in servers])
    return servers


def load_research_state(path: Path | None = None) -> dict[str, Any]:
    data = _read_json(path or STATE_FILE, default={})
    return data if isinstance(data, dict) else {}


def write_research_state(data: dict[str, Any], path: Path | None = None) -> None:
    _write_json(path or STATE_FILE, data)


def load_research_runs(path: Path | None = None) -> list[ResearchRun]:
    rows = load_research_state(path).get("runs")
    return [ResearchRun.from_dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def save_research_run(run: ResearchRun, path: Path | None = None) -> ResearchRun:
    target = path or STATE_FILE
    state = load_research_state(target)
    rows = [row for row in load_research_runs(target) if row.id != run.id]
    saved = replace(run, updated_at=now_iso())
    rows.append(saved)
    rows.sort(key=lambda row: row.created_at)
    state["runs"] = [row.to_dict() for row in rows]
    state.setdefault("shards", {})
    write_research_state(state, target)
    return saved


def load_research_shards(run_id: str, path: Path | None = None) -> list[ResearchShard]:
    rows = load_research_state(path).get("shards", {}).get(run_id)
    return [ResearchShard.from_dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def save_research_shards(run_id: str, shards: list[ResearchShard], path: Path | None = None) -> list[ResearchShard]:
    target = path or STATE_FILE
    state = load_research_state(target)
    state.setdefault("runs", [run.to_dict() for run in load_research_runs(target)])
    all_shards = state.setdefault("shards", {})
    saved = [ResearchShard.from_dict(replace(shard, updated_at=now_iso()).to_dict()) for shard in shards]
    all_shards[run_id] = [shard.to_dict() for shard in saved]
    write_research_state(state, target)
    return saved


def research_server_from_payload(payload: dict[str, Any], existing: ResearchServer | None = None) -> ResearchServer:
    password = payload.get("password")
    if password == "" and existing is not None:
        password = existing.password
    row = {
        "id": payload.get("id"),
        "label": payload.get("label") or payload.get("id"),
        "ssh": payload.get("ssh"),
        "password": password,
        "remote_cwd": payload.get("remote_cwd", "~"),
        "env_setup": payload.get("env_setup", ""),
        "codex_command": payload.get("codex_command", "codex"),
        "allow_full_access_codex": payload.get("allow_full_access_codex", False),
        "permission_ceiling": payload.get("permission_ceiling", "auto_safe_tasks"),
        "max_concurrent_shards": payload.get("max_concurrent_shards", 1),
        "tags": payload.get("tags", []),
        "enabled": payload.get("enabled", True),
        "imported_from_host_id": payload.get("imported_from_host_id"),
        "command_timeout_seconds": payload.get("command_timeout_seconds", 15),
    }
    return ResearchServer.from_dict(row)


def research_run_from_payload(payload: dict[str, Any]) -> ResearchRun:
    title = _required_text(payload.get("title"), "title")
    objective = _required_text(payload.get("objective"), "objective")
    run_id = _text(payload.get("id"), f"rt-{time.strftime('%Y%m%d-%H%M%S')}-{slugify(title, 'run')[:24]}")
    return ResearchRun(
        id=run_id,
        title=title,
        objective=objective,
        permission_profile=_permission_profile(payload.get("permission_profile", "ask_before_dispatch"), "permission_profile"),
        budget=ResearchBudget.from_dict(payload.get("budget") if isinstance(payload.get("budget"), dict) else None),
    )


def import_research_server_from_host(host: HostConfig, payload: dict[str, Any] | None = None) -> ResearchServer:
    if host.type != "ssh" or not host.ssh:
        raise ValueError("only SSH hosts can be imported as Research Servers")
    overrides = payload or {}
    return research_server_from_payload(
        {
            "id": overrides.get("id", host.id),
            "label": overrides.get("label", host.label),
            "ssh": overrides.get("ssh", host.ssh),
            "password": overrides.get("password", host.password),
            "remote_cwd": overrides.get("remote_cwd", host.root or "~"),
            "tags": overrides.get("tags", []),
            "permission_ceiling": overrides.get("permission_ceiling", "auto_safe_tasks"),
            "max_concurrent_shards": overrides.get("max_concurrent_shards", 1),
            "enabled": overrides.get("enabled", True),
            "imported_from_host_id": host.id,
            "command_timeout_seconds": overrides.get("command_timeout_seconds", host.command_timeout_seconds),
        }
    )


def research_server_to_host_config(server: ResearchServer) -> HostConfig:
    return HostConfig(
        id=f"research-{server.id}",
        label=server.label,
        type="ssh",
        ssh=server.ssh,
        password=server.password,
        root=server.remote_cwd,
        command_timeout_seconds=server.command_timeout_seconds,
        enable_actions=True,
    )


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _text(value: Any, default: Any) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else str(default)


def _optional_text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _text_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _bool(value: Any, default: bool, field: str) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValueError(f"{field} must be a boolean")
    return value


def _positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _optional_positive_int(value: Any, field: str) -> int | None:
    if value is None:
        return None
    return _positive_int(value, field)


def _choice(value: str, choices: set[str], field: str) -> str:
    if value not in choices:
        raise ValueError(f"{field} must be one of {', '.join(sorted(choices))}")
    return value


def _permission_profile(value: Any, field: str) -> str:
    profile = _text(value, "ask_before_dispatch")
    if profile not in PERMISSION_PROFILES:
        raise ValueError(f"{field} must be one of {', '.join(PERMISSION_PROFILES)}")
    return profile
```

- [ ] **Step 5: Run focused tests**

Run:

```bash
python -m unittest tests.agent_console.test_research -v
```

Expected: PASS.

- [ ] **Step 6: Commit Task 1**

Run:

```bash
git add .gitignore agent_console/research.py tests/agent_console/test_research.py
git commit -m "feat: add research terminal state model"
```

---

### Task 2: Permission Math, Plan Preview, Prompt Contract, And Conversation Log

**Files:**
- Modify: `agent_console/research.py`
- Modify: `tests/agent_console/test_research.py`

**Interfaces:**
- Consumes from Task 1: `ResearchRun`, `ResearchServer`, `ResearchShard`, `RUNS_DIR`, `PERMISSION_PROFILES`
- Produces:
  - `PermissionDecision`
  - `effective_permission(run_profile: str, server_ceiling: str, risk: str, server: ResearchServer | None = None, launch_full_access: bool = False) -> PermissionDecision`
  - `build_research_plan_preview(run: ResearchRun, servers: list[ResearchServer], aris_inventory: list[str] | None = None) -> dict[str, Any]`
  - `render_shard_prompt(run: ResearchRun, shard: ResearchShard) -> str`
  - `append_research_message(run_id: str, role: str, text: str, runs_dir: Path | None = None) -> dict[str, Any]`
  - `load_research_messages(run_id: str, runs_dir: Path | None = None) -> list[dict[str, Any]]`

- [ ] **Step 1: Write failing permission and plan tests**

Append these tests to `ResearchModelPersistenceTests`:

```python
    def test_effective_permission_uses_stricter_server_ceiling(self):
        from agent_console.research import effective_permission

        server = ResearchServer(
            id="gpu-a",
            label="GPU A",
            ssh="alice@gpu-a",
            remote_cwd="/repo",
            permission_ceiling="ask_before_dispatch",
        )

        decision = effective_permission("full_auto_within_budget", server.permission_ceiling, "low", server)

        self.assertEqual(decision.effective_profile, "ask_before_dispatch")
        self.assertTrue(decision.allowed_to_dispatch)
        self.assertTrue(decision.requires_approval)

    def test_plan_only_blocks_dispatch(self):
        from agent_console.research import effective_permission

        decision = effective_permission("plan_only", "full_auto_within_budget", "low")

        self.assertEqual(decision.effective_profile, "plan_only")
        self.assertFalse(decision.allowed_to_dispatch)
        self.assertIn("permission profile is plan_only", decision.reasons)

    def test_high_risk_gpu_shard_requires_hard_confirmation(self):
        from agent_console.research import effective_permission

        decision = effective_permission("full_auto_within_budget", "full_auto_within_budget", "high")

        self.assertTrue(decision.allowed_to_dispatch)
        self.assertTrue(decision.requires_approval)
        self.assertIn("high_risk_gpu_or_cost", decision.hard_confirmations)

    def test_full_access_requires_server_allow_flag(self):
        from agent_console.research import effective_permission

        server = ResearchServer(
            id="gpu-a",
            label="GPU A",
            ssh="alice@gpu-a",
            remote_cwd="/repo",
            allow_full_access_codex=False,
        )

        decision = effective_permission("full_auto_within_budget", "full_auto_within_budget", "low", server, launch_full_access=True)

        self.assertFalse(decision.allowed_to_dispatch)
        self.assertIn("full_access_codex_not_allowed_by_server", decision.hard_confirmations)

    def test_build_plan_preview_assigns_enabled_tagged_servers(self):
        from agent_console.research import build_research_plan_preview

        run = ResearchRun(
            id="rt-test",
            title="ARIS compression",
            objective="Use ARIS to explore ideas, refine one, and run a small experiment.",
            permission_profile="auto_safe_tasks",
            budget=ResearchBudget(max_shards=3),
        )
        servers = [
            ResearchServer(id="cpu-a", label="CPU A", ssh="cpu", remote_cwd="/cpu", tags=["idea"]),
            ResearchServer(id="gpu-a", label="GPU A", ssh="gpu", remote_cwd="/gpu", tags=["experiment"], permission_ceiling="ask_before_dispatch"),
        ]

        preview = build_research_plan_preview(run, servers, ["RESEARCH_BRIEF.md"])

        self.assertEqual(preview["run"]["id"], "rt-test")
        self.assertEqual(len(preview["shards"]), 3)
        self.assertEqual(preview["shards"][0]["server_id"], "cpu-a")
        self.assertEqual(preview["shards"][2]["server_id"], "gpu-a")
        self.assertIn("RESEARCH_BRIEF.md", preview["aris_inventory"])
        self.assertIn("requires_approval", preview["shards"][2]["permission"])

    def test_render_shard_prompt_contains_aris_contract(self):
        from agent_console.research import render_shard_prompt

        run = ResearchRun(id="rt-test", title="Test", objective="Explore a method")
        shard = ResearchShard(
            id="shard-idea",
            run_id="rt-test",
            title="Idea discovery",
            phase="idea_discovery",
            remote_cwd="/repo",
            expected_artifacts=["idea-stage/IDEA_REPORT.md"],
        )

        prompt = render_shard_prompt(run, shard)

        self.assertIn("You are shard shard-idea for Research Run rt-test.", prompt)
        self.assertIn("Use ARIS as the main workflow system.", prompt)
        self.assertIn("idea-stage/IDEA_REPORT.md", prompt)
        self.assertIn("Do not claim final scientific acceptance", prompt)

    def test_research_conversation_jsonl_round_trip(self):
        from agent_console.research import append_research_message, load_research_messages

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            append_research_message("rt-test", "user", "Explore this direction", root)
            append_research_message("rt-test", "assistant", "I drafted a preview", root)

            messages = load_research_messages("rt-test", root)

        self.assertEqual([row["role"] for row in messages], ["user", "assistant"])
        self.assertEqual(messages[0]["text"], "Explore this direction")
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
python -m unittest tests.agent_console.test_research -v
```

Expected: FAIL with `ImportError` for `effective_permission` or `build_research_plan_preview`.

- [ ] **Step 3: Add permission and planning code**

Append this code to `agent_console/research.py`:

```python
DEFAULT_ARTIFACT_PATTERNS = [
    "RESEARCH_BRIEF.md",
    "idea-stage/IDEA_REPORT.md",
    "idea-stage/IDEA_CANDIDATES.md",
    "refine-logs/FINAL_PROPOSAL.md",
    "refine-logs/EXPERIMENT_PLAN.md",
    "refine-logs/EXPERIMENT_TRACKER.md",
    "refine-logs/EXPERIMENT_RESULTS.md",
    "EXPERIMENT_LOG.md",
    "NARRATIVE_REPORT.md",
    "review-stage/AUTO_REVIEW.md",
    ".aris/runs/*.json",
    "research-wiki/query_pack.md",
    "results/**/*.json",
    "results/**/*.csv",
    "figures/**/*.json",
]


@dataclass
class PermissionDecision:
    effective_profile: str
    allowed_to_dispatch: bool
    requires_approval: bool
    hard_confirmations: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def effective_permission(
    run_profile: str,
    server_ceiling: str,
    risk: str,
    server: ResearchServer | None = None,
    launch_full_access: bool = False,
) -> PermissionDecision:
    run_profile = _permission_profile(run_profile, "run_profile")
    server_ceiling = _permission_profile(server_ceiling, "server_ceiling")
    risk = _choice(risk, RISK_LEVELS, "risk")
    effective_index = min(PERMISSION_PROFILES.index(run_profile), PERMISSION_PROFILES.index(server_ceiling))
    effective = PERMISSION_PROFILES[effective_index]
    hard: list[str] = []
    reasons: list[str] = []
    allowed = effective != "plan_only"
    requires = effective == "ask_before_dispatch"

    if not allowed:
        reasons.append("permission profile is plan_only")
    if effective == "auto_safe_tasks" and risk in {"medium", "high"}:
        requires = True
        reasons.append("risk exceeds auto_safe_tasks")
    if risk == "high":
        requires = True
        hard.append("high_risk_gpu_or_cost")
    if launch_full_access:
        if server is None or not server.allow_full_access_codex:
            allowed = False
            requires = True
            hard.append("full_access_codex_not_allowed_by_server")
        else:
            hard.append("full_access_codex")
            requires = True
    return PermissionDecision(
        effective_profile=effective,
        allowed_to_dispatch=allowed,
        requires_approval=requires,
        hard_confirmations=hard,
        reasons=reasons,
    )


def build_research_plan_preview(
    run: ResearchRun,
    servers: list[ResearchServer],
    aris_inventory: list[str] | None = None,
) -> dict[str, Any]:
    enabled = [server for server in servers if server.enabled]
    specs = [
        {
            "slug": "idea",
            "title": "Idea discovery and literature lens",
            "phase": "idea_discovery",
            "risk": "low",
            "tags": ["idea", "cheap"],
            "artifacts": ["RESEARCH_BRIEF.md", "idea-stage/IDEA_REPORT.md", "idea-stage/IDEA_CANDIDATES.md"],
            "assignment": "Use ARIS idea discovery, research-lit, and novelty-check to map promising directions.",
        },
        {
            "slug": "refine",
            "title": "Research refinement and experiment plan",
            "phase": "research_refine",
            "risk": "medium",
            "tags": ["idea", "experiment"],
            "artifacts": ["refine-logs/FINAL_PROPOSAL.md", "refine-logs/EXPERIMENT_PLAN.md"],
            "assignment": "Use ARIS research-refine and experiment-plan to turn the strongest direction into a testable plan.",
        },
        {
            "slug": "experiment",
            "title": "Small experiment bridge smoke run",
            "phase": "experiment_bridge",
            "risk": "high",
            "tags": ["experiment", "gpu", "a100", "4090"],
            "artifacts": ["refine-logs/EXPERIMENT_TRACKER.md", "refine-logs/EXPERIMENT_RESULTS.md", "EXPERIMENT_LOG.md"],
            "assignment": "Use ARIS experiment-bridge or experiment-queue for a small, bounded smoke experiment.",
        },
    ][: run.budget.max_shards]

    shards: list[dict[str, Any]] = []
    warnings: list[str] = []
    for spec in specs:
        server = _select_server(enabled, spec["tags"])
        if server is None:
            warnings.append(f"no enabled server available for {spec['phase']}")
        launch_full_access = bool(server and server.codex_command == "codex --dangerously-bypass-approvals-and-sandbox")
        decision = effective_permission(
            run.permission_profile,
            server.permission_ceiling if server else "plan_only",
            spec["risk"],
            server,
            launch_full_access=launch_full_access,
        )
        shard = ResearchShard(
            id=f"shard-{spec['slug']}",
            run_id=run.id,
            title=spec["title"],
            phase=spec["phase"],
            risk=spec["risk"],
            server_id=server.id if server else None,
            remote_cwd=server.remote_cwd if server else None,
            expected_artifacts=list(spec["artifacts"]),
            permission_profile=decision.effective_profile,
            hard_confirmations=list(decision.hard_confirmations),
        )
        shard.prompt = render_shard_prompt(run, shard, assignment=spec["assignment"])
        row = shard.to_dict()
        row["permission"] = decision.to_dict()
        row["server_label"] = server.label if server else None
        row["match_reason"] = _match_reason(server, spec["tags"]) if server else "no enabled server"
        shards.append(row)

    return {
        "run": run.to_dict(),
        "aris_inventory": sorted(aris_inventory or []),
        "shards": shards,
        "warnings": warnings,
    }


def render_shard_prompt(run: ResearchRun, shard: ResearchShard, assignment: str | None = None) -> str:
    artifacts = "\n".join(f"- {path}" for path in shard.expected_artifacts) or "- Standard ARIS artifacts from the assigned workflow"
    task = assignment or shard.title
    return (
        f"You are shard {shard.id} for Research Run {run.id}.\n\n"
        f"Objective:\n{run.objective}\n\n"
        f"Assignment:\n{task}\n\n"
        "Use ARIS as the main workflow system. Prefer the named skills and workflows implied by this phase.\n\n"
        f"Phase:\n{shard.phase}\n\n"
        f"Remote working directory:\n{shard.remote_cwd or '~'}\n\n"
        f"Permission constraints:\n{shard.permission_profile or run.permission_profile}\n\n"
        f"Expected artifacts:\n{artifacts}\n\n"
        "When done, write or update the expected artifacts, then report a concise handoff:\n"
        "- completed work\n"
        "- artifact paths\n"
        "- blockers\n"
        "- proposed next shards, if any\n\n"
        "Do not claim final scientific acceptance without the relevant ARIS review, result-to-claim, or deterministic verification gate."
    )


def append_research_message(run_id: str, role: str, text: str, runs_dir: Path | None = None) -> dict[str, Any]:
    if role not in {"user", "assistant", "system"}:
        raise ValueError("role must be user, assistant, or system")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must be a non-empty string")
    row = {"created_at": now_iso(), "role": role, "text": text}
    path = _conversation_path(run_id, runs_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")
    return row


def load_research_messages(run_id: str, runs_dir: Path | None = None) -> list[dict[str, Any]]:
    path = _conversation_path(run_id, runs_dir)
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict) and isinstance(row.get("role"), str) and isinstance(row.get("text"), str):
                    rows.append(row)
    except OSError:
        return []
    return rows


def _conversation_path(run_id: str, runs_dir: Path | None) -> Path:
    return (runs_dir or RUNS_DIR) / slugify(run_id, "run") / "conversation.jsonl"


def _select_server(servers: list[ResearchServer], tags: list[str]) -> ResearchServer | None:
    lowered = [tag.lower() for tag in tags]
    for server in servers:
        server_tags = {tag.lower() for tag in server.tags}
        if server_tags.intersection(lowered):
            return server
    return servers[0] if servers else None


def _match_reason(server: ResearchServer | None, tags: list[str]) -> str:
    if server is None:
        return "no enabled server"
    matched = sorted(set(tag.lower() for tag in server.tags).intersection(tag.lower() for tag in tags))
    return "matched tags: " + ", ".join(matched) if matched else "first enabled server"
```

- [ ] **Step 4: Run focused tests**

Run:

```bash
python -m unittest tests.agent_console.test_research -v
```

Expected: PASS.

- [ ] **Step 5: Commit Task 2**

Run:

```bash
git add agent_console/research.py tests/agent_console/test_research.py
git commit -m "feat: add research planning permissions"
```

---

### Task 3: Safe SSH Launch Mode And Whitelisted Artifact Collection

**Files:**
- Modify: `agent_console/collectors/ssh.py`
- Modify: `tests/agent_console/test_config_ssh.py`

**Interfaces:**
- Consumes from existing SSH collector: `_run_probe`, `_text_to_utf8_b64`, `_ProbeResult`
- Produces:
  - `start_ssh_screen_session(..., full_access: bool = True) -> tuple[dict[str, Any] | None, str | None]`
  - `collect_ssh_artifacts(ssh_target: str, remote_cwd: str, patterns: list[str], exclude_patterns: list[str], max_file_bytes: int = 262144, max_total_bytes: int = 1048576, password: str | None = None, timeout_seconds: int = 15) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None]`

- [ ] **Step 1: Write failing SSH tests**

Add these tests to `ConfigAndSshCollectorTests` in `tests/agent_console/test_config_ssh.py`:

```python
    def test_start_ssh_screen_session_can_start_safe_codex_without_full_access(self):
        payload = {"started": True, "screen_session": "rt-safe", "cwd": "/repo", "command": "codex"}
        with patch(
            "agent_console.collectors.ssh._run_probe",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
        ) as run_probe:
            result, error = start_ssh_screen_session(
                "user@gpu-a",
                cwd="/repo",
                screen_name="rt-safe",
                initial_prompt="hello",
                full_access=False,
            )

        self.assertIsNone(error)
        self.assertEqual(result["screen_session"], "rt-safe")
        probe = run_probe.call_args.args[1]
        self.assertIn('"codex"', probe)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", probe)

    def test_collect_ssh_artifacts_decodes_small_files_and_reports_skips(self):
        from agent_console.collectors.ssh import collect_ssh_artifacts

        payload = {
            "files": [
                {
                    "path": "RESEARCH_BRIEF.md",
                    "size": 11,
                    "content_b64": "SGVsbG8gd29ybGQ=",
                }
            ],
            "skipped": [
                {
                    "path": "checkpoints/model.pt",
                    "size": 9000000,
                    "reason": "excluded",
                }
            ],
            "error": None,
        }
        with patch(
            "agent_console.collectors.ssh._run_probe",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
        ) as run_probe:
            files, skipped, error = collect_ssh_artifacts(
                "user@gpu-a",
                "/repo",
                ["RESEARCH_BRIEF.md"],
                ["checkpoints/**"],
                max_file_bytes=1024,
                max_total_bytes=2048,
                password="secret",
                timeout_seconds=9,
            )

        self.assertIsNone(error)
        self.assertEqual(files[0]["path"], "RESEARCH_BRIEF.md")
        self.assertEqual(files[0]["content"], "Hello world")
        self.assertEqual(skipped[0]["reason"], "excluded")
        args = run_probe.call_args.args
        self.assertEqual(args[0], "user@gpu-a")
        self.assertEqual(args[2], "secret")
        self.assertEqual(args[3], 9)
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
python -m unittest tests.agent_console.test_config_ssh.ConfigAndSshCollectorTests.test_start_ssh_screen_session_can_start_safe_codex_without_full_access tests.agent_console.test_config_ssh.ConfigAndSshCollectorTests.test_collect_ssh_artifacts_decodes_small_files_and_reports_skips -v
```

Expected: FAIL because `full_access` and `collect_ssh_artifacts` do not exist.

- [ ] **Step 3: Modify `start_ssh_screen_session` signature and launch command**

Change the function signature in `agent_console/collectors/ssh.py` to:

```python
def start_ssh_screen_session(
    ssh_target: str,
    cwd: str | None = None,
    screen_name: str | None = None,
    command: str = "codex",
    initial_prompt: str | None = DEFAULT_REMOTE_CODEX_START_PROMPT,
    password: str | None = None,
    timeout_seconds: int = 15,
    full_access: bool = True,
) -> tuple[dict[str, Any] | None, str | None]:
```

Replace the existing command selection inside that function with:

```python
    if command not in {"codex"}:
        return None, "unsupported command"
    remote_command = CODEX_FULL_ACCESS_COMMAND if full_access else command
```

This preserves the existing host route behavior because the default is still `full_access=True`, and it lets Research Terminal pass `full_access=False`.

- [ ] **Step 4: Add remote artifact probe and public collector**

Append this code before `_run_probe` in `agent_console/collectors/ssh.py`:

```python
REMOTE_ARTIFACT_COLLECT_PROBE = r"""
import base64
import fnmatch
import glob
import json
import os

root = os.path.expanduser(__REMOTE_CWD_JSON__)
patterns = __PATTERNS_JSON__
exclude_patterns = __EXCLUDE_PATTERNS_JSON__
max_file_bytes = __MAX_FILE_BYTES_JSON__
max_total_bytes = __MAX_TOTAL_BYTES_JSON__

def rel(path):
    return os.path.relpath(path, root).replace(os.sep, "/")

def excluded(path):
    return any(fnmatch.fnmatch(path, pattern) or path.startswith(pattern.rstrip("/") + "/") for pattern in exclude_patterns)

def main():
    if not os.path.isdir(root):
        print(json.dumps({"files": [], "skipped": [], "error": "remote_cwd does not exist: " + root}))
        return
    files = []
    skipped = []
    seen = set()
    total = 0
    for pattern in patterns:
        for path in sorted(glob.glob(os.path.join(root, pattern), recursive=True)):
            if path in seen or not os.path.isfile(path):
                continue
            seen.add(path)
            relative = rel(path)
            try:
                size = os.path.getsize(path)
            except OSError as exc:
                skipped.append({"path": relative, "size": None, "reason": str(exc)})
                continue
            if excluded(relative):
                skipped.append({"path": relative, "size": size, "reason": "excluded"})
                continue
            if size > max_file_bytes:
                skipped.append({"path": relative, "size": size, "reason": "file_too_large"})
                continue
            if total + size > max_total_bytes:
                skipped.append({"path": relative, "size": size, "reason": "total_limit_exceeded"})
                continue
            try:
                with open(path, "rb") as handle:
                    content = base64.b64encode(handle.read()).decode("ascii")
            except OSError as exc:
                skipped.append({"path": relative, "size": size, "reason": str(exc)})
                continue
            total += size
            files.append({"path": relative, "size": size, "content_b64": content})
    print(json.dumps({"files": files, "skipped": skipped, "error": None}))

main()
"""


def collect_ssh_artifacts(
    ssh_target: str,
    remote_cwd: str,
    patterns: list[str],
    exclude_patterns: list[str],
    max_file_bytes: int = 262144,
    max_total_bytes: int = 1048576,
    password: str | None = None,
    timeout_seconds: int = 15,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None]:
    probe = (
        REMOTE_ARTIFACT_COLLECT_PROBE.replace("__REMOTE_CWD_JSON__", json.dumps(remote_cwd or "~"))
        .replace("__PATTERNS_JSON__", json.dumps(patterns))
        .replace("__EXCLUDE_PATTERNS_JSON__", json.dumps(exclude_patterns))
        .replace("__MAX_FILE_BYTES_JSON__", json.dumps(max(1, max_file_bytes)))
        .replace("__MAX_TOTAL_BYTES_JSON__", json.dumps(max(1, max_total_bytes)))
    )
    try:
        result = _run_probe(ssh_target, probe, password, timeout_seconds)
    except Exception as exc:
        return [], [], str(exc)
    if result.returncode != 0:
        return [], [], (result.stderr or result.stdout or f"ssh exited with code {result.returncode}").strip()
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return [], [], f"invalid artifact JSON: {exc}"
    if not isinstance(payload, dict):
        return [], [], "remote artifact collector returned non-object JSON"
    files: list[dict[str, Any]] = []
    for item in payload.get("files", []):
        if not isinstance(item, dict):
            continue
        path = _optional_text(item.get("path"))
        content_b64 = _optional_text(item.get("content_b64"))
        if not path or content_b64 is None:
            continue
        try:
            content = base64.b64decode(content_b64).decode("utf-8", errors="replace")
        except Exception:
            continue
        files.append({"path": path, "size": _optional_int(item.get("size")), "content": content})
    skipped = [item for item in payload.get("skipped", []) if isinstance(item, dict)]
    return files, skipped, _text(payload.get("error"), None)
```

- [ ] **Step 5: Run SSH collector tests**

Run:

```bash
python -m unittest tests.agent_console.test_config_ssh -v
```

Expected: PASS.

- [ ] **Step 6: Commit Task 3**

Run:

```bash
git add agent_console/collectors/ssh.py tests/agent_console/test_config_ssh.py
git commit -m "feat: add safe research ssh collection"
```

---

### Task 4: Research Terminal Backend API

**Files:**
- Modify: `agent_console/server.py`
- Modify: `agent_console/research.py`
- Modify: `tests/agent_console/test_server.py`
- Modify: `tests/agent_console/test_research.py`

**Interfaces:**
- Consumes from Tasks 1-3: research model, planning, conversation helpers, `start_ssh_screen_session(full_access=...)`, `collect_ssh_artifacts`
- Produces FastAPI routes:
  - `GET /api/research/servers`
  - `POST /api/research/servers`
  - `DELETE /api/research/servers/{server_id}`
  - `POST /api/research/servers/import-host`
  - `GET /api/research/runs`
  - `POST /api/research/runs`
  - `GET /api/research/runs/{run_id}`
  - `POST /api/research/runs/{run_id}/chat`
  - `POST /api/research/runs/{run_id}/plan`
  - `POST /api/research/runs/{run_id}/dispatch`
  - `POST /api/research/runs/{run_id}/shards/{shard_id}/dispatch`
  - `GET /api/research/runs/{run_id}/snapshot`
  - `POST /api/research/runs/{run_id}/shards/{shard_id}/collect`
  - `POST /api/research/runs/{run_id}/summarize`

- [ ] **Step 1: Add API tests for servers, runs, chat, and plan**

Add these tests to `AgentConsoleServerTests` in `tests/agent_console/test_server.py`:

```python
    def test_research_servers_crud_does_not_return_password(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            servers_path = Path(tmp) / "servers.json"
            app = server.create_app()
            app.state.agent_console.research_servers_path = servers_path
            client = TestClient(app)

            created = client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "password": "secret",
                    "remote_cwd": "/repo",
                    "tags": ["idea"],
                },
            )
            listed = client.get("/api/research/servers")
            deleted = client.delete("/api/research/servers/gpu-a")

        self.assertEqual(created.status_code, 200)
        self.assertTrue(created.json()["server"]["has_password"])
        self.assertNotIn("password", created.json()["server"])
        self.assertEqual(listed.json()["servers"][0]["id"], "gpu-a")
        self.assertEqual(deleted.json()["servers"], [])

    def test_research_import_host_copies_host_without_linking_to_hosts_config(self):
        from agent_console import server

        hosts = [
            HostConfig(
                id="gpu-a",
                label="GPU A",
                type="ssh",
                ssh="alice@gpu-a",
                password="secret",
                root="/repo",
            )
        ]
        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            with patch.object(server, "load_hosts", return_value=hosts) as load:
                response = TestClient(app).post(
                    "/api/research/servers/import-host",
                    json={"host_id": "gpu-a", "tags": ["experiment"], "remote_cwd": "/aris"},
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["server"]["imported_from_host_id"], "gpu-a")
        self.assertEqual(response.json()["server"]["remote_cwd"], "/aris")
        load.assert_called_once_with()

    def test_research_run_chat_generates_plan_preview(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo", "tags": ["idea", "experiment"]},
            )
            run_response = client.post(
                "/api/research/runs",
                json={"id": "rt-test", "title": "Test", "objective": "Explore an ARIS idea", "permission_profile": "auto_safe_tasks"},
            )
            chat_response = client.post("/api/research/runs/rt-test/chat", json={"text": "Please plan three ARIS shards."})

        self.assertEqual(run_response.status_code, 200)
        self.assertEqual(chat_response.status_code, 200)
        self.assertEqual(chat_response.json()["messages"][-1]["role"], "assistant")
        self.assertEqual(len(chat_response.json()["preview"]["shards"]), 3)

    def test_research_plan_endpoint_persists_planned_shards(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo", "tags": ["idea", "experiment"]},
            )
            client.post(
                "/api/research/runs",
                json={"id": "rt-test", "title": "Test", "objective": "Explore an ARIS idea"},
            )

            response = client.post("/api/research/runs/rt-test/plan")
            detail = client.get("/api/research/runs/rt-test")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(detail.json()["run"]["status"], "planned")
        self.assertEqual(len(detail.json()["shards"]), 3)
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_servers_crud_does_not_return_password tests.agent_console.test_server.AgentConsoleServerTests.test_research_import_host_copies_host_without_linking_to_hosts_config tests.agent_console.test_server.AgentConsoleServerTests.test_research_run_chat_generates_plan_preview tests.agent_console.test_server.AgentConsoleServerTests.test_research_plan_endpoint_persists_planned_shards -v
```

Expected: FAIL with 404 responses for `/api/research/...`.

- [ ] **Step 3: Extend `SnapshotState` with beta paths**

In `agent_console/server.py`, add this import:

```python
from dataclasses import replace
```

Add research imports near the other local imports:

```python
from agent_console.research import (
    ResearchRun,
    ResearchShard,
    append_research_message,
    build_research_plan_preview,
    delete_research_server,
    import_research_server_from_host,
    load_research_messages,
    load_research_runs,
    load_research_servers,
    load_research_shards,
    research_run_from_payload,
    research_server_from_payload,
    save_research_run,
    save_research_server,
    save_research_shards,
)
```

Add these attributes to `SnapshotState.__init__`:

```python
        self.research_servers_path: Path | None = None
        self.research_state_path: Path | None = None
        self.research_runs_dir: Path | None = None
```

Add helper functions near `_state`:

```python
def _research_servers_path(app: FastAPI) -> Path | None:
    return _state(app).research_servers_path


def _research_state_path(app: FastAPI) -> Path | None:
    return _state(app).research_state_path


def _research_runs_dir(app: FastAPI) -> Path | None:
    return _state(app).research_runs_dir
```

- [ ] **Step 4: Add server, run, chat, and plan routes**

Inside `create_app()`, before the existing `@app.get("/api/search")` route, add:

```python
    @app.get("/api/research/servers")
    def api_research_servers() -> dict:
        return {"servers": [row.to_public_dict() for row in load_research_servers(_research_servers_path(app))]}

    @app.post("/api/research/servers")
    def api_save_research_server(payload: dict[str, Any] = Body(...)) -> dict:
        existing = _research_server_by_id(app, str(payload.get("id", "")))
        try:
            research_server = research_server_from_payload(payload, existing=existing)
            servers = save_research_server(research_server, _research_servers_path(app))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"server": research_server.to_public_dict(), "servers": [row.to_public_dict() for row in servers]}

    @app.delete("/api/research/servers/{server_id}")
    def api_delete_research_server(server_id: str) -> dict:
        servers = delete_research_server(server_id, _research_servers_path(app))
        return {"servers": [row.to_public_dict() for row in servers]}

    @app.post("/api/research/servers/import-host")
    def api_import_research_server(payload: dict[str, Any] = Body(...)) -> dict:
        host_id = _payload_text(payload, "host_id")
        host = _host_config_by_id(host_id)
        if host is None:
            raise HTTPException(status_code=404, detail="host not found")
        try:
            research_server = import_research_server_from_host(host, payload)
            servers = save_research_server(research_server, _research_servers_path(app))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"server": research_server.to_public_dict(), "servers": [row.to_public_dict() for row in servers]}

    @app.get("/api/research/runs")
    def api_research_runs() -> dict:
        return {"runs": [run.to_dict() for run in load_research_runs(_research_state_path(app))]}

    @app.post("/api/research/runs")
    def api_create_research_run(payload: dict[str, Any] = Body(...)) -> dict:
        try:
            run = research_run_from_payload(payload)
            saved = save_research_run(run, _research_state_path(app))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"run": saved.to_dict(), "messages": load_research_messages(saved.id, _research_runs_dir(app)), "shards": []}

    @app.get("/api/research/runs/{run_id}")
    def api_research_run_detail(run_id: str) -> dict:
        run = _research_run_or_404(app, run_id)
        return {
            "run": run.to_dict(),
            "messages": load_research_messages(run.id, _research_runs_dir(app)),
            "shards": [shard.to_dict() for shard in load_research_shards(run.id, _research_state_path(app))],
        }

    @app.post("/api/research/runs/{run_id}/chat")
    def api_research_chat(run_id: str, payload: dict[str, Any] = Body(...)) -> dict:
        run = _research_run_or_404(app, run_id)
        text = _screen_input_text(payload)
        append_research_message(run.id, "user", text, _research_runs_dir(app))
        preview = build_research_plan_preview(run, load_research_servers(_research_servers_path(app)), _aris_inventory())
        append_research_message(
            run.id,
            "assistant",
            f"Drafted {len(preview['shards'])} Research Terminal shards. Review the plan preview before dispatch.",
            _research_runs_dir(app),
        )
        return {"run": run.to_dict(), "messages": load_research_messages(run.id, _research_runs_dir(app)), "preview": preview}

    @app.post("/api/research/runs/{run_id}/plan")
    def api_research_plan(run_id: str) -> dict:
        run = _research_run_or_404(app, run_id)
        preview = build_research_plan_preview(run, load_research_servers(_research_servers_path(app)), _aris_inventory())
        shards = [ResearchShard.from_dict(row) for row in preview["shards"]]
        saved_shards = save_research_shards(run.id, shards, _research_state_path(app))
        saved_run = save_research_run(replace(run, status="planned"), _research_state_path(app))
        return {"run": saved_run.to_dict(), "preview": preview, "shards": [shard.to_dict() for shard in saved_shards]}
```

Add helper functions near `_host_config_by_id`:

```python
def _research_server_by_id(app: FastAPI, server_id: str):
    for server in load_research_servers(_research_servers_path(app)):
        if server.id == server_id:
            return server
    return None


def _research_run_or_404(app: FastAPI, run_id: str) -> ResearchRun:
    for run in load_research_runs(_research_state_path(app)):
        if run.id == run_id:
            return run
    raise HTTPException(status_code=404, detail="research run not found")


def _aris_inventory(root: Path | None = None) -> list[str]:
    base = root or Path.cwd()
    candidates = [
        "RESEARCH_BRIEF.md",
        "idea-stage/IDEA_REPORT.md",
        "idea-stage/IDEA_CANDIDATES.md",
        "refine-logs/FINAL_PROPOSAL.md",
        "refine-logs/EXPERIMENT_PLAN.md",
        "refine-logs/EXPERIMENT_TRACKER.md",
        "refine-logs/EXPERIMENT_RESULTS.md",
        "EXPERIMENT_LOG.md",
        "NARRATIVE_REPORT.md",
        "review-stage/AUTO_REVIEW.md",
        "research-wiki/query_pack.md",
    ]
    found = [path for path in candidates if (base / path).exists()]
    aris_dir = base / ".aris" / "runs"
    if aris_dir.exists():
        found.extend(str(path.relative_to(base)).replace("\\", "/") for path in aris_dir.glob("*.json"))
    return sorted(found)
```

- [ ] **Step 5: Run backend API tests**

Run:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_servers_crud_does_not_return_password tests.agent_console.test_server.AgentConsoleServerTests.test_research_import_host_copies_host_without_linking_to_hosts_config tests.agent_console.test_server.AgentConsoleServerTests.test_research_run_chat_generates_plan_preview tests.agent_console.test_server.AgentConsoleServerTests.test_research_plan_endpoint_persists_planned_shards -v
```

Expected: PASS.

- [ ] **Step 6: Commit Task 4**

Run:

```bash
git add agent_console/server.py agent_console/research.py tests/agent_console/test_server.py tests/agent_console/test_research.py
git commit -m "feat: add research terminal api"
```

---

### Task 5: Dispatch, Snapshot, Artifact Collection, And Summary

**Files:**
- Modify: `agent_console/research.py`
- Modify: `agent_console/server.py`
- Modify: `tests/agent_console/test_research.py`
- Modify: `tests/agent_console/test_server.py`

**Interfaces:**
- Consumes from Tasks 1-4: persisted planned shards, permission decisions, `research_server_to_host_config`, SSH helpers
- Produces:
  - `research_screen_name(run_id: str, shard_id: str) -> str`
  - `active_shard_count(server_id: str, shards: list[ResearchShard]) -> int`
  - `write_collected_artifacts(run_id: str, shard_id: str, files: list[dict[str, Any]], skipped: list[dict[str, Any]], runs_dir: Path | None = None) -> dict[str, Any]`
  - `generate_research_summary(run: ResearchRun, shards: list[ResearchShard], runs_dir: Path | None = None) -> str`
  - Dispatch, snapshot, collect, summarize routes listed in Task 4.

- [ ] **Step 1: Add unit tests for local artifact writing and summary**

Append these tests to `ResearchModelPersistenceTests`:

```python
    def test_write_collected_artifacts_preserves_relative_paths_and_manifest(self):
        from agent_console.research import write_collected_artifacts

        with tempfile.TemporaryDirectory() as tmp:
            result = write_collected_artifacts(
                "rt-test",
                "shard-idea",
                [{"path": "idea-stage/IDEA_REPORT.md", "size": 5, "content": "hello"}],
                [{"path": "checkpoints/model.pt", "size": 10, "reason": "excluded"}],
                Path(tmp),
            )
            artifact = Path(tmp) / "rt-test" / "shards" / "shard-idea" / "artifacts" / "idea-stage" / "IDEA_REPORT.md"
            manifest = Path(tmp) / "rt-test" / "shards" / "shard-idea" / "artifact-manifest.json"

            manifest_data = json.loads(manifest.read_text(encoding="utf-8"))

        self.assertTrue(artifact.exists())
        self.assertEqual(artifact.read_text(encoding="utf-8"), "hello")
        self.assertEqual(result["collected_count"], 1)
        self.assertEqual(manifest_data["skipped"][0]["reason"], "excluded")

    def test_generate_research_summary_lists_shards_and_artifacts(self):
        from agent_console.research import generate_research_summary

        run = ResearchRun(id="rt-test", title="Test", objective="Explore")
        shards = [
            ResearchShard(
                id="shard-idea",
                run_id="rt-test",
                title="Idea",
                phase="idea_discovery",
                status="collected",
                server_id="gpu-a",
                artifact_status="collected",
                expected_artifacts=["idea-stage/IDEA_REPORT.md"],
            )
        ]
        with tempfile.TemporaryDirectory() as tmp:
            summary = generate_research_summary(run, shards, Path(tmp))
            path = Path(tmp) / "rt-test" / "summary" / "RESEARCH_RUN_SUMMARY.md"

        self.assertIn("# Research Run Summary: Test", summary)
        self.assertIn("shard-idea", summary)
        self.assertTrue(path.exists())
```

- [ ] **Step 2: Add API tests for dispatch, snapshot, collect, summarize**

Add these tests to `AgentConsoleServerTests`:

```python
    def test_research_dispatch_starts_safe_screen_and_records_session(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo", "tags": ["idea", "experiment"]},
            )
            client.post(
                "/api/research/runs",
                json={"id": "rt-test", "title": "Test", "objective": "Explore", "permission_profile": "full_auto_within_budget"},
            )
            client.post("/api/research/runs/rt-test/plan")
            started = {"started": True, "screen_session": "rt-rt-test-shard-idea", "cwd": "/repo", "command": "codex"}
            with patch.object(server, "start_ssh_screen_session", return_value=(started, None)) as start:
                response = client.post("/api/research/runs/rt-test/shards/shard-idea/dispatch", json={"approved": True})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["shard"]["status"], "running")
        start.assert_called_once()
        self.assertFalse(start.call_args.kwargs["full_access"])
        self.assertIn("Use ARIS", start.call_args.kwargs["initial_prompt"])

    def test_research_dispatch_queues_when_server_concurrency_is_full(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo", "tags": ["idea", "experiment"], "max_concurrent_shards": 1},
            )
            client.post(
                "/api/research/runs",
                json={"id": "rt-test", "title": "Test", "objective": "Explore", "permission_profile": "full_auto_within_budget"},
            )
            client.post("/api/research/runs/rt-test/plan")
            started = {"started": True, "screen_session": "rt-rt-test-shard-idea", "cwd": "/repo", "command": "codex"}
            with patch.object(server, "start_ssh_screen_session", return_value=(started, None)):
                client.post("/api/research/runs/rt-test/shards/shard-idea/dispatch", json={"approved": True})
                response = client.post("/api/research/runs/rt-test/shards/shard-refine/dispatch", json={"approved": True})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["shard"]["status"], "queued")

    def test_research_snapshot_uses_transient_host_config(self):
        from agent_console import server

        snapshot = HostSnapshot(host_id="research-gpu-a", host_label="GPU A", collected_at_ms=123)
        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "password": "secret", "remote_cwd": "/repo"},
            )
            client.post("/api/research/runs", json={"id": "rt-test", "title": "Test", "objective": "Explore"})
            with patch.object(server, "collect_ssh_snapshot", return_value=snapshot) as collect:
                response = client.get("/api/research/runs/rt-test/snapshot")

        self.assertEqual(response.status_code, 200)
        collect.assert_called_once_with("research-gpu-a", "GPU A", "alice@gpu-a", password="secret", timeout_seconds=15)

    def test_research_collect_writes_artifacts_and_updates_status(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={"id": "gpu-a", "label": "GPU A", "ssh": "alice@gpu-a", "remote_cwd": "/repo", "tags": ["idea", "experiment"]},
            )
            client.post("/api/research/runs", json={"id": "rt-test", "title": "Test", "objective": "Explore"})
            client.post("/api/research/runs/rt-test/plan")
            with patch.object(server, "collect_ssh_artifacts", return_value=([{"path": "RESEARCH_BRIEF.md", "size": 5, "content": "hello"}], [], None)):
                response = client.post("/api/research/runs/rt-test/shards/shard-idea/collect")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["shard"]["artifact_status"], "collected")
        self.assertTrue((Path(tmp) / "runs" / "rt-test" / "shards" / "shard-idea" / "artifacts" / "RESEARCH_BRIEF.md").exists())

    def test_research_summarize_creates_summary_file(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-test", "title": "Test", "objective": "Explore"})
            response = client.post("/api/research/runs/rt-test/summarize")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Research Run Summary", response.json()["summary"])
```

- [ ] **Step 3: Run tests to verify they fail**

Run:

```bash
python -m unittest tests.agent_console.test_research tests.agent_console.test_server.AgentConsoleServerTests.test_research_dispatch_starts_safe_screen_and_records_session tests.agent_console.test_server.AgentConsoleServerTests.test_research_dispatch_queues_when_server_concurrency_is_full tests.agent_console.test_server.AgentConsoleServerTests.test_research_snapshot_uses_transient_host_config tests.agent_console.test_server.AgentConsoleServerTests.test_research_collect_writes_artifacts_and_updates_status tests.agent_console.test_server.AgentConsoleServerTests.test_research_summarize_creates_summary_file -v
```

Expected: FAIL because dispatch, collect, and summarize helpers/routes are absent.

- [ ] **Step 4: Add artifact and summary helpers**

Append this code to `agent_console/research.py`:

```python
DEFAULT_EXCLUDE_PATTERNS = [
    "data/**",
    "datasets/**",
    "checkpoints/**",
    "*.pt",
    "*.pth",
    "*.ckpt",
    "*.safetensors",
    "wandb/**",
    ".git/**",
    ".aris/traces/**",
]


def research_screen_name(run_id: str, shard_id: str) -> str:
    return slugify(f"rt-{run_id}-{shard_id}", "rt-screen")


def active_shard_count(server_id: str, shards: list[ResearchShard]) -> int:
    return sum(1 for shard in shards if shard.server_id == server_id and shard.status in ACTIVE_SHARD_STATUSES)


def write_collected_artifacts(
    run_id: str,
    shard_id: str,
    files: list[dict[str, Any]],
    skipped: list[dict[str, Any]],
    runs_dir: Path | None = None,
) -> dict[str, Any]:
    root = (runs_dir or RUNS_DIR) / slugify(run_id, "run") / "shards" / slugify(shard_id, "shard")
    artifacts_dir = root / "artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    manifest_files: list[dict[str, Any]] = []
    for item in files:
        relative = _safe_relative_artifact_path(_required_text(item.get("path"), "artifact.path"))
        target = artifacts_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_text(item.get("content"), ""), encoding="utf-8")
        manifest_files.append({"path": relative.as_posix(), "size": item.get("size")})
    manifest = {
        "collected_at": now_iso(),
        "files": manifest_files,
        "skipped": skipped,
        "collected_count": len(manifest_files),
        "skipped_count": len(skipped),
    }
    (root / "artifact-manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return manifest


def generate_research_summary(run: ResearchRun, shards: list[ResearchShard], runs_dir: Path | None = None) -> str:
    lines = [
        f"# Research Run Summary: {run.title}",
        "",
        f"- Run id: {run.id}",
        f"- Status: {run.status}",
        f"- Objective: {run.objective}",
        "",
        "## Shards",
        "",
    ]
    if not shards:
        lines.append("- No shards have been planned.")
    for shard in shards:
        lines.extend(
            [
                f"- {shard.id}: {shard.title}",
                f"  - Phase: {shard.phase}",
                f"  - Status: {shard.status}",
                f"  - Server: {shard.server_id or 'unassigned'}",
                f"  - Artifacts: {shard.artifact_status}",
            ]
        )
        if shard.expected_artifacts:
            lines.append("  - Expected: " + ", ".join(shard.expected_artifacts))
        if shard.last_error:
            lines.append(f"  - Last error: {shard.last_error}")
    lines.extend(
        [
            "",
            "## Scientific Verdict",
            "",
            "This summary is operational. Final claims must come from ARIS review, result-to-claim, or deterministic verification gates.",
            "",
        ]
    )
    summary = "\n".join(lines)
    target = (runs_dir or RUNS_DIR) / slugify(run.id, "run") / "summary" / "RESEARCH_RUN_SUMMARY.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(summary, encoding="utf-8")
    return summary


def _safe_relative_artifact_path(value: str) -> Path:
    path = Path(value.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("artifact path must be relative and stay inside artifact root")
    return path
```

- [ ] **Step 5: Add dispatch, snapshot, collect, and summarize routes**

Add this import in `agent_console/server.py` from `agent_console.collectors.ssh`:

```python
    collect_ssh_artifacts,
```

Add these research imports:

```python
    DEFAULT_ARTIFACT_PATTERNS,
    DEFAULT_EXCLUDE_PATTERNS,
    active_shard_count,
    effective_permission,
    generate_research_summary,
    render_shard_prompt,
    research_screen_name,
    research_server_to_host_config,
    write_collected_artifacts,
```

Inside `create_app()`, after `api_research_plan`, add:

```python
    @app.post("/api/research/runs/{run_id}/dispatch")
    def api_research_dispatch(run_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        run = _research_run_or_404(app, run_id)
        shards = load_research_shards(run.id, _research_state_path(app))
        results = [_dispatch_research_shard(app, run, shard.id, payload) for shard in shards]
        saved_run = save_research_run(replace(run, status="running"), _research_state_path(app))
        return {"run": saved_run.to_dict(), "results": results, "shards": [shard.to_dict() for shard in load_research_shards(run.id, _research_state_path(app))]}

    @app.post("/api/research/runs/{run_id}/shards/{shard_id}/dispatch")
    def api_research_shard_dispatch(run_id: str, shard_id: str, payload: dict[str, Any] = Body(default={})) -> dict:
        run = _research_run_or_404(app, run_id)
        result = _dispatch_research_shard(app, run, shard_id, payload)
        return result

    @app.get("/api/research/runs/{run_id}/snapshot")
    def api_research_snapshot(run_id: str) -> dict:
        run = _research_run_or_404(app, run_id)
        snapshots = []
        for research_server in load_research_servers(_research_servers_path(app)):
            if not research_server.enabled:
                continue
            host = research_server_to_host_config(research_server)
            snapshots.append(
                collect_ssh_snapshot(
                    host.id,
                    host.label,
                    host.ssh,
                    password=host.password,
                    timeout_seconds=host.command_timeout_seconds,
                ).to_dict()
            )
        return {"run": run.to_dict(), "hosts": snapshots, "shards": [shard.to_dict() for shard in load_research_shards(run.id, _research_state_path(app))]}

    @app.post("/api/research/runs/{run_id}/shards/{shard_id}/collect")
    def api_research_collect(run_id: str, shard_id: str) -> dict:
        run = _research_run_or_404(app, run_id)
        shards = load_research_shards(run.id, _research_state_path(app))
        shard = _research_shard_or_404(shards, shard_id)
        research_server = _research_server_by_id(app, shard.server_id or "")
        if research_server is None:
            raise HTTPException(status_code=409, detail="research shard has no available server")
        files, skipped, error = collect_ssh_artifacts(
            research_server.ssh,
            shard.remote_cwd or research_server.remote_cwd,
            DEFAULT_ARTIFACT_PATTERNS,
            DEFAULT_EXCLUDE_PATTERNS,
            password=research_server.password,
            timeout_seconds=research_server.command_timeout_seconds,
        )
        manifest = write_collected_artifacts(run.id, shard.id, files, skipped, _research_runs_dir(app))
        status = "collected" if files and not error else "partial" if files else "failed"
        updated = replace(shard, artifact_status=status, status="collected" if status == "collected" else shard.status, last_error=error)
        _replace_research_shard(run.id, shards, updated, app)
        return {"run": run.to_dict(), "shard": updated.to_dict(), "manifest": manifest, "error": error}

    @app.post("/api/research/runs/{run_id}/summarize")
    def api_research_summarize(run_id: str) -> dict:
        run = _research_run_or_404(app, run_id)
        shards = load_research_shards(run.id, _research_state_path(app))
        summary = generate_research_summary(run, shards, _research_runs_dir(app))
        saved_run = save_research_run(replace(run, status="summarized"), _research_state_path(app))
        return {"run": saved_run.to_dict(), "summary": summary}
```

Add these helpers near `_research_run_or_404`:

```python
def _research_shard_or_404(shards: list[ResearchShard], shard_id: str) -> ResearchShard:
    for shard in shards:
        if shard.id == shard_id:
            return shard
    raise HTTPException(status_code=404, detail="research shard not found")


def _replace_research_shard(run_id: str, shards: list[ResearchShard], updated: ResearchShard, app: FastAPI) -> list[ResearchShard]:
    next_shards = [updated if shard.id == updated.id else shard for shard in shards]
    return save_research_shards(run_id, next_shards, _research_state_path(app))


def _dispatch_research_shard(app: FastAPI, run: ResearchRun, shard_id: str, payload: dict[str, Any]) -> dict:
    shards = load_research_shards(run.id, _research_state_path(app))
    shard = _research_shard_or_404(shards, shard_id)
    research_server = _research_server_by_id(app, shard.server_id or "")
    if research_server is None or not research_server.enabled:
        updated = replace(shard, status="queued", last_error="research server is unavailable")
        _replace_research_shard(run.id, shards, updated, app)
        return {"shard": updated.to_dict(), "queued": True}
    launch_full_access = research_server.codex_command == "codex --dangerously-bypass-approvals-and-sandbox"
    decision = effective_permission(
        run.permission_profile,
        research_server.permission_ceiling,
        shard.risk,
        research_server,
        launch_full_access=launch_full_access,
    )
    approved = bool(payload.get("approved"))
    if decision.requires_approval and not approved:
        raise HTTPException(status_code=403, detail="research shard requires approval before dispatch")
    if not decision.allowed_to_dispatch:
        raise HTTPException(status_code=403, detail="research shard is blocked by permission policy")
    if active_shard_count(research_server.id, shards) >= research_server.max_concurrent_shards:
        updated = replace(shard, status="queued", last_error=None)
        _replace_research_shard(run.id, shards, updated, app)
        return {"shard": updated.to_dict(), "queued": True}
    prompt = shard.prompt or render_shard_prompt(run, shard)
    screen_name = research_screen_name(run.id, shard.id)
    result, error = start_ssh_screen_session(
        research_server.ssh,
        cwd=shard.remote_cwd or research_server.remote_cwd,
        screen_name=screen_name,
        command="codex",
        initial_prompt=prompt,
        password=research_server.password,
        timeout_seconds=research_server.command_timeout_seconds,
        full_access=launch_full_access,
    )
    if error:
        updated = replace(shard, status="failed", last_error=error)
        _replace_research_shard(run.id, shards, updated, app)
        raise HTTPException(status_code=502, detail=error)
    updated = replace(
        shard,
        status="running",
        screen_session=str(result.get("screen_session") or screen_name),
        remote_cwd=str(result.get("cwd") or shard.remote_cwd or research_server.remote_cwd),
        prompt=prompt,
        last_error=None,
    )
    _replace_research_shard(run.id, shards, updated, app)
    return {"shard": updated.to_dict(), "screen": result, "queued": False}
```

- [ ] **Step 6: Run dispatch and artifact tests**

Run:

```bash
python -m unittest tests.agent_console.test_research tests.agent_console.test_server.AgentConsoleServerTests.test_research_dispatch_starts_safe_screen_and_records_session tests.agent_console.test_server.AgentConsoleServerTests.test_research_dispatch_queues_when_server_concurrency_is_full tests.agent_console.test_server.AgentConsoleServerTests.test_research_snapshot_uses_transient_host_config tests.agent_console.test_server.AgentConsoleServerTests.test_research_collect_writes_artifacts_and_updates_status tests.agent_console.test_server.AgentConsoleServerTests.test_research_summarize_creates_summary_file -v
```

Expected: PASS.

- [ ] **Step 7: Commit Task 5**

Run:

```bash
git add agent_console/research.py agent_console/server.py tests/agent_console/test_research.py tests/agent_console/test_server.py
git commit -m "feat: dispatch research terminal shards"
```

---

### Task 6: Static Research Terminal Beta UI

**Files:**
- Modify: `agent_console/static/index.html`
- Modify: `tests/agent_console/test_static_ui.py`
- Modify: `tests/agent_console/test_server.py`

**Interfaces:**
- Consumes from Task 4 and Task 5: `/api/research/...` JSON endpoints
- Produces visible beta UI markers:
  - `id="research-tab"`
  - `id="research-terminal"`
  - `id="research-server-list"`
  - `id="research-run-chat"`
  - `id="research-plan-preview"`
  - `id="research-shard-table"`
  - JS functions `loadResearchState`, `renderResearchTerminal`, `saveResearchServer`, `createResearchRun`, `sendResearchChat`, `planResearchRun`, `dispatchResearchShard`, `collectResearchShard`, `summarizeResearchRun`

- [ ] **Step 1: Write failing static UI tests**

Add this test to `StaticUiTests` in `tests/agent_console/test_static_ui.py`:

```python
    def test_research_terminal_beta_entry_and_controls_exist(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-tab"', html)
        self.assertIn("Research Terminal Beta", html)
        self.assertIn('id="research-terminal"', html)
        self.assertIn('id="research-server-list"', html)
        self.assertIn('id="research-run-chat"', html)
        self.assertIn('id="research-plan-preview"', html)
        self.assertIn('id="research-shard-table"', html)
        self.assertIn("function loadResearchState", html)
        self.assertIn("function parseResearchJsonResponse", html)
        self.assertIn("function renderResearchTerminal", html)
        self.assertIn("function saveResearchServer", html)
        self.assertIn("function createResearchRun", html)
        self.assertIn("function sendResearchChat", html)
        self.assertIn("function planResearchRun", html)
        self.assertIn("function dispatchResearchShard", html)
        self.assertIn("function collectResearchShard", html)
        self.assertIn("function summarizeResearchRun", html)
        self.assertIn('"/api/research/servers"', html)
        self.assertIn('"/api/research/runs"', html)
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
python -m unittest tests.agent_console.test_static_ui.StaticUiTests.test_research_terminal_beta_entry_and_controls_exist -v
```

Expected: FAIL because beta UI markers are absent.

- [ ] **Step 3: Add beta state and DOM references**

In `agent_console/static/index.html`, add state fields inside the existing `state` object:

```javascript
      researchMode: false,
      researchServers: [],
      researchRuns: [],
      researchActiveRunId: "",
      researchActiveRun: null,
      researchMessages: [],
      researchShards: [],
      researchPreview: null,
      researchStatus: "",
      researchServerForm: {
        id: "",
        label: "",
        ssh: "",
        password: "",
        remote_cwd: "~",
        tags: "",
        permission_ceiling: "auto_safe_tasks",
        max_concurrent_shards: 1,
        enabled: true
      },
```

Add DOM references to `els`:

```javascript
      researchTab: document.getElementById("research-tab"),
      researchTerminal: document.getElementById("research-terminal"),
      researchServerList: document.getElementById("research-server-list"),
      researchRunChat: document.getElementById("research-run-chat"),
      researchPlanPreview: document.getElementById("research-plan-preview"),
      researchShardTable: document.getElementById("research-shard-table"),
      researchStatus: document.getElementById("research-status"),
```

- [ ] **Step 4: Add beta entry HTML**

Add a compact navigation button near the existing top controls:

```html
        <button class="button" id="research-tab" type="button">Research Terminal Beta</button>
```

Add this beta view near the main content containers, outside `id="session-page"`:

```html
    <section id="research-terminal" class="panel" hidden>
      <div class="panel-head">
        <div>
          <h2>Research Terminal Beta</h2>
          <p class="muted">ARIS-style multi-server research orchestration.</p>
        </div>
        <button class="button compact" type="button" data-research-back>Dashboard</button>
      </div>
      <div class="research-grid">
        <section class="research-pane">
          <h3>Research Servers</h3>
          <div id="research-server-list" class="stack"></div>
          <div class="form-grid">
            <input class="field" id="research-server-id" placeholder="server id">
            <input class="field" id="research-server-label" placeholder="label">
            <input class="field" id="research-server-ssh" placeholder="user@host:22">
            <input class="field" id="research-server-password" type="password" placeholder="password saved locally">
            <input class="field" id="research-server-cwd" placeholder="remote cwd" value="~">
            <input class="field" id="research-server-tags" placeholder="tags: idea,experiment,4090">
            <select class="field" id="research-server-permission">
              <option value="plan_only">plan_only</option>
              <option value="ask_before_dispatch">ask_before_dispatch</option>
              <option value="auto_safe_tasks" selected>auto_safe_tasks</option>
              <option value="manual_follow_up">manual_follow_up</option>
              <option value="full_auto_within_budget">full_auto_within_budget</option>
            </select>
            <input class="field" id="research-server-concurrency" type="number" min="1" value="1">
          </div>
          <button class="button" type="button" data-research-save-server>Save Research Server</button>
        </section>
        <section class="research-pane">
          <h3>Run Chat</h3>
          <div class="form-grid">
            <input class="field" id="research-run-id" placeholder="run id">
            <input class="field" id="research-run-title" placeholder="run title">
            <select class="field" id="research-run-permission">
              <option value="plan_only">plan_only</option>
              <option value="ask_before_dispatch" selected>ask_before_dispatch</option>
              <option value="auto_safe_tasks">auto_safe_tasks</option>
              <option value="manual_follow_up">manual_follow_up</option>
              <option value="full_auto_within_budget">full_auto_within_budget</option>
            </select>
          </div>
          <textarea class="field" id="research-run-objective" placeholder="Describe the ARIS research objective"></textarea>
          <div class="button-row">
            <button class="button" type="button" data-research-create-run>Create Run</button>
            <button class="button" type="button" data-research-plan-run>Plan</button>
            <button class="button" type="button" data-research-summarize>Summarize</button>
          </div>
          <div id="research-run-chat" class="chat-transcript"></div>
          <textarea class="field" id="research-chat-input" placeholder="Ask the orchestrator to update the plan"></textarea>
          <button class="button" type="button" data-research-send-chat>Send</button>
        </section>
      </div>
      <section class="research-pane">
        <h3>Plan Preview</h3>
        <div id="research-plan-preview"></div>
      </section>
      <section class="research-pane">
        <h3>Shards</h3>
        <div id="research-shard-table"></div>
      </section>
      <div id="research-status" class="screen-status"></div>
    </section>
```

- [ ] **Step 5: Add minimal CSS with stable dense layout**

Add this CSS near existing panel styles:

```css
    .research-grid {
      display: grid;
      grid-template-columns: minmax(280px, 0.9fr) minmax(360px, 1.1fr);
      gap: 16px;
      align-items: start;
    }
    .research-pane {
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 14px;
      background: var(--panel);
      min-width: 0;
    }
    .research-pane h3 {
      margin: 0 0 10px;
      font-size: 15px;
    }
    .research-card {
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 10px;
      margin-bottom: 8px;
    }
    .research-table {
      width: 100%;
      border-collapse: collapse;
      table-layout: fixed;
      font-size: 13px;
    }
    .research-table th,
    .research-table td {
      border-bottom: 1px solid var(--border);
      padding: 8px;
      text-align: left;
      vertical-align: top;
      overflow-wrap: anywhere;
    }
    @media (max-width: 900px) {
      .research-grid {
        grid-template-columns: 1fr;
      }
    }
```

- [ ] **Step 6: Add JS API calls and renderers**

Add these functions before the main event listeners:

```javascript
    async function parseResearchJsonResponse(response) {
      if (!response.ok) {
        const detail = await response.json().catch(() => ({}));
        throw new Error(detail.detail || `Research request failed with HTTP ${response.status}`);
      }
      return response.json();
    }

    async function loadResearchState() {
      const [serversResponse, runsResponse] = await Promise.all([
        fetch(apiUrl(false, "/api/research/servers")),
        fetch(apiUrl(false, "/api/research/runs"))
      ]);
      const serversData = await parseResearchJsonResponse(serversResponse);
      const runsData = await parseResearchJsonResponse(runsResponse);
      state.researchServers = Array.isArray(serversData.servers) ? serversData.servers : [];
      state.researchRuns = Array.isArray(runsData.runs) ? runsData.runs : [];
      renderResearchTerminal();
    }

    function renderResearchTerminal() {
      if (!els.researchTerminal) return;
      els.researchTerminal.hidden = !state.researchMode;
      els.controls.hidden = state.researchMode;
      els.sessionPage.hidden = true;
      renderResearchServers();
      renderResearchRunChat();
      renderResearchPlanPreview();
      renderResearchShards();
      if (els.researchStatus) els.researchStatus.textContent = state.researchStatus || "";
    }

    function renderResearchServers() {
      if (!els.researchServerList) return;
      if (!state.researchServers.length) {
        els.researchServerList.innerHTML = `<div class="muted">No research servers configured.</div>`;
        return;
      }
      els.researchServerList.innerHTML = state.researchServers.map((server) => `
        <div class="research-card">
          <strong>${escapeHtml(server.label || server.id)}</strong>
          <div class="muted">${escapeHtml(server.ssh || "")}</div>
          <div class="screen-status">${escapeHtml(server.remote_cwd || "~")} | ${escapeHtml(server.permission_ceiling || "")}</div>
        </div>
      `).join("");
    }

    function renderResearchRunChat() {
      if (!els.researchRunChat) return;
      els.researchRunChat.innerHTML = (state.researchMessages || []).map((message) =>
        renderChatMessage(message.role === "user" ? "user" : "assistant", message.role || "assistant", message.text || "")
      ).join("");
    }

    function renderResearchPlanPreview() {
      if (!els.researchPlanPreview) return;
      const shards = state.researchPreview && Array.isArray(state.researchPreview.shards) ? state.researchPreview.shards : [];
      if (!shards.length) {
        els.researchPlanPreview.innerHTML = `<div class="muted">No plan preview yet.</div>`;
        return;
      }
      els.researchPlanPreview.innerHTML = shards.map((shard) => `
        <div class="research-card">
          <strong>${escapeHtml(shard.title || shard.id)}</strong>
          <div class="muted">${escapeHtml(shard.phase || "")} | ${escapeHtml(shard.server_label || shard.server_id || "unassigned")}</div>
          <div class="screen-status">${escapeHtml((shard.permission && shard.permission.effective_profile) || shard.permission_profile || "")}${shard.permission && shard.permission.requires_approval ? " | requires approval" : ""}</div>
          <pre class="terminal-capture">${escapeHtml(shard.prompt || "")}</pre>
        </div>
      `).join("");
    }

    function renderResearchShards() {
      if (!els.researchShardTable) return;
      const shards = state.researchShards || [];
      if (!shards.length) {
        els.researchShardTable.innerHTML = `<div class="muted">No persisted shards yet.</div>`;
        return;
      }
      els.researchShardTable.innerHTML = `
        <table class="research-table">
          <thead><tr><th>Shard</th><th>Phase</th><th>Server</th><th>Status</th><th>Artifacts</th><th>Actions</th></tr></thead>
          <tbody>
            ${shards.map((shard) => `
              <tr>
                <td>${escapeHtml(shard.title || shard.id)}</td>
                <td>${escapeHtml(shard.phase || "")}</td>
                <td>${escapeHtml(shard.server_id || "")}</td>
                <td>${escapeHtml(shard.status || "")}</td>
                <td>${escapeHtml(shard.artifact_status || "")}</td>
                <td>
                  <button class="button compact" type="button" data-research-dispatch="${escapeHtml(shard.id)}">Dispatch</button>
                  <button class="button compact" type="button" data-research-collect="${escapeHtml(shard.id)}">Collect</button>
                </td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      `;
    }

    async function saveResearchServer() {
      const payload = {
        id: document.getElementById("research-server-id").value,
        label: document.getElementById("research-server-label").value,
        ssh: document.getElementById("research-server-ssh").value,
        password: document.getElementById("research-server-password").value,
        remote_cwd: document.getElementById("research-server-cwd").value || "~",
        tags: document.getElementById("research-server-tags").value,
        permission_ceiling: document.getElementById("research-server-permission").value,
        max_concurrent_shards: Number(document.getElementById("research-server-concurrency").value || 1),
        enabled: true
      };
      const response = await fetch(apiUrl(false, "/api/research/servers"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const data = await parseResearchJsonResponse(response);
      state.researchServers = data.servers || [];
      state.researchStatus = `Saved ${data.server.label || data.server.id}`;
      renderResearchTerminal();
    }

    async function createResearchRun() {
      const payload = {
        id: document.getElementById("research-run-id").value,
        title: document.getElementById("research-run-title").value,
        objective: document.getElementById("research-run-objective").value,
        permission_profile: document.getElementById("research-run-permission").value
      };
      const response = await fetch(apiUrl(false, "/api/research/runs"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const data = await parseResearchJsonResponse(response);
      state.researchActiveRunId = data.run.id;
      state.researchActiveRun = data.run;
      state.researchMessages = data.messages || [];
      state.researchShards = data.shards || [];
      state.researchStatus = `Created ${data.run.title}`;
      renderResearchTerminal();
    }

    async function sendResearchChat() {
      if (!state.researchActiveRunId) return;
      const input = document.getElementById("research-chat-input");
      const response = await fetch(apiUrl(false, `/api/research/runs/${encodeURIComponent(state.researchActiveRunId)}/chat`), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: input.value })
      });
      const data = await parseResearchJsonResponse(response);
      input.value = "";
      state.researchMessages = data.messages || [];
      state.researchPreview = data.preview || null;
      renderResearchTerminal();
    }

    async function planResearchRun() {
      if (!state.researchActiveRunId) return;
      const response = await fetch(apiUrl(false, `/api/research/runs/${encodeURIComponent(state.researchActiveRunId)}/plan`), { method: "POST" });
      const data = await parseResearchJsonResponse(response);
      state.researchActiveRun = data.run;
      state.researchPreview = data.preview || null;
      state.researchShards = data.shards || [];
      renderResearchTerminal();
    }

    async function dispatchResearchShard(shardId) {
      if (!state.researchActiveRunId) return;
      const response = await fetch(apiUrl(false, `/api/research/runs/${encodeURIComponent(state.researchActiveRunId)}/shards/${encodeURIComponent(shardId)}/dispatch`), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approved: true })
      });
      const data = await parseResearchJsonResponse(response);
      state.researchShards = state.researchShards.map((shard) => shard.id === shardId ? data.shard : shard);
      renderResearchTerminal();
    }

    async function collectResearchShard(shardId) {
      if (!state.researchActiveRunId) return;
      const response = await fetch(apiUrl(false, `/api/research/runs/${encodeURIComponent(state.researchActiveRunId)}/shards/${encodeURIComponent(shardId)}/collect`), { method: "POST" });
      const data = await parseResearchJsonResponse(response);
      state.researchShards = state.researchShards.map((shard) => shard.id === shardId ? data.shard : shard);
      renderResearchTerminal();
    }

    async function summarizeResearchRun() {
      if (!state.researchActiveRunId) return;
      const response = await fetch(apiUrl(false, `/api/research/runs/${encodeURIComponent(state.researchActiveRunId)}/summarize`), { method: "POST" });
      const data = await parseResearchJsonResponse(response);
      state.researchActiveRun = data.run;
      state.researchStatus = "Summary written to research-runs.";
      renderResearchTerminal();
    }
```

- [ ] **Step 7: Wire event handlers**

Add event listeners near existing click handling:

```javascript
    if (els.researchTab) {
      els.researchTab.addEventListener("click", async () => {
        state.researchMode = true;
        await loadResearchState();
        renderResearchTerminal();
      });
    }
```

In the document click handler, add:

```javascript
      if (event.target.closest("[data-research-back]")) {
        state.researchMode = false;
        renderResearchTerminal();
        render();
        return;
      }
      if (event.target.closest("[data-research-save-server]")) {
        saveResearchServer();
        return;
      }
      if (event.target.closest("[data-research-create-run]")) {
        createResearchRun();
        return;
      }
      if (event.target.closest("[data-research-send-chat]")) {
        sendResearchChat();
        return;
      }
      if (event.target.closest("[data-research-plan-run]")) {
        planResearchRun();
        return;
      }
      if (event.target.closest("[data-research-summarize]")) {
        summarizeResearchRun();
        return;
      }
      const researchDispatch = event.target.closest("[data-research-dispatch]");
      if (researchDispatch) {
        dispatchResearchShard(researchDispatch.getAttribute("data-research-dispatch"));
        return;
      }
      const researchCollect = event.target.closest("[data-research-collect]");
      if (researchCollect) {
        collectResearchShard(researchCollect.getAttribute("data-research-collect"));
        return;
      }
```

- [ ] **Step 8: Run static tests**

Run:

```bash
python -m unittest tests.agent_console.test_static_ui -v
```

Expected: PASS.

- [ ] **Step 9: Commit Task 6**

Run:

```bash
git add agent_console/static/index.html tests/agent_console/test_static_ui.py tests/agent_console/test_server.py
git commit -m "feat: add research terminal beta ui"
```

---

### Task 7: Full Verification And Beta Handoff

**Files:**
- Modify only if verification exposes a concrete defect in files changed by Tasks 1-6.

**Interfaces:**
- Consumes all previous tasks.
- Produces verified beta branch state.

- [ ] **Step 1: Run focused unit tests**

Run:

```bash
python -m unittest tests.agent_console.test_research tests.agent_console.test_config_ssh tests.agent_console.test_server tests.agent_console.test_static_ui -v
```

Expected: PASS.

- [ ] **Step 2: Run full project tests**

Run:

```bash
python -m unittest discover -s tests/agent_console -v
```

Expected: PASS.

- [ ] **Step 3: Run Python compile smoke test**

Run:

```bash
python -m py_compile app.py agent_console/*.py agent_console/collectors/*.py
```

Expected: no output and exit code 0.

- [ ] **Step 4: Inspect git diff for accidental bleed into existing Hosts workflows**

Run:

```bash
git diff --stat HEAD~6..HEAD
git diff HEAD~6..HEAD -- agent_console/server.py agent_console/static/index.html
```

Expected:
- Research routes are under `/api/research/...`.
- Existing `/api/hosts`, `/api/snapshot`, `/api/sessions`, screen assignment, local Codex prompt, and notification routes remain present.
- Static UI still contains existing session page markers such as `id="session-page"` and `function renderSessionPage`.

- [ ] **Step 5: Manual smoke test with plan-only mode**

Run:

```bash
python -m uvicorn app:app --host 127.0.0.1 --port 7878
```

Expected: server starts and prints a Uvicorn listening line.

Open `http://127.0.0.1:7878/agent-console`, click `Research Terminal Beta`, create one Research Server with a harmless SSH target, create a run with `plan_only`, send a chat message, and click `Plan`.

Expected:
- Plan preview renders.
- Shards persist in the shard table.
- Dispatch is blocked by permission profile when called without changing from `plan_only`.
- Existing dashboard still renders after clicking `Dashboard`.

- [ ] **Step 6: Commit verification fixes or leave tree clean**

If Step 1-5 caused code changes, commit them:

```bash
git add agent_console tests .gitignore
git commit -m "fix: stabilize research terminal beta"
```

If no fixes were needed, run:

```bash
git status --short --branch
```

Expected: branch is ahead only by the Research Terminal commits plus pre-existing untracked `.superpowers/` and `mobile/`.

---

## Self-Review Notes

- Spec coverage: Tasks 1-2 cover separate server pool, copy import, run/shard model, chat-driven plan preview, prompt contract, and permission math. Task 3 covers safe Codex launch and whitelist artifact transport. Tasks 4-5 cover API, dispatch, transient monitoring, collection, and deterministic summary. Task 6 covers the separate beta entry and UI controls.
- Placeholder scan: The plan contains exact file paths, signatures, test code, implementation snippets, commands, expected outcomes, and commit commands.
- Type consistency: `ResearchRun`, `ResearchShard`, `ResearchServer`, `PermissionDecision`, route names, and helper names are consistent across tasks.
