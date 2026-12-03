import { useQuery } from "@tanstack/react-query"
import { Download } from "lucide-react"
import type { ReactNode } from "react"
import { Link } from "react-router"
import { latestRelease } from "../lib/appcast"
import { Copyable } from "./KidDevices"

const APPCAST = "/updates/macos/appcast.xml"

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
        <Link to="/" aria-label="Parental Control">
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
              <Download size={16} /> Download version {rel.data.version}
            </a>
          )}
          {rel.data === null && <p className="error-line">No release on this server.</p>}
        </Step>
        <Step n={2} title="Pair">
          <p>In the app window, enter this address and a pairing code.</p>
          <Copyable label="Server" value={origin} />
          <p className="muted">Get the code in the parent app: kid &gt; Devices &gt; Add device.</p>
        </Step>
        <Step n={3} title="Add the Chrome extension">
          <p>Follow the steps in the app. Do this for each Chrome profile.</p>
        </Step>
        <Step n={4} title="Lock Chrome">
          <a className="btn sm" href="/api/chrome-policy.mobileconfig" download>
            <Download size={16} /> Chrome profile
          </a>
          <p>
            Open the file. Then select Install in System Settings &gt; General &gt; Device Management. Restart
            Chrome.
          </p>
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
