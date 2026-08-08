import type { ChatMessage, HostSession, ScreenSession } from "../../lib/types";

export function canResumeRemoteSession(session?: HostSession | null): boolean {
  return Boolean(
    session
      && session.host_id !== "local"
      && session.platform === "codex"
      && session.session_id
      && !session.screen_session,
  );
}

export function availableScreenSessions(
  screens: ScreenSession[],
  sessions: HostSession[],
  currentSessionKey?: string,
): ScreenSession[] {
  const occupied = new Set(
    sessions.flatMap((candidate) => {
      if (
        candidate.key === currentSessionKey
        || !candidate.screen_session
        || (candidate.platform === "screen" && candidate.source === "screen")
      ) return [];
      return [candidate.screen_session];
    }),
  );
  return screens.filter((screen) => {
    const value = screenSessionValue(screen);
    return Boolean(value && !occupied.has(value));
  });
}

export function screenSessionValue(screen: ScreenSession): string {
  return String(screen.screen_session || screen.session || screen.name || "").trim();
}

export function screenSessionLabel(screen: ScreenSession): string {
  const value = screenSessionValue(screen);
  const name = String(screen.name || "").trim();
  return [name || value, name && value !== name ? value : "", screen.state, screen.cwd]
    .filter(Boolean)
    .join(" · ");
}

function timelineRowKey(row: unknown): string {
  if (row && typeof row === "object") {
    const source = row as Record<string, unknown>;
    if (source.id != null) return `id:${String(source.id)}`;
  }
  return JSON.stringify(row);
}

function uniqueTimeline(rows: unknown[]): unknown[] {
  const seen = new Set<string>();
  return rows.filter((row) => {
    const key = timelineRowKey(row);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export function prependOlderTimeline(current: unknown[], older: unknown[]): unknown[] {
  return uniqueTimeline([...older, ...current]);
}

export function mergeLatestTimeline(current: unknown[], latest: unknown[]): unknown[] {
  return uniqueTimeline([...current, ...latest]);
}

function normalizedText(value: string): string {
  return value.replace(/\s+/g, " ").trim();
}

export function reconcilePendingMessages(pending: ChatMessage[], transcript: ChatMessage[]): ChatMessage[] {
  return pending.filter((message) => {
    if (message.pendingUser) {
      const target = normalizedText(message.text);
      return !transcript.some((item) => item.kind === "user" && normalizedText(item.text) === target);
    }
    if (message.pendingThinking && message.userText) {
      const target = normalizedText(message.userText);
      let userIndex = -1;
      transcript.forEach((item, index) => {
        if (item.kind === "user" && normalizedText(item.text) === target) userIndex = index;
      });
      if (userIndex < 0) return true;
      return !transcript.slice(userIndex + 1).some((item) => item.kind !== "user" && normalizedText(item.text));
    }
    return true;
  });
}
