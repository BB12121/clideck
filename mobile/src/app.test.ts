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
    vi.useRealTimers();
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

  it("renders a startup state while the saved profile is still connecting", async () => {
    let resolvePing: (value: unknown) => void = () => undefined;
    const ping = vi.fn(() => new Promise((resolve) => {
      resolvePing = resolve;
    }));
    const apiFactory = vi.fn(() => ({
      ping,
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

    const start = app.start();
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();

    expect(document.body.textContent).toContain("Connecting to CliDeck");
    resolvePing({ ok: true });
    await start;
  });

  it("auto-refreshes open chats and shows a completion notice when a task completes", async () => {
    vi.useFakeTimers();
    const completedSnapshot: SnapshotResponse = {
      ...snapshot,
      hosts: [
        {
          ...snapshot.hosts[0],
          sessions: [{ ...snapshot.hosts[0].sessions[0], status: "completed" }],
        },
      ],
      counts: { total: 1, completed: 1 },
      last_refresh_ms: 2,
    };
    const refreshedTimeline: TimelineResponse = {
      ...timeline,
      timeline: [{ type: "event_msg", payload: { type: "agent_message", message: "finished now" } }],
    };
    const snapshotRequest = vi.fn(async () => (snapshotRequest.mock.calls.length > 1 ? completedSnapshot : snapshot));
    const timelineRequest = vi.fn(async () => refreshedTimeline);
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: snapshotRequest,
      timeline: timelineRequest,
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
      autoRefreshMs: 1000,
    });

    await app.start();
    document.querySelector<HTMLElement>("[data-session-key='local-codex-session']")?.click();
    await Promise.resolve();
    await Promise.resolve();

    expect(snapshotRequest).toHaveBeenCalledTimes(1);
    expect(timelineRequest).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1000);

    expect(snapshotRequest).toHaveBeenCalledTimes(2);
    expect(timelineRequest).toHaveBeenCalledTimes(2);
    expect(document.querySelector(".completion-notice")?.textContent).toContain("Task completed");
    expect(document.querySelector(".completion-notice")?.textContent).toContain("repo");
    expect(document.querySelector("[data-transcript]")?.textContent).toContain("finished now");

    vi.useRealTimers();
  });

  it("keeps the composer draft and focus across chat auto-refreshes", async () => {
    vi.useFakeTimers();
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
      autoRefreshMs: 1000,
    });

    await app.start();
    document.querySelector<HTMLElement>("[data-session-key='local-codex-session']")?.click();
    await Promise.resolve();
    await vi.advanceTimersByTimeAsync(0);

    const composer = document.querySelector<HTMLTextAreaElement>("[data-compose]")!;
    composer.focus();
    composer.value = "please keep this draft";
    composer.dispatchEvent(new Event("input", { bubbles: true }));

    await vi.advanceTimersByTimeAsync(1000);

    const nextComposer = document.querySelector<HTMLTextAreaElement>("[data-compose]")!;
    expect(nextComposer.value).toBe("please keep this draft");
    expect(document.activeElement).toBe(nextComposer);

    vi.useRealTimers();
  });

  it("does not jump to the newest message during auto-refresh while reading older chat", async () => {
    vi.useFakeTimers();
    const scrollDescriptor = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollTo");
    const scrollTo = vi.fn();
    Object.defineProperty(HTMLElement.prototype, "scrollTo", { value: scrollTo, configurable: true });
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: async () => snapshot,
      timeline: async () => ({
        ...timeline,
        timeline: [{ type: "event_msg", payload: { type: "agent_message", message: "refreshed answer" } }],
      }),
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
      autoRefreshMs: 1000,
    });

    try {
      await app.start();
      document.querySelector<HTMLElement>("[data-session-key='local-codex-session']")?.click();
      await Promise.resolve();
      await vi.advanceTimersByTimeAsync(20);
      scrollTo.mockClear();

      const transcript = document.querySelector<HTMLElement>("[data-transcript]")!;
      Object.defineProperty(transcript, "scrollHeight", { value: 1200, configurable: true });
      Object.defineProperty(transcript, "clientHeight", { value: 300, configurable: true });
      transcript.scrollTop = 240;

      await vi.advanceTimersByTimeAsync(1000);
      await vi.advanceTimersByTimeAsync(0);

      expect(scrollTo).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
      if (scrollDescriptor) {
        Object.defineProperty(HTMLElement.prototype, "scrollTo", scrollDescriptor);
      } else {
        delete (HTMLElement.prototype as Partial<HTMLElement>).scrollTo;
      }
    }
  });

  it("keeps long session summaries compact on the home screen", async () => {
    const longPrompt = "review this very long transcript section ".repeat(8).trim();
    const longSnapshot: SnapshotResponse = {
      ...snapshot,
      hosts: [
        {
          ...snapshot.hosts[0],
          sessions: [{ ...snapshot.hosts[0].sessions[0], last_prompt: longPrompt }],
        },
      ],
    };
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: async () => longSnapshot,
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

    const summary = document.querySelector<HTMLElement>(".session-row .summary");
    expect(summary?.textContent).toBe(`${longPrompt.slice(0, 116)}...`);
    expect(summary?.getAttribute("title")).toBe(longPrompt);
  });

  it("opens chats as standalone pages and scrolls to the latest transcript", async () => {
    const scrollDescriptor = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollTo");
    const scrollTo = vi.fn();
    Object.defineProperty(HTMLElement.prototype, "scrollTo", { value: scrollTo, configurable: true });
    const chatTimeline: TimelineResponse = {
      ...timeline,
      timeline: [
        { type: "event_msg", payload: { type: "user_message", message: "first prompt" } },
        { type: "event_msg", payload: { type: "agent_message", message: "latest answer" } },
      ],
    };
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: async () => snapshot,
      timeline: async () => chatTimeline,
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

    try {
      await app.start();
      expect(document.querySelector("#refresh")).not.toBeNull();

      document.querySelector<HTMLElement>("[data-session-key='local-codex-session']")?.click();
      await new Promise((resolve) => setTimeout(resolve, 0));
      await new Promise((resolve) => setTimeout(resolve, 0));

      expect(document.querySelector("#refresh")).toBeNull();
      expect(document.querySelector("#change-profile")).toBeNull();
      expect(document.querySelector(".counts")).toBeNull();
      expect(document.querySelector("[data-back]")).not.toBeNull();
      expect(document.body.textContent).toContain("latest answer");
      expect(scrollTo).toHaveBeenCalledWith({ top: expect.any(Number), behavior: "auto" });
    } finally {
      if (scrollDescriptor) {
        Object.defineProperty(HTMLElement.prototype, "scrollTo", scrollDescriptor);
      } else {
        delete (HTMLElement.prototype as Partial<HTMLElement>).scrollTo;
      }
    }
  });

  it("loads older transcript rows when the chat is scrolled to the top", async () => {
    const recentTimeline: TimelineResponse = {
      ...timeline,
      timeline: [{ type: "event_msg", payload: { type: "agent_message", message: "newer answer" } }],
      next_before: 7,
      has_more: true,
    };
    const olderTimeline: TimelineResponse = {
      ...timeline,
      timeline: [{ type: "event_msg", payload: { type: "user_message", message: "older prompt" } }],
      next_before: null,
      has_more: false,
    };
    const timelineRequest = vi.fn(async (_key: string, _limit?: number, before?: number | null) => (before === 7 ? olderTimeline : recentTimeline));
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: async () => snapshot,
      timeline: timelineRequest,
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

    const transcript = document.querySelector<HTMLElement>("[data-transcript]");
    expect(transcript?.textContent).toContain("Load earlier messages");
    transcript?.dispatchEvent(new Event("scroll"));
    await new Promise((resolve) => setTimeout(resolve, 0));
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(timelineRequest).toHaveBeenCalledWith("local-codex-session", 120, 7);
    const text = document.querySelector("[data-transcript]")?.textContent ?? "";
    expect(text.indexOf("older prompt")).toBeLessThan(text.indexOf("newer answer"));
    expect(document.querySelector("[data-load-older]")).toBeNull();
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
    expect(document.querySelector("[data-screen-action='enter']")).toBeNull();
    expect(document.querySelector<HTMLTextAreaElement>("[data-compose]")?.disabled).toBe(false);
  });

  it("dedupes repeated SSH transcript dialogue and hides screen capture when chat rows exist", async () => {
    const sshTimeline: TimelineResponse = {
      session: remoteScreenSnapshot.hosts[0].sessions[0],
      host: { id: "gpu", label: "GPU" },
      timeline: [
        { type: "event_msg", payload: { type: "user_message", message: "run training" } },
        { type: "event_msg", payload: { type: "user_message", message: "run training" } },
        { type: "event_msg", payload: { type: "agent_message", message: "training started" } },
        { type: "event_msg", payload: { type: "agent_message", message: "training started" } },
      ],
      error: null,
      next_before: null,
      has_more: false,
      terminal_capture: "screen capture repeats run training and training started",
      terminal_error: null,
    };
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: async () => remoteScreenSnapshot,
      timeline: async () => sshTimeline,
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
    document.querySelector<HTMLElement>("[data-session-key='remote-screen-session']")?.click();
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(document.querySelectorAll(".chat-message.user")).toHaveLength(1);
    expect(document.querySelectorAll(".chat-message.assistant")).toHaveLength(1);
    expect(document.querySelector("[data-transcript]")?.textContent).not.toContain("screen capture repeats");
    expect(document.querySelector(".terminal-capture")).toBeNull();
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

  it("renders structured transcript rows as chat bubbles instead of raw JSON", async () => {
    const structuredTimeline: TimelineResponse = {
      ...timeline,
      timeline: [
        { type: "event_msg", payload: { type: "user_message", message: "run the tests" } },
        { type: "event_msg", payload: { type: "agent_message", message: "all checks passed" } },
        {
          type: "assistant",
          message: {
            role: "assistant",
            content: [
              { type: "thinking", thinking: "checking recent failures" },
              { type: "text", text: "No failures remain." },
              { type: "tool_use", name: "Read", input: { file: "mobile/src/app.ts" } },
            ],
          },
        },
      ],
    };
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: async () => snapshot,
      timeline: async () => structuredTimeline,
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

    const roles = [...document.querySelectorAll(".chat-role")].map((row) => row.textContent);
    expect(roles).toEqual(["You", "Codex", "Claude"]);
    expect(document.querySelector(".chat-message.user")?.textContent).toContain("run the tests");
    expect(document.querySelector(".chat-message.assistant")?.textContent).toContain("all checks passed");
    expect(document.querySelector(".transcript")?.textContent).not.toContain("checking recent failures");
    expect(document.querySelector(".transcript")?.textContent).not.toContain("Read");
    expect(document.querySelector(".transcript")?.textContent).not.toContain("payload");
  });

  it("copies chat message text to the clipboard", async () => {
    const writeText = vi.fn(async () => undefined);
    const clipboardDescriptor = Object.getOwnPropertyDescriptor(navigator, "clipboard");
    const secureDescriptor = Object.getOwnPropertyDescriptor(window, "isSecureContext");
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    Object.defineProperty(window, "isSecureContext", { value: true, configurable: true });
    const structuredTimeline: TimelineResponse = {
      ...timeline,
      timeline: [{ type: "event_msg", payload: { type: "agent_message", message: "copy this answer" } }],
    };
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: async () => snapshot,
      timeline: async () => structuredTimeline,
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

    try {
      await app.start();
      document.querySelector<HTMLElement>("[data-session-key='local-codex-session']")?.click();
      await new Promise((resolve) => setTimeout(resolve, 0));
      document.querySelector<HTMLButtonElement>("[data-copy-message]")?.click();
      await Promise.resolve();
      await new Promise((resolve) => setTimeout(resolve, 0));

      expect(writeText).toHaveBeenCalledWith("copy this answer");
      expect(document.querySelector("[data-copy-message]")?.textContent).toBe("Copied");
    } finally {
      if (clipboardDescriptor) {
        Object.defineProperty(navigator, "clipboard", clipboardDescriptor);
      } else {
        Reflect.deleteProperty(navigator, "clipboard");
      }
      if (secureDescriptor) {
        Object.defineProperty(window, "isSecureContext", secureDescriptor);
      } else {
        Reflect.deleteProperty(window, "isSecureContext");
      }
    }
  });

  it("hides tool and system transcript events on mobile", async () => {
    const structuredTimeline: TimelineResponse = {
      ...timeline,
      timeline: [
        {
          type: "assistant",
          message: {
            role: "assistant",
            content: [
              { type: "thinking", thinking: "checking context" },
              { type: "tool_use", name: "Read", input: { file: "mobile/src/app.ts" } },
            ],
          },
        },
      ],
    };
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: async () => snapshot,
      timeline: async () => structuredTimeline,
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

    expect(document.querySelector("details.chat-message")).toBeNull();
    expect(document.querySelector("[data-transcript]")?.textContent).not.toContain("checking context");
    expect(document.querySelector("[data-transcript]")?.textContent).not.toContain("Read");
  });

  it("renders assistant markdown without allowing raw HTML", async () => {
    const markdownTimeline: TimelineResponse = {
      ...timeline,
      timeline: [
        {
          type: "event_msg",
          payload: {
            type: "agent_message",
            message: "# Plan\n\n- run `npm test`\n- ship **APK**\n\n<script>alert('x')</script>",
          },
        },
      ],
    };
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: async () => snapshot,
      timeline: async () => markdownTimeline,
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

    const bubble = document.querySelector(".chat-message.assistant .chat-bubble");
    expect(bubble?.querySelector("h1")?.textContent).toBe("Plan");
    expect([...bubble?.querySelectorAll("li") ?? []].map((row) => row.textContent)).toEqual(["run npm test", "ship APK"]);
    expect(bubble?.querySelector("code")?.textContent).toBe("npm test");
    expect(bubble?.querySelector("strong")?.textContent).toBe("APK");
    expect(bubble?.querySelector("script")).toBeNull();
    expect(bubble?.innerHTML).toContain("&lt;script&gt;");
  });

  it("renders markdown tables and links like the desktop transcript", async () => {
    const markdownTimeline: TimelineResponse = {
      ...timeline,
      timeline: [
        {
          type: "event_msg",
          payload: {
            type: "agent_message",
            message: [
              "| File | Result |",
              "| --- | --- |",
              "| [app.ts](/mobile/src/app.ts) | **OK** |",
              "| [Docs](https://example.com/docs) | ready |",
            ].join("\n"),
          },
        },
      ],
    };
    const apiFactory = vi.fn(() => ({
      ping: async () => ({ ok: true }),
      snapshot: async () => snapshot,
      timeline: async () => markdownTimeline,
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

    const table = document.querySelector(".chat-message.assistant table");
    const tableScroller = document.querySelector(".chat-message.assistant .markdown-table-scroll");
    expect(tableScroller?.contains(table)).toBe(true);
    expect([...table?.querySelectorAll("th") ?? []].map((row) => row.textContent)).toEqual(["File", "Result"]);
    expect(table?.querySelector("strong")?.textContent).toBe("OK");
    expect(table?.querySelector(".markdown-path")?.textContent).toBe("app.ts");
    expect(table?.querySelector(".markdown-path")?.getAttribute("title")).toBe("/mobile/src/app.ts");
    expect(table?.querySelector("a")?.getAttribute("href")).toBe("https://example.com/docs");
    expect(table?.querySelector("a")?.getAttribute("target")).toBe("_blank");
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
