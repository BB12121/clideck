from __future__ import annotations

import base64
import json
import logging
import posixpath
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any

from agent_console.models import CollectorError, HostSession, HostSnapshot, now_ms


CODEX_FULL_ACCESS_COMMAND = "codex --dangerously-bypass-approvals-and-sandbox"
DEFAULT_REMOTE_CODEX_START_PROMPT = "你好"
CODEX_PERMISSION_PROMPT_MARKERS = (
    "would you like to",
    "would you like to run",
    "do you want to proceed",
    "approval required",
    "permission required",
    "requires approval",
    "needs approval",
    "requesting permission",
    "grant permission",
    "allow this command",
    "allow this action",
    "approve this command",
    "approve this action",
    "choose an approval mode",
    "select an approval mode",
)
CODEX_PERMISSION_CHOICE_MARKERS = (
    "yes, proceed",
    "yes, and",
    "no, and",
    "press enter",
    "esc to cancel",
    "full access",
)


def is_codex_permission_prompt(capture: str | bytes) -> bool:
    if isinstance(capture, bytes):
        capture = capture.decode("latin-1", errors="ignore")
    lines = [" ".join(line.casefold().split()) for line in capture.splitlines() if line.strip()]
    if not lines:
        return False
    recent = " ".join(lines[-18:])
    footer = lines[-1]
    return any(marker in recent for marker in CODEX_PERMISSION_PROMPT_MARKERS) and any(
        marker in footer for marker in CODEX_PERMISSION_CHOICE_MARKERS
    )


