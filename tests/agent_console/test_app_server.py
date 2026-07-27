import json
import unittest
from unittest.mock import patch

from agent_console.app_server import CodexAppServerClient


class FakeStdin:
    def __init__(self):
        self.writes = []

    def write(self, value):
        self.writes.append(value)

    def flush(self):
        pass


class FakeProcess:
    def __init__(self):
        self.stdin = FakeStdin()


class CodexAppServerClientTests(unittest.TestCase):
    def test_start_thread_returns_app_server_thread_id(self):
        client = CodexAppServerClient()
        thread_id = "019f5211-1111-7111-8111-111111111111"

        with patch.object(
            client,
            "request",
            return_value={"thread": {"id": thread_id}},
        ) as request:
            result = client.start_thread(cwd="C:/research", model="gpt-5.6-sol")

        self.assertEqual(result, thread_id)
        request.assert_called_once_with(
            "thread/start",
            {"cwd": "C:/research", "model": "gpt-5.6-sol"},
        )

    def test_start_turn_sends_selected_model_and_reasoning_effort(self):
        client = CodexAppServerClient()

        with (
            patch.object(client, "_ensure_started"),
            patch.object(
                client,
                "request",
                side_effect=[{}, {"turn": {"id": "turn-1", "status": "inProgress"}}],
            ) as request,
        ):
            client.start_turn(
                "thread-1",
                "continue",
                model="gpt-5.5",
                effort="high",
            )

        self.assertEqual(request.call_args_list[1].args[0], "turn/start")
        self.assertEqual(
            request.call_args_list[1].args[1],
            {
                "threadId": "thread-1",
                "input": [{"type": "text", "text": "continue"}],
                "model": "gpt-5.5",
                "effort": "high",
            },
        )

    def test_start_turn_sends_native_turn_policies(self):
        client = CodexAppServerClient()
        sandbox_policy = {"type": "workspaceWrite", "writableRoots": ["C:/research"]}
        output_schema = {"type": "object", "properties": {"summary": {"type": "string"}}}

        with (
            patch.object(client, "_ensure_started"),
            patch.object(
                client,
                "request",
                return_value={"turn": {"id": "turn-new", "status": "inProgress"}},
            ) as request,
        ):
            client.start_turn(
                "thread-1",
                "begin",
                cwd="C:/research",
                approval_policy="on-request",
                sandbox_policy=sandbox_policy,
                output_schema=output_schema,
                resume=False,
            )

        request.assert_called_once_with(
            "turn/start",
            {
                "threadId": "thread-1",
                "input": [{"type": "text", "text": "begin"}],
                "cwd": "C:/research",
                "approvalPolicy": "on-request",
                "sandboxPolicy": sandbox_policy,
                "outputSchema": output_schema,
            },
            timeout=20,
        )

    def test_start_turn_skips_resume_for_new_thread(self):
        client = CodexAppServerClient()

        with (
            patch.object(client, "_ensure_started"),
            patch.object(
                client,
                "request",
                return_value={"turn": {"id": "turn-new", "status": "inProgress"}},
            ) as request,
        ):
            result = client.start_turn(
                "019f5211-4444-7444-8444-444444444444",
                "begin",
                resume=False,
            )

        self.assertEqual(result.turn_id, "turn-new")
        request.assert_called_once_with(
            "turn/start",
            {
                "threadId": "019f5211-4444-7444-8444-444444444444",
                "input": [{"type": "text", "text": "begin"}],
            },
            timeout=20,
        )

    def test_list_models_collects_paginated_app_server_catalog(self):
        client = CodexAppServerClient()
        first = {
            "id": "gpt-5.5",
            "model": "gpt-5.5",
            "displayName": "GPT-5.5",
            "supportedReasoningEfforts": [{"reasoningEffort": "medium", "description": "Balanced"}],
        }
        second = {
            "id": "gpt-5.4-mini",
            "model": "gpt-5.4-mini",
            "displayName": "GPT-5.4 mini",
            "supportedReasoningEfforts": [{"reasoningEffort": "low", "description": "Fast"}],
        }

        with patch.object(
            client,
            "request",
            side_effect=[
                {"data": [first], "nextCursor": "page-2"},
                {"data": [second], "nextCursor": None},
            ],
        ) as request:
            models = client.list_models()

        self.assertEqual(models, [first, second])
        self.assertEqual(
            [row.args for row in request.call_args_list],
            [
                ("model/list", {"limit": 100}),
                ("model/list", {"limit": 100, "cursor": "page-2"}),
            ],
        )

    def test_start_turn_tracks_active_turn_and_interrupts_exact_turn(self):
        client = CodexAppServerClient()

        with (
            patch.object(client, "_ensure_started"),
            patch.object(
                client,
                "request",
                side_effect=[{}, {"turn": {"id": "turn-1", "status": "inProgress"}}, {}],
            ) as request,
        ):
            result = client.start_turn("thread-1", "continue")
            interrupted = client.interrupt_turn("thread-1")

        self.assertEqual(result.turn_id, "turn-1")
        self.assertEqual(client.active_turn("thread-1"), "turn-1")
        self.assertEqual(interrupted, {"thread_id": "thread-1", "turn_id": "turn-1"})
        request.assert_called_with(
            "turn/interrupt",
            {"threadId": "thread-1", "turnId": "turn-1"},
        )

    def test_turn_notifications_track_and_clear_active_turn(self):
        client = CodexAppServerClient()

        client._handle_message(
            {
                "jsonrpc": "2.0",
                "method": "turn/started",
                "params": {
                    "threadId": "thread-1",
                    "turn": {"id": "turn-1", "status": "inProgress"},
                },
            }
        )
        self.assertEqual(client.active_turn("thread-1"), "turn-1")

        client._handle_message(
            {
                "jsonrpc": "2.0",
                "method": "turn/completed",
                "params": {
                    "threadId": "thread-1",
                    "turn": {"id": "turn-1", "status": "interrupted"},
                },
            }
        )

        self.assertIsNone(client.active_turn("thread-1"))

    def test_mark_turn_failed_clears_orphaned_active_turn(self):
        client = CodexAppServerClient()
        client._active_turns["thread-1"] = "turn-orphaned"

        terminal = client.mark_turn_failed(
            "thread-1",
            "turn-orphaned",
            message="turn disappeared",
            codex_error_info="orphanedTurn",
        )

        self.assertIsNone(client.active_turn("thread-1"))
        self.assertEqual(terminal["status"], "failed")
        self.assertEqual(terminal["codex_error_info"], "orphanedTurn")
        self.assertEqual(client.terminal_turn("thread-1", "turn-orphaned"), terminal)

    def test_standalone_error_notification_records_terminal_turn(self):
        client = CodexAppServerClient()
        client._active_turns["thread-1"] = "turn-1"

        client._handle_message(
            {
                "jsonrpc": "2.0",
                "method": "error",
                "params": {
                    "threadId": "thread-1",
                    "turnId": "turn-1",
                    "willRetry": False,
                    "error": {
                        "message": "Codex ran out of room in the model's context window.",
                        "codexErrorInfo": "contextWindowExceeded",
                    },
                },
            }
        )

        terminal = client.terminal_turn("thread-1", "turn-1")
        self.assertEqual(terminal["status"], "failed")
        self.assertEqual(terminal["codex_error_info"], "contextWindowExceeded")
        self.assertIn("ran out of room", terminal["message"])
        self.assertIsNone(client.active_turn("thread-1"))

    def test_turn_completed_notification_records_nested_error(self):
        client = CodexAppServerClient()

        client._handle_message(
            {
                "jsonrpc": "2.0",
                "method": "turn/completed",
                "params": {
                    "threadId": "thread-2",
                    "turn": {
                        "id": "turn-2",
                        "status": "failed",
                        "items": [],
                        "error": {
                            "message": "usage exhausted",
                            "codexErrorInfo": "usageLimitExceeded",
                        },
                    },
                },
            }
        )

        terminal = client.terminal_turn("thread-2", "turn-2")
        self.assertEqual(
            terminal,
            {
                "thread_id": "thread-2",
                "turn_id": "turn-2",
                "status": "failed",
                "message": "usage exhausted",
                "codex_error_info": "usageLimitExceeded",
            },
        )

    def test_read_turn_recovers_exact_terminal_state_from_persisted_thread(self):
        client = CodexAppServerClient()
        with patch.object(
            client,
            "request",
            return_value={
                "thread": {
                    "id": "thread-3",
                    "turns": [
                        {"id": "turn-old", "status": "completed", "items": []},
                        {
                            "id": "turn-3",
                            "status": "failed",
                            "items": [],
                            "error": {
                                "message": "context full",
                                "codexErrorInfo": "contextWindowExceeded",
                            },
                        },
                    ],
                }
            },
        ) as request:
            terminal = client.read_turn("thread-3", "turn-3")

        request.assert_called_once_with("thread/read", {"threadId": "thread-3", "includeTurns": True})
        self.assertEqual(terminal["turn_id"], "turn-3")
        self.assertEqual(terminal["codex_error_info"], "contextWindowExceeded")
        self.assertEqual(client.terminal_turn("thread-3", "turn-3"), terminal)

    def test_read_turn_treats_completed_turn_without_agent_message_as_failed(self):
        client = CodexAppServerClient()
        with patch.object(
            client,
            "request",
            return_value={
                "thread": {
                    "id": "thread-legacy",
                    "turns": [
                        {
                            "id": "turn-legacy",
                            "status": "completed",
                            "items": [
                                {
                                    "id": "item-user",
                                    "type": "userMessage",
                                    "content": [{"type": "text", "text": "large manager prompt"}],
                                }
                            ],
                            "error": None,
                        }
                    ],
                }
            },
        ):
            terminal = client.read_turn("thread-legacy", "turn-legacy")

        self.assertEqual(terminal["status"], "failed")
        self.assertEqual(terminal["codex_error_info"], "missingAssistantResponse")
        self.assertIn("without an assistant response", terminal["message"])

    def test_read_turn_preserves_agent_items_for_restart_reconciliation(self):
        client = CodexAppServerClient()
        agent_item = {"id": "item-agent", "type": "agentMessage", "text": '{"plan_operations": []}'}
        with patch.object(
            client,
            "request",
            return_value={
                "thread": {
                    "id": "thread-success",
                    "turns": [
                        {
                            "id": "turn-success",
                            "status": "completed",
                            "items": [
                                {"id": "item-user", "type": "userMessage", "content": []},
                                agent_item,
                            ],
                            "error": None,
                        }
                    ],
                }
            },
        ):
            state = client.read_turn("thread-success", "turn-success")

        self.assertEqual(state["status"], "completed")
        self.assertEqual(state["items"], [agent_item])

    def test_read_turn_reports_in_progress_after_restart(self):
        client = CodexAppServerClient()
        with patch.object(
            client,
            "request",
            return_value={
                "thread": {
                    "id": "thread-running",
                    "turns": [
                        {"id": "turn-running", "status": "inProgress", "items": [], "error": None}
                    ],
                }
            },
        ):
            state = client.read_turn("thread-running", "turn-running")

        self.assertEqual(state["status"], "inProgress")
        self.assertEqual(state["thread_id"], "thread-running")
        self.assertEqual(state["turn_id"], "turn-running")

    def test_read_turn_hydrates_completed_cache_when_items_are_missing(self):
        client = CodexAppServerClient()
        client._handle_message(
            {
                "jsonrpc": "2.0",
                "method": "turn/completed",
                "params": {
                    "threadId": "thread-cache",
                    "turn": {"id": "turn-cache", "status": "completed", "items": []},
                },
            }
        )
        agent_item = {"id": "item-agent", "type": "agentMessage", "text": '{"plan_operations": []}'}
        with patch.object(
            client,
            "request",
            return_value={
                "thread": {
                    "id": "thread-cache",
                    "turns": [
                        {
                            "id": "turn-cache",
                            "status": "completed",
                            "items": [agent_item],
                            "error": None,
                        }
                    ],
                }
            },
        ) as request:
            state = client.read_turn("thread-cache", "turn-cache")

        request.assert_called_once()
        self.assertEqual(state["items"], [agent_item])

    def test_interrupt_turn_requires_an_active_turn(self):
        client = CodexAppServerClient()

        with self.assertRaisesRegex(KeyError, "no active turn"):
            client.interrupt_turn("thread-1")

    def test_server_approval_request_is_listed_and_resolved(self):
        client = CodexAppServerClient()
        client._process = FakeProcess()

        client._handle_message(
            {
                "jsonrpc": "2.0",
                "id": "approval-1",
                "method": "item/commandExecution/requestApproval",
                "params": {
                    "threadId": "thread-1",
                    "turnId": "turn-1",
                    "itemId": "item-1",
                    "command": "npm test",
                    "cwd": "/repo",
                    "reason": "requires network access",
                    "startedAtMs": 123,
                },
            }
        )

        approvals = client.pending_approvals("thread-1")

        self.assertEqual(len(approvals), 1)
        self.assertEqual(approvals[0]["id"], "approval-1")
        self.assertEqual(approvals[0]["thread_id"], "thread-1")
        self.assertEqual(approvals[0]["kind"], "command")
        self.assertEqual(approvals[0]["title"], "Command approval")
        self.assertEqual(approvals[0]["detail"], "npm test")
        self.assertEqual(approvals[0]["reason"], "requires network access")

        resolved = client.resolve_approval("approval-1", "acceptForSession")

        self.assertTrue(resolved["resolved"])
        self.assertEqual(client.pending_approvals("thread-1"), [])
        response = json.loads(client._process.stdin.writes[-1])
        self.assertEqual(response["id"], "approval-1")
        self.assertEqual(response["result"], {"decision": "acceptForSession"})

    def test_permission_approval_decline_grants_empty_permissions(self):
        client = CodexAppServerClient()
        client._process = FakeProcess()

        client._handle_message(
            {
                "jsonrpc": "2.0",
                "id": "permissions-1",
                "method": "item/permissions/requestApproval",
                "params": {
                    "threadId": "thread-1",
                    "turnId": "turn-1",
                    "itemId": "item-1",
                    "cwd": "/repo",
                    "permissions": {"network": {"enabled": True}},
                    "reason": "needs network",
                    "startedAtMs": 123,
                },
            }
        )

        client.resolve_approval("permissions-1", "decline")

        response = json.loads(client._process.stdin.writes[-1])
        self.assertEqual(response["result"], {"permissions": {}, "scope": "turn"})


if __name__ == "__main__":
    unittest.main()
