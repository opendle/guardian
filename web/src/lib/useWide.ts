import { useEffect, useState } from "react"

/** True while the viewport is at least `px` wide. */
export function useWide(px: number): boolean {
  const q = `(min-width: ${px}px)`
  const [wide, setWide] = useState(() => matchMedia(q).matches)
  useEffect(() => {
    const m = matchMedia(q)
    const on = () => setWide(m.matches)
    on()
    m.addEventListener("change", on)
    return () => m.removeEventListener("change", on)
  }, [q])
  return wide
}
