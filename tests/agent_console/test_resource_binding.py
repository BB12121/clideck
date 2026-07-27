import tempfile
import unittest
from pathlib import Path

from agent_console.resource_binding import (
    ProjectServerBinding,
    build_resource_candidate_packet,
    select_deterministic_binding,
)
from agent_console.research import (
    CodeSnapshot,
    DatasetPlan,
    LocalWorkspace,
    ResearchIntent,
    ResearchProject,
    ServerInventorySnapshot,
    load_project_server_bindings,
    save_project_server_binding,
)


class ResourceBindingTests(unittest.TestCase):
    def project(self) -> ResearchProject:
        return ResearchProject(
            id="proassist-ours",
            title="ProAssist Ours",
            intent=ResearchIntent(direction="Reproduce ProAssist and improve temporal assistance"),
        )

    def workspace(self) -> LocalWorkspace:
        return LocalWorkspace(
            id="ws-proassist-ours",
            project_id="proassist-ours",
            local_root=r"D:\research\ProAssist-ours",
        )

    def snapshot(self) -> CodeSnapshot:
        return CodeSnapshot(
            id="snap-proassist",
            project_id="proassist-ours",
            workspace_id="ws-proassist-ours",
            source_kind="managed_archive",
            sync_policy="managed_archive",
            content_sha256="content-abc",
            archive_path="projects/proassist/snapshot.tar.gz",
            manifest_path="projects/proassist/manifest.json",
            archive_sha256="archive-abc",
        )

    def dataset_plan(self) -> DatasetPlan:
        return DatasetPlan(
            id="dataset-proassist-main",
            project_id="proassist-ours",
            label="ego4d",
            source_type="huggingface",
            target_path="/root/autodl-tmp/huggingface/datasets/ego4d",
            check_command="test -d /root/autodl-tmp/huggingface/datasets/ego4d",
            command="python scripts/download_ego4d.py",
        )

    def test_project_server_binding_round_trip_preserves_version_and_dataset_state(self):
        binding = ProjectServerBinding(
            project_id="proassist-ours",
            server_id="gpu-a",
            inventory_revision="inventory-1",
            version=3,
            status="accepted",
            code_mode="managed_deploy",
            code_path="/root/.clideck-workspaces/proassist-ours/snapshots/snap-proassist",
            dataset_bindings=[
                {
                    "plan_id": "dataset-proassist-main",
                    "state": "download_required",
                    "target_path": "/data/ego4d",
                }
            ],
            environment_path="/root/miniconda3/envs/proassist",
            environment_kind="conda",
            confidence=0.94,
            evidence=["managed snapshot deploy is isolated", "environment name matches project"],
        )

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            saved = save_project_server_binding(binding, path)
            loaded = load_project_server_bindings("proassist-ours", path)

        self.assertEqual(saved.version, 3)
        self.assertEqual(loaded, [saved])
        self.assertEqual(loaded[0].dataset_bindings[0]["state"], "download_required")

    def test_no_local_dataset_is_accepted_as_server_download_required(self):
        inventory = ServerInventorySnapshot(
            server_id="gpu-a",
            server_label="GPU A",
            code_candidates=[
                {
                    "path": "/root/.clideck-workspaces/proassist-ours/snapshots/snap-proassist",
                    "markers": ["setup.py", "requirements.txt"],
                    "content_sha256": "content-abc",
                    "git": False,
                }
            ],
            dataset_candidates=[],
            environments=[
                {"kind": "conda", "path": "/root/miniconda3/envs/proassist", "version": None}
            ],
            observed_at="2026-07-12T07:00:00Z",
        )

        packet = build_resource_candidate_packet(
            self.project(),
            self.workspace(),
            self.snapshot(),
            [self.dataset_plan()],
            inventory,
        )
        binding = select_deterministic_binding(packet)

        self.assertEqual(binding.status, "accepted")
        self.assertEqual(binding.code_mode, "reuse_existing")
        self.assertEqual(binding.dataset_bindings[0]["state"], "download_required")
        self.assertEqual(binding.environment_path, "/root/miniconda3/envs/proassist")

    def test_matching_directory_name_requires_fingerprint_inspection_before_reuse(self):
        inventory = ServerInventorySnapshot(
            server_id="gpu-a",
            server_label="GPU A",
            code_candidates=[
                {
                    "path": "/root/ProAssist-ours",
                    "markers": ["setup.py", "requirements.txt"],
                    "git": False,
                }
            ],
            observed_at="2026-07-12T07:00:00Z",
        )

        packet = build_resource_candidate_packet(
            self.project(), self.workspace(), self.snapshot(), [], inventory
        )
        binding = select_deterministic_binding(packet)

        self.assertEqual(binding.status, "needs_inspection")
        self.assertEqual(binding.code_mode, "inspect_needed")
        self.assertEqual(binding.code_path, "/root/ProAssist-ours")

    def test_equally_ranked_code_candidates_require_conversation_confirmation(self):
        inventory = ServerInventorySnapshot(
            server_id="gpu-a",
            server_label="GPU A",
            code_candidates=[
                {"path": "/root/ProAssist-ours", "markers": ["setup.py"], "git": False},
                {"path": "/workspace/ProAssist-ours", "markers": ["setup.py"], "git": False},
            ],
            observed_at="2026-07-12T07:00:00Z",
        )

        packet = build_resource_candidate_packet(
            self.project(), self.workspace(), self.snapshot(), [], inventory
        )
        binding = select_deterministic_binding(packet)

        self.assertEqual(binding.status, "needs_confirmation")
        self.assertIsNone(binding.code_path)
        self.assertEqual(len(packet.code_candidates), 3)
        self.assertEqual(packet.code_candidates[-1].metadata["mode"], "managed_deploy")

    def test_project_variant_name_prefers_ours_over_upstream_repository(self):
        inventory = ServerInventorySnapshot(
            server_id="gpu-a",
            server_label="GPU A",
            code_candidates=[
                {"path": "/root/ProAssist", "markers": ["setup.py"], "git": True},
                {"path": "/root/ProAssist-ours", "markers": ["setup.py"], "git": True},
            ],
            observed_at="2026-07-12T07:00:00Z",
        )

        packet = build_resource_candidate_packet(
            self.project(), self.workspace(), self.snapshot(), [], inventory
        )
        binding = select_deterministic_binding(packet)

        self.assertEqual(binding.status, "needs_inspection")
        self.assertEqual(binding.code_path, "/root/ProAssist-ours")
        self.assertGreater(packet.code_candidates[0].score, packet.code_candidates[1].score)

    def test_project_specific_environment_and_unplanned_data_rank_above_generic_resources(self):
        inventory = ServerInventorySnapshot(
            server_id="gpu-a",
            server_label="GPU A",
            dataset_candidates=[
                {"path": "/root/AEM/data", "size_bytes": 1024},
                {"path": "/root/ProAssist-ours/mmassist/datasets", "size_bytes": 2048},
            ],
            environments=[
                {"kind": "conda", "path": "/root/miniconda3", "version": None},
                {"kind": "conda", "path": "/root/miniconda3/envs/proassist", "version": None},
            ],
            observed_at="2026-07-12T07:00:00Z",
        )

        packet = build_resource_candidate_packet(
            self.project(), self.workspace(), self.snapshot(), [], inventory
        )

        self.assertEqual(packet.environment_candidates[0].path, "/root/miniconda3/envs/proassist")
        self.assertGreater(packet.environment_candidates[0].score, packet.environment_candidates[1].score)
        self.assertEqual(packet.dataset_candidates[0].path, "/root/ProAssist-ours/mmassist/datasets")
        self.assertGreater(packet.dataset_candidates[0].score, packet.dataset_candidates[1].score)


if __name__ == "__main__":
    unittest.main()
