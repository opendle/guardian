import { useQueryClient } from "@tanstack/react-query"
import {
  Apple,
  ChevronRight,
  ExternalLink,
  FileCog,
  Download,
  KeyRound,
  Laptop,
  LogOut,
  Plus,
  Puzzle,
  Send,
  Share,
  Trash2,
  UserPlus,
} from "lucide-react"
import { useEffect, useState } from "react"
import { Link } from "react-router"
import { api, data } from "../api/client"
import { keys, useAdults, useKids, useMe, useSettings, useSettingsMutation } from "../api/queries"
import { formatRelease } from "../lib/appcast"
import { age, ago, localDate, minutesLabel } from "../lib/format"
import { CHROME_WEB_STORE_URL, useLatestRelease } from "./Install"
import { disablePush, enablePush, needsInstall, pushState, type PushState } from "../lib/push"
import { addPasskey, isCancel } from "../lib/webauthn"
import { Switch } from "../ui/controls"
import { KidAvatar } from "../ui/Kid"
import { Sheet } from "../ui/Sheet"
import { useToast } from "../ui/Toast"
import { Copyable } from "./KidDevices"
import { KidForm, KID_COLORS } from "./KidProfile"
import { AutoTextarea } from "../ui/AutoTextarea"

export function SettingsPage() {
  return (
    <>
      <header className="page-head">
        <h1>Settings</h1>
      </header>
      <div className="settings">
        <div className="settings-col">
          <Kids />
          <Notifications />
          <DecisionTiming />
          <Instructions />
        </div>
        <div className="settings-col">
          <Downloads />
          <Adults />
          <Passkeys />
          <SignOut />
        </div>
      </div>
    </>
  )
}

function Kids() {
  const kids = useKids()
  const [adding, setAdding] = useState(false)
  return (
    <section className="section" id="kids">
      <h2>
        Kids
        <button className="btn ghost sm end" onClick={() => setAdding(true)}>
          <Plus size={16} /> Add
        </button>
      </h2>
      {kids.data && kids.data.length > 0 && (
        <div className="list">
          {kids.data.map((k) => (
            <Link key={k.id} to={`/kids/${k.id}/profile`} className="row">
              <KidAvatar kid={k} size={32} />
              <span className="grow title">{k.name}</span>
              {k.birthdate && <span className="faint num">{age(k.birthdate)} y</span>}
              <ChevronRight size={18} className="faint" />
            </Link>
          ))}
        </div>
      )}
      <AddKid
        open={adding || (location.hash === "#kids" && !kids.data?.length)}
        onClose={() => setAdding(false)}
      />
    </section>
  )
}

function AddKid({ open, onClose }: { open: boolean; onClose: () => void }) {
  const kids = useKids()
  const used = new Set(kids.data?.map((k) => k.color))
  const [form, setV] = useState({ name: "", birthdate: "", color: "" })
  // Each kid gets its own color by default: color is how parents tell kids apart.
  const v = { ...form, color: form.color || (KID_COLORS.find((c) => !used.has(c)) ?? KID_COLORS[0]!) }
  const qc = useQueryClient()
  const toast = useToast()
  return (
    <Sheet open={open} onClose={onClose} title="Add a kid" initialFocus="#kid-name">
      <form
        className="form"
        onSubmit={async (e) => {
          e.preventDefault()
          try {
            await data(api.POST("/api/kids", { body: { ...v, birthdate: v.birthdate || null } }))
            void qc.invalidateQueries({ queryKey: keys.kids })
            setV({ name: "", birthdate: "", color: "" })
            if (location.hash) history.replaceState(null, "", location.pathname)
            onClose()
          } catch (err) {
            toast({ text: (err as Error).message, tone: "error" })
          }
        }}
      >
        <KidForm value={v} onChange={(p) => setV({ ...form, ...p })} />
        <button className="btn primary big" disabled={!v.name.trim()}>
          Add
        </button>
      </form>
    </Sheet>
  )
}

