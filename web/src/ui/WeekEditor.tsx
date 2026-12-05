import { Eraser } from "lucide-react"
import { useMemo, useRef, useState } from "react"
import type { Action, ScheduleIn } from "../api/types"
import { getZone } from "../lib/format"
import { useWide } from "../lib/useWide"
import {
  entriesFromGrid,
  gridFromEntries,
  paint,
  SLOTS,
  slotTime,
  WEEKDAYS,
  type Cell,
} from "../lib/schedule"
import { ActionIcon, ACTION_LABEL, ACTIONS } from "./actions"

type Brush = Action | "clear"

/** Day index (Mon = 0) and slot of "now" in the display zone. */
function nowSlot(): { day: number; slot: number } {
  const p = new Intl.DateTimeFormat("en-GB", {
    timeZone: getZone(),
    weekday: "short",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  })
    .formatToParts(new Date())
    .reduce<Record<string, string>>((o, x) => ((o[x.type] = x.value), o), {})
  const day = WEEKDAYS.indexOf(p.weekday as (typeof WEEKDAYS)[number])
  return { day, slot: (Number(p.hour) * 60 + Number(p.minute)) / 15 }
}

interface Drag {
  d0: number
  s0: number
  d1: number
  s1: number
  moved: boolean
}

/** Paint a week: pick an action, then drag over days and hours. */
export function WeekEditor({
  value,
  onChange,
}: {
  value: ScheduleIn[]
  onChange: (v: ScheduleIn[]) => void
}) {
  const wide = useWide(640)
  const [brush, setBrush] = useState<Brush>("block")
  const [drag, setDrag] = useState<Drag | null>(null)
  const area = useRef<HTMLDivElement>(null)
  const grid = useMemo(() => gridFromEntries(value), [value])
  const [now] = useState(nowSlot)

  const cellAt = (x: number, y: number) => {
    const r = area.current!.getBoundingClientRect()
    const fx = Math.min(0.9999, Math.max(0, (x - r.left) / r.width))
    const fy = Math.min(0.9999, Math.max(0, (y - r.top) / r.height))
    return wide
      ? { d: Math.floor(fy * 7), s: Math.floor(fx * SLOTS) }
      : { d: Math.floor(fx * 7), s: Math.floor(fy * SLOTS) }
  }

  const commit = (g: Drag) => {
    let { s0, s1 } = g
    if (!g.moved) {
      // A tap fills the whole hour.
      s0 = Math.floor(s0 / 4) * 4
      s1 = s0 + 3
    }
    const a: Cell = brush === "clear" ? null : brush
    onChange(entriesFromGrid(paint(grid, g.d0, g.d1, s0, s1, a)))
  }

  const runs = useMemo(
    () =>
      grid.map((row) => {
        const out: { s: number; e: number; a: Action }[] = []
        let i = 0
        while (i < SLOTS) {
          const a = row[i]
          if (!a) {
            i++
            continue
          }
          let j = i
          while (j < SLOTS && row[j] === a) j++
          out.push({ s: i, e: j, a })
          i = j
        }
        return out
      }),
    [grid],
  )

  const box = (d: number, s: number, e: number) =>
    wide
      ? {
          top: `${(d / 7) * 100}%`,
          height: `${100 / 7}%`,
          left: `${(s / SLOTS) * 100}%`,
          width: `${((e - s) / SLOTS) * 100}%`,
        }
      : {
          left: `${(d / 7) * 100}%`,
          width: `${100 / 7}%`,
          top: `${(s / SLOTS) * 100}%`,
          height: `${((e - s) / SLOTS) * 100}%`,
        }

  const sel = drag && {
    d: Math.min(drag.d0, drag.d1),
    dn: Math.abs(drag.d1 - drag.d0) + 1,
    s: drag.moved ? Math.min(drag.s0, drag.s1) : Math.floor(drag.s0 / 4) * 4,
    e: drag.moved ? Math.max(drag.s0, drag.s1) + 1 : Math.floor(drag.s0 / 4) * 4 + 4,
  }
  const selBox =
    sel &&
    (wide
      ? {
          top: `${(sel.d / 7) * 100}%`,
          height: `${(sel.dn / 7) * 100}%`,
          left: `${(sel.s / SLOTS) * 100}%`,
          width: `${((sel.e - sel.s) / SLOTS) * 100}%`,
        }
      : {
          left: `${(sel.d / 7) * 100}%`,
          width: `${(sel.dn / 7) * 100}%`,
          top: `${(sel.s / SLOTS) * 100}%`,
          height: `${((sel.e - sel.s) / SLOTS) * 100}%`,
        })

  const selLabel =
    sel &&
    `${sel.dn > 1 ? `${WEEKDAYS[sel.d]}–${WEEKDAYS[sel.d + sel.dn - 1]} · ` : ""}${slotTime(sel.s)}–${sel.e === SLOTS ? "24:00" : slotTime(sel.e)}`
  const selTipStyle =
    sel &&
    (wide
      ? {
          left: `${Math.min(88, Math.max(12, ((sel.s + sel.e) / 2 / SLOTS) * 100))}%`,
          top: `${((sel.d + sel.dn / 2) / 7) * 100}%`,
        }
      : {
          left: `${Math.min(80, Math.max(20, ((sel.d + sel.dn / 2) / 7) * 100))}%`,
          top: `${(sel.s / SLOTS) * 100 > 12 ? (sel.s / SLOTS) * 100 : (sel.e / SLOTS) * 100}%`,
          transform:
            (sel.s / SLOTS) * 100 > 12 ? "translate(-50%, calc(-100% - 8px))" : "translate(-50%, 8px)",
        })

  const hours = [0, 3, 6, 9, 12, 15, 18, 21, 24]

  return (
    <div className={`week ${wide ? "h" : "v"}`}>
      <div className="brushes" role="radiogroup" aria-label="Paint">
        {ACTIONS.map((a) => (
          <button
            key={a}
            type="button"
            role="radio"
            aria-checked={brush === a}
            className={`brush ${a}`}
            onClick={() => setBrush(a)}
          >
            <ActionIcon action={a} size={15} />
            {ACTION_LABEL[a]}
          </button>
        ))}
        <button
          type="button"
          role="radio"
          aria-checked={brush === "clear"}
          className="brush clear"
          onClick={() => setBrush("clear")}
        >
          <Eraser size={15} />
          No rule
        </button>
      </div>
      <div className="week-frame">
        <div className="week-days">
          {WEEKDAYS.map((d, i) => (
            <span key={d} className={i === now.day ? "today" : ""}>
              {wide ? d : d.slice(0, 1)}
            </span>
          ))}
        </div>
        <div className="week-hours">
          {hours.map((h) => (
            <span key={h} style={wide ? { left: `${(h / 24) * 100}%` } : { top: `${(h / 24) * 100}%` }}>
              {String(h).padStart(2, "0")}
            </span>
          ))}
        </div>
        <div
          ref={area}
          className="week-area"
          data-testid="week-area"
          onPointerDown={(e) => {
            if (e.button !== 0) return
            e.currentTarget.setPointerCapture(e.pointerId)
            const c = cellAt(e.clientX, e.clientY)
            setDrag({ d0: c.d, s0: c.s, d1: c.d, s1: c.s, moved: false })
          }}
          onPointerMove={(e) => {
            if (!drag) return
            const c = cellAt(e.clientX, e.clientY)
            if (c.d !== drag.d1 || c.s !== drag.s1)
              setDrag({
                ...drag,
                d1: c.d,
                s1: c.s,
                moved: drag.moved || c.d !== drag.d0 || Math.abs(c.s - drag.s0) > 1,
              })
          }}
          onPointerUp={() => {
            if (drag) commit(drag)
            setDrag(null)
          }}
          onPointerCancel={() => setDrag(null)}
        >
          {hours.slice(1, -1).map((h) => (
            <span
              key={h}
              className="wk-line"
              style={wide ? { left: `${(h / 24) * 100}%` } : { top: `${(h / 24) * 100}%` }}
            />
          ))}
          {runs.map((rs, d) =>
            rs.map((r) => (
              <span key={`${d}-${r.s}`} className={`wk-run ${r.a}`} style={box(d, r.s, r.e)}>
                {wide && r.e - r.s >= 12 && (
                  <span className="wk-label num">
                    {slotTime(r.s)}–{r.e === SLOTS ? "24:00" : slotTime(r.e)}
                  </span>
                )}
              </span>
            )),
          )}
          {now.day >= 0 && (
            <span
              className="wk-now"
              style={
                wide
                  ? {
                      top: `${(now.day / 7) * 100}%`,
                      height: `${100 / 7}%`,
                      left: `${(now.slot / SLOTS) * 100}%`,
                    }
                  : {
                      left: `${(now.day / 7) * 100}%`,
                      width: `${100 / 7}%`,
                      top: `${(now.slot / SLOTS) * 100}%`,
                    }
              }
            />
          )}
          {selBox && <span className={`wk-sel ${brush}`} style={selBox} />}
          {selLabel && selTipStyle && (
            <span className="wk-sel-tip num" data-testid="wk-drag-time" style={selTipStyle}>
              {selLabel}
            </span>
          )}
        </div>
      </div>
    </div>
  )
}
