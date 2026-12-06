import type { Device } from "../api/types"
import { clock, since } from "../lib/format"

export type Tone = "ok" | "warn" | "bad" | "idle"

export function isIPad(d: Pick<Device, "platform">): boolean {
  return d.platform === "ipados"
}

export function isMac(d: Pick<Device, "platform">): boolean {
  return d.platform === "macos"
}

export function platformOsLabel(d: Pick<Device, "platform">): string {
  return isIPad(d) ? "iPadOS" : "macOS"
}

export function platformExtensionLabel(d: Pick<Device, "platform">): string {
  return isIPad(d) ? "Safari extension" : "Chrome extension"
}

export const STATUS_LABEL: Record<Device["status"], string> = {
  pairing: "Waiting to pair",
  online: "Online",
  asleep: "Asleep",
  off: "Off",
  stopped: "App stopped",
  silent: "Silent",
  unpaired: "Unpaired",
  revoked: "Removed",
}

const STATUS_TONE: Record<Device["status"], Tone> = {
  pairing: "warn",
  online: "ok",
  asleep: "idle",
  off: "idle",
  stopped: "bad",
  silent: "bad",
  unpaired: "bad",
  revoked: "idle",
}

/** One device: the worst of app status and browser extension. */
export function deviceState(d: Device): { tone: Tone; label: string } {
  const tone = STATUS_TONE[d.status]
  if (d.status === "online" && d.extension.status === "missing")
    return { tone: "bad", label: "Extension missing" }
  if (d.status === "online" && d.unlocked_until && new Date(d.unlocked_until).getTime() > Date.now())
    return { tone: "warn", label: `Unlocked until ${clock(d.unlocked_until)}` }
  if (d.status === "online" && d.screen === "locked") return { tone: "idle", label: "Locked" }
  const label = STATUS_LABEL[d.status]
  if (d.status_since && (d.status === "asleep" || d.status === "off" || d.status === "silent"))
    return { tone, label: `${label} ${since(d.status_since)}` }
  return { tone, label }
}

const ORDER: Tone[] = ["bad", "warn", "ok", "idle"]

/** Kid-level summary: the most urgent device state. */
export function protection(devices: Device[]): { tone: Tone; label: string } {
  if (!devices.length) return { tone: "warn", label: "No device" }
  const states = devices.map((d) => deviceState({ ...d, status_since: null }))
  states.sort((a, b) => ORDER.indexOf(a.tone) - ORDER.indexOf(b.tone))
  return states[0]!
}
