import { useQuery, useQueryClient } from "@tanstack/react-query"
import { Check, Copy, KeyRound, Laptop, LockOpen, Pencil, Plus, Tablet, Trash2 } from "lucide-react"
import { useEffect, useState } from "react"
import { useLocation } from "react-router"
import { api, data } from "../api/client"
import { keys, useDevices } from "../api/queries"
import type { Device, Pairing, Platform } from "../api/types"
import { formatRelease, isOutdated, type Release } from "../lib/appcast"
import { ago, clock, minutesLabel, timer } from "../lib/format"
import { useNow } from "../lib/live"
import { Empty, Segmented } from "../ui/controls"
import { ALERT_TEXT } from "../ui/Entry"
import { Sheet } from "../ui/Sheet"
import { useToast } from "../ui/Toast"
import { useLatestRelease } from "./Install"
import { deviceState, isIPad, isMac, platformExtensionLabel, platformOsLabel } from "./status"

export function KidDevices({ kidId }: { kidId: string }) {
  const devices = useDevices(kidId)
  const rel = useLatestRelease()
  const [adding, setAdding] = useState(false)
  const [pairing, setPairing] = useState<Pairing | null>(null)
  const [editing, setEditing] = useState<Device | null>(null)
  const [unlocking, setUnlocking] = useState(false)
  const hash = useLocation().hash.slice(1)
  const paired = devices.data?.some((d) => d.paired_at && d.status !== "revoked" && d.status !== "unpaired")

  return (
    <>
      {devices.isPending ? (
        <div className="skeleton" style={{ height: 160 }} />
      ) : devices.data?.length ? (
        <div className="devices">
          {devices.data.map((d) => (
            <DeviceCard
              key={d.id}
              d={d}
              latest={rel.data}
              focused={d.id === hash}
              onCode={setPairing}
              onEdit={() => setEditing(d)}
            />
          ))}
        </div>
      ) : (
        <Empty icon={<Laptop size={40} />} title="No device" />
      )}
      <div className="devices-add">
        <button className="btn primary" onClick={() => setAdding(true)}>
          <Plus size={18} /> Add device
        </button>
        {paired && (
          <button className="btn" onClick={() => setUnlocking(true)}>
            <LockOpen size={18} /> Unlock code
          </button>
        )}
      </div>
      <UnlockSheet
        key={String(unlocking)}
        kidId={kidId}
        open={unlocking}
        onClose={() => setUnlocking(false)}
      />
      <AddDevice
        kidId={kidId}
        open={adding}
        onClose={() => setAdding(false)}
        onCreated={(p) => {
          setAdding(false)
          setPairing(p)
        }}
      />
      <PairingSheet
        key={pairing ? `${pairing.device.id}:${pairing.expires_at}` : "none"}
        pairing={pairing}
        onClose={() => setPairing(null)}
      />
      <EditDevice key={editing?.id ?? "none"} device={editing} onClose={() => setEditing(null)} />
    </>
  )
}

function DeviceCard({
  d,
  latest,
  focused,
  onCode,
  onEdit,
}: {
  d: Device
  latest?: Release | null
  focused: boolean
  onCode: (p: Pairing) => void
  onEdit: () => void
}) {
  const s = deviceState(d)
  const toast = useToast()
  const qc = useQueryClient()
  const alerts = d.open_alerts
  const newCode = async () => {
    try {
      const p = await data(
        api.POST("/api/devices/{device_id}/pairing-code", { params: { path: { device_id: d.id } } }),
      )
      qc.setQueryData(keys.device(p.device.id), p.device)
      void qc.invalidateQueries({ queryKey: ["devices"] })
      onCode(p)
    } catch (e) {
      toast({ text: (e as Error).message, tone: "error" })
    }
  }
  const facts: [string, string | null | undefined][] = [
    ["Last seen", d.last_seen_at ? ago(d.last_seen_at) : null],
    [
      platformExtensionLabel(d),
      d.extension.status === "ok"
        ? (d.extension.version ?? "OK")
        : d.extension.status === "missing"
          ? "Missing"
          : null,
    ],
    ["App", d.client_version],
    [platformOsLabel(d), d.os_version],
    ["Model", d.hardware_model],
  ]
  const outdated = isMac(d) && isOutdated(d.client_version, latest)
  const visibleFacts = facts.filter(([, v]) => v)
  return (
    <article
      id={d.id}
      className={`device${focused ? " focused" : ""}`}
      ref={(el) => {
        if (focused && el) el.scrollIntoView({ block: "center" })
      }}
    >
      <header className="device-head">
        <span className={`device-icon tone-${s.tone}`}>
          {isIPad(d) ? <Tablet size={22} /> : <Laptop size={22} />}
        </span>
        <div className="grow">
          <h2>{d.name}</h2>
          <span className={`dstate tone-${s.tone}`}>
            <span className={`dot tone-${s.tone}`} />
            {s.label}
          </span>
        </div>
        <button className="icon-btn" onClick={onEdit} aria-label="Rename or remove">
          <Pencil size={18} />
        </button>
      </header>
      {alerts.length > 0 && (
        <ul className="device-alerts">
          {alerts.map((a) => (
            <li key={a.id}>
              {ALERT_TEXT[a.kind] ?? a.kind}
              <span className="num">since {clock(a.opened_at)}</span>
            </li>
          ))}
        </ul>
      )}
      {visibleFacts.length > 0 && (
        <dl className="facts">
          {visibleFacts.map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd className="num">
                {v}
                {k === "App" && outdated && latest && (
                  <span className="device-update">→ {formatRelease(latest)}</span>
                )}
              </dd>
            </div>
          ))}
        </dl>
      )}
      {(d.status === "pairing" || d.status === "unpaired") && (
        <button className="btn" onClick={newCode}>
          <KeyRound size={18} /> New pairing code
        </button>
      )}
    </article>
  )
}

