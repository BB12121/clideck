from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import tarfile
import tempfile
import time
import calendar
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from agent_console.config import HostConfig
from agent_console.resource_binding import ProjectServerBinding


SERVERS_FILE = Path("research-terminal-servers.json")
STATE_FILE = Path("research-terminal-state.json")
RUNS_DIR = Path("research-runs")
RESEARCH_STATE_SCHEMA_VERSION = 2

PERMISSION_PROFILES = [
    "plan_only",
    "ask_before_dispatch",
    "auto_safe_tasks",
    "manual_follow_up",
    "full_auto_within_budget",
]
RUN_STATUSES = {"draft", "planned", "dispatching", "running", "collecting", "summarized", "failed", "archived"}
SHARD_STATUSES = {"draft", "ready", "queued", "dispatching", "running", "waiting", "completed", "failed", "collecting", "collected", "blocked"}
ARTIFACT_STATUSES = {"not_collected", "collected", "partial", "failed"}
RISK_LEVELS = {"low", "medium", "high"}
ORCHESTRATION_MODES = {"manual", "suggest_next", "auto_safe", "budgeted_auto"}
ARIS_MANAGER_ACCESS_MODES = {"read_only", "workspace_write", "full_access"}
ARIS_MANAGER_APPROVAL_POLICIES = {"untrusted", "on_request", "never"}
ACTION_STATUSES = {"pending", "running", "completed", "failed", "rejected", "skipped"}
OVERNIGHT_SESSION_STATUSES = {"running", "paused", "stopped", "completed", "failed"}
RESOURCE_GPU_MODES = {"none", "preferred", "required"}
RESOURCE_PROBE_STATUSES = {"ok", "partial", "failed"}
SYNC_POLICIES = {"git_only", "git_plus_patch", "managed_archive"}
CODE_SNAPSHOT_SOURCE_KINDS = {"git", "managed_archive"}
WORKSPACE_PLATFORMS = {"windows", "posix", "unknown"}
DATASET_SOURCE_TYPES = {"existing_path", "project_script", "dvc", "huggingface", "custom_command"}
READINESS_STATUSES = {"unknown", "preparing", "ready", "failed", "stale"}
READINESS_CODE_STATUSES = {"unknown", "ready", "failed", "stale"}
READINESS_DATA_STATUSES = {"unknown", "ready", "failed", "partial"}
READINESS_ENV_STATUSES = {"unknown", "ready", "failed"}
READINESS_SMOKE_STATUSES = {"unknown", "passed", "failed", "skipped"}
SCHEDULER_DECISIONS = {"ready", "queue", "hold", "ask", "blocked"}
EVENT_TYPES = {
    "user_message",
    "assistant_message",
    "resource_snapshot",
    "workspace_bound",
    "workspace_inspected",
    "code_snapshot_created",
    "shard_started",
    "shard_completed",
    "artifact_collected",
    "analysis_created",
    "shard_failed",
    "approval_granted",
    "approval_denied",
    "review_verdict",
    "summary_created",
    "monitor_snapshot",
    "server_inventory",
    "resource_binding_recomputed",
    "resource_binding_updated",
    "manager_turn_started",
    "manager_turn_failed",
    "manager_recovery_claimed",
    "manager_restarted",
    "manager_reconciled",
    "manager_local_work",
    "manager_settings_updated",
    "overnight_started",
    "overnight_manager_turn_requested",
    "overnight_manager_turn_start_failed",
    "overnight_manager_round_completed",
    "overnight_tick",
    "overnight_stopped",
    "controller_permission_migrated",
}
PLAN_PATCH_STATUSES = {"proposed", "applied", "rejected"}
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
    "SETUP_REPORT.md",
    "DATA_REPORT.md",
    "ENV_REPORT.md",
    "SMOKE_TEST_REPORT.md",
    "setup/status.json",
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

PHASE_REQUIRED_SKILLS = {
    "setup": ["run-experiment"],
    "research_lit": ["research-lit"],
    "idea_discovery": ["idea-discovery"],
    "research_refine": ["research-refine", "experiment-plan"],
    "experiment_plan": ["experiment-plan"],
    "smoke_experiment": ["experiment-plan"],
    "experiment_bridge": ["experiment-bridge"],
    "run_experiment": ["run-experiment"],
    "monitor_experiment": ["monitor-experiment"],
    "analysis": ["analyze-results", "result-to-claim"],
    "result_analysis": ["analyze-results", "result-to-claim"],
    "result_to_claim": ["result-to-claim"],
}


def required_skills_for_phase(phase: str) -> list[str]:
    normalized = re.sub(r"[^a-z0-9]+", "_", (phase or "").strip().lower()).strip("_")
    exact = PHASE_REQUIRED_SKILLS.get(normalized)
    if exact is not None:
        return list(exact)
    if "analysis" in normalized or "result" in normalized:
        return ["analyze-results", "result-to-claim"]
    if "experiment" in normalized or "train" in normalized or "eval" in normalized:
        return ["run-experiment"]
    if "idea" in normalized:
        return ["idea-discovery"]
    if "refine" in normalized:
        return ["research-refine"]
    if "lit" in normalized or "paper" in normalized:
        return ["research-lit"]
    return []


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
    aris_manager_thread_id: str | None = None
    aris_manager_last_turn_id: str | None = None
    aris_manager_model: str | None = None
    aris_manager_effort: str | None = None
    aris_manager_access_mode: str = "workspace_write"
    aris_manager_approval_policy: str = "on_request"
    local_workspace_id: str | None = None
    active_code_snapshot_id: str | None = None
    dataset_plan_ids: list[str] = field(default_factory=list)
    memory_summary: str = ""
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
            aris_manager_thread_id=_optional_text(row.get("aris_manager_thread_id")),
            aris_manager_last_turn_id=_optional_text(row.get("aris_manager_last_turn_id")),
            aris_manager_model=_optional_text(row.get("aris_manager_model")),
            aris_manager_effort=_optional_text(row.get("aris_manager_effort")),
            aris_manager_access_mode=_choice(
                _text(row.get("aris_manager_access_mode"), "workspace_write"),
                ARIS_MANAGER_ACCESS_MODES,
                "aris_manager_access_mode",
            ),
            aris_manager_approval_policy=_choice(
                _text(row.get("aris_manager_approval_policy"), "on_request"),
                ARIS_MANAGER_APPROVAL_POLICIES,
                "aris_manager_approval_policy",
            ),
            local_workspace_id=_optional_text(row.get("local_workspace_id")),
            active_code_snapshot_id=_optional_text(row.get("active_code_snapshot_id")),
            dataset_plan_ids=_text_list(row.get("dataset_plan_ids")),
            memory_summary=_text(row.get("memory_summary"), ""),
            created_at=_text(row.get("created_at"), now_iso()),
            updated_at=_text(row.get("updated_at"), now_iso()),
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["intent"] = self.intent.to_dict()
        return data


