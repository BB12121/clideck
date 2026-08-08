import { describe, expect, it } from "vitest";
import { activityText, normalizeTimeline } from "./format";

describe("normalizeTimeline", () => {
  it("keeps conversation messages while hiding internal runtime context", () => {
    const messages = normalizeTimeline([
      { type: "user_message", message: { role: "user", content: "帮我检查运行状态" } },
      { type: "agent_message", message: { role: "assistant", content: "当前运行正常" } },
      { type: "agent_message", message: { role: "developer", content: "internal instruction" } },
      { type: "user_message", message: { role: "user", content: "<environment_context>secret</environment_context>" } },
      { type: "token_count", content: "9000" },
    ]);

    expect(messages.map((message) => message.text)).toEqual(["帮我检查运行状态", "当前运行正常"]);
    expect(messages.map((message) => message.kind)).toEqual(["user", "assistant"]);
  });

  it("deduplicates repeated user and assistant messages", () => {
    const messages = normalizeTimeline([
      { type: "user_message", message: { role: "user", content: "继续" } },
      { type: "user_message", message: { role: "user", content: "  继续  " } },
    ]);

    expect(messages).toHaveLength(1);
  });
});

describe("activityText", () => {
  it("does not expose internal app context as a session summary", () => {
    const session = {
      last_prompt: '<in-app-browser-context source="ambient-ui-state">hidden</in-app-browser-context>',
      last_response: "已完成控制台调整",
      last_event: null,
    };

    expect(activityText(session as Parameters<typeof activityText>[0])).toBe("已完成控制台调整");
  });
});
