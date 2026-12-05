import type { AppConfig } from "./connection";

export const STORE_CONFIG: AppConfig = { port: 47800, token: "", channel: "prod" };

export interface InstallMode {
  config: AppConfig;
  /** True when the offline lockout arms if the Mac app is away. */
  failClosed: boolean;
}

/**
 * Resolves how this extension install connects to the Mac app:
 * - `admin` (Chrome policy): connect to the prod port and fail closed at once.
 * - `normal` (Chrome Web Store without policy): connect to the prod port, stay passive until a paired Mac app connects.
 * - `development` (unpacked): connect only when `config.json` exists, and fail closed at once.
 */
export function resolveInstallMode(
  installType: string | undefined,
  devConfig: AppConfig | null,
  everPaired: boolean,
): InstallMode | null {
  if (installType === "admin") return { config: STORE_CONFIG, failClosed: true };
  if (installType === "normal") return { config: STORE_CONFIG, failClosed: everPaired };
  if (installType === "development" && devConfig) return { config: devConfig, failClosed: true };
  return null;
}
