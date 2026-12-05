import { useQuery } from "@tanstack/react-query"
import { ChevronLeft, ChevronRight, ExternalLink } from "lucide-react"
import { useEffect, useMemo, useState } from "react"
import { useSearchParams } from "react-router"
import { api, data } from "../api/client"
import { keys, useGroups } from "../api/queries"
import type { ActivityEntry, MatcherIn, Subject, TimelineEntry, Trace } from "../api/types"
import { addDays, clock, dayLabel, dur, localDate, midnightUtc } from "../lib/format"
import { httpUrl, subjectTitle } from "../lib/subject"
import { useWide } from "../lib/useWide"
import { Segmented } from "../ui/controls"
import { Entry, entryKey } from "../ui/Entry"
import { Explain } from "../ui/Explain"
import { GroupPicker } from "../ui/GroupPicker"
import { Sheet } from "../ui/Sheet"
import { SubjectIcon } from "../ui/SubjectIcon"
import { Breakdowns } from "./KidStats"

type Filter = "all" | "screen" | "events"

export function KidTimeline({ kidId }: { kidId: string }) {
  const [params, setParams] = useSearchParams()
  const today = localDate()
  const date = params.get("date") ?? today
  const setDate = (d: string) => setParams(d === today ? {} : { date: d }, { replace: true })
  const [filter, setFilter] = useState<Filter>("all")
  const [open, setOpen] = useState<TimelineEntry | null>(null)
  const wide = useWide(1280)

  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if (open || e.metaKey || e.ctrlKey || e.altKey) return
      if ((e.target as HTMLElement).closest("input, textarea, select")) return
      if (e.key === "ArrowLeft") setDate(addDays(date, -1))
      if (e.key === "ArrowRight" && date < today) setDate(addDays(date, 1))
    }
    addEventListener("keydown", on)
    return () => removeEventListener("keydown", on)
  })

  const tl = useQuery({
    queryKey: keys.timeline(kidId, date),
    queryFn: () =>
      data(api.GET("/api/kids/{kid_id}/timeline", { params: { path: { kid_id: kidId }, query: { date } } })),
    refetchInterval: date === today ? 30_000 : false,
  })
  const entries = (tl.data?.entries ?? []) as TimelineEntry[]
  const activity = entries.filter((e): e is ActivityEntry => e.type === "activity")
  const total = activity.reduce((s, e) => s + e.seconds, 0)
  const shown = entries.filter((e) =>
    filter === "all" ? true : filter === "screen" ? e.type === "activity" : e.type !== "activity",
  )

  return (
    <>
      <div className="day-bar">
        <DayNav date={date} today={today} onChange={setDate} />
        <span className="day-total num">{tl.data ? dur(total) : ""}</span>
      </div>
      <Ribbon date={date} entries={entries} onPick={setOpen} />
      <div className="tl-filter">
        <Segmented
          label="Show"
          value={filter}
          onChange={setFilter}
          options={[
            { value: "all", label: "All" },
            { value: "screen", label: "Screen time" },
            { value: "events", label: "Events" },
          ]}
        />
      </div>
      <div className="tl-layout">
        {tl.isPending ? (
          <div className="skeleton" style={{ height: 400 }} />
        ) : shown.length === 0 ? (
          <div className="empty">
            <strong>Nothing this day</strong>
          </div>
        ) : (
          <div className="list timeline">
            {shown.map((e) => (
              <Entry key={entryKey(e)} e={e} onOpen={setOpen} />
            ))}
          </div>
        )}
        {wide && total > 0 && <DaySummary kidId={kidId} date={date} live={date === today} />}
      </div>
      <EntrySheet entry={open} onClose={() => setOpen(null)} />
    </>
  )
}

/** Wide screens: the day by group, app and site next to the timeline. */
function DaySummary({ kidId, date, live }: { kidId: string; date: string; live: boolean }) {
  const from = midnightUtc(date).toISOString()
  const to = midnightUtc(addDays(date, 1)).toISOString()
  const q = useQuery({
    queryKey: keys.stats(kidId, from, to),
    queryFn: () =>
      data(api.GET("/api/kids/{kid_id}/stats", { params: { path: { kid_id: kidId }, query: { date } } })),
    refetchInterval: live ? 60_000 : false,
  })
  if (!q.data) return <aside className="tl-side" />
  return (
    <aside className="tl-side" aria-label="Day summary">
      <Breakdowns s={q.data} />
    </aside>
  )
}

export function DayNav({
  date,
  today,
  onChange,
}: {
  date: string
  today: string
  onChange: (d: string) => void
}) {
  return (
    <div className="daynav">
      <button className="icon-btn" onClick={() => onChange(addDays(date, -1))} aria-label="Previous day">
        <ChevronLeft size={20} />
      </button>
      <label className="daynav-label">
        {dayLabel(date, today)}
        <input
          type="date"
          value={date}
          max={today}
          onChange={(e) => e.target.value && onChange(e.target.value)}
          aria-label="Pick a day"
        />
      </label>
      <button
        className="icon-btn"
        onClick={() => onChange(addDays(date, 1))}
        disabled={date >= today}
        aria-label="Next day"
      >
        <ChevronRight size={20} />
      </button>
    </div>
  )
}

