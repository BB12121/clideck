import json
import hashlib
import os
import subprocess
import tarfile
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from agent_console.config import HostConfig
from agent_console.resource_binding import ProjectServerBinding
from agent_console.research import (
    CodeSnapshot,
    DatasetPlan,
    LocalWorkspace,
    OvernightPolicy,
    OvernightSession,
    PlanPatch,
    ProjectEvent,
    ResourceRequest,
    ResearchGpu,
    ResearchIntent,
    ResearchProject,
    ResearchBudget,
    ResearchAction,
    ResearchResourceSnapshot,
    ResearchRun,
    ResearchServer,
    ServerInventorySnapshot,
    ServerReadiness,
    ResearchShard,
    active_code_snapshot_for_project,
    apply_plan_patch,
    append_project_event,
    build_aris_workflow_state,
    build_research_loop_engine,
    build_research_project_memory,
    build_research_loop_status,
    build_research_next_actions,
    code_snapshot_id,
    create_code_snapshot,
    create_managed_code_snapshot,
    dataset_plan_from_payload,
    dataset_plan_id,
    delete_research_server,
    delete_dataset_plan,
    generate_plan_patch_from_event,
    import_research_server_from_host,
    infer_chat_action_intents,
    inspect_workspace_path,
    latest_resource_snapshots,
    load_code_snapshots,
    load_dataset_plans,
    load_local_workspaces,
    load_overnight_policy,
    load_overnight_sessions,
    load_or_create_research_project,
    load_plan_patches,
    load_project_events,
    load_project_actions,
    load_research_projects,
    load_research_state,
    load_resource_snapshots,
    load_server_inventories,
    load_research_runs,
    load_research_servers,
    load_research_shards,
    resource_snapshot_from_probe_payload,
    research_run_from_payload,
    research_server_from_payload,
    research_server_to_host_config,
    SchedulerDecision,
    schedule_research_shards,
    save_code_snapshot,
    save_dataset_plan,
    save_local_workspace,
    save_overnight_policy,
    save_overnight_session,
    save_plan_patch,
    save_research_project,
    save_project_action,
    save_resource_snapshot,
    save_server_inventory,
    save_server_readiness,
    save_research_run,
    save_research_server,
    save_research_shards,
    write_research_state,
    create_setup_shard,
    validate_plan_patch,
    workspace_id,
    load_server_readiness,
    mark_readiness_stale_for_snapshot,
)


