import { beforeAll, describe, expect, it, vi } from "vitest"
import type { Device } from "../api/types"
import { setZone } from "../lib/format"
import { deviceState, protection } from "./status"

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
})