/** The day at a glance: on-screen blocks colored by group, decision ticks above. */
function Ribbon({
  date,
  entries,
  onPick,
}: {
  date: string
  entries: TimelineEntry[]
  onPick: (e: TimelineEntry) => void
}) {
  const start = midnightUtc(date).getTime()
  const end = midnightUtc(addDays(date, 1)).getTime()
  const span = end - start
  const pos = (iso: string) => Math.min(1, Math.max(0, (new Date(iso).getTime() - start) / span))
  const blocks = useMemo(() => entries.filter((e): e is ActivityEntry => e.type === "activity"), [entries])
  const ticks = entries.filter((e) => e.type === "decision" && e.decision !== "allow")
  return (
    <div className="ribbon" aria-hidden>
      <div className="rb-ticks">
        {ticks.map((e) => (
          <button
            key={e.id}
            tabIndex={-1}
            className={`rb-tick ${e.type === "decision" ? e.decision : ""}`}
            style={{ left: `${pos(e.at) * 100}%` }}
            onClick={() => onPick(e)}
            title={`${clock(e.at)} ${e.type === "decision" ? subjectTitle(e.subject) : ""}`}
          />
        ))}
      </div>
      <div className="rb-track">
        {blocks.map((e) => {
          const l = pos(e.started_at)
          const w = Math.max(pos(e.ended_at) - l, 0.0015)
          return (
            <button
              key={e.id}
              tabIndex={-1}
              className="rb-block"
              style={{
                left: `${l * 100}%`,
                width: `${w * 100}%`,
                ["--c" as string]: e.subject.groups?.[0]?.color ?? "var(--ink-3)",
              }}
              onClick={() => onPick(e)}
              title={`${clock(e.started_at)} ${subjectTitle(e.subject)}, ${dur(e.seconds)}`}
            />
          )
        })}
      </div>
      <div className="rb-hours">
        {[0, 6, 12, 18, 24].map((h) => (
          <span key={h} style={{ left: `${(h / 24) * 100}%` }}>
            {String(h).padStart(2, "0")}
          </span>
        ))}
      </div>
    </div>
  )
}

function matcherChoices(s: Subject): MatcherIn[] {
  if (s.kind === "app") {
    const app: MatcherIn[] = s.bundle_id
      ? [{ kind: "app", value: s.bundle_id, label: s.app_name ?? s.label }]
      : []
    return s.process
      ? [{ kind: "process", value: s.process, label: s.process_name ?? s.process }, ...app]
      : app
  }
  const out: MatcherIn[] = []
  if (s.youtube?.channel_id)
    out.push({
      kind: "youtube_channel",
      value: s.youtube.channel_id,
      label: s.youtube.channel_name ?? undefined,
    })
  if (s.host && s.url?.startsWith("http")) {
    const h = s.host.replace(/^www\./, "")
    out.push({ kind: "domain", value: h, label: h })
  }
  return out
}

export function EntrySheet({ entry, onClose }: { entry: TimelineEntry | null; onClose: () => void }) {
  const groups = useGroups()
  const subject = entry && "subject" in entry ? entry.subject : null
  const checkId =
    entry?.type === "decision" ? entry.id : entry?.type === "activity" ? entry.decision?.check_id : undefined
  const check = useQuery({
    queryKey: ["check", checkId],
    queryFn: () => data(api.GET("/api/checks/{check_id}", { params: { path: { check_id: checkId! } } })),
    enabled: !!checkId,
  })
  const choices = subject ? matcherChoices(subject) : []
  const [pick, setPick] = useState(0)
  const m = choices[Math.min(pick, choices.length - 1)]
  return (
    <Sheet open={!!entry} onClose={onClose} title={subject ? subjectTitle(subject) : ""}>
      {subject && entry && (
        <div className="esheet">
          <div className="esheet-subject">
            <SubjectIcon subject={subject} size={48} />
            <div className="grow">
              {httpUrl(subject.url) ? (
                <a
                  href={httpUrl(subject.url)!}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="esheet-url"
                >
                  {subject.url}
                  <ExternalLink size={14} />
                </a>
              ) : (
                <p className="esheet-url">
                  {subject.url ??
                    (subject.process ? `${subject.process} · ${subject.bundle_id}` : subject.bundle_id)}
                </p>
              )}
              {entry.type === "activity" && (
                <p className="muted num">
                  {clock(entry.started_at)}–{clock(entry.ended_at)}, {dur(entry.seconds)} on screen
                </p>
              )}
            </div>
          </div>
          {check.data && (
            <Explain
              decision={check.data.decision}
              source={check.data.source}
              reason={check.data.reason}
              note={check.data.parent_note}
              trace={check.data.trace as Trace}
              groups={groups.data}
            />
          )}
          {m && (
            <div className="esheet-add">
              <h3>Add to a group</h3>
              {choices.length > 1 && (
                <Segmented
                  label="What"
                  value={String(pick)}
                  onChange={(v) => setPick(Number(v))}
                  options={choices.map((c, i) => ({
                    value: String(i),
                    label: c.kind === "youtube_channel" ? `Channel ${c.label ?? ""}` : (c.label ?? c.value),
                  }))}
                />
              )}
              <GroupPicker key={m.kind + m.value} matcher={m} />
            </div>
          )}
        </div>
      )}
    </Sheet>
  )
}
