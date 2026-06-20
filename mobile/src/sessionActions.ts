import type { HostSession, HostSnapshot, SendRoute } from "./types";

const STATUS_PRIORITY: Record<string, number> = {
  waiting: 0,
  approval: 0,
  running: 1,
  idle: 2,
  completed: 3,
};

export function chooseSendRoute(session: HostSession): SendRoute | null {
  if (session.host_id === "local" && session.platform === "codex" && session.session_id) {
    return "local-codex-prompt";
  }
  if (session.host_id === "local" && session.tmux_pane) {
    return "local-input";
  }
  if (session.screen_session) {
    return "screen-input";
  }
  return null;
}

export function sortSessions(hosts: HostSnapshot[]): Array<{ host: HostSnapshot; session: HostSession }> {
  return hosts
    .flatMap((host) => host.sessions.map((session) => ({ host, session })))
    .sort((a, b) => {
      const statusDelta = priority(a.session.status) - priority(b.session.status);
      if (statusDelta !== 0) return statusDelta;
      return (b.session.transcript_mtime_ms ?? 0) - (a.session.transcript_mtime_ms ?? 0);
    });
}

function priority(status: string): number {
  return STATUS_PRIORITY[status] ?? 4;
}