const UNLOCK_MINUTES = [15, 30, 60, 120]

/** One-time code: entered on a device, it turns off protection on that device. */
function UnlockSheet({ kidId, open, onClose }: { kidId: string; open: boolean; onClose: () => void }) {
  const now = useNow()
  const toast = useToast()
  const [busy, setBusy] = useState<number | null>(null)
  const [out, setOut] = useState<{ code: string; minutes: number; expires_at: string } | null>(null)
  const create = async (minutes: number) => {
    setBusy(minutes)
    try {
      setOut(
        await data(
          api.POST("/api/kids/{kid_id}/unlock-codes", {
            params: { path: { kid_id: kidId } },
            body: { minutes },
          }),
        ),
      )
    } catch (err) {
      toast({ text: (err as Error).message, tone: "error" })
    } finally {
      setBusy(null)
    }
  }
  const left = out ? (new Date(out.expires_at).getTime() - now) / 1000 : 0
  return (
    <Sheet open={open} onClose={onClose} title="Unlock code">
      {out ? (
        <div className="pairing">
          <div className={`pair-code${left <= 0 ? " expired" : ""}`} data-testid="unlock-code">
            <span className="pc-label">Unlocks for {minutesLabel(out.minutes)}</span>
            <span className="pc-value">{out.code.replace(/^(\d{3})(\d{3})$/, "$1 $2")}</span>
            <span className="pc-exp num">{left > 0 ? timer(left) : "Expired"}</span>
          </div>
          <p className="muted">Enter in Guardian on the Mac or iPad.</p>
        </div>
      ) : (
        <div className="unlock-durations" role="group" aria-label="Unlock for">
          {UNLOCK_MINUTES.map((m) => (
            <button key={m} className="btn big" disabled={busy !== null} onClick={() => void create(m)}>
              {minutesLabel(m)}
            </button>
          ))}
        </div>
      )}
    </Sheet>
  )
}

function AddDevice({
  kidId,
  open,
  onClose,
  onCreated,
}: {
  kidId: string
  open: boolean
  onClose: () => void
  onCreated: (p: Pairing) => void
}) {
  const [name, setName] = useState("")
  const [platform, setPlatform] = useState<Platform>("macos")
  const [busy, setBusy] = useState(false)
  const qc = useQueryClient()
  const toast = useToast()
  return (
    <Sheet open={open} onClose={onClose} title="Add device" initialFocus="#dev-name">
      <form
        className="form"
        onSubmit={async (e) => {
          e.preventDefault()
          setBusy(true)
          try {
            const p = await data(
              api.POST("/api/kids/{kid_id}/devices", {
                params: { path: { kid_id: kidId } },
                body: { name: name.trim(), platform },
              }),
            )
            qc.setQueryData(keys.device(p.device.id), p.device)
            void qc.invalidateQueries({ queryKey: ["devices"] })
            setName("")
            setPlatform("macos")
            onCreated(p)
          } catch (err) {
            toast({ text: (err as Error).message, tone: "error" })
          } finally {
            setBusy(false)
          }
        }}
      >
        <Segmented
          label="Platform"
          value={platform}
          onChange={setPlatform}
          options={[
            { value: "macos", label: "Mac" },
            { value: "ipados", label: "iPad" },
          ]}
        />
        <div className="field">
          <label htmlFor="dev-name">Device name</label>
          <input
            id="dev-name"
            className="input big"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={platform === "ipados" ? "iPad" : "MacBook Air"}
            required
          />
        </div>
        <button className="btn primary big" disabled={busy || !name.trim()}>
          Get pairing code
        </button>
      </form>
    </Sheet>
  )
}

