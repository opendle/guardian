import { useQuery, useQueryClient } from "@tanstack/react-query"
import { KeyRound, Laptop } from "lucide-react"
import { useState } from "react"
import { Link, useNavigate, useParams } from "react-router"
import { api, data } from "../api/client"
import { keys } from "../api/queries"
import { isCancel, register, signIn } from "../lib/webauthn"

function useAuthAction(run: () => Promise<unknown>) {
  const qc = useQueryClient()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const go = async () => {
    setBusy(true)
    setError(null)
    try {
      const me = await run()
      qc.setQueryData(keys.me, me)
      return true
    } catch (e) {
      if (!isCancel(e)) setError(e instanceof Error ? e.message : "Sign-in failed.")
      return false
    } finally {
      setBusy(false)
    }
  }
  return { busy, error, go }
}

export function SignIn() {
  const a = useAuthAction(signIn)
  return (
    <div className="auth">
      <img className="auth-mark" src="/favicon.svg" alt="" />
      <h1>Parental Control</h1>
      <button className="btn primary big" onClick={() => void a.go()} disabled={a.busy}>
        <KeyRound size={20} />
        Sign in with passkey
      </button>
      {a.error && <p className="error-line">{a.error}</p>}
      <Link className="btn ghost auth-install" to="/install">
        <Laptop size={18} />
        Install on a Mac
      </Link>
    </div>
  )
}

export function Invite() {
  const { token = "" } = useParams()
  const nav = useNavigate()
  const info = useQuery({
    queryKey: ["invite", token],
    queryFn: () => data(api.GET("/api/auth/invites/{token}", { params: { path: { token } } })),
    retry: false,
  })
  const a = useAuthAction(() => register(token))
  return (
    <div className="auth">
      <img className="auth-mark" src="/favicon.svg" alt="" />
      {info.isPending ? (
        <h1>&nbsp;</h1>
      ) : info.data ? (
        <>
          <h1>Welcome, {info.data.name}</h1>
          <button
            className="btn primary big"
            disabled={a.busy}
            onClick={async () => {
              if (await a.go()) nav("/", { replace: true })
            }}
          >
            <KeyRound size={20} />
            Create passkey
          </button>
          {a.error && <p className="error-line">{a.error}</p>}
        </>
      ) : (
        <>
          <h1>Invite link expired</h1>
          <p className="muted">Ask for a new link.</p>
          <a className="btn" href="/">
            Sign in
          </a>
        </>
      )}
    </div>
  )
}
