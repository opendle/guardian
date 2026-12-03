import { useLayoutEffect, useRef, type TextareaHTMLAttributes } from "react"

type Props = Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "rows"> & { value: string }

/** Textarea that grows with its content. */
export function AutoTextarea({ className, value, ...rest }: Props) {
  const ref = useRef<HTMLTextAreaElement>(null)

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const fit = () => {
      el.style.height = "auto"
      el.style.height = `${el.scrollHeight + el.offsetHeight - el.clientHeight}px`
    }
    fit()
    // Width changes (rotation, sidebar) change the line count.
    let width = el.clientWidth
    const ro = new ResizeObserver(() => {
      if (el.clientWidth === width) return
      width = el.clientWidth
      fit()
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [value])

  return (
    <textarea
      ref={ref}
      rows={1}
      className={`textarea auto ${className ?? ""}`.trim()}
      value={value}
      {...rest}
    />
  )
}
