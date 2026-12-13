import { ChevronRight, MessageCircle, Plus, Sparkles, UserRound } from "lucide-react"
import { useState } from "react"
import { Link } from "react-router"
import type { KidLive } from "../api/types"
import { ago, dur, timer } from "../lib/format"
import { useLive, useNow } from "../lib/live"
import { httpUrl, subjectTitle, subjectWhere, whereUrl } from "../lib/subject"
import { ActiveBlock, BlockButton } from "../ui/AccessControls"
import { Empty } from "../ui/controls"
import { ActionPill, DECISION_PAST } from "../ui/actions"
import { aiNote, Entry, entryKey } from "../ui/Entry"
import { KidAvatar } from "../ui/Kid"
import { KidMessageCard } from "../ui/KidMessage"
import { useMessageComposer } from "../ui/MessageComposer"
import { ExtLink } from "../ui/ExtLink"
import { SubjectIcon } from "../ui/SubjectIcon"
import { deviceState, protection } from "./status"

const PICK_KEY = "pc.live.kids"

function loadPick(): string[] {
  try {
    return JSON.parse(localStorage.getItem(PICK_KEY) ?? "[]") as string[]
  } catch {
    return []
  }
}

export function LivePage() {
  const { kids, conn } = useLive()
  const openComposer = useMessageComposer()
  const [pick, setPick] = useState<string[]>(loadPick)
  const save = (p: string[]) => {
    setPick(p)
    try {
      localStorage.setItem(PICK_KEY, JSON.stringify(p))
    } catch {
      /* private mode */
    }
  }
  const selected = pick.filter((id) => kids?.some((k) => k.kid.id === id))
  const shown = kids?.filter((k) => !selected.length || selected.includes(k.kid.id)) ?? []
  const toggle = (id: string) =>
    save(selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id])

  return (
    <>
      <header className="page-head live-head">
        <h1>Live</h1>
        <span className={`conn ${conn}`} title={conn === "open" ? "Connected" : "Reconnecting"}>
          <span className="pulse" />
          {conn !== "open" && "Reconnecting"}
        </span>
        {kids && kids.length > 0 && (
          <>
            <BlockButton kidIds={shown.map((k) => k.kid.id)} />
            <button
              type="button"
              className="btn sm primary"
              onClick={() => openComposer({ kidIds: shown.map((k) => k.kid.id) })}
            >
              <MessageCircle size={16} />
              Message
            </button>
          </>
        )}
      </header>
      {kids && kids.length > 1 && (
        <div className="chips live-pick" role="group" aria-label="Kids">
          <button className="chip" aria-pressed={!selected.length} onClick={() => save([])}>
            Everyone
          </button>
          {kids.map((k) => (
            <button
              key={k.kid.id}
              className="chip"
              aria-pressed={selected.includes(k.kid.id)}
              onClick={() => toggle(k.kid.id)}
            >
              <span className="dot" style={{ "--c": k.kid.color } as React.CSSProperties} />
              {k.kid.name}
            </button>
          ))}
        </div>
      )}
      {kids === null ? (
        <div className="live-grid">
          <div className="skeleton" style={{ height: 380 }} />
          <div className="skeleton" style={{ height: 380 }} />
        </div>
      ) : kids.length === 0 ? (
        <Empty icon={<UserRound size={40} />} title="No kids yet">
          <Link className="btn primary" to="/settings#kids">
            <Plus size={18} /> Add a kid
          </Link>
        </Empty>
      ) : (
        <div className={`live-grid n${shown.length}`}>
          {shown.map((k) => (
            <KidPanel key={k.kid.id} k={k} />
          ))}
        </div>
      )}
    </>
  )
}

