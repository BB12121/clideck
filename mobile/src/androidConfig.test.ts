import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { isAllowedLanHttpHost } from "./pairing";

const mobileRoot = resolve(__dirname, "..");

describe("Android config", () => {
  it("uses CliDeck package id and dist webDir", () => {
    const config = readFileSync(resolve(mobileRoot, "capacitor.config.ts"), "utf8");

    expect(config).toContain('appId: "dev.clideck.mobile"');
    expect(config).toContain('appName: "CliDeck"');
    expect(config).toContain('webDir: "dist"');
  });

  it("declares camera and network security config", () => {
    const manifest = readFileSync(resolve(mobileRoot, "android/app/src/main/AndroidManifest.xml"), "utf8");

    expect(manifest).toContain("android.permission.INTERNET");
    expect(manifest).toContain("android.permission.ACCESS_NETWORK_STATE");
    expect(manifest).toContain("android.permission.CAMERA");
    expect(manifest).toContain('android:networkSecurityConfig="@xml/network_security_config"');
    expect(manifest).toContain('android:usesCleartextTraffic="true"');
  });

  it("keeps public HTTP blocking in the TypeScript validator", () => {
    expect(isAllowedLanHttpHost("192.168.1.20")).toBe(true);
    expect(isAllowedLanHttpHost("example.com")).toBe(false);
  });
});
