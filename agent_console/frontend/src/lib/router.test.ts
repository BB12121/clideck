import { afterEach, describe, expect, it } from "vitest";
import { currentRoute, toAppUrl } from "./router";

describe("console router", () => {
  afterEach(() => {
    window.__CLIDECK_BASE__ = "";
    window.history.replaceState({}, "", "/");
  });

  it.each([
    ["/", { name: "console" }],
    ["/infrastructure", { name: "infrastructure" }],
    ["/sessions/host%3Asession", { name: "session", key: "host:session" }],
    ["/research", { name: "research" }],
    ["/research/project%20one", { name: "research", projectId: "project one" }],
    ["/idea-scout", { name: "idea-scout" }],
    ["/idea-scout/library%20one", { name: "idea-scout", libraryId: "library one" }],
    ["/video-notes", { name: "video-notes" }],
  ])("recognizes %s", (path, expected) => {
    window.history.replaceState({}, "", path as string);
    expect(currentRoute()).toEqual(expected);
  });

  it("keeps navigation under the mounted application base", () => {
    window.__CLIDECK_BASE__ = "/agent-console";
    window.history.replaceState({}, "", "/agent-console/");
    expect(currentRoute()).toEqual({ name: "console" });
    expect(toAppUrl("/research")).toBe("/agent-console/research");
    expect(toAppUrl("/video-notes")).toBe("/agent-console/video-notes");
  });
});