@dataclass
class OvernightPolicy:
    duration_hours: float = 8.0
    max_iterations: int = 24
    poll_interval_seconds: int = 60
    max_actions_per_tick: int = 4
    max_consecutive_failures: int = 5
    max_no_progress_rounds: int = 6
    auto_full_access: bool = True
    snapshot_each_round: bool = True

    @classmethod
    def from_dict(cls, row: dict[str, Any] | None) -> "OvernightPolicy":
        data = row if isinstance(row, dict) else {}
        duration_hours = _optional_positive_float(data.get("duration_hours", 8.0), "duration_hours")
        max_iterations = _positive_int(data.get("max_iterations", 24), "max_iterations")
        poll_interval_seconds = _positive_int(data.get("poll_interval_seconds", 60), "poll_interval_seconds")
        if poll_interval_seconds < 5:
            raise ValueError("poll_interval_seconds must be at least 5")
        return cls(
            duration_hours=duration_hours or 8.0,
            max_iterations=max_iterations,
            poll_interval_seconds=poll_interval_seconds,
            max_actions_per_tick=_positive_int(data.get("max_actions_per_tick", 4), "max_actions_per_tick"),
            max_consecutive_failures=_positive_int(
                data.get("max_consecutive_failures", 5), "max_consecutive_failures"
            ),
            max_no_progress_rounds=_positive_int(data.get("max_no_progress_rounds", 6), "max_no_progress_rounds"),
            auto_full_access=_bool(data.get("auto_full_access"), True, "auto_full_access"),
            snapshot_each_round=_bool(data.get("snapshot_each_round"), True, "snapshot_each_round"),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class OvernightSession:
    id: str
    project_id: str
    status: str = "running"
    policy: OvernightPolicy = field(default_factory=OvernightPolicy)
    started_at: str = field(default_factory=now_iso)
    ends_at: str = ""
    iteration: int = 0
    consecutive_failures: int = 0
    no_progress_rounds: int = 0
    last_action: str = ""
    last_error: str | None = None
    last_tick_at: str | None = None
    stop_reason: str | None = None
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "OvernightSession":
        return cls(
            id=_required_text(row.get("id"), "id"),
            project_id=_required_text(row.get("project_id"), "project_id"),
            status=_choice(_text(row.get("status"), "running"), OVERNIGHT_SESSION_STATUSES, "status"),
            policy=OvernightPolicy.from_dict(row.get("policy") if isinstance(row.get("policy"), dict) else None),
            started_at=_text(row.get("started_at"), now_iso()),
            ends_at=_required_text(row.get("ends_at"), "ends_at"),
            iteration=_non_negative_int(row.get("iteration", 0), "iteration"),
            consecutive_failures=_non_negative_int(row.get("consecutive_failures", 0), "consecutive_failures"),
            no_progress_rounds=_non_negative_int(row.get("no_progress_rounds", 0), "no_progress_rounds"),
            last_action=_text(row.get("last_action"), ""),
            last_error=_optional_text(row.get("last_error")),
            last_tick_at=_optional_text(row.get("last_tick_at")),
            stop_reason=_optional_text(row.get("stop_reason")),
            created_at=_text(row.get("created_at"), now_iso()),
            updated_at=_text(row.get("updated_at"), now_iso()),
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["policy"] = self.policy.to_dict()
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


@dataclass
class ResearchAction:
    id: str
    project_id: str
    run_id: str | None
    action: str
    title: str
    reason: str = ""
    status: str = "pending"
    safe_auto: bool = False
    requires_confirmation: bool = True
    risk: str = "low"
    source_event_id: str | None = None
    server_id: str | None = None
    shard_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)
    completed_at: str | None = None

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "ResearchAction":
        payload = row.get("payload")
        result = row.get("result")
        return cls(
            id=_required_text(row.get("id"), "id"),
            project_id=_required_text(row.get("project_id"), "project_id"),
            run_id=_optional_text(row.get("run_id")),
            action=_required_text(row.get("action"), "action"),
            title=_text(row.get("title"), row.get("action")),
            reason=_text(row.get("reason"), ""),
            status=_choice(_text(row.get("status"), "pending"), ACTION_STATUSES, "status"),
            safe_auto=_bool(row.get("safe_auto"), False, "safe_auto"),
            requires_confirmation=_bool(row.get("requires_confirmation"), True, "requires_confirmation"),
            risk=_choice(_text(row.get("risk"), "low"), RISK_LEVELS, "risk"),
            source_event_id=_optional_text(row.get("source_event_id")),
            server_id=_optional_text(row.get("server_id")),
            shard_id=_optional_text(row.get("shard_id")),
            payload=payload if isinstance(payload, dict) else {},
            result=result if isinstance(result, dict) else {},
            error=_optional_text(row.get("error")),
            created_at=_text(row.get("created_at"), now_iso()),
            updated_at=_text(row.get("updated_at"), now_iso()),
            completed_at=_optional_text(row.get("completed_at")),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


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
    git_remote: str | None = None
    commit: str | None = None
    branch: str | None = None
    dirty_patch_path: str | None = None
    dirty_patch_sha256: str | None = None
    sync_policy: str = "git_only"
    source_kind: str = "git"
    manifest_path: str | None = None
    archive_path: str | None = None
    archive_sha256: str | None = None
    content_sha256: str | None = None
    created_at: str = field(default_factory=now_iso)
    created_by_event_id: str | None = None

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "CodeSnapshot":
        source_kind = _choice(
            _text(row.get("source_kind"), "managed_archive" if row.get("archive_path") else "git"),
            CODE_SNAPSHOT_SOURCE_KINDS,
            "source_kind",
        )
        git_remote = _optional_text(row.get("git_remote"))
        commit = _optional_text(row.get("commit"))
        if source_kind == "git":
            git_remote = _required_text(git_remote, "git_remote")
            commit = _required_text(commit, "commit")
        return cls(
            id=_required_text(row.get("id"), "id"),
            project_id=_required_text(row.get("project_id"), "project_id"),
            workspace_id=_required_text(row.get("workspace_id"), "workspace_id"),
            git_remote=git_remote,
            commit=commit,
            branch=_optional_text(row.get("branch")),
            dirty_patch_path=_optional_text(row.get("dirty_patch_path")),
            dirty_patch_sha256=_optional_text(row.get("dirty_patch_sha256")),
            sync_policy=_choice(_text(row.get("sync_policy"), "git_only"), SYNC_POLICIES, "sync_policy"),
            source_kind=source_kind,
            manifest_path=_optional_text(row.get("manifest_path")),
            archive_path=_optional_text(row.get("archive_path")),
            archive_sha256=_optional_text(row.get("archive_sha256")),
            content_sha256=_optional_text(row.get("content_sha256")),
            created_at=_text(row.get("created_at"), now_iso()),
            created_by_event_id=_optional_text(row.get("created_by_event_id")),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DatasetPlan:
    id: str
    project_id: str
    label: str
    source_type: str
    target_path: str
    check_command: str
    command: str | None = None
    estimated_size_gb: float | None = None
    requires_secret: bool = False
    notes: str = ""
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "DatasetPlan":
        return cls(
            id=_required_text(row.get("id"), "id"),
            project_id=_required_text(row.get("project_id"), "project_id"),
            label=_required_text(row.get("label"), "label"),
            source_type=_choice(_text(row.get("source_type"), "existing_path"), DATASET_SOURCE_TYPES, "source_type"),
            target_path=_linux_absolute_path(row.get("target_path"), "target_path"),
            check_command=_linux_command(row.get("check_command"), "check_command", required=True) or "",
            command=_linux_command(row.get("command"), "command", required=False),
            estimated_size_gb=_optional_positive_float(row.get("estimated_size_gb"), "estimated_size_gb"),
            requires_secret=_bool(row.get("requires_secret"), False, "requires_secret"),
            notes=_text(row.get("notes"), ""),
            created_at=_text(row.get("created_at"), now_iso()),
            updated_at=_text(row.get("updated_at"), now_iso()),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ServerReadiness:
    project_id: str
    server_id: str
    remote_workspace: str
    code_snapshot_id: str | None = None
    dataset_plan_ids: list[str] = field(default_factory=list)
    status: str = "unknown"
    code_status: str = "unknown"
    data_status: str = "unknown"
    env_status: str = "unknown"
    smoke_status: str = "unknown"
    last_setup_shard_id: str | None = None
    last_probe_at: str | None = None
    last_ready_at: str | None = None
    last_error: str | None = None
    updated_at: str = field(default_factory=now_iso)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "ServerReadiness":
        return cls(
            project_id=_required_text(row.get("project_id"), "project_id"),
            server_id=_required_text(row.get("server_id"), "server_id"),
            remote_workspace=_linux_absolute_path(row.get("remote_workspace"), "remote_workspace"),
            code_snapshot_id=_optional_text(row.get("code_snapshot_id")),
            dataset_plan_ids=_text_list(row.get("dataset_plan_ids")),
            status=_choice(_text(row.get("status"), "unknown"), READINESS_STATUSES, "status"),
            code_status=_choice(_text(row.get("code_status"), "unknown"), READINESS_CODE_STATUSES, "code_status"),
            data_status=_choice(_text(row.get("data_status"), "unknown"), READINESS_DATA_STATUSES, "data_status"),
            env_status=_choice(_text(row.get("env_status"), "unknown"), READINESS_ENV_STATUSES, "env_status"),
            smoke_status=_choice(_text(row.get("smoke_status"), "unknown"), READINESS_SMOKE_STATUSES, "smoke_status"),
            last_setup_shard_id=_optional_text(row.get("last_setup_shard_id")),
            last_probe_at=_optional_text(row.get("last_probe_at")),
            last_ready_at=_optional_text(row.get("last_ready_at")),
            last_error=_optional_text(row.get("last_error")),
            updated_at=_text(row.get("updated_at"), now_iso()),
        )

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
    permission_inherits_project: bool = False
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
            permission_inherits_project=_bool(row.get("permission_inherits_project"), False, "permission_inherits_project"),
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


@dataclass
class ServerInventorySnapshot:
    server_id: str
    server_label: str
    roots: list[str] = field(default_factory=list)
    code_candidates: list[dict[str, Any]] = field(default_factory=list)
    dataset_candidates: list[dict[str, Any]] = field(default_factory=list)
    environments: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    probe_status: str = "ok"
    observed_at: str = field(default_factory=now_iso)
    error: str | None = None

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "ServerInventorySnapshot":
        return cls(
            server_id=_required_text(row.get("server_id"), "server_id"),
            server_label=_text(row.get("server_label"), _text(row.get("server_id"), "server")),
            roots=_text_list(row.get("roots")),
            code_candidates=[dict(item) for item in row.get("code_candidates", []) if isinstance(item, dict)]
            if isinstance(row.get("code_candidates"), list)
            else [],
            dataset_candidates=[dict(item) for item in row.get("dataset_candidates", []) if isinstance(item, dict)]
            if isinstance(row.get("dataset_candidates"), list)
            else [],
            environments=[dict(item) for item in row.get("environments", []) if isinstance(item, dict)]
            if isinstance(row.get("environments"), list)
            else [],
            warnings=_text_list(row.get("warnings")),
            probe_status=_choice(_text(row.get("probe_status"), "ok"), RESOURCE_PROBE_STATUSES, "probe_status"),
            observed_at=_text(row.get("observed_at"), now_iso()),
            error=_optional_text(row.get("error")),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SchedulerDecision:
    shard_id: str
    decision: str
    server_id: str | None = None
    score: float = 0.0
    permission_profile: str | None = None
    requires_approval: bool = False
    hard_confirmations: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    blocking_reasons: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "SchedulerDecision":
        return cls(
            shard_id=_required_text(row.get("shard_id"), "shard_id"),
            decision=_choice(_text(row.get("decision"), "hold"), SCHEDULER_DECISIONS, "decision"),
            server_id=_optional_text(row.get("server_id")),
            score=float(row.get("score")) if isinstance(row.get("score"), (int, float)) and not isinstance(row.get("score"), bool) else 0.0,
            permission_profile=_optional_text(row.get("permission_profile")),
            requires_approval=_bool(row.get("requires_approval"), False, "requires_approval"),
            hard_confirmations=_text_list(row.get("hard_confirmations")),
            reasons=_text_list(row.get("reasons")),
            blocking_reasons=_text_list(row.get("blocking_reasons")),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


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
    worker_lifecycle_path: str | None = None
    prompt: str = ""
    expected_artifacts: list[str] = field(default_factory=list)
    required_skills: list[str] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)
    resource_request: ResourceRequest = field(default_factory=ResourceRequest)
    artifact_status: str = "not_collected"
    last_error: str | None = None
    permission_profile: str | None = None
    hard_confirmations: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "ResearchShard":
        phase = _required_text(row.get("phase"), "phase")
        return cls(
            id=_required_text(row.get("id"), "id"),
            run_id=_required_text(row.get("run_id"), "run_id"),
            title=_required_text(row.get("title"), "title"),
            phase=phase,
            status=_choice(_text(row.get("status"), "draft"), SHARD_STATUSES, "status"),
            risk=_choice(_text(row.get("risk"), "low"), RISK_LEVELS, "risk"),
            server_id=_optional_text(row.get("server_id")),
            screen_session=_optional_text(row.get("screen_session")),
            remote_cwd=_optional_text(row.get("remote_cwd")),
            worker_lifecycle_path=_optional_text(row.get("worker_lifecycle_path")),
            prompt=_text(row.get("prompt"), ""),
            expected_artifacts=_text_list(row.get("expected_artifacts")),
            required_skills=_text_list(row.get("required_skills")) or required_skills_for_phase(phase),
            depends_on=_text_list(row.get("depends_on")),
            resource_request=ResourceRequest.from_dict(row.get("resource_request") if isinstance(row.get("resource_request"), dict) else None),
            artifact_status=_choice(_text(row.get("artifact_status"), "not_collected"), ARTIFACT_STATUSES, "artifact_status"),
            last_error=_optional_text(row.get("last_error")),
            permission_profile=_optional_text(row.get("permission_profile")),
            hard_confirmations=_text_list(row.get("hard_confirmations")),
            created_at=_text(row.get("created_at"), now_iso()),
            updated_at=_text(row.get("updated_at"), now_iso()),
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["required_skills"] = list(self.required_skills or required_skills_for_phase(self.phase))
        data["resource_request"] = self.resource_request.to_dict()
        return data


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


def effective_server_permission_ceiling(run_profile: str, server: ResearchServer) -> str:
    if server.permission_inherits_project:
        return permission_profile_from_payload(run_profile, "ask_before_dispatch")
    return permission_profile_from_payload(server.permission_ceiling, "auto_safe_tasks")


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
            effective_server_permission_ceiling(run.permission_profile, server) if server else "plan_only",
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
    shard_objective = direction or project.intent.direction or run.objective
    for spec in _default_shard_specs(run.id, shard_objective, message):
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
    intent = replace(
        project.intent,
        constraints=list(project.intent.constraints),
        preferred_workflows=list(project.intent.preferred_workflows),
        open_questions=list(project.intent.open_questions),
    )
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


def _infer_direction(message: str, fallback: str) -> str:
    text = " ".join(message.split())
    if not text:
        return fallback
    lowered = text.lower()
    for marker in ("explore ", "toward ", "push this toward ", "鏂瑰悜", "鐮旂┒"):
        index = lowered.find(marker)
        if index >= 0:
            return text[index + len(marker):].strip(".銆?")[:220] or fallback
    return text[:220]


def _infer_constraints(message: str) -> list[str]:
    lowered = message.lower()
    constraints: list[str] = []
    if "no large gpu" in lowered or "do not launch big gpu" in lowered or "涓嶈澶pu" in lowered or "涓嶈澶у瀷gpu" in lowered:
        constraints.append("no large GPU runs yet")
    if "avoid a100" in lowered or "stop using the a100" in lowered or "涓嶇敤a100" in lowered:
        constraints.append("avoid A100 unless explicitly approved")
    if "no dispatch" in lowered or "涓嶈鍒嗘淳" in lowered or "鍏堝埆璺?" in lowered:
        constraints.append("do not dispatch without explicit approval")
    return constraints


def _infer_workflows(message: str) -> list[str]:
    lowered = message.lower()
    workflows: list[str] = []
    if "literature" in lowered or "paper" in lowered or "鏂囩尞" in lowered:
        workflows.append("research-lit")
    if "idea" in lowered or "鏂瑰悜" in lowered or "鎯虫硶" in lowered:
        workflows.append("idea-discovery")
    if "experiment" in lowered or "smoke" in lowered or "pilot" in lowered or "瀹為獙" in lowered:
        workflows.append("experiment-plan")
    return workflows


def _default_shard_specs(run_id: str, objective: str, message: str) -> list[dict[str, Any]]:
    lowered = message.lower()
    specs = [
        _shard_spec(
            run_id,
            objective,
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
            objective,
            "shard-ideas",
            "Candidate research directions",
            "idea_discovery",
            "low",
            "Use ARIS idea-discovery to propose multiple candidate directions and rank cheap next steps.",
            ["idea-stage/IDEA_CANDIDATES.md", "idea-stage/IDEA_REPORT.md"],
            ResourceRequest(kind="idea", gpu="none", estimated_hours=0.5, preferred_tags=["cheap", "idea"]),
        ),
    ]
    if any(token in lowered for token in ("experiment", "smoke", "pilot", "瀹為獙")):
        specs.append(
            _shard_spec(
                run_id,
                objective,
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
    objective: str,
    shard_id: str,
    title: str,
    phase: str,
    risk: str,
    assignment: str,
    artifacts: list[str],
    request: ResourceRequest,
    depends_on: list[str] | None = None,
) -> dict[str, Any]:
    run = ResearchRun(id=run_id, title="Research project", objective=objective or "Research project")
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


def render_shard_prompt(run: ResearchRun, shard: ResearchShard, assignment: str | None = None) -> str:
    artifacts = "\n".join(f"- {path}" for path in shard.expected_artifacts) or "- Standard ARIS artifacts from the assigned workflow"
    required_skills = shard.required_skills or required_skills_for_phase(shard.phase)
    skill_lines = "\n".join(f"- ${name}" for name in required_skills) or "- No phase-specific skill was declared"
    task = assignment or shard.title
    return (
        f"You are shard {shard.id} for Research Run {run.id}.\n\n"
        f"Objective:\n{run.objective}\n\n"
        f"Assignment:\n{task}\n\n"
        "Use ARIS as the main workflow system.\n\n"
        f"Required ARIS skills:\n{skill_lines}\n"
        "Invoke the required ARIS skills explicitly before doing the assigned work. Follow their local SKILL.md instructions.\n"
        "Do not broaden the assignment, re-plan the whole research project, audit unrelated experiments, or create unrelated artifacts.\n"
        "If the assignment is blocked or ambiguous, record the blocker in the expected artifacts instead of switching to another research direction.\n\n"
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


def setup_shard_id(project_id: str, server_id: str) -> str:
    return f"setup-{slugify(project_id, 'project')}-{slugify(server_id, 'server')}"


def create_setup_shard(
    *,
    project_id: str,
    run: ResearchRun,
    server: ResearchServer,
    code_snapshot: CodeSnapshot | None,
    dataset_plans: list[DatasetPlan],
    local_workspace_root: str | None = None,
) -> tuple[ResearchShard, ServerReadiness]:
    del local_workspace_root
    if code_snapshot is not None and code_snapshot.project_id != project_id:
        raise ValueError("code snapshot belongs to a different project")
    for plan in dataset_plans:
        if plan.project_id != project_id:
            raise ValueError("dataset plan belongs to a different project")
    remote_workspace = _linux_absolute_path(server.remote_cwd or "~", "remote_workspace")
    shard_id = setup_shard_id(project_id, server.id)
    artifacts = ["SETUP_REPORT.md", "DATA_REPORT.md", "ENV_REPORT.md", "SMOKE_TEST_REPORT.md", "setup/status.json"]
    prompt = render_setup_shard_prompt(
        project_id=project_id,
        run=run,
        shard_id=shard_id,
        server=server,
        remote_workspace=remote_workspace,
        code_snapshot=code_snapshot,
        dataset_plans=dataset_plans,
        expected_artifacts=artifacts,
    )
    shard = ResearchShard(
        id=shard_id,
        run_id=run.id,
        title=f"Prepare {server.label or server.id} for project",
        phase="setup",
        status="draft",
        risk="medium",
        server_id=server.id,
        remote_cwd=remote_workspace,
        prompt=prompt,
        expected_artifacts=artifacts,
        required_skills=["run-experiment"],
        permission_profile=server.permission_ceiling,
        hard_confirmations=_setup_hard_confirmations(dataset_plans, code_snapshot),
        resource_request=ResourceRequest(kind="setup", gpu="none", estimated_hours=0.25, min_disk_free_gb=5),
    )
    readiness = ServerReadiness(
        project_id=project_id,
        server_id=server.id,
        remote_workspace=remote_workspace,
        code_snapshot_id=code_snapshot.id if code_snapshot else None,
        dataset_plan_ids=[plan.id for plan in dataset_plans],
        status="preparing",
        code_status="unknown",
        data_status="unknown",
        env_status="unknown",
        smoke_status="unknown",
        last_setup_shard_id=shard.id,
    )
    return shard, readiness


def render_setup_shard_prompt(
    *,
    project_id: str,
    run: ResearchRun,
    shard_id: str,
    server: ResearchServer,
    remote_workspace: str,
    code_snapshot: CodeSnapshot | None,
    dataset_plans: list[DatasetPlan],
    expected_artifacts: list[str],
) -> str:
    dataset_lines = []
    for plan in dataset_plans:
        command = plan.command or "no materialization command; validate existing path"
        secret_note = "requires existing server-side credentials" if plan.requires_secret else "no stored secret required"
        dataset_lines.extend(
            [
                f"- {plan.label} ({plan.source_type})",
                f"  target: {plan.target_path}",
                f"  command: {command}",
                f"  check: {plan.check_command}",
                f"  credentials: {secret_note}",
            ]
        )
    if not dataset_lines:
        dataset_lines.append("- No dataset plans declared; record this in DATA_REPORT.md.")
    artifacts = "\n".join(f"- {path}" for path in expected_artifacts)
    env_setup = server.env_setup or "No server env_setup command declared; inspect and report the environment."
    if code_snapshot is None:
        code_snapshot_lines = (
            "- source: accepted existing server workspace\n"
            f"- path: {remote_workspace}\n"
            "- local snapshot: none; validate the existing server code in place"
        )
        code_setup_instruction = (
            "Inspect and validate the accepted existing server workspace in place; do not clone, fetch, "
            "or overwrite it. Keep datasets outside this code workspace."
        )
    elif code_snapshot.source_kind == "managed_archive":
        code_snapshot_lines = (
            "- source: managed archive\n"
            f"- snapshot: {code_snapshot.id}\n"
            f"- content sha256: {code_snapshot.content_sha256 or '-'}\n"
            "- deployment: CliDeck already extracted this snapshot into the remote workspace"
        )
        code_setup_instruction = (
            "Validate the deployed managed archive in place; do not clone or fetch a repository. "
            "Keep datasets outside this code workspace."
        )
    else:
        code_snapshot_lines = (
            f"- remote: {code_snapshot.git_remote}\n"
            f"- branch: {code_snapshot.branch or '-'}\n"
            f"- commit: {code_snapshot.commit}\n"
            f"- sync policy: {code_snapshot.sync_policy}\n"
            f"- dirty patch: {code_snapshot.dirty_patch_path or 'none'}"
        )
        code_setup_instruction = (
            "Clone or fetch the repo, checkout the commit, and apply the patch only if the snapshot says so."
        )
    return (
        f"You are setup shard {shard_id} for research project {project_id}.\n\n"
        f"Project objective:\n{run.objective}\n\n"
        f"Remote workspace: {remote_workspace}\n"
        "Do not use any Windows path. Do not reference the local control machine path. Do not rsync or copy full workspaces.\n"
        "Create or validate only the declared Linux remote workspace.\n\n"
        "Code snapshot:\n"
        f"{code_snapshot_lines}\n\n"
        "Dataset plans:\n"
        + "\n".join(dataset_lines)
        + "\n\n"
        f"Environment setup hint:\n{env_setup}\n\n"
        "Required ARIS skill:\n- $run-experiment\n"
        "Invoke $run-experiment and follow its local SKILL.md instructions for this bounded setup assignment. "
        "Do not re-plan the whole research project, audit unrelated experiments, or create unrelated artifacts.\n\n"
        f"Prepare this Linux server for later experiment shards. {code_setup_instruction} "
        "Materialize or validate datasets only inside declared target paths, inspect the Python/CUDA environment, and run a small smoke check if one is obvious and safe.\n\n"
        "Expected reports:\n"
        f"{artifacts}\n\n"
        "Write setup/status.json with keys status, code_status, data_status, env_status, smoke_status, error. Valid status values are ready or failed. Keep reports concise and do not include secrets, dataset contents, checkpoints, model weights, or large logs."
    )


def _setup_hard_confirmations(dataset_plans: list[DatasetPlan], code_snapshot: CodeSnapshot | None) -> list[str]:
    confirmations: list[str] = []
    if code_snapshot is not None and code_snapshot.sync_policy == "git_plus_patch":
        confirmations.append("apply_dirty_patch")
    if any(plan.source_type == "custom_command" for plan in dataset_plans):
        confirmations.append("custom_dataset_command")
    if any((plan.estimated_size_gb or 0) >= 50 for plan in dataset_plans):
        confirmations.append("large_dataset_download")
    if any(plan.requires_secret for plan in dataset_plans):
        confirmations.append("server_side_secret_required")
    return confirmations


def research_screen_name(run_id: str, shard_id: str) -> str:
    return slugify(f"rt-{run_id}-{shard_id}", "rt-screen")


def active_shard_count(server_id: str, shards: list[ResearchShard]) -> int:
    return sum(1 for shard in shards if shard.server_id == server_id and shard.status in ACTIVE_SHARD_STATUSES)


def shard_requires_server_readiness(shard: ResearchShard) -> bool:
    phase = shard.phase.lower()
    kind = shard.resource_request.kind.lower()
    if phase == "setup" or kind == "setup":
        return False
    experiment_markers = ("experiment", "train", "eval", "ablation", "bridge", "queue", "smoke")
    return shard.resource_request.gpu != "none" or any(marker in phase or marker in kind for marker in experiment_markers)


def server_readiness_block(
    shard: ResearchShard,
    server: ResearchServer,
    readiness_by_server: dict[str, ServerReadiness],
) -> str | None:
    if not shard_requires_server_readiness(shard):
        return None
    readiness = readiness_by_server.get(server.id)
    if readiness is None:
        return f"server {server.id} readiness is unknown"
    if readiness.status != "ready":
        suffix = f": {readiness.last_error}" if readiness.last_error else ""
        return f"server {server.id} readiness is {readiness.status}{suffix}"
    return None


def schedule_research_shards(
    run: ResearchRun,
    shards: list[ResearchShard],
    servers: list[ResearchServer],
    snapshots: list[ResearchResourceSnapshot],
    readiness: list[ServerReadiness] | None = None,
) -> list[SchedulerDecision]:
    shard_by_id = {shard.id: shard for shard in shards}
    snapshot_by_server = {snapshot.server_id: snapshot for snapshot in snapshots}
    readiness_by_server = {row.server_id: row for row in readiness or []}
    use_readiness_gate = readiness is not None
    enabled_servers = [server for server in servers if server.enabled]
    reserved_slots = {
        server.id: max(
            active_shard_count(server.id, shards),
            snapshot_by_server.get(server.id).active_research_shards
            if snapshot_by_server.get(server.id) is not None
            else 0,
        )
        for server in enabled_servers
    }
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
            if reserved_slots.get(server.id, 0) >= server.max_concurrent_shards:
                hold_reasons.append("server concurrency limit reached")
                continue
            readiness_block = server_readiness_block(shard, server, readiness_by_server) if use_readiness_gate else None
            if readiness_block:
                candidates.append(
                    SchedulerDecision(
                        shard_id=shard.id,
                        decision="blocked",
                        server_id=server.id,
                        blocking_reasons=[readiness_block],
                    )
                )
                continue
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
                effective_server_permission_ceiling(run.permission_profile, server),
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
                        permission_profile=permission.effective_profile,
                        requires_approval=permission.requires_approval,
                        hard_confirmations=list(permission.hard_confirmations),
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
            candidates.append(
                SchedulerDecision(
                    shard_id=shard.id,
                    decision=decision,
                    server_id=server.id,
                    score=score,
                    permission_profile=permission.effective_profile,
                    requires_approval=permission.requires_approval,
                    hard_confirmations=list(permission.hard_confirmations),
                    reasons=reasons,
                )
            )
        if candidates:
            candidates.sort(key=lambda row: row.score, reverse=True)
            selected = candidates[0]
            decisions.append(selected)
            if selected.decision in {"ready", "ask"} and selected.server_id:
                reserved_slots[selected.server_id] = reserved_slots.get(selected.server_id, 0) + 1
        else:
            reason = "no enabled server" if not enabled_servers else "no eligible server"
            unique_blocks = sorted(set(hold_reasons or [reason]))
            decisions.append(SchedulerDecision(shard_id=shard.id, decision="hold", blocking_reasons=unique_blocks))
    return decisions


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
    if snapshot.probe_status == "partial":
        blocks.append("resource probe is partial")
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


def build_research_project_memory(
    *,
    project: ResearchProject,
    runs: list[ResearchRun],
    shards: list[ResearchShard],
    messages_by_run: dict[str, list[dict[str, Any]]],
    events: list[ProjectEvent],
    dataset_plans: list[DatasetPlan],
    readiness: list[ServerReadiness],
    resource_snapshots: list[ResearchResourceSnapshot],
    actions: list[ResearchAction] | None = None,
) -> dict[str, Any]:
    run_by_id = {run.id: run for run in runs}
    snapshot_by_server = {snapshot.server_id: snapshot for snapshot in resource_snapshots}
    dispatch_ledger = [_dispatch_memory_row(shard, run_by_id.get(shard.run_id)) for shard in sorted(shards, key=lambda row: row.created_at)]
    action_rows = sorted(actions or [], key=lambda row: row.created_at)
    artifact_events = [event for event in events if event.type == "artifact_collected"]
    analysis_events = [event for event in events if event.type == "analysis_created"]
    completion_events = [event for event in events if event.type in {"shard_completed", "shard_failed"}]
    completion_event_by_shard = {event.subject_id: event for event in completion_events if event.subject_id}
    finished_shards = [
        shard
        for shard in shards
        if shard.status in {"completed", "failed"} and shard.artifact_status in {"not_collected", "failed", "partial"}
    ]
    recent_messages = []
    for run_id, rows in messages_by_run.items():
        for row in rows[-20:]:
            if isinstance(row, dict):
                recent_messages.append(
                    {
                        "run_id": run_id,
                        "role": _text(row.get("role"), ""),
                        "text": _text(row.get("text"), ""),
                        "created_at": _text(row.get("created_at"), ""),
                    }
                )
    recent_messages = sorted(recent_messages, key=lambda row: row.get("created_at") or "")[-20:]
    server_memory = []
    for row in readiness:
        snapshot = snapshot_by_server.get(row.server_id)
        server_memory.append(
            {
                "server_id": row.server_id,
                "remote_workspace": row.remote_workspace,
                "readiness_status": row.status,
                "code_status": row.code_status,
                "data_status": row.data_status,
                "env_status": row.env_status,
                "smoke_status": row.smoke_status,
                "last_setup_shard_id": row.last_setup_shard_id,
                "last_error": row.last_error,
                "online": snapshot.online if snapshot else None,
                "disk_free_gb": snapshot.disk_free_gb if snapshot else None,
                "gpu_summary": _gpu_summary(snapshot) if snapshot else "",
                "probe_status": snapshot.probe_status if snapshot else "unknown",
                "updated_at": row.updated_at,
            }
        )
    resource_planning = _resource_planning_context(readiness, resource_snapshots)
    artifact_memory = []
    for event in artifact_events[-50:]:
        payload = event.payload if isinstance(event.payload, dict) else {}
        artifact_memory.append(
            {
                "event_id": event.id,
                "run_id": event.run_id,
                "shard_id": event.subject_id,
                "artifact_status": _text(payload.get("artifact_status"), ""),
                "collected_count": payload.get("collected_count"),
                "skipped_count": payload.get("skipped_count"),
                "error": _optional_text(payload.get("error")),
                "created_at": event.created_at,
            }
        )
    analysis_memory = []
    for event in analysis_events[-50:]:
        payload = event.payload if isinstance(event.payload, dict) else {}
        artifact_paths = payload.get("artifact_paths")
        analysis_memory.append(
            {
                "event_id": event.id,
                "run_id": event.run_id,
                "shard_id": event.subject_id,
                "summary": _text(payload.get("summary"), ""),
                "artifact_paths": _text_list(artifact_paths),
                "result_to_claim": payload.get("result_to_claim") if isinstance(payload.get("result_to_claim"), dict) else {},
                "iteration_policy": payload.get("iteration_policy") if isinstance(payload.get("iteration_policy"), dict) else {},
                "next_recommendation": _text(payload.get("next_recommendation"), ""),
                "created_at": event.created_at,
            }
        )
    completion_memory = []

    def completion_sort_key(shard: ResearchShard) -> tuple[str, str]:
        event = completion_event_by_shard.get(shard.id)
        return (event.created_at if event else shard.updated_at, shard.id)

    for shard in sorted(finished_shards, key=completion_sort_key, reverse=True)[:50]:
        event = completion_event_by_shard.get(shard.id)
        payload = event.payload if event and isinstance(event.payload, dict) else {}
        completion_memory.append(
            {
                "run_id": shard.run_id,
                "shard_id": shard.id,
                "title": shard.title,
                "phase": shard.phase,
                "status": shard.status,
                "server_id": shard.server_id,
                "screen_session": shard.screen_session,
                "remote_cwd": shard.remote_cwd,
                "artifact_status": shard.artifact_status,
                "needs_collection": shard.artifact_status in {"not_collected", "failed", "partial"},
                "last_error": shard.last_error,
                "last_event": _optional_text(payload.get("last_event")),
                "last_response": _optional_text(payload.get("last_response")),
                "event_id": event.id if event else None,
                "event_source": event.source if event else None,
                "event_created_at": event.created_at if event else None,
                "updated_at": shard.updated_at,
            }
        )
    return {
        "project": project.to_dict(),
        "summary": {
            "active_run_id": project.active_run_id,
            "memory_summary": project.memory_summary,
            "runs": len(runs),
            "shards": len(shards),
            "completed_shards": sum(1 for shard in shards if shard.status == "completed"),
            "failed_shards": sum(1 for shard in shards if shard.status == "failed"),
            "ready_servers": sum(1 for row in readiness if row.status == "ready"),
            "blocked_shards": sum(1 for shard in shards if shard.status == "blocked"),
            "collected_artifacts": sum(1 for shard in shards if shard.artifact_status == "collected"),
            "pending_artifact_collections": len(finished_shards),
            "dataset_plans": len(dataset_plans),
            "pending_actions": sum(1 for action in action_rows if action.status == "pending"),
            "completed_actions": sum(1 for action in action_rows if action.status == "completed"),
            "analysis_reports": len(analysis_events),
            "recent_events": len(events),
        },
        "recent_messages": recent_messages,
        "dispatch_ledger": dispatch_ledger,
        "server_memory": server_memory,
        "resource_planning": resource_planning,
        "dataset_memory": [
            {
                "id": plan.id,
                "label": plan.label,
                "source_type": plan.source_type,
                "target_path": plan.target_path,
                "check_command": plan.check_command,
                "estimated_size_gb": plan.estimated_size_gb,
                "requires_secret": plan.requires_secret,
                "notes": plan.notes,
                "updated_at": plan.updated_at,
            }
            for plan in dataset_plans
        ],
        "artifact_memory": artifact_memory,
        "analysis_memory": analysis_memory,
        "completion_memory": completion_memory,
        "action_ledger": [
            {
                "id": action.id,
                "run_id": action.run_id,
                "action": action.action,
                "title": action.title,
                "status": action.status,
                "safe_auto": action.safe_auto,
                "requires_confirmation": action.requires_confirmation,
                "server_id": action.server_id,
                "shard_id": action.shard_id,
                "reason": action.reason,
                "error": action.error,
                "overnight_attempt_id": action.payload.get("overnight_attempt_id"),
                "created_at": action.created_at,
                "updated_at": action.updated_at,
                "completed_at": action.completed_at,
            }
            for action in action_rows[-50:]
        ],
        "recent_events": [event.to_dict() for event in events[-20:]],
    }


def _resource_planning_context(
    readiness: list[ServerReadiness],
    resource_snapshots: list[ResearchResourceSnapshot],
) -> dict[str, Any]:
    snapshot_by_server = {snapshot.server_id: snapshot for snapshot in resource_snapshots}
    ready_servers: list[dict[str, Any]] = []
    blocked_servers: list[dict[str, Any]] = []
    unknown_servers: list[dict[str, Any]] = []
    for row in readiness:
        snapshot = snapshot_by_server.get(row.server_id)
        entry = {
            "server_id": row.server_id,
            "remote_workspace": row.remote_workspace,
            "readiness_status": row.status,
            "code_status": row.code_status,
            "data_status": row.data_status,
            "env_status": row.env_status,
            "smoke_status": row.smoke_status,
            "online": snapshot.online if snapshot else None,
            "probe_status": snapshot.probe_status if snapshot else "unknown",
            "disk_free_gb": snapshot.disk_free_gb if snapshot else None,
            "gpu_summary": _gpu_summary(snapshot),
            "best_free_vram_gb": _best_free_vram_gb(snapshot),
            "active_research_shards": snapshot.active_research_shards if snapshot else None,
            "blocking_reason": row.last_error,
            "last_setup_shard_id": row.last_setup_shard_id,
            "updated_at": row.updated_at,
        }
        if row.status == "ready" and snapshot is not None and snapshot.online and snapshot.remote_cwd_ok and snapshot.probe_status == "ok":
            ready_servers.append(entry)
        elif row.status not in {"ready", "unknown"}:
            blocked_servers.append(entry)
        elif row.status == "unknown" or snapshot is None or snapshot.probe_status == "unknown":
            unknown_servers.append(entry)
        else:
            blocked_servers.append(entry)
    ready_servers.sort(key=lambda row: ((row.get("best_free_vram_gb") or 0), (row.get("disk_free_gb") or 0)), reverse=True)
    return {
        "guidance": (
            "Prefer ready_servers for concrete follow-up shard server_id assignments. "
            "Use blocked_servers to plan repair_readiness or prepare_server actions before experiments. "
            "Leave server_id empty when resource fit is unclear so CliDeck scheduling can decide after probing."
        ),
        "ready_servers": ready_servers,
        "blocked_servers": blocked_servers,
        "unknown_servers": unknown_servers,
    }


def _best_free_vram_gb(snapshot: ResearchResourceSnapshot | None) -> int | None:
    if snapshot is None or not snapshot.gpus:
        return None
    return max(int((gpu.memory_free_mb or 0) / 1024) for gpu in snapshot.gpus)


def build_aris_workflow_state(
    *,
    project: ResearchProject,
    run: ResearchRun | None,
    shards: list[ResearchShard],
    events: list[ProjectEvent],
    analysis_memory: list[dict[str, Any]] | None,
    loop_status: dict[str, Any] | None,
) -> dict[str, Any]:
    loop_stage = _text((loop_status or {}).get("stage"), "")
    shard_phases = {shard.phase for shard in shards if shard.phase}
    event_types = {event.type for event in events}
    analyzed = bool(analysis_memory)
    active = any(shard.status in ACTIVE_SHARD_STATUSES for shard in shards)
    collected_unanalyzed = any(
        shard.artifact_status == "collected"
        and shard.status in {"completed", "collected"}
        and not any(isinstance(row, dict) and row.get("shard_id") == shard.id for row in analysis_memory or [])
        for shard in shards
    )
    finished_uncollected = any(
        shard.status in {"completed", "failed"} and shard.artifact_status in {"not_collected", "failed", "partial"}
        for shard in shards
    )
    blocking_uncollected = any(
        shard.status in {"completed", "failed"} and shard.artifact_status in {"not_collected", "partial"}
        for shard in shards
    )

    if "experiment_plan" in shard_phases and loop_stage in {"server_readiness", "resource_probe", "dispatch_review", "experiment_planning"}:
        workflow = "experiment_plan"
        phase = "experiment_plan"
        gate = "prepare_servers" if loop_stage == "server_readiness" else "schedule_or_prepare"
        deliverables = ["refine-logs/EXPERIMENT_PLAN.md", "refine-logs/EXPERIMENT_TRACKER.md"]
    elif loop_stage in {"workspace_setup", "code_snapshot", "server_setup", "server_readiness", "resource_probe"}:
        workflow = "reproduction"
        phase = {
            "workspace_setup": "paper_understanding",
            "code_snapshot": "baseline_reproduction",
            "server_setup": "server_setup",
            "server_readiness": "environment_readiness",
            "resource_probe": "resource_probe",
        }.get(loop_stage, "baseline_reproduction")
        gate = {
            "workspace_setup": "bind_workspace",
            "code_snapshot": "create_code_snapshot",
            "server_setup": "configure_servers",
            "server_readiness": "prepare_servers",
            "resource_probe": "probe_resources",
        }.get(loop_stage, "prepare_reproduction")
        deliverables = ["RESEARCH_BRIEF.md", "reproduction/BASELINE_NOTES.md"]
    elif loop_stage in {"running_experiments"} or active:
        workflow = "execution"
        phase = "monitor_experiment"
        gate = "wait_for_completion"
        deliverables = ["runs/EXPERIMENT_TRACKER.md", "results/raw_artifacts/"]
    elif loop_stage in {"collect_results"} or blocking_uncollected or (finished_uncollected and not collected_unanalyzed and not analyzed):
        workflow = "execution"
        phase = "collect_artifacts"
        gate = "collect_results"
        deliverables = ["artifact-manifest.json", "results/raw_artifacts/"]
    elif loop_stage in {"analyze_results"} or collected_unanalyzed:
        workflow = "analysis"
        phase = "analyze_results"
        gate = "create_analysis"
        deliverables = ["analysis/RESULT_ANALYSIS.md", "analysis/METRICS_TABLE.md"]
    elif loop_stage in {"plan_followups"} or analyzed or "analysis_created" in event_types:
        workflow = "followup"
        phase = "result_to_claim"
        gate = "plan_next_round"
        deliverables = ["analysis/RESULT_TO_CLAIM.md", "refine-logs/NEXT_EXPERIMENT_PLAN.md"]
    elif "experiment_plan" in shard_phases:
        workflow = "experiment_plan"
        phase = "experiment_plan"
        gate = "prepare_servers"
        deliverables = ["refine-logs/EXPERIMENT_PLAN.md", "refine-logs/EXPERIMENT_TRACKER.md"]
    elif shards:
        workflow = "experiment_plan"
        phase = "experiment_bridge"
        gate = "schedule_or_prepare"
        deliverables = ["refine-logs/EXPERIMENT_TRACKER.md"]
    else:
        workflow = "idea_discovery"
        phase = "idea_discovery"
        gate = "generate_research_plan"
        deliverables = ["idea-stage/IDEA_REPORT.md", "refine-logs/FINAL_PROPOSAL.md", "refine-logs/EXPERIMENT_PLAN.md"]

    return {
        "workflow": workflow,
        "phase": phase,
        "gate": gate,
        "stage": loop_stage or phase,
        "expected_deliverables": deliverables,
        "evidence": {
            "project_id": project.id,
            "run_id": run.id if run else project.active_run_id,
            "loop_stage": loop_stage,
            "shards": len(shards),
            "shard_phases": sorted(shard_phases),
            "active_shards": sum(1 for shard in shards if shard.status in ACTIVE_SHARD_STATUSES),
            "finished_uncollected": int(finished_uncollected),
            "collected_unanalyzed": int(collected_unanalyzed),
            "analysis_reports": len(analysis_memory or []),
        },
    }


def build_research_loop_engine(
    *,
    project: ResearchProject,
    run: ResearchRun | None,
    shards: list[ResearchShard],
    aris_workflow: dict[str, Any] | None,
    loop_status: dict[str, Any] | None,
    analysis_memory: list[dict[str, Any]] | None,
    pending_actions: list[ResearchAction] | None,
) -> dict[str, Any]:
    workflow = aris_workflow if isinstance(aris_workflow, dict) else {}
    gate = _text(workflow.get("gate"), "")
    phase = _text(workflow.get("phase"), "")
    workflow_name = _text(workflow.get("workflow"), "")
    latest_analysis = _latest_analysis_memory_row(analysis_memory or [])
    result_to_claim = latest_analysis.get("result_to_claim") if isinstance(latest_analysis.get("result_to_claim"), dict) else {}
    iteration_policy = latest_analysis.get("iteration_policy") if isinstance(latest_analysis.get("iteration_policy"), dict) else {}
    pending_by_key = {
        _action_dedupe_key(action.action, action.server_id, action.shard_id): action
        for action in pending_actions or []
        if action.status == "pending"
    }
    blocked_by_pending: list[dict[str, Any]] = []
    standard_actions: list[dict[str, Any]] = []

    def add_intent(
        action: str,
        title: str,
        reason: str,
        *,
        server_id: str | None = None,
        shard_id: str | None = None,
        risk: str = "low",
        safe_auto: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> None:
        key = _action_dedupe_key(action, server_id, shard_id)
        pending = pending_by_key.get(key)
        if pending is not None:
            blocked_by_pending.append(
                {
                    "action": pending.action,
                    "action_id": pending.id,
                    "title": pending.title,
                    "server_id": pending.server_id,
                    "shard_id": pending.shard_id,
                    "status": pending.status,
                }
            )
            return
        payload = {
            "action": action,
            "title": title,
            "reason": reason,
            "safe_auto": safe_auto,
            "requires_confirmation": True,
            "risk": risk,
            "server_id": server_id,
            "shard_id": shard_id,
            "source": "gate_router",
            "workflow_gate": gate,
            "workflow_phase": phase,
            "workflow": workflow_name,
        }
        if extra:
            payload.update(extra)
            payload["payload"] = extra
        standard_actions.append(payload)

    for recommendation in _loop_engine_recommendations(gate, loop_status, latest_analysis, result_to_claim, iteration_policy):
        add_intent(
            recommendation["action"],
            recommendation["title"],
            recommendation["reason"],
            server_id=recommendation.get("server_id"),
            shard_id=recommendation.get("shard_id"),
            risk=recommendation.get("risk", "low"),
            safe_auto=bool(recommendation.get("safe_auto") is True),
            extra=recommendation.get("extra") if isinstance(recommendation.get("extra"), dict) else None,
        )

    return {
        "gate": gate,
        "phase": phase,
        "workflow": workflow_name,
        "standard_actions": standard_actions,
        "blocked_by_pending": blocked_by_pending,
        "result_to_claim": result_to_claim,
        "iteration_policy": iteration_policy,
        "evidence": {
            "project_id": project.id,
            "run_id": run.id if run else project.active_run_id,
            "shards": len(shards),
            "analysis_event_id": latest_analysis.get("event_id"),
            "analysis_shard_id": latest_analysis.get("shard_id"),
            "loop_stage": _text((loop_status or {}).get("stage"), ""),
        },
    }


def _loop_engine_recommendations(
    gate: str,
    loop_status: dict[str, Any] | None,
    latest_analysis: dict[str, Any],
    result_to_claim: dict[str, Any],
    iteration_policy: dict[str, Any],
) -> list[dict[str, Any]]:
    supported_gates = {
        "prepare_servers",
        "probe_resources",
        "schedule_or_prepare",
        "wait_for_completion",
        "collect_results",
        "create_analysis",
        "plan_next_round",
    }
    if gate not in supported_gates:
        return []
    allowed_by_gate = {
        "prepare_servers": {"prepare_server", "repair_readiness"},
        "probe_resources": {"probe_resources"},
        "schedule_or_prepare": {"schedule", "prepare_server", "repair_readiness", "probe_resources"},
        "wait_for_completion": {"monitor"},
        "collect_results": {"collect_artifacts"},
        "create_analysis": {"analyze_results"},
        "plan_next_round": {"plan_followups"},
    }
    allowed_actions = allowed_by_gate.get(gate, set())
    rows = []
    recommended = (loop_status or {}).get("recommended_actions")
    saw_recommendations = False
    if isinstance(recommended, list):
        for row in recommended:
            if isinstance(row, dict):
                saw_recommendations = True
                normalized = _normalize_loop_action(_text(row.get("action"), ""))
                if normalized in allowed_actions:
                    rows.append(
                        {
                            "action": normalized,
                            "title": _text(row.get("title"), _next_action_title(normalized)),
                            "reason": _text(row.get("reason"), f"{gate} is ready for {normalized}"),
                            "server_id": _optional_text(row.get("server_id")),
                            "shard_id": _optional_text(row.get("shard_id")),
                        }
                    )
    if saw_recommendations and not rows:
        return []
    if not rows:
        fallback_action = {
            "prepare_servers": "prepare_server",
            "probe_resources": "probe_resources",
            "schedule_or_prepare": "schedule",
            "wait_for_completion": "monitor",
            "collect_results": "collect_artifacts",
            "create_analysis": "analyze_results",
            "plan_next_round": "plan_followups",
        }.get(gate)
        if fallback_action:
            rows.append(
                {
                    "action": fallback_action,
                    "title": _next_action_title(fallback_action),
                    "reason": f"{gate} is the current ARIS workflow gate",
                    "server_id": None,
                    "shard_id": _optional_text(latest_analysis.get("shard_id")) if fallback_action == "plan_followups" else None,
                }
            )
    for row in rows:
        row["risk"] = "medium" if row["action"] in {"prepare_server", "schedule", "collect_artifacts", "plan_followups"} else "low"
        row["safe_auto"] = row["action"] in {"probe_resources", "monitor"}
        if gate == "plan_next_round":
            row["extra"] = {
                "result_to_claim": result_to_claim,
                "iteration_policy": iteration_policy,
            }
    return rows


def _normalize_loop_action(action: str) -> str:
    return {
        "monitor_running": "monitor",
        "review_dispatch": "schedule",
        "check_server_resources": "probe_resources",
    }.get(action, action)


def _latest_analysis_memory_row(rows: list[dict[str, Any]]) -> dict[str, Any]:
    for row in reversed(rows):
        if isinstance(row, dict):
            return row
    return {}


def _action_dedupe_key(action: str, server_id: str | None, shard_id: str | None) -> tuple[str, str, str]:
    return (_text(action, ""), server_id or "", shard_id or "")


def build_research_loop_status(
    *,
    project: ResearchProject,
    run: ResearchRun | None,
    workspace: LocalWorkspace | None,
    code_snapshot: CodeSnapshot | None,
    dataset_plans: list[DatasetPlan],
    readiness: list[ServerReadiness],
    shards: list[ResearchShard],
    servers: list[ResearchServer],
    next_actions: list[dict[str, Any]],
    resource_bindings: list[ProjectServerBinding] | None = None,
    analysis_memory: list[dict[str, Any]] | None = None,
    pending_actions: list[ResearchAction] | None = None,
) -> dict[str, Any]:
    enabled_servers = [server for server in servers if server.enabled]
    enabled_server_ids = {server.id for server in enabled_servers}
    existing_code_bindings = [
        binding
        for binding in resource_bindings or []
        if binding.server_id in enabled_server_ids
        and binding.status == "accepted"
        and binding.code_mode == "reuse_existing"
        and bool(binding.code_path)
    ]
    existing_server_code = bool(existing_code_bindings)
    ready_servers = [row for row in readiness if row.status == "ready"]
    active_shards = [shard for shard in shards if shard.status in ACTIVE_SHARD_STATUSES]
    finished_uncollected = [
        shard
        for shard in shards
        if shard.status in {"completed", "failed"} and shard.artifact_status in {"not_collected", "failed", "partial"}
    ]
    blocking_uncollected = [
        shard
        for shard in shards
        if shard.status in {"completed", "failed"} and shard.artifact_status in {"not_collected", "partial"}
    ]
    analyzed_shard_ids = {
        str(row.get("shard_id"))
        for row in analysis_memory or []
        if isinstance(row, dict) and row.get("shard_id")
    }
    collected_unanalyzed = [
        shard
        for shard in shards
        if shard.status in {"completed", "collected"} and shard.artifact_status == "collected" and shard.id not in analyzed_shard_ids
    ]
    action_target_counts = {
        "monitor": len(active_shards),
        "collect_artifacts": len(finished_uncollected),
        "analyze_results": len(collected_unanalyzed),
        "plan_followups": len([shard for shard in shards if shard.id in analyzed_shard_ids]),
        "prepare_server": len([server for server in enabled_servers if all(row.server_id != server.id for row in readiness)]),
        "probe_resources": len(enabled_servers),
        "schedule": len([row for row in next_actions if isinstance(row, dict) and row.get("action") in {"review_dispatch", "schedule"}]),
    }
    next_action_names = [str(row.get("action") or "") for row in next_actions if isinstance(row, dict)]
    evidence = {
        "project_id": project.id,
        "run_id": run.id if run else project.active_run_id,
        "workspace_bound": workspace is not None,
        "workspace_error": workspace.inspection_error if workspace else None,
        "code_snapshot_id": code_snapshot.id if code_snapshot else None,
        "code_source": "existing_server_binding" if existing_server_code else "code_snapshot" if code_snapshot else None,
        "existing_code_bindings": len(existing_code_bindings),
        "dataset_plans": len(dataset_plans),
        "enabled_servers": len(enabled_servers),
        "ready_servers": len(ready_servers),
        "shards": len(shards),
        "active_shards": len(active_shards),
        "finished_uncollected_shards": len(finished_uncollected),
        "collected_unanalyzed_shards": len(collected_unanalyzed),
        "analysis_reports": len(analysis_memory or []),
        "next_actions": next_action_names,
    }

    pending_by_key = {
        (action.action, action.server_id or "", action.shard_id or ""): action
        for action in pending_actions or []
        if action.status == "pending"
    }

    def attach_pending_confirmation(action: dict[str, Any]) -> dict[str, Any]:
        if action.get("confirm_action_id"):
            return action
        action_name = _text(action.get("action"), "")
        server_id = _optional_text(action.get("server_id")) or ""
        shard_id = _optional_text(action.get("shard_id")) or ""
        candidate_keys = [(action_name, server_id, shard_id)]
        if shard_id:
            candidate_keys.append((action_name, "", shard_id))
            if action_target_counts.get(action_name) == 1:
                candidate_keys.append((action_name, "", ""))
        elif server_id:
            candidate_keys.append((action_name, server_id, ""))
            if action_target_counts.get(action_name) == 1:
                candidate_keys.append((action_name, "", ""))
        else:
            candidate_keys.append((action_name, "", ""))
        pending = next((pending_by_key.get(key) for key in candidate_keys if pending_by_key.get(key) is not None), None)
        if pending is None:
            return action
        return {
            **action,
            "confirm_action_id": pending.id,
            "confirmable": True,
            "requires_confirmation": pending.requires_confirmation,
            "risk": pending.risk,
        }

    def response(
        stage: str,
        stage_reason: str,
        blocked_by: list[str],
        recommended_actions: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return {
            "stage": stage,
            "stage_reason": stage_reason,
            "blocked_by": blocked_by,
            "recommended_actions": [attach_pending_confirmation(action) for action in recommended_actions],
            "evidence": evidence,
        }

    def first_matching_actions(*action_names: str) -> list[dict[str, Any]]:
        names = set(action_names)
        return [
            _loop_recommendation_from_next_action(row)
            for row in next_actions
            if isinstance(row, dict) and row.get("action") in names
        ]

    if run is None:
        return response(
            "project_intake",
            "Start or resume a research run before orchestration can continue.",
            ["run"],
            [_loop_recommendation("continue_chat", "Continue the research conversation", "describe the paper, repo, reproduction target, or idea direction")],
        )
    if workspace is None:
        return response(
            "workspace_setup",
            "Bind and inspect the local reproduction workspace before preparing remote workers.",
            ["workspace"],
            [_loop_recommendation("inspect_workspace", "Inspect local workspace", "bind or inspect the local project root for this research project")],
        )
    if (workspace.inspection_error or not workspace.git_remote or not workspace.git_commit) and not existing_server_code:
        reason = workspace.inspection_error or "workspace is missing git remote or commit information"
        return response(
            "workspace_setup",
            "Resolve the local workspace inspection before creating a reproducible code snapshot.",
            ["workspace"],
            [_loop_recommendation("inspect_workspace", "Inspect local workspace", reason)],
        )
    if code_snapshot is None and not existing_server_code:
        return response(
            "code_snapshot",
            "Create a code snapshot so remote workers know the exact reproduction state.",
            ["code_snapshot"],
            [_loop_recommendation("create_code_snapshot", "Create code snapshot", "capture the current git commit or patch before server preparation")],
        )
    if not enabled_servers:
        return response(
            "server_setup",
            "Add or enable at least one research server before scheduling experiments.",
            ["research_servers"],
            [_loop_recommendation("configure_server", "Add or enable a research server", "no enabled research servers are available")],
        )

    if active_shards or first_matching_actions("monitor_running", "monitor"):
        recommendations = first_matching_actions("monitor_running", "monitor") or [
            _loop_recommendation("monitor", "Monitor running research jobs", f"{active_shards[0].id} is {active_shards[0].status}")
        ]
        return response(
            "running_experiments",
            "Remote research work is active; monitor before collecting or planning follow-ups.",
            [],
            recommendations,
        )
    if blocking_uncollected:
        recommendations = first_matching_actions("collect_artifacts") or [
            _loop_recommendation("collect_artifacts", "Collect shard artifacts", f"{blocking_uncollected[0].id} finished and needs artifact collection")
        ]
        return response(
            "collect_results",
            "Finished shards have artifacts that should be collected before analysis.",
            ["artifacts"],
            recommendations,
        )
    if collected_unanalyzed or first_matching_actions("analyze_results"):
        recommendations = first_matching_actions("analyze_results") or [
            _loop_recommendation("analyze_results", "Analyze collected results", f"{collected_unanalyzed[0].id} has collected artifacts")
        ]
        return response(
            "analyze_results",
            "Collected artifacts are ready for ARIS-style result analysis.",
            [],
            recommendations,
        )
    followup_actions = first_matching_actions("plan_followups")
    followup_source_ids = {
        action["shard_id"]
        for action in followup_actions
        if isinstance(action.get("shard_id"), str) and action.get("shard_id")
    }
    latest_analysis_shard_id = _optional_text(_latest_analysis_memory_row(analysis_memory or []).get("shard_id"))
    if latest_analysis_shard_id:
        followup_source_ids.add(latest_analysis_shard_id)
    followups_already_planned = bool(
        followup_source_ids
        and any(followup_source_ids.intersection(shard.depends_on) for shard in shards)
    )
    if (analysis_memory or followup_actions) and shards and not followups_already_planned:
        recommendations = followup_actions or [
            _loop_recommendation("plan_followups", "Plan follow-up experiments", "analysis memory is ready for the next research iteration")
        ]
        return response(
            "plan_followups",
            "Analysis exists; plan the next experiment or ablation round before scheduling more work.",
            [],
            recommendations,
        )
    readiness_actions = first_matching_actions("prepare_server", "repair_readiness")
    if readiness_actions or any(shard_requires_server_readiness(shard) for shard in shards) and not ready_servers:
        return response(
            "server_readiness",
            "Remote servers need project readiness checks before experiment dispatch.",
            ["server_readiness"],
            readiness_actions or [_loop_recommendation("prepare_server", "Prepare server for this project", "server readiness is unknown")],
        )
    probe_actions = first_matching_actions("probe_resources", "check_server_resources")
    if probe_actions:
        return response(
            "resource_probe",
            "Fresh server resource information is needed before scheduling.",
            ["resource_snapshot"],
            probe_actions,
        )
    dispatch_actions = first_matching_actions("review_dispatch", "schedule")
    if dispatch_actions:
        return response(
            "dispatch_review",
            "Schedulable shards are waiting for dispatch review and permission confirmation.",
            [],
            dispatch_actions,
        )
    if finished_uncollected or first_matching_actions("collect_artifacts"):
        recommendations = first_matching_actions("collect_artifacts") or [
            _loop_recommendation("collect_artifacts", "Collect shard artifacts", f"{finished_uncollected[0].id} artifact collection can be retried")
        ]
        return response(
            "collect_results",
            "Artifact collection failed previously and can be retried before further planning.",
            ["artifacts"],
            recommendations,
        )
    if not shards:
        return response(
            "experiment_planning",
            "Plan baseline reproduction or idea-discovery shards before scheduling remote work.",
            ["research_plan"],
            first_matching_actions("continue_planning") or [_loop_recommendation("continue_planning", "Continue project planning", "no research shards have been planned yet")],
        )
    return response(
        "continue_research",
        "No blocking closed-loop action is pending; continue the project conversation or refine the next research question.",
        [],
        first_matching_actions("continue_chat") or [_loop_recommendation("continue_chat", "Continue the research conversation", "no immediate orchestration action is pending")],
    )


def _loop_recommendation_from_next_action(action: dict[str, Any]) -> dict[str, Any]:
    raw_action = _text(action.get("action"), "continue_chat")
    normalized = {
        "monitor_running": "monitor",
        "review_dispatch": "schedule",
        "check_server_resources": "probe_resources",
    }.get(raw_action, raw_action)
    recommendation = _loop_recommendation(
        normalized,
        _text(action.get("title"), _next_action_title(raw_action)),
        _text(action.get("reason"), ""),
        server_id=_optional_text(action.get("server_id")),
        shard_id=_optional_text(action.get("shard_id")),
    )
    confirm_action_id = _optional_text(action.get("confirm_action_id"))
    if confirm_action_id:
        recommendation["confirm_action_id"] = confirm_action_id
        recommendation["confirmable"] = True
        recommendation["requires_confirmation"] = True
    return recommendation


def _loop_recommendation(
    action: str,
    title: str,
    reason: str,
    *,
    server_id: str | None = None,
    shard_id: str | None = None,
) -> dict[str, Any]:
    return {
        "action": action,
        "title": title,
        "reason": reason,
        "server_id": server_id,
        "shard_id": shard_id,
    }


def build_research_next_actions(
    *,
    project: ResearchProject,
    run: ResearchRun | None,
    shards: list[ResearchShard],
    servers: list[ResearchServer],
    resource_snapshots: list[ResearchResourceSnapshot],
    readiness: list[ServerReadiness],
    dispatch_decisions: list[SchedulerDecision],
    analysis_memory: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    enabled_servers = [server for server in servers if server.enabled]
    server_by_id = {server.id: server for server in enabled_servers}
    snapshot_by_server = {snapshot.server_id: snapshot for snapshot in resource_snapshots}
    readiness_by_server = {row.server_id: row for row in readiness}
    shard_by_id = {shard.id: shard for shard in shards}
    analyzed_shard_ids = {
        str(row.get("shard_id"))
        for row in analysis_memory or []
        if isinstance(row, dict) and row.get("shard_id")
    }
    planned_followup_source_ids = {
        dependency_id
        for shard in shards
        for dependency_id in shard.depends_on
    }
    actions: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def add_action(
        action: str,
        *,
        reason: str,
        priority: int,
        server_id: str | None = None,
        shard_id: str | None = None,
        title: str | None = None,
    ) -> None:
        key = (action, server_id or "", shard_id or "")
        if key in seen:
            return
        seen.add(key)
        server = server_by_id.get(server_id or "")
        shard = shard_by_id.get(shard_id or "")
        actions.append(
            {
                "action": action,
                "title": title or _next_action_title(action),
                "priority": priority,
                "server_id": server_id,
                "server_label": server.label if server else None,
                "shard_id": shard_id,
                "shard_title": shard.title if shard else None,
                "reason": reason,
                "project_id": project.id,
                "run_id": run.id if run else project.active_run_id,
            }
        )

    if not enabled_servers:
        add_action(
            "configure_server",
            reason="no enabled research servers are available",
            priority=10,
            title="Add or enable a research server",
        )
    if not shards:
        add_action(
            "continue_planning",
            reason="no research shards have been planned yet",
            priority=30,
            title="Continue project planning",
        )

    for shard in shards:
        if shard.status in {"running", "dispatching", "waiting", "collecting"}:
            add_action(
                "monitor_running",
                shard_id=shard.id,
                server_id=shard.server_id,
                reason=f"{shard.id} is {shard.status}",
                priority=20,
                title="Monitor running shard",
            )
        if shard.status in {"completed", "failed"} and shard.artifact_status in {"not_collected", "partial"}:
            add_action(
                "collect_artifacts",
                shard_id=shard.id,
                server_id=shard.server_id,
                reason=f"{shard.id} finished with artifact status {shard.artifact_status}",
                priority=25,
                title="Collect shard artifacts",
            )
        if (
            shard.artifact_status == "collected"
            and shard.status in {"completed", "collected"}
            and shard.id in analyzed_shard_ids
            and shard.id not in planned_followup_source_ids
        ):
            add_action(
                "plan_followups",
                shard_id=shard.id,
                server_id=shard.server_id,
                reason=f"{shard.id} analysis is ready for follow-up planning",
                priority=34,
                title="Plan follow-up experiments",
            )
        elif (
            shard.artifact_status == "collected"
            and shard.status in {"completed", "collected"}
            and shard.id not in analyzed_shard_ids
        ):
            add_action(
                "analyze_results",
                shard_id=shard.id,
                server_id=shard.server_id,
                reason=f"{shard.id} has collected artifacts ready for analysis and next-step planning",
                priority=35,
                title="Analyze collected results",
            )

    for decision in dispatch_decisions:
        shard = shard_by_id.get(decision.shard_id)
        reason_text = ", ".join([*decision.reasons, *decision.blocking_reasons]).strip()
        if decision.decision in {"ready", "ask"}:
            add_action(
                "review_dispatch",
                shard_id=decision.shard_id,
                server_id=decision.server_id,
                reason=reason_text or f"{decision.shard_id} is schedulable",
                priority=40,
                title="Review dispatch suggestion",
            )
            continue
        if "no fresh resource snapshot" in reason_text:
            target_server_id = decision.server_id or (shard.server_id if shard else None) or _first_enabled_server_id(enabled_servers)
            add_action(
                "probe_resources",
                server_id=target_server_id,
                reason=reason_text,
                priority=50,
                title="Probe live server resources",
            )
            continue
        if "readiness is unknown" in reason_text:
            target_server_id = decision.server_id or (shard.server_id if shard else None)
            add_action(
                "prepare_server",
                shard_id=decision.shard_id,
                server_id=target_server_id,
                reason=reason_text,
                priority=55,
                title="Prepare server for this project",
            )
            continue
        if "readiness is failed" in reason_text or "readiness is stale" in reason_text:
            target_server_id = decision.server_id or (shard.server_id if shard else None)
            add_action(
                "repair_readiness",
                shard_id=decision.shard_id,
                server_id=target_server_id,
                reason=reason_text,
                priority=56,
                title="Repair server readiness",
            )
            continue
        if any(marker in reason_text for marker in ("dependency ", "permission ", "approval", "confirmation")):
            add_action(
                "resolve_gate",
                shard_id=decision.shard_id,
                server_id=decision.server_id,
                reason=reason_text or f"{decision.shard_id} is gated",
                priority=60,
                title="Resolve dispatch gate",
            )
            continue
        if reason_text:
            add_action(
                "check_server_resources",
                shard_id=decision.shard_id,
                server_id=decision.server_id or (shard.server_id if shard else None),
                reason=reason_text,
                priority=70,
                title="Check server resources",
            )

    for server in enabled_servers:
        if server.id not in snapshot_by_server:
            continue
        row = readiness_by_server.get(server.id)
        if row is None:
            if any(shard_requires_server_readiness(shard) for shard in shards if shard.server_id in {None, server.id}):
                add_action(
                    "prepare_server",
                    server_id=server.id,
                    reason=f"server {server.id} has no project readiness record",
                    priority=80,
                    title="Prepare server for this project",
                )
        elif row.status in {"failed", "stale"}:
            add_action(
                "repair_readiness",
                server_id=server.id,
                reason=f"server {server.id} readiness is {row.status}" + (f": {row.last_error}" if row.last_error else ""),
                priority=82,
                title="Repair server readiness",
            )

    if not actions:
        add_action(
            "continue_chat",
            reason="no immediate dispatch, setup, collection, or resource action is pending",
            priority=100,
            title="Continue the research conversation",
        )
    return sorted(actions, key=lambda row: (row["priority"], row.get("action") or ""))


def _next_action_title(action: str) -> str:
    return {
        "configure_server": "Add or enable a research server",
        "continue_planning": "Continue project planning",
        "monitor_running": "Monitor running shard",
        "collect_artifacts": "Collect shard artifacts",
        "analyze_results": "Analyze collected results",
        "plan_followups": "Plan follow-up experiments",
        "review_dispatch": "Review dispatch suggestion",
        "probe_resources": "Probe live server resources",
        "prepare_server": "Prepare server for this project",
        "repair_readiness": "Repair server readiness",
        "resolve_gate": "Resolve dispatch gate",
        "check_server_resources": "Check server resources",
        "continue_chat": "Continue the research conversation",
    }.get(action, action.replace("_", " ").title())


def _first_enabled_server_id(servers: list[ResearchServer]) -> str | None:
    return servers[0].id if servers else None


def _dispatch_memory_row(shard: ResearchShard, run: ResearchRun | None) -> dict[str, Any]:
    return {
        "run_id": shard.run_id,
        "run_title": run.title if run else "",
        "shard_id": shard.id,
        "title": shard.title,
        "phase": shard.phase,
        "status": shard.status,
        "server_id": shard.server_id,
        "remote_cwd": shard.remote_cwd,
        "artifact_status": shard.artifact_status,
        "screen_session": shard.screen_session,
        "depends_on": list(shard.depends_on),
        "expected_artifacts": list(shard.expected_artifacts),
        "last_error": shard.last_error,
        "created_at": shard.created_at,
        "updated_at": shard.updated_at,
    }


def _gpu_summary(snapshot: ResearchResourceSnapshot | None) -> str:
    if snapshot is None or not snapshot.gpus:
        return ""
    parts = []
    for gpu in snapshot.gpus:
        free_gb = int((gpu.memory_free_mb or 0) / 1024)
        total_gb = int((gpu.memory_total_mb or 0) / 1024) if gpu.memory_total_mb else None
        suffix = f"{free_gb}/{total_gb}GB free" if total_gb else f"{free_gb}GB free"
        parts.append(f"{gpu.name or 'GPU'} {suffix}")
    return ", ".join(parts)


def append_research_message(
    run_id: str,
    role: str,
    text: str,
    runs_dir: Path | None = None,
    *,
    message_id: str | None = None,
) -> dict[str, Any]:
    if role not in {"user", "assistant", "system"}:
        raise ValueError("role must be user, assistant, or system")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must be a non-empty string")
    path = _conversation_path(run_id, runs_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(message_id, str) and message_id:
        for existing in load_research_messages(run_id, runs_dir):
            if existing.get("id") == message_id:
                return existing
    row = {"created_at": now_iso(), "role": role, "text": text}
    if isinstance(message_id, str) and message_id:
        row["id"] = message_id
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


def project_event_id() -> str:
    return f"evt-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 100000:05d}"


def plan_patch_id() -> str:
    return f"patch-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 100000:05d}"


def research_action_id(action: str, project_id: str) -> str:
    return f"act-{slugify(action, 'action')}-{slugify(project_id, 'project')}-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 100000:05d}"


def workspace_id(project_id: str) -> str:
    normalized_project_id = _required_text(project_id, "project_id")
    slug = slugify(normalized_project_id, "project")
    if slug == normalized_project_id:
        return f"ws-{slug}"
    digest = hashlib.sha256(normalized_project_id.encode("utf-8")).hexdigest()[:8]
    return f"ws-{slug}-{digest}"


def code_snapshot_id(project_id: str) -> str:
    return f"snap-{slugify(project_id, 'project')}-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 100000:05d}"


def code_snapshot_patch_relative_dir(project_id: str) -> Path:
    return Path("projects") / slugify(_required_text(project_id, "project_id"), "project") / "patches"


def code_snapshot_managed_relative_dir(project_id: str) -> Path:
    return Path("projects") / slugify(_required_text(project_id, "project_id"), "project") / "snapshots"


def dataset_plan_id(project_id: str, label: str) -> str:
    return f"data-{slugify(project_id, 'project')}-{slugify(label, 'dataset')}-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 100000:05d}"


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


def _run_git_bytes(root: Path, args: list[str]) -> bytes:
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        timeout=10,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or b"git command failed").decode("utf-8", errors="replace").strip()
        raise ValueError(detail)
    return result.stdout


def _git_status_has_untracked_files(status: str) -> bool:
    return any(line.startswith("??") for line in status.splitlines())


def inspect_workspace_path(project_id: str, local_root: str) -> LocalWorkspace:
    normalized_project_id = _required_text(project_id, "project_id")
    root_text = _required_text(local_root, "local_root")
    root = Path(root_text).expanduser()
    base = LocalWorkspace(
        id=workspace_id(normalized_project_id),
        project_id=normalized_project_id,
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
    normalized_project_id = _required_text(project_id, "project_id")
    policy = _choice(sync_policy, SYNC_POLICIES, "sync_policy")
    if workspace.project_id != normalized_project_id:
        raise ValueError("workspace belongs to a different project")
    fresh_workspace = replace(
        inspect_workspace_path(normalized_project_id, workspace.local_root),
        id=workspace.id,
        project_id=workspace.project_id,
    )
    if fresh_workspace.inspection_error:
        raise ValueError(fresh_workspace.inspection_error)
    if not fresh_workspace.git_remote:
        raise ValueError("workspace has no git remote")
    if not fresh_workspace.git_commit:
        raise ValueError("workspace has no git commit")
    snapshot_id = code_snapshot_id(normalized_project_id)
    dirty_patch_path = None
    dirty_patch_sha256 = None
    if policy == "git_plus_patch" and fresh_workspace.dirty:
        root = Path(fresh_workspace.git_root or fresh_workspace.local_root)
        status = _run_git(root, ["status", "--porcelain"])
        if _git_status_has_untracked_files(status):
            raise ValueError("git_plus_patch cannot capture untracked files")
        patch_bytes = _run_git_bytes(root, ["diff", "--binary", fresh_workspace.git_commit])
        relative_patch_dir = code_snapshot_patch_relative_dir(normalized_project_id)
        target_dir = patches_dir or (RUNS_DIR / relative_patch_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        patch_path = target_dir / f"{snapshot_id}.patch"
        patch_path.write_bytes(patch_bytes)
        dirty_patch_path = (relative_patch_dir / f"{snapshot_id}.patch").as_posix()
        dirty_patch_sha256 = hashlib.sha256(patch_bytes).hexdigest()
    return CodeSnapshot(
        id=snapshot_id,
        project_id=normalized_project_id,
        workspace_id=workspace.id,
        git_remote=fresh_workspace.git_remote,
        branch=fresh_workspace.git_branch,
        commit=fresh_workspace.git_commit,
        dirty_patch_path=dirty_patch_path,
        dirty_patch_sha256=dirty_patch_sha256,
        sync_policy=policy,
        created_by_event_id=created_by_event_id,
    )


MANAGED_SNAPSHOT_EXCLUDED_DIRS = {
    ".cache",
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".tox",
    ".venv",
    "__pycache__",
    "checkpoints",
    "data",
    "datasets",
    "env",
    "node_modules",
    "outputs",
    "runs",
    "venv",
    "wandb",
}


def _git_managed_snapshot_paths(root: Path) -> list[Path] | None:
    try:
        git_root = Path(_run_git(root, ["rev-parse", "--show-toplevel"])).resolve()
        if git_root != root.resolve():
            return None
        output = _run_git_bytes(
            root,
            ["ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        )
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError, ValueError):
        return None

    paths = []
    for raw_path in output.split(b"\0"):
        if not raw_path:
            continue
        relative = Path(raw_path.decode("utf-8"))
        if relative.is_absolute() or ".." in relative.parts:
            continue
        paths.append(relative)
    return sorted(set(paths), key=lambda path: path.as_posix())


def create_managed_code_snapshot(
    project_id: str,
    workspace: LocalWorkspace,
    snapshots_dir: Path,
    *,
    max_file_bytes: int = 64 * 1024 * 1024,
    max_total_bytes: int = 1024 * 1024 * 1024,
    created_by_event_id: str | None = None,
) -> CodeSnapshot:
    normalized_project_id = _required_text(project_id, "project_id")
    if workspace.project_id != normalized_project_id:
        raise ValueError("workspace belongs to a different project")
    root = Path(workspace.local_root).expanduser()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"local_root is not a directory: {root}")
    if max_file_bytes < 1 or max_total_bytes < 1:
        raise ValueError("managed snapshot size limits must be positive")

    included: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    total_bytes = 0

    def include_file(path: Path, relative: str) -> None:
        nonlocal total_bytes
        if path.is_symlink():
            excluded.append({"path": relative, "reason": "symlink"})
            return
        if not path.is_file():
            excluded.append({"path": relative, "reason": "not_regular_file"})
            return
        try:
            size = path.stat().st_size
        except OSError as exc:
            excluded.append({"path": relative, "reason": f"unreadable: {exc}"})
            return
        if size > max_file_bytes:
            excluded.append({"path": relative, "reason": "file_too_large", "size": size})
            return
        total_bytes += size
        if total_bytes > max_total_bytes:
            raise ValueError(f"managed snapshot exceeds total size limit of {max_total_bytes} bytes")
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        included.append({"path": relative, "size": size, "sha256": digest.hexdigest()})

    git_paths = _git_managed_snapshot_paths(root)
    if git_paths is not None:
        for relative_path in git_paths:
            relative = relative_path.as_posix()
            excluded_parent = next(
                (part for part in relative_path.parts[:-1] if part in MANAGED_SNAPSHOT_EXCLUDED_DIRS),
                None,
            )
            if excluded_parent is not None:
                excluded.append({"path": relative, "reason": "excluded_directory"})
                continue
            include_file(root / relative_path, relative)
    else:
        for current_root, directory_names, file_names in os.walk(root, topdown=True, followlinks=False):
            current = Path(current_root)
            kept_directories = []
            for name in sorted(directory_names):
                path = current / name
                relative = path.relative_to(root).as_posix()
                if name in MANAGED_SNAPSHOT_EXCLUDED_DIRS:
                    excluded.append({"path": relative, "reason": "excluded_directory"})
                elif path.is_symlink():
                    excluded.append({"path": relative, "reason": "symlink"})
                else:
                    kept_directories.append(name)
            directory_names[:] = kept_directories
            for name in sorted(file_names):
                path = current / name
                include_file(path, path.relative_to(root).as_posix())

    included.sort(key=lambda row: row["path"])
    excluded.sort(key=lambda row: row["path"])
    content_bytes = json.dumps(included, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("utf-8")
    content_sha256 = hashlib.sha256(content_bytes).hexdigest()
    snapshot_id = code_snapshot_id(normalized_project_id)
    target_dir = snapshots_dir / snapshot_id
    target_dir.mkdir(parents=True, exist_ok=False)
    archive_file = target_dir / "workspace.tar.gz"
    with tarfile.open(archive_file, "w:gz") as archive:
        for row in included:
            archive.add(root / row["path"], arcname=row["path"], recursive=False)
    archive_sha256 = hashlib.sha256(archive_file.read_bytes()).hexdigest()
    relative_dir = code_snapshot_managed_relative_dir(normalized_project_id) / snapshot_id
    manifest = {
        "version": 1,
        "snapshot_id": snapshot_id,
        "project_id": normalized_project_id,
        "content_sha256": content_sha256,
        "archive_sha256": archive_sha256,
        "included_bytes": total_bytes,
        "included": included,
        "excluded": excluded,
        "created_at": now_iso(),
    }
    (target_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return CodeSnapshot(
        id=snapshot_id,
        project_id=normalized_project_id,
        workspace_id=workspace.id,
        source_kind="managed_archive",
        sync_policy="managed_archive",
        manifest_path=(relative_dir / "manifest.json").as_posix(),
        archive_path=(relative_dir / "workspace.tar.gz").as_posix(),
        archive_sha256=archive_sha256,
        content_sha256=content_sha256,
        created_by_event_id=created_by_event_id,
    )


def load_research_projects(path: Path | None = None) -> list[ResearchProject]:
    rows = load_research_state(path).get("projects")
    return [ResearchProject.from_dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def save_research_project(project: ResearchProject, path: Path | None = None) -> ResearchProject:
    target = path or STATE_FILE
    normalized = ResearchProject.from_dict(project.to_dict())
    state = load_research_state(target)
    rows = [row for row in load_research_projects(target) if row.id != normalized.id]
    saved = replace(normalized, updated_at=now_iso())
    rows.append(saved)
    rows.sort(key=lambda row: row.created_at)
    state["projects"] = [row.to_dict() for row in rows]
    state.setdefault("runs", [run.to_dict() for run in load_research_runs(target)])
    state.setdefault("shards", {})
    state.setdefault("events", {})
    state.setdefault("patches", {})
    state.setdefault("workspaces", [workspace.to_dict() for workspace in load_local_workspaces(target)])
    state.setdefault("code_snapshots", [snapshot.to_dict() for snapshot in load_code_snapshots(None, target)])
    state.setdefault("dataset_plans", [plan.to_dict() for plan in load_dataset_plans(None, target)])
    state.setdefault("readiness", [row.to_dict() for row in load_server_readiness(None, target)])
    state.setdefault("actions", {})
    write_research_state(state, target)
    return saved


def load_overnight_policy(path: Path | None = None) -> OvernightPolicy:
    row = load_research_state(path).get("overnight_policy")
    return OvernightPolicy.from_dict(row if isinstance(row, dict) else None)


def save_overnight_policy(policy: OvernightPolicy, path: Path | None = None) -> OvernightPolicy:
    target = path or STATE_FILE
    state = load_research_state(target)
    saved = OvernightPolicy.from_dict(policy.to_dict())
    state["overnight_policy"] = saved.to_dict()
    write_research_state(state, target)
    return saved


def load_overnight_sessions(path: Path | None = None) -> list[OvernightSession]:
    rows = load_research_state(path).get("overnight_sessions")
    sessions = [OvernightSession.from_dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    return sorted(sessions, key=lambda session: session.created_at)


def save_overnight_session(session: OvernightSession, path: Path | None = None) -> OvernightSession:
    target = path or STATE_FILE
    state = load_research_state(target)
    rows = [row for row in load_overnight_sessions(target) if row.id != session.id]
    saved = OvernightSession.from_dict({**session.to_dict(), "updated_at": now_iso()})
    rows.append(saved)
    rows.sort(key=lambda row: row.created_at)
    state["overnight_sessions"] = [row.to_dict() for row in rows]
    state.setdefault("overnight_policy", load_overnight_policy(target).to_dict())
    write_research_state(state, target)
    return saved


def load_local_workspaces(path: Path | None = None) -> list[LocalWorkspace]:
    rows = load_research_state(path).get("workspaces")
    return [LocalWorkspace.from_dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def save_local_workspace(workspace: LocalWorkspace, path: Path | None = None) -> LocalWorkspace:
    target = path or STATE_FILE
    state = load_research_state(target)
    rows = [
        row
        for row in load_local_workspaces(target)
        if not (row.id == workspace.id and row.project_id == workspace.project_id)
    ]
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
    state.setdefault("dataset_plans", [plan.to_dict() for plan in load_dataset_plans(None, target)])
    state.setdefault("readiness", [row.to_dict() for row in load_server_readiness(None, target)])
    state.setdefault("actions", {})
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
    state.setdefault("dataset_plans", [plan.to_dict() for plan in load_dataset_plans(None, target)])
    state.setdefault("readiness", [row.to_dict() for row in load_server_readiness(None, target)])
    state.setdefault("actions", {})
    write_research_state(state, target)
    return saved


def active_code_snapshot_for_project(project: ResearchProject, path: Path | None = None) -> CodeSnapshot | None:
    if not project.active_code_snapshot_id:
        return None
    for snapshot in load_code_snapshots(project.id, path):
        if snapshot.id == project.active_code_snapshot_id:
            return snapshot
    return None


def load_dataset_plans(project_id: str | None = None, path: Path | None = None) -> list[DatasetPlan]:
    rows = load_research_state(path).get("dataset_plans")
    plans = [DatasetPlan.from_dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    if project_id is None:
        return plans
    return [plan for plan in plans if plan.project_id == project_id]


def save_dataset_plan(plan: DatasetPlan, path: Path | None = None) -> DatasetPlan:
    target = path or STATE_FILE
    state = load_research_state(target)
    saved = replace(DatasetPlan.from_dict(plan.to_dict()), updated_at=now_iso())
    rows = [
        row
        for row in load_dataset_plans(None, target)
        if not (row.id == saved.id and row.project_id == saved.project_id)
    ]
    rows.append(saved)
    rows.sort(key=lambda row: row.created_at)
    state["dataset_plans"] = [row.to_dict() for row in rows]
    state.setdefault("projects", [project.to_dict() for project in load_research_projects(target)])
    state.setdefault("runs", [run.to_dict() for run in load_research_runs(target)])
    state.setdefault("shards", {})
    state.setdefault("events", {})
    state.setdefault("patches", {})
    state.setdefault("workspaces", [workspace.to_dict() for workspace in load_local_workspaces(target)])
    state.setdefault("code_snapshots", [snapshot.to_dict() for snapshot in load_code_snapshots(None, target)])
    state.setdefault("readiness", [row.to_dict() for row in load_server_readiness(None, target)])
    state.setdefault("actions", {})
    write_research_state(state, target)
    return saved


def delete_dataset_plan(project_id: str, plan_id: str, path: Path | None = None) -> list[DatasetPlan]:
    target = path or STATE_FILE
    state = load_research_state(target)
    remaining = [
        plan
        for plan in load_dataset_plans(None, target)
        if not (plan.project_id == project_id and plan.id == plan_id)
    ]
    state["dataset_plans"] = [plan.to_dict() for plan in remaining]
    projects: list[dict[str, Any]] = []
    for project in load_research_projects(target):
        if project.id == project_id:
            project = replace(project, dataset_plan_ids=[item for item in project.dataset_plan_ids if item != plan_id])
        projects.append(project.to_dict())
    state["projects"] = projects
    state.setdefault("runs", [run.to_dict() for run in load_research_runs(target)])
    state.setdefault("shards", {})
    state.setdefault("events", {})
    state.setdefault("patches", {})
    state.setdefault("workspaces", [workspace.to_dict() for workspace in load_local_workspaces(target)])
    state.setdefault("code_snapshots", [snapshot.to_dict() for snapshot in load_code_snapshots(None, target)])
    state.setdefault("readiness", [row.to_dict() for row in load_server_readiness(None, target)])
    state.setdefault("actions", {})
    write_research_state(state, target)
    return [plan for plan in remaining if plan.project_id == project_id]


def load_server_readiness(project_id: str | None = None, path: Path | None = None) -> list[ServerReadiness]:
    rows = load_research_state(path).get("readiness")
    readiness = [ServerReadiness.from_dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    if project_id is None:
        return readiness
    return [row for row in readiness if row.project_id == project_id]


def save_server_readiness(readiness: ServerReadiness, path: Path | None = None) -> ServerReadiness:
    target = path or STATE_FILE
    state = load_research_state(target)
    saved = replace(ServerReadiness.from_dict(readiness.to_dict()), updated_at=now_iso())
    rows = [
        row
        for row in load_server_readiness(None, target)
        if not (row.project_id == saved.project_id and row.server_id == saved.server_id)
    ]
    rows.append(saved)
    rows.sort(key=lambda row: (row.project_id, row.server_id))
    state["readiness"] = [row.to_dict() for row in rows]
    state.setdefault("projects", [project.to_dict() for project in load_research_projects(target)])
    state.setdefault("runs", [run.to_dict() for run in load_research_runs(target)])
    state.setdefault("shards", {})
    state.setdefault("events", {})
    state.setdefault("patches", {})
    state.setdefault("workspaces", [workspace.to_dict() for workspace in load_local_workspaces(target)])
    state.setdefault("code_snapshots", [snapshot.to_dict() for snapshot in load_code_snapshots(None, target)])
    state.setdefault("dataset_plans", [plan.to_dict() for plan in load_dataset_plans(None, target)])
    state.setdefault("actions", {})
    write_research_state(state, target)
    return saved


def mark_readiness_stale_for_snapshot(project_id: str, code_snapshot_id: str, path: Path | None = None) -> list[ServerReadiness]:
    target = path or STATE_FILE
    updated: list[ServerReadiness] = []
    for row in load_server_readiness(project_id, target):
        if row.code_snapshot_id and row.code_snapshot_id != code_snapshot_id and row.status != "stale":
            row = replace(
                row,
                status="stale",
                code_status="stale",
                last_error="code snapshot changed; prepare this server again",
            )
        updated.append(save_server_readiness(row, target))
    return updated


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


def orchestration_mode_from_payload(value: Any, fallback: str = "suggest_next") -> str:
    return _choice(_text(value, fallback), ORCHESTRATION_MODES, "orchestration_mode")


def permission_profile_from_payload(value: Any, fallback: str = "ask_before_dispatch") -> str:
    return _permission_profile(_text(value, fallback), "permission_profile")


def infer_chat_action_intents(message: str) -> list[dict[str, Any]]:
    lowered = message.lower()
    specs = [
        {
            "markers": (
                "probe",
                "resources",
                "server status",
                "gpu",
                "vram",
                "disk",
                "看一下服务器",
                "服务器已有资源",
                "服务器资源",
                "资源情况",
                "显存",
                "磁盘",
            ),
            "intent": {
                "action": "probe_resources",
                "title": "Probe live server resources",
                "reason": "user asked to inspect server resources",
                "safe_auto": True,
                "requires_confirmation": True,
            },
        },
        {
            "markers": (
                "prepare server",
                "prepare servers",
                "setup server",
                "setup servers",
                "prepare environment",
                "prepare env",
                "准备服务器",
                "准备环境",
                "配置环境",
            ),
            "intent": {
                "action": "prepare_server",
                "title": "Prepare servers for this project",
                "reason": "user asked to prepare server project environments",
                "safe_auto": False,
                "requires_confirmation": True,
            },
        },
        {
            "markers": (
                "schedule",
                "assign experiments",
                "allocate experiments",
                "plan dispatch",
                "根据资源分配",
                "分配实验",
                "调度",
            ),
            "intent": {
                "action": "schedule",
                "title": "Schedule research shards against current resources",
                "reason": "user asked to schedule or allocate research work",
                "safe_auto": False,
                "requires_confirmation": True,
            },
        },
        {
            "markers": (
                "monitor",
                "check progress",
                "running jobs",
                "job status",
                "watch jobs",
                "看看跑到哪",
                "任务跑到哪",
                "实验跑到哪",
                "监控",
                "运行进度",
            ),
            "intent": {
                "action": "monitor",
                "title": "Monitor running research jobs",
                "reason": "user asked to inspect running research progress",
                "safe_auto": True,
                "requires_confirmation": True,
            },
        },
        {
            "markers": (
                "collect",
                "collect artifacts",
                "collect results",
                "fetch results",
                "pull results",
                "收结果",
                "收集结果",
                "收集产物",
            ),
            "intent": {
                "action": "collect_artifacts",
                "title": "Collect research artifacts",
                "reason": "user asked to collect experiment artifacts",
                "safe_auto": False,
                "requires_confirmation": True,
            },
        },
        {
            "markers": (
                "analyze results",
                "analyse results",
                "analyze collected",
                "analyse collected",
                "review results",
                "result analysis",
                "分析结果",
                "分析实验",
                "看结果",
            ),
            "intent": {
                "action": "analyze_results",
                "title": "Analyze collected results",
                "reason": "user asked to analyze collected research artifacts",
                "safe_auto": False,
                "requires_confirmation": True,
            },
        },
        {
            "markers": (
                "plan followups",
                "plan follow-ups",
                "plan next experiment",
                "next experiment",
                "follow-up experiment",
                "followup experiment",
                "continue from results",
                "based on the results",
                "根据结果继续",
                "下一轮实验",
                "后续实验",
            ),
            "intent": {
                "action": "plan_followups",
                "title": "Plan follow-up experiments",
                "reason": "user asked to plan the next research step from analyzed results",
                "safe_auto": False,
                "requires_confirmation": True,
            },
        },
    ]
    intents = []
    seen: set[str] = set()
    for spec in specs:
        if not any(marker in lowered or marker in message for marker in spec["markers"]):
            continue
        intent = dict(spec["intent"])
        if intent["action"] in seen:
            continue
        intents.append(intent)
        seen.add(intent["action"])
    return intents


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
    state.setdefault("actions", {})
    write_research_state(state, target)
    return saved


def load_project_actions(project_id: str, path: Path | None = None, include_terminal: bool = True) -> list[ResearchAction]:
    rows = load_research_state(path).get("actions", {}).get(project_id)
    actions = [ResearchAction.from_dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    if include_terminal:
        return actions
    return [action for action in actions if action.status == "pending"]


def save_project_action(action: ResearchAction, path: Path | None = None) -> ResearchAction:
    target = path or STATE_FILE
    state = load_research_state(target)
    actions = state.setdefault("actions", {})
    rows = [row for row in load_project_actions(action.project_id, target) if row.id != action.id]
    saved = ResearchAction.from_dict(
        {
            **action.to_dict(),
            "updated_at": now_iso(),
            "completed_at": action.completed_at or (now_iso() if action.status in {"completed", "failed", "rejected", "skipped"} else None),
        }
    )
    rows.append(saved)
    rows.sort(key=lambda row: row.created_at)
    actions[action.project_id] = [row.to_dict() for row in rows[-500:]]
    state.setdefault("projects", [project.to_dict() for project in load_research_projects(target)])
    state.setdefault("runs", [run.to_dict() for run in load_research_runs(target)])
    state.setdefault("shards", {})
    state.setdefault("events", {})
    state.setdefault("patches", {})
    write_research_state(state, target)
    return saved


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


def load_server_inventories(path: Path | None = None) -> list[ServerInventorySnapshot]:
    rows = load_research_state(path).get("server_inventories")
    return [ServerInventorySnapshot.from_dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def save_server_inventory(
    inventory: ServerInventorySnapshot,
    path: Path | None = None,
) -> ServerInventorySnapshot:
    target = path or STATE_FILE
    state = load_research_state(target)
    rows = [row for row in load_server_inventories(target) if row.server_id != inventory.server_id]
    saved = ServerInventorySnapshot.from_dict(inventory.to_dict())
    rows.append(saved)
    rows.sort(key=lambda row: row.server_id)
    state["server_inventories"] = [row.to_dict() for row in rows]
    state.setdefault("projects", [project.to_dict() for project in load_research_projects(target)])
    state.setdefault("runs", [run.to_dict() for run in load_research_runs(target)])
    state.setdefault("shards", {})
    state.setdefault("events", {})
    state.setdefault("patches", {})
    state.setdefault("workspaces", [workspace.to_dict() for workspace in load_local_workspaces(target)])
    state.setdefault("code_snapshots", [snapshot.to_dict() for snapshot in load_code_snapshots(None, target)])
    state.setdefault("dataset_plans", [plan.to_dict() for plan in load_dataset_plans(None, target)])
    state.setdefault("readiness", [row.to_dict() for row in load_server_readiness(None, target)])
    state.setdefault("actions", {})
    write_research_state(state, target)
    return saved


def load_project_server_bindings(
    project_id: str | None = None,
    path: Path | None = None,
) -> list[ProjectServerBinding]:
    rows = load_research_state(path).get("resource_bindings")
    bindings = (
        [ProjectServerBinding.from_dict(row) for row in rows if isinstance(row, dict)]
        if isinstance(rows, list)
        else []
    )
    if project_id is None:
        return bindings
    return [binding for binding in bindings if binding.project_id == project_id]


def save_project_server_binding(
    binding: ProjectServerBinding,
    path: Path | None = None,
) -> ProjectServerBinding:
    target = path or STATE_FILE
    state = load_research_state(target)
    existing = next(
        (
            row
            for row in load_project_server_bindings(None, target)
            if row.project_id == binding.project_id and row.server_id == binding.server_id
        ),
        None,
    )
    version = max(binding.version, (existing.version + 1) if existing else 1)
    saved = ProjectServerBinding.from_dict({**binding.to_dict(), "version": version, "updated_at": now_iso()})
    rows = [
        row
        for row in load_project_server_bindings(None, target)
        if not (row.project_id == saved.project_id and row.server_id == saved.server_id)
    ]
    rows.append(saved)
    rows.sort(key=lambda row: (row.project_id, row.server_id))
    state["resource_bindings"] = [row.to_dict() for row in rows]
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
            age = now_seconds - calendar.timegm(observed)
        except ValueError:
            age = ttl_seconds + 1
        if age <= ttl_seconds:
            fresh.append(snapshot)
    return fresh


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
    return migrate_research_state(data) if isinstance(data, dict) else migrate_research_state({})


def write_research_state(data: dict[str, Any], path: Path | None = None) -> None:
    _write_json(path or STATE_FILE, migrate_research_state(data))


def migrate_research_state(data: dict[str, Any]) -> dict[str, Any]:
    migrated = dict(data)
    projects = data.get("projects")
    if isinstance(projects, list):
        migrated_projects: list[Any] = []
        events = data.get("events")
        migrated_events = dict(events) if isinstance(events, dict) else {}
        for project in projects:
            if not isinstance(project, dict):
                migrated_projects.append(project)
                continue
            row = dict(project)
            missing_permissions = (
                "aris_manager_access_mode" not in row
                or "aris_manager_approval_policy" not in row
            )
            if missing_permissions:
                row["aris_manager_access_mode"] = "read_only"
                row["aris_manager_approval_policy"] = "on_request"
                project_id = row.get("id")
                if isinstance(project_id, str) and project_id.strip():
                    event_id = f"controller-permission-migrated-{project_id.strip()}"
                    rows = migrated_events.get(project_id)
                    event_rows = list(rows) if isinstance(rows, list) else []
                    if not any(isinstance(event, dict) and event.get("id") == event_id for event in event_rows):
                        event_rows.append(
                            ProjectEvent(
                                id=event_id,
                                project_id=project_id.strip(),
                                run_id=None,
                                type="controller_permission_migrated",
                                source="state_migration",
                                subject_id=project_id.strip(),
                                payload={
                                    "aris_manager_access_mode": "read_only",
                                    "aris_manager_approval_policy": "on_request",
                                    "schema_version": RESEARCH_STATE_SCHEMA_VERSION,
                                },
                                created_at=_text(
                                    row.get("updated_at", row.get("created_at")),
                                    "1970-01-01T00:00:00Z",
                                ),
                            ).to_dict()
                        )
                    migrated_events[project_id] = event_rows
            migrated_projects.append(row)
        migrated["projects"] = migrated_projects
        if migrated_events:
            migrated["events"] = migrated_events
    migrated["schema_version"] = RESEARCH_STATE_SCHEMA_VERSION
    return migrated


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
        "permission_inherits_project": payload.get("permission_inherits_project", False),
        "max_concurrent_shards": payload.get("max_concurrent_shards", 1),
        "tags": payload.get("tags", []),
        "enabled": payload.get("enabled", True),
        "imported_from_host_id": payload.get("imported_from_host_id"),
        "command_timeout_seconds": payload.get("command_timeout_seconds", 15),
    }
    return ResearchServer.from_dict(row)


def dataset_plan_from_payload(project_id: str, payload: dict[str, Any], existing: DatasetPlan | None = None) -> DatasetPlan:
    label = _required_text(
        payload.get("label") if payload.get("label") is not None else (existing.label if existing else None),
        "label",
    )
    return DatasetPlan.from_dict(
        {
            "id": payload.get("id") or (existing.id if existing else dataset_plan_id(project_id, label)),
            "project_id": project_id,
            "label": label,
            "source_type": payload.get("source_type")
            if payload.get("source_type") is not None
            else (existing.source_type if existing else "existing_path"),
            "target_path": payload.get("target_path")
            if payload.get("target_path") is not None
            else (existing.target_path if existing else None),
            "command": payload.get("command")
            if payload.get("command") is not None
            else (existing.command if existing else None),
            "check_command": payload.get("check_command")
            if payload.get("check_command") is not None
            else (existing.check_command if existing else None),
            "estimated_size_gb": payload.get("estimated_size_gb")
            if payload.get("estimated_size_gb") is not None
            else (existing.estimated_size_gb if existing else None),
            "requires_secret": payload.get("requires_secret")
            if payload.get("requires_secret") is not None
            else (existing.requires_secret if existing else False),
            "notes": payload.get("notes") if payload.get("notes") is not None else (existing.notes if existing else ""),
            "created_at": existing.created_at if existing else now_iso(),
        }
    )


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
            "permission_inherits_project": overrides.get("permission_inherits_project", False),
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
    for attempt in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.02 * (attempt + 1))
        except FileNotFoundError:
            if allow_missing:
                return default
            raise
    return default


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            handle.write(json.dumps(data, indent=2, sort_keys=True))
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(5):
            try:
                os.replace(temporary_path, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02 * (attempt + 1))
    except Exception:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise


def _safe_relative_artifact_path(value: str) -> Path:
    path = Path(value.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("artifact path must be relative and stay inside artifact root")
    return path


def _looks_like_windows_path(value: str) -> bool:
    return bool(re.search(r"[A-Za-z]:[\\/]", value) or value.startswith("\\\\"))


def _linux_absolute_path(value: Any, field: str) -> str:
    text = _required_text(value, field)
    normalized = text.replace("\\", "/")
    if _looks_like_windows_path(text) or not normalized.startswith("/") or "/../" in f"{normalized}/" or normalized.endswith("/.."):
        raise ValueError(f"{field} must be a Linux absolute path")
    return normalized.rstrip("/") or "/"


def _linux_command(value: Any, field: str, *, required: bool) -> str | None:
    if value is None or value == "":
        if required:
            raise ValueError(f"{field} is required")
        return None
    text = _required_text(value, field)
    if _looks_like_windows_path(text):
        raise ValueError(f"{field} must not contain Windows paths")
    return text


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


def _optional_positive_int(value: Any, field: str) -> int | None:
    if value is None:
        return None
    return _positive_int(value, field)


def _optional_positive_float(value: Any, field: str) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"{field} must be a positive number")
    return float(value)


def _choice(value: str, choices: set[str], field: str) -> str:
    if value not in choices:
        raise ValueError(f"{field} must be one of {', '.join(sorted(choices))}")
    return value


def _permission_profile(value: Any, field: str) -> str:
    profile = _text(value, "ask_before_dispatch")
    if profile not in PERMISSION_PROFILES:
        raise ValueError(f"{field} must be one of {', '.join(PERMISSION_PROFILES)}")
    return profile
