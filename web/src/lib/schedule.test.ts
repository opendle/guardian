import { describe, expect, it } from "vitest"
import {
  entriesFromGrid,
  gridFromEntries,
  paint,
  emptyGrid,
  SLOTS,
  weekdaysLabel,
  sameSchedule,
} from "./schedule"

describe("schedule grid", () => {
  it("round-trips an all-day entry", () => {
    const e = [{ weekdays: 127, start: "00:00", end: "00:00", action: "allow" as const }]
    expect(entriesFromGrid(gridFromEntries(e))).toEqual(e)
  })

  it("splits a window that crosses midnight and keeps the start day", () => {
    const g = gridFromEntries([{ weekdays: 1 << 6, start: "21:00", end: "07:00", action: "block" }])
    expect(g[6]![84]).toBe("block") // Sun 21:00
    expect(g[0]![27]).toBe("block") // Mon 06:45 (wraps to Monday)
    expect(g[0]![28]).toBeNull()
    expect(entriesFromGrid(g)).toEqual([
      { weekdays: 1, start: "00:00", end: "07:00", action: "block" },
      { weekdays: 64, start: "21:00", end: "00:00", action: "block" },
    ])
  })

  it("merges days with the same window", () => {
    const e = [{ weekdays: 127, start: "21:00", end: "07:00", action: "block" as const }]
    const out = entriesFromGrid(gridFromEntries(e))
    expect(out).toEqual([
      { weekdays: 127, start: "00:00", end: "07:00", action: "block" },
      { weekdays: 127, start: "21:00", end: "00:00", action: "block" },
    ])
    expect(sameSchedule(e, out)).toBe(true)
  })

  it("keeps the most restrictive action on overlap", () => {
    const g = gridFromEntries([
      { weekdays: 1, start: "08:00", end: "12:00", action: "block" },
      { weekdays: 1, start: "00:00", end: "00:00", action: "allow" },
    ])
    expect(g[0]![32]).toBe("block")
    expect(g[0]![0]).toBe("allow")
  })

  it("paints rectangles in any drag direction", () => {
    const g = paint(emptyGrid(), 4, 0, 83, 80, "challenge")
    expect(entriesFromGrid(g)).toEqual([{ weekdays: 31, start: "20:00", end: "21:00", action: "challenge" }])
    expect(
      paint(g, 0, 6, 0, SLOTS - 1, null)
        .flat()
        .every((c) => c === null),
    ).toBe(true)
  })

  it("labels weekdays", () => {
    expect(weekdaysLabel(127)).toBe("Every day")
    expect(weekdaysLabel(31)).toBe("Mon–Fri")
    expect(weekdaysLabel(96)).toBe("Sat, Sun")
    expect(weekdaysLabel(1 + 4)).toBe("Mon, Wed")
    expect(weekdaysLabel(2 + 4 + 8)).toBe("Tue–Thu")
  })
})
