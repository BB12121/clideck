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
    vi.useRealTimers();
  });

  it("sends bearer auth and JSON accept headers", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200 }));
    const api = new CliDeckApi(profile, fetchMock);

    await api.ping();

    expect(fetchMock).toHaveBeenCalledWith("http://192.168.1.20:7878/agent-console/api/mobile/ping", {
      headers: { Accept: "application/json", Authorization: "Bearer secret-token" },
      signal: expect.any(AbortSignal),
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
      signal: expect.any(AbortSignal),
    });
  });

  it("requests older timeline pages with a before cursor", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ timeline: [] }), { status: 200 }));
    const api = new CliDeckApi(profile, fetchMock);

    await api.timeline("session key", 120, 42);

    expect(fetchMock).toHaveBeenCalledWith("http://192.168.1.20:7878/agent-console/api/sessions/session%20key/timeline?limit=120&before=42", {
      headers: { Accept: "application/json", Authorization: "Bearer secret-token" },
      signal: expect.any(AbortSignal),
    });
  });

  it("throws helpful errors for auth failures", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ detail: "invalid mobile token" }), { status: 403 }));
    const api = new CliDeckApi(profile, fetchMock);

    await expect(api.ping()).rejects.toThrow("invalid mobile token");
  });

  it("calls the default browser fetch with the global receiver", async () => {
    const fetchMock = vi.fn(function (this: unknown) {
      if (this !== globalThis) throw new TypeError("Illegal invocation");
      return Promise.resolve(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    }) as unknown as typeof fetch;
    vi.stubGlobal("fetch", fetchMock);
    const api = new CliDeckApi(profile);

    await api.ping();

    expect(fetchMock).toHaveBeenCalledWith("http://192.168.1.20:7878/agent-console/api/mobile/ping", {
      headers: { Accept: "application/json", Authorization: "Bearer secret-token" },
      signal: expect.any(AbortSignal),
    });
  });

  it("times out stalled LAN requests", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(
      (_input: RequestInfo | URL, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
        }),
    ) as unknown as typeof fetch;
    const api = new CliDeckApi(profile, fetchMock, 25);

    const request = api.ping();
    const assertion = expect(request).rejects.toThrow("CliDeck request timed out");
    await vi.advanceTimersByTimeAsync(25);

    await assertion;
  });

  it("rejects public HTTP targets before sending requests", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200 }));
    const publicProfile: Profile = { ...profile, id: "8.8.8.8:7878", host: "8.8.8.8" };

    expect(() => new CliDeckApi(publicProfile, fetchMock)).toThrow("Only private LAN HTTP hosts are allowed");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("rejects public DNS names before sending requests", () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200 }));
    const publicProfile: Profile = { ...profile, id: "example.com:7878", host: "example.com" };

    expect(() => new CliDeckApi(publicProfile, fetchMock)).toThrow("Only private LAN HTTP hosts are allowed");
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