function Notifications() {
  const s = useSettings()
  const m = useSettingsMutation()
  const toast = useToast()
  const [st, setSt] = useState<PushState | null>(null)
  useEffect(() => {
    void pushState().then(setSt)
  }, [])
  const install = needsInstall()
  return (
    <section className="section">
      <h2>Notifications</h2>
      <div className="list">
        <div className="row">
          <span className="grow">
            <span className="title">This device</span>
            {st === "denied" && <span className="sub">Blocked in browser settings</span>}
            {st === "unsupported" && install && (
              <span className="sub">
                Add to Home Screen first <Share size={13} style={{ verticalAlign: "-2px" }} />
              </span>
            )}
          </span>
          {st === "on" && (
            <button
              className="btn ghost sm"
              onClick={async () => {
                await data(api.POST("/api/push/test"))
                toast({ text: "Test sent", tone: "ok" })
              }}
            >
              <Send size={15} /> Test
            </button>
          )}
          <Switch
            label="Notifications on this device"
            checked={st === "on"}
            disabled={st === "unsupported" || st === "denied" || st === null}
            onChange={async (on) => {
              try {
                setSt(on ? await enablePush() : await disablePush())
              } catch (e) {
                toast({ text: (e as Error).message, tone: "error" })
              }
            }}
          />
        </div>
        {s.data && (
          <>
            <div className="row">
              <span className="grow title">Continued after a challenge</span>
              <Switch
                label="Continued after a challenge"
                checked={s.data.notify_challenge_continue}
                onChange={(v) => m.mutate({ notify_challenge_continue: v })}
              />
            </div>
            <div className="row">
              <span className="grow title">Device alerts</span>
              <Switch
                label="Device alerts"
                checked={s.data.notify_device_alerts}
                onChange={(v) => m.mutate({ notify_device_alerts: v })}
              />
            </div>
          </>
        )}
      </div>
    </section>
  )
}

function DecisionTiming() {
  const { data: settings } = useSettings()
  const save = useSettingsMutation()
  const toast = useToast()
  if (!settings) return null
  return (
    <section className="section">
      <h2>Timing</h2>
      <div className="list">
        {(["cache_minutes", "silent_after_minutes"] as const).map((field) => {
          const cache = field === "cache_minutes"
          const options = new Set([settings[field], 5, 10, 15, 20, 30, 60, 120, 240, 480, 720, 1440])
          return (
            <label key={field} className="row timing">
              <span className="grow">
                {cache ? "Remember decisions for" : "Alert if a device is silent for"}
              </span>
              <select
                className="select"
                value={settings[field]}
                disabled={save.isPending}
                onChange={(e) =>
                  save.mutate(
                    { [field]: Number(e.target.value) },
                    {
                      onError: (e) => toast({ text: e.message, tone: "error" }),
                    },
                  )
                }
              >
                {[...options]
                  .sort((a, b) => a - b)
                  .map((m) => (
                    <option key={m} value={m}>
                      {minutesLabel(m)}
                    </option>
                  ))}
              </select>
            </label>
          )
        })}
      </div>
    </section>
  )
}

