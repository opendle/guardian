import { createContext, useCallback, useContext, useState, type ReactNode } from "react"

interface Toast {
  id: number
  text: ReactNode
  action?: { label: string; run: () => void }
  tone?: "ok" | "error"
}

const Ctx = createContext<(t: Omit<Toast, "id">) => void>(() => {})

export function useToast() {
  return useContext(Ctx)
}

let seq = 0

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([])
  const push = useCallback((t: Omit<Toast, "id">) => {
    const id = ++seq
    setItems((xs) => [...xs.slice(-2), { ...t, id }])
    setTimeout(() => setItems((xs) => xs.filter((x) => x.id !== id)), t.action ? 8000 : 3500)
  }, [])
  return (
    <Ctx.Provider value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {items.map((t) => (
          <div key={t.id} className={`toast ${t.tone ?? ""}`}>
            <span>{t.text}</span>
            {t.action && (
              <button
                className="btn sm"
                onClick={() => {
                  t.action!.run()
                  setItems((xs) => xs.filter((x) => x.id !== t.id))
                }}
              >
                {t.action.label}
              </button>
            )}
          </div>
        ))}
      </div>
    </Ctx.Provider>
  )
}
