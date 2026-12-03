import type { Action, ScheduleIn } from "../api/types"

/** Grid resolution: 15 minutes. Day 0 = Monday (bitmask Mon = 1 … Sun = 64). */
export const SLOT_MIN = 15
export const SLOTS = (24 * 60) / SLOT_MIN
export type Cell = Action | null
export type Grid = Cell[][]

/** Paint precedence when entries overlap: what the engine would apply. */
const RANK: Record<Action, number> = { allow: 0, llm: 1, challenge: 2, block: 3 }

export function emptyGrid(): Grid {
  return Array.from({ length: 7 }, () => Array<Cell>(SLOTS).fill(null))
}

function toSlot(hm: string, round: "floor" | "ceil"): number {
  const [h, m] = hm.split(":").map(Number) as [number, number]
  return Math[round]((h * 60 + m) / SLOT_MIN)
}

export function slotTime(slot: number): string {
  const min = (slot % SLOTS) * SLOT_MIN
  return `${String(Math.floor(min / 60)).padStart(2, "0")}:${String(min % 60).padStart(2, "0")}`
}

export function gridFromEntries(entries: readonly ScheduleIn[]): Grid {
  const g = emptyGrid()
  const sorted = [...entries].sort((a, b) => RANK[a.action] - RANK[b.action])
  for (const e of sorted) {
    const mask = e.weekdays ?? 127
    const s = toSlot(e.start, "floor")
    let end = toSlot(e.end, "ceil")
    if (end <= s) end += SLOTS // crosses midnight (00:00–00:00 = all day)
    for (let d = 0; d < 7; d++) {
      if (!(mask & (1 << d))) continue
      for (let i = s; i < end; i++) {
        const day = (d + Math.floor(i / SLOTS)) % 7
        const row = g[day]!
        const cur = row[i % SLOTS]
        if (cur == null || RANK[e.action] >= RANK[cur]) row[i % SLOTS] = e.action
      }
    }
  }
  return g
}

/** Runs per day, merged across days with the same times and action. */
export function entriesFromGrid(g: Grid): ScheduleIn[] {
  const byKey = new Map<string, ScheduleIn>()
  g.forEach((row, d) => {
    let i = 0
    while (i < SLOTS) {
      const a = row[i]
      if (a == null) {
        i++
        continue
      }
      let j = i
      while (j < SLOTS && row[j] === a) j++
      const key = `${i}-${j}-${a}`
      const cur = byKey.get(key)
      if (cur) cur.weekdays = (cur.weekdays ?? 0) | (1 << d)
      else byKey.set(key, { weekdays: 1 << d, start: slotTime(i), end: slotTime(j), action: a })
      i = j
    }
  })
  return [...byKey.values()].sort(
    (a, b) =>
      a.start.localeCompare(b.start) || a.end.localeCompare(b.end) || a.action.localeCompare(b.action),
  )
}

export function sameSchedule(a: readonly ScheduleIn[], b: readonly ScheduleIn[]): boolean {
  const k = (e: readonly ScheduleIn[]) => JSON.stringify(entriesFromGrid(gridFromEntries(e)))
  return k(a) === k(b)
}

/** Fill a rectangle of the grid (days d0..d1, slots s0..s1 inclusive). */
export function paint(g: Grid, d0: number, d1: number, s0: number, s1: number, a: Cell): Grid {
  const [da, db] = d0 <= d1 ? [d0, d1] : [d1, d0]
  const [sa, sb] = s0 <= s1 ? [s0, s1] : [s1, s0]
  return g.map((row, d) => (d < da || d > db ? row : row.map((c, i) => (i >= sa && i <= sb ? a : c))))
}

/** Hours (0–24) per action over the week, for a compact summary. */
export function actionHours(g: Grid): Partial<Record<Action, number>> {
  const out: Partial<Record<Action, number>> = {}
  for (const row of g) for (const c of row) if (c) out[c] = (out[c] ?? 0) + SLOT_MIN / 60
  return out
}

export const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"] as const

/** "Mon–Fri", "Sat, Sun", "Every day". */
export function weekdaysLabel(mask: number): string {
  if ((mask & 127) === 127) return "Every day"
  if (mask === 31) return "Mon–Fri"
  if (mask === 96) return "Sat, Sun"
  const days = WEEKDAYS.filter((_, i) => mask & (1 << i))
  // Collapse a single run of 3+ days.
  const idx = WEEKDAYS.map((_, i) => i).filter((i) => mask & (1 << i))
  const contiguous = idx.every((v, k) => k === 0 || v === idx[k - 1]! + 1)
  if (contiguous && idx.length >= 3) return `${WEEKDAYS[idx[0]!]}–${WEEKDAYS[idx[idx.length - 1]!]}`
  return days.join(", ")
}
