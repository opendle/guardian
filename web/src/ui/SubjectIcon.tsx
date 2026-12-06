import { LockOpen, Unlink } from "lucide-react"
import { useState } from "react"
import type { Subject } from "../api/types"
import { appIconUrl, faviconUrl, hostFavicon, monogram, subjectTitle } from "../lib/subject"

/** Proxied site favicon or uploaded macOS app icon, with a monogram tile fallback. */
export function SubjectIcon({ subject, size = 40 }: { subject: Subject; size?: number }) {
  if (subject.bundle_id === "guardian.unlock") {
    return (
      <span
        className="sicon app"
        style={{
          width: size,
          height: size,
          borderRadius: size * 0.26,
          background: "var(--challenge-bg, rgba(245, 158, 11, 0.16))",
          color: "var(--challenge)",
        }}
        aria-hidden
      >
        <LockOpen size={Math.round(size * 0.5)} strokeWidth={2.2} />
      </span>
    )
  }
  if (subject.bundle_id === "guardian.unpair") {
    return (
      <span
        className="sicon app"
        style={{
          width: size,
          height: size,
          borderRadius: size * 0.26,
          background: "var(--block-soft)",
          color: "var(--block)",
        }}
        aria-hidden
      >
        <Unlink size={Math.round(size * 0.5)} strokeWidth={2.2} />
      </span>
    )
  }
  const src = faviconUrl(subject)
  return <Icon src={src} name={subjectTitle(subject)} size={size} app={subject.kind === "app"} />
}

export function HostIcon({
  host,
  size = 36,
  app,
  bundleId,
}: {
  host?: string
  size?: number
  app?: string
  bundleId?: string
}) {
  const src = bundleId ? appIconUrl(bundleId) : host ? hostFavicon(host) : null
  return <Icon src={src} name={app ?? host ?? "?"} size={size} app={!!app || !!bundleId} />
}

function Icon({ src, name, size, app }: { src: string | null; name: string; size: number; app: boolean }) {
  const [failed, setFailed] = useState<string | null>(null)
  const [loaded, setLoaded] = useState<string | null>(null)
  const show = !!src && failed !== src
  const appImg = app && show && loaded === src
  const imgSize = app ? size : Math.round(size * 0.65)
  return (
    <span
      className={`sicon${app ? " app" : ""}${appImg ? " app-img" : ""}`}
      style={{ width: size, height: size, fontSize: size * 0.42, borderRadius: size * 0.26 }}
      aria-hidden
    >
      {show ? (
        <img
          src={src}
          alt=""
          width={imgSize}
          height={imgSize}
          loading="lazy"
          onError={() => setFailed(src)}
          onLoad={(e) => {
            if (e.currentTarget.naturalWidth < 2) setFailed(src)
            else setLoaded(src)
          }}
        />
      ) : (
        monogram(name)
      )}
    </span>
  )
}
