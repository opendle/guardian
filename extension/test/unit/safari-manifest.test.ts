import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { buildSafariManifest, type ChromeManifestLike } from "../../scripts/safari-manifest.mjs";

const MANIFEST_PATH = join(import.meta.dirname, "../../public/manifest.json");

describe("buildSafariManifest", () => {
  it("transforms public/manifest.json for Safari MV3 without mutating the input", () => {
    const chromeManifest = JSON.parse(readFileSync(MANIFEST_PATH, "utf8")) as ChromeManifestLike;
    const snapshot = structuredClone(chromeManifest);

    const safari = buildSafariManifest(chromeManifest);

    expect(chromeManifest).toEqual(snapshot);
    expect(safari.manifest_version).toBe(3);
    expect(safari.version).toBe("1.0.0");
    expect(safari.key).toBeUndefined();
    expect(safari.minimum_chrome_version).toBeUndefined();
    expect(safari.description).toBe("Applies family screen-time rules in Safari, connected to Guardian.");
    expect(safari.background).toEqual({ scripts: ["background.js"], persistent: false });
    expect(safari.permissions).toEqual(["tabs", "storage", "alarms", "scripting", "nativeMessaging"]);
    expect(safari.host_permissions).toEqual(chromeManifest.host_permissions);
    expect(safari.content_scripts).toEqual(chromeManifest.content_scripts);
    expect(safari.web_accessible_resources).toEqual(chromeManifest.web_accessible_resources);
    expect(safari.icons).toEqual(chromeManifest.icons);
  });

  it("does not duplicate nativeMessaging if already present", () => {
    const safari = buildSafariManifest({
      manifest_version: 3,
      permissions: ["tabs", "nativeMessaging"],
      background: { service_worker: "background.js", type: "module" },
    });

    expect(safari.permissions).toEqual(["tabs", "nativeMessaging"]);
  });
});