function KidPanel({ k }: { k: KidLive }) {
  const { at } = useLive()
  const openComposer = useMessageComposer()
  const now = useNow()
  const p = protection(k.devices)
  const cur = k.current
  const elapsed = cur ? cur.seconds + Math.max(0, (now - (at[k.kid.id] ?? now)) / 1000) : 0
  const today = k.today_seconds + (cur ? elapsed - cur.seconds : 0)
  const where = cur && subjectWhere(cur.subject)
  const lastSeen = k.devices
    .map((d) => d.last_seen_at)
    .filter(Boolean)
    .sort()
    .at(-1)
  const isCur = (e: KidLive["recent"][number]) =>
    !!cur && e.type === "activity" && e.open && e.subject.key === cur.subject.key
  const recent = k.recent.filter((e) => !isCur(e))
  const curEntry = k.recent.find(isCur)
  const curDecision = curEntry?.type === "activity" ? curEntry.decision?.decision : undefined
  const curAi = curEntry?.type === "activity" ? aiNote(curEntry.decision) : null

  return (
    <article className="kpanel" style={{ "--c": k.kid.color } as React.CSSProperties}>
      <header className="kp-head">
        <Link to={`/kids/${k.kid.id}`} className="kp-name">
          <KidAvatar kid={k.kid} size={36} />
          <h2>{k.kid.name}</h2>
          <ChevronRight size={18} className="faint" />
        </Link>
        <span className="kp-today num" title="On screen today">
          {dur(today)}
        </span>
        <button
          type="button"
          className="icon-btn kp-msg"
          aria-label={`Message ${k.kid.name}`}
          title={`Message ${k.kid.name}`}
          onClick={() => openComposer({ kidIds: [k.kid.id] })}
        >
          <MessageCircle size={18} />
        </button>
      </header>

      {k.kid.focus && <ActiveBlock kid={k.kid} />}
      {cur ? (
        <div className="now">
          <SubjectIcon subject={cur.subject} size={56} />
          <div className="now-text">
            <p className="now-title">
              <ExtLink href={httpUrl(cur.subject.url)} className="url-link title-link">
                {subjectTitle(cur.subject)}
              </ExtLink>
            </p>
            {(where || cur.subject.groups?.length) && (
              <p className="now-where">
                {where &&
                  (whereUrl(cur.subject) ? (
                    <ExtLink href={whereUrl(cur.subject)}>{where}</ExtLink>
                  ) : (
                    <span>{where}</span>
                  ))}
                {cur.subject.groups?.map((g) => (
                  <span key={g.id} className="tag" style={{ "--c": g.color } as React.CSSProperties}>
                    {g.name}
                  </span>
                ))}
              </p>
            )}
            {curAi && (
              <p className="now-ai">
                <Sparkles size={13} aria-label="AI" />
                {curAi}
              </p>
            )}
          </div>
          <div className="now-foot">
            <span className="now-timer num" aria-label={`For ${dur(elapsed)}`}>
              {timer(elapsed)}
            </span>
            {curDecision && curDecision !== "allow" && (
              <ActionPill action={curDecision} label={DECISION_PAST[curDecision]} />
            )}
          </div>
        </div>
      ) : (
        <div className="now idle">
          <span className="now-idle">{p.tone === "ok" ? "Nothing on screen" : p.label}</span>
          {lastSeen && <span className="faint">{ago(lastSeen, now)}</span>}
        </div>
      )}

      {k.message && <KidMessageCard kid={k.kid} message={k.message} compact />}

      <ul className="kp-devices">
        {k.devices.length === 0 && (
          <li>
            <span className="dot tone-warn" />
            <Link to={`/kids/${k.kid.id}/devices`}>Add a device</Link>
          </li>
        )}
        {k.devices.map((d) => {
          const s = deviceState(d)
          return (
            <li key={d.id}>
              <span className={`dot tone-${s.tone}`} />
              <span className="dname">{d.name}</span>
              <span className={`dstate tone-${s.tone}`}>{s.label}</span>
            </li>
          )
        })}
      </ul>

      {recent.length > 0 && (
        <div className="kp-recent">
          {recent.slice(0, 7).map((e) => (
            <Entry key={entryKey(e)} e={e} compact />
          ))}
        </div>
      )}
    </article>
  )
}
