import { describe, expect, it, beforeAll } from "vitest"
import {
  addDays,
  age,
  ago,
  clock,
  since,
  dayLabel,
  dur,
  durShort,
  localDate,
  midnightUtc,
  setZone,
  spanLabel,
  spanRange,
  timer,
  until,
  zonedTime,
} from "./format"

beforeAll(() => setZone("Europe/Paris"))

describe("durations", () => {
  it("formats on-screen time", () => {
    expect(dur(0)).toBe("0 s")
    expect(dur(45)).toBe("45 s")
    expect(dur(60)).toBe("1 min")
    expect(dur(29 * 60 + 40)).toBe("30 min")
    expect(dur(3600)).toBe("1 h")
    expect(dur(2 * 3600 + 14 * 60)).toBe("2 h 14 min")
    expect(durShort(2 * 3600 + 14 * 60)).toBe("2h 14m")
    expect(durShort(59)).toBe("59s")
  })
  it("formats timers", () => {
    expect(timer(7)).toBe("0:07")
    expect(timer(754)).toBe("12:34")
    expect(timer(3723)).toBe("1:02:03")
  })
})

describe("dates in the display zone", () => {
  it("uses the zone for clock and day", () => {
    expect(clock("2026-12-03T22:30:00Z")).toBe("23:30")
    expect(localDate("2026-12-03T23:30:00Z")).toBe("2026-12-04")
  })
  it("uses the family time zone for custom end times", () => {
    expect(zonedTime("2026-03-29T04:30").toISOString()).toBe("2026-03-29T02:30:00.000Z")
    expect(zonedTime("2026-10-25T13:15").toISOString()).toBe("2026-10-25T12:15:00.000Z")
    expect(zonedTime("2026-01-01T01:15", "Asia/Dubai").toISOString()).toBe("2025-12-31T21:15:00.000Z")
    expect(zonedTime("").getTime()).toBeNaN()
  })
  it("labels days", () => {
    expect(dayLabel("2026-12-03", "2026-12-03")).toBe("Today")
    expect(dayLabel("2026-12-02", "2026-12-03")).toBe("Yesterday")
    expect(dayLabel("2026-12-01", "2026-12-03")).toBe("Tue 1 Dec")
    expect(dayLabel("2025-12-01", "2026-12-03")).toBe("Mon 1 Dec 2025")
    expect(addDays("2026-02-28", 1)).toBe("2026-03-01")
  })
  it("gives relative times", () => {
    const now = new Date("2026-12-03T12:00:00Z").getTime()
    expect(ago("2026-12-03T11:59:50Z", now)).toBe("now")
    expect(ago("2026-12-03T11:56:00Z", now)).toBe("4 min ago")
    expect(ago("2026-12-02T20:00:00Z", now)).toBe("Yesterday 21:00")
    expect(until("2026-12-03T12:10:00Z", now)).toBe("10 min left")
    expect(since("2026-12-03T08:15:00Z", now)).toBe("since 09:15")
    expect(since("2026-12-02T20:00:00Z", now)).toBe("since yesterday 21:00")
    expect(since("2026-11-30T20:00:00Z", now)).toBe("since Mon 30 Nov")
  })
  it("computes age", () => {
    expect(age("2014-05-12", "2026-05-11")).toBe(11)
    expect(age("2014-05-12", "2026-05-12")).toBe(12)
  })
})

describe("spans", () => {
  it("finds local midnight across DST", () => {
    expect(midnightUtc("2026-12-03", "Europe/Paris").toISOString()).toBe("2026-12-02T23:00:00.000Z")
    expect(midnightUtc("2026-07-01", "Europe/Paris").toISOString()).toBe("2026-06-30T22:00:00.000Z")
    expect(midnightUtc("2026-03-29", "Europe/Paris").toISOString()).toBe("2026-03-28T23:00:00.000Z")
    expect(midnightUtc("2026-03-30", "America/New_York").toISOString()).toBe("2026-03-30T04:00:00.000Z")
  })
  it("builds week and month ranges", () => {
    expect(spanRange("week", "2026-12-03")).toEqual({ start: "2026-11-30", end: "2026-12-07" })
    expect(spanRange("week", "2026-12-06", -1)).toEqual({ start: "2026-11-23", end: "2026-11-30" })
    expect(spanRange("month", "2026-12-03", 1)).toEqual({ start: "2027-01-01", end: "2027-02-01" })
    expect(spanLabel("week", "2026-11-30", "2026-12-07", "2026-12-03")).toBe("This week")
    expect(spanLabel("week", "2026-11-16", "2026-11-23", "2026-12-03")).toBe("16 Nov – 22 Nov")
    expect(spanLabel("month", "2026-11-01", "2026-12-01", "2026-12-03")).toBe("November")
  })
})
