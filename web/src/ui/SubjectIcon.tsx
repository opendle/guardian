import { useState } from "react"
import type { Subject } from "../api/types"
import { faviconUrl, hostFavicon, monogram, subjectTitle } from "../lib/subject"

/** Favicon from the site itself, or a monogram tile. */
export function SubjectIcon({ subject, size = 36 }: { subject: Subject; size?: number }) {
  const src = faviconUrl(subject)
  return <Icon src={src} name={subjectTitle(subject)} size={size} app={subject.kind === "app"} />
}

export function HostIcon({ host, size = 36, app }: { host?: string; size?: number; app?: string }) {
  return <Icon src={host ? hostFavicon(host) : null} name={app ?? host ?? "?"} size={size} app={!!app} />
}

function Icon({ src, name, size, app }: { src: string | null; name: string; size: number; app: boolean }) {
  const [failed, setFailed] = useState<string | null>(null)
  const show = src && failed !== src
  return (
    <span
      className={`sicon${app ? " app" : ""}`}
      style={{ width: size, height: size, fontSize: size * 0.44, borderRadius: size * 0.28 }}
      aria-hidden
    >
      {show ? (
        <img
          src={src}
          alt=""
          width={size * 0.56}
          height={size * 0.56}
          loading="lazy"
          referrerPolicy="no-referrer"
          onError={() => setFailed(src)}
          onLoad={(e) => {
            if (e.currentTarget.naturalWidth < 2) setFailed(src)
          }}
        />
      ) : (
        monogram(name)
      )}
    </span>
  )
}
