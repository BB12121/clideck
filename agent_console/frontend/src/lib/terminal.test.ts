import { describe, expect, it } from "vitest";
import { extractScreenApprovalSummary, extractTimelineApprovalSummary, renderTerminalCapture } from "./terminal";

describe("renderTerminalCapture", () => {
  it("replays ANSI cursor positioning into a readable terminal frame", () => {
    const capture = [
      "\u001b[2J",
      "\u001b[HHeader",
      "\u001b[3;5H状态：运行中",
      "\u001b[5;1HReady",
    ].join("");

    expect(renderTerminalCapture(capture)).toBe("Header\n\n    状态：运行中\n\nReady");
  });

  it("removes OSC titles and terminal control sequences", () => {
    const capture = "\u001b]0;secret title\u0007\u001b[HPrompt\u001b[31m red\u001b[0m";
    const rendered = renderTerminalCapture(capture);

    expect(rendered).toBe("Prompt red");
    expect(rendered).not.toMatch(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/);
  });
});

describe("extractScreenApprovalSummary", () => {
  const activePrompt = [
    'csv="/tmp/metrics.csv"',
    'if [ -f "$csv" ]; then',
    '  tail -3 "$csv"',
    "fi",
    "",
    "M17 progress check",
    "",
    "Contains simple_expansion",
    "",
    "Do you want to proceed?",
    "1. Yes",
    "2. No",
    "Esc to cancel · Tab to amend",
  ].join("\n");

  it("extracts the concrete command and notes from the active approval footer", () => {
    expect(extractScreenApprovalSummary(activePrompt)).toEqual({
      prompt: "Do you want to proceed?",
      content: 'csv="/tmp/metrics.csv"\nif [ -f "$csv" ]; then\n  tail -3 "$csv"\nfi',
      notes: ["M17 progress check", "Contains simple_expansion"],
      truncated: false,
    });
  });

  it("retires the approval when a new response appears below the old options", () => {
    expect(extractScreenApprovalSummary(`${activePrompt}\nCommand started\nWorking on it`)).toBeNull();
  });
});

describe("extractTimelineApprovalSummary", () => {
  it("extracts a pending escalated command when an attached Screen has no readable frame", () => {
    const timeline = [
      {
        timestamp: "2026-07-27T13:09:54.597Z",
        type: "response_item",
        payload: {
          type: "custom_tool_call",
          call_id: "call_BWlPMiZd4GDeorCzPP0qDhHm",
          name: "exec",
          input: 'const r = await tools.exec_command({cmd:"printf \'%s\\\\n\' \'approval workflow test\' > /var/tmp/codex-approval-test-2.txt",workdir:"/home/bihaotian",sandbox_permissions:"require_escalated",justification:"是否允许我在 /var/tmp 创建一个小型测试文件？"});',
        },
      },
    ];

    expect(extractTimelineApprovalSummary(timeline)).toEqual({
      prompt: "需要额外权限",
      content: "printf '%s\\n' 'approval workflow test' > /var/tmp/codex-approval-test-2.txt",
      notes: ["说明：是否允许我在 /var/tmp 创建一个小型测试文件？", "工作目录：/home/bihaotian"],
      truncated: false,
    });
  });
});
