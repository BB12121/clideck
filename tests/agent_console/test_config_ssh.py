import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from agent_console.config import delete_host, discover_ssh_hosts, load_hosts, save_host
from agent_console.collectors.ssh import (
    REMOTE_PROBE,
    REMOTE_MANAGED_SNAPSHOT_DEPLOY_PROBE,
    REMOTE_PROJECT_INSPECTION_PROBE,
    REMOTE_RESEARCH_INVENTORY_PROBE,
    REMOTE_SCREEN_INPUT_PROBE,
    REMOTE_SKILL_MANIFEST_PROBE,
    REMOTE_START_SCREEN_PROBE,
    REMOTE_TIMELINE_PROBE,
    REMOTE_WORKER_LIFECYCLE_PROBE,
    collect_ssh_artifacts,
    collect_ssh_snapshot,
    discover_ssh_research_inventory,
    deploy_ssh_managed_snapshot,
    inspect_ssh_research_project,
    probe_ssh_skill_manifest,
    read_ssh_worker_lifecycle,
    read_ssh_screen_capture,
    read_ssh_timeline,
    send_ssh_screen_input,
    start_ssh_screen_session,
)


class ConfigAndSshCollectorTests(unittest.TestCase):
    def load_hosts_from_text(self, text: str):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent-console.toml"
            path.write_text(text, encoding="utf-8")
            return load_hosts(path)

    def test_missing_config_defaults_to_local_host(self):
        hosts = load_hosts(Path("missing.toml"))

        self.assertEqual(len(hosts), 1)
        self.assertEqual(hosts[0].id, "local")
        self.assertEqual(hosts[0].type, "local")

    def test_minimal_toml_host_defaults_actions_disabled(self):
        hosts = self.load_hosts_from_text(
            '[[hosts]]\nid="gpu-a"\nlabel="GPU A"\ntype="ssh"\nssh="user@gpu-a"\n'
        )

        self.assertEqual(len(hosts), 2)
        self.assertEqual(hosts[0].id, "local")
        self.assertEqual(hosts[1].id, "gpu-a")
        self.assertEqual(hosts[1].label, "GPU A")
        self.assertEqual(hosts[1].type, "ssh")
        self.assertEqual(hosts[1].ssh, "user@gpu-a")
        self.assertFalse(hosts[1].enable_actions)

    def test_local_host_is_retained_when_config_has_only_remote_hosts(self):
        hosts = self.load_hosts_from_text(
            '[[hosts]]\nid="gpu-a"\nlabel="GPU A"\ntype="ssh"\nssh="user@gpu-a"\n'
        )

        self.assertEqual([host.id for host in hosts], ["local", "gpu-a"])

    def test_load_hosts_reads_password(self):
        hosts = self.load_hosts_from_text(
            '[[hosts]]\nid="gpu-a"\nlabel="GPU A"\ntype="ssh"\nssh="user@gpu-a"\npassword="secret"\n'
        )

        self.assertEqual(hosts[1].password, "secret")

    def test_save_host_writes_plaintext_password_locally(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent-console.toml"
            save_host(
                load_hosts(Path("missing.toml"))[0].__class__(
                    id="gpu-a",
                    label="GPU A",
                    type="ssh",
                    ssh="user@gpu-a",
                    password="secret",
                ),
                path,
            )

            text = path.read_text(encoding="utf-8")
            self.assertIn('password = "secret"', text)
            self.assertEqual(load_hosts(path)[1].password, "secret")

    def test_delete_host_removes_remote_and_keeps_local_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent-console.toml"
            host_class = load_hosts(Path("missing.toml"))[0].__class__
            save_host(host_class(id="gpu-a", label="GPU A", type="ssh", ssh="alice@gpu-a"), path)
            save_host(host_class(id="gpu-b", label="GPU B", type="ssh", ssh="bob@gpu-b"), path)

            hosts = delete_host("gpu-a", path)

            self.assertEqual([host.id for host in hosts], ["local", "gpu-b"])
            self.assertEqual([host.id for host in load_hosts(path)], ["local", "gpu-b"])

    def test_delete_host_rejects_local(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                delete_host("local", Path(tmp) / "agent-console.toml")

    def test_discover_ssh_hosts_parses_ssh_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config"
            path.write_text(
                "Host gpu-a\n  HostName 10.0.0.5\n  User alice\n\nHost *.internal\n  User ignored\n",
                encoding="utf-8",
            )

            hosts = discover_ssh_hosts([path])

        self.assertEqual(hosts, [{
            "id": "gpu-a",
            "label": "gpu-a",
            "ssh": "alice@10.0.0.5",
            "source": str(path),
            "hostname": "10.0.0.5",
            "user": "alice",
        }])

    def test_enable_actions_requires_boolean_not_quoted_false(self):
        with self.assertRaisesRegex(ValueError, "hosts\\[0\\]\\.enable_actions"):
            self.load_hosts_from_text(
                '[[hosts]]\nid="gpu-a"\nlabel="GPU A"\nenable_actions="false"\n'
            )

    def test_enable_actions_accepts_actual_boolean(self):
        hosts = self.load_hosts_from_text(
            '[[hosts]]\nid="gpu-a"\nlabel="GPU A"\nenable_actions=true\n'
        )

        self.assertTrue(hosts[1].enable_actions)

    def test_host_id_is_required_and_non_empty(self):
        cases = [
            ("missing id", '[[hosts]]\nlabel="GPU A"\n'),
            ("empty id", '[[hosts]]\nid=""\nlabel="GPU A"\n'),
        ]
        for _, text in cases:
            with self.subTest(text=text):
                with self.assertRaisesRegex(ValueError, "hosts\\[0\\]\\.id"):
                    self.load_hosts_from_text(text)

    def test_timeout_fields_require_positive_integers(self):
        cases = [
            ("poll_interval_seconds", '"fast"'),
            ("connect_timeout_seconds", "true"),
            ("command_timeout_seconds", "0"),
        ]
        for field, value in cases:
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, f"hosts\\[0\\]\\.{field}"):
                    self.load_hosts_from_text(
                        f'[[hosts]]\nid="gpu-a"\nlabel="GPU A"\n{field}={value}\n'
                    )

    def test_collect_ssh_snapshot_parses_valid_json(self):
        payload = {
            "host_id": "gpu-a",
            "host_label": "GPU A",
            "collected_at_ms": 1234,
            "sessions": [],
            "errors": [],
        }

        with patch(
            "agent_console.collectors.ssh.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
        ):
            snapshot = collect_ssh_snapshot("gpu-a", "GPU A", "user@gpu-a")

        self.assertEqual(snapshot.host_id, "gpu-a")
        self.assertEqual(snapshot.host_label, "GPU A")
        self.assertEqual(snapshot.collected_at_ms, 1234)
        self.assertEqual(snapshot.sessions, [])
        self.assertEqual(snapshot.errors, [])

    def test_collect_ssh_snapshot_preserves_remote_sessions(self):
        payload = {
            "host_id": "gpu-a",
            "host_label": "GPU A",
            "collected_at_ms": 1234,
            "sessions": [
                {
                    "key": "gpu-a-codex-existing",
                    "host_id": "gpu-a",
                    "platform": "codex",
                    "source": "cli",
                    "status": "idle",
                    "confidence": "medium",
                    "session_id": "codex-1",
                    "cwd": "/repo",
                    "project_name": "repo",
                    "transcript_path": "/home/me/.codex/sessions/2026/06/rollout-a.jsonl",
                    "resume_command": "cd /repo && codex resume codex-1",
                    "screen_session": "1234.pdn",
                    "evidence": ["session_meta"],
                },
                {
                    "key": "gpu-a-claude-existing",
                    "host_id": "gpu-a",
                    "platform": "claude",
                    "source": "cli",
                    "status": "completed",
                    "confidence": "medium",
                    "session_id": "claude-1",
                    "evidence": ["claude_session_state"],
                },
            ],
            "screen_sessions": [
                {
                    "screen_session": "1234.pdn",
                    "name": "pdn",
                    "state": "detached",
                    "cwd": "/repo",
                    "pid": 1234,
                }
            ],
            "errors": [],
        }

        with patch(
            "agent_console.collectors.ssh.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
        ):
            snapshot = collect_ssh_snapshot("gpu-a", "GPU A", "user@gpu-a")

        self.assertEqual([session.platform for session in snapshot.sessions], ["codex", "claude"])
        self.assertEqual(snapshot.sessions[0].session_id, "codex-1")
        self.assertEqual(snapshot.sessions[0].cwd, "/repo")
        self.assertEqual(snapshot.sessions[0].screen_session, "1234.pdn")
        self.assertEqual(snapshot.sessions[1].session_id, "claude-1")
        self.assertEqual(snapshot.screen_sessions[0]["screen_session"], "1234.pdn")
        self.assertEqual(snapshot.screen_sessions[0]["name"], "pdn")

    def test_remote_probe_scans_claude_and_codex_without_stub_error(self):
        self.assertIn(".claude", REMOTE_PROBE)
        self.assertIn(".codex", REMOTE_PROBE)
        self.assertIn("rollout-", REMOTE_PROBE)
        self.assertNotIn("probe_stub", REMOTE_PROBE)

    def test_remote_probe_exposes_screen_inventory_without_standalone_sessions(self):
        self.assertIn("discover_screen_sessions", REMOTE_PROBE)
        self.assertNotIn("append_standalone_screen_sessions", REMOTE_PROBE)
        self.assertIn('["screen", "-ls"]', REMOTE_PROBE)
        self.assertIn('"screen_sessions": screen_sessions', REMOTE_PROBE)
        self.assertNotIn('"platform": "screen"', REMOTE_PROBE)

    def test_remote_probe_marks_attached_screen_session_running(self):
        self.assertIn('matched["status"] = "running"', REMOTE_PROBE)
        self.assertIn('matched["confidence"] = "high"', REMOTE_PROBE)
        self.assertIn('if matched.get("status") not in TERMINAL_ATTACH_STATUSES:', REMOTE_PROBE)

    def test_remote_probe_keeps_terminal_status_when_screen_is_attached(self):
        self.assertIn('TERMINAL_ATTACH_STATUSES = {"completed", "waiting", "stale"}', REMOTE_PROBE)
        self.assertIn('matched["status"] = "running"', REMOTE_PROBE)

    def test_remote_timeline_probe_reads_transcript_path(self):
        self.assertIn("__PATH_JSON__", REMOTE_TIMELINE_PROBE)
        self.assertIn("__BEFORE_JSON__", REMOTE_TIMELINE_PROBE)
        self.assertIn("timeline", REMOTE_TIMELINE_PROBE)
        self.assertIn("session_meta", REMOTE_TIMELINE_PROBE)
        self.assertIn("next_before", REMOTE_TIMELINE_PROBE)
        self.assertIn("has_more", REMOTE_TIMELINE_PROBE)

    def test_read_ssh_timeline_parses_remote_events(self):
        payload = {
            "timeline": [
                {"type": "event_msg", "payload": {"type": "user_message", "message": "hello"}}
            ],
            "error": None,
            "next_before": 4,
            "has_more": True,
        }
        with patch(
            "agent_console.collectors.ssh._run_probe",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
        ) as run_probe:
            rows, error, next_before, has_more = read_ssh_timeline(
                "user@gpu-a",
                "/home/u/rollout.jsonl",
                password="secret",
                limit=5,
                before=9,
            )

        self.assertIsNone(error)
        self.assertEqual(next_before, 4)
        self.assertTrue(has_more)
        self.assertEqual(rows[0]["payload"]["message"], "hello")
        args = run_probe.call_args.args
        self.assertEqual(args[0], "user@gpu-a")
        self.assertEqual(args[2], "secret")
        self.assertIn("before = 9", args[1])

    def test_read_ssh_timeline_uses_python_none_for_missing_before_cursor(self):
        payload = {"timeline": [], "error": None, "next_before": 0, "has_more": False}
        with patch(
            "agent_console.collectors.ssh._run_probe",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
        ) as run_probe:
            rows, error, next_before, has_more = read_ssh_timeline(
                "user@gpu-a",
                "/home/u/rollout.jsonl",
                limit=5,
            )

        self.assertEqual(rows, [])
        self.assertIsNone(error)
        self.assertEqual(next_before, 0)
        self.assertFalse(has_more)
        probe = run_probe.call_args.args[1]
        self.assertIn("before = None", probe)
        self.assertNotIn("before = null", probe)

    def test_send_ssh_screen_input_uses_remote_probe_and_sends_enter_separately(self):
        with patch(
            "agent_console.collectors.ssh._run_probe",
            return_value=SimpleNamespace(returncode=0, stdout="", stderr=""),
        ) as run_probe:
            error = send_ssh_screen_input(
                "user@gpu-a",
                "1234.pdn",
                "hello \"screen\"\nnext \ud83d\ude00",
                password="secret",
                timeout_seconds=8,
            )

        self.assertIsNone(error)
        args = run_probe.call_args.args
        self.assertEqual(args[0], "user@gpu-a")
        self.assertIn('"1234.pdn"', args[1])
        self.assertIn("text_b64 =", args[1])
        self.assertIn("base64.b64decode", args[1])
        self.assertNotIn("\\ud83d", args[1])
        self.assertNotIn('next\\r', args[1])
        self.assertIn('["screen", "-S", session, "-X", "readbuf", path]', args[1])
        self.assertIn('["screen", "-S", session, "-X", "paste", "."]', args[1])
        self.assertIn("submit = True", args[1])
        self.assertNotIn("submit = true", args[1])
        self.assertIn("__SUBMIT_JSON__", REMOTE_SCREEN_INPUT_PROBE)
        self.assertIn("__TEXT_B64_JSON__", REMOTE_SCREEN_INPUT_PROBE)
        self.assertIn('["screen", "-S", screen_session, "-X", "stuff", chr(13)]', REMOTE_SCREEN_INPUT_PROBE)
        self.assertEqual(args[2], "secret")
        self.assertEqual(args[3], 8)

    def test_send_ssh_screen_input_reports_remote_failure(self):
        with patch(
            "agent_console.collectors.ssh._run_probe",
            return_value=SimpleNamespace(returncode=1, stdout="", stderr="No screen session found"),
        ):
            error = send_ssh_screen_input("user@gpu-a", "missing", "hello")

        self.assertIn("No screen session found", error)

    def test_start_ssh_screen_session_starts_codex_in_screen(self):
        payload = {
            "started": True,
            "screen_session": "codex-test",
            "cwd": "/repo",
            "command": "codex",
        }
        with patch(
            "agent_console.collectors.ssh._run_probe",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
        ) as run_probe:
            result, error = start_ssh_screen_session(
                "user@gpu-a",
                cwd="/repo",
                screen_name="codex-test",
                password="secret",
                timeout_seconds=8,
            )

        self.assertIsNone(error)
        self.assertEqual(result["screen_session"], "codex-test")
        args = run_probe.call_args.args
        self.assertEqual(args[0], "user@gpu-a")
        self.assertIn('"codex-test"', args[1])
        self.assertIn('"codex --dangerously-bypass-approvals-and-sandbox"', args[1])
        self.assertIn('"5L2g5aW9"', args[1])
        self.assertIn("initial_prompt_b64 =", args[1])
        self.assertIn("base64.b64decode", args[1])
        self.assertIn('["screen", "-S", session, "-X", "readbuf", path]', args[1])
        self.assertIn('["screen", "-S", session, "-X", "paste", "."]', args[1])
        self.assertIn('["screen", "-S", name, "-X", "stuff", chr(13)]', args[1])
        self.assertEqual(args[2], "secret")
        self.assertEqual(args[3], 8)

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

    def test_start_screen_probe_waits_for_screen_before_initial_prompt(self):
        self.assertIn("def screen_exists", REMOTE_START_SCREEN_PROBE)
        self.assertIn("def wait_for_screen", REMOTE_START_SCREEN_PROBE)
        self.assertIn("if not wait_for_screen(name)", REMOTE_START_SCREEN_PROBE)
        self.assertIn("time.sleep(2.0)", REMOTE_START_SCREEN_PROBE)
        self.assertIn("def send_text", REMOTE_START_SCREEN_PROBE)
        self.assertIn("screen session exited before it was ready", REMOTE_START_SCREEN_PROBE)
        self.assertIn("screen session disappeared before initial prompt", REMOTE_START_SCREEN_PROBE)

    def test_probe_ssh_skill_manifest_reports_available_and_missing_skills(self):
        payload = {
            "requested": ["experiment-bridge", "run-experiment"],
            "available": [
                {
                    "name": "experiment-bridge",
                    "path": "/root/.codex/skills/experiment-bridge/SKILL.md",
                    "sha256": "a" * 64,
                }
            ],
            "missing": ["run-experiment"],
            "error": None,
        }
        with patch(
            "agent_console.collectors.ssh._run_probe",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
        ) as run_probe:
            manifest, error = probe_ssh_skill_manifest(
                "user@gpu-a",
                ["experiment-bridge", "run-experiment"],
                password="secret",
                timeout_seconds=8,
            )

        self.assertIsNone(error)
        self.assertEqual(manifest["missing"], ["run-experiment"])
        self.assertIn("experiment-bridge", run_probe.call_args.args[1])
        self.assertIn("hashlib.sha256", REMOTE_SKILL_MANIFEST_PROBE)

    def test_start_ssh_screen_session_preflights_skills_and_starts_bounded_worker(self):
        manifest = {
            "requested": ["experiment-bridge"],
            "available": [
                {
                    "name": "experiment-bridge",
                    "path": "/root/.codex/skills/experiment-bridge/SKILL.md",
                    "sha256": "a" * 64,
                }
            ],
            "missing": [],
            "error": None,
        }
        started = {
            "started": True,
            "screen_session": "rt-worker",
            "cwd": "/repo",
            "command": "codex",
            "worker_lifecycle_path": "/repo/.clideck/lifecycle/rt-worker.json",
        }
        with patch(
            "agent_console.collectors.ssh._run_probe",
            side_effect=[
                SimpleNamespace(returncode=0, stdout=json.dumps(manifest), stderr=""),
                SimpleNamespace(returncode=0, stdout=json.dumps(started), stderr=""),
            ],
        ) as run_probe:
            result, error = start_ssh_screen_session(
                "user@gpu-a",
                cwd="/repo",
                screen_name="rt-worker",
                initial_prompt="Run the assigned experiment.",
                full_access=False,
                required_skills=["experiment-bridge"],
                worker_mode=True,
                worker_timeout_seconds=3600,
            )

        self.assertIsNone(error)
        self.assertEqual(result["worker_lifecycle_path"], "/repo/.clideck/lifecycle/rt-worker.json")
        self.assertEqual(result["skill_manifest"]["missing"], [])
        self.assertEqual(run_probe.call_count, 2)
        start_probe = run_probe.call_args_list[1].args[1]
        self.assertIn("worker_mode = True", start_probe)
        self.assertIn("worker_timeout_seconds = 3600", start_probe)
        self.assertIn("worker_full_access = False", start_probe)
        self.assertIn('args = [command_parts[0], "exec"]', start_probe)
        self.assertIn('"--skip-git-repo-check"', start_probe)
        self.assertIn('if not config["full_access"]:', start_probe)
        self.assertIn('args.extend(["--sandbox", "workspace-write"])', start_probe)
        self.assertIn("stderr=subprocess.STDOUT", start_probe)
        self.assertIn("def read_log_tail():", start_probe)
        self.assertIn('"log_path": log_path', start_probe)
        self.assertIn("worker_lifecycle_path", REMOTE_START_SCREEN_PROBE)

    def test_start_ssh_screen_session_blocks_before_launch_when_skill_is_missing(self):
        manifest = {
            "requested": ["experiment-bridge"],
            "available": [],
            "missing": ["experiment-bridge"],
            "error": None,
        }
        with patch(
            "agent_console.collectors.ssh._run_probe",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(manifest), stderr=""),
        ) as run_probe:
            result, error = start_ssh_screen_session(
                "user@gpu-a",
                cwd="/repo",
                screen_name="rt-worker",
                initial_prompt="Run the assigned experiment.",
                required_skills=["experiment-bridge"],
                worker_mode=True,
            )

        self.assertFalse(result["started"])
        self.assertTrue(result["preflight_failed"])
        self.assertIn("experiment-bridge", error)
        self.assertEqual(run_probe.call_count, 1)

    def test_read_ssh_worker_lifecycle_parses_terminal_state(self):
        payload = {
            "exists": True,
            "lifecycle": {
                "status": "completed",
                "started_at": "2026-07-14T01:00:00Z",
                "ended_at": "2026-07-14T01:12:00Z",
                "exit_code": 0,
                "error": None,
            },
            "error": None,
        }
        with patch(
            "agent_console.collectors.ssh._run_probe",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
        ) as run_probe:
            lifecycle, error = read_ssh_worker_lifecycle(
                "user@gpu-a",
                "/repo/.clideck/lifecycle/rt-worker.json",
                password="secret",
                timeout_seconds=8,
            )

        self.assertIsNone(error)
        self.assertEqual(lifecycle["status"], "completed")
        self.assertIn("lifecycle_path", run_probe.call_args.args[1])
        self.assertIn("json.load", REMOTE_WORKER_LIFECYCLE_PROBE)

    def test_project_inspection_probe_is_read_only_and_reports_project_state(self):
        self.assertIn("def safe_check_command", REMOTE_PROJECT_INSPECTION_PROBE)
        self.assertIn('"git", "-C"', REMOTE_PROJECT_INSPECTION_PROBE)
        self.assertIn("nvidia-smi", REMOTE_PROJECT_INSPECTION_PROBE)
        self.assertIn('elif code_status == "stale":\n        status = "stale"', REMOTE_PROJECT_INSPECTION_PROBE)
        self.assertNotIn("git clone", REMOTE_PROJECT_INSPECTION_PROBE)
        self.assertNotIn("pip install", REMOTE_PROJECT_INSPECTION_PROBE)
        self.assertNotIn("conda install", REMOTE_PROJECT_INSPECTION_PROBE)
        self.assertNotIn("rm -rf", REMOTE_PROJECT_INSPECTION_PROBE)
        self.assertNotIn("python -c", REMOTE_PROJECT_INSPECTION_PROBE)
        self.assertNotIn("python3 -c", REMOTE_PROJECT_INSPECTION_PROBE)
        self.assertNotIn('"sh", "-lc"', REMOTE_PROJECT_INSPECTION_PROBE)

    def test_inspect_ssh_research_project_parses_payload(self):
        payload = {
            "remote_workspace": "/srv/repro",
            "workspace_exists": True,
            "git": {"is_repo": True, "commit": "a" * 40, "remote": "https://github.com/example/repro.git"},
            "datasets": [{"id": "data-current-main", "label": "main", "target_path": "/data/main", "status": "ready"}],
            "environment": {"python": "Python 3.11.8", "cuda_available": True},
            "code_status": "ready",
            "data_status": "ready",
            "env_status": "ready",
            "smoke_status": "skipped",
            "status": "ready",
            "error": None,
        }
        with patch(
            "agent_console.collectors.ssh._run_probe",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
        ) as run_probe:
            result, error = inspect_ssh_research_project(
                "user@gpu-a",
                "/srv/repro",
                datasets=[{"id": "data-current-main", "label": "main", "target_path": "/data/main", "check_command": "test -d /data/main"}],
                expected_commit="a" * 40,
                password="secret",
                timeout_seconds=8,
            )

        self.assertIsNone(error)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["datasets"][0]["status"], "ready")
        args = run_probe.call_args.args
        self.assertEqual(args[0], "user@gpu-a")
        self.assertIn("/srv/repro", args[1])
        self.assertIn("data-current-main", args[1])
        self.assertEqual(args[2], "secret")
        self.assertEqual(args[3], 8)

    def test_inspect_ssh_research_project_embeds_nulls_as_valid_python(self):
        import ast

        datasets = [
            {
                "id": "data-main",
                "label": "main",
                "target_path": "/data/main",
                "check_command": None,
            }
        ]
        with patch(
            "agent_console.collectors.ssh._run_probe",
            return_value=SimpleNamespace(returncode=0, stdout="{}", stderr=""),
        ) as run_probe:
            inspect_ssh_research_project(
                "root@gpu-a",
                "/root",
                datasets=datasets,
                expected_commit=None,
            )

        probe = run_probe.call_args.args[1]
        module = ast.parse(probe)
        assignments = {
            node.targets[0].id: eval(
                compile(ast.Expression(node.value), "<probe>", "eval"),
                {"json": json},
            )
            for node in module.body
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
        }
        self.assertEqual(assignments["REMOTE_WORKSPACE"], "/root")
        self.assertEqual(assignments["DATASETS"], datasets)
        self.assertIsNone(assignments["EXPECTED_COMMIT"])

    def test_discover_ssh_research_inventory_parses_non_git_code_and_data(self):
        payload = {
            "roots": ["/workspace", "/data"],
            "code_candidates": [
                {"path": "/workspace/plain", "markers": ["pyproject.toml"], "git": False}
            ],
            "dataset_candidates": [{"path": "/data/corpus", "size_bytes": 4096}],
            "environments": [{"kind": "python", "path": "/usr/bin/python3", "version": "3.11"}],
            "warnings": [],
            "probe_status": "ok",
        }
        with patch(
            "agent_console.collectors.ssh._run_probe",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
        ) as run_probe:
            result, error = discover_ssh_research_inventory(
                "user@gpu-a",
                ["/workspace", "/data"],
                password="secret",
                timeout_seconds=12,
            )

        self.assertIsNone(error)
        self.assertFalse(result["code_candidates"][0]["git"])
        self.assertEqual(result["dataset_candidates"][0]["path"], "/data/corpus")
        probe = run_probe.call_args.args[1]
        self.assertIn("/workspace", probe)
        self.assertIn("MAX_DEPTH = 4", REMOTE_RESEARCH_INVENTORY_PROBE)
        self.assertIn("MAX_RESULTS = 80", REMOTE_RESEARCH_INVENTORY_PROBE)

    def test_remote_inventory_skips_editor_and_conda_internals_as_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "research-project"
            project.mkdir()
            (project / "train.py").write_text("print('train')\n", encoding="utf-8")
            editor = root / ".vscode-server" / "extensions" / "python"
            editor.mkdir(parents=True)
            (editor / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
            conda_internal = root / "miniconda3" / "lib" / "python" / "unittest"
            conda_internal.mkdir(parents=True)
            (conda_internal / "main.py").write_text("print('stdlib')\n", encoding="utf-8")
            probe = REMOTE_RESEARCH_INVENTORY_PROBE.replace(
                "__ROOTS_JSON__",
                json.dumps(json.dumps([str(root)])),
            )
            completed = subprocess.run(
                [sys.executable, "-c", probe],
                capture_output=True,
                text=True,
                check=True,
            )
            payload = json.loads(completed.stdout)

        paths = {Path(row["path"]).name for row in payload["code_candidates"]}
        self.assertIn("research-project", paths)
        self.assertNotIn("python", paths)
        self.assertNotIn("unittest", paths)

    def test_deploy_ssh_managed_snapshot_uploads_archive_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "workspace.tar.gz"
            manifest = Path(tmp) / "manifest.json"
            archive.write_bytes(b"archive")
            manifest.write_text('{"version": 1}', encoding="utf-8")
            client = MagicMock()
            sftp = MagicMock()
            client.open_sftp.return_value = sftp
            stdout = MagicMock()
            stdout.read.return_value = json.dumps(
                {
                    "deployed": True,
                    "remote_workspace": "/root/.clideck-workspaces/demo",
                    "archive_sha256": "abc",
                }
            ).encode("utf-8")
            stderr = MagicMock()
            stderr.read.return_value = b""
            client.exec_command.return_value = (MagicMock(), stdout, stderr)
            with patch("agent_console.collectors.ssh._open_paramiko_client", return_value=client):
                result, error = deploy_ssh_managed_snapshot(
                    "root@gpu-a:2222",
                    archive,
                    manifest,
                    remote_root="/root",
                    project_id="demo",
                    snapshot_id="snap-demo",
                    archive_sha256="abc",
                    password="secret",
                    timeout_seconds=20,
                )

        self.assertIsNone(error)
        self.assertTrue(result["deployed"])
        uploaded = [call.args[1] for call in sftp.put.call_args_list]
        self.assertTrue(any(path.endswith("/workspace.tar.gz") for path in uploaded))
        self.assertTrue(any(path.endswith("/manifest.json") for path in uploaded))
        client.close.assert_called_once()

    def test_managed_snapshot_probe_uses_versioned_create_only_owned_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            source.mkdir()
            (source / "train.py").write_text("print('ok')\n", encoding="utf-8")
            archive = root / "workspace.tar.gz"
            with tarfile.open(archive, "w:gz") as bundle:
                bundle.add(source / "train.py", arcname="train.py")
            manifest = root / "manifest.json"
            manifest.write_text('{"version": 1}', encoding="utf-8")
            import hashlib

            archive_sha256 = hashlib.sha256(archive.read_bytes()).hexdigest()
            remote_root = root / "remote"
            remote_root.mkdir()
            probe = (
                REMOTE_MANAGED_SNAPSHOT_DEPLOY_PROBE.replace(
                    "__ARCHIVE_PATH_JSON__", json.dumps(json.dumps(str(archive)))
                )
                .replace("__MANIFEST_PATH_JSON__", json.dumps(json.dumps(str(manifest))))
                .replace("__REMOTE_ROOT_JSON__", json.dumps(json.dumps(str(remote_root))))
                .replace("__PROJECT_ID_JSON__", json.dumps(json.dumps("demo")))
                .replace("__SNAPSHOT_ID_JSON__", json.dumps(json.dumps("snap-demo")))
                .replace("__EXPECTED_SHA256_JSON__", json.dumps(json.dumps(archive_sha256)))
            )
            first = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
            second = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
            first_payload = json.loads(first.stdout)
            second_payload = json.loads(second.stdout)
            target = Path(first_payload["remote_workspace"])
            ownership = target / ".clideck-snapshot.json"
            ownership.write_text(
                json.dumps({"snapshot_id": "snap-demo", "archive_sha256": "different"}),
                encoding="utf-8",
            )
            collided = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)

        self.assertTrue(first_payload["remote_workspace"].replace("\\", "/").endswith("/.clideck-workspaces/demo/snapshots/snap-demo"))
        self.assertFalse(first_payload["reused"])
        self.assertTrue(second_payload["reused"])
        self.assertNotEqual(collided.returncode, 0)
        self.assertIn("collision", collided.stderr)

    def test_start_ssh_screen_session_rejects_unsafe_screen_name(self):
        result, error = start_ssh_screen_session("user@gpu-a", screen_name="bad name; rm")

        self.assertIsNone(result)
        self.assertIn("screen name", error)

    def test_read_ssh_screen_capture_uses_remote_hardcopy_probe(self):
        payload = {"capture": "line one\nline two", "error": None}
        with patch(
            "agent_console.collectors.ssh._run_probe",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
        ) as run_probe:
            capture, error = read_ssh_screen_capture(
                "user@gpu-a",
                "1234.pdn",
                password="secret",
                timeout_seconds=8,
                limit=25,
            )

        self.assertEqual(capture, "line one\nline two")
        self.assertIsNone(error)
        args = run_probe.call_args.args
        self.assertEqual(args[0], "user@gpu-a")
        self.assertIn('"1234.pdn"', args[1])
        self.assertIn('"hardcopy"', args[1])
        self.assertEqual(args[2], "secret")
        self.assertEqual(args[3], 8)

    def test_collect_ssh_snapshot_nonzero_exit_returns_error(self):
        with patch(
            "agent_console.collectors.ssh.subprocess.run",
            return_value=SimpleNamespace(returncode=255, stdout="", stderr="permission denied"),
        ):
            snapshot = collect_ssh_snapshot("gpu-a", "GPU A", "user@gpu-a")

        self.assertEqual(snapshot.host_id, "gpu-a")
        self.assertEqual(len(snapshot.errors), 1)
        self.assertEqual(snapshot.errors[0].kind, "ssh_exit")
        self.assertIn("permission denied", snapshot.errors[0].message)

    def test_collect_ssh_snapshot_invalid_json_returns_error(self):
        with patch(
            "agent_console.collectors.ssh.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout="{", stderr=""),
        ):
            snapshot = collect_ssh_snapshot("gpu-a", "GPU A", "user@gpu-a")

        self.assertEqual(snapshot.host_id, "gpu-a")
        self.assertEqual(len(snapshot.errors), 1)
        self.assertEqual(snapshot.errors[0].kind, "invalid_json")

    def test_collect_ssh_snapshot_uses_ssh_argument_array_without_shell(self):
        payload = {
            "host_id": "gpu-a",
            "host_label": "GPU A",
            "collected_at_ms": 1234,
            "sessions": [],
            "errors": [],
        }

        with patch(
            "agent_console.collectors.ssh.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
        ) as run_mock:
            collect_ssh_snapshot("gpu-a", "GPU A", "user@gpu-a", timeout_seconds=7)

        run_mock.assert_called_once()
        args, kwargs = run_mock.call_args
        self.assertEqual(args[0], ["ssh", "user@gpu-a", "python3", "-"])
        self.assertNotIn("shell", kwargs)
        self.assertTrue(kwargs["capture_output"])
        self.assertTrue(kwargs["text"])
        self.assertEqual(kwargs["timeout"], 7)

    @patch("agent_console.collectors.ssh._run_probe_paramiko")
    def test_collect_ssh_snapshot_uses_paramiko_when_password_is_saved(self, run_paramiko):
        payload = {
            "host_id": "gpu-a",
            "host_label": "GPU A",
            "collected_at_ms": 1234,
            "sessions": [],
            "errors": [],
        }
        run_paramiko.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")

        snapshot = collect_ssh_snapshot("gpu-a", "GPU A", "user@gpu-a", password="secret", timeout_seconds=9)

        self.assertEqual(snapshot.host_id, "gpu-a")
        run_paramiko.assert_called_once()
        args = run_paramiko.call_args.args
        self.assertEqual(args[0], "user@gpu-a")
        self.assertEqual(args[2], "secret")
        self.assertEqual(args[3], 9)

    def test_collect_ssh_artifacts_decodes_small_files_and_reports_skips(self):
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

    def test_collect_ssh_artifacts_probe_constrains_paths_to_remote_cwd(self):
        payload = {"files": [], "skipped": [], "error": None}
        with patch(
            "agent_console.collectors.ssh._run_probe",
            return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
        ) as run_probe:
            files, skipped, error = collect_ssh_artifacts(
                "user@gpu-a",
                "/repo",
                ["**/*"],
                [],
                password="secret",
                timeout_seconds=9,
            )

        self.assertEqual(files, [])
        self.assertEqual(skipped, [])
        self.assertIsNone(error)
        probe = run_probe.call_args.args[1]
        self.assertIn("os.path.realpath(root)", probe)
        self.assertIn("candidate_real = os.path.realpath(path)", probe)
        self.assertIn("os.path.commonpath([root_real, candidate_real])", probe)
        self.assertIn("outside_remote_cwd", probe)


if __name__ == "__main__":
    unittest.main()
