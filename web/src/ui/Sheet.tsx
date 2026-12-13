import { X } from "lucide-react"
import { useId, useLayoutEffect, useRef, type ReactNode } from "react"

/** Modal: bottom sheet on phones, centered dialog on wide screens. */
export function Sheet({
  open,
  onClose,
  title,
  children,
  wide,
  initialFocus,
}: {
  open: boolean
  onClose: () => void
  title: ReactNode
  children: ReactNode
  wide?: boolean
  initialFocus?: string
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const heading = useId()
  useLayoutEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) {
      // React's autoFocus runs while the dialog is still closed.
      if (initialFocus) d.querySelector(initialFocus)?.setAttribute("autofocus", "")
      d.showModal()
    }
    if (!open && d.open) d.close()
  }, [open, initialFocus])
  return (
    <dialog
      ref={ref}
      aria-labelledby={open ? heading : undefined}
      className={`sheet${wide ? " wide" : ""}`}
      onClose={onClose}
      onCancel={(e) => {
        e.preventDefault()
        onClose()
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose()
      }}
    >
      {open && (
        <div className="sheet-body">
          <header className="sheet-head">
            <h2 id={heading}>{title}</h2>
            <button className="icon-btn" onClick={onClose} aria-label="Close">
              <X size={20} />
            </button>
          </header>
          {children}
        </div>
      )}
    </dialog>
  )
}
