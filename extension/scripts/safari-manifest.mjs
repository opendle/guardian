// Transforms public/manifest.json for the Safari MV3 target (iPadOS 17+).

export function buildSafariManifest(chromeManifest) {
  const manifest = structuredClone(chromeManifest);
  delete manifest.key;
  delete manifest.minimum_chrome_version;
  manifest.description = "Applies family screen-time rules in Safari, connected to Guardian.";
  const permissions = Array.isArray(manifest.permissions) ? [...manifest.permissions] : [];
  if (!permissions.includes("nativeMessaging")) permissions.push("nativeMessaging");
  manifest.permissions = permissions;
  manifest.background = { scripts: ["background.js"], persistent: false };
  return manifest;
}
