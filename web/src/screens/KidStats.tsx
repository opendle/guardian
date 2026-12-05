import { useQuery } from "@tanstack/react-query"
import { ChevronLeft, ChevronRight } from "lucide-react"
import { useState, type ReactNode } from "react"
import { api, data } from "../api/client"
import { keys } from "../api/queries"
import type { Stats } from "../api/types"
import {
  dayLabel,
  dur,
  durShort,
  localDate,
  midnightUtc,
  spanLabel,
  spanRange,
  weekdayLetter,
  type Span,
} from "../lib/format"
import { Segmented } from "../ui/controls"
import { HostIcon } from "../ui/SubjectIcon"

export function KidStats({ kidId }: { kidId: string }) {
  const today = localDate()
  const [span, setSpan] = useState<Span>("week")
  const [offset, setOffset] = useState(0)
  const r = spanRange(span, today, offset)
  const from = midnightUtc(r.start).toISOString()
  const to = midnightUtc(r.end).toISOString()
  const q = useQuery({
    queryKey: keys.stats(kidId, from, to),
    queryFn: () =>
      data(
        api.GET("/api/kids/{kid_id}/stats", {
          params: { path: { kid_id: kidId }, query: span === "day" ? { date: r.start } : { from, to } },
        }),
      ),
    placeholderData: (prev) => prev,
  })
  const s = q.data
  const days = s?.by_day.filter((d) => d.date < r.end) ?? []
  const counted = days.filter((d) => d.date <= today)
  const avg = counted.length ? counted.reduce((a, d) => a + d.seconds, 0) / counted.length : 0

  return (
    <div className="stats">
      <div className="stats-bar">
        <Segmented
          label="Interval"
          value={span}
          onChange={(v) => {
            setSpan(v)
            setOffset(0)
          }}
          options={[
            { value: "day", label: "Day" },
            { value: "week", label: "Week" },
            { value: "month", label: "Month" },
          ]}
        />
        <div className="daynav">
          <button className="icon-btn" onClick={() => setOffset(offset - 1)} aria-label="Previous">
            <ChevronLeft size={20} />
          </button>
          <span className="daynav-label">{spanLabel(span, r.start, r.end, today)}</span>
          <button
            className="icon-btn"
            onClick={() => setOffset(offset + 1)}
            disabled={offset >= 0}
            aria-label="Next"
          >
            <ChevronRight size={20} />
          </button>
        </div>
      </div>

      <div className={`stats-hero${q.isFetching ? " loading" : ""}`}>
        <div>
          <p className="hero-num">{s ? dur(s.total_seconds) : " "}</p>
          {span !== "day" && s && counted.length > 1 && <p className="muted num">{dur(avg)} a day</p>}
        </div>
        {span !== "day" && days.length > 0 && <DayBars days={days} today={today} avg={avg} />}
      </div>

      {s && s.total_seconds === 0 ? (
        <div className="empty">
          <strong>No screen time</strong>
        </div>
      ) : (
        s && <Breakdowns s={s} />
      )}
    </div>
  )
}

function niceStep(maxSec: number): number {
  const h = maxSec / 3600
  if (h <= 1) return 900
  if (h <= 2) return 1800
  if (h <= 5) return 3600
  return 7200
}

