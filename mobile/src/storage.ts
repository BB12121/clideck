import { Capacitor } from "@capacitor/core";
import { Preferences } from "@capacitor/preferences";
import { isAllowedLanHttpHost } from "./pairing";
import type { Profile, SnapshotResponse } from "./types";

const PROFILES_KEY = "clideck.profiles";
const ACTIVE_PROFILE_KEY = "clideck.activeProfileId";
const BACKGROUND_KNOWN_STATUSES_KEY = "clideck.backgroundKnownStatuses";
const BACKGROUND_NOTIFIED_KEYS = "clideck.backgroundNotifiedCompleted";

export async function loadProfiles(): Promise<Profile[]> {
  const value = await readValue(PROFILES_KEY);
  if (!value) return [];
  let parsed: unknown;
  try {
    parsed = JSON.parse(value) as unknown;
  } catch {
    return [];
  }
  return Array.isArray(parsed) ? parsed.filter(isProfile) : [];
}

export async function saveProfiles(profiles: Profile[]): Promise<void> {
  await writeValue(PROFILES_KEY, JSON.stringify(profiles));
}

export async function loadActiveProfileId(): Promise<string | null> {
  return readValue(ACTIVE_PROFILE_KEY);
}

export async function saveActiveProfileId(id: string | null): Promise<void> {
  if (id) {
    await writeValue(ACTIVE_PROFILE_KEY, id);
    return;
  }
  await removeValue(ACTIVE_PROFILE_KEY);
}

export async function saveBackgroundKnownStatuses(snapshot: SnapshotResponse): Promise<void> {
  const statuses: Record<string, string> = {};
  const activeKeys = new Set<string>();
  for (const host of snapshot.hosts) {
    for (const session of host.sessions) {
      statuses[session.key] = session.status || "";
      activeKeys.add(session.key);
    }
  }
  const notified = await readJsonObject(BACKGROUND_NOTIFIED_KEYS);
  for (const key of Object.keys(notified)) {
    if (!activeKeys.has(key) || statuses[key] !== "completed") {
      delete notified[key];
    }
  }
  await writeValue(BACKGROUND_KNOWN_STATUSES_KEY, JSON.stringify(statuses));
  await writeValue(BACKGROUND_NOTIFIED_KEYS, JSON.stringify(notified));
}

async function readValue(key: string): Promise<string | null> {
  if (hasCapacitorPreferences()) {
    const row = await Preferences.get({ key });
    return row.value;
  }
  return localStorage.getItem(key);
}

async function writeValue(key: string, value: string): Promise<void> {
  if (hasCapacitorPreferences()) {
    await Preferences.set({ key, value });
    return;
  }
  localStorage.setItem(key, value);
}

async function removeValue(key: string): Promise<void> {
  if (hasCapacitorPreferences()) {
    await Preferences.remove({ key });
    return;
  }
  localStorage.removeItem(key);
}

async function readJsonObject(key: string): Promise<Record<string, unknown>> {
  const value = await readValue(key);
  if (!value) return {};
  try {
    const parsed = JSON.parse(value) as unknown;
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? (parsed as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

function hasCapacitorPreferences(): boolean {
  return Capacitor.isNativePlatform();
}

function isProfile(value: unknown): value is Profile {
  if (!value || typeof value !== "object") return false;
  const row = value as Record<string, unknown>;
  return (
    typeof row.id === "string" &&
    row.id.trim().length > 0 &&
    typeof row.name === "string" &&
    row.name.trim().length > 0 &&
    typeof row.host === "string" &&
    isAllowedLanHttpHost(row.host) &&
    typeof row.port === "number" &&
    Number.isInteger(row.port) &&
    row.port >= 1 &&
    row.port <= 65535 &&
    typeof row.token === "string" &&
    row.token.trim().length > 0 &&
    typeof row.createdAt === "number" &&
    Number.isFinite(row.createdAt) &&
    typeof row.lastUsedAt === "number" &&
    Number.isFinite(row.lastUsedAt)
  );
}
