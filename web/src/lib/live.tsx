import { useQueryClient } from "@tanstack/react-query"
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react"
import { api, data } from "../api/client"
import { keys } from "../api/queries"
import type { KidLive, LiveRequestEvent, LiveSnapshot } from "../api/types"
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
}

const Ctx = createContext<LiveState>({ kids: null, conn: "connecting", at: {}, skew: 0 })

export function useLive() {
  return useContext(Ctx)
}

export function LiveProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<LiveState>({ kids: null, conn: "connecting", at: {}, skew: 0 })
  const qc = useQueryClient()
  const toast = useToast()
  const nav = useNavigate()
  const toastRef = useRef(toast)
  const navRef = useRef(nav)
  useEffect(() => {
    toastRef.current = toast
    navRef.current = nav
  })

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

  return <Ctx.Provider value={state}>{children}</Ctx.Provider>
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