function Instructions() {
  const s = useSettings()
  const m = useSettingsMutation()
  const toast = useToast()
  const [text, setText] = useState<string | null>(null)
  const [learned, setLearned] = useState<string | null>(null)
  const value = text ?? s.data?.global_instructions ?? ""
  const learnedValue = learned ?? s.data?.learned_summary ?? ""
  const dirty = text !== null && text !== s.data?.global_instructions
  const learnedDirty = learned !== null && learned !== s.data?.learned_summary
  const zones =
    (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.("timeZone") ?? []
  if (!s.data) return null
  return (
    <>
      <section className="section">
        <h2>
          Instructions for the AI
          {!s.data.llm_configured && <span className="end faint">AI not set up</span>}
        </h2>
        <div className="field">
          <AutoTextarea
            aria-label="Instructions for the AI, all kids"
            value={value}
            onChange={(e) => setText(e.target.value)}
          />
        </div>
        {dirty && (
          <div className="form-actions">
            <button
              className="btn primary"
              onClick={() =>
                m.mutate(
                  { global_instructions: value },
                  {
                    onSuccess: () => {
                      setText(null)
                      toast({ text: "Saved", tone: "ok" })
                    },
                  },
                )
              }
            >
              Save
            </button>
            <button className="btn ghost" onClick={() => setText(null)}>
              Discard
            </button>
          </div>
        )}
        <div className="field learned-field">
          <label htmlFor="global-learned">AI preferences from comments</label>
          <AutoTextarea
            id="global-learned"
            aria-label="AI preferences from comments, all kids"
            placeholder="None yet"
            value={learnedValue}
            onChange={(e) => setLearned(e.target.value)}
          />
        </div>
        {(learnedDirty || !!s.data.learned_summary) && (
          <div className="form-actions">
            {learnedDirty && (
              <>
                <button
                  className="btn primary"
                  onClick={() =>
                    m.mutate(
                      { learned_summary: learnedValue },
                      {
                        onSuccess: () => {
                          setLearned(null)
                          toast({ text: "Saved", tone: "ok" })
                        },
                      },
                    )
                  }
                >
                  Save
                </button>
                <button className="btn ghost" onClick={() => setLearned(null)}>
                  Discard
                </button>
              </>
            )}
            {s.data.learned_summary && !learnedDirty && (
              <button
                className="btn ghost sm"
                onClick={() =>
                  m.mutate(
                    { learned_summary: "" },
                    {
                      onSuccess: () => {
                        setLearned(null)
                        toast({ text: "Cleared", tone: "ok" })
                      },
                    },
                  )
                }
              >
                Clear
              </button>
            )}
          </div>
        )}
      </section>
      <section className="section">
        <h2>Time zone</h2>
        <select
          className="select"
          value={s.data.timezone}
          aria-label="Time zone"
          onChange={(e) => m.mutate({ timezone: e.target.value })}
        >
          {(zones.includes(s.data.timezone) ? zones : [s.data.timezone, ...zones]).map((z) => (
            <option key={z}>{z}</option>
          ))}
        </select>
      </section>
    </>
  )
}

function Downloads() {
  const rel = useLatestRelease()
  return (
    <section className="section">
      <h2>Install on a device</h2>
      <div className="list">
        <Link className="row" to="/install">
          <span className="dl-icon">
            <Laptop size={20} />
          </span>
          <span className="grow">
            <span className="title">Install page</span>
            <span className="sub">{location.host}/install</span>
          </span>
          <ChevronRight size={18} className="faint" />
        </Link>
        {rel.data ? (
          <a className="row" href={rel.data.url} download>
            <span className="dl-icon">
              <Apple size={20} />
            </span>
            <span className="grow">
              <span className="title">Mac app</span>
              <span className="sub num">Version {formatRelease(rel.data)}</span>
            </span>
            <Download size={18} className="faint" />
          </a>
        ) : (
          <div className="row disabled">
            <span className="dl-icon">
              <Apple size={20} />
            </span>
            <span className="grow">
              <span className="title">Mac app</span>
              <span className="sub">{rel.isPending ? " " : "No release on this server"}</span>
            </span>
          </div>
        )}
        <a className="row" href="/api/chrome-policy.mobileconfig" download>
          <span className="dl-icon">
            <FileCog size={20} />
          </span>
          <span className="grow">
            <span className="title">Chrome profile</span>
            <span className="sub">.mobileconfig</span>
          </span>
          <Download size={18} className="faint" />
        </a>
        <a className="row" href={CHROME_WEB_STORE_URL} target="_blank" rel="noreferrer">
          <span className="dl-icon">
            <Puzzle size={20} />
          </span>
          <span className="grow">
            <span className="title">Chrome extension</span>
            <span className="sub">Chrome Web Store</span>
          </span>
          <ExternalLink size={18} className="faint" />
        </a>
      </div>
    </section>
  )
}

function Adults() {
  const adults = useAdults()
  const me = useMe()
  const qc = useQueryClient()
  const [inviting, setInviting] = useState(false)
  const [confirm, setConfirm] = useState<string | null>(null)
  return (
    <section className="section">
      <h2>
        Adults
        <button className="btn ghost sm end" onClick={() => setInviting(true)}>
          <UserPlus size={16} /> Invite
        </button>
      </h2>
      <div className="list">
        {adults.data?.map((a) => {
          const self = a.id === me.data?.adult.id
          return (
            <div key={a.id} className="row">
              <span className="adult-avatar">{a.name.slice(0, 1)}</span>
              <span className="grow title">
                {a.name}
                {self && <span className="faint"> (you)</span>}
              </span>
              {!self && (
                <button
                  className={confirm === a.id ? "btn danger sm" : "icon-btn"}
                  aria-label={`Remove ${a.name}`}
                  onClick={async () => {
                    if (confirm !== a.id) return setConfirm(a.id)
                    await data(api.DELETE("/api/adults/{adult_id}", { params: { path: { adult_id: a.id } } }))
                    void qc.invalidateQueries({ queryKey: keys.adults })
                  }}
                >
                  <Trash2 size={16} />
                  {confirm === a.id && "Remove"}
                </button>
              )}
            </div>
          )
        })}
      </div>
      <InviteSheet open={inviting} onClose={() => setInviting(false)} />
    </section>
  )
}

function InviteSheet({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [name, setName] = useState("")
  const [link, setLink] = useState<{ url: string; expires_at: string } | null>(null)
  const toast = useToast()
  const close = () => {
    setName("")
    setLink(null)
    onClose()
  }
  return (
    <Sheet
      open={open}
      onClose={close}
      title={link ? `Invite for ${name}` : "Invite an adult"}
      initialFocus="#inv-name"
    >
      {link ? (
        <div className="form">
          <Copyable label="Link" value={link.url} />
          <p className="muted num">Valid until {ago(link.expires_at).replace(" ago", "")}</p>
          {"share" in navigator && (
            <button
              className="btn primary big"
              onClick={() => navigator.share({ title: "Guardian", url: link.url }).catch(() => {})}
            >
              <Share size={18} /> Share
            </button>
          )}
        </div>
      ) : (
        <form
          className="form"
          onSubmit={async (e) => {
            e.preventDefault()
            try {
              setLink(await data(api.POST("/api/adults/invites", { body: { name: name.trim() } })))
            } catch (err) {
              toast({ text: (err as Error).message, tone: "error" })
            }
          }}
        >
          <div className="field">
            <label htmlFor="inv-name">Name</label>
            <input
              id="inv-name"
              className="input big"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>
          <button className="btn primary big" disabled={!name.trim()}>
            Create link
          </button>
        </form>
      )}
    </Sheet>
  )
}

function Passkeys() {
  const me = useMe()
  const qc = useQueryClient()
  const toast = useToast()
  const keysList = me.data?.passkeys ?? []
  const [loginLink, setLoginLink] = useState<{ url: string; expires_at: string } | null>(null)
  const canPasskey = window.isSecureContext && typeof PublicKeyCredential !== "undefined"
  return (
    <section className="section">
      <h2>
        {canPasskey ? "Your passkeys" : "Sign in on another device"}
        {canPasskey ? (
          <button
            className="btn ghost sm end"
            onClick={async () => {
              try {
                qc.setQueryData(keys.me, await addPasskey())
                toast({ text: "Passkey added", tone: "ok" })
              } catch (e) {
                if (!isCancel(e)) toast({ text: (e as Error).message, tone: "error" })
              }
            }}
          >
            <Plus size={16} /> Add
          </button>
        ) : (
          <button
            className="btn ghost sm end"
            onClick={async () => {
              try {
                setLoginLink(await data(api.POST("/api/auth/login-link")))
              } catch (e) {
                toast({ text: (e as Error).message, tone: "error" })
              }
            }}
          >
            <Plus size={16} /> Create link
          </button>
        )}
      </h2>
      {loginLink && (
        <div className="form" style={{ marginBottom: 12 }}>
          <Copyable label="Sign-in link" value={loginLink.url} />
        </div>
      )}
      {keysList.length > 0 && (
        <div className="list">
          {keysList.map((p) => (
            <div key={p.id} className="row">
              <KeyRound size={18} className="faint" />
              <span className="grow">
                <span className="title">{p.label}</span>
                <span className="sub">
                  {p.last_used_at ? `Used ${ago(p.last_used_at)}` : `Added ${localDate(p.created_at)}`}
                </span>
              </span>
              {keysList.length > 1 && (
                <button
                  className="icon-btn"
                  aria-label={`Remove ${p.label}`}
                  onClick={async () => {
                    await data(
                      api.DELETE("/api/auth/passkeys/{passkey_id}", {
                        params: { path: { passkey_id: p.id } },
                      }),
                    )
                    void qc.invalidateQueries({ queryKey: keys.me })
                  }}
                >
                  <Trash2 size={16} />
                </button>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  )
}

function SignOut() {
  const qc = useQueryClient()
  return (
    <section className="section">
      <button
        className="btn block"
        onClick={async () => {
          await disablePush().catch(() => {})
          await data(api.POST("/api/auth/logout"))
          qc.setQueryData(keys.me, null)
          qc.removeQueries({ predicate: (q) => q.queryKey[0] !== keys.me[0] })
        }}
      >
        <LogOut size={18} /> Sign out
      </button>
    </section>
  )
}
