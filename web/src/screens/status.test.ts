import { beforeAll, describe, expect, it, vi } from "vitest"
import type { Device } from "../api/types"
import { setZone } from "../lib/format"
import { deviceState, isIPad, isMac, platformExtensionLabel, platformOsLabel, protection } from "./status"

const dev = (p: Partial<Device>): Device =>
  ({
    id: "d",
    kid_id: "k",
    name: "Mac",
    platform: "macos",
    status: "online",
    status_since: null,
    extension: { status: "ok", version: null },
    open_alerts: [],
    ...p,
  }) as Device

describe("device state", () => {
  beforeAll(() => {
    setZone("UTC")
    vi.setSystemTime(new Date("2026-12-03T12:00:00Z"))
  })
  it("shows since when asleep", () => {
    const d = dev({ status: "asleep", status_since: "2026-12-02T20:00:00Z" })
    expect(deviceState(d).label).toBe("Asleep since yesterday 20:00")
    expect(protection([d]).label).toBe("Asleep")
  })
  it("shows an unlocked device until the unlock ends", () => {
    expect(deviceState(dev({ unlocked_until: "2026-12-03T12:30:00Z" }))).toEqual({
      tone: "warn",
      label: "Unlocked until 12:30",
    })
    expect(deviceState(dev({ unlocked_until: "2026-12-03T11:30:00Z" })).label).toBe("Online")
  })
  it("handles iPadOS states and extension status", () => {
    const onlineUnknown = dev({
      name: "iPad",
      platform: "ipados",
      status: "online",
      extension: { status: "unknown", version: null },
    })
    expect(deviceState(onlineUnknown)).toEqual({ tone: "ok", label: "Online" })
    expect(protection([onlineUnknown])).toEqual({ tone: "ok", label: "Online" })

    const onlineOk = dev({
      name: "iPad",
      platform: "ipados",
      status: "online",
      extension: { status: "ok", version: "1.0" },
    })
    expect(deviceState(onlineOk)).toEqual({ tone: "ok", label: "Online" })

    const asleep = dev({
      name: "iPad",
      platform: "ipados",
      status: "asleep",
      status_since: "2026-12-03T11:00:00Z",
      extension: { status: "unknown", version: null },
    })
    expect(deviceState(asleep)).toEqual({ tone: "idle", label: "Asleep since 11:00" })
    expect(protection([asleep])).toEqual({ tone: "idle", label: "Asleep" })
    expect(protection([asleep, onlineOk])).toEqual({ tone: "ok", label: "Online" })
  })
  it("identifies platforms and labels", () => {
    const mac = dev({ platform: "macos" })
    const ipad = dev({ platform: "ipados" })
    expect(isMac(mac)).toBe(true)
    expect(isIPad(mac)).toBe(false)
    expect(platformOsLabel(mac)).toBe("macOS")
    expect(platformExtensionLabel(mac)).toBe("Chrome extension")

    expect(isMac(ipad)).toBe(false)
    expect(isIPad(ipad)).toBe(true)
    expect(platformOsLabel(ipad)).toBe("iPadOS")
    expect(platformExtensionLabel(ipad)).toBe("Safari extension")
  })
})
