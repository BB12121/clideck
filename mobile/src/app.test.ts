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

const remoteScreenSnapshot: SnapshotResponse = {
  hosts: [
    {
      host_id: "gpu",
      host_label: "GPU",
      collected_at_ms: 2,
      enable_actions: true,
      errors: [],
      sessions: [
        {
          key: "remote-screen-session",
          host_id: "gpu",
          platform: "codex",
          source: "screen",
          status: "running",
          confidence: "high",
          session_id: "abc",
          screen_session: "codex-a",
          project_name: "remote-repo",
        },
      ],
    },
  ],
  counts: { total: 1, running: 1 },
  last_refresh_ms: 2,
};

const disabledRemoteScreenSnapshot: SnapshotResponse = {
  hosts: [{ ...remoteScreenSnapshot.hosts[0], enable_actions: false }],
  counts: remoteScreenSnapshot.counts,
  last_refresh_ms: remoteScreenSnapshot.last_refresh_ms,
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

  it("opens remote screen sessions without loading local Codex approvals", async () => {
    const approvals = vi.fn(async () => {
      throw new Error("approvals should not be requested for remote screen sessions");
    });
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: async () => remoteScreenSnapshot,
      timeline: async () => ({
        session: remoteScreenSnapshot.hosts[0].sessions[0],
        host: { id: "gpu", label: "GPU" },
        timeline: [],
        error: null,
        next_before: null,
        has_more: false,
        terminal_capture: "remote terminal",
        terminal_error: null,
      }),
      sendText: async () => ({ sent: true }),
      sendScreenKey: async () => ({ sent: true }),
      approvals,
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
    document.querySelector<HTMLElement>("[data-session-key='remote-screen-session']")?.click();
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(approvals).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain("remote terminal");
    expect(document.querySelector("[data-screen-action='enter']")).not.toBeNull();
  });

  it("does not show screen-key controls for local Codex sessions", async () => {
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
    document.querySelector<HTMLElement>("[data-session-key='local-codex-session']")?.click();
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(document.body.textContent).toContain("No transcript rows.");
    expect(document.querySelector("[data-screen-action='enter']")).toBeNull();
  });

  it("renders only approval decisions allowed by the backend", async () => {
    const resolveApproval = vi.fn(async () => ({ resolved: true }));
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: async () => snapshot,
      timeline: async () => timeline,
      sendText: async () => ({ sent: true }),
      sendScreenKey: async () => ({ sent: true }),
      approvals: async () => ({
        approvals: [
          {
            id: "approval-1",
            title: "Command approval",
            detail: "npm test",
            options: ["accept", "decline"],
          },
        ],
      }),
      resolveApproval,
    }));
    const app = createCliDeckMobileApp(document.getElementById("app")!, {
      loadProfiles: async () => [profile],
      loadActiveProfileId: async () => profile.id,
      saveProfiles: async () => undefined,
      saveActiveProfileId: async () => undefined,
      apiFactory,
    });

    await app.start();
    document.querySelector<HTMLElement>("[data-session-key='local-codex-session']")?.click();
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(document.querySelector("[data-approval-decision='accept']")).not.toBeNull();
    expect(document.querySelector("[data-approval-decision='decline']")).not.toBeNull();
    expect(document.querySelector("[data-approval-decision='acceptForSession']")).toBeNull();
    expect(document.querySelector("[data-approval-decision='cancel']")).toBeNull();

    document.querySelector<HTMLElement>("[data-approval-decision='accept']")?.click();
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(resolveApproval).toHaveBeenCalledWith("local-codex-session", "approval-1", "accept");
  });

  it("does not render approval actions when the backend allows none", async () => {
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: async () => snapshot,
      timeline: async () => timeline,
      sendText: async () => ({ sent: true }),
      sendScreenKey: async () => ({ sent: true }),
      approvals: async () => ({
        approvals: [
          {
            id: "approval-1",
            title: "Command approval",
            detail: "npm test",
            options: [],
          },
        ],
      }),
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
    document.querySelector<HTMLElement>("[data-session-key='local-codex-session']")?.click();
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(document.body.textContent).toContain("Command approval");
    expect(document.querySelector("[data-approval-decision]")).toBeNull();
  });

  it("does not show screen-key controls for remote hosts with actions disabled", async () => {
    const sendText = vi.fn(async () => ({ sent: true }));
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: async () => disabledRemoteScreenSnapshot,
      timeline: async () => ({
        session: disabledRemoteScreenSnapshot.hosts[0].sessions[0],
        host: { id: "gpu", label: "GPU" },
        timeline: [],
        error: null,
        next_before: null,
        has_more: false,
        terminal_capture: "remote terminal",
        terminal_error: null,
      }),
      sendText,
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
    document.querySelector<HTMLElement>("[data-session-key='remote-screen-session']")?.click();
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(document.body.textContent).toContain("remote terminal");
    expect(document.querySelector("[data-screen-action='enter']")).toBeNull();
    expect(document.querySelector<HTMLTextAreaElement>("[data-compose]")?.disabled).toBe(true);
    expect(document.querySelector<HTMLButtonElement>("[data-send]")?.disabled).toBe(true);
    expect(sendText).not.toHaveBeenCalled();
  });
});
