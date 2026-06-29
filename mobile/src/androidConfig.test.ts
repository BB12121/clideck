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
    expect(isAllowedLanHttpHost("100.64.0.1")).toBe(true);
    expect(isAllowedLanHttpHost("example.com")).toBe(false);
  });

  it("allows Tailscale CGNAT addresses in the native background worker", () => {
    const worker = readFileSync(resolve(mobileRoot, "android/app/src/main/java/dev/clideck/mobile/CompletionMonitorWorker.java"), "utf8");

    expect(worker).toContain("octets[0] == 100");
    expect(worker).toContain("octets[1] >= 64");
    expect(worker).toContain("octets[1] <= 127");
  });

  it("allows selecting text inside chat bubbles", () => {
    const styles = readFileSync(resolve(mobileRoot, "src/styles.css"), "utf8");

    expect(styles).toContain(".chat-bubble");
    expect(styles).toContain("-webkit-user-select: text");
    expect(styles).toContain("user-select: text");
    expect(styles).toContain("-webkit-touch-callout: default");
  });
});