function PairingSheet({ pairing, onClose }: { pairing: Pairing | null; onClose: () => void }) {
  const now = useNow()
  const id = pairing?.device.id
  const isPaired = (d: Device | undefined) =>
    Boolean(
      pairing &&
      d &&
      d.status !== "pairing" &&
      d.status !== "unpaired" &&
      d.status !== "revoked" &&
      d.paired_at &&
      d.pairing_expires_at !== pairing.expires_at,
    )
  const dev = useQuery({
    queryKey: keys.device(id ?? ""),
    queryFn: () => data(api.GET("/api/devices/{device_id}", { params: { path: { device_id: id! } } })),
    enabled: !!id,
    initialData: pairing?.device,
    refetchInterval: (q) => (isPaired(q.state.data) ? false : 3000),
  })
  const qc = useQueryClient()
  const paired = isPaired(dev.data)
  useEffect(() => {
    if (paired) void qc.invalidateQueries({ queryKey: ["devices"] })
  }, [paired, qc])
  const left = pairing ? (new Date(pairing.expires_at).getTime() - now) / 1000 : 0
  const code = pairing ? pairing.code.replace(/^(.{4})(.{4})$/, "$1-$2") : ""
  return (
    <Sheet open={!!pairing} onClose={onClose} title={pairing?.device.name ?? ""}>
      {pairing &&
        (paired ? (
          <div className="paired">
            <span className="paired-icon">
              <Check size={32} strokeWidth={3} />
            </span>
            <h2>Paired</h2>
            <button className="btn primary big" onClick={onClose}>
              Done
            </button>
          </div>
        ) : (
          <div className="pairing">
            <Copyable label="Server" value={location.origin} />
            <div className={`pair-code${left <= 0 ? " expired" : ""}`} data-testid="pairing-code">
              <span className="pc-label">Code</span>
              <span className="pc-value">{code}</span>
              <span className="pc-exp num">{left > 0 ? timer(left) : "Expired"}</span>
            </div>
          </div>
        ))}
    </Sheet>
  )
}

export function Copyable({ label, value }: { label: string; value: string }) {
  const [done, setDone] = useState(false)
  return (
    <div className="copyable">
      <span className="pc-label">{label}</span>
      <span className="cp-value">{value}</span>
      <button
        className="icon-btn"
        aria-label={`Copy ${label}`}
        onClick={async () => {
          await navigator.clipboard?.writeText(value).catch(() => {})
          setDone(true)
          setTimeout(() => setDone(false), 1500)
        }}
      >
        {done ? <Check size={18} /> : <Copy size={18} />}
      </button>
    </div>
  )
}

function EditDevice({ device, onClose }: { device: Device | null; onClose: () => void }) {
  const [name, setName] = useState(device?.name ?? "")
  const [confirm, setConfirm] = useState(false)
  const qc = useQueryClient()
  const toast = useToast()
  if (!device) return <Sheet open={false} onClose={onClose} title="" children={null} />
  const save = async () => {
    await data(
      api.PATCH("/api/devices/{device_id}", { params: { path: { device_id: device.id } }, body: { name } }),
    )
    void qc.invalidateQueries({ queryKey: ["devices"] })
    onClose()
  }
  const remove = async () => {
    await data(api.DELETE("/api/devices/{device_id}", { params: { path: { device_id: device.id } } }))
    void qc.invalidateQueries({ queryKey: ["devices"] })
    toast({ text: `${device.name} removed`, tone: "ok" })
    onClose()
  }
  return (
    <Sheet open onClose={onClose} title={device.name} initialFocus="#dev-rename">
      <form
        className="form"
        onSubmit={(e) => {
          e.preventDefault()
          void save()
        }}
      >
        <div className="field">
          <label htmlFor="dev-rename">Device name</label>
          <input
            id="dev-rename"
            className="input big"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </div>
        <button className="btn primary big" disabled={!name.trim() || name === device.name}>
          Save
        </button>
        <button
          type="button"
          className="btn danger big"
          onClick={() => (confirm ? void remove() : setConfirm(true))}
        >
          <Trash2 size={18} />
          {confirm ? "Remove for good" : "Remove device"}
        </button>
      </form>
    </Sheet>
  )
}
