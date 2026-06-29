import { describe, expect, it } from "vitest";
import { chooseSendRoute, sortSessions } from "./sessionActions";
import type { HostSession, HostSnapshot } from "./types";

const baseSession: HostSession = {
  key: "s1",
  host_id: "local",
  platform: "codex",
  source: "codex",
  status: "running",
  confidence: "high",
};

describe("session action selection", () => {
  it("chooses local Codex app-server prompt route first", () => {
    expect(chooseSendRoute({ ...baseSession, session_id: "abc" })).toBe("local-codex-prompt");
  });

  it("chooses local tmux route for local tmux panes", () => {
    expect(chooseSendRoute({ ...baseSession, platform: "claude", session_id: null, tmux_pane: "%1" })).toBe("local-input");
  });

  it("chooses screen route for remote screen sessions", () => {
    expect(chooseSendRoute({ ...baseSession, host_id: "gpu", platform: "codex", session_id: "abc", screen_session: "codex-a" })).toBe(
      "screen-input",
    );
  });

  it("returns null when the session cannot accept input", () => {
    expect(chooseSendRoute({ ...baseSession, platform: "claude", session_id: null })).toBeNull();
  });

  it("sorts waiting sessions before running and idle sessions", () => {
    const host: HostSnapshot = {
      host_id: "local",
      host_label: "Local",
      collected_at_ms: 1,
      errors: [],
      sessions: [
        { ...baseSession, key: "idle", status: "idle", transcript_mtime_ms: 10 },
        { ...baseSession, key: "waiting", status: "waiting", transcript_mtime_ms: 5 },
        { ...baseSession, key: "running", status: "running", transcript_mtime_ms: 20 },
      ],
    };

    expect(sortSessions([host]).map((row) => row.session.key)).toEqual(["waiting", "running", "idle"]);
  });
});
