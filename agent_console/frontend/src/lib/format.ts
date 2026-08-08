import type { ChatMessage, HostSession } from "./types";

export function cn(...values: Array<string | false | null | undefined>): string {
  return values.filter(Boolean).join(" ");
}

export function formatAge(timestamp?: number | null): string {
  if (!timestamp) return "未知";
  const diff = Math.max(0, Date.now() - timestamp);
  if (diff < 60_000) return `${Math.round(diff / 1000)} 秒前`;
  if (diff < 3_600_000) return `${Math.round(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.round(diff / 3_600_000)} 小时前`;
  return `${Math.round(diff / 86_400_000)} 天前`;
}

export function formatClock(timestamp?: number | null): string {
  if (!timestamp) return "尚未刷新";
  return new Date(timestamp).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export function sessionTitle(session: HostSession): string {
  return session.project_name || lastPathPart(session.cwd) || session.session_id || session.key;
}

export function lastPathPart(value?: string | null): string {
  if (!value) return "";
  const parts = value.replaceAll("\\", "/").split("/").filter(Boolean);
  return parts.at(-1) || value;
}

export function activityText(session: HostSession): string {
  const internalMarkers = [
    "<in-app-browser-context",
    "<environment_context",
    "<permissions instructions>",
    "<app-context>",
    "<skills_instructions>",
    "<plugins_instructions>",
    "<workspace_roots>",
  ];
  return [session.last_prompt, session.last_response, session.last_event]
    .find((value) => value && !internalMarkers.some((marker) => value.includes(marker)))
    || "暂无活动摘要";
}

export function compactId(value?: string | null, size = 9): string {
  if (!value) return "—";
  return value.length <= size * 2 ? value : `${value.slice(0, size)}…${value.slice(-5)}`;
}

function rowPayload(row: unknown): Record<string, unknown> {
  if (!row || typeof row !== "object") return {};
  const source = row as Record<string, unknown>;
  const payload = source.payload && typeof source.payload === "object" ? source.payload as Record<string, unknown> : source;
  return payload.item && typeof payload.item === "object" ? payload.item as Record<string, unknown> : payload;
}

function contentText(content: unknown): string {
  if (typeof content === "string") return content;
  if (content == null) return "";
  if (!Array.isArray(content)) {
    if (typeof content === "object") return JSON.stringify(content, null, 2);
    return String(content);
  }
  return content.map((item) => {
    if (typeof item === "string") return item;
    if (!item || typeof item !== "object") return "";
    const block = item as Record<string, unknown>;
    if (block.type === "thinking" && !block.thinking) return "";
    const body = block.text ?? block.content ?? block.output ?? block.result ?? block.input ?? block.thinking ?? "";
    const name = block.name ?? block.tool_name;
    return name ? `${String(name)}\n${contentText(body)}`.trim() : contentText(body);
  }).filter(Boolean).join("\n");
}

function messageContent(payload: Record<string, unknown>): unknown {
  const message = payload.message;
  if (message && typeof message === "object") return (message as Record<string, unknown>).content;
  return payload.content;
}

function messageText(row: unknown): string {
  const payload = rowPayload(row);
  if (payload.type === "token_count") return "";
  if (typeof payload.message === "string") return payload.message.trim();
  if (typeof payload.last_agent_message === "string") return payload.last_agent_message.trim();
  if (typeof payload.codex_error_info === "string") return payload.codex_error_info.trim();
  const direct = contentText(messageContent(payload));
  if (direct) return direct.trim();
  if (typeof payload.arguments === "string") return payload.arguments.trim();
  if (typeof payload.output === "string") return payload.output.trim();
  return "";
}

function messageKind(row: unknown): ChatMessage["kind"] {
  const payload = rowPayload(row);
  const source = row && typeof row === "object" ? row as Record<string, unknown> : {};
  const type = String(payload.type || source.type || "").toLowerCase();
  const message = payload.message && typeof payload.message === "object" ? payload.message as Record<string, unknown> : {};
  const role = String(payload.role || message.role || "").toLowerCase();
  const content = messageContent(payload);
  const blockTypes = Array.isArray(content)
    ? content.map((block) => block && typeof block === "object" ? String((block as Record<string, unknown>).type || "") : "")
    : [];
  if (blockTypes.some((item) => item === "tool_use" || item === "tool_result")) return "tool";
  if (type === "user_message" || role === "user") return "user";
  if (type === "agent_message" || type === "task_complete" || role === "assistant") return "assistant";
  if (["function", "tool", "shell", "exec"].some((item) => type.includes(item))) return "tool";
  return "system";
}

function isInternalRow(row: unknown): boolean {
  const payload = rowPayload(row);
  const source = row && typeof row === "object" ? row as Record<string, unknown> : {};
  const type = String(payload.type || source.type || "");
  const message = payload.message && typeof payload.message === "object" ? payload.message as Record<string, unknown> : {};
  const role = String(payload.role || message.role || "");
  const hiddenTypes = new Set(["last-prompt", "permission-mode", "file-history-snapshot", "attachment", "ai-title", "turn_context", "token_count"]);
  if (hiddenTypes.has(type) || role === "developer" || role === "system") return true;
  const text = messageText(row);
  return ["<environment_context", "<permissions instructions>", "<app-context>", "<skills_instructions>", "<plugins_instructions>", "<workspace_roots>"].some((marker) => text.includes(marker));
}

export function normalizeTimeline(rows: unknown[]): ChatMessage[] {
  const result: ChatMessage[] = [];
  rows.forEach((row, rowIndex) => {
    if (isInternalRow(row)) return;
    const payload = rowPayload(row);
    const source = row && typeof row === "object" ? row as Record<string, unknown> : {};
    const content = messageContent(payload);
    const baseKind = messageKind(row);
    const label = baseKind === "user" ? "你" : baseKind === "assistant" ? "Agent" : baseKind === "tool" ? "工具" : String(payload.type || source.type || "系统");
    const createdAt = String(payload.created_at || source.created_at || source.timestamp || "") || undefined;
    if (Array.isArray(content)) {
      content.forEach((block, blockIndex) => {
        if (!block || typeof block !== "object") return;
        const item = block as Record<string, unknown>;
        const kind: ChatMessage["kind"] = item.type === "thinking" ? "system" : item.type === "tool_use" || item.type === "tool_result" ? "tool" : baseKind;
        const text = contentText(item.text ?? item.content ?? item.output ?? item.input ?? item.thinking ?? item);
        if (!text.trim()) return;
        result.push({ id: `${rowIndex}-${blockIndex}`, kind, label: kind === "system" ? "思考" : kind === "tool" ? "工具" : label, text: text.trim(), createdAt });
      });
      return;
    }
    const text = messageText(row);
    if (text) result.push({ id: String(source.id || `${rowIndex}`), kind: baseKind, label, text, createdAt });
  });

  const seen = new Set<string>();
  return result.filter((message) => {
    if (message.kind !== "user" && message.kind !== "assistant") return true;
    const key = `${message.kind}:${message.text.replace(/\s+/g, " ").trim()}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export function normalizeResearchMessages(rows: Array<Record<string, unknown>>): ChatMessage[] {
  return rows.map((row, index) => {
    const role = String(row.role || row.kind || "assistant");
    const kind: ChatMessage["kind"] = role === "user" ? "user" : role === "assistant" ? "assistant" : "system";
    return {
      id: String(row.id || index),
      kind,
      label: kind === "user" ? "你" : kind === "assistant" ? "ARIS" : role,
      text: contentText(row.text ?? row.content ?? row.message ?? ""),
      createdAt: typeof row.created_at === "string" ? row.created_at : undefined,
    };
  }).filter((message) => message.text.trim());
}
