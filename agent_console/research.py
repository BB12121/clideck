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

    allowed = effective != "plan_only"
    requires = effective == "ask_before_dispatch"
    hard_confirmations: list[str] = []
    reasons: list[str] = []

    if not allowed:
        reasons.append("permission profile is plan_only")
    if effective == "auto_safe_tasks" and risk in {"medium", "high"}:
        requires = True
        reasons.append("risk exceeds auto_safe_tasks")
    if risk == "high":
        requires = True
        hard_confirmations.append("high_risk_gpu_or_cost")
    if launch_full_access:
        if server is None or not server.allow_full_access_codex:
            allowed = False
            requires = True
            hard_confirmations.append("full_access_codex_not_allowed_by_server")
        else:
            requires = True
            hard_confirmations.append("full_access_codex")

    return PermissionDecision(
        effective_profile=effective,
        allowed_to_dispatch=allowed,
        requires_approval=requires,
        hard_confirmations=hard_confirmations,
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
        decision = effective_permission(
            run.permission_profile,
            server.permission_ceiling if server else "plan_only",
            spec["risk"],
            server,
            launch_full_access=False,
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
        row["launch_command"] = _preview_launch_command(server)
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
        f"Remote working directory:\n{shard.remote_cwd or '~'}\n"
        "Use the existing remote working directory. Do not rsync, sync full workspaces, or create isolated workspaces; the first beta must not create isolated workspaces.\n"
        "One shard runs in one remote screen session.\n\n"
        f"Permission constraints:\n{shard.permission_profile or run.permission_profile}\n\n"
        f"Expected artifacts:\n{artifacts}\n\n"
        "Artifact collection and reporting must be whitelist-based and size-bounded, with per-file and total size limits, and must stick to expected or whitelisted small ARIS artifacts only.\n"
        "By default, do not pull full logs or full .git/ contents, and avoid datasets, checkpoints, W&B, and full workspace copies.\n"
        "When done, write or update the expected artifacts, then report a concise handoff:\n"
        "- completed work\n"
        "- artifact paths\n"
        "- blockers\n"
        "- proposed next shards, if any\n\n"
        "This summary and handoff is operational and must stay operational; it must not claim final scientific verdicts without the relevant ARIS review, result-to-claim, or deterministic verification gate.\n"
        "Do not claim final scientific acceptance without the relevant ARIS review, result-to-claim, or deterministic verification gate."
    )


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


def _preview_launch_command(server: ResearchServer | None) -> str | None:
    if server is None:
        return None
    remote_cwd = server.remote_cwd.strip() if isinstance(server.remote_cwd, str) and server.remote_cwd.strip() else "~"
    return f"cd {remote_cwd} && codex"


def load_research_servers(path: Path | None = None) -> list[ResearchServer]:
    data = _read_json(path or SERVERS_FILE, default=[], allow_missing=True)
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
    data = _read_json(path or STATE_FILE, default={}, allow_missing=True)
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
    for shard in shards:
        if shard.run_id != run_id:
            raise ValueError(f"shard {shard.id} belongs to run_id {shard.run_id}, expected {run_id}")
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


def research_project_run_from_chat_payload(payload: dict[str, Any]) -> ResearchRun:
    message = _required_text(payload.get("message"), "message")
    title = _text(payload.get("title"), "Research Project")
    return research_run_from_payload(
        {
            "id": payload.get("run_id") or payload.get("id"),
            "title": title,
            "objective": message,
            "permission_profile": payload.get("permission_profile", "ask_before_dispatch"),
        }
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


def _read_json(path: Path, default: Any, allow_missing: bool = False) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if allow_missing:
            return default
        raise


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")


def _safe_relative_artifact_path(value: str) -> Path:
    path = Path(value.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("artifact path must be relative and stay inside artifact root")
    return path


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
