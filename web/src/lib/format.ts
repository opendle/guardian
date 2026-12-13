// Display time zone: the server settings time zone (the kids' local time).
let zone: string | undefined
export function setZone(tz: string | undefined) {
  zone = tz || undefined
}
export function getZone(): string {
  return zone ?? Intl.DateTimeFormat().resolvedOptions().timeZone
}

/** On-screen duration: "45 s", "12 min", "2 h", "2 h 14 min". */
export function dur(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s} s`
  const m = Math.round(s / 60)
  if (m < 60) return `${m} min`
  const h = Math.floor(m / 60)
  const r = m % 60
  return r ? `${h} h ${r} min` : `${h} h`
}

/** Compact duration for tight columns: "45s", "12m", "2h", "2h 14m". */
export function durShort(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s}s`
  const m = Math.round(s / 60)
  if (m < 60) return `${m}m`
  const h = Math.floor(m / 60)
  const r = m % 60
  return r ? `${h}h ${r}m` : `${h}h`
}

/** Ticking timer: "0:07", "12:34", "1:02:03". */
export function timer(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  const pad = (n: number) => String(n).padStart(2, "0")
  return h ? `${h}:${pad(m)}:${pad(sec)}` : `${m}:${pad(sec)}`
}

export function minutesLabel(min: number): string {
  if (min < 60) return `${min} min`
  if (min % 60 === 0) return `${min / 60} h`
  return `${Math.floor(min / 60)} h ${min % 60}`
}

const timeFmt = new Map<string, Intl.DateTimeFormat>()
function fmt(key: string, opts: Intl.DateTimeFormatOptions) {
  const k = key + getZone()
  let f = timeFmt.get(k)
  if (!f) {
    f = new Intl.DateTimeFormat("en-GB", { ...opts, timeZone: getZone() })
    timeFmt.set(k, f)
  }
  return f
}

/** "14:02" in the display zone. */
export function clock(iso: string | Date): string {
  return fmt("hm", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(iso))
}

/** "YYYY-MM-DD" of an instant in the display zone. */
export function localDate(at: Date | string = new Date()): string {
  const p = fmt("ymd", { year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date(at))
  const get = (t: string) => p.find((x) => x.type === t)?.value ?? ""
  return `${get("year")}-${get("month")}-${get("day")}`
}

export function addDays(ymd: string, n: number): string {
  const d = new Date(ymd + "T12:00:00Z")
  d.setUTCDate(d.getUTCDate() + n)
  return d.toISOString().slice(0, 10)
}

const WD = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
const MO = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

/** "Today", "Yesterday", "Mon 1 Dec", "Mon 1 Dec 2025". */
export function dayLabel(ymd: string, today = localDate()): string {
  if (ymd === today) return "Today"
  if (ymd === addDays(today, -1)) return "Yesterday"
  const d = new Date(ymd + "T12:00:00Z")
  const base = `${WD[d.getUTCDay()]} ${d.getUTCDate()} ${MO[d.getUTCMonth()]}`
  return ymd.slice(0, 4) === today.slice(0, 4) ? base : `${base} ${ymd.slice(0, 4)}`
}

export function shortDay(ymd: string): string {
  const d = new Date(ymd + "T12:00:00Z")
  return `${d.getUTCDate()} ${MO[d.getUTCMonth()]}`
}

export function weekdayLetter(ymd: string): string {
  return WD[new Date(ymd + "T12:00:00Z").getUTCDay()]!.slice(0, 1)
}

/** "now", "4 min ago", "3 h ago", "Yesterday 14:02", "Mon 1 Dec". */
export function ago(iso: string, now = Date.now()): string {
  const s = (now - new Date(iso).getTime()) / 1000
  if (s < 45) return "now"
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`
  const d = localDate(iso)
  const today = localDate(new Date(now))
  if (s < 6 * 3600 || d === today) return `${Math.round(s / 3600)} h ago`
  if (d === addDays(today, -1)) return `Yesterday ${clock(iso)}`
  return dayLabel(d, today)
}

/** "since 14:02", "since yesterday 14:02", "since Mon 1 Dec". */
export function since(iso: string, now = Date.now()): string {
  const d = localDate(iso)
  const today = localDate(new Date(now))
  if (d === today) return `since ${clock(iso)}`
  if (d === addDays(today, -1)) return `since yesterday ${clock(iso)}`
  return `since ${dayLabel(d, today)}`
}

/** "in 12 min", "in 2 h". */
export function until(iso: string, now = Date.now()): string {
  const s = (new Date(iso).getTime() - now) / 1000
  if (s <= 0) return "expired"
  if (s < 3600) return `${Math.max(1, Math.ceil(s / 60))} min left`
  return `${Math.round(s / 3600)} h left`
}

/** Age in full years on a day. */
export function age(birth: string, today = localDate()): number {
  const [by, bm, bd] = birth.split("-").map(Number) as [number, number, number]
  const [ty, tm, td] = today.split("-").map(Number) as [number, number, number]
  return ty - by - (tm < bm || (tm === bm && td < bd) ? 1 : 0)
}

/** UTC instant of local midnight starting `ymd` in the display zone. */
export function midnightUtc(ymd: string, tz = getZone()): Date {
  return zonedTime(ymd + "T00:00", tz)
}

/** A datetime-local input uses the family time zone, even when the parent travels. */
export function zonedTime(value: string, tz = getZone()): Date {
  const target = Date.parse(value + "Z")
  if (!Number.isFinite(target)) return new Date(NaN)
  let t = target
  // Two passes handle DST: offset at the guess, then at the corrected time.
  for (let i = 0; i < 2; i++) {
    const p = new Intl.DateTimeFormat("en-GB", {
      timeZone: tz,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    })
      .formatToParts(new Date(t))
      .reduce<Record<string, number>>((o, x) => ((o[x.type] = Number(x.value)), o), {})
    const asUtc = Date.UTC(p.year!, p.month! - 1, p.day!, p.hour!, p.minute!)
    t += target - asUtc
  }
  return new Date(t)
}

export type Span = "day" | "week" | "month"

/** Local day range [start, end) of the span containing `ymd`, moved by `offset` spans. */
export function spanRange(span: Span, ymd: string, offset = 0): { start: string; end: string } {
  if (span === "day") {
    const s = addDays(ymd, offset)
    return { start: s, end: addDays(s, 1) }
  }
  if (span === "week") {
    const wd = (new Date(ymd + "T12:00:00Z").getUTCDay() + 6) % 7
    const s = addDays(ymd, -wd + 7 * offset)
    return { start: s, end: addDays(s, 7) }
  }
  const [y, m] = ymd.split("-").map(Number) as [number, number]
  const first = new Date(Date.UTC(y, m - 1 + offset, 1))
  const next = new Date(Date.UTC(y, m + offset, 1))
  return { start: first.toISOString().slice(0, 10), end: next.toISOString().slice(0, 10) }
}

const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
]

export function spanLabel(span: Span, start: string, end: string, today = localDate()): string {
  if (span === "day") return dayLabel(start, today)
  if (span === "week") {
    if (start <= today && today < end) return "This week"
    if (start <= addDays(today, -7) && addDays(today, -7) < end) return "Last week"
    return `${shortDay(start)} – ${shortDay(addDays(end, -1))}`
  }
  const [y, m] = start.split("-").map(Number) as [number, number]
  return MONTHS[m - 1] + (String(y) === today.slice(0, 4) ? "" : ` ${y}`)
}
