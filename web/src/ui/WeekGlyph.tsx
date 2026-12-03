import { useMemo } from "react"
import type { ScheduleIn } from "../api/types"
import { gridFromEntries, SLOTS } from "../lib/schedule"

const COL = { allow: "var(--allow)", challenge: "var(--challenge)", llm: "var(--llm)", block: "var(--block)" }

/** Tiny week: 7 rows, one per day, colored by action. */
export function WeekGlyph({ schedule, off }: { schedule: ScheduleIn[]; off?: boolean }) {
  const runs = useMemo(() => {
    const g = gridFromEntries(schedule)
    return g.flatMap((row, d) => {
      const out: { d: number; s: number; e: number; c: string }[] = []
      let i = 0
      while (i < SLOTS) {
        const a = row[i]
        if (!a) {
          i++
          continue
        }
        let j = i
        while (j < SLOTS && row[j] === a) j++
        out.push({ d, s: i, e: j, c: COL[a] })
        i = j
      }
      return out
    })
  }, [schedule])
  return (
    <svg
      className={`glyph${off ? " off" : ""}`}
      viewBox={`0 0 ${SLOTS} 7`}
      preserveAspectRatio="none"
      aria-hidden
    >
      {Array.from({ length: 7 }, (_, d) => (
        <rect key={d} x={0} y={d + 0.1} width={SLOTS} height={0.8} className="glyph-bg" />
      ))}
      {runs.map((r) => (
        <rect key={`${r.d}-${r.s}`} x={r.s} y={r.d + 0.1} width={r.e - r.s} height={0.8} fill={r.c} />
      ))}
    </svg>
  )
}
