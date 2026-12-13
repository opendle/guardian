import { useQuery, useQueryClient } from "@tanstack/react-query"
import { Check, ChevronLeft, EyeOff, FolderPlus, PartyPopper, Undo2, X } from "lucide-react"
import { useRef, useState, type MouseEvent } from "react"
import { Link } from "react-router"
import { api, data } from "../api/client"
import { keys, useKids } from "../api/queries"
import type { Unknown } from "../api/types"
import { ago, dur } from "../lib/format"
import { httpUrl } from "../lib/subject"
import { ExtLink } from "../ui/ExtLink"
import { Empty, Segmented } from "../ui/controls"
import { GroupPicker } from "../ui/GroupPicker"
import { KidAvatar } from "../ui/Kid"
import { Sheet } from "../ui/Sheet"
import { HostIcon } from "../ui/SubjectIcon"
import { useToast } from "../ui/Toast"

type View = "new" | "ignored"
type Matcher = Unknown["matcher"]

/** All the data the server keeps (retention: 400 days). */
const DAYS = 400

const idOf = (u: Unknown) => u.matcher.kind + ":" + u.matcher.value

function UIcon({ u, size = 42 }: { u: Unknown; size?: number }) {
  const m = u.matcher
  if (m.kind === "process") return <HostIcon app={m.label} size={size} />
  if (m.kind === "app") return <HostIcon app={m.label} bundleId={m.value} size={size} />
  return <HostIcon host={m.kind === "domain" ? m.value : "www.youtube.com"} size={size} />
}

