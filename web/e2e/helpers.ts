import { execFileSync } from "node:child_process"
import { randomUUID } from "node:crypto"
import { resolve } from "node:path"
import type { APIRequestContext, Page } from "@playwright/test"
import { BASE, DATA, PORT } from "../playwright.config"

/** Runs pc-admin against the e2e data dir. */
export function admin(...args: string[]): string {
  return execFileSync("uv", ["run", "--quiet", "pc-admin", ...args], {
    cwd: resolve("../server"),
    env: { ...process.env, DATA_DIR: DATA, PC_DEV: "1", PC_NO_DOTENV: "1", PUBLIC_URL: BASE },
    encoding: "utf8",
  })
}

export function inviteUrl(name: string): string {
  const m = admin("invite", "--name", name).match(/http\S+\/invite\/\S+/)
  if (!m) throw new Error("no invite link")
  return m[0].replace(/^https?:\/\/[^/]+/, BASE)
}

/** CDP virtual authenticator: passkeys without a real device. */
export async function virtualAuthenticator(page: Page) {
  const cdp = await page.context().newCDPSession(page)
  await cdp.send("WebAuthn.enable")
  await cdp.send("WebAuthn.addVirtualAuthenticator", {
    options: {
      protocol: "ctap2",
      transport: "internal",
      hasResidentKey: true,
      hasUserVerification: true,
      isUserVerified: true,
      automaticPresenceSimulation: true,
    },
  })
  return cdp
}

export async function kids(req: APIRequestContext) {
  return (await (await req.get("/api/kids")).json()) as { id: string; name: string }[]
}

/** Pairs a new device for the kid; returns a device API client. */
export async function pairDevice(req: APIRequestContext, kidId: string, name = "E2E Mac") {
  const p = await (await req.post(`/api/kids/${kidId}/devices`, { data: { name } })).json()
  const pair = await req.post("/api/device/v1/pair", {
    data: { code: p.code, platform: "macos", os_version: "26.1", client_version: "1.0.0" },
  })
  const { device_token, device_id } = await pair.json()
  const headers = { authorization: `Bearer ${device_token}` }
  return {
    id: device_id as string,
    post: (path: string, data: unknown) => req.post(`/api/device/v1${path}`, { data, headers }),
  }
}

export const uuid = () => randomUUID()
export { PORT }
