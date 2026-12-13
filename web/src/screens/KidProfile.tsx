import { useQueryClient } from "@tanstack/react-query"
import { Check, Trash2 } from "lucide-react"
import { useState } from "react"
import { useNavigate } from "react-router"
import { api, data } from "../api/client"
import { keys } from "../api/queries"
import type { Kid } from "../api/types"
import { localDate } from "../lib/format"
import { useToast } from "../ui/Toast"
import { AutoTextarea } from "../ui/AutoTextarea"

export const KID_COLORS = [
  "#ff6b6b",
  "#f59f00",
  "#40c057",
  "#22b8cf",
  "#4dabf7",
  "#7950f2",
  "#e64980",
  "#868e96",
]

export function KidForm({
  value,
  onChange,
}: {
  value: { name: string; birthdate: string; color: string; instructions?: string; learned_summary?: string }
  onChange: (
    v: Partial<{
      name: string
      birthdate: string
      color: string
      instructions: string
      learned_summary: string
    }>,
  ) => void
}) {
  return (
    <>
      <div className="field">
        <label htmlFor="kid-name">Name</label>
        <input
          id="kid-name"
          className="input big"
          value={value.name}
          onChange={(e) => onChange({ name: e.target.value })}
          required
        />
      </div>
      <div className="field">
        <label htmlFor="kid-birth">Birthdate</label>
        <input
          id="kid-birth"
          type="date"
          className="input"
          max={localDate()}
          value={value.birthdate}
          onChange={(e) => onChange({ birthdate: e.target.value })}
        />
      </div>
      <div className="field">
        <span className="label">Color</span>
        <div className="swatches" role="radiogroup" aria-label="Color">
          {KID_COLORS.map((c) => (
            <button
              key={c}
              type="button"
              role="radio"
              aria-checked={value.color.toLowerCase() === c}
              aria-label={c}
              className="swatch"
              style={{ "--c": c } as React.CSSProperties}
              onClick={() => onChange({ color: c })}
            >
              {value.color.toLowerCase() === c && <Check size={16} strokeWidth={3} />}
            </button>
          ))}
        </div>
      </div>
      {value.instructions !== undefined && (
        <div className="field">
          <label htmlFor="kid-instr">Instructions for the AI</label>
          <AutoTextarea
            id="kid-instr"
            value={value.instructions}
            onChange={(e) => onChange({ instructions: e.target.value })}
          />
        </div>
      )}
      {value.learned_summary !== undefined && (
        <div className="field">
          <label htmlFor="kid-learned">AI preferences from comments</label>
          <AutoTextarea
            id="kid-learned"
            placeholder="None yet"
            value={value.learned_summary}
            onChange={(e) => onChange({ learned_summary: e.target.value })}
          />
        </div>
      )}
    </>
  )
}

export function KidProfile({ kid }: { kid: Kid }) {
  const init = {
    name: kid.name,
    birthdate: kid.birthdate ?? "",
    color: kid.color,
    instructions: kid.instructions,
    learned_summary: kid.learned_summary,
  }
  const [v, setV] = useState(init)
  const [busy, setBusy] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const qc = useQueryClient()
  const toast = useToast()
  const nav = useNavigate()
  const dirty = JSON.stringify(v) !== JSON.stringify(init)

  const save = async () => {
    setBusy(true)
    try {
      const k = await data(
        api.PATCH("/api/kids/{kid_id}", {
          params: { path: { kid_id: kid.id } },
          body: { ...v, birthdate: v.birthdate || null },
        }),
      )
      qc.setQueryData(keys.kid(kid.id), k)
      void qc.invalidateQueries({ queryKey: keys.kids })
      toast({ text: "Saved", tone: "ok" })
    } catch (e) {
      toast({ text: (e as Error).message, tone: "error" })
    } finally {
      setBusy(false)
    }
  }
  const remove = async () => {
    await data(api.DELETE("/api/kids/{kid_id}", { params: { path: { kid_id: kid.id } } }))
    void qc.invalidateQueries({ queryKey: keys.kids })
    nav("/", { replace: true })
  }

  return (
    <form
      className="form profile"
      onSubmit={(e) => {
        e.preventDefault()
        void save()
      }}
    >
      <KidForm value={v} onChange={(p) => setV({ ...v, ...p })} />
      <div className="form-actions">
        <button className="btn primary" disabled={!dirty || busy || !v.name.trim()}>
          Save
        </button>
        {dirty && (
          <button type="button" className="btn ghost" onClick={() => setV(init)}>
            Discard
          </button>
        )}
        <button
          type="button"
          className="btn danger push-end"
          onClick={() => (confirm ? void remove() : setConfirm(true))}
        >
          <Trash2 size={18} />
          {confirm ? `Delete ${kid.name} and all history` : "Delete"}
        </button>
      </div>
    </form>
  )
}
