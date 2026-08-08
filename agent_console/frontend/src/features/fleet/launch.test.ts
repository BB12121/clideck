import { describe, expect, it } from "vitest";
import type { HostConfig, HostSnapshot } from "../../lib/types";
import { inferRemoteCwd, remotePathSuggestions } from "./launch";

const host = {
  host_id: "10.161.90.114",
  host_label: "GPU A",
  sessions: [
    { cwd: "/volumes/home/chenjunyi/Timing-aware-PDNopt", project_name: "Timing-aware-PDNopt" },
    { cwd: "/volumes/home/chenjunyi/guo_project", project_name: "guo_project" },
  ],
  screen_sessions: [
    { screen_session: "658429.pdn", cwd: "/volumes/home/chenjunyi/Timing-aware-PDNopt" },
  ],
} as HostSnapshot;

describe("remote launch paths", () => {
  it("infers the configured root before recent activity", () => {
    const config = { root: "/workspace/default", ssh: "chenjunyi@10.161.90.114" } as HostConfig;

    expect(inferRemoteCwd(host, config)).toBe("/workspace/default");
  });

  it("falls back to the most recent session cwd", () => {
    const config = { root: "", ssh: "chenjunyi@10.161.90.114" } as HostConfig;

    expect(inferRemoteCwd(host, config)).toBe("/volumes/home/chenjunyi/Timing-aware-PDNopt");
  });

  it("keeps the classic cwd suggestions without duplicates", () => {
    const config = { root: "", ssh: "chenjunyi@10.161.90.114" } as HostConfig;
    const suggestions = remotePathSuggestions(host, config);

    expect(suggestions).toContain("/home/chenjunyi");
    expect(suggestions).toContain("/volumes/home/chenjunyi/Timing-aware-PDNopt");
    expect(suggestions).toContain("/volumes/home/chenjunyi");
    expect(new Set(suggestions).size).toBe(suggestions.length);
  });
});
