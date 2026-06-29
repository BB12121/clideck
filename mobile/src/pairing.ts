import type { Profile, ProfileDraft } from "./types";

export function parsePairingUri(value: string): ProfileDraft {
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new Error("Not a CliDeck pairing QR code");
  }

  if (url.protocol !== "clideck:" || url.hostname !== "pair") {
    throw new Error("Not a CliDeck pairing QR code");
  }

  const host = requireParam(url, "host").trim();
  const token = requireParam(url, "token").trim();
  const portText = requireParam(url, "port");
  const port = Number.parseInt(portText, 10);

  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error("Port must be between 1 and 65535");
  }
  if (!token) {
    throw new Error("Token is required");
  }

  return {
    host,
    port,
    token,
    name: url.searchParams.get("name")?.trim() || undefined,
  };
}

export function isAllowedLanHttpHost(host: string): boolean {
  const value = host.trim().toLowerCase();
  if (!value) return false;
  if (value === "localhost" || value === "127.0.0.1" || value.endsWith(".local")) return true;
  if (isSingleLabelHostname(value)) return true;

  const octets = parseIpv4(value);
  if (!octets) return false;
  const [first, second] = octets;
  return (
    first === 10 ||
    (first === 100 && second >= 64 && second <= 127) ||
    (first === 172 && second >= 16 && second <= 31) ||
    (first === 192 && second === 168)
  );
}

export function normalizeProfile(input: ProfileDraft, now = Date.now()): Profile {
  const host = input.host.trim();
  const port = input.port;
  const token = input.token.trim();
  const name = input.name?.trim() || host;

  if (!host) throw new Error("Host is required");
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("Port must be between 1 and 65535");
  if (!token) throw new Error("Token is required");
  if (!isAllowedLanHttpHost(host)) throw new Error("Only private LAN HTTP hosts are allowed");

  return {
    id: `${host}:${port}`,
    host,
    port,
    token,
    name,
    createdAt: now,
    lastUsedAt: now,
  };
}

function requireParam(url: URL, key: string): string {
  const value = url.searchParams.get(key);
  if (!value) {
    const label = key.charAt(0).toUpperCase() + key.slice(1);
    throw new Error(`${label} is required`);
  }
  return value;
}

function parseIpv4(value: string): [number, number, number, number] | null {
  const parts = value.split(".");
  if (parts.length !== 4) return null;

  const octets = parts.map((part) => {
    if (!/^\d{1,3}$/.test(part)) return Number.NaN;
    return Number.parseInt(part, 10);
  });
  if (octets.some((octet) => !Number.isInteger(octet) || octet < 0 || octet > 255)) return null;
  return octets as [number, number, number, number];
}

function isSingleLabelHostname(value: string): boolean {
  return /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(value);
}
