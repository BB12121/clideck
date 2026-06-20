import { beforeEach, describe, expect, it, vi } from "vitest";
import { CliDeckApi } from "./api";
import type { Profile } from "./types";

const profile: Profile = {
  id: "192.168.1.20:7878",
  host: "192.168.1.20",
  port: 7878,
  token: "secret-token",
  name: "Desk",
  createdAt: 1,
  lastUsedAt: 1,
};

describe("CliDeckApi", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("sends bearer auth and JSON accept headers", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200 }));
    const api = new CliDeckApi(profile, fetchMock);

    await api.ping();

    expect(fetchMock).toHaveBeenCalledWith("http://192.168.1.20:7878/agent-console/api/mobile/ping", {
      headers: { Accept: "application/json", Authorization: "Bearer secret-token" },
    });
  });

  it("posts text payloads to selected session routes", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ sent: true }), { status: 200 }));
    const api = new CliDeckApi(profile, fetchMock);

    await api.sendText("session key", "screen-input", "hello");

    expect(fetchMock).toHaveBeenCalledWith("http://192.168.1.20:7878/agent-console/api/sessions/session%20key/screen-input", {
      method: "POST",
      headers: { Accept: "application/json", Authorization: "Bearer secret-token", "Content-Type": "application/json" },
      body: JSON.stringify({ text: "hello" }),
    });
  });

  it("throws helpful errors for auth failures", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ detail: "invalid mobile token" }), { status: 403 }));
    const api = new CliDeckApi(profile, fetchMock);

    await expect(api.ping()).rejects.toThrow("invalid mobile token");
  });

  it("rejects public HTTP targets before sending requests", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200 }));
    const publicProfile: Profile = { ...profile, id: "8.8.8.8:7878", host: "8.8.8.8" };

    expect(() => new CliDeckApi(publicProfile, fetchMock)).toThrow("Only private LAN HTTP hosts are allowed");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("rejects ambiguous bare hostnames before sending requests", () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200 }));
    const publicProfile: Profile = { ...profile, id: "corp-proxy:7878", host: "corp-proxy" };

    expect(() => new CliDeckApi(publicProfile, fetchMock)).toThrow("Only private LAN HTTP hosts are allowed");
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
