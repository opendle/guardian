import { Check, CornerDownRight, Reply, Send, X } from "lucide-react"
import { useState } from "react"
import { api, data } from "../api/client"
import type { Kid, KidMessage } from "../api/types"
import { ago } from "../lib/format"
import { useLive, useNow } from "../lib/live"
import { useMessageComposer } from "./MessageComposer"
import { useToast } from "./Toast"

export function KidMessageCard({
  kid,
  message,
  compact = false,
}: {
  kid: Kid
  message: KidMessage
  compact?: boolean
}) {
  const { setMessage } = useLive()
  const openComposer = useMessageComposer()
  const toast = useToast()
  const now = useNow(15_000)
  const [busy, setBusy] = useState(false)

  const dismiss = async () => {
    if (busy) return
    setBusy(true)
    setMessage(kid.id, null)
    try {
      await data(api.DELETE("/api/messages/{message_id}", { params: { path: { message_id: message.id } } }))
    } catch (e) {
      setMessage(kid.id, message)
      toast({ text: e instanceof Error ? e.message : "Could not dismiss", tone: "error" })
    } finally {
      setBusy(false)
    }
  }

  const reply = () => {
    openComposer({
      kidIds: [kid.id],
      replyTo: message.reply_body
        ? { kidId: kid.id, kidName: kid.name, kidColor: kid.color, body: message.reply_body }
        : undefined,
    })
  }

  if (message.status === "replied" && message.reply_body) {
    return (
      <div
        className={`kmsg replied${compact ? " compact" : ""}`}
        style={{ "--c": kid.color } as React.CSSProperties}
      >
        <div className="kmsg-body">
          <div className="kmsg-orig">
            <CornerDownRight size={13} aria-hidden />
            <span className="kmsg-orig-text">{message.body}</span>
            <span className="kmsg-time">{ago(message.replied_at ?? message.created_at, now)}</span>
          </div>
          <p className="kmsg-reply">{message.reply_body}</p>
        </div>
        <div className="kmsg-actions">
          <button type="button" className="btn sm primary" onClick={reply}>
            <Reply size={15} />
            Reply
          </button>
          <button
            type="button"
            className="icon-btn kmsg-close"
            aria-label="Dismiss message"
            onClick={() => void dismiss()}
            disabled={busy}
          >
            <X size={16} />
          </button>
        </div>
      </div>
    )
  }

  const ack = message.status === "acknowledged"
  const ts = ack ? (message.acknowledged_at ?? message.created_at) : message.created_at

  return (
    <div className={`kmsg${ack ? " ack" : ""}${compact ? " compact" : ""}`}>
      <span className={`kmsg-icon${ack ? " ack" : ""}`} aria-hidden>
        {ack ? <Check size={15} strokeWidth={2.6} /> : <Send size={14} />}
      </span>
      <div className="kmsg-body">
        <p className="kmsg-sent">{message.body}</p>
        <span className={`kmsg-meta${ack ? " ack" : ""}`}>
          {ack ? "Got it" : "Sent"} · {ago(ts, now)}
        </span>
      </div>
      <button
        type="button"
        className="icon-btn kmsg-close"
        aria-label="Dismiss message"
        onClick={() => void dismiss()}
        disabled={busy}
      >
        <X size={16} />
      </button>
    </div>
  )
}