function DayBars({ days, today, avg }: { days: Stats["by_day"]; today: string; avg: number }) {
  const max = Math.max(...days.map((d) => d.seconds), 1)
  const step = niceStep(max)
  const top = Math.ceil(max / step) * step
  const lines = Array.from({ length: top / step + 1 }, (_, i) => i * step)
  const dense = days.length > 10
  const peak = days.reduce((a, d) => (d.seconds > a.seconds ? d : a), days[0]!)
  return (
    <figure className={`daybars${dense ? " dense" : ""}`} aria-label="Screen time per day">
      <div className="db-plot">
        {lines.map((v) => (
          <span key={v} className="db-grid" style={{ bottom: `${(v / top) * 100}%` }}>
            <span className="num">{v === 0 ? "" : durShort(v)}</span>
          </span>
        ))}
        {avg > 0 && <span className="db-avg" style={{ bottom: `${(avg / top) * 100}%` }} />}
        <div className="db-cols">
          {days.map((d) => (
            <div
              key={d.date}
              className={`db-col${d.date > today ? " future" : ""}${d.date === today ? " today" : ""}`}
              tabIndex={0}
              aria-label={`${dayLabel(d.date, today)}: ${dur(d.seconds)}`}
            >
              <span className="db-bar" style={{ height: `${(d.seconds / top) * 100}%` }}>
                {d === peak && d.seconds > 0 && !dense && (
                  <span className="db-val num">{durShort(d.seconds)}</span>
                )}
              </span>
              <span className="db-tip num">
                {dayLabel(d.date, today)}
                <b>{dur(d.seconds)}</b>
              </span>
            </div>
          ))}
        </div>
      </div>
      <div className="db-x">
        {days.map((d, i) => (
          <span key={d.date} className={d.date === today ? "today" : ""}>
            {dense ? (i % 7 === 0 ? Number(d.date.slice(8)) : "") : weekdayLetter(d.date)}
          </span>
        ))}
      </div>
    </figure>
  )
}

export function Breakdowns({ s }: { s: Stats }) {
  return (
    <div className="breakdowns">
      {s.by_group.length > 0 && (
        <Bars
          title="Groups"
          rows={s.by_group.map((g) => ({
            key: g.id,
            name: g.name,
            seconds: g.seconds,
            icon: <span className="dot" style={{ "--c": g.color } as React.CSSProperties} />,
            color: g.color,
          }))}
        />
      )}
      {s.by_app.length > 0 && (
        <Bars
          title="Apps"
          rows={s.by_app.map((a) => ({
            key: a.bundle_id,
            name: a.name,
            seconds: a.seconds,
            icon: <HostIcon app={a.name} bundleId={a.bundle_id} size={32} />,
          }))}
        />
      )}
      {s.by_site.length > 0 && (
        <Bars
          title="Websites"
          rows={s.by_site.map((x) => ({
            key: x.host,
            name: x.host,
            href: `https://${x.host}`,
            seconds: x.seconds,
            icon: <HostIcon host={x.host} size={32} />,
          }))}
        />
      )}
      {s.by_youtube_channel.length > 0 && (
        <Bars
          title="YouTube channels"
          rows={s.by_youtube_channel.map((c) => ({
            key: c.channel_id,
            name: c.channel_name,
            seconds: c.seconds,
            icon: <HostIcon host="www.youtube.com" size={32} />,
          }))}
        />
      )}
    </div>
  )
}

interface BarRow {
  key: string
  name: string
  href?: string
  seconds: number
  icon: ReactNode
  color?: string
}

function Bars({ title, rows }: { title: string; rows: BarRow[] }) {
  const [all, setAll] = useState(false)
  const max = Math.max(...rows.map((r) => r.seconds), 1)
  const shown = all ? rows : rows.slice(0, 6)
  return (
    <section className="bars">
      <h2>{title}</h2>
      <ul>
        {shown.map((r) => (
          <li key={r.key} title={`${r.name}: ${dur(r.seconds)}`}>
            {r.icon}
            {r.href ? (
              <a className="bar-name url-link" href={r.href} target="_blank" rel="noopener noreferrer">
                {r.name}
              </a>
            ) : (
              <span className="bar-name">{r.name}</span>
            )}
            <span className="bar-val num">{dur(r.seconds)}</span>
            <span className="bar-track">
              <span
                className="bar-fill"
                style={{
                  width: `${Math.max(1, (r.seconds / max) * 100)}%`,
                  ...(r.color ? { ["--bar" as string]: r.color } : {}),
                }}
              />
            </span>
          </li>
        ))}
      </ul>
      {rows.length > 6 && (
        <button className="btn ghost sm" onClick={() => setAll(!all)}>
          {all ? "Show less" : `Show all ${rows.length}`}
        </button>
      )}
    </section>
  )
}
