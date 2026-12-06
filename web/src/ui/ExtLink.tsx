import type { ReactNode } from "react"

/** External link in a new tab, or plain text without a URL. Does not trigger the row click. */
export function ExtLink({
  href,
  className = "url-link",
  children,
}: {
  href: string | null
  className?: string
  children: ReactNode
}) {
  if (!href) return <>{children}</>
  return (
    <a
      className={className}
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      onClick={(ev) => ev.stopPropagation()}
    >
      {children}
    </a>
  )
}
