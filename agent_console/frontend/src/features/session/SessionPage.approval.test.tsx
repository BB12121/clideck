import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { SessionApprovalGate } from "./SessionPage";

const baseProps = {
  terminalFrame: "Would you like to run this command?\n1. Yes, proceed",
  resolving: "",
  screenAction: "",
  onResolve: vi.fn(),
  onScreenAction: vi.fn(),
};

describe("SessionApprovalGate", () => {
  it("places remote Screen approval directly in the conversation flow", async () => {
    const user = userEvent.setup();
    const onScreenAction = vi.fn();
    render(
      <SessionApprovalGate
        {...baseProps}
        approvals={[]}
        screenSession="4140982.codex"
        confirmedPermission
        onScreenAction={onScreenAction}
      />,
    );

    expect(screen.getByRole("heading", { name: "Agent 已暂停，等待你的决定" })).toBeInTheDocument();
    expect(screen.getByText("已在当前 Screen 中确认权限请求，Agent 正停在选择步骤。")).toBeInTheDocument();
    expect(screen.getByText("screen 4140982.codex")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "允许并继续" }));

    expect(onScreenAction).toHaveBeenCalledWith("accept");
  });

  it("shows structured Codex approvals with their concrete operation", async () => {
    const user = userEvent.setup();
    const onResolve = vi.fn();
    render(
      <SessionApprovalGate
        {...baseProps}
        approvals={[{ id: "approval-1", title: "Command approval", detail: "npm test" }]}
        screenSession={null}
        confirmedPermission={false}
        onResolve={onResolve}
      />,
    );

    expect(screen.getByText("Command approval")).toBeInTheDocument();
    expect(screen.getByText("npm test")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "本次会话允许" }));

    expect(onResolve).toHaveBeenCalledWith("approval-1", "acceptForSession");
  });

  it("shows transcript approval details when an attached Screen frame is unavailable", () => {
    render(
      <SessionApprovalGate
        {...baseProps}
        terminalFrame=""
        approvalSummary={{
          prompt: "需要额外权限",
          content: "printf 'approval workflow test' > /var/tmp/codex-approval-test-2.txt",
          notes: ["说明：用于验证权限审批流程", "工作目录：/home/bihaotian"],
          truncated: false,
        }}
        approvals={[]}
        screenSession="4140982.codex"
        confirmedPermission
      />,
    );

    expect(screen.getByText("申请内容")).toBeInTheDocument();
    expect(screen.getByText("需要额外权限")).toBeInTheDocument();
    expect(screen.getByText("说明：用于验证权限审批流程")).toBeInTheDocument();
    expect(screen.getByText("printf 'approval workflow test' > /var/tmp/codex-approval-test-2.txt")).toBeInTheDocument();
  });

  it("does not offer approval shortcuts when the current Screen has no approval prompt", () => {
    render(
      <SessionApprovalGate
        {...baseProps}
        approvals={[]}
        screenSession="4140982.codex"
        confirmedPermission={false}
      />,
    );

    expect(screen.getByRole("heading", { name: "记录与当前 Screen 状态不一致" })).toBeInTheDocument();
    expect(screen.getByText(/审批按钮已暂停/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "允许并继续" })).not.toBeInTheDocument();
    expect(screen.getByText("手动按键")).toBeInTheDocument();
  });

  it("stays out of the conversation when nothing needs approval", () => {
    const { container } = render(
      <SessionApprovalGate
        {...baseProps}
        approvals={[]}
        screenSession={null}
        confirmedPermission={false}
      />,
    );

    expect(container).toBeEmptyDOMElement();
  });
});
