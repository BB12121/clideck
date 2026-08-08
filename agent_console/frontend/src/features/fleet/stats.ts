import type { HostSnapshot } from "../../lib/types";

export const RECENT_ACTIVITY_DAYS = 7;
export const RECENT_ACTIVITY_WINDOW_MS = RECENT_ACTIVITY_DAYS * 24 * 60 * 60 * 1_000;

const CURRENT_STATUSES = new Set(["running", "waiting", "idle"]);

export function hostTone(hostId: string): number {
  if (hostId === "local") return 0;
  let hash = 0;
  for (let index = 0; index < hostId.length; index += 1) {
    hash = ((hash << 5) - hash + hostId.charCodeAt(index)) | 0;
  }
  return Math.abs(hash) % 5 + 1;
}

export function assignHostTones(hostIds: string[]): Record<string, number> {
  const assignments: Record<string, number> = {};
  const uniqueHostIds = [...new Set(hostIds.filter(Boolean))];

  if (uniqueHostIds.includes("local")) assignments.local = 0;

  const occupied = new Set<number>();
  uniqueHostIds
    .filter((hostId) => hostId !== "local")
    .sort((left, right) => left.localeCompare(right))
    .forEach((hostId) => {
      const preferred = hostTone(hostId);
      let assigned = preferred;

      for (let offset = 0; offset < 5; offset += 1) {
        const candidate = ((preferred - 1 + offset) % 5) + 1;
        if (!occupied.has(candidate)) {
          assigned = candidate;
          break;
        }
      }

      assignments[hostId] = assigned;
      occupied.add(assigned);
    });

  return assignments;
}

export function recentStatusCounts(
  hosts: HostSnapshot[],
  now = Date.now(),
  windowMs = RECENT_ACTIVITY_WINDOW_MS,
): Record<string, number> {
  const counts: Record<string, number> = { total: 0 };
  const cutoff = now - windowMs;

  hosts.forEach((host) => host.sessions.forEach((session) => {
    const isCurrent = CURRENT_STATUSES.has(session.status);
    const updatedRecently = Boolean(session.transcript_mtime_ms && session.transcript_mtime_ms >= cutoff);
    if (!isCurrent && !updatedRecently) return;
    counts.total += 1;
    counts[session.status] = (counts[session.status] || 0) + 1;
  }));

  return counts;
}