export function SortPage() {
  const [view, setView] = useState<View>("new")
  const q = useQuery({
    queryKey: [...keys.unknown, view],
    queryFn: () =>
      data(
        api.GET("/api/unknown", {
          params: { query: { days: DAYS, ignored: view === "ignored", limit: 500 } },
        }),
      ),
  })
  const kids = useKids()
  const qc = useQueryClient()
  const toast = useToast()
  const [open, setOpen] = useState<Unknown | null>(null)
  const [picking, setPicking] = useState<Matcher[] | null>(null)
  const [sel, setSel] = useState<Set<string>>(new Set())
  const [gone, setGone] = useState<Set<string>>(new Set())
  const anchor = useRef<number | null>(null)
  const items = (q.data ?? []).filter((u) => !gone.has(idOf(u)))
  const chosen = items.filter((u) => sel.has(idOf(u)))

  const switchView = (v: View) => {
    setView(v)
    setSel(new Set())
    setGone(new Set())
    anchor.current = null
  }

  /** Click: toggle. Shift-click: give the whole range from the last clicked row the same state. */
  const toggle = (i: number, ev: MouseEvent) => {
    const id = idOf(items[i]!)
    const on = !sel.has(id)
    const next = new Set(sel)
    const from = ev.shiftKey && anchor.current !== null ? Math.min(anchor.current, i) : i
    const to = ev.shiftKey && anchor.current !== null ? Math.max(anchor.current, i) : i
    for (let j = from; j <= to; j++) {
      const k = idOf(items[j]!)
      if (on) next.add(k)
      else next.delete(k)
    }
    anchor.current = i
    setSel(next)
  }

  const clear = () => {
    setSel(new Set())
    anchor.current = null
  }

  const hide = (ms: Matcher[]) => {
    setGone((g) => new Set([...g, ...ms.map((m) => m.kind + ":" + m.value)]))
    setSel((s) => new Set([...s].filter((k) => !ms.some((m) => m.kind + ":" + m.value === k))))
  }

  const setIgnored = async (ms: Matcher[], ignored: boolean, undo = true) => {
    const path = ignored ? "/api/unknown/ignore" : "/api/unknown/unignore"
    try {
      await data(api.POST(path, { body: { matchers: ms } }))
    } catch (e) {
      toast({ text: (e as Error).message, tone: "error" })
      return
    }
    hide(ms)
    void qc.invalidateQueries({ queryKey: keys.unknown })
    const what = ms.length === 1 ? ms[0]!.label : `${ms.length} items`
    toast({
      text: ignored ? `${what} ignored` : `${what} back to sort`,
      tone: "ok",
      action: undo
        ? {
            label: "Undo",
            run: () => {
              setGone((g) => new Set([...g].filter((k) => !ms.some((m) => m.kind + ":" + m.value === k))))
              void setIgnored(ms, !ignored, false)
            },
          }
        : undefined,
    })
  }

  const allOn = items.length > 0 && chosen.length === items.length
  const ignoredView = view === "ignored"

  return (
    <>
      <Link to="/rules" className="back">
        <ChevronLeft size={18} /> Rules
      </Link>
      <header className="page-head">
        <h1>Not in any group</h1>
      </header>
      <div className="sort-bar">
        <Segmented
          label="Show"
          value={view}
          onChange={switchView}
          options={[
            { value: "new", label: "To sort" },
            { value: "ignored", label: "Ignored" },
          ]}
        />
      </div>
      {q.isPending ? (
        <div className="skeleton" style={{ height: 400 }} />
      ) : items.length === 0 ? (
        ignoredView ? (
          <Empty icon={<EyeOff size={40} />} title="Nothing ignored" />
        ) : (
          <Empty icon={<PartyPopper size={40} />} title="All sorted" />
        )
      ) : (
        <div className={`list sort-list${sel.size ? " selecting" : ""}`}>
          {items.map((u, i) => {
            const id = idOf(u)
            const on = sel.has(id)
            const url =
              u.matcher.kind === "domain"
                ? `https://${u.matcher.value}/`
                : u.matcher.kind === "youtube_channel"
                  ? `https://www.youtube.com/channel/${encodeURIComponent(u.matcher.value)}`
                  : null
            return (
              <div key={id} className={`row sort-row${on ? " on" : ""}`}>
                <button
                  type="button"
                  className="sort-check"
                  role="checkbox"
                  aria-checked={on}
                  aria-label={u.matcher.label}
                  onMouseDown={(ev) => ev.shiftKey && ev.preventDefault()}
                  onClick={(ev) => toggle(i, ev)}
                >
                  <span className="box">{on && <Check size={14} strokeWidth={3} />}</span>
                </button>
                <div className="sort-open detail-row">
                  <button
                    type="button"
                    className="detail-target"
                    aria-label={u.matcher.label}
                    onMouseDown={(ev) => ev.shiftKey && ev.preventDefault()}
                    onClick={(ev) =>
                      sel.size || ev.shiftKey || ev.metaKey || ev.ctrlKey ? toggle(i, ev) : setOpen(u)
                    }
                  />
                  <UIcon u={u} />
                  <span className="grow">
                    <span className="title sort-title">
                      <span className="sort-name">
                        <ExtLink href={sel.size ? null : url}>{u.matcher.label}</ExtLink>
                      </span>
                      {u.matcher.kind === "youtube_channel" && <span className="kind-word">channel</span>}
                    </span>
                    <span className="sub">
                      {u.example ? (
                        <ExtLink href={sel.size ? null : httpUrl(u.example_url)}>{u.example}</ExtLink>
                      ) : (
                        ago(u.last_seen_at)
                      )}
                    </span>
                  </span>
                  <span className="sort-meta">
                    <span className="num">{dur(u.seconds)}</span>
                    <span className="sort-sub">
                      <span className="sort-kids">
                        {u.kid_ids.map((kid) => {
                          const k = kids.data?.find((x) => x.id === kid)
                          return k ? <KidAvatar key={kid} kid={k} size={18} /> : null
                        })}
                      </span>
                      <span className="sort-visits num">
                        {u.visits} {u.visits === 1 ? "visit" : "visits"}
                      </span>
                    </span>
                  </span>
                </div>
              </div>
            )
          })}
        </div>
      )}

      {chosen.length > 0 && (
        <div className="savebar sort-actions" role="toolbar" aria-label="Selection">
          <button
            type="button"
            className="sort-check"
            role="checkbox"
            aria-checked={allOn ? true : "mixed"}
            aria-label="Select all"
            onClick={() => (allOn ? clear() : setSel(new Set(items.map(idOf))))}
          >
            <span className="box">
              {allOn ? <Check size={14} strokeWidth={3} /> : <span className="dash" />}
            </span>
          </button>
          <span className="sort-count num">{chosen.length}</span>
          <span className="grow" />
          <button
            className="btn"
            onClick={() =>
              void setIgnored(
                chosen.map((u) => u.matcher),
                !ignoredView,
              )
            }
          >
            {ignoredView ? <Undo2 size={16} /> : <EyeOff size={16} />}
            {ignoredView ? "Restore" : "Ignore"}
          </button>
          <button className="btn primary" onClick={() => setPicking(chosen.map((u) => u.matcher))}>
            <FolderPlus size={16} /> Add to group
          </button>
          <button className="icon-btn" aria-label="Clear selection" onClick={clear}>
            <X size={18} />
          </button>
        </div>
      )}

      <Sheet open={!!open} onClose={() => setOpen(null)} title={open?.matcher.label ?? ""}>
        {open && (
          <>
            <GroupPicker
              matcher={{ kind: open.matcher.kind, value: open.matcher.value, label: open.matcher.label }}
              onDone={() => {
                hide([open.matcher])
                setOpen(null)
              }}
            />
            <div className="sort-sheet-foot">
              <button
                className="btn"
                onClick={() => {
                  void setIgnored([open.matcher], !ignoredView)
                  setOpen(null)
                }}
              >
                {ignoredView ? <Undo2 size={16} /> : <EyeOff size={16} />}
                {ignoredView ? "Restore" : "Ignore"}
              </button>
            </div>
          </>
        )}
      </Sheet>
      <Sheet
        open={!!picking}
        onClose={() => setPicking(null)}
        title={picking ? `${picking.length} ${picking.length === 1 ? "item" : "items"}` : ""}
      >
        {picking && (
          <GroupPicker
            matchers={picking.map((m) => ({ kind: m.kind, value: m.value, label: m.label }))}
            onDone={() => {
              hide(picking)
              setPicking(null)
            }}
          />
        )}
      </Sheet>
    </>
  )
}
