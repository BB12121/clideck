import { describe, expect, it } from "vitest";
import type { ChatMessage } from "../../lib/types";
import {
  availableScreenSessions,
  canResumeRemoteSession,
  mergeLatestTimeline,
  prependOlderTimeline,
  reconcilePendingMessages,
  screenSessionLabel,
  screenSessionValue,
} from "./session";

describe("remote Codex resume", () => {
  const remoteSession = {
    key: "gpu-a-codex-session",
    host_id: "gpu-a",
    platform: "codex",
    source: "codex_sessions",
    status: "waiting",
    confidence: "high",
    session_id: "019fa25b-8de0-7fb0-89ee-e5eb30864bee",
  };

  it("offers an exact resume when a remote Codex session has no Screen", () => {
    expect(canResumeRemoteSession(remoteSession)).toBe(true);
  });

  it("does not offer another Screen when the session is already attached", () => {
    expect(canResumeRemoteSession({ ...remoteSession, screen_session: "4140982.codex" })).toBe(false);
  });

  it("hides Screens already owned by another Codex session", () => {
    const screens = [
      { screen_session: "4140982.codex" },
      { screen_session: "4142000.orphan" },
    ];
    const sessions = [
      remoteSession,
      { ...remoteSession, key: "other", session_id: "other", screen_session: "4140982.codex" },
    ];

    expect(availableScreenSessions(screens, sessions, remoteSession.key)).toEqual([
      { screen_session: "4142000.orphan" },
    ]);
  });
});

describe("screen session options", () => {
  const screen = {
    screen_session: "658429.pdn",
    name: "pdn",
    state: "detached",
    cwd: "/volumes/home/chenjunyi/Timing-aware-PDNopt",
  };

  it("uses the complete screen id required by the assignment API", () => {
    expect(screenSessionValue(screen)).toBe("658429.pdn");
  });

  it("keeps duplicate names distinguishable", () => {
    expect(screenSessionLabel(screen)).toContain("pdn");
    expect(screenSessionLabel(screen)).toContain("658429.pdn");
  });
});

describe("timeline pagination", () => {
  const row = (id: number) => ({ id, payload: { message: String(id) } });

  it("prepends an older page without duplicating the boundary", () => {
    expect(prependOlderTimeline([row(2), row(3)], [row(1), row(2)])).toEqual([row(1), row(2), row(3)]);
  });

  it("merges live refreshes without discarding loaded history", () => {
    expect(mergeLatestTimeline([row(1), row(2)], [row(2), row(3)])).toEqual([row(1), row(2), row(3)]);
  });
});

describe("pending turn reconciliation", () => {
  const pending: ChatMessage[] = [
    { id: "user", kind: "user", label: "你", text: "继续", pendingUser: true },
    { id: "agent", kind: "assistant", label: "Agent", text: "正在处理…", pendingThinking: true, userText: "继续" },
  ];

  it("keeps thinking visible until a response follows the user message", () => {
    const transcript: ChatMessage[] = [{ id: "real-user", kind: "user", label: "你", text: "继续" }];

    expect(reconcilePendingMessages(pending, transcript)).toEqual([pending[1]]);
  });

  it("clears the pending turn after a response arrives", () => {
    const transcript: ChatMessage[] = [
      { id: "real-user", kind: "user", label: "你", text: "继续" },
      { id: "real-agent", kind: "assistant", label: "Agent", text: "已继续" },
    ];

    expect(reconcilePendingMessages(pending, transcript)).toEqual([]);
  });
});