class ResearchModelPersistenceTests(unittest.TestCase):
    def make_git_repo(self, root: Path) -> None:
        subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=root, check=True)
        subprocess.run(["git", "remote", "add", "origin", "https://github.com/example/my-repro.git"], cwd=root, check=True)
        (root / "README.md").write_text("hello\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
        subprocess.run(["git", "commit", "-m", "initial"], cwd=root, check=True, capture_output=True, text=True)

    def test_overnight_policy_and_session_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            defaults = OvernightPolicy()
            saved_policy = save_overnight_policy(
                replace(defaults, duration_hours=10.0, max_iterations=32, auto_full_access=True),
                state_path,
            )
            session = save_overnight_session(
                OvernightSession(
                    id="night-current-1",
                    project_id="current",
                    status="running",
                    policy=saved_policy,
                    started_at="2026-07-10T14:00:00Z",
                    ends_at="2026-07-11T00:00:00Z",
                    iteration=3,
                    last_action="monitor",
                ),
                state_path,
            )

            loaded_policy = load_overnight_policy(state_path)
            loaded_sessions = load_overnight_sessions(state_path)

        self.assertEqual(defaults.duration_hours, 8.0)
        self.assertEqual(defaults.max_iterations, 24)
        self.assertTrue(defaults.auto_full_access)
        self.assertEqual(loaded_policy.duration_hours, 10.0)
        self.assertEqual(loaded_policy.max_iterations, 32)
        self.assertEqual(loaded_sessions, [session])
        self.assertEqual(loaded_sessions[0].iteration, 3)
        self.assertEqual(loaded_sessions[0].last_action, "monitor")

    def test_overnight_policy_rejects_unbounded_or_invalid_limits(self):
        with self.assertRaisesRegex(ValueError, "duration_hours"):
            OvernightPolicy.from_dict({"duration_hours": 0})
        with self.assertRaisesRegex(ValueError, "max_iterations"):
            OvernightPolicy.from_dict({"max_iterations": 0})
        with self.assertRaisesRegex(ValueError, "poll_interval_seconds"):
            OvernightPolicy.from_dict({"poll_interval_seconds": 1})
        self.assertNotIn("max_gpu_hours", OvernightPolicy().to_dict())
        self.assertNotIn("minimum_disk_free_gb", OvernightPolicy().to_dict())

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
            patch_exists = patch_path.exists()
            patch_text = patch_path.read_text(encoding="utf-8", errors="replace")

        self.assertEqual(snapshot.project_id, "current")
        self.assertEqual(snapshot.workspace_id, workspace.id)
        self.assertEqual(snapshot.git_remote, "https://github.com/example/my-repro.git")
        self.assertEqual(snapshot.sync_policy, "git_plus_patch")
        self.assertEqual(snapshot.created_by_event_id, "evt-test")
        self.assertTrue(patch_exists)
        self.assertIn("hello changed", patch_text)
        self.assertRegex(snapshot.dirty_patch_sha256 or "", r"^[0-9a-f]{64}$")

    def test_create_code_snapshot_reinspects_workspace_before_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            self.make_git_repo(root)
            stale_workspace = inspect_workspace_path("current", str(root))
            stale_commit = stale_workspace.git_commit
            (root / "README.md").write_text("hello after second commit\n", encoding="utf-8")
            subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-m", "second"], cwd=root, check=True, capture_output=True, text=True)
            fresh_commit = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()

            snapshot = create_code_snapshot("current", stale_workspace, sync_policy="git_only")

        self.assertNotEqual(stale_commit, fresh_commit)
        self.assertEqual(snapshot.commit, fresh_commit)

    def test_create_code_snapshot_dirty_patch_hashes_written_bytes_and_stores_logical_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            self.make_git_repo(root)
            (root / "README.md").write_text("hello changed\r\n", encoding="utf-8")
            workspace = inspect_workspace_path("current", str(root))
            patch_dir = Path(tmp) / "patches"

            snapshot = create_code_snapshot(
                "current",
                workspace,
                sync_policy="git_plus_patch",
                patches_dir=patch_dir,
            )
            patch_path = patch_dir / Path(snapshot.dirty_patch_path or "").name
            patch_bytes = patch_path.read_bytes()

        self.assertIsNotNone(snapshot.dirty_patch_path)
        self.assertFalse(os.path.isabs(snapshot.dirty_patch_path or ""))
        self.assertTrue((snapshot.dirty_patch_path or "").startswith("projects/current/patches/"))
        self.assertNotIn(str(root), snapshot.dirty_patch_path or "")
        self.assertNotIn(str(patch_dir), snapshot.dirty_patch_path or "")
        self.assertEqual(snapshot.dirty_patch_sha256, hashlib.sha256(patch_bytes).hexdigest())

    def test_create_code_snapshot_rejects_untracked_dirty_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            self.make_git_repo(root)
            (root / "notes.txt").write_text("untracked\n", encoding="utf-8")
            workspace = inspect_workspace_path("current", str(root))

            with self.assertRaisesRegex(ValueError, "untracked files"):
                create_code_snapshot(
                    "current",
                    workspace,
                    sync_policy="git_plus_patch",
                    patches_dir=Path(tmp) / "patches",
                )

        self.assertTrue(workspace.dirty)

    def test_inspect_workspace_path_records_error_for_non_git_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = inspect_workspace_path("current", tmp)

        self.assertEqual(workspace.id, "ws-current")
        self.assertIsNone(workspace.git_commit)
        self.assertFalse(workspace.dirty)
        self.assertIn("git", workspace.inspection_error or "")

    def test_managed_snapshot_archives_non_git_source_and_excludes_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            snapshots_dir = Path(tmp) / "managed"
            (root / "src").mkdir(parents=True)
            (root / "src" / "train.py").write_text("print('ok')\n", encoding="utf-8")
            (root / "README.md").write_text("demo\n", encoding="utf-8")
            (root / "data").mkdir()
            (root / "data" / "records.json").write_text("secret dataset\n", encoding="utf-8")
            (root / "checkpoints").mkdir()
            (root / "checkpoints" / "model.pt").write_bytes(b"weights")
            (root / ".venv").mkdir()
            (root / ".venv" / "python.exe").write_bytes(b"binary")
            workspace = LocalWorkspace(
                id="ws-current",
                project_id="current",
                local_root=str(root),
                platform="windows",
                inspection_error="git inspection failed: not a repository",
            )

            snapshot = create_managed_code_snapshot(
                "current",
                workspace,
                snapshots_dir=snapshots_dir,
            )
            manifest_file = snapshots_dir / snapshot.id / "manifest.json"
            archive_file = snapshots_dir / snapshot.id / "workspace.tar.gz"
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
            with tarfile.open(archive_file, "r:gz") as archive:
                archived_paths = sorted(archive.getnames())

        self.assertEqual(snapshot.source_kind, "managed_archive")
        self.assertIsNone(snapshot.git_remote)
        self.assertIsNone(snapshot.commit)
        self.assertRegex(snapshot.archive_sha256 or "", r"^[0-9a-f]{64}$")
        self.assertEqual(archived_paths, ["README.md", "src/train.py"])
        self.assertEqual([row["path"] for row in manifest["included"]], archived_paths)
        excluded = {row["path"]: row["reason"] for row in manifest["excluded"]}
        self.assertEqual(excluded["data"], "excluded_directory")
        self.assertEqual(excluded["checkpoints"], "excluded_directory")
        self.assertEqual(excluded[".venv"], "excluded_directory")
        self.assertFalse((root / ".git").exists())

    def test_managed_snapshot_respects_gitignore_without_remote(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            root.mkdir()
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Test User"], cwd=root, check=True)
            (root / ".gitignore").write_text("experiments/**/results/\n", encoding="utf-8")
            (root / "train.py").write_text("print('train')\n", encoding="utf-8")
            ignored = root / "experiments" / "trial" / "results" / "large.bin"
            ignored.parent.mkdir(parents=True)
            ignored.write_bytes(b"x" * 2048)
            subprocess.run(["git", "add", ".gitignore", "train.py"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-m", "initial"], cwd=root, check=True, capture_output=True, text=True)
            workspace = inspect_workspace_path("demo", str(root))

            snapshot = create_managed_code_snapshot(
                "demo",
                workspace,
                snapshots_dir=Path(tmp) / "managed",
                max_total_bytes=1024,
            )
            archive_file = Path(tmp) / "managed" / snapshot.id / "workspace.tar.gz"
            with tarfile.open(archive_file, "r:gz") as archive:
                archived_paths = sorted(archive.getnames())

        self.assertEqual(archived_paths, [".gitignore", "train.py"])

    def test_managed_snapshot_excludes_oversized_files_and_is_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            root.mkdir()
            (root / "small.txt").write_text("small\n", encoding="utf-8")
            (root / "large.bin").write_bytes(b"x" * 65)
            workspace = LocalWorkspace(id="ws-demo", project_id="demo", local_root=str(root))

            first = create_managed_code_snapshot(
                "demo",
                workspace,
                snapshots_dir=Path(tmp) / "first",
                max_file_bytes=64,
            )
            second = create_managed_code_snapshot(
                "demo",
                workspace,
                snapshots_dir=Path(tmp) / "second",
                max_file_bytes=64,
            )
            first_manifest = json.loads(
                ((Path(tmp) / "first" / first.id / "manifest.json")).read_text(encoding="utf-8")
            )
            second_manifest = json.loads(
                ((Path(tmp) / "second" / second.id / "manifest.json")).read_text(encoding="utf-8")
            )

        self.assertEqual(first.content_sha256, second.content_sha256)
        self.assertEqual(first_manifest["content_sha256"], second_manifest["content_sha256"])
        self.assertEqual(first_manifest["included"][0]["path"], "small.txt")
        self.assertEqual(first_manifest["excluded"][0], {"path": "large.bin", "reason": "file_too_large", "size": 65})

    def test_server_inventory_round_trip_keeps_non_git_code_and_separate_datasets(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            saved = save_server_inventory(
                ServerInventorySnapshot(
                    server_id="gpu-a",
                    server_label="GPU A",
                    roots=["/workspace", "/data"],
                    code_candidates=[
                        {"path": "/workspace/plain-code", "markers": ["pyproject.toml"], "git": False}
                    ],
                    dataset_candidates=[{"path": "/data/corpus", "size_bytes": 1024}],
                    environments=[{"kind": "python", "path": "/usr/bin/python3", "version": "3.11"}],
                    warnings=["search result limit reached"],
                    probe_status="partial",
                ),
                state_path,
            )
            loaded = load_server_inventories(state_path)

        self.assertEqual(loaded, [saved])
        self.assertFalse(loaded[0].code_candidates[0]["git"])
        self.assertEqual(loaded[0].dataset_candidates[0]["path"], "/data/corpus")
        self.assertEqual(loaded[0].environments[0]["kind"], "python")
        self.assertEqual(loaded[0].probe_status, "partial")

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

    def test_research_project_round_trips_aris_manager_model_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    aris_manager_model="gpt-5.5",
                    aris_manager_effort="high",
                ),
                path,
            )

            loaded = load_research_projects(path)[0]

        self.assertEqual(loaded.aris_manager_model, "gpt-5.5")
        self.assertEqual(loaded.aris_manager_effort, "high")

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

    def test_workspace_and_snapshot_ids_are_stable_and_project_scoped(self):
        self.assertEqual(workspace_id("current"), "ws-current")
        self.assertTrue(code_snapshot_id("current").startswith("snap-current-"))
        self.assertTrue(code_snapshot_id("KV Cache Project").startswith("snap-KV-Cache-Project-"))

    def test_dataset_plan_round_trip_and_project_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            project = save_research_project(ResearchProject(id="current", title="Current"), path)
            plan = save_dataset_plan(
                dataset_plan_from_payload(
                    "current",
                    {
                        "label": "main-data",
                        "source_type": "project_script",
                        "target_path": "/data/datasets/main-data",
                        "command": "bash scripts/download_data.sh /data/datasets/main-data",
                        "check_command": "test -f /data/datasets/main-data/READY",
                        "estimated_size_gb": 42.5,
                        "requires_secret": True,
                        "notes": "Server downloads this itself.",
                    },
                ),
                path,
            )
            saved_project = save_research_project(
                ResearchProject(
                    id=project.id,
                    title=project.title,
                    dataset_plan_ids=[plan.id],
                ),
                path,
            )
            loaded_plans = load_dataset_plans("current", path)
            loaded_projects = load_research_projects(path)

        self.assertTrue(plan.id.startswith("data-current-main-data-"))
        self.assertEqual(saved_project.dataset_plan_ids, [plan.id])
        self.assertEqual(loaded_projects[0].dataset_plan_ids, [plan.id])
        self.assertEqual(loaded_plans[0].label, "main-data")
        self.assertEqual(loaded_plans[0].source_type, "project_script")
        self.assertEqual(loaded_plans[0].target_path, "/data/datasets/main-data")
        self.assertEqual(loaded_plans[0].estimated_size_gb, 42.5)
        self.assertTrue(loaded_plans[0].requires_secret)

    def test_dataset_plan_rejects_windows_paths_and_unsafe_command_fields(self):
        with self.assertRaisesRegex(ValueError, "target_path must be a Linux absolute path"):
            dataset_plan_from_payload(
                "current",
                {
                    "label": "bad",
                    "source_type": "existing_path",
                    "target_path": r"C:\Users\bihao\data",
                    "check_command": "test -d /data",
                },
            )

        with self.assertRaisesRegex(ValueError, "command must not contain Windows paths"):
            dataset_plan_from_payload(
                "current",
                {
                    "label": "bad-command",
                    "source_type": "custom_command",
                    "target_path": "/data/datasets/main",
                    "command": r"python C:\Users\bihao\download.py",
                    "check_command": "test -d /data/datasets/main",
                },
            )

        with self.assertRaisesRegex(ValueError, "command must not contain Windows paths"):
            dataset_plan_from_payload(
                "current",
                {
                    "label": "bad-forward-slash-command",
                    "source_type": "custom_command",
                    "target_path": "/data/datasets/main",
                    "command": "python C:/Users/bihao/download.py",
                    "check_command": "test -d /data/datasets/main",
                },
            )

        with self.assertRaisesRegex(ValueError, "check_command is required"):
            dataset_plan_from_payload(
                "current",
                {
                    "label": "missing-check",
                    "source_type": "huggingface",
                    "target_path": "/data/hf/main",
                    "command": "huggingface-cli download org/dataset --local-dir /data/hf/main",
                },
            )

    def test_delete_dataset_plan_removes_project_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            plan = save_dataset_plan(
                DatasetPlan(
                    id=dataset_plan_id("current", "main"),
                    project_id="current",
                    label="main",
                    source_type="existing_path",
                    target_path="/data/main",
                    check_command="test -d /data/main",
                ),
                path,
            )
            save_research_project(
                ResearchProject(id="current", title="Current", dataset_plan_ids=[plan.id]),
                path,
            )

            remaining = delete_dataset_plan("current", plan.id, path)
            projects = load_research_projects(path)

        self.assertEqual(remaining, [])
        self.assertEqual(projects[0].dataset_plan_ids, [])

    def test_server_readiness_round_trip_and_stale_on_snapshot_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            readiness = save_server_readiness(
                ServerReadiness(
                    project_id="current",
                    server_id="gpu-a",
                    remote_workspace="/srv/research/current",
                    code_snapshot_id="snap-current-1",
                    dataset_plan_ids=["data-current-main"],
                    status="ready",
                    code_status="ready",
                    data_status="ready",
                    env_status="ready",
                    smoke_status="passed",
                    last_setup_shard_id="setup-gpu-a",
                ),
                path,
            )

            stale = mark_readiness_stale_for_snapshot("current", "snap-current-2", path)
            loaded = load_server_readiness("current", path)

        self.assertEqual(readiness.status, "ready")
        self.assertEqual(stale[0].status, "stale")
        self.assertEqual(stale[0].code_status, "stale")
        self.assertIn("code snapshot changed", stale[0].last_error or "")
        self.assertEqual(loaded[0].status, "stale")

    def test_create_setup_shard_uses_remote_workspace_and_dataset_plans_without_windows_paths(self):
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce and extend a paper.")
        server = ResearchServer(
            id="gpu-a",
            label="GPU A",
            ssh="alice@gpu-a",
            remote_cwd="/home/alice/research/current",
            env_setup="conda activate aris",
            permission_ceiling="ask_before_dispatch",
        )
        snapshot = CodeSnapshot(
            id="snap-current-1",
            project_id="current",
            workspace_id="ws-current",
            git_remote="https://github.com/example/repro.git",
            branch="main",
            commit="a" * 40,
            dirty_patch_path="projects/current/patches/snap-current-1.patch",
            dirty_patch_sha256="f" * 64,
            sync_policy="git_plus_patch",
        )
        dataset = DatasetPlan(
            id="data-current-main",
            project_id="current",
            label="main-data",
            source_type="project_script",
            target_path="/data/datasets/main",
            command="bash scripts/download_data.sh /data/datasets/main",
            check_command="test -f /data/datasets/main/READY",
        )

        shard, readiness = create_setup_shard(
            project_id="current",
            run=run,
            server=server,
            code_snapshot=snapshot,
            dataset_plans=[dataset],
            local_workspace_root=r"C:\Users\bihao\Desktop\my-repro",
        )

        self.assertEqual(shard.phase, "setup")
        self.assertEqual(shard.required_skills, ["run-experiment"])
        self.assertEqual(shard.server_id, "gpu-a")
        self.assertEqual(shard.remote_cwd, "/home/alice/research/current")
        self.assertEqual(shard.expected_artifacts, ["SETUP_REPORT.md", "DATA_REPORT.md", "ENV_REPORT.md", "SMOKE_TEST_REPORT.md", "setup/status.json"])
        self.assertIn("Remote workspace: /home/alice/research/current", shard.prompt)
        self.assertIn("https://github.com/example/repro.git", shard.prompt)
        self.assertIn("commit: " + "a" * 40, shard.prompt)
        self.assertIn("main-data", shard.prompt)
        self.assertIn("/data/datasets/main", shard.prompt)
        self.assertIn("setup/status.json", shard.prompt)
        self.assertIn("$run-experiment", shard.prompt)
        self.assertIn("Do not use any Windows path", shard.prompt)
        self.assertNotIn(r"C:\Users\bihao", shard.prompt)
        self.assertEqual(readiness.status, "preparing")
        self.assertEqual(readiness.code_snapshot_id, "snap-current-1")
        self.assertEqual(readiness.dataset_plan_ids, ["data-current-main"])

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

    def test_failed_resource_snapshot_is_conservative(self):
        server = ResearchServer(id="gpu-a", label="GPU A", ssh="alice@gpu-a", remote_cwd="/repo")

        snapshot = resource_snapshot_from_probe_payload(server, {}, error="ssh exited with code 255")

        self.assertFalse(snapshot.online)
        self.assertFalse(snapshot.remote_cwd_ok)
        self.assertEqual(snapshot.probe_status, "failed")
        self.assertIn("ssh exited", snapshot.error)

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

    def test_scheduler_reserves_capacity_across_parallel_server_decisions(self):
        run = ResearchRun(
            id="rt-test",
            title="Test",
            objective="Explore",
            permission_profile="full_auto_within_budget",
        )
        shards = [
            ResearchShard(
                id="analysis-a",
                run_id=run.id,
                title="Analysis A",
                phase="analysis",
                status="draft",
                risk="low",
                resource_request=ResourceRequest(kind="analysis", gpu="none", min_disk_free_gb=5),
            ),
            ResearchShard(
                id="analysis-b",
                run_id=run.id,
                title="Analysis B",
                phase="analysis",
                status="draft",
                risk="low",
                resource_request=ResourceRequest(kind="analysis", gpu="none", min_disk_free_gb=5),
            ),
        ]
        servers = [
            ResearchServer(
                id="server-a",
                label="Server A",
                ssh="a",
                remote_cwd="/repo",
                permission_ceiling="full_auto_within_budget",
                max_concurrent_shards=1,
            ),
            ResearchServer(
                id="server-b",
                label="Server B",
                ssh="b",
                remote_cwd="/repo",
                permission_ceiling="full_auto_within_budget",
                max_concurrent_shards=1,
            ),
        ]
        snapshots = [
            ResearchResourceSnapshot(
                server_id=server.id,
                server_label=server.label,
                online=True,
                remote_cwd_ok=True,
                disk_free_gb=100,
                active_research_shards=0,
                probe_status="ok",
            )
            for server in servers
        ]

        decisions = schedule_research_shards(run, shards, servers, snapshots)

        self.assertEqual([decision.decision for decision in decisions], ["ready", "ready"])
        self.assertEqual({decision.server_id for decision in decisions}, {"server-a", "server-b"})

    def test_scheduler_blocks_experiment_when_server_readiness_is_not_ready(self):
        run = ResearchRun(id="rt-test", title="Test", objective="Explore", permission_profile="full_auto_within_budget")
        shard = ResearchShard(
            id="shard-experiment",
            run_id="rt-test",
            title="Experiment",
            phase="experiment_bridge",
            status="draft",
            risk="medium",
            resource_request=ResourceRequest(kind="smoke_experiment", gpu="required", min_vram_gb=12, min_disk_free_gb=20),
        )
        server = ResearchServer(
            id="gpu-a",
            label="GPU A",
            ssh="gpu",
            remote_cwd="/repo",
            tags=["4090"],
            permission_ceiling="full_auto_within_budget",
        )
        snapshot = ResearchResourceSnapshot(
            server_id="gpu-a",
            server_label="GPU A",
            online=True,
            remote_cwd_ok=True,
            disk_free_gb=100,
            gpus=[ResearchGpu(index=0, name="RTX 4090", memory_total_mb=24564, memory_free_mb=22000)],
            probe_status="ok",
        )
        readiness = ServerReadiness(
            project_id="current",
            server_id="gpu-a",
            remote_workspace="/repo",
            status="failed",
            last_error="CUDA check failed",
        )

        decisions = schedule_research_shards(run, [shard], [server], [snapshot], [readiness])

        self.assertEqual(decisions[0].decision, "blocked")
        self.assertEqual(decisions[0].server_id, "gpu-a")
        self.assertIn("server gpu-a readiness is failed: CUDA check failed", decisions[0].blocking_reasons)

    def test_scheduler_allows_setup_shard_without_server_readiness(self):
        run = ResearchRun(id="rt-test", title="Test", objective="Explore", permission_profile="full_auto_within_budget")
        shard = ResearchShard(
            id="setup-current-gpu-a",
            run_id="rt-test",
            title="Prepare GPU A",
            phase="setup",
            status="draft",
            risk="low",
            resource_request=ResourceRequest(kind="setup", gpu="none", min_disk_free_gb=5),
        )
        server = ResearchServer(
            id="gpu-a",
            label="GPU A",
            ssh="gpu",
            remote_cwd="/repo",
            permission_ceiling="full_auto_within_budget",
        )
        snapshot = ResearchResourceSnapshot(
            server_id="gpu-a",
            server_label="GPU A",
            online=True,
            remote_cwd_ok=True,
            disk_free_gb=20,
            probe_status="ok",
        )

        decisions = schedule_research_shards(run, [shard], [server], [snapshot], [])

        self.assertEqual(decisions[0].decision, "ready")
        self.assertEqual(decisions[0].server_id, "gpu-a")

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

    def test_scheduler_holds_when_resource_probe_is_partial(self):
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
        snapshot = ResearchResourceSnapshot(
            server_id="cpu-a",
            server_label="CPU A",
            online=True,
            remote_cwd_ok=True,
            disk_free_gb=100,
            gpus=[],
            probe_status="partial",
        )

        decisions = schedule_research_shards(run, [shard], [server], [snapshot])

        self.assertEqual(decisions[0].decision, "hold")
        self.assertIsNone(decisions[0].server_id)
        self.assertTrue(
            any(
                reason in {"resource probe is partial", "resource probe is incomplete"}
                for reason in decisions[0].blocking_reasons
            )
        )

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

    def test_research_project_round_trips_controller_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            project = save_research_project(
                ResearchProject(
                    id="current",
                    title="Current",
                    aris_manager_access_mode="full_access",
                    aris_manager_approval_policy="never",
                ),
                path,
            )
            loaded = load_research_projects(path)

        self.assertEqual(project.aris_manager_access_mode, "full_access")
        self.assertEqual(project.aris_manager_approval_policy, "never")
        self.assertEqual(loaded, [project])

    def test_load_research_state_migrates_legacy_controller_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(
                json.dumps(
                    {
                        "projects": [{"id": "current", "title": "Current"}],
                        "unrelated_key": {"preserved": True},
                    }
                ),
                encoding="utf-8",
            )

            state = load_research_state(path)

        self.assertEqual(state["schema_version"], 2)
        self.assertEqual(state["projects"][0]["aris_manager_access_mode"], "read_only")
        self.assertEqual(state["projects"][0]["aris_manager_approval_policy"], "on_request")
        self.assertEqual(len(state["events"]["current"]), 1)
        self.assertEqual(state["events"]["current"][0]["type"], "controller_permission_migrated")
        self.assertEqual(state["unrelated_key"], {"preserved": True})

    def test_load_research_state_conservatively_migrates_partial_controller_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(
                json.dumps(
                    {
                        "projects": [
                            {
                                "id": "access-only",
                                "title": "Access only",
                                "aris_manager_access_mode": "full_access",
                            },
                            {
                                "id": "approval-only",
                                "title": "Approval only",
                                "aris_manager_approval_policy": "never",
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )

            state = load_research_state(path)

        for project in state["projects"]:
            self.assertEqual(project["aris_manager_access_mode"], "read_only")
            self.assertEqual(project["aris_manager_approval_policy"], "on_request")
            event = state["events"][project["id"]][0]
            self.assertEqual(event["payload"]["aris_manager_access_mode"], project["aris_manager_access_mode"])
            self.assertEqual(event["payload"]["aris_manager_approval_policy"], project["aris_manager_approval_policy"])

    def test_load_research_state_controller_permission_migration_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(json.dumps({"projects": [{"id": "current", "title": "Current"}]}), encoding="utf-8")

            migrated = load_research_state(path)
            write_research_state(migrated, path)
            reloaded = load_research_state(path)

        self.assertEqual(len(reloaded["events"]["current"]), 1)
        self.assertEqual(reloaded["events"]["current"], migrated["events"]["current"])

    def test_research_project_rejects_invalid_controller_permissions(self):
        with self.assertRaises(ValueError):
            ResearchProject.from_dict(
                {
                    "id": "current",
                    "title": "Current",
                    "aris_manager_access_mode": "root",
                    "aris_manager_approval_policy": "on_request",
                }
            )

        with self.assertRaises(ValueError):
            ResearchProject.from_dict(
                {
                    "id": "current",
                    "title": "Current",
                    "aris_manager_access_mode": "read_only",
                    "aris_manager_approval_policy": "always",
                }
            )

    def test_save_research_project_rejects_invalid_controller_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            with self.assertRaises(ValueError):
                save_research_project(
                    ResearchProject(
                        id="invalid-access",
                        title="Invalid access",
                        aris_manager_access_mode="root",
                    ),
                    path,
                )
            with self.assertRaises(ValueError):
                save_research_project(
                    ResearchProject(
                        id="invalid-approval",
                        title="Invalid approval",
                        aris_manager_approval_policy="always",
                    ),
                    path,
                )

        self.assertFalse(path.exists())

    def test_delete_research_server_removes_only_matching_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "servers.json"
            save_research_server(ResearchServer(id="gpu-a", label="GPU A", ssh="a@gpu", remote_cwd="/a"), path)
            save_research_server(ResearchServer(id="gpu-b", label="GPU B", ssh="b@gpu", remote_cwd="/b"), path)

            remaining = delete_research_server("gpu-a", path)

        self.assertEqual([server.id for server in remaining], ["gpu-b"])

    def test_load_research_state_raises_on_malformed_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text("{not valid json", encoding="utf-8")

            with self.assertRaises(json.JSONDecodeError):
                load_research_runs(path)

    def test_research_state_read_retries_transient_windows_permission_error(self):
        from agent_console import research as research_module

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(json.dumps({"value": "ready"}), encoding="utf-8")
            real_read_text = Path.read_text
            attempts = 0

            def flaky_read_text(candidate, *args, **kwargs):
                nonlocal attempts
                if candidate == path and attempts < 2:
                    attempts += 1
                    raise PermissionError("file is temporarily locked")
                return real_read_text(candidate, *args, **kwargs)

            with patch.object(Path, "read_text", new=flaky_read_text):
                payload = research_module._read_json(path, default={})

        self.assertEqual(payload, {"value": "ready"})
        self.assertEqual(attempts, 2)

    def test_research_state_write_atomically_replaces_complete_sibling_file(self):
        from agent_console import research as research_module

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(json.dumps({"value": "old"}), encoding="utf-8")
            replacements = []
            real_replace = os.replace

            def replace_after_inspection(source, destination):
                source_path = Path(source)
                destination_path = Path(destination)
                replacements.append((source_path, destination_path))
                self.assertEqual(source_path.parent, path.parent)
                self.assertEqual(destination_path, path)
                self.assertEqual(json.loads(source_path.read_text(encoding="utf-8")), {"value": "new"})
                real_replace(source, destination)

            with patch.object(research_module.os, "replace", side_effect=replace_after_inspection):
                research_module._write_json(path, {"value": "new"})

            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"value": "new"})
            self.assertEqual(len(replacements), 1)
            self.assertFalse(replacements[0][0].exists())

    def test_research_state_write_retries_transient_windows_replace_denial(self):
        from agent_console import research as research_module

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(json.dumps({"value": "old"}), encoding="utf-8")
            real_replace = os.replace
            attempts = []

            def transient_replace(source, destination):
                attempts.append((Path(source), Path(destination)))
                if len(attempts) < 3:
                    raise PermissionError(13, "temporary file sharing violation", str(destination))
                real_replace(source, destination)

            with (
                patch.object(research_module.os, "replace", side_effect=transient_replace),
                patch.object(research_module.time, "sleep") as sleep,
            ):
                research_module._write_json(path, {"value": "new"})

            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"value": "new"})
            self.assertEqual(len(attempts), 3)
            self.assertEqual(sleep.call_count, 2)
            self.assertFalse(attempts[-1][0].exists())

    def test_save_research_shards_rejects_mismatched_run_id(self):
        shard = ResearchShard(
            id="shard-1",
            run_id="run-a",
            title="Bad shard",
            phase="dispatch",
        )

        with self.assertRaises(ValueError) as ctx:
            save_research_shards("run-b", [shard])

        self.assertIn("run_id", str(ctx.exception))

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

    def test_server_permission_can_inherit_current_run_profile(self):
        from agent_console.research import effective_server_permission_ceiling

        inherited = ResearchServer(
            id="gpu-a",
            label="GPU A",
            ssh="alice@gpu-a",
            permission_ceiling="plan_only",
            permission_inherits_project=True,
        )
        overridden = ResearchServer(
            id="gpu-b",
            label="GPU B",
            ssh="alice@gpu-b",
            permission_ceiling="ask_before_dispatch",
            permission_inherits_project=False,
        )

        self.assertEqual(effective_server_permission_ceiling("auto_safe_tasks", inherited), "auto_safe_tasks")
        self.assertEqual(effective_server_permission_ceiling("auto_safe_tasks", overridden), "ask_before_dispatch")

    def test_manual_follow_up_allows_initial_dispatch_at_low_risk(self):
        from agent_console.research import effective_permission

        decision = effective_permission("manual_follow_up", "manual_follow_up", "low")

        self.assertEqual(decision.effective_profile, "manual_follow_up")
        self.assertTrue(decision.allowed_to_dispatch)
        self.assertFalse(decision.requires_approval)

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

        decision = effective_permission(
            "full_auto_within_budget",
            "full_auto_within_budget",
            "low",
            server,
            launch_full_access=True,
        )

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
            ResearchServer(
                id="gpu-a",
                label="GPU A",
                ssh="gpu",
                remote_cwd="/gpu",
                tags=["experiment"],
                permission_ceiling="ask_before_dispatch",
            ),
        ]

        preview = build_research_plan_preview(run, servers, ["RESEARCH_BRIEF.md"])

        self.assertEqual(preview["run"]["id"], "rt-test")
        self.assertEqual(len(preview["shards"]), 3)
        self.assertEqual(preview["shards"][0]["server_id"], "cpu-a")
        self.assertEqual(preview["shards"][2]["server_id"], "gpu-a")
        self.assertEqual(preview["shards"][0]["launch_command"], "cd /cpu && codex")
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", preview["shards"][2]["launch_command"])
        self.assertIn("RESEARCH_BRIEF.md", preview["aris_inventory"])
        self.assertIn("requires_approval", preview["shards"][2]["permission"])

    def test_build_plan_preview_does_not_auto_propose_full_access_codex(self):
        from agent_console.research import build_research_plan_preview

        run = ResearchRun(
            id="rt-safe-preview",
            title="Safe preview",
            objective="Plan a low-risk shard without proposing full-access Codex by default.",
            permission_profile="full_auto_within_budget",
            budget=ResearchBudget(max_shards=1),
        )
        servers = [
            ResearchServer(
                id="gpu-a",
                label="GPU A",
                ssh="gpu",
                remote_cwd="/repo",
                codex_command="codex --dangerously-bypass-approvals-and-sandbox",
                allow_full_access_codex=True,
                permission_ceiling="full_auto_within_budget",
                tags=["idea"],
            )
        ]

        preview = build_research_plan_preview(run, servers)

        permission = preview["shards"][0]["permission"]
        self.assertNotIn("full_access_codex", permission["hard_confirmations"])
        self.assertTrue(permission["allowed_to_dispatch"])
        self.assertFalse(permission["requires_approval"])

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
        self.assertIn("$idea-discovery", prompt)
        self.assertIn("Invoke the required ARIS skills", prompt)
        self.assertIn("Do not broaden the assignment", prompt)
        self.assertIn("Use the existing remote working directory.", prompt)
        self.assertIn("Do not rsync", prompt)
        self.assertNotIn("unless the assignment explicitly asks", prompt)
        self.assertIn("must not create isolated workspaces", prompt)
        self.assertIn("one remote screen session", prompt)
        self.assertIn("whitelist-based", prompt)
        self.assertIn("size-bounded", prompt)
        self.assertIn("per-file and total size limits", prompt)
        self.assertIn("whitelisted small ARIS artifacts", prompt)
        self.assertIn("avoid datasets, checkpoints, W&B, and full workspace copies", prompt)
        self.assertIn("full logs", prompt)
        self.assertIn(".git/", prompt)
        self.assertIn("idea-stage/IDEA_REPORT.md", prompt)
        self.assertIn("must stay operational", prompt)
        self.assertIn("Do not claim final scientific acceptance", prompt)

    def test_research_shard_round_trip_preserves_required_skills_and_worker_lifecycle(self):
        shard = ResearchShard(
            id="shard-exp",
            run_id="rt-test",
            title="Experiment",
            phase="experiment_bridge",
            required_skills=["experiment-bridge"],
            worker_lifecycle_path="/repo/.clideck/lifecycle/rt-test-shard-exp.json",
        )

        restored = ResearchShard.from_dict(shard.to_dict())

        self.assertEqual(restored.required_skills, ["experiment-bridge"])
        self.assertEqual(restored.worker_lifecycle_path, "/repo/.clideck/lifecycle/rt-test-shard-exp.json")

    def test_research_conversation_jsonl_round_trip(self):
        from agent_console.research import append_research_message, load_research_messages

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            append_research_message("rt-test", "user", "Explore this direction", root)
            append_research_message("rt-test", "assistant", "I drafted a preview", root)

            messages = load_research_messages("rt-test", root)

        self.assertEqual([row["role"] for row in messages], ["user", "assistant"])
        self.assertEqual(messages[0]["text"], "Explore this direction")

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
            artifact_exists = artifact.exists()
            artifact_text = artifact.read_text(encoding="utf-8")

        self.assertTrue(artifact_exists)
        self.assertEqual(artifact_text, "hello")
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
            summary_exists = path.exists()

        self.assertIn("# Research Run Summary: Test", summary)
        self.assertIn("shard-idea", summary)
        self.assertTrue(summary_exists)

    def test_build_research_project_memory_aggregates_dispatch_readiness_and_artifacts(self):
        project = ResearchProject(
            id="current",
            title="Current",
            active_run_id="rt-test",
            memory_summary="baseline reproduction started",
        )
        run = ResearchRun(id="rt-test", title="Test", objective="Reproduce and explore")
        shards = [
            ResearchShard(
                id="setup-current-gpu-a",
                run_id="rt-test",
                title="Prepare GPU A",
                phase="setup",
                status="collected",
                server_id="gpu-a",
                remote_cwd="/repo",
                artifact_status="collected",
                expected_artifacts=["setup/status.json"],
            ),
            ResearchShard(
                id="shard-experiment",
                run_id="rt-test",
                title="Smoke experiment",
                phase="experiment_bridge",
                status="blocked",
                server_id="gpu-a",
                remote_cwd="/repo",
                artifact_status="not_collected",
                last_error="server gpu-a readiness is failed: dataset check failed",
            ),
        ]
        dataset_plan = DatasetPlan(
            id="data-current-main",
            project_id="current",
            label="main",
            source_type="existing_path",
            target_path="/data/main",
            check_command="test -d /data/main",
        )
        readiness = ServerReadiness(
            project_id="current",
            server_id="gpu-a",
            remote_workspace="/repo",
            status="failed",
            data_status="failed",
            last_setup_shard_id="setup-current-gpu-a",
            last_error="dataset check failed",
        )
        snapshot = ResearchResourceSnapshot(
            server_id="gpu-a",
            server_label="GPU A",
            online=True,
            remote_cwd_ok=True,
            disk_free_gb=120,
            gpus=[ResearchGpu(index=0, name="RTX 4090", memory_total_mb=24564, memory_free_mb=22000)],
            probe_status="ok",
        )
        event = ProjectEvent(
            id="evt-artifact",
            project_id="current",
            run_id="rt-test",
            type="artifact_collected",
            source="collector",
            subject_id="setup-current-gpu-a",
            payload={"artifact_status": "collected", "collected_count": 2, "skipped_count": 0},
            created_at="2026-07-05T00:00:00Z",
        )

        memory = build_research_project_memory(
            project=project,
            runs=[run],
            shards=shards,
            messages_by_run={"rt-test": [{"role": "user", "text": "try a smoke experiment", "created_at": "2026-07-05T00:00:01Z"}]},
            events=[event],
            dataset_plans=[dataset_plan],
            readiness=[readiness],
            resource_snapshots=[snapshot],
        )

        self.assertEqual(memory["summary"]["memory_summary"], "baseline reproduction started")
        self.assertEqual(memory["summary"]["ready_servers"], 0)
        self.assertEqual(memory["summary"]["blocked_shards"], 1)
        self.assertEqual(memory["dispatch_ledger"][0]["shard_id"], "setup-current-gpu-a")
        self.assertEqual(memory["dispatch_ledger"][1]["last_error"], "server gpu-a readiness is failed: dataset check failed")
        self.assertEqual(memory["server_memory"][0]["server_id"], "gpu-a")
        self.assertEqual(memory["server_memory"][0]["disk_free_gb"], 120)
        self.assertEqual(memory["dataset_memory"][0]["target_path"], "/data/main")
        self.assertEqual(memory["artifact_memory"][0]["shard_id"], "setup-current-gpu-a")
        self.assertEqual(memory["recent_messages"][0]["text"], "try a smoke experiment")

    def test_build_research_project_memory_exposes_resource_planning_context(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-test")
        run = ResearchRun(id="rt-test", title="Test", objective="Reproduce and explore")
        ready = ServerReadiness(
            project_id="current",
            server_id="gpu-ready",
            remote_workspace="/repo-ready",
            status="ready",
            code_status="ready",
            data_status="ready",
            env_status="ready",
            smoke_status="passed",
        )
        blocked = ServerReadiness(
            project_id="current",
            server_id="gpu-blocked",
            remote_workspace="/repo-blocked",
            status="failed",
            data_status="failed",
            last_error="dataset missing",
        )
        ready_snapshot = ResearchResourceSnapshot(
            server_id="gpu-ready",
            server_label="GPU Ready",
            online=True,
            remote_cwd_ok=True,
            disk_free_gb=240,
            active_research_shards=0,
            probe_status="ok",
            gpus=[ResearchGpu(index=0, name="RTX 4090", memory_total_mb=24564, memory_free_mb=22000)],
        )
        blocked_snapshot = ResearchResourceSnapshot(
            server_id="gpu-blocked",
            server_label="GPU Blocked",
            online=True,
            remote_cwd_ok=True,
            disk_free_gb=80,
            active_research_shards=1,
            probe_status="ok",
            gpus=[ResearchGpu(index=0, name="RTX 3090", memory_total_mb=24564, memory_free_mb=6000)],
        )

        memory = build_research_project_memory(
            project=project,
            runs=[run],
            shards=[],
            messages_by_run={},
            events=[],
            dataset_plans=[],
            readiness=[ready, blocked],
            resource_snapshots=[ready_snapshot, blocked_snapshot],
        )

        planning = memory["resource_planning"]
        self.assertEqual(planning["ready_servers"][0]["server_id"], "gpu-ready")
        self.assertEqual(planning["ready_servers"][0]["best_free_vram_gb"], 21)
        self.assertEqual(planning["ready_servers"][0]["active_research_shards"], 0)
        self.assertEqual(planning["blocked_servers"][0]["server_id"], "gpu-blocked")
        self.assertEqual(planning["blocked_servers"][0]["blocking_reason"], "dataset missing")
        self.assertIn("Prefer ready_servers", planning["guidance"])

    def test_build_research_project_memory_summarizes_finished_shards_for_collection(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-test")
        run = ResearchRun(id="rt-test", title="Test", objective="Reproduce and explore")
        shards = [
            ResearchShard(
                id="shard-finished",
                run_id="rt-test",
                title="Finished sweep",
                phase="experiment_bridge",
                status="completed",
                server_id="gpu-a",
                screen_session="1234.codex",
                remote_cwd="/repo",
                artifact_status="not_collected",
            ),
            ResearchShard(
                id="shard-failed",
                run_id="rt-test",
                title="OOM sweep",
                phase="experiment_bridge",
                status="failed",
                server_id="gpu-b",
                screen_session="5678.codex",
                remote_cwd="/repo",
                artifact_status="partial",
                last_error="Training failed with CUDA OOM.",
            ),
            ResearchShard(
                id="shard-collected",
                run_id="rt-test",
                title="Collected sweep",
                phase="experiment_bridge",
                status="collected",
                server_id="gpu-a",
                artifact_status="collected",
            ),
        ]
        events = [
            ProjectEvent(
                id="evt-done",
                project_id="current",
                run_id="rt-test",
                type="shard_completed",
                source="monitor",
                subject_id="shard-finished",
                payload={"session_status": "completed", "last_response": "Finished experiment sweep."},
                created_at="2026-07-05T00:00:00Z",
            ),
            ProjectEvent(
                id="evt-failed",
                project_id="current",
                run_id="rt-test",
                type="shard_failed",
                source="monitor",
                subject_id="shard-failed",
                payload={"session_status": "failed", "last_response": "Training failed with CUDA OOM."},
                created_at="2026-07-05T00:00:01Z",
            ),
        ]

        memory = build_research_project_memory(
            project=project,
            runs=[run],
            shards=shards,
            messages_by_run={},
            events=events,
            dataset_plans=[],
            readiness=[],
            resource_snapshots=[],
        )

        self.assertEqual(memory["summary"]["completed_shards"], 1)
        self.assertEqual(memory["summary"]["failed_shards"], 1)
        self.assertEqual(memory["summary"]["pending_artifact_collections"], 2)
        self.assertEqual([row["shard_id"] for row in memory["completion_memory"]], ["shard-failed", "shard-finished"])
        self.assertEqual(memory["completion_memory"][0]["last_response"], "Training failed with CUDA OOM.")
        self.assertTrue(memory["completion_memory"][0]["needs_collection"])
        self.assertTrue(memory["completion_memory"][1]["needs_collection"])

    def test_build_research_project_memory_includes_analysis_events(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-test")
        run = ResearchRun(id="rt-test", title="Test", objective="Reproduce and explore")
        event = ProjectEvent(
            id="evt-analysis",
            project_id="current",
            run_id="rt-test",
            type="analysis_created",
            source="analyzer",
            subject_id="shard-results",
            payload={
                "summary": "Collected 2 artifact files from shard-results.",
                "artifact_paths": ["results/metrics.json", "EXPERIMENT_LOG.md"],
                "next_recommendation": "Review metrics and decide whether to run ablations.",
            },
            created_at="2026-07-05T00:00:00Z",
        )

        memory = build_research_project_memory(
            project=project,
            runs=[run],
            shards=[],
            messages_by_run={},
            events=[event],
            dataset_plans=[],
            readiness=[],
            resource_snapshots=[],
        )

        self.assertEqual(memory["summary"]["analysis_reports"], 1)
        self.assertEqual(memory["analysis_memory"][0]["shard_id"], "shard-results")
        self.assertIn("Collected 2 artifact files", memory["analysis_memory"][0]["summary"])
        self.assertEqual(memory["analysis_memory"][0]["artifact_paths"], ["results/metrics.json", "EXPERIMENT_LOG.md"])

    def test_build_research_project_memory_exposes_result_to_claim_state(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-test")
        run = ResearchRun(id="rt-test", title="Test", objective="Reproduce and explore")
        event = ProjectEvent(
            id="evt-analysis",
            project_id="current",
            run_id="rt-test",
            type="analysis_created",
            source="analyzer",
            subject_id="shard-negative",
            payload={
                "summary": "Collected metrics show no improvement over baseline.",
                "artifact_paths": ["results/metrics.json"],
                "result_to_claim": {
                    "verdict": "negative",
                    "claim_supported": "no",
                    "failure_mode": "method_signal",
                    "confidence": "medium",
                    "missing_evidence": ["sanity check", "small repair sweep"],
                },
                "iteration_policy": {
                    "next_step": "repair_or_sweep",
                    "rationale": "negative signal should trigger a bounded repair sweep before pivoting",
                    "recommended_shards": ["sanity_check", "repair_sweep"],
                },
            },
        )

        memory = build_research_project_memory(
            project=project,
            runs=[run],
            shards=[],
            messages_by_run={},
            events=[event],
            dataset_plans=[],
            readiness=[],
            resource_snapshots=[],
        )

        analysis = memory["analysis_memory"][0]
        self.assertEqual(analysis["result_to_claim"]["verdict"], "negative")
        self.assertEqual(analysis["result_to_claim"]["claim_supported"], "no")
        self.assertEqual(analysis["iteration_policy"]["next_step"], "repair_or_sweep")

    def test_build_research_next_actions_guides_probe_prepare_and_dispatch_review(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-current")
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce and explore", permission_profile="ask_before_dispatch")
        server = ResearchServer(id="gpu-a", label="GPU A", ssh="gpu", remote_cwd="/repo", tags=["4090"])
        shard = ResearchShard(
            id="shard-smoke",
            run_id="rt-current",
            title="Smoke experiment",
            phase="smoke_experiment",
            risk="medium",
            server_id="gpu-a",
            resource_request=ResourceRequest(kind="smoke_experiment", gpu="required", min_vram_gb=12),
        )

        probe_actions = build_research_next_actions(
            project=project,
            run=run,
            shards=[shard],
            servers=[server],
            resource_snapshots=[],
            readiness=[],
            dispatch_decisions=[SchedulerDecision(shard_id="shard-smoke", decision="hold", blocking_reasons=["no fresh resource snapshot"])],
        )

        self.assertEqual(probe_actions[0]["action"], "probe_resources")
        self.assertEqual(probe_actions[0]["server_id"], "gpu-a")
        self.assertIn("no fresh resource snapshot", probe_actions[0]["reason"])

        snapshot = ResearchResourceSnapshot(
            server_id="gpu-a",
            server_label="GPU A",
            online=True,
            remote_cwd_ok=True,
            disk_free_gb=100,
            gpus=[ResearchGpu(index=0, name="RTX 4090", memory_total_mb=24564, memory_free_mb=22000)],
            probe_status="ok",
        )
        prepare_actions = build_research_next_actions(
            project=project,
            run=run,
            shards=[shard],
            servers=[server],
            resource_snapshots=[snapshot],
            readiness=[],
            dispatch_decisions=[SchedulerDecision(shard_id="shard-smoke", decision="blocked", server_id="gpu-a", blocking_reasons=["server gpu-a readiness is unknown"])],
        )

        self.assertEqual(prepare_actions[0]["action"], "prepare_server")
        self.assertEqual(prepare_actions[0]["server_id"], "gpu-a")
        self.assertIn("readiness is unknown", prepare_actions[0]["reason"])

        ready_actions = build_research_next_actions(
            project=project,
            run=run,
            shards=[shard],
            servers=[server],
            resource_snapshots=[snapshot],
            readiness=[ServerReadiness(project_id="current", server_id="gpu-a", remote_workspace="/repo", status="ready")],
            dispatch_decisions=[SchedulerDecision(shard_id="shard-smoke", decision="ask", server_id="gpu-a", reasons=["requires approval before dispatch"])],
        )

        self.assertEqual(ready_actions[0]["action"], "review_dispatch")
        self.assertEqual(ready_actions[0]["shard_id"], "shard-smoke")
        self.assertEqual(ready_actions[0]["server_id"], "gpu-a")

    def test_build_research_next_actions_guides_analysis_after_artifact_collection(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-current")
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce and explore")
        server = ResearchServer(id="gpu-a", label="GPU A", ssh="gpu", remote_cwd="/repo")
        shard = ResearchShard(
            id="shard-results",
            run_id="rt-current",
            title="Collected baseline results",
            phase="experiment_bridge",
            status="collected",
            server_id="gpu-a",
            artifact_status="collected",
        )

        actions = build_research_next_actions(
            project=project,
            run=run,
            shards=[shard],
            servers=[server],
            resource_snapshots=[],
            readiness=[],
            dispatch_decisions=[],
        )

        self.assertEqual(actions[0]["action"], "analyze_results")
        self.assertEqual(actions[0]["shard_id"], "shard-results")
        self.assertIn("collected artifacts", actions[0]["reason"])

        followup_actions = build_research_next_actions(
            project=project,
            run=run,
            shards=[shard],
            servers=[server],
            resource_snapshots=[],
            readiness=[],
            dispatch_decisions=[],
            analysis_memory=[{"shard_id": "shard-results", "summary": "baseline finished; needs ablation next"}],
        )

        self.assertEqual(followup_actions[0]["action"], "plan_followups")
        self.assertEqual(followup_actions[0]["shard_id"], "shard-results")
        self.assertIn("analysis is ready", followup_actions[0]["reason"])

    def test_build_research_next_actions_deduplicates_server_level_probe_actions(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-current")
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce and explore")
        server = ResearchServer(id="gpu-a", label="GPU A", ssh="gpu", remote_cwd="/repo")
        shards = [
            ResearchShard(id="shard-a", run_id=run.id, title="A", phase="analysis", server_id="gpu-a"),
            ResearchShard(id="shard-b", run_id=run.id, title="B", phase="experiment_plan", server_id="gpu-a"),
        ]

        actions = build_research_next_actions(
            project=project,
            run=run,
            shards=shards,
            servers=[server],
            resource_snapshots=[],
            readiness=[],
            dispatch_decisions=[
                SchedulerDecision(shard_id="shard-a", decision="hold", server_id="gpu-a", blocking_reasons=["no fresh resource snapshot"]),
                SchedulerDecision(shard_id="shard-b", decision="hold", server_id="gpu-a", blocking_reasons=["no fresh resource snapshot"]),
            ],
        )

        probe_actions = [action for action in actions if action["action"] == "probe_resources"]
        self.assertEqual(len(probe_actions), 1)
        self.assertEqual(probe_actions[0]["server_id"], "gpu-a")
        self.assertIsNone(probe_actions[0]["shard_id"])

    def test_build_research_next_actions_omits_handled_failures_and_planned_followups(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-current")
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce and explore")
        server = ResearchServer(id="gpu-a", label="GPU A", ssh="gpu", remote_cwd="/repo")
        failed_setup = ResearchShard(
            id="setup-failed",
            run_id=run.id,
            title="Failed setup",
            phase="setup",
            status="failed",
            server_id="gpu-a",
            artifact_status="failed",
        )
        analyzed_smoke = ResearchShard(
            id="smoke-collected",
            run_id=run.id,
            title="Collected smoke",
            phase="experiment_bridge",
            status="collected",
            server_id="gpu-a",
            artifact_status="collected",
        )
        planned_followup = ResearchShard(
            id="followup-smoke-collected-claim",
            run_id=run.id,
            title="Evidence and claim review",
            phase="analysis",
            status="draft",
            server_id="gpu-a",
            depends_on=["smoke-collected"],
        )

        actions = build_research_next_actions(
            project=project,
            run=run,
            shards=[failed_setup, analyzed_smoke, planned_followup],
            servers=[server],
            resource_snapshots=[],
            readiness=[],
            dispatch_decisions=[
                SchedulerDecision(
                    shard_id=planned_followup.id,
                    decision="hold",
                    server_id="gpu-a",
                    blocking_reasons=["no fresh resource snapshot"],
                )
            ],
            analysis_memory=[{"shard_id": analyzed_smoke.id, "summary": "smoke analyzed"}],
        )

        self.assertEqual([action["action"] for action in actions], ["probe_resources"])

    def test_build_research_loop_engine_routes_gate_to_standard_actions(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-current")
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce and explore")
        shard = ResearchShard(
            id="shard-results",
            run_id="rt-current",
            title="Collected baseline results",
            phase="experiment_bridge",
            status="collected",
            server_id="gpu-a",
            artifact_status="collected",
        )
        workflow = {"gate": "create_analysis", "phase": "analyze_results", "workflow": "analysis"}
        loop_status = {
            "stage": "analyze_results",
            "recommended_actions": [
                {"action": "analyze_results", "title": "Analyze collected results", "reason": "collected artifacts", "shard_id": "shard-results"}
            ],
        }

        engine = build_research_loop_engine(
            project=project,
            run=run,
            shards=[shard],
            aris_workflow=workflow,
            loop_status=loop_status,
            analysis_memory=[],
            pending_actions=[],
        )

        self.assertEqual(engine["gate"], "create_analysis")
        self.assertEqual(engine["standard_actions"][0]["action"], "analyze_results")
        self.assertEqual(engine["standard_actions"][0]["shard_id"], "shard-results")
        self.assertEqual(engine["standard_actions"][0]["source"], "gate_router")
        self.assertTrue(engine["standard_actions"][0]["requires_confirmation"])

        with_pending = build_research_loop_engine(
            project=project,
            run=run,
            shards=[shard],
            aris_workflow=workflow,
            loop_status=loop_status,
            analysis_memory=[],
            pending_actions=[
                ResearchAction(
                    id="act-analysis",
                    project_id="current",
                    run_id="rt-current",
                    action="analyze_results",
                    title="Analyze collected results",
                    status="pending",
                    shard_id="shard-results",
                )
            ],
        )

        self.assertEqual(with_pending["standard_actions"], [])
        self.assertEqual(with_pending["blocked_by_pending"][0]["action"], "analyze_results")

    def test_build_research_loop_engine_uses_iteration_policy_after_negative_results(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-current")
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce and explore")
        shard = ResearchShard(
            id="shard-negative",
            run_id="rt-current",
            title="Negative pilot",
            phase="experiment_bridge",
            status="collected",
            artifact_status="collected",
        )
        analysis_memory = [
            {
                "shard_id": "shard-negative",
                "summary": "Collected metrics show no improvement.",
                "result_to_claim": {"verdict": "negative", "claim_supported": "no", "failure_mode": "method_signal"},
                "iteration_policy": {"next_step": "repair_or_sweep", "recommended_shards": ["sanity_check", "repair_sweep"]},
            }
        ]

        engine = build_research_loop_engine(
            project=project,
            run=run,
            shards=[shard],
            aris_workflow={"gate": "plan_next_round", "phase": "result_to_claim", "workflow": "followup"},
            loop_status={"stage": "plan_followups", "recommended_actions": []},
            analysis_memory=analysis_memory,
            pending_actions=[],
        )

        self.assertEqual(engine["result_to_claim"]["verdict"], "negative")
        self.assertEqual(engine["iteration_policy"]["next_step"], "repair_or_sweep")
        self.assertEqual(engine["standard_actions"][0]["action"], "plan_followups")
        self.assertEqual(engine["standard_actions"][0]["payload"]["iteration_policy"]["next_step"], "repair_or_sweep")

    def test_build_research_loop_status_tracks_aris_closed_loop_stages(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-current")
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce and explore")
        server = ResearchServer(id="gpu-a", label="GPU A", ssh="gpu", remote_cwd="/repo")
        workspace = LocalWorkspace(id="ws-current", project_id="current", local_root="D:/repo", git_remote="https://example/repo.git", git_commit="abc123")
        snapshot = CodeSnapshot(
            id="snap-current",
            project_id="current",
            workspace_id="ws-current",
            git_remote="https://example/repo.git",
            branch="main",
            commit="abc123",
        )
        dataset = DatasetPlan(
            id="data-current-main",
            project_id="current",
            label="main",
            source_type="huggingface",
            target_path="/data/main",
            check_command="test -d /data/main",
        )
        ready = ServerReadiness(project_id="current", server_id="gpu-a", remote_workspace="/repo", status="ready")
        draft_shard = ResearchShard(id="shard-draft", run_id="rt-current", title="Baseline", phase="experiment_bridge", server_id="gpu-a")
        running_shard = ResearchShard(id="shard-run", run_id="rt-current", title="Running", phase="experiment_bridge", status="running", server_id="gpu-a")
        completed_shard = ResearchShard(id="shard-done", run_id="rt-current", title="Done", phase="experiment_bridge", status="completed", server_id="gpu-a")
        collected_shard = ResearchShard(id="shard-collected", run_id="rt-current", title="Collected", phase="experiment_bridge", status="collected", server_id="gpu-a", artifact_status="collected")

        no_workspace = build_research_loop_status(
            project=project,
            run=run,
            workspace=None,
            code_snapshot=None,
            dataset_plans=[],
            readiness=[],
            shards=[],
            servers=[server],
            next_actions=[],
            analysis_memory=[],
        )
        self.assertEqual(no_workspace["stage"], "workspace_setup")
        self.assertIn("workspace", no_workspace["blocked_by"])
        self.assertEqual(no_workspace["recommended_actions"][0]["action"], "inspect_workspace")

        readiness_unknown = build_research_loop_status(
            project=project,
            run=run,
            workspace=workspace,
            code_snapshot=snapshot,
            dataset_plans=[dataset],
            readiness=[],
            shards=[draft_shard],
            servers=[server],
            next_actions=[{"action": "prepare_server", "server_id": "gpu-a", "reason": "server gpu-a readiness is unknown"}],
            analysis_memory=[],
        )
        self.assertEqual(readiness_unknown["stage"], "server_readiness")
        self.assertIn("server_readiness", readiness_unknown["blocked_by"])

        running = build_research_loop_status(
            project=project,
            run=run,
            workspace=workspace,
            code_snapshot=snapshot,
            dataset_plans=[dataset],
            readiness=[ready],
            shards=[running_shard],
            servers=[server],
            next_actions=[{"action": "monitor_running", "shard_id": "shard-run"}],
            analysis_memory=[],
        )
        self.assertEqual(running["stage"], "running_experiments")
        self.assertEqual(running["recommended_actions"][0]["action"], "monitor")

        collect = build_research_loop_status(
            project=project,
            run=run,
            workspace=workspace,
            code_snapshot=snapshot,
            dataset_plans=[dataset],
            readiness=[ready],
            shards=[completed_shard],
            servers=[server],
            next_actions=[{"action": "collect_artifacts", "shard_id": "shard-done"}],
            analysis_memory=[],
        )
        self.assertEqual(collect["stage"], "collect_results")
        self.assertEqual(collect["recommended_actions"][0]["action"], "collect_artifacts")

        analyze = build_research_loop_status(
            project=project,
            run=run,
            workspace=workspace,
            code_snapshot=snapshot,
            dataset_plans=[dataset],
            readiness=[ready],
            shards=[collected_shard],
            servers=[server],
            next_actions=[{"action": "analyze_results", "shard_id": "shard-collected"}],
            analysis_memory=[],
        )
        self.assertEqual(analyze["stage"], "analyze_results")
        self.assertEqual(analyze["recommended_actions"][0]["action"], "analyze_results")

        followup = build_research_loop_status(
            project=project,
            run=run,
            workspace=workspace,
            code_snapshot=snapshot,
            dataset_plans=[dataset],
            readiness=[ready],
            shards=[collected_shard],
            servers=[server],
            next_actions=[{"action": "plan_followups", "shard_id": "shard-collected"}],
            analysis_memory=[{"shard_id": "shard-collected", "summary": "baseline works"}],
        )
        self.assertEqual(followup["stage"], "plan_followups")
        self.assertEqual(followup["recommended_actions"][0]["action"], "plan_followups")

    def test_build_research_loop_status_accepts_existing_server_code_for_non_git_workspace(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-current")
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce and explore")
        server = ResearchServer(id="gpu-a", label="GPU A", ssh="gpu", remote_cwd="/root")
        workspace = LocalWorkspace(
            id="ws-current",
            project_id="current",
            local_root="D:/repo",
            inspection_error="git inspection failed: HEAD is missing",
        )
        binding = ProjectServerBinding(
            project_id="current",
            server_id="gpu-a",
            inventory_revision="inventory-1",
            status="accepted",
            code_mode="reuse_existing",
            code_path="/root/ProAssist-ours",
        )

        status = build_research_loop_status(
            project=project,
            run=run,
            workspace=workspace,
            code_snapshot=None,
            resource_bindings=[binding],
            dataset_plans=[],
            readiness=[
                ServerReadiness(
                    project_id="current",
                    server_id="gpu-a",
                    remote_workspace="/root/ProAssist-ours",
                    status="ready",
                )
            ],
            shards=[],
            servers=[server],
            next_actions=[],
            analysis_memory=[],
        )

        self.assertEqual(status["stage"], "experiment_planning")
        self.assertEqual(status["evidence"]["code_source"], "existing_server_binding")
        self.assertNotIn("workspace", status["blocked_by"])
        self.assertNotIn("code_snapshot", status["blocked_by"])

    def test_research_loop_analyzes_collected_results_before_retrying_failed_collection(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-current")
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce and explore")
        server = ResearchServer(id="gpu-a", label="GPU A", ssh="gpu", remote_cwd="/repo")
        workspace = LocalWorkspace(
            id="ws-current",
            project_id="current",
            local_root="D:/repo",
            git_remote="https://example/repo.git",
            git_commit="abc123",
        )
        snapshot = CodeSnapshot(
            id="snap-current",
            project_id="current",
            workspace_id="ws-current",
            git_remote="https://example/repo.git",
            branch="main",
            commit="abc123",
        )
        readiness = ServerReadiness(
            project_id="current",
            server_id="gpu-a",
            remote_workspace="/repo",
            status="ready",
        )
        failed_collection = ResearchShard(
            id="setup-failed",
            run_id="rt-current",
            title="Failed setup",
            phase="setup",
            status="failed",
            server_id="gpu-a",
            artifact_status="failed",
        )
        collected = ResearchShard(
            id="smoke-collected",
            run_id="rt-current",
            title="Collected smoke",
            phase="experiment_bridge",
            status="collected",
            server_id="gpu-a",
            artifact_status="collected",
        )
        next_actions = [
            {"action": "collect_artifacts", "shard_id": "setup-failed", "reason": "collection previously failed"},
            {"action": "analyze_results", "shard_id": "smoke-collected", "reason": "collected artifacts are ready"},
        ]

        loop_status = build_research_loop_status(
            project=project,
            run=run,
            workspace=workspace,
            code_snapshot=snapshot,
            dataset_plans=[],
            readiness=[readiness],
            shards=[failed_collection, collected],
            servers=[server],
            next_actions=next_actions,
            analysis_memory=[],
        )

        self.assertEqual(loop_status["stage"], "analyze_results")
        self.assertEqual(loop_status["recommended_actions"][0]["action"], "analyze_results")
        self.assertEqual(loop_status["recommended_actions"][0]["shard_id"], "smoke-collected")

        workflow = build_aris_workflow_state(
            project=project,
            run=run,
            shards=[failed_collection, collected],
            events=[],
            analysis_memory=[],
            loop_status=loop_status,
        )

        self.assertEqual(workflow["gate"], "create_analysis")
        self.assertEqual(workflow["phase"], "analyze_results")

        analysis_memory = [
            {
                "shard_id": "smoke-collected",
                "summary": "orchestration smoke passed",
                "result_to_claim": {"verdict": "inconclusive", "claim_supported": "partial"},
                "iteration_policy": {"next_step": "clarify_evidence"},
            }
        ]
        followup_status = build_research_loop_status(
            project=project,
            run=run,
            workspace=workspace,
            code_snapshot=snapshot,
            dataset_plans=[],
            readiness=[readiness],
            shards=[failed_collection, collected],
            servers=[server],
            next_actions=[
                {"action": "collect_artifacts", "shard_id": "setup-failed", "reason": "collection previously failed"},
                {"action": "plan_followups", "shard_id": "smoke-collected", "reason": "analysis is ready"},
            ],
            analysis_memory=analysis_memory,
        )

        self.assertEqual(followup_status["stage"], "plan_followups")
        self.assertEqual(followup_status["recommended_actions"][0]["action"], "plan_followups")

        followup_workflow = build_aris_workflow_state(
            project=project,
            run=run,
            shards=[failed_collection, collected],
            events=[],
            analysis_memory=analysis_memory,
            loop_status=followup_status,
        )

        self.assertEqual(followup_workflow["gate"], "plan_next_round")
        self.assertEqual(followup_workflow["phase"], "result_to_claim")

        planned_followup = ResearchShard(
            id="followup-smoke-collected-claim",
            run_id="rt-current",
            title="Evidence and claim review",
            phase="analysis",
            status="draft",
            server_id="gpu-a",
            depends_on=["smoke-collected"],
        )
        planned_status = build_research_loop_status(
            project=project,
            run=run,
            workspace=workspace,
            code_snapshot=snapshot,
            dataset_plans=[],
            readiness=[readiness],
            shards=[failed_collection, collected, planned_followup],
            servers=[server],
            next_actions=[
                {"action": "collect_artifacts", "shard_id": "setup-failed", "reason": "collection previously failed"},
                {"action": "probe_resources", "shard_id": "followup-smoke-collected-claim", "reason": "no fresh resource snapshot"},
            ],
            analysis_memory=analysis_memory,
        )

        self.assertEqual(planned_status["stage"], "resource_probe")
        self.assertEqual(planned_status["recommended_actions"][0]["action"], "probe_resources")

        planned_workflow = build_aris_workflow_state(
            project=project,
            run=run,
            shards=[failed_collection, collected, planned_followup],
            events=[],
            analysis_memory=analysis_memory,
            loop_status=planned_status,
        )

        self.assertEqual(planned_workflow["gate"], "probe_resources")
        self.assertEqual(planned_workflow["phase"], "resource_probe")

    def test_build_research_loop_status_links_pending_actions_for_confirmation(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-current")
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce and explore")
        server = ResearchServer(id="gpu-a", label="GPU A", ssh="gpu", remote_cwd="/repo")
        workspace = LocalWorkspace(id="ws-current", project_id="current", local_root="D:/repo", git_remote="https://example/repo.git", git_commit="abc123")
        snapshot = CodeSnapshot(
            id="snap-current",
            project_id="current",
            workspace_id="ws-current",
            git_remote="https://example/repo.git",
            branch="main",
            commit="abc123",
        )
        shard = ResearchShard(
            id="shard-done",
            run_id="rt-current",
            title="Done",
            phase="experiment_bridge",
            status="completed",
            server_id="gpu-a",
        )
        pending_collect = ResearchAction(
            id="act-collect",
            project_id="current",
            run_id="rt-current",
            action="collect_artifacts",
            title="Collect shard artifacts",
            status="pending",
            server_id="gpu-a",
            shard_id="shard-done",
            requires_confirmation=True,
        )
        completed_collect = replace(pending_collect, id="act-old", status="completed")

        status = build_research_loop_status(
            project=project,
            run=run,
            workspace=workspace,
            code_snapshot=snapshot,
            dataset_plans=[],
            readiness=[ServerReadiness(project_id="current", server_id="gpu-a", remote_workspace="/repo", status="ready")],
            shards=[shard],
            servers=[server],
            next_actions=[{"action": "collect_artifacts", "server_id": "gpu-a", "shard_id": "shard-done"}],
            analysis_memory=[],
            pending_actions=[completed_collect, pending_collect],
        )

        self.assertEqual(status["stage"], "collect_results")
        self.assertEqual(status["recommended_actions"][0]["confirm_action_id"], "act-collect")
        self.assertTrue(status["recommended_actions"][0]["confirmable"])
        self.assertTrue(status["recommended_actions"][0]["requires_confirmation"])

    def test_build_research_loop_status_links_global_pending_action_only_when_unambiguous(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-current")
        run = ResearchRun(id="rt-current", title="Current", objective="Reproduce and explore")
        server = ResearchServer(id="gpu-a", label="GPU A", ssh="gpu", remote_cwd="/repo")
        workspace = LocalWorkspace(id="ws-current", project_id="current", local_root="D:/repo", git_remote="https://example/repo.git", git_commit="abc123")
        snapshot = CodeSnapshot(
            id="snap-current",
            project_id="current",
            workspace_id="ws-current",
            git_remote="https://example/repo.git",
            branch="main",
            commit="abc123",
        )
        shard = ResearchShard(
            id="shard-done",
            run_id="rt-current",
            title="Done",
            phase="experiment_bridge",
            status="completed",
            server_id="gpu-a",
        )
        second_shard = replace(shard, id="shard-second", title="Second")
        global_collect = ResearchAction(
            id="act-collect-all",
            project_id="current",
            run_id="rt-current",
            action="collect_artifacts",
            title="Collect shard artifacts",
            status="pending",
            requires_confirmation=True,
        )
        common = {
            "project": project,
            "run": run,
            "workspace": workspace,
            "code_snapshot": snapshot,
            "dataset_plans": [],
            "readiness": [ServerReadiness(project_id="current", server_id="gpu-a", remote_workspace="/repo", status="ready")],
            "servers": [server],
            "next_actions": [{"action": "collect_artifacts", "server_id": "gpu-a", "shard_id": "shard-done"}],
            "analysis_memory": [],
            "pending_actions": [global_collect],
        }

        single = build_research_loop_status(shards=[shard], **common)
        self.assertEqual(single["recommended_actions"][0]["confirm_action_id"], "act-collect-all")

        ambiguous = build_research_loop_status(shards=[shard, second_shard], **common)
        self.assertNotIn("confirm_action_id", ambiguous["recommended_actions"][0])

    def test_build_aris_workflow_state_tracks_research_phases_and_gates(self):
        project = ResearchProject(id="current", title="Current", active_run_id="rt-current")
        run = ResearchRun(id="rt-current", title="Current", objective="Find ideas and run experiments")

        empty = build_aris_workflow_state(
            project=project,
            run=run,
            shards=[],
            events=[],
            analysis_memory=[],
            loop_status={"stage": "experiment_planning"},
        )
        self.assertEqual(empty["workflow"], "idea_discovery")
        self.assertEqual(empty["phase"], "idea_discovery")
        self.assertEqual(empty["gate"], "generate_research_plan")
        self.assertIn("idea-stage/IDEA_REPORT.md", empty["expected_deliverables"])

        planned = build_aris_workflow_state(
            project=project,
            run=run,
            shards=[ResearchShard(id="shard-plan", run_id="rt-current", title="Plan", phase="experiment_plan")],
            events=[],
            analysis_memory=[],
            loop_status={"stage": "server_readiness"},
        )
        self.assertEqual(planned["workflow"], "experiment_plan")
        self.assertEqual(planned["phase"], "experiment_plan")
        self.assertEqual(planned["gate"], "prepare_servers")
        self.assertIn("refine-logs/EXPERIMENT_PLAN.md", planned["expected_deliverables"])

        running = build_aris_workflow_state(
            project=project,
            run=run,
            shards=[ResearchShard(id="shard-run", run_id="rt-current", title="Run", phase="experiment_bridge", status="running")],
            events=[],
            analysis_memory=[],
            loop_status={"stage": "running_experiments"},
        )
        self.assertEqual(running["workflow"], "execution")
        self.assertEqual(running["phase"], "monitor_experiment")
        self.assertEqual(running["gate"], "wait_for_completion")

        analysis = build_aris_workflow_state(
            project=project,
            run=run,
            shards=[
                ResearchShard(
                    id="shard-collected",
                    run_id="rt-current",
                    title="Collected",
                    phase="experiment_bridge",
                    status="collected",
                    artifact_status="collected",
                )
            ],
            events=[],
            analysis_memory=[],
            loop_status={"stage": "analyze_results"},
        )
        self.assertEqual(analysis["workflow"], "analysis")
        self.assertEqual(analysis["phase"], "analyze_results")
        self.assertEqual(analysis["gate"], "create_analysis")
        self.assertIn("analysis/RESULT_ANALYSIS.md", analysis["expected_deliverables"])

        followup = build_aris_workflow_state(
            project=project,
            run=run,
            shards=[ResearchShard(id="shard-collected", run_id="rt-current", title="Collected", phase="experiment_bridge", status="collected")],
            events=[],
            analysis_memory=[{"shard_id": "shard-collected", "summary": "baseline works"}],
            loop_status={"stage": "plan_followups"},
        )
        self.assertEqual(followup["workflow"], "followup")
        self.assertEqual(followup["phase"], "result_to_claim")
        self.assertEqual(followup["gate"], "plan_next_round")
        self.assertIn("analysis/RESULT_TO_CLAIM.md", followup["expected_deliverables"])

    def test_research_action_ledger_round_trip_and_updates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            action = save_project_action(
                ResearchAction(
                    id="act-probe",
                    project_id="current",
                    run_id="rt-current",
                    action="probe_resources",
                    title="Probe live server resources",
                    reason="user asked to inspect server resources",
                    status="pending",
                    safe_auto=True,
                    requires_confirmation=True,
                    source_event_id="evt-user",
                ),
                path,
            )

            self.assertEqual(action.status, "pending")
            self.assertEqual(action.action, "probe_resources")
            self.assertTrue(action.requires_confirmation)

            updated = save_project_action(
                ResearchAction.from_dict(
                    {
                        **action.to_dict(),
                        "status": "completed",
                        "result": {"snapshots": 1},
                    }
                ),
                path,
            )
            rows = load_project_actions("current", path)

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].id, "act-probe")
            self.assertEqual(rows[0].status, "completed")
            self.assertEqual(updated.result["snapshots"], 1)

    def test_infer_chat_action_intents_recognizes_research_flow_actions(self):
        actions = infer_chat_action_intents(
            "Probe resources, prepare servers, schedule experiments, monitor running jobs, collect artifacts, analyze results, and plan next experiment."
        )
        by_action = {row["action"]: row for row in actions}

        self.assertIn("probe_resources", by_action)
        self.assertIn("prepare_server", by_action)
        self.assertIn("schedule", by_action)
        self.assertIn("monitor", by_action)
        self.assertIn("collect_artifacts", by_action)
        self.assertIn("analyze_results", by_action)
        self.assertIn("plan_followups", by_action)
        self.assertTrue(by_action["probe_resources"]["safe_auto"])
        self.assertTrue(by_action["monitor"]["safe_auto"])
        self.assertFalse(by_action["prepare_server"]["safe_auto"])
        self.assertFalse(by_action["collect_artifacts"]["safe_auto"])
        self.assertFalse(by_action["analyze_results"]["safe_auto"])
        self.assertFalse(by_action["plan_followups"]["safe_auto"])
        self.assertTrue(all(row["requires_confirmation"] for row in actions))

    def test_infer_chat_action_intents_treats_research_progress_summary_as_read_only(self):
        actions = infer_chat_action_intents("看一下我们目前实验推进方向和进度")

        self.assertNotIn("monitor", {row["action"] for row in actions})

    def test_infer_chat_action_intents_still_recognizes_explicit_runtime_monitoring(self):
        actions = infer_chat_action_intents("监控一下实验的运行进度")

        self.assertIn("monitor", {row["action"] for row in actions})

    def test_generate_plan_patch_updates_intent_and_creates_idempotent_shards(self):
        project = ResearchProject(
            id="current",
            title="Compression",
            active_run_id="rt-test",
            intent=ResearchIntent(
                direction="Existing direction",
                constraints=["preserve original constraints"],
                preferred_workflows=["existing-workflow"],
                open_questions=["existing question"],
            ),
        )
        run = ResearchRun(id="rt-test", title="Compression", objective="Explore low-bit KV cache compression")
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
        self.assertIn("no large gpu runs yet", [item.lower() for item in updated_project.intent.constraints])
        self.assertEqual(updated_run.objective, updated_project.intent.direction)
        self.assertEqual(project.intent.constraints, ["preserve original constraints"])
        self.assertEqual(project.intent.preferred_workflows, ["existing-workflow"])
        self.assertEqual(project.intent.open_questions, ["existing question"])
        self.assertEqual(len(shards), 3)
        self.assertEqual(len(second_shards), 3)
        self.assertEqual(sorted(shard.id for shard in shards), sorted(shard.id for shard in second_shards))
        self.assertTrue(all(shard.prompt for shard in shards))
        self.assertTrue(all("low-bit KV cache compression" in shard.prompt for shard in shards))
        self.assertTrue(all("Research project" not in shard.prompt for shard in shards))
        self.assertEqual(shards[0].resource_request.gpu, "none")
        self.assertEqual(second_project.intent.direction, updated_project.intent.direction)
        self.assertEqual(second_run.objective, updated_run.objective)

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


if __name__ == "__main__":
    unittest.main()
