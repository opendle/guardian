import type { Kid } from "../api/types"

export function KidAvatar({ kid, size = 32 }: { kid: Pick<Kid, "name" | "color">; size?: number }) {
  return (
    <span
      className="kid-avatar"
      style={{ "--c": kid.color, width: size, height: size, fontSize: size * 0.46 } as React.CSSProperties}
      aria-hidden
    >
      {kid.name.slice(0, 1).toUpperCase()}
    </span>
  )
}
