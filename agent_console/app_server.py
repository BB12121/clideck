from __future__ import annotations

import json
import queue
import shutil
import subprocess
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any


APP_SERVER_TIMEOUT_SECONDS = 20
TERMINAL_TURN_CACHE_SIZE = 2_000


@dataclass
class AppServerResult:
    mode: str
    thread_id: str
    turn_id: str | None = None
    response: dict[str, Any] | None = None


class CodexAppServerClient:
    def __init__(self, *, command: str | None = None) -> None:
        self.command = command
        self._process: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._pending_approvals: dict[str, dict[str, Any]] = {}
        self._active_turns: dict[str, str] = {}
        self._terminal_turns: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
        self._notifications: list[dict[str, Any]] = []
        self._reader: threading.Thread | None = None

    def close(self) -> None:
        with self._lock:
            process = self._process
            self._process = None
        if process and process.poll() is None:
            process.terminate()

    def start_thread(self, *, cwd: str | None = None, model: str | None = None) -> str:
        params: dict[str, Any] = {}
        if cwd:
            params["cwd"] = cwd
        if model:
            params["model"] = model
        result = self.request("thread/start", params)
        thread = result.get("thread") if isinstance(result.get("thread"), dict) else {}
        thread_id = thread.get("id") if isinstance(thread.get("id"), str) else None
        if not thread_id:
            raise RuntimeError("Codex app-server thread/start returned no thread id")
        return thread_id

    def resume_thread(
        self,
        thread_id: str,
        *,
        cwd: str | None = None,
        path: str | None = None,
    ) -> str:
        params: dict[str, Any] = {"threadId": thread_id}
        if cwd:
            params["cwd"] = cwd
        if path:
            params["path"] = path
        result = self.request("thread/resume", params)
        thread = result.get("thread") if isinstance(result.get("thread"), dict) else {}
        resumed_id = thread.get("id") if isinstance(thread.get("id"), str) else thread_id
        return resumed_id

    def start_turn(
        self,
        thread_id: str,
        text: str,
        *,
        cwd: str | None = None,
        path: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        approval_policy: str | dict[str, Any] | None = None,
        sandbox_policy: dict[str, Any] | None = None,
        output_schema: dict[str, Any] | None = None,
        resume: bool = True,
    ) -> AppServerResult:
        self._ensure_started()
        if resume:
            self.resume_thread(thread_id, cwd=cwd, path=path)
        turn_params: dict[str, Any] = {
            "threadId": thread_id,
            "input": [{"type": "text", "text": text}],
        }
        if model:
            turn_params["model"] = model
        if effort:
            turn_params["effort"] = effort
        if cwd is not None:
            turn_params["cwd"] = cwd
        if approval_policy is not None:
            turn_params["approvalPolicy"] = (
                dict(approval_policy) if isinstance(approval_policy, dict) else approval_policy
            )
        if sandbox_policy is not None:
            turn_params["sandboxPolicy"] = dict(sandbox_policy)
        if output_schema is not None:
            turn_params["outputSchema"] = dict(output_schema)
        result = self.request("turn/start", turn_params, timeout=APP_SERVER_TIMEOUT_SECONDS)
        turn = result.get("turn") if isinstance(result.get("turn"), dict) else {}
        turn_id = turn.get("id") if isinstance(turn.get("id"), str) else None
        if turn_id:
            with self._lock:
                self._active_turns[thread_id] = turn_id
        return AppServerResult(mode="app-server", thread_id=thread_id, turn_id=turn_id, response=result)

    def list_models(self) -> list[dict[str, Any]]:
        models: list[dict[str, Any]] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        for _page in range(20):
            params: dict[str, Any] = {"limit": 100}
            if cursor:
                params["cursor"] = cursor
            result = self.request("model/list", params)
            data = result.get("data")
            if isinstance(data, list):
                models.extend(row for row in data if isinstance(row, dict))
            next_cursor = result.get("nextCursor")
            if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        return models

    def active_turn(self, thread_id: str) -> str | None:
        with self._lock:
            return self._active_turns.get(thread_id)

    def terminal_turn(self, thread_id: str, turn_id: str) -> dict[str, Any] | None:
        with self._lock:
            terminal = self._terminal_turns.get((thread_id, turn_id))
            return dict(terminal) if terminal is not None else None

    def mark_turn_failed(
        self,
        thread_id: str,
        turn_id: str,
        *,
        message: str,
        codex_error_info: str,
    ) -> dict[str, Any]:
        terminal = {
            "thread_id": thread_id,
            "turn_id": turn_id,
            "status": "failed",
            "message": message,
            "codex_error_info": codex_error_info,
        }
        self._remember_terminal_turn(terminal)
        return dict(terminal)

    def read_turn(self, thread_id: str, turn_id: str) -> dict[str, Any] | None:
        cached = self.terminal_turn(thread_id, turn_id)
        if cached is not None and not (cached.get("status") == "completed" and "items" not in cached):
            return cached
        result = self.request("thread/read", {"threadId": thread_id, "includeTurns": True})
        thread = result.get("thread") if isinstance(result.get("thread"), dict) else {}
        turns = thread.get("turns") if isinstance(thread.get("turns"), list) else []
        for turn in turns:
            if not isinstance(turn, dict) or turn.get("id") != turn_id:
                continue
            items = turn.get("items") if isinstance(turn.get("items"), list) else []
            agent_items = [
                dict(item)
                for item in items
                if isinstance(item, dict) and item.get("type") in {"agentMessage", "assistantMessage"}
            ]
            if turn.get("status") == "inProgress":
                return {
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "status": "inProgress",
                    "message": "",
                    "codex_error_info": None,
                    "items": agent_items,
                }
            terminal = _terminal_turn_from_turn(thread_id, turn)
            has_agent_message = bool(agent_items)
            if terminal is not None and terminal.get("status") == "completed" and not has_agent_message:
                terminal = {
                    **terminal,
                    "status": "failed",
                    "message": "Codex turn completed without an assistant response.",
                    "codex_error_info": "missingAssistantResponse",
                }
            if terminal is not None:
                terminal["items"] = agent_items
                self._remember_terminal_turn(terminal)
            return terminal
        return None

    def interrupt_turn(self, thread_id: str, turn_id: str | None = None) -> dict[str, str]:
        target_turn_id = turn_id or self.active_turn(thread_id)
        if not target_turn_id:
            raise KeyError(f"no active turn for thread: {thread_id}")
        self.request(
            "turn/interrupt",
            {"threadId": thread_id, "turnId": target_turn_id},
        )
        return {"thread_id": thread_id, "turn_id": target_turn_id}

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: int = APP_SERVER_TIMEOUT_SECONDS,
    ) -> dict[str, Any]:
        self._ensure_started()
        request_id, response_queue = self._register_request()
        message = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}}
        process = self._process
        if not process or not process.stdin:
            raise RuntimeError("Codex app-server is not running")
        try:
            process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            process.stdin.flush()
            response = response_queue.get(timeout=timeout)
        except queue.Empty as exc:
            self._pending.pop(request_id, None)
            raise RuntimeError(f"Codex app-server request timed out: {method}") from exc
        except OSError as exc:
            self._pending.pop(request_id, None)
            raise RuntimeError(f"Codex app-server write failed: {exc}") from exc
        if "error" in response:
            raise RuntimeError(_jsonrpc_error_text(response["error"]))
        result = response.get("result")
        return result if isinstance(result, dict) else {}

    def notifications(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._notifications)

    def pending_approvals(self, thread_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            approvals = list(self._pending_approvals.values())
        if thread_id:
            approvals = [row for row in approvals if row.get("thread_id") == thread_id]
        approvals.sort(key=lambda row: str(row.get("started_at_ms") or ""))
        return approvals

    def resolve_approval(
        self,
        approval_id: str,
        decision: str,
        content: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            approval = self._pending_approvals.pop(approval_id, None)
        if approval is None:
            raise KeyError(f"approval request not found: {approval_id}")
        result = _approval_result(approval, decision, content)
        self._write_jsonrpc_response(approval["request_id"], result)
        return {"resolved": True, "id": approval_id, "decision": decision}

    def _ensure_started(self) -> None:
        with self._lock:
            if self._process and self._process.poll() is None:
                return
            codex = self.command or _find_codex_command()
            if not codex:
                raise RuntimeError("codex CLI was not found on PATH")
            self._process = subprocess.Popen(
                [codex, "app-server", "--stdio"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            self._reader = threading.Thread(target=self._read_loop, daemon=True)
            self._reader.start()
        self.request(
            "initialize",
            {
                "clientInfo": {"name": "clideck", "version": "0.1"},
                "capabilities": {"experimentalApi": True},
            },
            timeout=APP_SERVER_TIMEOUT_SECONDS,
        )

    def _register_request(self) -> tuple[int, queue.Queue[dict[str, Any]]]:
        with self._lock:
            request_id = self._next_id
            self._next_id += 1
            response_queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
            self._pending[request_id] = response_queue
            return request_id, response_queue

    def _read_loop(self) -> None:
        process = self._process
        if not process or not process.stdout:
            return
        for line in process.stdout:
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            self._handle_message(message)

    def _handle_message(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        if isinstance(method, str):
            params = message.get("params") if isinstance(message.get("params"), dict) else {}
            thread_id = params.get("threadId") if isinstance(params.get("threadId"), str) else None
            turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
            turn_id = turn.get("id") if isinstance(turn.get("id"), str) else None
            approval = _approval_from_server_request(message)
            if approval is not None:
                with self._lock:
                    self._pending_approvals[approval["id"]] = approval
            with self._lock:
                if method == "turn/started" and thread_id and turn_id:
                    self._active_turns[thread_id] = turn_id
                elif method == "turn/completed" and thread_id and self._active_turns.get(thread_id) == turn_id:
                    self._active_turns.pop(thread_id, None)
                self._notifications.append(message)
                self._notifications = self._notifications[-500:]
            terminal = None
            if method == "turn/completed" and thread_id:
                terminal = _terminal_turn_from_turn(thread_id, turn)
            elif method == "error" and params.get("willRetry") is False:
                error_turn_id = params.get("turnId") if isinstance(params.get("turnId"), str) else None
                if thread_id and error_turn_id:
                    terminal = _terminal_turn_from_error(thread_id, error_turn_id, params.get("error"))
            if terminal is not None:
                self._remember_terminal_turn(terminal)
            return

        request_id = message.get("id")
        if isinstance(request_id, int):
            response_queue = self._pending.pop(request_id, None)
            if response_queue:
                response_queue.put(message)

    def _write_jsonrpc_response(self, request_id: str | int, result: dict[str, Any]) -> None:
        process = self._process
        if not process or not process.stdin:
            raise RuntimeError("Codex app-server is not running")
        message = {"jsonrpc": "2.0", "id": request_id, "result": result}
        try:
            process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            process.stdin.flush()
        except OSError as exc:
            raise RuntimeError(f"Codex app-server approval response failed: {exc}") from exc

    def _remember_terminal_turn(self, terminal: dict[str, Any]) -> None:
        thread_id = terminal["thread_id"]
        turn_id = terminal["turn_id"]
        with self._lock:
            if self._active_turns.get(thread_id) == turn_id:
                self._active_turns.pop(thread_id, None)
            key = (thread_id, turn_id)
            self._terminal_turns[key] = dict(terminal)
            self._terminal_turns.move_to_end(key)
            while len(self._terminal_turns) > TERMINAL_TURN_CACHE_SIZE:
                self._terminal_turns.popitem(last=False)


def _find_codex_command() -> str | None:
    return shutil.which("codex.cmd") or shutil.which("codex.exe") or shutil.which("codex")


def _jsonrpc_error_text(error: Any) -> str:
    if isinstance(error, dict):
        message = error.get("message")
        code = error.get("code")
        if message and code is not None:
            return f"{message} ({code})"
        if message:
            return str(message)
    return str(error)


def _terminal_turn_from_turn(thread_id: str, turn: dict[str, Any]) -> dict[str, Any] | None:
    turn_id = turn.get("id") if isinstance(turn.get("id"), str) else None
    status = turn.get("status") if isinstance(turn.get("status"), str) else None
    if not turn_id or status not in {"completed", "interrupted", "failed"}:
        return None
    error = turn.get("error") if isinstance(turn.get("error"), dict) else {}
    return {
        "thread_id": thread_id,
        "turn_id": turn_id,
        "status": status,
        "message": error.get("message") if isinstance(error.get("message"), str) else "",
        "codex_error_info": error.get("codexErrorInfo"),
    }


def _terminal_turn_from_error(thread_id: str, turn_id: str, error: Any) -> dict[str, Any]:
    error_row = error if isinstance(error, dict) else {}
    return {
        "thread_id": thread_id,
        "turn_id": turn_id,
        "status": "failed",
        "message": error_row.get("message") if isinstance(error_row.get("message"), str) else str(error or ""),
        "codex_error_info": error_row.get("codexErrorInfo"),
    }


def _approval_from_server_request(message: dict[str, Any]) -> dict[str, Any] | None:
    method = message.get("method")
    request_id = message.get("id")
    params = message.get("params")
    if not isinstance(method, str) or not isinstance(params, dict):
        return None
    if not isinstance(request_id, (str, int)):
        return None
    if method not in {
        "item/commandExecution/requestApproval",
        "item/fileChange/requestApproval",
        "item/permissions/requestApproval",
        "mcpServer/elicitation/request",
        "execCommandApproval",
        "applyPatchApproval",
    }:
        return None

    approval_id = str(request_id)
    thread_id = _first_text(params, "threadId", "conversationId")
    kind = _approval_kind(method)
    return {
        "id": approval_id,
        "request_id": request_id,
        "method": method,
        "kind": kind,
        "thread_id": thread_id,
        "turn_id": _first_text(params, "turnId"),
        "item_id": _first_text(params, "itemId", "callId"),
        "title": _approval_title(kind),
        "detail": _approval_detail(kind, params),
        "reason": _first_text(params, "reason"),
        "cwd": _first_text(params, "cwd"),
        "started_at_ms": params.get("startedAtMs"),
        "params": params,
    }


def _approval_kind(method: str) -> str:
    if "commandExecution" in method or method == "execCommandApproval":
        return "command"
    if "fileChange" in method or method == "applyPatchApproval":
        return "file_change"
    if "permissions" in method:
        return "permissions"
    if "elicitation" in method:
        return "elicitation"
    return "approval"


def _approval_title(kind: str) -> str:
    return {
        "command": "Command approval",
        "file_change": "File change approval",
        "permissions": "Permission approval",
        "elicitation": "Input requested",
    }.get(kind, "Approval requested")


def _approval_detail(kind: str, params: dict[str, Any]) -> str:
    if kind == "command":
        command = params.get("command")
        if isinstance(command, list):
            return " ".join(str(part) for part in command)
        if isinstance(command, str):
            return command
    if kind == "file_change":
        grant_root = _first_text(params, "grantRoot")
        if grant_root:
            return grant_root
        file_changes = params.get("fileChanges")
        if isinstance(file_changes, dict) and file_changes:
            return ", ".join(str(path) for path in list(file_changes)[:6])
    if kind == "permissions":
        cwd = _first_text(params, "cwd")
        permissions = params.get("permissions")
        if cwd:
            return cwd
        if isinstance(permissions, dict):
            return json.dumps(permissions, ensure_ascii=False)
    if kind == "elicitation":
        return _first_text(params, "message", "serverName") or "MCP server requested input"
    return _first_text(params, "reason") or "Approval requested"


def _approval_result(
    approval: dict[str, Any],
    decision: str,
    content: dict[str, Any] | None,
) -> dict[str, Any]:
    method = approval.get("method")
    params = approval.get("params") if isinstance(approval.get("params"), dict) else {}
    if method == "execCommandApproval":
        return {"decision": _legacy_exec_decision(decision)}
    if method == "applyPatchApproval":
        return {"decision": _legacy_patch_decision(decision)}
    if method in {"item/commandExecution/requestApproval", "item/fileChange/requestApproval"}:
        return {"decision": _modern_decision(decision)}
    if method == "item/permissions/requestApproval":
        if decision in {"accept", "acceptForSession"}:
            scope = "session" if decision == "acceptForSession" else "turn"
            permissions = params.get("permissions") if isinstance(params.get("permissions"), dict) else {}
            return {"permissions": permissions, "scope": scope}
        return {"permissions": {}, "scope": "turn"}
    if method == "mcpServer/elicitation/request":
        action = decision if decision in {"accept", "decline", "cancel"} else "decline"
        result: dict[str, Any] = {"action": action}
        if action == "accept" and content is not None:
            result["content"] = content
        return result
    return {"decision": decision}


def _modern_decision(decision: str) -> str:
    if decision in {"accept", "acceptForSession", "decline", "cancel"}:
        return decision
    if decision == "approved":
        return "accept"
    if decision == "denied":
        return "decline"
    if decision == "abort":
        return "cancel"
    return "decline"


def _legacy_exec_decision(decision: str) -> str:
    return {
        "accept": "approved",
        "acceptForSession": "approved_for_session",
        "decline": "denied",
        "cancel": "abort",
    }.get(decision, decision if decision in {"approved", "approved_for_session", "denied", "abort"} else "denied")


def _legacy_patch_decision(decision: str) -> str:
    return {
        "accept": "approved",
        "acceptForSession": "approved_for_session",
        "decline": "denied",
        "cancel": "abort",
    }.get(decision, decision if decision in {"approved", "approved_for_session", "denied", "abort"} else "denied")


def _first_text(data: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value:
            return value
    return None
