import { describe, expect, it } from "vitest";
import type { HostSnapshot } from "../../lib/types";
import { assignHostTones, RECENT_ACTIVITY_WINDOW_MS, hostTone, recentStatusCounts } from "./stats";

describe("recentStatusCounts", () => {
  it("keeps current sessions and excludes old completed history", () => {
    const now = 2_000_000_000_000;
    const host = {
      sessions: [
        { status: "running", transcript_mtime_ms: now - RECENT_ACTIVITY_WINDOW_MS * 2 },
        { status: "completed", transcript_mtime_ms: now - 60_000 },
        { status: "stale", transcript_mtime_ms: now - 120_000 },
        { status: "completed", transcript_mtime_ms: now - RECENT_ACTIVITY_WINDOW_MS - 1 },
      ],
    } as HostSnapshot;

    expect(recentStatusCounts([host], now)).toEqual({
      total: 3,
      running: 1,
      completed: 1,
      stale: 1,
    });
  });

  it("does not treat a host collection timestamp as session activity", () => {
    const now = 2_000_000_000_000;
    const host = {
      collected_at_ms: now,
      sessions: [{ status: "completed", transcript_mtime_ms: null }],
    } as HostSnapshot;

    expect(recentStatusCounts([host], now)).toEqual({ total: 0 });
  });
});

describe("hostTone", () => {
  it("keeps local distinct and assigns stable remote tones", () => {
    expect(hostTone("local")).toBe(0);
    expect(hostTone("10.161.90.114")).toBe(hostTone("10.161.90.114"));
    expect(hostTone("10.161.90.114")).toBeGreaterThanOrEqual(1);
    expect(hostTone("10.161.90.114")).toBeLessThanOrEqual(5);
  });

  it("resolves collisions across the active host set", () => {
    const hosts = [
      "local",
      "10.161.90.114",
      "connect.bjb2.seetacloud.com",
      "connect.bjb1.seetacloud.com",
      "10.160.4.89",
    ];

    const assignments = assignHostTones(hosts);

    expect(assignments.local).toBe(0);
    expect(new Set(hosts.map((hostId) => assignments[hostId])).size).toBe(hosts.length);
  });

  it("stays stable when the host order changes", () => {
    const hosts = ["local", "server-b", "server-a", "server-c"];

    expect(assignHostTones([...hosts].reverse())).toEqual(assignHostTones(hosts));
  });
});
