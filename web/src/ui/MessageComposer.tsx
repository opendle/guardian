import { Send } from "lucide-react"
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react"
import { api, data } from "../api/client"
import { useLive } from "../lib/live"
import { AutoTextarea } from "./AutoTextarea"
import { KidAvatar } from "./Kid"
import { Sheet } from "./Sheet"
import { useToast } from "./Toast"

export interface ReplyContext {
  kidId: string
  kidName: string
  kidColor: string
  body: string
}

export interface ComposeOptions {
  kidIds?: string[]
  replyTo?: ReplyContext
}

const Ctx = createContext<(opts?: ComposeOptions) => void>(() => {})

export function useMessageComposer() {
  return useContext(Ctx)
}

export function MessageComposerProvider({ children }: { children: ReactNode }) {
  const { kids, setMessage, onMessageEvent } = useLive()
  const toast = useToast()
  const [open, setOpen] = useState(false)
  const [selected, setSelected] = useState<string[]>([])
  const [replyTo, setReplyTo] = useState<ReplyContext | null>(null)
  const [body, setBody] = useState("")
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState("")

  const kidList = kids?.map((k) => k.kid) ?? []
  const kidsRef = useRef(kidList)
  useEffect(() => {
    kidsRef.current = kidList
  })

  const openComposer = useCallback((opts?: ComposeOptions) => {
    const allIds = kidsRef.current.map((k) => k.id)
    const initial =
      opts?.kidIds && opts.kidIds.length > 0 ? opts.kidIds.filter((id) => allIds.includes(id)) : allIds
    setSelected(initial.length > 0 ? initial : allIds)
    setReplyTo(opts?.replyTo ?? null)
    setBody("")
    setErr("")
    setBusy(false)
    setOpen(true)
  }, [])

  const openRef = useRef(openComposer)
  const toastRef = useRef(toast)
  useEffect(() => {
    openRef.current = openComposer
    toastRef.current = toast
  })

  useEffect(() => {
    return onMessageEvent((ev) => {
      if (ev.status !== "replied" || !ev.reply_body) return
      const kid = kidsRef.current.find((k) => k.id === ev.kid_id)
      const replyBody = ev.reply_body
      toastRef.current({
        text: (
          <>
            <b>{ev.kid_name}</b>: {replyBody}
          </>
        ),
        action: {
          label: "Reply",
          run: () =>
            openRef.current({
              kidIds: [ev.kid_id],
              replyTo: {
                kidId: ev.kid_id,
                kidName: ev.kid_name,
                kidColor: kid?.color ?? "var(--ink)",
                body: replyBody,
              },
            }),
        },
      })
    })
  }, [onMessageEvent])

  const allSelected = kidList.length > 0 && selected.length === kidList.length
  const toggleKid = (id: string) => {
    setSelected((xs) => (xs.includes(id) ? xs.filter((x) => x !== id) : [...xs, id]))
  }
  const toggleAll = () => {
    setSelected(allSelected ? [] : kidList.map((k) => k.id))
  }

  const trimmed = body.trim()
  const canSend = !busy && selected.length > 0 && trimmed.length > 0

  const selectedKids = kidList.filter((k) => selected.includes(k.id))
  const sendLabel =
    selectedKids.length === 0
      ? "Send"
      : selectedKids.length === 1
        ? `Send to ${selectedKids[0]!.name}`
        : selectedKids.length === kidList.length && kidList.length > 1
          ? "Send to everyone"
          : `Send to ${selectedKids.length} kids`

  const sentToast = () => {
    if (selectedKids.length === 1) return `Sent to ${selectedKids[0]!.name}`
    if (selectedKids.length === kidList.length && kidList.length > 1) return "Sent to everyone"
    if (selectedKids.length === 2) return `Sent to ${selectedKids[0]!.name} and ${selectedKids[1]!.name}`
    return `Sent to ${selectedKids.length} kids`
  }

  const submit = async () => {
    if (!canSend) return
    setBusy(true)
    setErr("")
    try {
      const created = await data(api.POST("/api/messages", { body: { kid_ids: selected, body: trimmed } }))
      for (const m of created) setMessage(m.kid_id, m)
      setOpen(false)
      toast({ text: sentToast() })
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not send")
    } finally {
      setBusy(false)
    }
  }

  const showQuote = replyTo && selected.includes(replyTo.kidId)
  const title = showQuote && selected.length === 1 ? `Reply to ${replyTo.kidName}` : "Message"

  return (
    <Ctx.Provider value={openComposer}>
      {children}
      <Sheet open={open} onClose={() => setOpen(false)} title={title} initialFocus="textarea">
        <form
          className="form msg-form"
          onSubmit={(e) => {
            e.preventDefault()
            void submit()
          }}
        >
          {kidList.length > 1 ? (
            <div className="chips msg-picks" role="group" aria-label="Recipients">
              <button type="button" className="chip" aria-pressed={allSelected} onClick={toggleAll}>
                Everyone
              </button>
              {kidList.map((k) => (
                <button
                  key={k.id}
                  type="button"
                  className="chip"
                  aria-pressed={selected.includes(k.id)}
                  onClick={() => toggleKid(k.id)}
                >
                  <span className="dot" style={{ "--c": k.color } as React.CSSProperties} />
                  {k.name}
                </button>
              ))}
            </div>
          ) : (
            kidList[0] && (
              <div className="msg-one">
                <KidAvatar kid={kidList[0]} size={24} />
                <span>{kidList[0].name}</span>
              </div>
            )
          )}

          {showQuote && (
            <div className="msg-quote" style={{ "--c": replyTo.kidColor } as React.CSSProperties}>
              <span className="msg-quote-who">{replyTo.kidName}</span>
              <p className="msg-quote-body">{replyTo.body}</p>
            </div>
          )}

          <div className="field">
            <AutoTextarea
              className="msg-input"
              aria-label="Message"
              placeholder="Write a message…"
              maxLength={500}
              value={body}
              onChange={(e) => setBody(e.target.value)}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                  e.preventDefault()
                  void submit()
                }
              }}
            />
            {body.length >= 420 && <span className="msg-count num">{500 - body.length}</span>}
          </div>

          {err && <p className="error-line">{err}</p>}

          <div className="form-actions">
            <button type="submit" className="btn primary block" disabled={!canSend}>
              <Send size={17} />
              {sendLabel}
            </button>
          </div>
        </form>
      </Sheet>
    </Ctx.Provider>
  )
}
