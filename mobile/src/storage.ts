import { Capacitor } from "@capacitor/core";
import { Preferences } from "@capacitor/preferences";
import type { Profile } from "./types";

const PROFILES_KEY = "clideck.profiles";
const ACTIVE_PROFILE_KEY = "clideck.activeProfileId";

export async function loadProfiles(): Promise<Profile[]> {
  const value = await readValue(PROFILES_KEY);
  if (!value) return [];
  const parsed = JSON.parse(value) as unknown;
  return Array.isArray(parsed) ? (parsed as Profile[]) : [];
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

function hasCapacitorPreferences(): boolean {
  return Capacitor.isNativePlatform();
}
