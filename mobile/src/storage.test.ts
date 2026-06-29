import { beforeEach, describe, expect, it } from "vitest";
import { loadActiveProfileId, loadProfiles, saveActiveProfileId, saveBackgroundKnownStatuses, saveProfiles } from "./storage";
import type { Profile, SnapshotResponse } from "./types";

const profile: Profile = {
  id: "192.168.1.20:7878",
  host: "192.168.1.20",
  port: 7878,
  token: "secret-token",
  name: "Desk",
  createdAt: 1,
  lastUsedAt: 2,
};

const hostnameProfile: Profile = {
  ...profile,
  id: "agent-console:7878",
  host: "agent-console",
  name: "Agent Console",
};

describe("profile storage", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("saves and loads profiles", async () => {
    await saveProfiles([profile]);

    await expect(loadProfiles()).resolves.toEqual([profile]);
  });

  it("saves and loads active profile id", async () => {
    await saveActiveProfileId(profile.id);

    await expect(loadActiveProfileId()).resolves.toBe(profile.id);
  });

  it("returns no profiles for malformed persisted JSON", async () => {
    localStorage.setItem("clideck.profiles", "{not-json");

    await expect(loadProfiles()).resolves.toEqual([]);
  });

  it("filters malformed stored profile entries", async () => {
    localStorage.setItem("clideck.profiles", JSON.stringify([profile, hostnameProfile, { ...profile, token: "" }, { host: "8.8.8.8", port: 7878 }]));

    await expect(loadProfiles()).resolves.toEqual([profile, hostnameProfile]);
  });

  it("syncs snapshot statuses for the native background monitor", async () => {
    localStorage.setItem("clideck.backgroundNotifiedCompleted", JSON.stringify({ finished: true, running: true, gone: true }));
    const snapshot: SnapshotResponse = {
      hosts: [
        {
          host_id: "local",
          host_label: "Local",
          collected_at_ms: 1,
          errors: [],
          sessions: [
            {
              key: "running",
              host_id: "local",
              platform: "codex",
              source: "codex",
              status: "running",
              confidence: "high",
            },
            {
              key: "finished",
              host_id: "local",
              platform: "codex",
              source: "codex",
              status: "completed",
              confidence: "high",
            },
          ],
        },
      ],
      counts: { total: 2, running: 1, completed: 1 },
      last_refresh_ms: 1,
    };

    await saveBackgroundKnownStatuses(snapshot);

    expect(JSON.parse(localStorage.getItem("clideck.backgroundKnownStatuses") ?? "{}")).toEqual({
      running: "running",
      finished: "completed",
    });
    expect(JSON.parse(localStorage.getItem("clideck.backgroundNotifiedCompleted") ?? "{}")).toEqual({ finished: true });
  });
});
