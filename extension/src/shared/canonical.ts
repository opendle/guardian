// Canonical URL rules: docs/device-protocol.md > Subject. Vectors: contracts/url-canonicalization.json.

const DROP_PARAMS = new Set(["fbclid", "gclid", "mc_cid", "mc_eid", "si"]);
const YT_KEEP: Record<string, string> = {
  "/watch": "v",
  "/results": "search_query",
  "/playlist": "list",
};

function isTracking(name: string): boolean {
  return name.startsWith("utm_") || DROP_PARAMS.has(name);
}

// URLSearchParams re-encodes values (for example "+" as "%2B"), so params are kept as raw text.
function rawParams(search: string): [string, string][] {
  if (search.length <= 1) return [];
  return search
    .slice(1)
    .split("&")
    .filter((p) => p.length > 0)
    .map((p) => {
      const i = p.indexOf("=");
      return i < 0 ? [p, p] : [p.slice(0, i), p];
    });
}

function decodeName(name: string): string {
  try {
    return decodeURIComponent(name.replace(/\+/g, " "));
  } catch {
    return name;
  }
}

export function canonicalUrl(input: string): string {
  let u: URL;
  try {
    u = new URL(input);
  } catch {
    return input;
  }
  if (u.protocol !== "http:" && u.protocol !== "https:") return input;

  // URL already lowercases scheme and host and removes the default port.
  let host = u.host;
  const path = u.pathname;
  let params = rawParams(u.search).filter(([name]) => !isTracking(decodeName(name)));

  if (u.hostname === "youtu.be") {
    const id = path.split("/")[1] ?? "";
    if (id) return `https://www.youtube.com/watch?v=${id}`;
  }
  if (u.hostname === "youtube.com" || u.hostname === "m.youtube.com") {
    host = "www.youtube.com";
  }
  if (host === "www.youtube.com") {
    const keep = YT_KEEP[path];
    params = keep ? params.filter(([name]) => decodeName(name) === keep).slice(0, 1) : [];
    if (path.startsWith("/shorts/")) params = [];
  }

  const query = params.length ? "?" + params.map(([, raw]) => raw).join("&") : "";
  return `${u.protocol}//${host}${path}${query}`;
}

export function subjectKey(url: string): string {
  return `web:${url}`;
}

export function isWebUrl(url: string | undefined): url is string {
  return !!url && (url.startsWith("http://") || url.startsWith("https://"));
}
