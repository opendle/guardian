import { useMutation } from "@tanstack/react-query"
import { Search } from "lucide-react"
import { useState } from "react"
import { api, data } from "../api/client"
import type { Group, Kid, Trace } from "../api/types"
import { parseTarget } from "../lib/subject"
import { Segmented } from "./controls"
import { Explain } from "./Explain"

/** Paste a URL (or an app) and see the decision for a kid now, with the AI reason. Nothing is logged. */
export function DecisionCheck({
  kids,
  groups,
  kidId: fixedKid,
}: {
  kids: Kid[]
  groups: Group[]
  kidId?: string
}) {
  const [kidId, setKidId] = useState<string | null>(null)
  const kid = fixedKid ?? kidId ?? kids[0]?.id
  const [kind, setKind] = useState<"web" | "app">("web")
  const [text, setText] = useState("")
  const apps = groups.flatMap((g) =>
    g.matchers.filter((m) => (m.kind === "app" && !m.value.endsWith("*")) || m.kind === "process"),
  )
  const run = useMutation({
    mutationFn: async () => {
      const subject = parseTarget(
        kind === "app" ? (apps.find((a) => a.label === text)?.value ?? text) : text,
        kind,
      )
      if (!subject || !kid) throw new Error(kind === "web" ? "Type a website address." : "Type an app.")
      return data(
        api.POST("/api/kids/{kid_id}/preview", { params: { path: { kid_id: kid } }, body: { subject } }),
      )
    },
  })
  return (
    <section className="preview" aria-label="Check a decision">
      <form
        className="preview-form"
        onSubmit={(e) => {
          e.preventDefault()
          run.mutate()
        }}
      >
        <div className="preview-top">
          {!fixedKid && kids.length > 1 && (
            <div className="chips">
              {kids.map((k) => (
                <button
                  key={k.id}
                  type="button"
                  className="chip sm"
                  aria-pressed={k.id === kid}
                  onClick={() => {
                    setKidId(k.id)
                    run.reset()
                  }}
                >
                  <span className="dot" style={{ "--c": k.color } as React.CSSProperties} />
                  {k.name}
                </button>
              ))}
            </div>
          )}
          <Segmented
            label="Kind"
            value={kind}
            onChange={(v) => {
              setKind(v)
              setText("")
              run.reset()
            }}
            options={[
              { value: "web", label: "Website" },
              { value: "app", label: "App" },
            ]}
          />
        </div>
        <div className="preview-input">
          <div className="search">
            <Search size={18} />
            <input
              className="input"
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={kind === "web" ? "youtube.com" : "Minecraft"}
              aria-label={kind === "web" ? "Website" : "App"}
              list={kind === "app" ? "known-apps" : undefined}
              autoCapitalize="off"
              autoCorrect="off"
              spellCheck={false}
              inputMode={kind === "web" ? "url" : "text"}
            />
            <button className="btn primary sm" disabled={!text.trim() || run.isPending}>
              {run.isPending ? "…" : "Check"}
            </button>
          </div>
          <datalist id="known-apps">
            {apps.map((a) => (
              <option key={a.id} value={a.label ?? a.value} />
            ))}
          </datalist>
        </div>
      </form>
      {run.error && <p className="error-line">{run.error.message}</p>}
      {run.data && (
        <div className="check-subject">
          <p className="cs-title">{run.data.title}</p>
          {run.data.channel && <p className="cs-where">{run.data.channel}</p>}
        </div>
      )}
      {run.data && (
        <Explain
          decision={run.data.decision}
          source={run.data.source}
          reason={run.data.reason}
          note={run.data.parent_note}
          trace={run.data.trace as Trace}
          groups={groups}
          pending={run.data.llm_pending}
        />
      )}
    </section>
  )
}
