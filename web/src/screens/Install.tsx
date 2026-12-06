import { useQuery } from "@tanstack/react-query"
import { Download, ExternalLink } from "lucide-react"
import type { ReactNode } from "react"
import { Link } from "react-router"
import { formatRelease, latestRelease } from "../lib/appcast"
import { Copyable } from "./KidDevices"

const APPCAST = "/updates/macos/appcast.xml"
export const CHROME_WEB_STORE_URL =
  "https://chromewebstore.google.com/detail/guardian/pdpmlknfdjomcnfcjofgmcblfipjiado"

export function useLatestRelease() {
  return useQuery({
    queryKey: ["appcast"],
    queryFn: async () => {
      const res = await fetch(APPCAST, { cache: "no-cache" })
      if (!res.ok) return null
      return latestRelease(await res.text(), new URL(APPCAST, location.origin).href)
    },
    staleTime: 10 * 60_000,
  })
}

/** Public page: open it on the kid Mac. */
export function InstallPage() {
  const rel = useLatestRelease()
  const origin = location.origin
  return (
    <div className="install">
      <header className="install-head">
        <Link to="/" aria-label="Guardian">
          <img className="install-mark" src="/favicon.svg" alt="" />
        </Link>
        <h1>Install on a Mac</h1>
      </header>
      <ol className="steps">
        <Step n={1} title="Install the app">
          <p>In Terminal, run:</p>
          <Copyable label="Command" value={`curl -fsSL ${origin}/install.sh | bash`} />
          {rel.data && (
            <a className="btn ghost sm" href={rel.data.url} download>
              <Download size={16} /> Download version {formatRelease(rel.data)}
            </a>
          )}
          {rel.data === null && <p className="error-line">No release on this server.</p>}
        </Step>
        <Step n={2} title="Pair">
          <p>In the app window, enter this address and a pairing code.</p>
          <Copyable label="Server" value={origin} />
          <p className="muted">Get the code in the parent app: kid &gt; Devices &gt; Add device.</p>
        </Step>
        <Step n={3} title="Set up Chrome">
          <a className="btn sm" href="/api/chrome-policy.mobileconfig" download>
            <Download size={16} /> Chrome profile
          </a>
          <p>
            Open the file, then select Install in System Settings &gt; General &gt; Device Management. Restart
            Chrome so the extension installs.
          </p>
          <div className="step-alt">
            <a className="btn ghost sm" href={CHROME_WEB_STORE_URL} target="_blank" rel="noreferrer">
              <ExternalLink size={16} /> Chrome Web Store
            </a>
            <p className="muted">
              Without a managed profile: install the extension from the store, then restart Chrome.
            </p>
          </div>
        </Step>
      </ol>
    </div>
  )
}

function Step({ n, title, children }: { n: number; title: string; children: ReactNode }) {
  return (
    <li className="step">
      <span className="step-n num" aria-hidden>
        {n}
      </span>
      <div className="step-body">
        <h2>{title}</h2>
        {children}
      </div>
    </li>
  )
}
