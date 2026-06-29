import { describe, expect, it } from "vitest";
import { isAllowedLanHttpHost, normalizeProfile, parsePairingUri } from "./pairing";

describe("pairing utilities", () => {
  it("parses CliDeck QR pairing URIs", () => {
    const draft = parsePairingUri("clideck://pair?host=192.168.1.20&port=7878&token=secret-token&name=Desk+PC");

    expect(draft).toEqual({ host: "192.168.1.20", port: 7878, token: "secret-token", name: "Desk PC" });
  });

  it("rejects non-CliDeck pairing URIs", () => {
    expect(() => parsePairingUri("https://example.com/pair?token=secret")).toThrow("Not a CliDeck pairing QR code");
  });

  it("rejects missing token and invalid port", () => {
    expect(() => parsePairingUri("clideck://pair?host=192.168.1.20&port=0&token=secret")).toThrow("Port must be between 1 and 65535");
    expect(() => parsePairingUri("clideck://pair?host=192.168.1.20&port=7878")).toThrow("Token is required");
  });

  it("allows private LAN HTTP hosts and rejects public HTTP hosts", () => {
    expect(isAllowedLanHttpHost("192.168.1.20")).toBe(true);
    expect(isAllowedLanHttpHost("10.2.3.4")).toBe(true);
    expect(isAllowedLanHttpHost("172.16.0.2")).toBe(true);
    expect(isAllowedLanHttpHost("100.64.0.1")).toBe(true);
    expect(isAllowedLanHttpHost("100.127.255.254")).toBe(true);
    expect(isAllowedLanHttpHost("localhost")).toBe(true);
    expect(isAllowedLanHttpHost("my-pc")).toBe(true);
    expect(isAllowedLanHttpHost("agent-console")).toBe(true);
    expect(isAllowedLanHttpHost("nas")).toBe(true);
    expect(isAllowedLanHttpHost("workstation7")).toBe(true);
    expect(isAllowedLanHttpHost("office-pc.local")).toBe(true);
    expect(isAllowedLanHttpHost("100.128.0.1")).toBe(false);
    expect(isAllowedLanHttpHost("8.8.8.8")).toBe(false);
    expect(isAllowedLanHttpHost("example.com")).toBe(false);
  });

  it("normalizes profile ids and timestamps", () => {
    const profile = normalizeProfile({ host: "192.168.1.20", port: 7878, token: "secret-token", name: "Desk" }, 1234);

    expect(profile.id).toBe("192.168.1.20:7878");
    expect(profile.createdAt).toBe(1234);
    expect(profile.lastUsedAt).toBe(1234);
  });
});
