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

export function KidPicker({
  kids: kidList,
  selected,
  onChange,
}: {
  kids: Kid[]
  selected: string[]
  onChange: (selected: string[]) => void
}) {
  const allSelected = kidList.length > 0 && kidList.every((k) => selected.includes(k.id))
  const toggleKid = (id: string) => {
    onChange(selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id])
  }
  const toggleAll = () => {
    onChange(allSelected ? [] : kidList.map((k) => k.id))
  }

  return kidList.length > 1 ? (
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
  )
}
