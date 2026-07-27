from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any


BINDING_STATUSES = {
    "needs_inventory",
    "needs_inspection",
    "needs_confirmation",
    "accepted",
    "stale",
    "failed",
}
CODE_BINDING_MODES = {"reuse_existing", "managed_deploy", "inspect_needed"}
DATASET_BINDING_STATES = {"existing", "download_required", "unavailable"}
RESOURCE_KINDS = {"code", "dataset", "environment"}


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _required_text(value: Any, field_name: str) -> str:
    text = _optional_text(value)
    if text is None:
        raise ValueError(f"{field_name} is required")
    return text


def _choice(value: Any, choices: set[str], field_name: str) -> str:
    text = _required_text(value, field_name)
    if text not in choices:
        raise ValueError(f"{field_name} must be one of {', '.join(sorted(choices))}")
    return text


def _dict_list(value: Any) -> list[dict[str, Any]]:
    return [dict(item) for item in value if isinstance(item, dict)] if isinstance(value, list) else []


@dataclass
class ResourceCandidate:
    id: str
    kind: str
    path: str | None
    score: float
    evidence: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "ResourceCandidate":
        score = row.get("score", 0.0)
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            raise ValueError("score must be numeric")
        return cls(
            id=_required_text(row.get("id"), "id"),
            kind=_choice(row.get("kind"), RESOURCE_KINDS, "kind"),
            path=_optional_text(row.get("path")),
            score=max(0.0, min(1.0, float(score))),
            evidence=[str(item) for item in row.get("evidence", []) if str(item).strip()]
            if isinstance(row.get("evidence"), list)
            else [],
            metadata=dict(row.get("metadata")) if isinstance(row.get("metadata"), dict) else {},
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ResourceCandidatePacket:
    project_id: str
    server_id: str
    inventory_revision: str
    code_candidates: list[ResourceCandidate] = field(default_factory=list)
    dataset_candidates: list[ResourceCandidate] = field(default_factory=list)
    environment_candidates: list[ResourceCandidate] = field(default_factory=list)
    dataset_plans: list[dict[str, Any]] = field(default_factory=list)
    generated_at: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["code_candidates"] = [row.to_dict() for row in self.code_candidates]
        data["dataset_candidates"] = [row.to_dict() for row in self.dataset_candidates]
        data["environment_candidates"] = [row.to_dict() for row in self.environment_candidates]
        return data


@dataclass
class ProjectServerBinding:
    project_id: str
    server_id: str
    inventory_revision: str
    version: int = 1
    status: str = "needs_inventory"
    code_mode: str | None = None
    code_candidate_id: str | None = None
    code_path: str | None = None
    code_fingerprint: dict[str, Any] = field(default_factory=dict)
    dataset_bindings: list[dict[str, Any]] = field(default_factory=list)
    environment_candidate_id: str | None = None
    environment_path: str | None = None
    environment_kind: str | None = None
    confidence: float = 0.0
    evidence: list[str] = field(default_factory=list)
    decision_source: str = "deterministic"
    updated_at: str = field(default_factory=_now_iso)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "ProjectServerBinding":
        version = row.get("version", 1)
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ValueError("version must be a positive integer")
        confidence = row.get("confidence", 0.0)
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            raise ValueError("confidence must be numeric")
        code_mode = _optional_text(row.get("code_mode"))
        if code_mode is not None:
            code_mode = _choice(code_mode, CODE_BINDING_MODES, "code_mode")
        datasets = _dict_list(row.get("dataset_bindings"))
        for item in datasets:
            _choice(item.get("state"), DATASET_BINDING_STATES, "dataset state")
        return cls(
            project_id=_required_text(row.get("project_id"), "project_id"),
            server_id=_required_text(row.get("server_id"), "server_id"),
            inventory_revision=_required_text(row.get("inventory_revision"), "inventory_revision"),
            version=version,
            status=_choice(row.get("status", "needs_inventory"), BINDING_STATUSES, "status"),
            code_mode=code_mode,
            code_candidate_id=_optional_text(row.get("code_candidate_id")),
            code_path=_optional_text(row.get("code_path")),
            code_fingerprint=dict(row.get("code_fingerprint"))
            if isinstance(row.get("code_fingerprint"), dict)
            else {},
            dataset_bindings=datasets,
            environment_candidate_id=_optional_text(row.get("environment_candidate_id")),
            environment_path=_optional_text(row.get("environment_path")),
            environment_kind=_optional_text(row.get("environment_kind")),
            confidence=max(0.0, min(1.0, float(confidence))),
            evidence=[str(item) for item in row.get("evidence", []) if str(item).strip()]
            if isinstance(row.get("evidence"), list)
            else [],
            decision_source=_required_text(row.get("decision_source", "deterministic"), "decision_source"),
            updated_at=_required_text(row.get("updated_at", _now_iso()), "updated_at"),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def inventory_revision(inventory: Any) -> str:
    payload = {
        "server_id": getattr(inventory, "server_id", ""),
        "observed_at": getattr(inventory, "observed_at", ""),
        "code_candidates": getattr(inventory, "code_candidates", []),
        "dataset_candidates": getattr(inventory, "dataset_candidates", []),
        "environments": getattr(inventory, "environments", []),
    }
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _normalized_name(value: str | None) -> str:
    words = re.findall(r"[a-z0-9]+", (value or "").lower())
    ignored = {"repo", "repository", "project"}
    return "".join(word for word in words if word not in ignored)


def _workspace_basename(local_root: str | None) -> str:
    text = local_root or ""
    if "\\" in text:
        return PureWindowsPath(text).name
    return Path(text).name


def _candidate_id(revision: str, kind: str, path: str | None, suffix: str = "") -> str:
    payload = f"{revision}\0{kind}\0{path or '-'}\0{suffix}".encode("utf-8")
    return f"{kind}-{hashlib.sha256(payload).hexdigest()[:16]}"


def _code_score(project_names: set[str], snapshot: Any, row: dict[str, Any]) -> tuple[float, list[str], bool]:
    evidence: list[str] = []
    fingerprint_valid = False
    content_hash = _optional_text(row.get("content_sha256"))
    snapshot_hash = _optional_text(getattr(snapshot, "content_sha256", None))
    if content_hash and snapshot_hash and content_hash == snapshot_hash:
        evidence.append("managed content hash matches active snapshot")
        return 1.0, evidence, True
    remote = _optional_text(row.get("git_remote"))
    commit = _optional_text(row.get("commit"))
    if (
        remote
        and commit
        and remote == _optional_text(getattr(snapshot, "git_remote", None))
        and commit == _optional_text(getattr(snapshot, "commit", None))
    ):
        evidence.append("Git remote and commit match active snapshot")
        return 1.0, evidence, True
    candidate_name = _normalized_name(Path(str(row.get("path") or "")).name)
    if candidate_name and candidate_name in project_names:
        evidence.append("remote directory name matches project")
        return 0.82, evidence, fingerprint_valid
    if candidate_name and any(name and (name in candidate_name or candidate_name in name) for name in project_names):
        evidence.append("remote directory name partially matches project")
        return 0.62, evidence, fingerprint_valid
    return 0.2, ["code markers found but project identity is unknown"], fingerprint_valid


def _dataset_score(plan: Any, path: str) -> tuple[float, list[str]]:
    label = _normalized_name(getattr(plan, "label", ""))
    candidate = _normalized_name(path)
    target = _normalized_name(getattr(plan, "target_path", ""))
    if label and label in candidate:
        return 0.95, ["dataset path matches plan label"]
    if target and (target in candidate or candidate in target):
        return 0.85, ["dataset path matches declared target"]
    return 0.2, ["dataset path has no strong plan match"]


def _environment_score(project_names: set[str], row: dict[str, Any]) -> tuple[float, list[str]]:
    path = str(row.get("path") or "")
    environment_name = _normalized_name(Path(path).name)
    kind = str(row.get("kind") or "")
    if any(
        name and environment_name and (name in environment_name or environment_name in name)
        for name in project_names
    ):
        return (0.95 if kind == "conda" else 0.85), ["environment name matches project"]
    if kind == "conda":
        return 0.55, ["existing Conda environment"]
    if kind == "python":
        return 0.35, ["available Python interpreter"]
    return 0.15, ["environment is available but not project-specific"]


def build_resource_candidate_packet(
    project: Any,
    workspace: Any,
    snapshot: Any,
    dataset_plans: list[Any],
    inventory: Any,
    previous_binding: ProjectServerBinding | None = None,
) -> ResourceCandidatePacket:
    del previous_binding
    revision = inventory_revision(inventory)
    names = {
        _normalized_name(getattr(project, "id", "")),
        _normalized_name(getattr(project, "title", "")),
        _normalized_name(_workspace_basename(getattr(workspace, "local_root", ""))),
    }
    names.discard("")
    code_candidates: list[ResourceCandidate] = []
    for row in getattr(inventory, "code_candidates", []):
        if not isinstance(row, dict):
            continue
        path = _optional_text(row.get("path"))
        if not path:
            continue
        score, evidence, fingerprint_valid = _code_score(names, snapshot, row)
        code_candidates.append(
            ResourceCandidate(
                id=_candidate_id(revision, "code", path),
                kind="code",
                path=path,
                score=score,
                evidence=evidence,
                metadata={**row, "mode": "reuse_existing", "fingerprint_valid": fingerprint_valid},
            )
        )
    if snapshot is not None:
        managed_path = (
            f".clideck-workspaces/{getattr(project, 'id', 'project')}/snapshots/"
            f"{getattr(snapshot, 'id', 'snapshot')}"
        )
        code_candidates.append(
            ResourceCandidate(
                id=_candidate_id(revision, "code", managed_path, "managed_deploy"),
                kind="code",
                path=managed_path,
                score=0.72,
                evidence=["isolated managed snapshot deployment is available"],
                metadata={"mode": "managed_deploy", "snapshot_id": getattr(snapshot, "id", None)},
            )
        )
    code_candidates.sort(key=lambda row: (-row.score, row.path or ""))

    dataset_candidates: list[ResourceCandidate] = []
    for row in getattr(inventory, "dataset_candidates", []):
        if not isinstance(row, dict):
            continue
        path = _optional_text(row.get("path"))
        if not path:
            continue
        best_score = 0.0
        evidence: list[str] = []
        matching_plan_ids: list[str] = []
        for plan in dataset_plans:
            score, plan_evidence = _dataset_score(plan, path)
            if score > best_score:
                best_score = score
                evidence = plan_evidence
            if score >= 0.8:
                matching_plan_ids.append(str(getattr(plan, "id", "")))
        normalized_path = _normalized_name(path)
        if best_score < 0.6 and any(name and name in normalized_path for name in names):
            best_score = 0.75
            evidence = ["dataset path is located under a project-matching directory"]
        dataset_candidates.append(
            ResourceCandidate(
                id=_candidate_id(revision, "dataset", path),
                kind="dataset",
                path=path,
                score=best_score,
                evidence=evidence,
                metadata={**row, "matching_plan_ids": matching_plan_ids},
            )
        )
    dataset_candidates.sort(key=lambda row: (-row.score, row.path or ""))

    environment_candidates: list[ResourceCandidate] = []
    for row in getattr(inventory, "environments", []):
        if not isinstance(row, dict):
            continue
        path = _optional_text(row.get("path"))
        if not path:
            continue
        score, evidence = _environment_score(names, row)
        environment_candidates.append(
            ResourceCandidate(
                id=_candidate_id(revision, "environment", path),
                kind="environment",
                path=path,
                score=score,
                evidence=evidence,
                metadata=dict(row),
            )
        )
    environment_candidates.sort(key=lambda row: (-row.score, row.path or ""))
    return ResourceCandidatePacket(
        project_id=str(getattr(project, "id", "")),
        server_id=str(getattr(inventory, "server_id", "")),
        inventory_revision=revision,
        code_candidates=code_candidates,
        dataset_candidates=dataset_candidates,
        environment_candidates=environment_candidates,
        dataset_plans=[
            {
                "id": getattr(plan, "id", ""),
                "label": getattr(plan, "label", ""),
                "target_path": getattr(plan, "target_path", ""),
                "source_type": getattr(plan, "source_type", ""),
                "download_available": bool(getattr(plan, "command", None)),
            }
            for plan in dataset_plans
        ],
    )


def select_deterministic_binding(
    packet: ResourceCandidatePacket,
    previous_binding: ProjectServerBinding | None = None,
) -> ProjectServerBinding:
    version = (previous_binding.version + 1) if previous_binding else 1
    if not packet.inventory_revision:
        return ProjectServerBinding(
            project_id=packet.project_id,
            server_id=packet.server_id,
            inventory_revision="missing",
            version=version,
            status="needs_inventory",
        )

    code = packet.code_candidates
    selected: ResourceCandidate | None = code[0] if code else None
    real_code = [row for row in code if row.metadata.get("mode") == "reuse_existing"]
    if len(real_code) >= 2 and abs(real_code[0].score - real_code[1].score) < 0.05 and real_code[0].score >= 0.6:
        status = "needs_confirmation"
        code_mode = None
        code_path = None
        code_candidate_id = None
        confidence = real_code[0].score
        evidence = ["multiple code candidates have equal confidence"]
    elif selected is None:
        status = "failed"
        code_mode = None
        code_path = None
        code_candidate_id = None
        confidence = 0.0
        evidence = ["no code candidate or managed snapshot is available"]
    else:
        selected_mode = str(selected.metadata.get("mode") or "inspect_needed")
        fingerprint_valid = bool(selected.metadata.get("fingerprint_valid"))
        if selected_mode == "managed_deploy":
            status = "accepted"
            code_mode = "managed_deploy"
        elif fingerprint_valid:
            status = "accepted"
            code_mode = "reuse_existing"
        else:
            status = "needs_inspection"
            code_mode = "inspect_needed"
        code_path = selected.path
        code_candidate_id = selected.id
        confidence = selected.score
        evidence = list(selected.evidence)

    dataset_bindings: list[dict[str, Any]] = []
    for plan in packet.dataset_plans:
        matches = [
            row
            for row in packet.dataset_candidates
            if plan["id"] in row.metadata.get("matching_plan_ids", []) and row.score >= 0.8
        ]
        if matches:
            best = matches[0]
            dataset_bindings.append(
                {
                    "plan_id": plan["id"],
                    "state": "existing",
                    "candidate_id": best.id,
                    "target_path": best.path,
                    "confidence": best.score,
                }
            )
        elif plan.get("download_available"):
            dataset_bindings.append(
                {
                    "plan_id": plan["id"],
                    "state": "download_required",
                    "candidate_id": None,
                    "target_path": plan.get("target_path"),
                    "confidence": 0.8,
                }
            )
        else:
            dataset_bindings.append(
                {
                    "plan_id": plan["id"],
                    "state": "unavailable",
                    "candidate_id": None,
                    "target_path": plan.get("target_path"),
                    "confidence": 0.0,
                }
            )
            if status == "accepted":
                status = "needs_confirmation"

    environment = packet.environment_candidates[0] if packet.environment_candidates else None
    return ProjectServerBinding(
        project_id=packet.project_id,
        server_id=packet.server_id,
        inventory_revision=packet.inventory_revision,
        version=version,
        status=status,
        code_mode=code_mode,
        code_candidate_id=code_candidate_id,
        code_path=code_path,
        code_fingerprint=(dict(selected.metadata) if selected and selected.metadata.get("fingerprint_valid") else {}),
        dataset_bindings=dataset_bindings,
        environment_candidate_id=environment.id if environment else None,
        environment_path=environment.path if environment else None,
        environment_kind=str(environment.metadata.get("kind")) if environment else None,
        confidence=confidence,
        evidence=evidence + (environment.evidence if environment else []),
    )
