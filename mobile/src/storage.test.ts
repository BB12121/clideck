import { beforeEach, describe, expect, it } from "vitest";
import { loadActiveProfileId, loadProfiles, saveActiveProfileId, saveProfiles } from "./storage";
import type { Profile } from "./types";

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
});
