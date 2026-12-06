export interface ChromeManifestLike {
  key?: string;
  minimum_chrome_version?: string;
  permissions?: string[];
  background?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface SafariManifestLike extends Record<string, unknown> {
  permissions: string[];
  background: {
    scripts: string[];
    persistent: boolean;
  };
}

export function buildSafariManifest(chromeManifest: ChromeManifestLike): SafariManifestLike;
