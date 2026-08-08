import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MessageBubble } from "./SessionPage";

describe("MessageBubble markdown", () => {
  it("renders GitHub-flavored Markdown tables as semantic tables", () => {
    render(
      <MessageBubble
        message={{
          id: "table-message",
          kind: "assistant",
          label: "Agent",
          text: "| Item | Value |\n| --- | --- |\n| Status | Running |",
        }}
        copied={false}
        onCopy={() => undefined}
      />,
    );

    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Item" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "可横向滚动的表格" })).toHaveAttribute("tabindex", "0");
  });
});
