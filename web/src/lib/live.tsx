import { useQueryClient } from "@tanstack/react-query"
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react"
import { api, data } from "../api/client"
import { keys } from "../api/queries"
import type { KidLive, KidMessage, LiveMessageEvent, LiveRequestEvent, LiveSnapshot } from "../api/types"
import { subjectTitle } from "./subject"
import { useToast } from "../ui/Toast"
import { useNavigate } from "react-router"

export type LiveConn = "connecting" | "open" | "down"

interface LiveState {
  kids: KidLive[] | null
  conn: LiveConn
  /** Local ms when each kid's state arrived (for ticking timers). */
  at: Record<string, number>
  /** server_time - local time, in ms. */
  skew: number
  setAccess: (
    kidId: string,
    changes: { focus?: KidLive["kid"]["focus"]; unlocked?: KidLive["devices"] },
  ) => void
  /** Optimistically update one kid's active message in live state. */
  setMessage: (kidId: string, msg: KidMessage | null) => void
  /** Subscribe to live message events (replies, acks, dismissals). */
  onMessageEvent: (fn: (ev: LiveMessageEvent) => void) => () => void
}

const Ctx = createContext<LiveState>({
  kids: null,
  conn: "connecting",
  at: {},
  skew: 0,
  setAccess: () => {},
  setMessage: () => {},
  onMessageEvent: () => () => {},
})

export function useLive() {
  return useContext(Ctx)
}

function applyMessageEvent(prev: KidMessage | null | undefined, ev: LiveMessageEvent): KidMessage | null {
  if (ev.status === "dismissed") {
    return prev && prev.id !== ev.message_id ? prev : null
  }
  const base: KidMessage =
    prev && prev.id === ev.message_id
      ? prev
      : {
          id: ev.message_id,
          kid_id: ev.kid_id,
          sender_name: ev.sender_name,
          body: ev.body,
          status: "sent",
          reply_body: null,
          created_at: ev.at,
          acknowledged_at: null,
          replied_at: null,
        }
  if (ev.status === "acknowledged") {
    return { ...base, status: "acknowledged", acknowledged_at: ev.at }
  }
  if (ev.status === "replied") {
    return { ...base, status: "replied", reply_body: ev.reply_body ?? base.reply_body, replied_at: ev.at }
  }
  return { ...base, status: "sent", body: ev.body, sender_name: ev.sender_name }
}

export function LiveProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<Omit<LiveState, "setAccess" | "setMessage" | "onMessageEvent">>({
    kids: null,
    conn: "connecting",
    at: {},
    skew: 0,
  })
  const qc = useQueryClient()
  const toast = useToast()
  const nav = useNavigate()
  const toastRef = useRef(toast)
  const navRef = useRef(nav)
  const msgListeners = useRef(new Set<(ev: LiveMessageEvent) => void>())
  useEffect(() => {
    toastRef.current = toast
    navRef.current = nav
  })

  const setAccess = useCallback<LiveState["setAccess"]>((kidId, { focus, unlocked }) => {
    setState((s) => ({
      ...s,
      kids:
        s.kids?.map((x) => {
          if (x.kid.id !== kidId) return x
          return {
            ...x,
            kid: focus === undefined ? x.kid : { ...x.kid, focus },
            devices: unlocked
              ? x.devices.map((d) => ({
                  ...d,
                  unlocked_until: unlocked.find((u) => u.id === d.id)?.unlocked_until ?? null,
                }))
              : x.devices,
          }
        }) ?? null,
    }))
  }, [])

  const setMessage = useCallback((kidId: string, msg: KidMessage | null) => {
    setState((s) => ({
      ...s,
      kids: s.kids ? s.kids.map((x) => (x.kid.id === kidId ? { ...x, message: msg } : x)) : s.kids,
    }))
  }, [])

  const onMessageEvent = useCallback((fn: (ev: LiveMessageEvent) => void) => {
    msgListeners.current.add(fn)
    return () => {
      msgListeners.current.delete(fn)
    }
  }, [])

  useEffect(() => {
    const es = new EventSource("/api/live")
    es.onopen = () => setState((s) => ({ ...s, conn: "open" }))
    es.onerror = () => setState((s) => ({ ...s, conn: es.readyState === 2 ? "down" : "connecting" }))
    es.addEventListener("snapshot", (e) => {
      const snap = JSON.parse((e as MessageEvent).data) as LiveSnapshot
      const now = Date.now()
      setState({
        kids: snap.kids,
        conn: "open",
        at: Object.fromEntries(snap.kids.map((k) => [k.kid.id, now])),
        skew: new Date(snap.server_time).getTime() - now,
      })
      qc.setQueryData(keys.requests("pending"), snap.pending_requests)
    })
    es.addEventListener("activity", (e) => {
      const k = JSON.parse((e as MessageEvent).data) as KidLive
      setState((s) => {
        const kids = s.kids ?? []
        const has = kids.some((x) => x.kid.id === k.kid.id)
        return {
          ...s,
          kids: has ? kids.map((x) => (x.kid.id === k.kid.id ? k : x)) : [...kids, k],
          at: { ...s.at, [k.kid.id]: Date.now() },
        }
      })
      void qc.invalidateQueries({ queryKey: ["timeline", k.kid.id] })
      void qc.invalidateQueries({ queryKey: [...keys.challenges, k.kid.id] })
    })
    es.addEventListener("message", (e) => {
      const ev = JSON.parse((e as MessageEvent).data) as LiveMessageEvent
      setState((s) => ({
        ...s,
        kids: s.kids
          ? s.kids.map((x) =>
              x.kid.id === ev.kid_id ? { ...x, message: applyMessageEvent(x.message, ev) } : x,
            )
          : s.kids,
      }))
      for (const fn of msgListeners.current) fn(ev)
    })
    es.addEventListener("request", (e) => {
      const ev = JSON.parse((e as MessageEvent).data) as LiveRequestEvent
      void qc.invalidateQueries({ queryKey: ["requests"] })
      if (ev.status !== "pending") return
      void data(api.GET("/api/requests/{request_id}", { params: { path: { request_id: ev.request_id } } }))
        .then((r) => {
          const device = r.device_name || "this device"
          toastRef.current({
            text: (
              <>
                <b>{r.kid_name}</b>{" "}
                {r.subject.bundle_id === "guardian.unpair"
                  ? `asks to unpair ${device}`
                  : r.subject.bundle_id === "guardian.unlock"
                    ? `asks to unlock ${device}`
                    : `asks for ${subjectTitle(r.subject)}`}
              </>
            ),
            action: { label: "Review", run: () => navRef.current(`/requests/${r.id}`) },
          })
        })
        .catch(() => {})
    })
    es.addEventListener("alert", () => {
      void qc.invalidateQueries({ queryKey: ["devices"] })
    })
    return () => es.close()
  }, [qc])

  return <Ctx.Provider value={{ ...state, setAccess, setMessage, onMessageEvent }}>{children}</Ctx.Provider>
}

/** Re-render every second while mounted. */
export function useNow(intervalMs = 1000): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), intervalMs)
    return () => clearInterval(t)
  }, [intervalMs])
  return now
}
