import { beforeEach, describe, expect, it, vi } from "vitest";
import { createCliDeckMobileApp } from "./app";
import type { Profile, SnapshotResponse, TimelineResponse } from "./types";

const profile: Profile = {
  id: "192.168.1.20:7878",
  host: "192.168.1.20",
  port: 7878,
  token: "secret-token",
  name: "Desk",
  createdAt: 1,
  lastUsedAt: 1,
};

const snapshot: SnapshotResponse = {
  hosts: [
    {
      host_id: "local",
      host_label: "Local",
      collected_at_ms: 1,
      errors: [],
      sessions: [
        {
          key: "local-codex-session",
          host_id: "local",
          platform: "codex",
          source: "codex",
          status: "running",
          confidence: "high",
          session_id: "abc",
          project_name: "repo",
          last_prompt: "fix tests",
        },
      ],
    },
  ],
  counts: { total: 1, running: 1 },
  last_refresh_ms: 1,
};

const timeline: TimelineResponse = {
  session: snapshot.hosts[0].sessions[0],
  host: { id: "local", label: "Local" },
  timeline: [],
  error: null,
  next_before: null,
  has_more: false,
  terminal_capture: null,
  terminal_error: null,
};

describe("CliDeck mobile app", () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="app"></div>';
  });

  it("shows connection setup when no profile exists", async () => {
    const app = createCliDeckMobileApp(document.getElementById("app")!, {
      loadProfiles: async () => [],
      loadActiveProfileId: async () => null,
    });

    await app.start();

    expect(document.body.textContent).toContain("Connect to CliDeck");
    expect(document.querySelector<HTMLInputElement>("[name='host']")).not.toBeNull();
  });

  it("loads sessions when a saved profile can ping", async () => {
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: async () => snapshot,
      timeline: async () => timeline,
      sendText: async () => ({ sent: true }),
      sendScreenKey: async () => ({ sent: true }),
      approvals: async () => ({ approvals: [] }),
      resolveApproval: async () => ({ resolved: true }),
    }));
    const app = createCliDeckMobileApp(document.getElementById("app")!, {
      loadProfiles: async () => [profile],
      loadActiveProfileId: async () => profile.id,
      saveProfiles: async () => undefined,
      saveActiveProfileId: async () => undefined,
      apiFactory,
    });

    await app.start();

    expect(apiFactory).toHaveBeenCalledWith(profile);
    expect(document.body.textContent).toContain("repo");
    expect(document.body.textContent).toContain("running");
  });
});
