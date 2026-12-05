import { useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowRight, KeyRound, Laptop } from "lucide-react"
import { useState } from "react"
import { Link, useNavigate, useParams } from "react-router"
import { api, data } from "../api/client"
import { keys } from "../api/queries"
import { isCancel, register, signIn } from "../lib/webauthn"

const canUsePasskeys = () => window.isSecureContext && typeof PublicKeyCredential !== "undefined"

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
  const mode = useQuery({
    queryKey: ["auth-mode"],
    queryFn: () => data(api.GET("/api/auth/mode")),
    staleTime: Infinity,
  })
  const httpFallback = !canUsePasskeys() && mode.data?.http_mode
  return (
    <div className="auth">
      <img className="auth-mark" src="/favicon.svg" alt="" />
      <h1>Guardian</h1>
      {httpFallback ? (
        <p className="muted">
          Open a sign-in link from <code>pc-admin login</code> or from Settings on a signed-in device.
        </p>
      ) : (
        <button className="btn primary big" onClick={() => void a.go()} disabled={a.busy}>
          <KeyRound size={20} />
          Sign in with passkey
        </button>
      )}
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
  const linkSignIn = !!info.data?.allow_link_login && (info.data.is_login || !canUsePasskeys())
  const a = useAuthAction(() =>
    linkSignIn ? data(api.POST("/api/auth/invites/accept", { body: { token } })) : register(token),
  )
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
            {linkSignIn ? (
              <>
                <ArrowRight size={20} />
                {info.data.is_login ? "Sign in" : "Continue"}
              </>
            ) : (
              <>
                <KeyRound size={20} />
                Create passkey
              </>
            )}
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