def _text_to_utf8_b64(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.encode("utf-16", errors="surrogatepass").decode("utf-16", errors="replace")
    return base64.b64encode(normalized.encode("utf-8")).decode("ascii")


REMOTE_PROBE = r"""
import base64
import glob
import hashlib
import json
import os
import re
import shlex
import stat
import subprocess
import tempfile
import time
from pathlib import PurePosixPath

HOST_ID = __HOST_ID_JSON__
HOST_LABEL = __HOST_LABEL_JSON__
MAX_CODEX_FILES = 200
CODEX_PERMISSION_PROMPT_MARKERS = __CODEX_PERMISSION_PROMPT_MARKERS_JSON__
CODEX_PERMISSION_CHOICE_MARKERS = __CODEX_PERMISSION_CHOICE_MARKERS_JSON__


def hash_token(value):
    digest = hashlib.sha256(value.encode("utf-8", errors="replace")).digest()[:18]
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def scope_slug(value):
    chars = []
    for char in value:
        if ("A" <= char <= "Z") or ("a" <= char <= "z") or ("0" <= char <= "9") or char in "-_":
            chars.append(char)
        else:
            chars.append("-")
    slug = "".join(chars).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug or "unknown"


def build_key(host_id, platform, kind, value):
    scope = "%s-%s" % (scope_slug(host_id), scope_slug(platform))
    seed = "%s\0%s\0%s\0%s" % (host_id, platform, kind, value or "")
    return "%s-%s-%s" % (scope, kind, hash_token(seed))


def first_text(data, *keys):
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def int_value(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def content_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = [part for item in value for part in [content_text(item)] if part]
        return "\n".join(parts) if parts else None
    if isinstance(value, dict):
        for key in ("text", "content", "message"):
            text = content_text(value.get(key))
            if text:
                return text
    return None


def project_name(cwd):
    if not cwd:
        return None
    return PurePosixPath(cwd).name or None


def mtime_ms(path):
    try:
        return int(os.stat(path).st_mtime * 1000)
    except OSError:
        return None


def pid_alive(pid):
    if pid is None:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def iter_jsonl(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    yield row
    except OSError:
        return


def payload(row):
    value = row.get("payload")
    return value if isinstance(value, dict) else row


def response_item(data):
    item = data.get("item")
    return item if isinstance(item, dict) else data


def render_codex_resume(cwd, session_id):
    if not cwd or not session_id:
        return None
    return "cd %s && codex resume %s" % (shlex.quote(cwd), shlex.quote(session_id))


def render_claude_resume(cwd, session_id):
    if not session_id:
        return None
    command = "claude --resume %s" % shlex.quote(session_id)
    if cwd:
        return "cd %s && %s" % (shlex.quote(cwd), command)
    return command


def cwd_slug(cwd):
    return cwd.replace("/", "-").replace("_", "-").replace(".", "-")


def discover_claude(home):
    root = os.path.join(home, ".claude", "sessions")
    if not os.path.isdir(root):
        return []
    sessions = []
    for path in sorted(glob.glob(os.path.join(root, "*.json"))):
        name = os.path.basename(path)
        if name.startswith("session-"):
            continue
        data = read_json(path)
        if not data:
            continue
        session_id = first_text(data, "sessionId", "session_id", "id")
        cwd = first_text(data, "cwd", "workspace")
        if not session_id and not cwd:
            continue
        pid = int_value(data.get("pid"))
        alive = pid_alive(pid)
        transcript = None
        if cwd and session_id:
            transcript = os.path.join(home, ".claude", "projects", cwd_slug(cwd), session_id + ".jsonl")
        evidence = ["claude_session_state"]
        if transcript and os.path.exists(transcript):
            evidence.append("transcript")
        if pid is not None:
            evidence.append("pid_alive" if alive else "pid_dead")
        waiting_for = data.get("waitingFor")
        raw_status = first_text(data, "status")
        if pid is not None and not alive:
            status_value = "completed"
        elif alive and waiting_for:
            status_value = "waiting"
        else:
            status_value = raw_status or ("running" if alive else "completed")
        sessions.append({
            "key": build_key(HOST_ID, "claude", "session", session_id or cwd or path),
            "host_id": HOST_ID,
            "platform": "claude",
            "source": "cli",
            "status": status_value,
            "confidence": "high" if alive else "medium",
            "evidence": evidence,
            "session_id": session_id,
            "cwd": cwd,
            "project_name": project_name(cwd),
            "pid": pid,
            "transcript_path": transcript,
            "transcript_mtime_ms": mtime_ms(transcript) if transcript else None,
            "resume_command": render_claude_resume(cwd, session_id),
        })
    return sessions


TERMINAL_STATUSES = {
    "error": ("waiting", "medium"),
    "task_complete": ("completed", "medium"),
    "turn_aborted": ("completed", "medium"),
}

TERMINAL_ATTACH_STATUSES = {"completed", "waiting", "stale"}

PERMISSION_WAIT_EVENT = "permission_request"
CODEX_FULL_ACCESS_COMMAND = "codex --dangerously-bypass-approvals-and-sandbox"


def is_permission_request(event_type, data):
    tokens = [event_type or ""]
    for key in ("type", "event", "name", "status", "reason"):
        text = content_text(data.get(key))
        if text:
            tokens.append(text)
    haystack = " ".join(tokens).lower()
    if not haystack:
        return False
    permission_terms = (
        "approval",
        "permission",
        "approve",
        "authorization",
        "authorisation",
        "elicitation",
        "needs approval",
        "requires approval",
    )
    request_terms = ("request", "required", "requires", "needs", "waiting", "pending", "confirm")
    return any(term in haystack for term in permission_terms) and any(
        term in haystack for term in request_terms
    )


def requires_escalated_approval(item):
    for key in ("input", "arguments"):
        value = item.get(key)
        if isinstance(value, str):
            text = value
        elif isinstance(value, (dict, list)):
            text = json.dumps(value)
        else:
            continue
        if re.search(
            r'''["']?sandbox_permissions["']?\s*:\s*["']require_escalated["']''',
            text,
            re.IGNORECASE,
        ):
            return True
    return False


def classify_codex(decisive_event, age_seconds):
    age_seconds = max(0, age_seconds)
    if decisive_event == PERMISSION_WAIT_EVENT:
        return "waiting", "high"
    if decisive_event in TERMINAL_STATUSES:
        return TERMINAL_STATUSES[decisive_event]
    if decisive_event == "task_started" and age_seconds < 300:
        return "running", "medium"
    if age_seconds < 300:
        return "idle", "low"
    if age_seconds < 86400:
        return "completed", "low"
    return "stale", "low"


def parse_codex(path):
    session_id = None
    source = "cli"
    cwd = None
    model = None
    last_event = None
    decisive_event = None
    last_prompt = None
    last_response = None
    evidence = []
    pending_escalated_calls = set()

    def add_evidence(value):
        if value not in evidence:
            evidence.append(value)

    for row in iter_jsonl(path):
        row_type = row.get("type") or row.get("kind")
        data = payload(row)
        if row_type == "session_meta":
            session_id = first_text(data, "id", "session_id") or session_id
            cwd = first_text(data, "cwd") or cwd
            source = "codex_vscode" if first_text(data, "originator") == "codex_vscode" else source
            add_evidence("session_meta")
        elif row_type == "turn_context":
            cwd = first_text(data, "cwd") or cwd
            cfg = data.get("cfg") if isinstance(data.get("cfg"), dict) else {}
            model = first_text(data, "model") or first_text(cfg, "model") or model
            add_evidence("turn_context")
        elif row_type == "event_msg":
            event_type = first_text(data, "type", "event", "name")
            if not event_type:
                role = first_text(data, "role")
                event_type = "user_message" if role == "user" else "agent_message" if role == "assistant" else None
            if not event_type:
                continue
            last_event = event_type
            add_evidence(event_type)
            if is_permission_request(event_type, data):
                decisive_event = PERMISSION_WAIT_EVENT
                add_evidence(PERMISSION_WAIT_EVENT)
            elif event_type == "task_started" or event_type in TERMINAL_STATUSES:
                decisive_event = event_type
                pending_escalated_calls.clear()
            text = None
            for key in ("last_agent_message", "codex_error_info", "message", "content", "text"):
                text = content_text(data.get(key))
                if text:
                    break
            if event_type == "user_message":
                last_prompt = text or last_prompt
            elif event_type in ("agent_message", "task_complete", "error") or decisive_event == PERMISSION_WAIT_EVENT:
                last_response = text or last_response
        elif row_type == "response_item":
            item = response_item(data)
            item_type = first_text(item, "type") or "response_item"
            role = first_text(item, "role")
            add_evidence("response_item:" + item_type)
            call_id = first_text(item, "call_id")
            if item_type == "custom_tool_call" and call_id and requires_escalated_approval(item):
                pending_escalated_calls.add(call_id)
            elif item_type == "custom_tool_call_output" and call_id:
                pending_escalated_calls.discard(call_id)
            if is_permission_request(item_type, item):
                last_event = item_type
                decisive_event = PERMISSION_WAIT_EVENT
                add_evidence(PERMISSION_WAIT_EVENT)
            text = content_text(item.get("content")) or content_text(item.get("text") or item.get("message"))
            if role == "user":
                last_prompt = text or last_prompt
            elif role == "assistant" or decisive_event == PERMISSION_WAIT_EVENT:
                last_response = text or last_response
            elif item_type in ("custom_tool_call", "function_call", "tool_call", "local_shell_call"):
                last_event = item_type

    if pending_escalated_calls:
        decisive_event = PERMISSION_WAIT_EVENT
        add_evidence(PERMISSION_WAIT_EVENT)

    try:
        file_stat = os.stat(path)
    except OSError:
        return None
    status_value, confidence = classify_codex(decisive_event, time.time() - file_stat.st_mtime)
    return {
        "key": build_key(HOST_ID, "codex", "session" if session_id else "transcript", session_id or path),
        "host_id": HOST_ID,
        "platform": "codex",
        "source": source,
        "status": status_value,
        "confidence": confidence,
        "evidence": evidence,
        "session_id": session_id,
        "cwd": cwd,
        "project_name": project_name(cwd),
        "last_event": last_event,
        "last_prompt": last_prompt,
        "last_response": last_response,
        "model": model,
        "transcript_path": path,
        "transcript_mtime_ms": int(file_stat.st_mtime * 1000),
        "resume_command": render_codex_resume(cwd, session_id),
    }


def discover_codex(home):
    root = os.path.join(home, ".codex", "sessions")
    if not os.path.isdir(root):
        return []
    candidates = []
    for path in glob.glob(os.path.join(root, "**", "rollout-*.jsonl"), recursive=True):
        try:
            file_stat = os.stat(path)
        except OSError:
            continue
        if stat.S_ISREG(file_stat.st_mode):
            candidates.append((file_stat.st_mtime, path))
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    sessions = []
    for _, path in candidates[:MAX_CODEX_FILES]:
        session = parse_codex(path)
        if session is not None:
            sessions.append(session)
    return sessions


def process_cwd(pid):
    try:
        return os.readlink("/proc/%s/cwd" % pid)
    except OSError:
        return None


def parse_screen_name(args):
    try:
        parts = shlex.split(args)
    except ValueError:
        parts = args.split()
    for index, part in enumerate(parts):
        if part == "-S" and index + 1 < len(parts):
            return parts[index + 1]
        if part.startswith("-S") and len(part) > 2:
            return part[2:]
    return None


def screen_sockets():
    sockets = {}
    for entry in screen_inventory():
        token = entry.get("screen_session")
        name = entry.get("screen_name")
        if token:
            sockets[token] = token
        if name:
            sockets[name] = token
    return sockets


def screen_inventory():
    try:
        result = subprocess.run(["screen", "-ls"], capture_output=True, text=True, timeout=3)
    except Exception:
        return []
    entries = []
    for line in result.stdout.splitlines():
        stripped = line.strip()
        if not stripped or "." not in stripped or "(" not in stripped:
            continue
        token = stripped.split(None, 1)[0]
        if "." not in token:
            continue
        name = token.split(".", 1)[1]
        state = "attached" if "(Attached)" in stripped else "detached" if "(Detached)" in stripped else "screen"
        entries.append({
            "screen_session": token,
            "screen_name": name,
            "screen_state": state,
            "screen_line": stripped,
        })
    return entries


def process_rows():
    try:
        result = subprocess.run(
            ["ps", "-eo", "pid=,ppid=,tty=,comm=,args="],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except Exception:
        return {}
    rows = {}
    for line in result.stdout.splitlines():
        parts = line.strip().split(None, 4)
        if len(parts) < 5:
            continue
        pid_text, ppid_text, tty, comm, args = parts
        try:
            pid = int(pid_text)
            ppid = int(ppid_text)
        except ValueError:
            continue
        rows[pid] = {
            "pid": pid,
            "ppid": ppid,
            "tty": None if tty == "?" else tty,
            "comm": comm,
            "args": args,
            "cwd": process_cwd(pid),
        }
    return rows


def screen_for_process(pid, processes, sockets):
    seen = set()
    current = processes.get(pid)
    while current and current["pid"] not in seen:
        seen.add(current["pid"])
        comm = current.get("comm") or ""
        args = current.get("args") or ""
        if comm == "SCREEN" or args.startswith("SCREEN ") or " SCREEN " in args:
            name = parse_screen_name(args)
            if name:
                return sockets.get(name, name)
            return sockets.get(str(current["pid"]), str(current["pid"]))
        current = processes.get(current.get("ppid"))
    return None


def transcript_path_for_process(pid):
    candidates = []
    try:
        names = os.listdir("/proc/%s/fd" % pid)
    except OSError:
        return None
    for name in names:
        try:
            target = os.readlink("/proc/%s/fd/%s" % (pid, name))
        except OSError:
            continue
        normalized = os.path.realpath(target)
        basename = os.path.basename(normalized)
        if "/.codex/sessions/" not in normalized or not basename.startswith("rollout-") or not basename.endswith(".jsonl"):
            continue
        candidates.append(normalized)
    if not candidates:
        return None
    return max(candidates, key=lambda path: mtime_ms(path) or 0)


def agent_platform(process):
    args = process.get("args") or ""
    comm = os.path.basename(process.get("comm") or "").lower()
    try:
        argv = shlex.split(args)
    except ValueError:
        argv = args.split()
    executable_names = []
    if argv:
        executable_names.append(os.path.basename(argv[0]).lower())
    if len(argv) > 1 and executable_names[0] in ("node", "nodejs"):
        executable_names.append(os.path.basename(argv[1]).lower())
    if comm in ("codex", "codex.real") or any(name in ("codex", "codex.real") for name in executable_names):
        return "codex"
    if comm in ("claude", "claude-code") or any(name in ("claude", "claude-code") for name in executable_names):
        return "claude"
    return None


def agent_processes():
    sockets = screen_sockets()
    if not sockets:
        return []
    processes = process_rows()
    agents_by_screen = {}
    for process in processes.values():
        platform = agent_platform(process)
        if not platform:
            continue
        screen = screen_for_process(process["pid"], processes, sockets)
        if not screen:
            continue
        candidate = {
            "platform": platform,
            "pid": process["pid"],
            "ppid": process["ppid"],
            "tty": process["tty"],
            "cwd": process["cwd"],
            "screen_session": screen,
            "transcript_path": transcript_path_for_process(process["pid"]) if platform == "codex" else None,
        }
        key = (platform, screen)
        current = agents_by_screen.get(key)
        if current is None or (candidate.get("transcript_path") and not current.get("transcript_path")):
            agents_by_screen[key] = candidate
    return list(agents_by_screen.values())


def descendants(pid, processes):
    children = []
    frontier = [pid]
    seen = set()
    while frontier:
        parent = frontier.pop(0)
        if parent in seen:
            continue
        seen.add(parent)
        direct = [row for row in processes.values() if row.get("ppid") == parent]
        children.extend(direct)
        frontier.extend(row["pid"] for row in direct)
    return children


def cwd_for_screen(screen_pid, processes):
    for process in descendants(screen_pid, processes):
        if process.get("cwd"):
            return process.get("cwd")
    screen_process = processes.get(screen_pid)
    if screen_process:
        return screen_process.get("cwd")
    return None


def screen_command(screen_pid, processes):
    screen_process = processes.get(screen_pid)
    if not screen_process:
        return None
    args = screen_process.get("args")
    if not args:
        return None
    return args[:260]


def discover_screen_sessions():
    processes = process_rows()
    screens = []
    for entry in screen_inventory():
        token = entry.get("screen_session")
        if not token:
            continue
        try:
            pid = int(token.split(".", 1)[0])
        except ValueError:
            pid = None
        cwd = cwd_for_screen(pid, processes) if pid is not None else None
        name = entry.get("screen_name") or token
        state = entry.get("screen_state") or "screen"
        screens.append({
            "screen_session": token,
            "name": name,
            "state": state,
            "cwd": cwd,
            "project_name": project_name(cwd) or name,
            "command": screen_command(pid, processes) if pid is not None else None,
            "pid": pid,
        })
    return screens


def screen_permission_waiting(screen_session):
    fd, path = tempfile.mkstemp(prefix="clideck-screen-status-", suffix=".bin")
    os.close(fd)
    try:
        result = subprocess.run(
            ["screen", "-S", screen_session, "-X", "hardcopy", path],
            capture_output=True,
            timeout=5,
        )
        if result.returncode != 0:
            return False
        time.sleep(0.1)
        try:
            with open(path, "rb") as handle:
                capture = handle.read().decode("latin-1", errors="ignore")
        except OSError:
            return False
        lines = [" ".join(line.lower().split()) for line in capture.splitlines() if line.strip()]
        if not lines:
            return False
        recent = " ".join(lines[-18:])
        footer = lines[-1]
        return any(marker in recent for marker in CODEX_PERMISSION_PROMPT_MARKERS) and any(
            marker in footer for marker in CODEX_PERMISSION_CHOICE_MARKERS
        )
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def screen_claude_idle(screen_session):
    fd, path = tempfile.mkstemp(prefix="clideck-screen-claude-state-", suffix=".bin")
    os.close(fd)
    try:
        result = subprocess.run(
            ["screen", "-S", screen_session, "-X", "hardcopy", path],
            capture_output=True,
            timeout=5,
        )
        if result.returncode != 0:
            return False
        time.sleep(0.1)
        try:
            with open(path, "rb") as handle:
                capture = handle.read().decode("latin-1", errors="ignore")
        except OSError:
            return False
        lines = [" ".join(line.lower().split()) for line in capture.splitlines() if line.strip()]
        footer = " ".join(lines[-4:])
        return "shift+tab to cycle" in footer and any(
            marker in footer
            for marker in ("accept edits on", "plan mode on", "bypass permissions on")
        )
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def screen_codex_idle(screen_session):
    fd, path = tempfile.mkstemp(prefix="clideck-screen-codex-state-", suffix=".bin")
    os.close(fd)
    try:
        result = subprocess.run(
            ["screen", "-S", screen_session, "-X", "hardcopy", path],
            capture_output=True,
            timeout=5,
        )
        if result.returncode != 0:
            return False
        time.sleep(0.1)
        try:
            with open(path, "rb") as handle:
                capture = handle.read().decode("latin-1", errors="ignore")
        except OSError:
            return False
        lines = [" ".join(line.lower().split()) for line in capture.splitlines() if line.strip()]
        if not lines:
            return False
        footer = lines[-1]
        recent_footer = " ".join(lines[-8:])
        model_visible = any(marker in footer for marker in ("gpt-", "codex", " o3 ", " o4 "))
        effort_visible = any(
            marker in footer.split()
            for marker in ("low", "medium", "high", "xhigh", "max", "ultra")
        )
        interrupt_visible = any(
            marker in recent_footer
            for marker in ("esc to interrupt", "ctrl+c to interrupt")
        )
        return model_visible and effort_visible and not interrupt_visible
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def attach_screen_sessions(sessions):
    agents = agent_processes()
    if not agents:
        return sessions
    ordered = sorted(sessions, key=lambda item: item.get("transcript_mtime_ms") or 0, reverse=True)
    attached = set()
    permission_waiting_by_screen = {}
    codex_idle_by_screen = {}
    for agent in agents:
        matched = None
        agent_transcript = agent.get("transcript_path")
        if agent_transcript:
            for session in ordered:
                key = session.get("key")
                if key in attached or session.get("platform") != agent.get("platform"):
                    continue
                if session.get("transcript_path") == agent_transcript:
                    matched = session
                    break
        if matched is None:
            for session in ordered:
                key = session.get("key")
                if key in attached:
                    continue
                if session.get("platform") != agent.get("platform"):
                    continue
                if agent.get("cwd") and session.get("cwd") == agent.get("cwd"):
                    matched = session
                    break
        if matched is None:
            cwd = agent.get("cwd")
            matched = {
                "key": build_key(HOST_ID, agent["platform"], "process", str(agent["pid"])),
                "host_id": HOST_ID,
                "platform": agent["platform"],
                "source": "screen",
                "status": "running",
                "confidence": "high",
                "evidence": ["process", "screen"],
                "cwd": cwd,
                "project_name": project_name(cwd),
            }
            sessions.append(matched)
        evidence = matched.setdefault("evidence", [])
        if "screen" not in evidence:
            evidence.append("screen")
        if agent_transcript and matched.get("transcript_path") == agent_transcript and "screen_transcript_fd" not in evidence:
            evidence.append("screen_transcript_fd")
        screen_session = agent.get("screen_session")
        permission_waiting = False
        claude_idle = False
        codex_idle = False
        if agent.get("platform") == "codex" and screen_session:
            if screen_session not in permission_waiting_by_screen:
                permission_waiting_by_screen[screen_session] = screen_permission_waiting(screen_session)
            permission_waiting = permission_waiting_by_screen[screen_session]
            if not permission_waiting:
                if screen_session not in codex_idle_by_screen:
                    codex_idle_by_screen[screen_session] = screen_codex_idle(screen_session)
                codex_idle = codex_idle_by_screen[screen_session]
        elif agent.get("platform") == "claude" and screen_session:
            claude_idle = screen_claude_idle(screen_session)
        if permission_waiting:
            matched["status"] = "waiting"
            matched["confidence"] = "high"
            if "screen_permission_prompt" not in evidence:
                evidence.append("screen_permission_prompt")
        elif claude_idle:
            matched["status"] = "idle"
            matched["confidence"] = "high"
            if "screen_input_prompt" not in evidence:
                evidence.append("screen_input_prompt")
        elif codex_idle and matched.get("status") != "running":
            permission_cleared = matched.get("status") == "waiting"
            matched["status"] = "idle"
            matched["confidence"] = "high"
            if "screen_input_prompt" not in evidence:
                evidence.append("screen_input_prompt")
            if permission_cleared and "screen_permission_cleared" not in evidence:
                evidence.append("screen_permission_cleared")
        elif matched.get("status") not in TERMINAL_ATTACH_STATUSES:
            matched["status"] = "running"
            matched["confidence"] = "high"
        matched["pid"] = matched.get("pid") or agent.get("pid")
        matched["ppid"] = matched.get("ppid") or agent.get("ppid")
        matched["tty"] = matched.get("tty") or agent.get("tty")
        matched["screen_session"] = agent.get("screen_session")
        attached.add(matched.get("key"))
    return sessions


def main():
    home = os.path.expanduser("~")
    sessions = []
    screen_sessions = []
    errors = []
    for name, collector in (("claude", discover_claude), ("codex", discover_codex)):
        try:
            sessions.extend(collector(home))
        except Exception as exc:
            errors.append({
                "host_id": HOST_ID,
                "kind": name + "_probe_error",
                "message": str(exc),
            })
    try:
        sessions = attach_screen_sessions(sessions)
        screen_sessions = discover_screen_sessions()
    except Exception as exc:
        errors.append({
            "host_id": HOST_ID,
            "kind": "screen_probe_error",
            "message": str(exc),
        })
    print(json.dumps({
        "host_id": HOST_ID,
        "host_label": HOST_LABEL,
        "collected_at_ms": int(time.time() * 1000),
        "sessions": sessions,
        "screen_sessions": screen_sessions,
        "errors": errors,
    }))


main()
"""


REMOTE_TIMELINE_PROBE = r"""
import json
from pathlib import Path

path = Path(__PATH_JSON__)
limit = __LIMIT_JSON__
before = __BEFORE_JSON__

def main():
    if not path.is_absolute() or not path.is_file():
        print(json.dumps({"timeline": [], "error": "remote transcript is not readable"}))
        return
    rows = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if isinstance(row, dict) and row.get("type") != "session_meta":
                    rows.append(row)
    except OSError as exc:
        print(json.dumps({"timeline": [], "error": str(exc)}))
        return
    end = len(rows) if before is None else min(max(0, before), len(rows))
    start = max(0, end - limit)
    print(json.dumps({
        "timeline": rows[start:end],
        "error": None,
        "next_before": start,
        "has_more": start > 0,
    }))

main()
"""


REMOTE_SCREEN_INPUT_PROBE = r"""
import base64
import json
import os
import subprocess
import tempfile
import time

screen_session = __SCREEN_SESSION_JSON__
text_b64 = __TEXT_B64_JSON__
text = base64.b64decode(text_b64).decode("utf-8", errors="replace") if isinstance(text_b64, str) else ""
submit = __SUBMIT_JSON__

def send_text(session, value):
    fd, path = tempfile.mkstemp(prefix="agent-console-input-", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(value)
        result = subprocess.run(
            ["screen", "-S", session, "-X", "readbuf", path],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return result
        return subprocess.run(
            ["screen", "-S", session, "-X", "paste", "."],
            capture_output=True,
            text=True,
            timeout=5,
        )
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass

def main():
    if not isinstance(screen_session, str) or not screen_session.strip():
        print("screen session is required")
        raise SystemExit(2)
    if not isinstance(text, str) or not text:
        print("text is required")
        raise SystemExit(2)
    result = send_text(screen_session, text)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "screen input failed").strip()
        print(detail)
        raise SystemExit(result.returncode)
    if submit:
        time.sleep(0.08)
        result = subprocess.run(
            ["screen", "-S", screen_session, "-X", "stuff", chr(13)],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "screen submit failed").strip()
            print(detail)
            raise SystemExit(result.returncode)
    print(json.dumps({"sent": True}))

main()
"""


REMOTE_SCREEN_PERMISSION_PROBE = r"""
import json
import os
import subprocess
import tempfile
import time

screen_session = __SCREEN_SESSION_JSON__
prompt_markers = __CODEX_PERMISSION_PROMPT_MARKERS_JSON__
choice_markers = __CODEX_PERMISSION_CHOICE_MARKERS_JSON__

def main():
    if not isinstance(screen_session, str) or not screen_session.strip():
        print(json.dumps({"waiting": None, "error": "screen session is required"}))
        return
    fd, path = tempfile.mkstemp(prefix="clideck-screen-approval-", suffix=".bin")
    os.close(fd)
    try:
        result = subprocess.run(
            ["screen", "-S", screen_session, "-X", "hardcopy", path],
            capture_output=True,
            timeout=5,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or b"screen hardcopy failed").decode(
                "utf-8", errors="replace"
            ).strip()
            print(json.dumps({"waiting": None, "error": detail}))
            return
        time.sleep(0.1)
        with open(path, "rb") as handle:
            capture = handle.read().decode("latin-1", errors="ignore")
        lines = [" ".join(line.casefold().split()) for line in capture.splitlines() if line.strip()]
        recent = " ".join(lines[-18:])
        footer = lines[-1] if lines else ""
        waiting = any(marker in recent for marker in prompt_markers) and any(
            marker in footer for marker in choice_markers
        )
        print(json.dumps({"waiting": waiting, "error": None}))
    except (OSError, subprocess.SubprocessError) as exc:
        print(json.dumps({"waiting": None, "error": str(exc)}))
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass

main()
"""


REMOTE_SCREEN_APPROVAL_PROBE = r"""
import base64
import json
import os
import subprocess
import tempfile
import time

screen_session = __SCREEN_SESSION_JSON__
key_b64 = __KEY_B64_JSON__
prompt_markers = __CODEX_PERMISSION_PROMPT_MARKERS_JSON__
choice_markers = __CODEX_PERMISSION_CHOICE_MARKERS_JSON__

def permission_state():
    fd, path = tempfile.mkstemp(prefix="clideck-screen-approval-state-", suffix=".bin")
    os.close(fd)
    try:
        result = subprocess.run(
            ["screen", "-S", screen_session, "-X", "hardcopy", path],
            capture_output=True,
            timeout=5,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or b"screen hardcopy failed").decode(
                "utf-8", errors="replace"
            ).strip()
            return None, detail
        time.sleep(0.1)
        with open(path, "rb") as handle:
            capture = handle.read().decode("latin-1", errors="ignore")
        lines = [" ".join(line.casefold().split()) for line in capture.splitlines() if line.strip()]
        recent = " ".join(lines[-18:])
        footer = lines[-1] if lines else ""
        waiting = any(marker in recent for marker in prompt_markers) and any(
            marker in footer for marker in choice_markers
        )
        return waiting, None
    except (OSError, subprocess.SubprocessError) as exc:
        return None, str(exc)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass

def send_key(value):
    fd, path = tempfile.mkstemp(prefix="clideck-screen-approval-key-", suffix=".bin")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(value)
        result = subprocess.run(
            ["screen", "-S", screen_session, "-X", "readbuf", path],
            capture_output=True,
            timeout=5,
        )
        if result.returncode == 0:
            result = subprocess.run(
                ["screen", "-S", screen_session, "-X", "paste", "."],
                capture_output=True,
                timeout=5,
            )
        if result.returncode == 0:
            return None
        return (result.stderr or result.stdout or b"screen input failed").decode(
            "utf-8", errors="replace"
        ).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass

def main():
    if not isinstance(screen_session, str) or not screen_session.strip():
        print(json.dumps({"state": "invalid", "sent": False, "confirmed": False, "error": "screen session is required"}))
        return
    try:
        key = base64.b64decode(key_b64) if isinstance(key_b64, str) else b""
    except (ValueError, TypeError) as exc:
        print(json.dumps({"state": "invalid", "sent": False, "confirmed": False, "error": str(exc)}))
        return
    if not key:
        print(json.dumps({"state": "invalid", "sent": False, "confirmed": False, "error": "approval key is required"}))
        return
    waiting, error = permission_state()
    if error:
        print(json.dumps({"state": "unavailable", "sent": False, "confirmed": False, "error": error}))
        return
    if not waiting:
        print(json.dumps({"state": "no_prompt", "sent": False, "confirmed": False, "error": None}))
        return
    error = send_key(key)
    if error:
        print(json.dumps({"state": "send_failed", "sent": False, "confirmed": False, "error": error}))
        return
    last_error = None
    # Codex may accept the key immediately but keep the approval card visible
    # while the TUI redraws or the command starts. Poll long enough to observe
    # that transition instead of reporting a false failure after ~1 second.
    for delay in (0.15, 0.35, 0.7, 1.2, 1.8, 2.5):
        time.sleep(delay)
        waiting, last_error = permission_state()
        if last_error is None and waiting is False:
            print(json.dumps({"state": "confirmed", "sent": True, "confirmed": True, "error": None}))
            return
    print(json.dumps({"state": "unconfirmed", "sent": True, "confirmed": False, "error": last_error}))

main()
"""


REMOTE_SCREEN_CAPTURE_PROBE = r"""
import fcntl
import json
import os
import pty
import re
import select
import struct
import subprocess
import termios
import time

screen_session = __SCREEN_SESSION_JSON__
limit = __LIMIT_JSON__

def screen_dimensions():
    try:
        result = subprocess.run(
            ["screen", "-S", screen_session, "-Q", "info"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5,
        )
        match = re.search(r"/\((\d+),(\d+)\)", result.stdout or "")
        if match:
            columns = max(40, min(int(match.group(1)), 400))
            rows = max(10, min(int(match.group(2)), 120))
            return columns, rows
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return 120, 32

def main():
    if not isinstance(screen_session, str) or not screen_session.strip():
        print(json.dumps({"capture": "", "error": "screen session is required"}))
        return
    columns, rows = screen_dimensions()
    master, slave = pty.openpty()
    process = None
    data = bytearray()
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))
        environment = dict(os.environ)
        environment["TERM"] = "xterm-256color"
        environment.setdefault("LANG", "C.UTF-8")
        process = subprocess.Popen(
            ["screen", "-U", "-x", screen_session],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            close_fds=True,
            env=environment,
        )
        os.close(slave)
        slave = -1
        deadline = time.monotonic() + 2.0
        last_read = None
        while time.monotonic() < deadline:
            ready, _, _ = select.select([master], [], [], 0.15)
            if ready:
                try:
                    chunk = os.read(master, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                data.extend(chunk)
                last_read = time.monotonic()
            elif data and last_read is not None and time.monotonic() - last_read >= 0.3:
                break
            if process.poll() is not None:
                break
        if not data:
            print(json.dumps({"capture": "", "error": "screen attach returned no terminal data"}))
            return
        text = bytes(data).decode("utf-8", errors="replace")
        print(json.dumps({"capture": text, "error": None}))
    except (OSError, subprocess.SubprocessError) as exc:
        print(json.dumps({"capture": "", "error": str(exc)}))
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        if slave >= 0:
            os.close(slave)
        os.close(master)

main()
"""


REMOTE_ARTIFACT_COLLECT_PROBE = r"""
import base64
import fnmatch
import glob
import json
import os

root = os.path.expanduser(__REMOTE_CWD_JSON__)
root_real = os.path.realpath(root)
patterns = __PATTERNS_JSON__
exclude_patterns = __EXCLUDE_PATTERNS_JSON__
max_file_bytes = __MAX_FILE_BYTES_JSON__
max_total_bytes = __MAX_TOTAL_BYTES_JSON__


def rel(path):
    return os.path.relpath(path, root).replace(os.sep, "/")


def excluded(path):
    return any(
        fnmatch.fnmatch(path, pattern) or path.startswith(pattern.rstrip("/") + "/")
        for pattern in exclude_patterns
    )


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
            candidate_real = os.path.realpath(path)
            if os.path.commonpath([root_real, candidate_real]) != root_real:
                skipped.append({"path": relative, "size": None, "reason": "outside_remote_cwd"})
                continue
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


REMOTE_SKILL_MANIFEST_PROBE = r"""
import hashlib
import json
import os
import re

skills = __SKILLS_JSON__


def main():
    root = os.path.realpath(os.path.expanduser(os.path.join(os.environ.get("CODEX_HOME", "~/.codex"), "skills")))
    requested = []
    available = []
    missing = []
    for raw_name in skills if isinstance(skills, list) else []:
        name = str(raw_name or "").strip()
        if not name or name in requested:
            continue
        requested.append(name)
        if re.fullmatch(r"[A-Za-z0-9_.-]+", name) is None:
            missing.append(name)
            continue
        path = os.path.realpath(os.path.join(root, name, "SKILL.md"))
        try:
            inside_root = os.path.commonpath([root, path]) == root
        except ValueError:
            inside_root = False
        if not inside_root or not os.path.isfile(path):
            missing.append(name)
            continue
        digest = hashlib.sha256()
        try:
            with open(path, "rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
        except OSError:
            missing.append(name)
            continue
        available.append({"name": name, "path": path, "sha256": digest.hexdigest()})
    print(json.dumps({
        "requested": requested,
        "available": available,
        "missing": missing,
        "error": None,
    }))


main()
"""


REMOTE_WORKER_LIFECYCLE_PROBE = r"""
import json
import os

lifecycle_path = __LIFECYCLE_PATH_JSON__


def main():
    path = os.path.realpath(os.path.expanduser(lifecycle_path or ""))
    if not path or not os.path.isfile(path):
        print(json.dumps({"exists": False, "lifecycle": None, "error": None}))
        return
    try:
        with open(path, "r", encoding="utf-8") as handle:
            lifecycle = json.load(handle)
    except Exception as exc:
        print(json.dumps({"exists": True, "lifecycle": None, "error": str(exc)}))
        return
    if not isinstance(lifecycle, dict):
        print(json.dumps({"exists": True, "lifecycle": None, "error": "worker lifecycle is not an object"}))
        return
    print(json.dumps({"exists": True, "lifecycle": lifecycle, "error": None}))


main()
"""


REMOTE_START_SCREEN_PROBE = r"""
import base64
import json
import os
import re
import shlex
import subprocess
import tempfile
import time

cwd = __CWD_JSON__
screen_name = __SCREEN_NAME_JSON__
command = __COMMAND_JSON__
worker_mode = __WORKER_MODE_JSON__
worker_timeout_seconds = __WORKER_TIMEOUT_SECONDS_JSON__
worker_full_access = __WORKER_FULL_ACCESS_JSON__
initial_prompt_b64 = __INITIAL_PROMPT_B64_JSON__
initial_prompt = (
    base64.b64decode(initial_prompt_b64).decode("utf-8", errors="replace")
    if isinstance(initial_prompt_b64, str)
    else None
)

def slug(value):
    text = re.sub(r"[^A-Za-z0-9_.-]+", "-", value or "").strip(".-")
    return text[:80] or time.strftime("codex-%Y%m%d-%H%M%S")

def screen_exists(name):
    try:
        result = subprocess.run(["screen", "-ls"], capture_output=True, text=True, timeout=5)
    except Exception:
        return False
    for line in result.stdout.splitlines():
        parts = line.strip().split()
        if not parts:
            continue
        token = parts[0]
        if token == name or token.endswith("." + name):
            return True
    return False

def wait_for_screen(name, timeout_seconds=8, stable_seconds=1.5):
    deadline = time.time() + timeout_seconds
    first_seen_at = None
    while time.time() < deadline:
        if screen_exists(name):
            if first_seen_at is None:
                first_seen_at = time.time()
            elif time.time() - first_seen_at >= stable_seconds:
                return True
        else:
            first_seen_at = None
        time.sleep(0.2)
    return False

def send_text(session, value):
    fd, path = tempfile.mkstemp(prefix="agent-console-initial-", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(value)
        result = subprocess.run(
            ["screen", "-S", session, "-X", "readbuf", path],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return result
        return subprocess.run(
            ["screen", "-S", session, "-X", "paste", "."],
            capture_output=True,
            text=True,
            timeout=5,
        )
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass

def write_text(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = path + ".tmp-" + str(os.getpid())
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(value)
    os.replace(temporary, path)

def worker_source(config):
    config_json = json.dumps(config)
    return r'''import datetime
import json
import os
import shlex
import signal
import subprocess
import sys
import threading

config = json.loads(__CONFIG_JSON__)


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def write_lifecycle(status, started_at, ended_at=None, exit_code=None, error=None, final_message=None):
    payload = {
        "status": status,
        "started_at": started_at,
        "ended_at": ended_at,
        "exit_code": exit_code,
        "error": error,
        "final_message": final_message,
        "log_path": config["log_path"],
        "screen_session": config["screen_session"],
        "cwd": config["cwd"],
    }
    path = config["lifecycle_path"]
    temporary = path + ".tmp-" + str(os.getpid())
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, sort_keys=True)
    os.replace(temporary, path)


def read_final_message():
    try:
        with open(config["last_message_path"], "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()[-4000:].strip() or None
    except OSError:
        return None


def read_log_tail():
    try:
        with open(config["log_path"], "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - 8000))
            return handle.read().decode("utf-8", errors="replace").strip() or None
    except OSError:
        return None


def pump_output(stream, log_handle):
    while True:
        chunk = stream.read(4096)
        if not chunk:
            break
        log_handle.write(chunk)
        log_handle.flush()
        try:
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
        except Exception:
            pass


started_at = now_iso()
write_lifecycle("running", started_at)
command_parts = shlex.split(config["command"])
args = [command_parts[0], "exec"] + command_parts[1:]
args.extend([
    "--skip-git-repo-check",
    "--output-last-message",
    config["last_message_path"],
])
if not config["full_access"]:
    args.extend(["--sandbox", "workspace-write"])
args.append("-")
exit_code = None
status = "failed"
error = None
process = None
output_thread = None
try:
    with open(config["prompt_path"], "rb") as prompt_handle, open(config["log_path"], "ab", buffering=0) as log_handle:
        process = subprocess.Popen(
            args,
            cwd=config["cwd"],
            stdin=prompt_handle,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        output_thread = threading.Thread(target=pump_output, args=(process.stdout, log_handle), daemon=True)
        output_thread.start()
        try:
            exit_code = process.wait(timeout=config["timeout_seconds"])
        except subprocess.TimeoutExpired:
            status = "timed_out"
            error = "research worker exceeded timeout of %s seconds" % config["timeout_seconds"]
            process.send_signal(signal.SIGINT)
            try:
                exit_code = process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                exit_code = process.wait()
        else:
            status = "completed" if exit_code == 0 else "failed"
        output_thread.join(timeout=5)
except KeyboardInterrupt:
    status = "interrupted"
    error = "research worker was interrupted"
    if process is not None and process.poll() is None:
        process.send_signal(signal.SIGINT)
        try:
            exit_code = process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            exit_code = process.wait()
except Exception as exc:
    error = str(exc)
    exit_code = 1

final_message = read_final_message()
log_tail = read_log_tail()
if status == "failed" and not error:
    error = final_message or log_tail or "codex exited with code %s" % exit_code
write_lifecycle(status, started_at, now_iso(), exit_code, error, final_message)
if exit_code is None:
    exit_code = 1
raise SystemExit(0 if status == "completed" else exit_code or 1)
'''.replace("__CONFIG_JSON__", json.dumps(config_json))

def main():
    name = slug(screen_name)
    if not name.startswith("codex") and screen_name is None:
        name = "codex-" + name
    target_cwd = os.path.expanduser(cwd or "~")
    if not os.path.isdir(target_cwd):
        print(json.dumps({"started": False, "error": "cwd does not exist: " + target_cwd}))
        return
    worker_lifecycle_path = None
    if worker_mode:
        if not isinstance(initial_prompt, str) or not initial_prompt.strip():
            print(json.dumps({"started": False, "error": "worker mode requires an initial prompt"}))
            return
        control_root = os.path.join(target_cwd, ".clideck")
        workers_root = os.path.join(control_root, "workers")
        lifecycle_root = os.path.join(control_root, "lifecycle")
        os.makedirs(workers_root, exist_ok=True)
        os.makedirs(lifecycle_root, exist_ok=True)
        prompt_path = os.path.join(workers_root, name + ".prompt.txt")
        worker_path = os.path.join(workers_root, name + ".py")
        last_message_path = os.path.join(workers_root, name + ".last-message.txt")
        log_path = os.path.join(workers_root, name + ".log")
        worker_lifecycle_path = os.path.join(lifecycle_root, name + ".json")
        write_text(prompt_path, initial_prompt)
        write_text(
            worker_path,
            worker_source({
                "command": command,
                "cwd": target_cwd,
                "screen_session": name,
                "prompt_path": prompt_path,
                "last_message_path": last_message_path,
                "log_path": log_path,
                "lifecycle_path": worker_lifecycle_path,
                "full_access": bool(worker_full_access),
                "timeout_seconds": max(60, int(worker_timeout_seconds or 3600)),
            }),
        )
        shell_command = "cd " + shlex.quote(target_cwd) + " && exec python3 " + shlex.quote(worker_path)
    else:
        shell_command = "cd " + shlex.quote(target_cwd) + " && exec " + command
    result = subprocess.run(
        # Interactive shells load the user's Node/NVM setup. A login-only
        # shell often cannot find Codex even though it works in their terminal.
        ["screen", "-dmS", name, "bash", "-ic", shell_command],
        capture_output=True,
        text=True,
        timeout=8,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "screen start failed").strip()
        print(json.dumps({"started": False, "error": detail}))
        return
    if not wait_for_screen(name):
        print(json.dumps({
            "started": False,
            "error": "screen session exited before it was ready; command may have failed: " + shell_command,
        }))
        return
    initial_prompt_sent = bool(worker_mode)
    if not worker_mode and isinstance(initial_prompt, str) and initial_prompt.strip():
        time.sleep(2.0)
        if not screen_exists(name):
            print(json.dumps({"started": False, "error": "screen session disappeared before initial prompt"}))
            return
        result = send_text(name, initial_prompt)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "screen initial prompt failed").strip()
            print(json.dumps({"started": False, "error": detail}))
            return
        if not screen_exists(name):
            print(json.dumps({"started": False, "error": "screen session disappeared before initial submit"}))
            return
        result = subprocess.run(
            ["screen", "-S", name, "-X", "stuff", chr(13)],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "screen initial submit failed").strip()
            print(json.dumps({"started": False, "error": detail}))
            return
        initial_prompt_sent = True
    print(json.dumps({
        "started": True,
        "screen_session": name,
        "cwd": target_cwd,
        "command": command,
        "initial_prompt": initial_prompt if initial_prompt_sent else None,
        "initial_prompt_sent": initial_prompt_sent,
        "worker_mode": bool(worker_mode),
        "worker_lifecycle_path": worker_lifecycle_path,
    }))

main()
"""


REMOTE_RESEARCH_RESOURCE_PROBE = r"""
import json
import os
import subprocess

REMOTE_CWD = __REMOTE_CWD_JSON__

def run(command, timeout=4):
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except Exception as exc:
        return type("Result", (), {"returncode": 1, "stdout": "", "stderr": str(exc)})()

def parse_int(value):
    try:
        return int(str(value).strip())
    except Exception:
        return None

def disk_free_gb(path):
    result = run(["df", "-Pk", path])
    if result.returncode != 0:
        return None
    lines = [line.split() for line in result.stdout.splitlines() if line.strip()]
    if len(lines) < 2 or len(lines[1]) < 4:
        return None
    free_kb = parse_int(lines[1][3])
    return None if free_kb is None else int(free_kb / 1024 / 1024)

def loadavg_1m():
    try:
        with open("/proc/loadavg", "r", encoding="utf-8") as handle:
            return float(handle.read().split()[0])
    except Exception:
        return None

def screen_sessions():
    result = run(["screen", "-ls"])
    if result.returncode != 0:
        return []
    sessions = []
    for line in result.stdout.splitlines():
        stripped = line.strip()
        if "." not in stripped or "(" not in stripped:
            continue
        token = stripped.split(None, 1)[0]
        if token:
            sessions.append(token)
    return sessions

def gpus():
    query = "index,name,memory.total,memory.free,utilization.gpu,temperature.gpu"
    result = run(["nvidia-smi", "--query-gpu=" + query, "--format=csv,noheader,nounits"])
    if result.returncode != 0:
        return []
    rows = []
    for line in result.stdout.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 6:
            continue
        rows.append({
            "index": parse_int(parts[0]) or 0,
            "name": parts[1],
            "memory_total_mb": parse_int(parts[2]),
            "memory_free_mb": parse_int(parts[3]),
            "utilization_gpu": parse_int(parts[4]),
            "temperature_c": parse_int(parts[5]),
        })
    return rows

def main():
    cwd = os.path.expanduser(REMOTE_CWD or "~")
    cwd_ok = os.path.isdir(cwd)
    sessions = screen_sessions()
    gpu_rows = gpus()
    status = "ok" if cwd_ok else "partial"
    print(json.dumps({
        "online": True,
        "remote_cwd_ok": cwd_ok,
        "loadavg_1m": loadavg_1m(),
        "disk_free_gb": disk_free_gb(cwd) if cwd_ok else None,
        "gpus": gpu_rows,
        "screen_sessions": sessions,
        "active_research_shards": len([item for item in sessions if "rt-" in item]),
        "probe_status": status,
        "error": None if cwd_ok else "remote cwd is unavailable",
    }))

main()
"""


REMOTE_RESEARCH_INVENTORY_PROBE = r"""
import json
import os
import shutil
import subprocess
import time

ROOTS = json.loads(__ROOTS_JSON__)
MAX_DEPTH = 4
MAX_RESULTS = 80
MAX_SECONDS = 8
CODE_MARKERS = {
    "pyproject.toml", "setup.py", "requirements.txt", "environment.yml",
    "package.json", "Cargo.toml", "CMakeLists.txt", "train.py", "main.py",
}
DATA_NAMES = {"data", "dataset", "datasets", "corpus", "corpora", "imagenet", "coco"}
SKIP_NAMES = {
    ".cache", ".code-server", ".conda", ".cursor-server", ".git", ".local",
    ".npm", ".venv", ".vscode-server", "__pycache__", "anaconda3", "dev",
    "mambaforge", "miniconda3", "miniforge3", "node_modules", "proc", "sys",
    "tmp", "venv", "wandb",
}


def run(argv, timeout=3):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except Exception as exc:
        class Result:
            returncode = 999
            stdout = ""
            stderr = str(exc)
        return Result()


def bounded_size(path, max_files=2000):
    total = 0
    count = 0
    truncated = False
    for current, directories, files in os.walk(path, topdown=True, followlinks=False):
        directories[:] = sorted(name for name in directories if name not in SKIP_NAMES)[:100]
        for name in sorted(files):
            count += 1
            if count > max_files:
                truncated = True
                return total, count - 1, truncated
            try:
                total += os.path.getsize(os.path.join(current, name))
            except OSError:
                pass
    return total, count, truncated


def environments():
    rows = []
    python = shutil.which("python3") or shutil.which("python")
    if python:
        version = run([python, "--version"]).stdout.strip() or run([python, "--version"]).stderr.strip()
        rows.append({"kind": "python", "path": python, "version": version})
    conda_candidates = [
        shutil.which("conda"),
        os.path.expanduser("~/miniconda3/bin/conda"),
        os.path.expanduser("~/anaconda3/bin/conda"),
        os.path.expanduser("~/miniforge3/bin/conda"),
        os.path.expanduser("~/mambaforge/bin/conda"),
        "/opt/conda/bin/conda",
    ]
    conda = next((path for path in conda_candidates if path and os.path.isfile(path)), None)
    if conda:
        result = run([conda, "env", "list", "--json"], timeout=4)
        try:
            for path in json.loads(result.stdout).get("envs", [])[:20]:
                rows.append({"kind": "conda", "path": path, "version": None})
        except Exception:
            pass
    nvidia = shutil.which("nvidia-smi")
    if nvidia:
        result = run([nvidia, "--query-gpu=name,driver_version", "--format=csv,noheader"], timeout=4)
        rows.append({"kind": "cuda", "path": nvidia, "version": result.stdout.strip() or None})
    return rows


def main():
    started = time.monotonic()
    warnings = []
    roots = []
    for raw in ROOTS if isinstance(ROOTS, list) else []:
        if not isinstance(raw, str):
            continue
        path = os.path.realpath(os.path.expanduser(raw))
        if os.path.isdir(path) and path not in roots:
            roots.append(path)
    code = []
    datasets = []
    seen_code = set()
    seen_data = set()
    for root in roots:
        for current, directories, files in os.walk(root, topdown=True, followlinks=False):
            if time.monotonic() - started > MAX_SECONDS:
                warnings.append("inventory time limit reached")
                break
            relative = os.path.relpath(current, root)
            depth = 0 if relative == "." else relative.count(os.sep) + 1
            directories[:] = sorted(
                name for name in directories
                if name not in SKIP_NAMES and not os.path.islink(os.path.join(current, name))
            )[:100]
            if depth >= MAX_DEPTH:
                directories[:] = []
            marker_names = sorted(CODE_MARKERS.intersection(files))
            if marker_names and current not in seen_code and len(code) < MAX_RESULTS:
                seen_code.add(current)
                code.append({
                    "path": current,
                    "markers": marker_names,
                    "git": os.path.isdir(os.path.join(current, ".git")),
                    "modified_at": int(os.path.getmtime(current)),
                })
            for name in list(directories):
                candidate = os.path.join(current, name)
                if name.lower() in DATA_NAMES and candidate not in seen_data and len(datasets) < MAX_RESULTS:
                    seen_data.add(candidate)
                    size, file_count, truncated = bounded_size(candidate)
                    datasets.append({
                        "path": candidate,
                        "size_bytes": size,
                        "file_count": file_count,
                        "truncated": truncated,
                        "modified_at": int(os.path.getmtime(candidate)),
                    })
            if len(code) >= MAX_RESULTS or len(datasets) >= MAX_RESULTS:
                warnings.append("inventory result limit reached")
                break
    status = "partial" if warnings else "ok"
    print(json.dumps({
        "roots": roots,
        "code_candidates": code,
        "dataset_candidates": datasets,
        "environments": environments(),
        "warnings": sorted(set(warnings)),
        "probe_status": status,
        "error": None,
    }))


main()
"""


REMOTE_MANAGED_SNAPSHOT_DEPLOY_PROBE = r"""
import hashlib
import json
import os
import shutil
import tarfile

ARCHIVE_PATH = json.loads(__ARCHIVE_PATH_JSON__)
MANIFEST_PATH = json.loads(__MANIFEST_PATH_JSON__)
REMOTE_ROOT = json.loads(__REMOTE_ROOT_JSON__)
PROJECT_ID = json.loads(__PROJECT_ID_JSON__)
SNAPSHOT_ID = json.loads(__SNAPSHOT_ID_JSON__)
EXPECTED_SHA256 = json.loads(__EXPECTED_SHA256_JSON__)


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    root = os.path.realpath(os.path.expanduser(REMOTE_ROOT))
    managed_root = os.path.join(root, ".clideck-workspaces")
    project_root = os.path.realpath(os.path.join(managed_root, PROJECT_ID))
    snapshots_root = os.path.join(project_root, "snapshots")
    target = os.path.realpath(os.path.join(snapshots_root, SNAPSHOT_ID))
    if os.path.commonpath([managed_root, target]) != managed_root:
        raise ValueError("managed workspace escaped its root")
    actual_sha256 = sha256_file(ARCHIVE_PATH)
    if actual_sha256 != EXPECTED_SHA256:
        raise ValueError("managed archive checksum mismatch")

    project_owner_path = os.path.join(project_root, ".clideck-project.json")
    if os.path.exists(project_root):
        try:
            with open(project_owner_path, "r", encoding="utf-8") as handle:
                project_owner = json.load(handle)
        except Exception as exc:
            raise ValueError("managed workspace collision: project directory is not owned by CliDeck") from exc
        if project_owner.get("project_id") != PROJECT_ID:
            raise ValueError("managed workspace collision: project ownership does not match")
    else:
        os.makedirs(project_root, exist_ok=False)
        with open(project_owner_path, "w", encoding="utf-8") as handle:
            json.dump({"project_id": PROJECT_ID, "owner": "clideck"}, handle, sort_keys=True)
    os.makedirs(snapshots_root, exist_ok=True)

    ownership_path = os.path.join(target, ".clideck-snapshot.json")
    if os.path.exists(target):
        try:
            with open(ownership_path, "r", encoding="utf-8") as handle:
                ownership = json.load(handle)
        except Exception as exc:
            raise ValueError("managed workspace collision: snapshot target is not owned by CliDeck") from exc
        if ownership.get("snapshot_id") != SNAPSHOT_ID or ownership.get("archive_sha256") != actual_sha256:
            raise ValueError("managed workspace collision: snapshot identity does not match")
        print(json.dumps({
            "deployed": True,
            "reused": True,
            "remote_workspace": target,
            "snapshot_id": SNAPSHOT_ID,
            "archive_sha256": actual_sha256,
        }))
        return

    temporary = os.path.join(snapshots_root, ".tmp-" + SNAPSHOT_ID)
    if os.path.exists(temporary):
        raise ValueError("managed workspace collision: staging directory already exists")
    os.makedirs(temporary, exist_ok=False)
    with tarfile.open(ARCHIVE_PATH, "r:gz") as archive:
        for member in archive.getmembers():
            normalized = os.path.normpath(member.name)
            if os.path.isabs(member.name) or normalized == ".." or normalized.startswith(".." + os.sep):
                raise ValueError("managed archive contains unsafe path")
            if member.issym() or member.islnk():
                raise ValueError("managed archive contains links")
        archive.extractall(temporary)
    shutil.copy2(MANIFEST_PATH, os.path.join(temporary, ".clideck-manifest.json"))
    with open(os.path.join(temporary, ".clideck-snapshot.json"), "w", encoding="utf-8") as handle:
        json.dump({"snapshot_id": SNAPSHOT_ID, "archive_sha256": actual_sha256}, handle, sort_keys=True)
    os.rename(temporary, target)
    print(json.dumps({
        "deployed": True,
        "reused": False,
        "remote_workspace": target,
        "snapshot_id": SNAPSHOT_ID,
        "archive_sha256": actual_sha256,
    }))


main()
"""


REMOTE_PROJECT_INSPECTION_PROBE = r"""
import json
import os
import shlex
import subprocess

REMOTE_WORKSPACE = json.loads(__REMOTE_WORKSPACE_JSON__)
DATASETS = json.loads(__DATASETS_JSON__)
EXPECTED_COMMIT = json.loads(__EXPECTED_COMMIT_JSON__)


def run(argv, cwd=None, timeout=8):
    try:
        return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except Exception as exc:
        class Result:
            returncode = 999
            stdout = ""
            stderr = str(exc)
        return Result()


def safe_check_command(command):
    text = command if isinstance(command, str) else ""
    blocked = [";", "&&", "||", "`", "$(", ">", "<", "|", "\n", "\r"]
    if not text or any(token in text for token in blocked):
        return False, "unsafe check command"
    try:
        argv = shlex.split(text)
    except ValueError as exc:
        return False, str(exc)
    if not argv or argv[0] not in {"test", "["}:
        return False, "unsupported check command"
    result = run(argv, timeout=12)
    detail = (result.stderr or result.stdout or "").strip()
    return result.returncode == 0, detail


def git_info(workspace):
    if not os.path.isdir(workspace):
        return {"is_repo": False}
    result = run(["git", "-C", workspace, "rev-parse", "--is-inside-work-tree"])
    if result.returncode != 0 or result.stdout.strip() != "true":
        return {"is_repo": False}
    commit = run(["git", "-C", workspace, "rev-parse", "HEAD"]).stdout.strip()
    branch = run(["git", "-C", workspace, "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    remote = run(["git", "-C", workspace, "config", "--get", "remote.origin.url"]).stdout.strip()
    dirty = run(["git", "-C", workspace, "status", "--porcelain"]).stdout.strip()
    return {
        "is_repo": True,
        "commit": commit or None,
        "branch": branch or None,
        "remote": remote or None,
        "dirty": bool(dirty),
    }


def inspect_datasets():
    rows = []
    for item in DATASETS if isinstance(DATASETS, list) else []:
        if not isinstance(item, dict):
            continue
        target_path = item.get("target_path")
        check_command = item.get("check_command")
        exists = os.path.exists(target_path) if isinstance(target_path, str) else False
        ok, detail = safe_check_command(check_command)
        status = "ready" if ok else "missing" if not exists else "failed"
        rows.append({
            "id": item.get("id"),
            "label": item.get("label"),
            "target_path": target_path,
            "exists": exists,
            "status": status,
            "error": None if ok else detail,
        })
    return rows


def environment_info():
    python = run(["python3", "--version"])
    if python.returncode != 0:
        python = run(["python", "--version"])
    nvidia = run(["nvidia-smi", "-L"])
    return {
        "python": (python.stdout or python.stderr).strip() or None,
        "cuda_available": nvidia.returncode == 0,
        "nvidia_smi": nvidia.stdout.strip().splitlines()[:4] if nvidia.returncode == 0 else [],
    }


def main():
    workspace = os.path.expanduser(REMOTE_WORKSPACE or "~")
    workspace_exists = os.path.isdir(workspace)
    git = git_info(workspace)
    datasets = inspect_datasets()
    env = environment_info()
    if not workspace_exists:
        code_status = "failed"
        error = "remote workspace is missing"
    elif EXPECTED_COMMIT and git.get("commit") and git.get("commit") != EXPECTED_COMMIT:
        code_status = "stale"
        error = "git commit does not match active code snapshot"
    elif git.get("is_repo") or not EXPECTED_COMMIT:
        code_status = "ready"
        error = None
    else:
        code_status = "unknown"
        error = "remote workspace is not a git repository"
    data_status = "ready" if all(row.get("status") == "ready" for row in datasets) else "failed" if datasets else "unknown"
    env_status = "ready" if env.get("python") else "failed"
    if code_status == "ready" and data_status in {"ready", "unknown"} and env_status == "ready":
        status = "ready"
    elif code_status == "stale":
        status = "stale"
    else:
        status = "failed"
    if status == "ready":
        error = None
    print(json.dumps({
        "remote_workspace": workspace,
        "workspace_exists": workspace_exists,
        "git": git,
        "datasets": datasets,
        "environment": env,
        "code_status": code_status,
        "data_status": data_status,
        "env_status": env_status,
        "smoke_status": "skipped",
        "status": status,
        "error": error,
    }))


main()
"""


def collect_ssh_snapshot(
    host_id: str,
    host_label: str,
    ssh_target: str,
    password: str | None = None,
    timeout_seconds: int = 15,
) -> HostSnapshot:
    probe = (
        REMOTE_PROBE.replace("__HOST_ID_JSON__", json.dumps(host_id))
        .replace("__HOST_LABEL_JSON__", json.dumps(host_label))
        .replace("__CODEX_PERMISSION_PROMPT_MARKERS_JSON__", json.dumps(CODEX_PERMISSION_PROMPT_MARKERS))
        .replace("__CODEX_PERMISSION_CHOICE_MARKERS_JSON__", json.dumps(CODEX_PERMISSION_CHOICE_MARKERS))
    )
    try:
        result = _run_probe(ssh_target, probe, password, timeout_seconds)
    except Exception as exc:
        return _error_snapshot(host_id, host_label, "ssh_exception", str(exc))

    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        message = f"ssh exited with code {result.returncode}"
        if detail:
            message = f"{message}: {detail}"
        return _error_snapshot(host_id, host_label, "ssh_exit", message)

    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return _error_snapshot(host_id, host_label, "invalid_json", str(exc))

    if not isinstance(payload, dict):
        return _error_snapshot(host_id, host_label, "invalid_json", "SSH probe returned non-object JSON")

    return HostSnapshot(
        host_id=_text(payload.get("host_id"), host_id),
        host_label=_text(payload.get("host_label"), host_label),
        collected_at_ms=_int(payload.get("collected_at_ms"), now_ms()),
        sessions=_parse_sessions(payload.get("sessions"), host_id),
        screen_sessions=_parse_screen_sessions(payload.get("screen_sessions")),
        errors=_parse_errors(payload.get("errors"), host_id),
    )


def probe_ssh_research_resources(
    ssh_target: str,
    remote_cwd: str,
    password: str | None = None,
    timeout_seconds: int = 15,
) -> tuple[dict[str, Any], str | None]:
    probe = REMOTE_RESEARCH_RESOURCE_PROBE.replace("__REMOTE_CWD_JSON__", json.dumps(remote_cwd or "~"))
    try:
        result = _run_probe(ssh_target, probe, password, timeout_seconds)
    except Exception as exc:
        return {}, str(exc)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return {}, detail or f"ssh exited with code {result.returncode}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return {}, f"invalid resource probe JSON: {exc}"
    if not isinstance(payload, dict):
        return {}, "resource probe returned non-object JSON"
    return payload, None


def discover_ssh_research_inventory(
    ssh_target: str,
    roots: list[str],
    password: str | None = None,
    timeout_seconds: int = 15,
) -> tuple[dict[str, Any], str | None]:
    probe = REMOTE_RESEARCH_INVENTORY_PROBE.replace("__ROOTS_JSON__", json.dumps(json.dumps(roots)))
    try:
        result = _run_probe(ssh_target, probe, password, timeout_seconds)
    except Exception as exc:
        return {}, str(exc)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return {}, detail or f"ssh exited with code {result.returncode}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return {}, f"invalid research inventory JSON: {exc}"
    if not isinstance(payload, dict):
        return {}, "research inventory returned non-object JSON"
    return payload, None


def inspect_ssh_research_project(
    ssh_target: str,
    remote_workspace: str,
    datasets: list[dict[str, Any]] | None = None,
    expected_commit: str | None = None,
    password: str | None = None,
    timeout_seconds: int = 15,
) -> tuple[dict[str, Any], str | None]:
    probe = (
        REMOTE_PROJECT_INSPECTION_PROBE.replace(
            "__REMOTE_WORKSPACE_JSON__", json.dumps(json.dumps(remote_workspace or "~"))
        )
        .replace("__DATASETS_JSON__", json.dumps(json.dumps(datasets or [])))
        .replace("__EXPECTED_COMMIT_JSON__", json.dumps(json.dumps(expected_commit)))
    )
    try:
        result = _run_probe(ssh_target, probe, password, timeout_seconds)
    except Exception as exc:
        return {}, str(exc)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return {}, detail or f"ssh exited with code {result.returncode}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return {}, f"invalid project inspection JSON: {exc}"
    if not isinstance(payload, dict):
        return {}, "project inspection returned non-object JSON"
    return payload, None


def read_ssh_timeline(
    ssh_target: str,
    transcript_path: str,
    password: str | None = None,
    timeout_seconds: int = 15,
    limit: int = 20,
    before: int | None = None,
) -> tuple[list[dict[str, Any]], str | None, int | None, bool]:
    before_literal = "None" if before is None else json.dumps(max(0, before))
    probe = (
        REMOTE_TIMELINE_PROBE.replace("__PATH_JSON__", json.dumps(transcript_path))
        .replace("__LIMIT_JSON__", json.dumps(max(0, min(limit, 200))))
        .replace("__BEFORE_JSON__", before_literal)
    )
    try:
        result = _run_probe(ssh_target, probe, password, timeout_seconds)
    except Exception as exc:
        return [], str(exc), None, False
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return [], detail or f"ssh exited with code {result.returncode}", None, False
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return [], f"invalid timeline JSON: {exc}", None, False
    if not isinstance(payload, dict):
        return [], "remote timeline returned non-object JSON", None, False
    rows = payload.get("timeline")
    if not isinstance(rows, list):
        return [], _text(payload.get("error"), "remote timeline returned no events"), None, False
    return (
        [row for row in rows if isinstance(row, dict)],
        _text(payload.get("error"), None),
        _optional_int(payload.get("next_before")),
        bool(payload.get("has_more")),
    )


def read_ssh_screen_capture(
    ssh_target: str,
    screen_session: str,
    password: str | None = None,
    timeout_seconds: int = 15,
    limit: int = 200,
) -> tuple[str, str | None]:
    probe = (
        REMOTE_SCREEN_CAPTURE_PROBE.replace("__SCREEN_SESSION_JSON__", json.dumps(screen_session))
        .replace("__LIMIT_JSON__", json.dumps(max(0, min(limit, 1000))))
    )
    try:
        result = _run_probe(ssh_target, probe, password, timeout_seconds)
    except Exception as exc:
        return "", str(exc)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return "", detail or f"ssh exited with code {result.returncode}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return "", f"invalid screen capture JSON: {exc}"
    if not isinstance(payload, dict):
        return "", "remote screen capture returned non-object JSON"
    return _text(payload.get("capture"), ""), _text(payload.get("error"), None)


def read_ssh_screen_permission_state(
    ssh_target: str,
    screen_session: str,
    password: str | None = None,
    timeout_seconds: int = 15,
) -> tuple[bool | None, str | None]:
    probe = (
        REMOTE_SCREEN_PERMISSION_PROBE.replace("__SCREEN_SESSION_JSON__", json.dumps(screen_session))
        .replace("__CODEX_PERMISSION_PROMPT_MARKERS_JSON__", json.dumps(CODEX_PERMISSION_PROMPT_MARKERS))
        .replace("__CODEX_PERMISSION_CHOICE_MARKERS_JSON__", json.dumps(CODEX_PERMISSION_CHOICE_MARKERS))
    )
    try:
        result = _run_probe(ssh_target, probe, password, timeout_seconds)
    except Exception as exc:
        return None, str(exc)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return None, detail or f"ssh exited with code {result.returncode}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return None, f"invalid screen approval JSON: {exc}"
    if not isinstance(payload, dict):
        return None, "remote screen approval check returned non-object JSON"
    error = _text(payload.get("error"), None)
    waiting = payload.get("waiting")
    if waiting is None:
        return None, error or "remote screen approval state is unavailable"
    if not isinstance(waiting, bool):
        return None, "remote screen approval check returned an invalid state"
    return waiting, error


def send_ssh_screen_approval(
    ssh_target: str,
    screen_session: str,
    key: str,
    password: str | None = None,
    timeout_seconds: int = 15,
) -> tuple[dict[str, Any] | None, str | None]:
    probe = (
        REMOTE_SCREEN_APPROVAL_PROBE.replace("__SCREEN_SESSION_JSON__", json.dumps(screen_session))
        .replace("__KEY_B64_JSON__", json.dumps(_text_to_utf8_b64(key)))
        .replace("__CODEX_PERMISSION_PROMPT_MARKERS_JSON__", json.dumps(CODEX_PERMISSION_PROMPT_MARKERS))
        .replace("__CODEX_PERMISSION_CHOICE_MARKERS_JSON__", json.dumps(CODEX_PERMISSION_CHOICE_MARKERS))
    )
    try:
        result = _run_probe(ssh_target, probe, password, timeout_seconds)
    except Exception as exc:
        return None, str(exc)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return None, detail or f"ssh exited with code {result.returncode}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return None, f"invalid screen approval result JSON: {exc}"
    if not isinstance(payload, dict):
        return None, "remote screen approval returned non-object JSON"
    return payload, None


def send_ssh_screen_input(
    ssh_target: str,
    screen_session: str,
    text: str,
    password: str | None = None,
    timeout_seconds: int = 15,
    enter: bool = True,
) -> str | None:
    probe = (
        REMOTE_SCREEN_INPUT_PROBE.replace("__SCREEN_SESSION_JSON__", json.dumps(screen_session))
        .replace("__TEXT_B64_JSON__", json.dumps(_text_to_utf8_b64(text)))
        .replace("__SUBMIT_JSON__", repr(bool(enter)))
    )
    try:
        result = _run_probe(ssh_target, probe, password, timeout_seconds)
    except Exception as exc:
        return str(exc)
    if result.returncode != 0:
        return (result.stderr or result.stdout or f"ssh exited with code {result.returncode}").strip()
    return None


def probe_ssh_skill_manifest(
    ssh_target: str,
    skills: list[str],
    *,
    password: str | None = None,
    timeout_seconds: int = 15,
) -> tuple[dict[str, Any], str | None]:
    requested = []
    for raw_name in skills:
        name = str(raw_name or "").strip()
        if name and name not in requested:
            requested.append(name)
    if not requested:
        return {"requested": [], "available": [], "missing": [], "error": None}, None
    probe = REMOTE_SKILL_MANIFEST_PROBE.replace("__SKILLS_JSON__", json.dumps(requested))
    try:
        result = _run_probe(ssh_target, probe, password, timeout_seconds)
    except Exception as exc:
        return {}, str(exc)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return {}, detail or f"ssh exited with code {result.returncode}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return {}, f"invalid skill manifest JSON: {exc}"
    if not isinstance(payload, dict):
        return {}, "remote skill manifest returned non-object JSON"
    return payload, _text(payload.get("error"), None)


def read_ssh_worker_lifecycle(
    ssh_target: str,
    lifecycle_path: str,
    *,
    password: str | None = None,
    timeout_seconds: int = 15,
) -> tuple[dict[str, Any] | None, str | None]:
    probe = REMOTE_WORKER_LIFECYCLE_PROBE.replace("__LIFECYCLE_PATH_JSON__", json.dumps(lifecycle_path))
    try:
        result = _run_probe(ssh_target, probe, password, timeout_seconds)
    except Exception as exc:
        return None, str(exc)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return None, detail or f"ssh exited with code {result.returncode}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return None, f"invalid worker lifecycle JSON: {exc}"
    if not isinstance(payload, dict):
        return None, "remote worker lifecycle returned non-object JSON"
    error = _text(payload.get("error"), None)
    lifecycle = payload.get("lifecycle")
    if lifecycle is None:
        return None, error
    if not isinstance(lifecycle, dict):
        return None, error or "remote worker lifecycle returned non-object state"
    return lifecycle, error


def start_ssh_screen_session(
    ssh_target: str,
    cwd: str | None = None,
    screen_name: str | None = None,
    command: str = "codex",
    initial_prompt: str | None = DEFAULT_REMOTE_CODEX_START_PROMPT,
    password: str | None = None,
    timeout_seconds: int = 15,
    full_access: bool = True,
    required_skills: list[str] | None = None,
    worker_mode: bool = False,
    worker_timeout_seconds: int | None = None,
    resume_session_id: str | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    if command not in {"codex"}:
        return None, "unsupported command"
    if resume_session_id and not re.fullmatch(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
        resume_session_id,
    ):
        return None, "invalid Codex session id"
    remote_command = (
        f"codex resume {shlex.quote(resume_session_id)}"
        if resume_session_id
        else CODEX_FULL_ACCESS_COMMAND if full_access else command
    )
    if screen_name and not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", screen_name):
        return None, "screen name may only contain letters, numbers, dot, underscore, and dash"
    skill_manifest, preflight_error = probe_ssh_skill_manifest(
        ssh_target,
        required_skills or [],
        password=password,
        timeout_seconds=timeout_seconds,
    )
    if preflight_error:
        return {
            "started": False,
            "preflight_failed": True,
            "skill_manifest": skill_manifest,
        }, preflight_error
    missing_skills = [str(name) for name in skill_manifest.get("missing", []) if str(name).strip()]
    if missing_skills:
        return {
            "started": False,
            "preflight_failed": True,
            "skill_manifest": skill_manifest,
        }, "missing required remote ARIS skills: " + ", ".join(missing_skills)
    probe = (
        REMOTE_START_SCREEN_PROBE.replace("__CWD_JSON__", json.dumps(cwd or "~"))
        .replace("__SCREEN_NAME_JSON__", json.dumps(screen_name) if screen_name is not None else "None")
        .replace("__COMMAND_JSON__", json.dumps(remote_command))
        .replace("__WORKER_MODE_JSON__", repr(bool(worker_mode)))
        .replace("__WORKER_TIMEOUT_SECONDS_JSON__", str(max(60, int(worker_timeout_seconds or 3600))))
        .replace("__WORKER_FULL_ACCESS_JSON__", repr(bool(full_access)))
        .replace(
            "__INITIAL_PROMPT_B64_JSON__",
            json.dumps(_text_to_utf8_b64(initial_prompt)) if initial_prompt is not None else "None",
        )
    )
    try:
        result = _run_probe(ssh_target, probe, password, timeout_seconds)
    except Exception as exc:
        return None, str(exc)
    if result.returncode != 0:
        return None, (result.stderr or result.stdout or f"ssh exited with code {result.returncode}").strip()
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return None, f"invalid start screen JSON: {exc}"
    if not isinstance(payload, dict):
        return None, "remote start screen returned non-object JSON"
    if payload.get("started") is not True:
        return None, _text(payload.get("error"), "remote screen did not start")
    payload["skill_manifest"] = skill_manifest
    return payload, None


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


def deploy_ssh_managed_snapshot(
    ssh_target: str,
    archive_path: Path,
    manifest_path: Path,
    *,
    remote_root: str,
    project_id: str,
    snapshot_id: str,
    archive_sha256: str,
    password: str | None = None,
    timeout_seconds: int = 30,
) -> tuple[dict[str, Any], str | None]:
    if not archive_path.is_file() or not manifest_path.is_file():
        return {}, "managed snapshot files are missing"
    if not remote_root.startswith("/"):
        return {}, "managed snapshot remote root must be an absolute Linux path"
    safe_project = re.sub(r"[^A-Za-z0-9_.-]+", "-", project_id).strip(".-") or "project"
    safe_snapshot = re.sub(r"[^A-Za-z0-9_.-]+", "-", snapshot_id).strip(".-") or "snapshot"
    upload_dir = posixpath.join(remote_root.rstrip("/") or "/", ".clideck-uploads", safe_snapshot)
    remote_archive = posixpath.join(upload_dir, "workspace.tar.gz")
    remote_manifest = posixpath.join(upload_dir, "manifest.json")
    client = None
    sftp = None
    try:
        client = _open_paramiko_client(ssh_target, password, timeout_seconds)
        sftp = client.open_sftp()
        _sftp_mkdir_p(sftp, upload_dir)
        sftp.put(str(archive_path), remote_archive)
        sftp.put(str(manifest_path), remote_manifest)
        probe = (
            REMOTE_MANAGED_SNAPSHOT_DEPLOY_PROBE.replace("__ARCHIVE_PATH_JSON__", json.dumps(json.dumps(remote_archive)))
            .replace("__MANIFEST_PATH_JSON__", json.dumps(json.dumps(remote_manifest)))
            .replace("__REMOTE_ROOT_JSON__", json.dumps(json.dumps(remote_root)))
            .replace("__PROJECT_ID_JSON__", json.dumps(json.dumps(safe_project)))
            .replace("__SNAPSHOT_ID_JSON__", json.dumps(json.dumps(safe_snapshot)))
            .replace("__EXPECTED_SHA256_JSON__", json.dumps(json.dumps(archive_sha256)))
        )
        stdin, stdout, stderr = client.exec_command("python3 -", timeout=timeout_seconds)
        stdin.write(probe)
        stdin.channel.shutdown_write()
        output = stdout.read().decode("utf-8", errors="replace")
        error_output = stderr.read().decode("utf-8", errors="replace").strip()
        if error_output and not output.strip():
            return {}, error_output
        try:
            payload = json.loads(output)
        except json.JSONDecodeError as exc:
            return {}, error_output or f"invalid managed deployment JSON: {exc}"
        if not isinstance(payload, dict) or payload.get("deployed") is not True:
            return {}, _text(payload.get("error") if isinstance(payload, dict) else None, "managed deployment failed")
        return payload, None
    except Exception as exc:
        return {}, str(exc)
    finally:
        if sftp is not None:
            sftp.close()
        if client is not None:
            client.close()


def _sftp_mkdir_p(sftp, remote_path: str) -> None:
    current = "/" if remote_path.startswith("/") else ""
    for part in [item for item in remote_path.split("/") if item]:
        current = posixpath.join(current, part)
        try:
            sftp.stat(current)
        except OSError:
            sftp.mkdir(current)


def _run_probe(ssh_target: str, probe: str, password: str | None, timeout_seconds: int):
    if password:
        return _run_probe_paramiko(ssh_target, probe, password, timeout_seconds)
    return subprocess.run(
        ["ssh", ssh_target, "python3", "-"],
        input=probe,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
    )


def _run_probe_paramiko(ssh_target: str, probe: str, password: str, timeout_seconds: int):
    client = _open_paramiko_client(ssh_target, password, timeout_seconds)
    try:
        stdin, stdout, stderr = client.exec_command("python3 -", timeout=timeout_seconds)
        stdin.write(probe)
        stdin.channel.shutdown_write()
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        code = stdout.channel.recv_exit_status()
        return _ProbeResult(returncode=code, stdout=out, stderr=err)
    finally:
        client.close()


def _open_paramiko_client(ssh_target: str, password: str | None, timeout_seconds: int):
    try:
        import paramiko
    except ModuleNotFoundError as exc:  # pragma: no cover - dependency is declared
        raise RuntimeError("managed SSH transfers require paramiko to be installed") from exc

    logging.getLogger("paramiko.transport").setLevel(logging.CRITICAL)
    username, hostname, port = _parse_ssh_target(ssh_target)
    client = paramiko.SSHClient()
    client.load_system_host_keys()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        hostname=hostname,
        port=port,
        username=username,
        password=password,
        timeout=timeout_seconds,
        banner_timeout=timeout_seconds,
        auth_timeout=timeout_seconds,
        look_for_keys=password is None,
        allow_agent=password is None,
    )
    return client


class _ProbeResult:
    def __init__(self, returncode: int, stdout: str, stderr: str) -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _parse_ssh_target(ssh_target: str) -> tuple[str | None, str, int]:
    target = ssh_target.strip()
    username: str | None = None
    if "@" in target:
        username, target = target.split("@", 1)
    port = 22
    if ":" in target and not target.startswith("["):
        host_part, port_part = target.rsplit(":", 1)
        if port_part.isdigit():
            target = host_part
            port = int(port_part)
    return username or None, target.strip("[]"), port


def _parse_sessions(value: Any, host_id: str) -> list[HostSession]:
    if not isinstance(value, list):
        return []

    sessions: list[HostSession] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        try:
            sessions.append(
                HostSession(
                    key=_text(item.get("key"), ""),
                    host_id=_text(item.get("host_id"), host_id),
                    platform=_text(item.get("platform"), "unknown"),
                    source=_text(item.get("source"), "ssh"),
                    status=_text(item.get("status"), "idle"),
                    confidence=_text(item.get("confidence"), "low"),
                    evidence=_text_list(item.get("evidence")),
                    session_id=_optional_text(item.get("session_id")),
                    cwd=_optional_text(item.get("cwd")),
                    project_name=_optional_text(item.get("project_name")),
                    last_event=_optional_text(item.get("last_event")),
                    last_prompt=_optional_text(item.get("last_prompt")),
                    last_response=_optional_text(item.get("last_response")),
                    model=_optional_text(item.get("model")),
                    pid=_optional_int(item.get("pid")),
                    ppid=_optional_int(item.get("ppid")),
                    tty=_optional_text(item.get("tty")),
                    tmux_session=_optional_text(item.get("tmux_session")),
                    tmux_window=_optional_text(item.get("tmux_window")),
                    tmux_pane=_optional_text(item.get("tmux_pane")),
                    screen_session=_optional_text(item.get("screen_session")),
                    transcript_path=_optional_text(item.get("transcript_path")),
                    transcript_mtime_ms=_optional_int(item.get("transcript_mtime_ms")),
                    resume_command=_optional_text(item.get("resume_command")),
                )
            )
        except TypeError:
            continue
    return [session for session in sessions if session.key]


def _parse_errors(value: Any, host_id: str) -> list[CollectorError]:
    if not isinstance(value, list):
        return []

    errors: list[CollectorError] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        errors.append(
            CollectorError(
                host_id=_text(item.get("host_id"), host_id),
                message=_text(item.get("message"), ""),
                kind=_text(item.get("kind"), "collector_error"),
            )
        )
    return errors


def _parse_screen_sessions(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    screens: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        screen_session = _optional_text(item.get("screen_session"))
        if not screen_session:
            continue
        row: dict[str, Any] = {
            "screen_session": screen_session,
            "name": _optional_text(item.get("name")) or screen_session,
            "state": _optional_text(item.get("state")),
            "cwd": _optional_text(item.get("cwd")),
            "project_name": _optional_text(item.get("project_name")),
            "command": _optional_text(item.get("command")),
            "pid": _optional_int(item.get("pid")),
        }
        screens.append(row)
    return screens


def _error_snapshot(host_id: str, host_label: str, kind: str, message: str) -> HostSnapshot:
    return HostSnapshot(
        host_id=host_id,
        host_label=host_label,
        collected_at_ms=now_ms(),
        sessions=[],
        errors=[CollectorError(host_id=host_id, kind=kind, message=message)],
    )


def _text(value: Any, default: str | None) -> str | None:
    if isinstance(value, str):
        return value
    return default


def _optional_text(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    return None


def _optional_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _text_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    return default
