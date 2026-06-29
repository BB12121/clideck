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

    def test_load_research_state_raises_on_malformed_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text("{not valid json", encoding="utf-8")

            with self.assertRaises(json.JSONDecodeError):
                load_research_runs(path)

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


if __name__ == "__main__":
    unittest.main()
