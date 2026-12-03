import type { WebSubject } from "./protocol";

/** Page title without a trailing site name ("Video - YouTube" → "Video"): the host is shown next to it. */
export function displayTitle(s: WebSubject): string {
  const title = s.title.trim();
  const site = s.meta.og_site_name ?? (s.meta.site === "youtube" ? "YouTube" : undefined);
  if (!site) return title;
  for (const sep of [" - ", " | ", " – ", " — "]) {
    if (title.endsWith(sep + site) && title.length > sep.length + site.length) {
      return title.slice(0, -(sep.length + site.length)).trim();
    }
  }
  return title;
}

export function displayHost(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "") || url;
  } catch {
    return url;
  }
}
