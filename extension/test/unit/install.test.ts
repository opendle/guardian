import { describe, expect, it } from "vitest";
import { resolveInstallMode, STORE_CONFIG } from "../../src/background/install";

const DEV_CONFIG = { port: 47801, token: "abc", channel: "dev" };

describe("resolveInstallMode", () => {
  it("fails closed immediately for policy (admin) installs", () => {
    expect(resolveInstallMode("admin", null, false)).toEqual({ config: STORE_CONFIG, failClosed: true });
  });

  it("connects passively for manual store (normal) installs until a paired Mac app has connected", () => {
    expect(resolveInstallMode("normal", null, false)).toEqual({ config: STORE_CONFIG, failClosed: false });
    expect(resolveInstallMode("normal", null, true)).toEqual({ config: STORE_CONFIG, failClosed: true });
  });

  it("uses config.json for development installs and stays idle without it", () => {
    expect(resolveInstallMode("development", DEV_CONFIG, false)).toEqual({ config: DEV_CONFIG, failClosed: true });
    expect(resolveInstallMode("development", null, false)).toBeNull();
    expect(resolveInstallMode("development", null, true)).toBeNull();
  });

  it("stays idle for unknown install types", () => {
    expect(resolveInstallMode(undefined, DEV_CONFIG, true)).toBeNull();
    expect(resolveInstallMode("other", null, false)).toBeNull();
  });
});
